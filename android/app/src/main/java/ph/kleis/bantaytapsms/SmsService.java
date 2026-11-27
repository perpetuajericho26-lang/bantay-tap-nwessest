package ph.kleis.bantaytapsms;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.net.wifi.WifiManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.telephony.SmsManager;
import android.telephony.SubscriptionInfo;
import android.telephony.SubscriptionManager;
import android.text.TextUtils;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Runs in the background (with a notification, so Android keeps it alive). Every few seconds it
 * asks Bantay Tap for texts, sends them through the right SIM, and reports what happened.
 * Bantay Tap decides the pace; this service only sends what it is given.
 */
public class SmsService extends Service {
    static final String CHANNEL = "sending";
    static final int NOTE_ID = 1;

    // shared with the screen and the "sent" receiver
    static volatile boolean running = false;
    static volatile String status = "Stopped";
    static volatile String lastError = "";
    static volatile long lastContact = 0;
    static volatile String simSummary = "";

    /** results waiting to be reported: [message id, ok (1/0), error text] */
    static final ConcurrentLinkedQueue<Object[]> results = new ConcurrentLinkedQueue<>();
    /** multi-part texts: message id -> parts still to confirm, and the first error */
    static final Map<Long, int[]> partsLeft = new ConcurrentHashMap<>();
    static final ConcurrentHashMap<Long, String> partError = new ConcurrentHashMap<>();   // ConcurrentHashMap: putIfAbsent works on Android 6 too
    private static final AtomicInteger requestCodes = new AtomicInteger(1);

    private Thread worker;
    private PowerManager.WakeLock cpuLock;
    private WifiManager.WifiLock wifiLock;

