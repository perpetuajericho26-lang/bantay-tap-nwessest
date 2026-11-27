package ph.kleis.bantaytapsms;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.provider.Settings;

/** Starts sending again after the phone restarts or the app is updated. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        Prefs p = new Prefs(context);
        if (p.paired() && p.wanted()) {
            try {
                SmsService.start(context);
            } catch (Exception ignored) {
                // some phones block starting at boot until the app is opened once
            }
        }
        // Android lets an app open a screen after a restart only with "display over other apps"
        if (p.gateOnStart() && !p.host().isEmpty()
                && (Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(context))) {
            try {
                Intent gate = new Intent(context, GateActivity.class);
                gate.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                context.startActivity(gate);
            } catch (Exception ignored) {
                // opened by hand instead
            }
        }
    }
}
