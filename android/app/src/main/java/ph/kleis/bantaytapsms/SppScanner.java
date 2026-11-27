package ph.kleis.bantaytapsms;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothSocket;

import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.util.UUID;

/**
 * Reads a Bluetooth barcode scanner in serial mode (SPP): the mode where the scanner pairs with the
 * tablet but does not type. It connects to the chosen scanner, reads each code up to its line end,
 * and hands it on. If the scanner is off or out of range, it keeps trying every few seconds.
 */
final class SppScanner {
    interface Listener {
        void onCode(String code);
        void onState(boolean connected, String name);
    }

    private static final UUID SPP = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    private final String address;
    private final Listener listener;
    private volatile boolean running = true;
    private volatile BluetoothSocket socket;
    private Thread thread;

    SppScanner(String address, Listener listener) {
        this.address = address;
        this.listener = listener;
    }

    void start() {
        thread = new Thread(this::loop, "bantaytap-spp");
        thread.setDaemon(true);
        thread.start();
    }

    void stop() {
        running = false;
        closeQuietly();
        if (thread != null) thread.interrupt();
    }

    @SuppressLint("MissingPermission")   // MainActivity asks for the Bluetooth permission before a scanner is chosen
    private void loop() {
        boolean wasConnected = false;
        while (running) {
            String name = "";
            try {
                BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
                if (adapter == null || !adapter.isEnabled()) throw new IOException("Bluetooth is off");
                BluetoothDevice dev = adapter.getRemoteDevice(address);
                name = dev.getName() == null ? address : dev.getName();
                try { adapter.cancelDiscovery(); } catch (SecurityException ignored) { }
                socket = connect(dev);
                wasConnected = true;
                listener.onState(true, name);
                read(socket.getInputStream());
            } catch (IOException | SecurityException | IllegalArgumentException e) {
                // not reachable now: try again shortly
            }
            closeQuietly();
            if (wasConnected) {
                listener.onState(false, name);
                wasConnected = false;
            }
            sleep(4000);
        }
    }

    @SuppressLint("MissingPermission")
    private BluetoothSocket connect(BluetoothDevice dev) throws IOException {
        IOException last;
        try {
            BluetoothSocket s = dev.createRfcommSocketToServiceRecord(SPP);
            s.connect();
            return s;
        } catch (IOException e) {
            last = e;
        }
        try {
            BluetoothSocket s = dev.createInsecureRfcommSocketToServiceRecord(SPP);
            s.connect();
            return s;
        } catch (IOException e) {
            last = e;
        }
        try {
            // some cheap scanners only answer on channel 1
            Method m = dev.getClass().getMethod("createRfcommSocket", int.class);
            BluetoothSocket s = (BluetoothSocket) m.invoke(dev, 1);
            s.connect();
            return s;
        } catch (Exception e) {
            throw last;
        }
    }

    private void read(InputStream in) throws IOException {
        StringBuilder buf = new StringBuilder();
        long lastByte = 0;
        byte[] chunk = new byte[256];
        while (running) {
            if (in.available() == 0) {
                // a code with no line end: take it when the scanner has been quiet for a moment
                if (buf.length() > 0 && System.currentTimeMillis() - lastByte > 200) {
                    emit(buf);
                }
                sleep(20);
                continue;
            }
            int n = in.read(chunk);
            if (n < 0) throw new IOException("closed");
            lastByte = System.currentTimeMillis();
            for (int i = 0; i < n; i++) {
                char c = (char) (chunk[i] & 0xFF);
                if (c == '\r' || c == '\n' || c == '\t') {
                    emit(buf);
                } else if (c >= 32 && c < 127) {
                    buf.append(c);
                }
            }
        }
    }

    private void emit(StringBuilder buf) {
        String code = buf.toString().trim();
        buf.setLength(0);
        if (code.length() >= 3) listener.onCode(code);
    }

    private void closeQuietly() {
        BluetoothSocket s = socket;
        socket = null;
        if (s != null) {
            try { s.close(); } catch (IOException ignored) { }
        }
    }

    private static void sleep(long ms) {
        try { Thread.sleep(ms); } catch (InterruptedException ignored) { }
    }
}