    static void start(Context c) {
        Intent i = new Intent(c, SmsService.class);
        if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
        else c.startService(i);
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, SmsService.class));
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    @Override
    public void onCreate() {
        super.onCreate();
        makeChannel();
        Notification n = note("Starting...");
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTE_ID, n);
        }
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        cpuLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "BantayTapSMS:sending");
        cpuLock.setReferenceCounted(false);
        cpuLock.acquire();
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
        if (wm != null) {
            @SuppressWarnings("deprecation")
            int mode = WifiManager.WIFI_MODE_FULL_HIGH_PERF;
            wifiLock = wm.createWifiLock(mode, "BantayTapSMS:wifi");
            wifiLock.setReferenceCounted(false);
            wifiLock.acquire();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (worker == null || !worker.isAlive()) {
            running = true;
            worker = new Thread(this::loop, "bantaytap-sms");
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        status = "Stopped";
        if (worker != null) worker.interrupt();
        if (cpuLock != null && cpuLock.isHeld()) cpuLock.release();
        if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        super.onDestroy();
    }

    // ---------- the main loop ----------

    private void loop() {
        Prefs prefs = new Prefs(this);
        while (running) {
            double wait = 5;
            try {
                if (!prefs.paired()) {
                    setStatus("Not paired. Open the app and pair it with Bantay Tap.");
                    sleepMs(10000);
                    continue;
                }
                report(prefs);
                JSONObject body = new JSONObject();
                body.put("info", info(prefs));
                JSONObject answer = Net.post(prefs.host(), "/api/smsapp/pull", prefs.token(), body);
                lastContact = System.currentTimeMillis();
                lastError = "";
                if (!answer.optString("school").isEmpty()) prefs.setSchool(answer.optString("school"));
                JSONArray messages = answer.optJSONArray("messages");
                int n = messages == null ? 0 : messages.length();
                for (int i = 0; i < n && running; i++) {
                    JSONObject m = messages.getJSONObject(i);
                    send(m.getLong("id"), m.getString("phone"), m.getString("body"), m.optInt("slot", 0));
                    if (i + 1 < n) sleepMs(800);      // two SIMs share one radio on most phones
                }
                String note = answer.optString("note");
                setStatus(note.isEmpty() ? "Connected. " + prefs.sentToday() + " sent today." : note);
                wait = answer.optDouble("wait", 5);
            } catch (Net.ApiException e) {
                lastError = e.getMessage();
                if (e.status == 401) {
                    prefs.unpair();
                    setStatus("This phone was removed in Bantay Tap. Pair it again.");
                    wait = 30;
                } else {
                    setStatus("Bantay Tap: " + e.getMessage());
                    wait = 15;
                }
            } catch (Exception e) {
                lastError = "Cannot reach Bantay Tap at " + prefs.host() + " (" + e.getClass().getSimpleName() + ")";
                setStatus(lastError + ". Check the WiFi and that the school computer is on.");
                wait = 10;
            }
            // wait, but report results as soon as they come in
            long until = System.currentTimeMillis() + (long) (Math.max(2, Math.min(15, wait)) * 1000);
            while (running && System.currentTimeMillis() < until) {
                if (!results.isEmpty()) {
                    try { report(prefs); } catch (Exception ignored) { }
                }
                sleepMs(400);
            }
        }
    }

    private void report(Prefs prefs) throws Exception {
        if (results.isEmpty()) return;
        JSONArray list = new JSONArray();
        List<Object[]> taken = new ArrayList<>();
        Object[] r;
        while ((r = results.poll()) != null && taken.size() < 50) {
            taken.add(r);
            JSONObject o = new JSONObject();
            o.put("id", r[0]);
            o.put("ok", ((Integer) r[1]) == 1);
            if (r[2] != null) o.put("error", r[2]);
            list.put(o);
        }
        try {
            Net.post(prefs.host(), "/api/smsapp/report", prefs.token(), new JSONObject().put("results", list));
        } catch (Exception e) {
            results.addAll(taken);       // try again next time
            throw e;
        }
    }

    // ---------- sending ----------

    private void send(long id, String phone, String body, int slot) {
        if (checkSelfPermission(Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) {
            results.add(new Object[]{id, 0, "The Bantay Tap SMS app is not allowed to send SMS on this phone."});
            new Prefs(this).count(false);
            return;
        }
        try {
            SmsManager sm = managerFor(slot);
            ArrayList<String> parts = sm.divideMessage(body);
            ArrayList<PendingIntent> sent = new ArrayList<>();
            partsLeft.put(id, new int[]{parts.size()});
            for (int i = 0; i < parts.size(); i++) {
                Intent done = new Intent(this, SentReceiver.class);
                done.putExtra("id", id);
                int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
                sent.add(PendingIntent.getBroadcast(this, requestCodes.getAndIncrement(), done, flags));
            }
            if (parts.size() == 1) {
                sm.sendTextMessage(phone, null, parts.get(0), sent.get(0), null);
            } else {
                sm.sendMultipartTextMessage(phone, null, parts, sent, null);
            }
        } catch (Exception e) {
            partsLeft.remove(id);
            results.add(new Object[]{id, 0, "The phone refused the text: " + e.getMessage()});
            new Prefs(this).count(false);
        }
    }

    @SuppressWarnings("deprecation")
    private SmsManager managerFor(int slot) {
        int sub = subscriptionFor(slot);
        if (Build.VERSION.SDK_INT >= 31) {
            SmsManager base = getSystemService(SmsManager.class);
            return sub >= 0 ? base.createForSubscriptionId(sub) : base;
        }
        if (sub >= 0 && Build.VERSION.SDK_INT >= 22) return SmsManager.getSmsManagerForSubscriptionId(sub);
        return SmsManager.getDefault();
    }

    private int subscriptionFor(int slot) {
        try {
            if (checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) return -1;
            SubscriptionManager sm = (SubscriptionManager) getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE);
            if (sm == null) return -1;
            SubscriptionInfo info = sm.getActiveSubscriptionInfoForSimSlotIndex(slot);
            return info == null ? -1 : info.getSubscriptionId();
        } catch (Exception e) {
            return -1;
        }
    }

    // ---------- what the phone tells Bantay Tap about itself ----------

    private JSONObject info(Prefs prefs) throws Exception {
        JSONObject o = new JSONObject();
        Intent bat = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (bat != null) {
            int level = bat.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = bat.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
            if (level >= 0 && scale > 0) o.put("battery", Math.round(level * 100f / scale));
            o.put("charging", bat.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0);
        }
        o.put("app", BuildConfigInfo.VERSION);
        o.put("android", Build.VERSION.RELEASE);
        o.put("wifi", onWifi());
        JSONArray sims = new JSONArray();
        StringBuilder summary = new StringBuilder();
        List<String> notices = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED) {
            SubscriptionManager sm = (SubscriptionManager) getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE);
            List<SubscriptionInfo> list = sm == null ? null : sm.getActiveSubscriptionInfoList();
            if (list != null) {
                for (SubscriptionInfo s : list) {
                    CharSequence carrier = s.getCarrierName();
                    String name = carrier == null ? "" : carrier.toString();
                    sims.put(new JSONObject().put("slot", s.getSimSlotIndex()).put("carrier", name));
                    if (summary.length() > 0) summary.append(", ");
                    summary.append("SIM ").append(s.getSimSlotIndex() + 1).append(": ").append(name);
                }
            }
        } else {
            notices.add("Allow the phone permission so Bantay Tap can see the SIM cards.");
            // still offer SIM 1 so texts can go out
            sims.put(new JSONObject().put("slot", 0).put("carrier", ""));
        }
        simSummary = summary.length() == 0 ? "No SIM found" : summary.toString();
        o.put("sims", sims);
        if (checkSelfPermission(Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) {
            notices.add("SMS permission is off: open the app and allow it.");
        }
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (Build.VERSION.SDK_INT >= 23 && pm != null && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
            notices.add("Battery limits are on: the phone may stop the app. Allow 'no battery limits' in the app.");
        }
        if (!notices.isEmpty()) o.put("notice", TextUtils.join(" ", notices));
        return o;
    }

    @SuppressWarnings("deprecation")
    private boolean onWifi() {
        ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
        if (cm == null) return false;
        NetworkInfo ni = cm.getNetworkInfo(ConnectivityManager.TYPE_WIFI);
        return ni != null && ni.isConnected();
    }

    // ---------- notification ----------

    private void makeChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Sending texts", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Shows that Bantay Tap SMS is running");
            ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).createNotificationChannel(ch);
        }
    }

    @SuppressWarnings("deprecation")
    private Notification note(String text) {
        Intent open = new Intent(this, MainActivity.class);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, flags);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, CHANNEL) : new Notification.Builder(this);
        return b.setSmallIcon(android.R.drawable.stat_notify_chat)
                .setContentTitle("Bantay Tap")
                .setContentText(text)
                .setOngoing(true)
                .setContentIntent(pi)
                .build();
    }

    private String shown = "";

    private void setStatus(String text) {
        status = text;
        if (!text.equals(shown)) {
            shown = text;
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(NOTE_ID, note(text));
        }
    }

    private static void sleepMs(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
    }

    /** Called by SentReceiver for every part of a text. */
    static void partDone(Context c, long id, boolean ok, String error) {
        int[] left = partsLeft.get(id);
        if (!ok && error != null) partError.putIfAbsent(id, error);
        if (left == null) {
            finish(c, id, ok, error);
            return;
        }
        synchronized (left) {
            left[0]--;
            if (left[0] > 0) return;
        }
        partsLeft.remove(id);
        String err = partError.remove(id);
        finish(c, id, err == null, err);
    }

    private static void finish(Context c, long id, boolean ok, String error) {
        results.add(new Object[]{id, ok ? 1 : 0, ok ? null : error});
        new Prefs(c).count(ok);
    }

    static Map<String, String> snapshot(Context c) {
        Prefs p = new Prefs(c);
        Map<String, String> m = new HashMap<>();
        m.put("status", status);
        m.put("sims", simSummary);
        m.put("sent", String.valueOf(p.sentToday()));
        m.put("failed", String.valueOf(p.failedToday()));
        return m;
    }
}
