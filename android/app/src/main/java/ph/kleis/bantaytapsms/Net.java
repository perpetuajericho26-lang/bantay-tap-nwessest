package ph.kleis.bantaytapsms;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Talks to Bantay Tap on the school computer over the school WiFi. */
final class Net {
    /** Bantay Tap answered with an error (wrong code, phone removed...). */
    static final class ApiException extends IOException {
        final int status;

        ApiException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private Net() {}

    static String cleanHost(String host) {
        String h = host == null ? "" : host.trim();
        if (h.isEmpty()) return h;
        if (!h.startsWith("http://") && !h.startsWith("https://")) h = "http://" + h;
        while (h.endsWith("/")) h = h.substring(0, h.length() - 1);
        if (h.endsWith("/app") || h.endsWith("/gate")) h = h.substring(0, h.lastIndexOf('/'));
        // the default Bantay Tap port, when only an address was typed
        String rest = h.substring(h.indexOf("//") + 2);
        if (!rest.contains(":")) h = h + ":8765";
        return h;
    }

    static JSONObject post(String host, String path, String token, JSONObject body) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(host + path).openConnection();
        c.setConnectTimeout(6000);
        c.setReadTimeout(15000);
        c.setRequestMethod("POST");
        c.setDoOutput(true);
        c.setUseCaches(false);
        c.setRequestProperty("Content-Type", "application/json");
        c.setRequestProperty("User-Agent", "BantayTapSMS/" + BuildConfigInfo.VERSION);
        if (token != null && !token.isEmpty()) c.setRequestProperty("Authorization", "Bearer " + token);
        byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(data.length);
        try {
            OutputStream out = c.getOutputStream();
            out.write(data);
            out.close();
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            String text = in == null ? "" : read(in);
            JSONObject json;
            try {
                json = text.isEmpty() ? new JSONObject() : new JSONObject(text);
            } catch (Exception e) {
                throw new ApiException(status, "Unexpected answer from " + host + ". Is this the Bantay Tap address?");
            }
            if (status >= 400) {
                throw new ApiException(status, json.optString("error", "Bantay Tap answered with error " + status));
            }
            return json;
        } finally {
            c.disconnect();
        }
    }

    private static String read(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int n;
        while ((n = in.read(chunk)) > 0) buf.write(chunk, 0, n);
        in.close();
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }
}
