package ph.kleis.bantaytapsms;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** The app's one screen: pair with Bantay Tap, give permissions, and see what is happening. */
public class MainActivity extends Activity {
    private static final int NAVY = Color.rgb(12, 24, 48);
    private static final int BLUE = Color.rgb(22, 104, 242);
    private static final int GREEN = Color.rgb(15, 154, 88);
    private static final int RED = Color.rgb(198, 43, 43);

    private final Handler ui = new Handler(Looper.getMainLooper());
    private Prefs prefs;
    private LinearLayout root;
    private TextView statusText, detailText, pairMsg;
    private EditText hostIn, codeIn, nameIn;
    private Button permBtn, batteryBtn, toggleBtn, gateBtn, gateStartBtn, overlayBtn, sppBtn;
    private TextView scanTest;
    private final ScanKeys testKeys = new ScanKeys((code, device) -> {
        if (scanTest != null) {
            scanTest.setTextColor(Color.rgb(4, 120, 87));
            scanTest.setText("Scanner test: read \"" + code + "\" from " + (device.isEmpty() ? "a keyboard device" : device)
                    + ". The scanner works in keyboard mode. Open the gate screen and scan there.");
        }
    });
    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            refresh();
            ui.postDelayed(this, 2000);
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = new Prefs(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        build();
        boolean fromLink = handleLink(getIntent());
        if (prefs.paired() && prefs.wanted()) SmsService.start(this);
        if (!fromLink && state == null && prefs.gateOnStart() && !prefs.host().isEmpty()) openGate();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleLink(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        ui.post(tick);
    }

    @Override
    protected void onPause() {
        ui.removeCallbacks(tick);
        super.onPause();
    }

    // ---------- screen ----------

    private int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private TextView text(String s, float size, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, size);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setPadding(0, dp(4), 0, dp(4));
        return t;
    }

