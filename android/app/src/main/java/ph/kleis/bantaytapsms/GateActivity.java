package ph.kleis.bantaytapsms;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONObject;

/**
 * The gate screen of the school's Bantay Tap, full screen. Scanners connected to the tablet
 * (USB through OTG, or Bluetooth) type into it like a keyboard. It talks to the school computer
 * over the school WiFi; scans made while the WiFi is down are kept on the tablet with their time
 * and sent when it is back (the gate page does this).
 */
public class GateActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private WebView web;
    private Prefs prefs;
    private boolean triedCache = false;
    /** the gate page can take scans from the app (Bantay Tap 0.9.1 and newer) */
    private final ScanKeys keyScanner = new ScanKeys((code, device) -> sendScan(code));
    private SppScanner spp;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = new Prefs(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD);
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(12, 24, 48));
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);                    // keeps scans made while the WiFi is down
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        CookieManager.getInstance().setAcceptCookie(true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return false;                             // stay inside the app
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (!request.isForMainFrame()) return;
                if (!triedCache) {
                    // the school computer cannot be reached: show the last saved gate page,
                    // which keeps scans on the tablet until the connection is back
                    triedCache = true;
                    view.getSettings().setCacheMode(WebSettings.LOAD_CACHE_ONLY);
                    view.loadUrl(gateUrl());
                } else {
                    view.loadData(offlinePage(), "text/html", "utf-8");
                    ui.postDelayed(() -> load(), 15000);
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                view.getSettings().setCacheMode(WebSettings.LOAD_DEFAULT);   // live data from now on
                CookieManager.getInstance().flush();
                view.requestFocus();
            }
        });
        setContentView(web);
        hideBars();
        load();
        startSerialScanner();
    }

    // ---------- scanners in keyboard (HID) mode: read by the app, not only by the page ----------

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        if (keyScanner.feed(e)) return true;          // the page gets the whole code at once instead
        return super.dispatchKeyEvent(e);
    }

    private void sendScan(String code) {
        String js = "(function(c){if(typeof window.bantayScan!=='function'){return 'old';}"
                + "return window.bantayScan(c)?'ok':'busy';})(" + JSONObject.quote(code) + ")";
        web.evaluateJavascript(js, v -> {
            String r = v == null ? "" : v.replace("\"", "");
            if ("old".equals(r)) {
                Toast.makeText(this, "Scanned " + code + ", but the gate page cannot take it. Update Bantay Tap "
                        + "on the school computer to 0.9.1 or newer, then reopen the gate screen.", Toast.LENGTH_LONG).show();
            } else if ("busy".equals(r)) {
                Toast.makeText(this, "Scanned " + code + ". Close the window on the gate screen first, then scan again.",
                        Toast.LENGTH_SHORT).show();
            } else if (!"ok".equals(r)) {
                Toast.makeText(this, "Scanned " + code + ", but the gate page did not answer (" + r + "). "
                        + "Reopen the gate screen.", Toast.LENGTH_LONG).show();
            }
        });
    }

    // ---------- a Bluetooth scanner in serial (SPP) mode, chosen on the app's main screen ----------

    private void startSerialScanner() {
        String addr = prefs.sppAddress();
        if (addr.isEmpty()) return;
        spp = new SppScanner(addr, new SppScanner.Listener() {
            @Override
            public void onCode(String code) {
                ui.post(() -> sendScan(code));
            }

            @Override
            public void onState(boolean connected, String name) {
                ui.post(() -> Toast.makeText(GateActivity.this,
                        (connected ? "Scanner connected: " : "Scanner disconnected: ") + name, Toast.LENGTH_SHORT).show());
            }
        });
        spp.start();
    }

    private String gateUrl() {
        return prefs.host() + "/gate";
    }

    private void load() {
        triedCache = false;
        web.getSettings().setCacheMode(WebSettings.LOAD_DEFAULT);
        if (prefs.host().isEmpty()) {
            Toast.makeText(this, "Pair the app with Bantay Tap first.", Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        // sign this tablet in as a gate through its pairing, so nobody types a password
        new Thread(() -> {
            String token = prefs.gateToken();
            if (token.isEmpty() && prefs.paired()) {
                try {
                    JSONObject a = Net.post(prefs.host(), "/api/smsapp/gate", prefs.token(), new JSONObject());
                    token = a.optString("token");
                    prefs.setGateToken(token);
                } catch (Exception ignored) {
                    // offline or not paired: the gate page asks for an admin or guard sign-in instead
                }
            }
            final String t = token;
            ui.post(() -> {
                if (!t.isEmpty()) {
                    CookieManager.getInstance().setCookie(prefs.host(), "btg=" + t + "; Path=/; Max-Age=34560000");
                    CookieManager.getInstance().flush();
                }
                web.loadUrl(gateUrl());
                web.requestFocus();
            });
        }).start();
    }

    private String offlinePage() {
        return "<html><body style='background:#0C1830;color:#E8EEF8;font-family:sans-serif;display:flex;"
                + "align-items:center;justify-content:center;height:90vh;text-align:center'><div>"
                + "<h1>Cannot reach Bantay Tap</h1><p style='font-size:20px'>Check that this tablet is on the school WiFi "
                + "and that the school computer is on.<br>Trying again every 15 seconds...</p><p style='color:#8EA0BC'>"
                + prefs.host() + "</p></div></body></html>";
    }

    @SuppressWarnings("deprecation")
    private void hideBars() {
        web.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            hideBars();
            web.requestFocus();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onPause() {
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        new AlertDialog.Builder(this)
                .setTitle("Leave the gate screen?")
                .setMessage("Students cannot scan while the gate screen is closed.")
                .setPositiveButton("Leave", (d, w) -> finish())
                .setNegativeButton("Stay", null)
                .show();
    }

    @Override
    protected void onDestroy() {
        if (spp != null) spp.stop();
        keyScanner.stop();
        web.destroy();
        super.onDestroy();
    }
}
