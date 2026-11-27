package ph.kleis.bantaytapsms;

import android.content.Context;
import android.content.SharedPreferences;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** Small settings store: which Bantay Tap this phone is paired with, and today's counts. */
final class Prefs {
    private final SharedPreferences p;

    Prefs(Context c) {
        p = c.getApplicationContext().getSharedPreferences("bantaytap", Context.MODE_PRIVATE);
    }

    String host() { return p.getString("host", ""); }
    String token() { return p.getString("token", ""); }
    String school() { return p.getString("school", ""); }
    String name() { return p.getString("name", ""); }
    boolean paired() { return !host().isEmpty() && !token().isEmpty(); }
    boolean wanted() { return p.getBoolean("wanted", true); }

    void pair(String host, String token, String school, String name) {
        p.edit().remove("gate").putString("host", host).putString("token", token).putString("school", school)
                .putString("name", name).putBoolean("wanted", true).apply();
    }

    void unpair() {
        p.edit().remove("token").remove("gate").putBoolean("wanted", false).apply();
    }

    String gateToken() { return p.getString("gate", ""); }
    void setGateToken(String t) { p.edit().putString("gate", t).apply(); }
    /** open the gate screen when the app starts and after the tablet restarts */
    boolean gateOnStart() { return p.getBoolean("gateOnStart", false); }
    void setGateOnStart(boolean on) { p.edit().putBoolean("gateOnStart", on).apply(); }

    /** a Bluetooth scanner in serial (SPP) mode, read by the gate screen; empty = none */
    String sppAddress() { return p.getString("sppAddr", ""); }
    String sppName() { return p.getString("sppName", ""); }
    void setSpp(String address, String name) { p.edit().putString("sppAddr", address).putString("sppName", name).apply(); }

    void setWanted(boolean on) { p.edit().putBoolean("wanted", on).apply(); }
    void setSchool(String school) { p.edit().putString("school", school).apply(); }

    static String today() {
        return new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date());
    }

    int sentToday() { return today().equals(p.getString("day", "")) ? p.getInt("sent", 0) : 0; }
    int failedToday() { return today().equals(p.getString("day", "")) ? p.getInt("failed", 0) : 0; }

    synchronized void count(boolean ok) {
        String day = today();
        int sent = sentToday(), failed = failedToday();
        if (ok) sent++; else failed++;
        p.edit().putString("day", day).putInt("sent", sent).putInt("failed", failed).apply();
    }
}
