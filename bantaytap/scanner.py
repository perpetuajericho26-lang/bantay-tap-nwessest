"""Scanners.

Almost every barcode scanner and RFID reader, USB or Bluetooth, works as a keyboard: it types
the code and presses Enter. The gate screen catches that typing wherever the focus is, so
those need no setup at all.

Some scanners instead appear as a COM port (USB "virtual COM" mode, or Bluetooth "SPP" mode).
This module reads those, when Settings > Scanners > "Also read COM-port scanners" is on, and
hands each code to the gate the same way a typed scan is handled.
"""
import threading
import time
from collections import deque
from datetime import datetime

from . import db, rules


class Events:
    """Recent scan results, for the gate screen to show (it polls /api/gate/events)."""
    lock = threading.Lock()
    items = deque(maxlen=50)
    last_id = 0
    raw = deque(maxlen=20)      # last codes read, for the scanner test in Settings

    @classmethod
    def add(cls, result):
        with cls.lock:
            cls.last_id += 1
            cls.items.append((cls.last_id, result))
            return cls.last_id

    @classmethod
    def after(cls, n):
        with cls.lock:
            return [{"id": i, "result": r} for i, r in cls.items if i > n], cls.last_id

    @classmethod
    def note_raw(cls, source, code):
        with cls.lock:
            cls.raw.appendleft({"at": datetime.now().strftime("%H:%M:%S"), "source": source, "code": code})


def list_ports():
    """COM ports Windows knows about, with a description. Empty when pyserial is missing."""
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        return None
    out = []
    for p in sorted(lp.comports(), key=lambda p: p.device):
        out.append({"port": p.device, "description": p.description or "",
                    "hwid": p.hwid or "", "bluetooth": "bluetooth" in (p.description + p.hwid).lower()
                    or "BTHENUM" in (p.hwid or "")})
    return out


class SerialReader(threading.Thread):
    """Keeps the configured COM-port scanners open and reads codes from them."""

    def __init__(self, db_path, on_code):
        super().__init__(daemon=True)
        self.db_path, self.on_code = db_path, on_code
        self.stop_flag = threading.Event()
        self.open = {}          # port -> serial object
        self.status = "off"

    def wanted(self, conn):
        if db.get(conn, "scanner_serial") != "1":
            return [], 9600
        baud = int(db.get(conn, "scanner_baud") or 9600)
        setting = (db.get(conn, "scanner_port") or "auto").strip()
        modem = db.get(conn, "modem_port").strip().upper() if db.get(conn, "sms_mode") == "modem" \
            or db.get(conn, "sms_fallback") == "modem" else ""
        if setting.lower() == "auto":
            ports = [p["port"] for p in (list_ports() or [])]
        else:
            ports = [p.strip() for p in setting.split(",") if p.strip()]
        return [p for p in ports if p.upper() != modem], baud

    def run(self):
        conn = db.connect(self.db_path)
        buffers = {}
        next_check = 0
        while not self.stop_flag.is_set():
            if time.time() >= next_check:
                next_check = time.time() + 5
                try:
                    self.sync(conn)
                except Exception as exc:
                    self.status = f"error: {exc}"
            if not self.open:
                self.stop_flag.wait(1)
                continue
            for port, ser in list(self.open.items()):
                try:
                    data = ser.read(ser.in_waiting or 0) if ser.in_waiting else b""
                except Exception as exc:
                    self.status = f"{port} disconnected: {exc}"
                    self._close(port)
                    continue
                buf, last = buffers.get(port, (b"", 0))
                if data:
                    buf += data
                    last = time.time()
                parts = buf.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
                buf = parts.pop()
                # scanners without an end character: treat a 150 ms pause as the end
                if buf and time.time() - last > 0.15:
                    parts.append(buf)
                    buf = b""
                buffers[port] = (buf, last)
                for part in parts:
                    code = rules.clean_code(part.decode("latin-1", "replace"))
                    if code:
                        Events.note_raw(port, code)
                        try:
                            self.on_code(conn, code, port)
                        except Exception as exc:
                            self.status = f"error handling a scan: {exc}"
            time.sleep(0.03)
        for port in list(self.open):
            self._close(port)

    def sync(self, conn):
        ports, baud = self.wanted(conn)
        for port in list(self.open):
            if port not in ports:
                self._close(port)
        if not ports:
            self.status = "off" if db.get(conn, "scanner_serial") != "1" else "on, no COM port found"
            return
        try:
            import serial
        except ImportError:
            self.status = "pyserial is not installed"
            return
        for port in ports:
            if port in self.open:
                continue
            try:
                self.open[port] = serial.Serial(port, baud, timeout=0)
            except Exception:
                pass  # busy or not a scanner; tried again in 5 seconds
        self.status = "reading " + (", ".join(self.open) if self.open else "nothing yet (ports busy or unplugged)")

    def _close(self, port):
        ser = self.open.pop(port, None)
        if ser:
            try:
                ser.close()
            except Exception:
                pass
