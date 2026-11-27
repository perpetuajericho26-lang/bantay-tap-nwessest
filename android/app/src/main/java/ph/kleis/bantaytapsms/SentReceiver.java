package ph.kleis.bantaytapsms;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.telephony.SmsManager;

/** Android tells us here whether each text (or part of a long text) left the phone. */
public class SentReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        long id = intent.getLongExtra("id", -1);
        if (id < 0) return;
        int code = getResultCode();
        boolean ok = code == Activity.RESULT_OK;
        SmsService.partDone(context, id, ok, ok ? null : explain(code));
    }

    static String explain(int code) {
        switch (code) {
            case SmsManager.RESULT_ERROR_NO_SERVICE:
                return "No mobile signal on this SIM.";
            case SmsManager.RESULT_ERROR_RADIO_OFF:
                return "The phone's mobile radio is off (airplane mode?).";
            case SmsManager.RESULT_ERROR_NULL_PDU:
                return "The phone could not prepare the text.";
            case 5: // RESULT_ERROR_LIMIT_EXCEEDED
                return "Android's limit on texts per app was reached. See the setup guide (one-time ADB step).";
            case 6: // RESULT_ERROR_FDN_CHECK_FAILURE
                return "Blocked by the SIM's fixed dialing numbers setting.";
            case 7: // RESULT_ERROR_SHORT_CODE_NOT_ALLOWED
            case 8: // RESULT_ERROR_SHORT_CODE_NEVER_ALLOWED
                return "Texts to this number are not allowed.";
            case SmsManager.RESULT_ERROR_GENERIC_FAILURE:
                return "The network refused the text. Check the SIM's load or promo.";
            default:
                return "The phone could not send the text (error " + code + "). Check the SIM's load and signal.";
        }
    }
}