    private Button button(String label, int color, View.OnClickListener click) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(10));
        b.setBackground(bg);
        b.setOnClickListener(click);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(52));
        lp.topMargin = dp(10);
        b.setLayoutParams(lp);
        return b;
    }

    private EditText input(String hint, int type) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setInputType(type);
        e.setSingleLine(true);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        return e;
    }

    private LinearLayout card() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setPadding(dp(16), dp(14), dp(16), dp(16));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius(dp(14));
        bg.setStroke(dp(1), Color.rgb(227, 232, 240));
        c.setBackground(bg);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(14);
        c.setLayoutParams(lp);
        return c;
    }

    private void build() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.rgb(243, 246, 251));
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(22), dp(18), dp(30));
        scroll.addView(root);
        setContentView(scroll);

        root.addView(text("Bantay Tap", 26, NAVY, true));
        root.addView(text("The school gate screen, and the sender of the school's texts through this device's SIM cards. "
                + "By Kleis Technology.", 14, Color.rgb(90, 102, 122), false));

        LinearLayout status = card();
        status.addView(text("Sending texts", 13, Color.GRAY, true));
        statusText = text("", 18, NAVY, true);
        detailText = text("", 15, Color.rgb(60, 70, 90), false);
        status.addView(statusText);
        status.addView(detailText);
        toggleBtn = button("Stop sending", RED, v -> toggle());
        status.addView(toggleBtn);
        root.addView(status);

        LinearLayout gate = card();
        gate.addView(text("Gate screen", 17, NAVY, true));
        gate.addView(text("Students scan here. Connect the scanners to this tablet: USB through an OTG adapter, or "
                + "Bluetooth in keyboard (HID) mode. Both can be used at the same time. A Bluetooth scanner that pairs "
                + "but does not type is in serial mode: choose it below.", 14, Color.DKGRAY, false));
        gateBtn = button("Open the gate screen", BLUE, v -> openGate());
        gate.addView(gateBtn);
        gateStartBtn = button("", NAVY, v -> {
            prefs.setGateOnStart(!prefs.gateOnStart());
            refresh();
        });
        gate.addView(gateStartBtn);
        overlayBtn = button("Allow opening the gate after a restart", BLUE, v -> askOverlay());
        gate.addView(overlayBtn);
        sppBtn = button("", NAVY, v -> chooseSerialScanner());
        gate.addView(sppBtn);
        scanTest = text("Scanner test: scan a card now, on this screen. A scanner in keyboard mode shows its code here.",
                14, Color.DKGRAY, false);
        gate.addView(scanTest);
        root.addView(gate);

        LinearLayout setup = card();
        setup.addView(text("1. Allow what the app needs", 17, NAVY, true));
        setup.addView(text("Send SMS, see the SIM cards (phone), and show its notification.", 14, Color.DKGRAY, false));
        permBtn = button("Allow SMS, phone and notifications", BLUE, v -> askPermissions());
        setup.addView(permBtn);
        setup.addView(text("2. No battery limits", 17, NAVY, true));
        setup.addView(text("So the phone never stops the app. Also keep the phone on its charger.", 14, Color.DKGRAY, false));
        batteryBtn = button("Allow running without battery limits", BLUE, v -> askBattery());
        setup.addView(batteryBtn);
        root.addView(setup);

        LinearLayout pairCard = card();
        pairCard.addView(text("3. Pair with Bantay Tap", 17, NAVY, true));
        pairCard.addView(text("Pairing connects this device to the school computer's WiFi address. It is used for both "
                + "the gate screen and sending texts.", 14, Color.DKGRAY, false));
        pairCard.addView(text("In Bantay Tap on the school computer: Settings > Text messages > Android phones > Pair a phone. "
                + "Point this phone's Camera at the QR code and tap the link, or type the address and code here. "
                + "This phone must be on the school WiFi.", 14, Color.DKGRAY, false));
        hostIn = input("Address, like 192.168.1.20:8765", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        hostIn.setText(prefs.host().replace("http://", ""));
        codeIn = input("Pairing code (6 digits)", InputType.TYPE_CLASS_NUMBER);
        nameIn = input("Name of this phone, like Gate tablet", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_WORDS);
        nameIn.setText(prefs.name().isEmpty() ? Build.MODEL : prefs.name());
        pairCard.addView(hostIn);
        pairCard.addView(codeIn);
        pairCard.addView(nameIn);
        pairCard.addView(button("Pair", GREEN, v -> pair(hostIn.getText().toString(), codeIn.getText().toString())));
        pairMsg = text("", 15, NAVY, false);
        pairCard.addView(pairMsg);
        root.addView(pairCard);

        LinearLayout help = card();
        help.addView(text("Good to know", 17, NAVY, true));
        help.addView(text("• Mobile data can stay off: texts use the SIM's signal and load, and the app talks to Bantay Tap over WiFi.\n"
                + "• Put an unlimited-text promo on each SIM and register the SIM.\n"
                + "• Android may ask \"allow sending a large number of messages?\". Tick 'always allow' if shown, or do the one-time ADB step in the setup guide.\n"
                + "• Bantay Tap decides how fast each SIM sends. You can follow everything in Settings > Text messages.", 14,
                Color.DKGRAY, false));
        TextView ver = text("Version " + BuildConfigInfo.VERSION, 12, Color.GRAY, false);
        ver.setGravity(Gravity.END);
        help.addView(ver);
        root.addView(help);
    }

    private void refresh() {
        boolean paired = prefs.paired();
        Map<String, String> s = SmsService.snapshot(this);
        if (!paired) {
            statusText.setText("Not paired yet");
            statusText.setTextColor(RED);
        } else if (!SmsService.running) {
            statusText.setText("Stopped: no texts are sent");
            statusText.setTextColor(RED);
        } else if (System.currentTimeMillis() - SmsService.lastContact < 30000) {
            statusText.setText("Sending for " + (prefs.school().isEmpty() ? "Bantay Tap" : prefs.school()));
            statusText.setTextColor(GREEN);
        } else {
            statusText.setText("Trying to reach Bantay Tap...");
            statusText.setTextColor(Color.rgb(196, 120, 0));
        }
        String last = SmsService.lastContact == 0 ? "never"
                : DateFormat.getTimeInstance(DateFormat.SHORT).format(new Date(SmsService.lastContact));
        detailText.setText((paired ? "Bantay Tap: " + prefs.host() + "\n" : "")
                + "SIM cards: " + (s.get("sims").isEmpty() ? "checking..." : s.get("sims")) + "\n"
                + "Today: " + s.get("sent") + " sent, " + s.get("failed") + " failed\n"
                + "Last contact: " + last + "\n" + s.get("status"));
        toggleBtn.setVisibility(paired ? View.VISIBLE : View.GONE);
        toggleBtn.setText(SmsService.running ? "Stop sending" : "Start sending");
        ((GradientDrawable) toggleBtn.getBackground()).setColor(SmsService.running ? RED : GREEN);

        gateBtn.setEnabled(!prefs.host().isEmpty());
        gateBtn.setAlpha(prefs.host().isEmpty() ? 0.5f : 1f);
        gateStartBtn.setText(prefs.gateOnStart() ? "Opens by itself when the tablet starts: ON" : "Opens by itself when the tablet starts: OFF");
        ((GradientDrawable) gateStartBtn.getBackground()).setColor(prefs.gateOnStart() ? GREEN : Color.GRAY);
        sppBtn.setText(prefs.sppAddress().isEmpty() ? "Bluetooth scanner in serial mode: none"
                : "Bluetooth scanner in serial mode: " + prefs.sppName());
        boolean overlayOk = Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this);
        overlayBtn.setVisibility(prefs.gateOnStart() && !overlayOk ? View.VISIBLE : View.GONE);

        boolean perms = missingPermissions().isEmpty();
        permBtn.setText(perms ? "\u2713 Permissions allowed" : "Allow SMS, phone and notifications");
        ((GradientDrawable) permBtn.getBackground()).setColor(perms ? GREEN : BLUE);
        boolean free = batteryFree();
        batteryBtn.setText(free ? "\u2713 No battery limits" : "Allow running without battery limits");
        ((GradientDrawable) batteryBtn.getBackground()).setColor(free ? GREEN : BLUE);
    }

    // ---------- actions ----------

    // ---------- a Bluetooth scanner in serial (SPP) mode ----------

    private void chooseSerialScanner() {
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, 7);
            return;                                   // chosen again after the answer (onRequestPermissionsResult)
        }
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null) {
            alert("No Bluetooth", "This device has no Bluetooth.");
            return;
        }
        if (!adapter.isEnabled()) {
            alert("Bluetooth is off", "Turn on Bluetooth, pair the scanner in Settings > Bluetooth, then come back here.");
            return;
        }
        showPairedDevices(adapter);
    }

    @SuppressLint("MissingPermission")            // checked in chooseSerialScanner
    private void showPairedDevices(BluetoothAdapter adapter) {
        Set<BluetoothDevice> bonded;
        try {
            bonded = adapter.getBondedDevices();
        } catch (SecurityException e) {
            alert("Bluetooth permission", "Allow Bantay Tap to connect to Bluetooth devices, then try again.");
            return;
        }
        final List<String> names = new ArrayList<>(), addrs = new ArrayList<>();
        names.add("None (keyboard mode or USB scanners only)");
        addrs.add("");
        if (bonded != null) {
            for (BluetoothDevice d : bonded) {
                names.add((d.getName() == null ? "Unnamed" : d.getName()) + "  ·  " + d.getAddress());
                addrs.add(d.getAddress());
            }
        }
        if (addrs.size() == 1) {
            alert("No paired scanner", "Pair the scanner first in Settings > Bluetooth (its PIN is often 0000 or 1234), then come back here.");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Which device is the scanner?")
                .setItems(names.toArray(new String[0]), (dlg, i) -> {
                    String name = i == 0 ? "" : names.get(i).split("  ·  ")[0];
                    prefs.setSpp(addrs.get(i), name);
                    refresh();
                    if (i > 0) {
                        alert("Scanner chosen", name + " is read by the gate screen. Open the gate screen; it shows "
                                + "\"Scanner connected\" when the scanner is on. If it never connects, the scanner is in "
                                + "keyboard mode: choose None here and it types by itself.");
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void alert(String title, String message) {
        new AlertDialog.Builder(this).setTitle(title).setMessage(message).setPositiveButton("OK", null).show();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == 7 && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            chooseSerialScanner();
        }
        refresh();
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        if (getCurrentFocus() instanceof EditText) return super.dispatchKeyEvent(e);   // typing in the pairing boxes
        if (testKeys.feed(e)) return true;
        return super.dispatchKeyEvent(e);
    }

    private void openGate() {
        if (prefs.host().isEmpty()) {
            pairMsg.setTextColor(RED);
            pairMsg.setText("Pair with Bantay Tap first (step 3).");
            return;
        }
        startActivity(new Intent(this, GateActivity.class));
    }

    private void askOverlay() {
        try {
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
        } catch (Exception ignored) {
            // not offered on this device
        }
    }

    private void toggle() {
        if (SmsService.running) {
            prefs.setWanted(false);
            SmsService.stop(this);
        } else {
            prefs.setWanted(true);
            SmsService.start(this);
        }
        ui.postDelayed(this::refresh, 300);
    }

    private List<String> missingPermissions() {
        List<String> need = new ArrayList<>();
        String[] all = Build.VERSION.SDK_INT >= 33
                ? new String[]{Manifest.permission.SEND_SMS, Manifest.permission.READ_PHONE_STATE, Manifest.permission.POST_NOTIFICATIONS}
                : new String[]{Manifest.permission.SEND_SMS, Manifest.permission.READ_PHONE_STATE};
        for (String p : all) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) need.add(p);
        }
        return need;
    }

    private void askPermissions() {
        List<String> need = missingPermissions();
        if (!need.isEmpty()) requestPermissions(need.toArray(new String[0]), 1);
    }

    private boolean batteryFree() {
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        return pm == null || pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    private void askBattery() {
        if (batteryFree()) return;
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName())));
        } catch (Exception e) {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        }
    }

    private boolean handleLink(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"bantaytap".equals(data.getScheme())) return false;
        String host = data.getQueryParameter("h"), code = data.getQueryParameter("c");
        if (host != null) hostIn.setText(host.replace("http://", ""));
        if (code != null) codeIn.setText(code);
        if (host != null && code != null) pair(host, code);
        return true;
    }

    private void pair(String hostRaw, String codeRaw) {
        final String host = Net.cleanHost(hostRaw);
        final String code = codeRaw.replaceAll("[^0-9]", "");
        final String name = nameIn.getText().toString().trim();
        if (host.isEmpty() || code.length() != 6) {
            pairMsg.setTextColor(RED);
            pairMsg.setText("Type the address and the 6-digit code shown in Bantay Tap.");
            return;
        }
        pairMsg.setTextColor(NAVY);
        pairMsg.setText("Pairing...");
        new Thread(() -> {
            String result;
            boolean ok = false;
            try {
                JSONObject body = new JSONObject().put("code", code).put("name", name)
                        .put("model", Build.MANUFACTURER + " " + Build.MODEL);
                JSONObject answer = Net.post(host, "/api/smsapp/pair", "", body);
                prefs.pair(host, answer.getString("token"), answer.optString("school"), name);
                ok = true;
                result = "Paired with " + (answer.optString("school").isEmpty() ? "Bantay Tap" : answer.optString("school")) + ".";
            } catch (Net.ApiException e) {
                result = e.getMessage();
            } catch (Exception e) {
                result = "Cannot reach " + host + ". Check that this phone is on the school WiFi and that Bantay Tap is running.";
            }
            final String msg = result;
            final boolean done = ok;
            ui.post(() -> {
                pairMsg.setTextColor(done ? GREEN : RED);
                pairMsg.setText(msg);
                if (done) {
                    codeIn.setText("");
                    askPermissions();
                    SmsService.stop(this);
                    SmsService.start(this);
                }
                refresh();
            });
        }).start();
    }
}
