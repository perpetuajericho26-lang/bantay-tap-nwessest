package ph.kleis.bantaytapsms;

import android.os.Handler;
import android.os.Looper;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;

/**
 * Collects the keys a scanner in keyboard (HID) mode types, and hands on each whole code.
 * Keys from the on-screen keyboard are left alone.
 */
final class ScanKeys {
    interface Listener { void onCode(String code, String device); }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final StringBuilder buf = new StringBuilder();
    private final Listener listener;
    private String device = "";
    private final Runnable done = this::finish;

    ScanKeys(Listener listener) { this.listener = listener; }

    /** A key from a real keyboard device (a scanner), not the on-screen keyboard or a phone button. */
    static boolean fromScanner(KeyEvent e) {
        if (e.getDeviceId() == KeyCharacterMap.VIRTUAL_KEYBOARD) return false;
        InputDevice d = e.getDevice();
        if (d == null || d.isVirtual()) return false;
        int src = e.getSource();
        if ((src & InputDevice.SOURCE_KEYBOARD) != InputDevice.SOURCE_KEYBOARD
                && (src & InputDevice.SOURCE_GAMEPAD) != InputDevice.SOURCE_GAMEPAD) return false;
        switch (e.getKeyCode()) {
            case KeyEvent.KEYCODE_BACK: case KeyEvent.KEYCODE_HOME: case KeyEvent.KEYCODE_POWER:
            case KeyEvent.KEYCODE_VOLUME_UP: case KeyEvent.KEYCODE_VOLUME_DOWN: case KeyEvent.KEYCODE_VOLUME_MUTE:
            case KeyEvent.KEYCODE_MENU: case KeyEvent.KEYCODE_APP_SWITCH:
                return false;
            default:
                return true;
        }
    }

    /** Feed a key; returns true when it was taken. */
    boolean feed(KeyEvent e) {
        if (!fromScanner(e)) return false;
        InputDevice d = e.getDevice();
        device = d == null ? "" : d.getName();
        if (e.getAction() == KeyEvent.ACTION_MULTIPLE && e.getKeyCode() == KeyEvent.KEYCODE_UNKNOWN) {
            // some scanners send the whole code as one piece of text
            String chars = e.getCharacters();
            if (chars != null) {
                for (char c : chars.toCharArray()) add(c);
            }
            return true;
        }
        if (e.getAction() != KeyEvent.ACTION_DOWN) return true;
        int code = e.getKeyCode();
        if (code == KeyEvent.KEYCODE_ENTER || code == KeyEvent.KEYCODE_NUMPAD_ENTER || code == KeyEvent.KEYCODE_TAB) {
            finish();
            return true;
        }
        int ch = e.getUnicodeChar(e.getMetaState());
        if (ch > 0) add((char) ch);
        return true;
    }

    private void add(char c) {
        if (c == '\r' || c == '\n' || c == '\t') {
            finish();
            return;
        }
        if (c >= 32 && c < 127) buf.append(c);
        ui.removeCallbacks(done);
        ui.postDelayed(done, 150);                   // a scanner with no Enter at the end
    }

    private void finish() {
        ui.removeCallbacks(done);
        String code = buf.toString().trim();
        buf.setLength(0);
        if (code.length() >= 3) listener.onCode(code, device);
    }

    void stop() { ui.removeCallbacks(done); }
}
