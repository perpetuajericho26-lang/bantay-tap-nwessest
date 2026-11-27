"""Text messages: an outbox in the database and a sender that empties it.

Sending modes, chosen in Settings > Text messages:
  simulate   nothing is sent; messages are marked "simulated" so you can see what would go out
  semaphore  Semaphore (semaphore.co), a Philippine SMS service; shows the school's sender name
  http       any other online SMS service that has a web API (iTexMo, M360, Movider, Twilio...)
  modem      a 4G LTE USB modem with a SIM, through AT commands (needs the pyserial package)

Online modes need internet. When the internet is down, messages stay in the outbox and are
retried with a growing wait, and can go out through the modem instead if fallback is on.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import db

MAX_LEN = 160
MAX_ATTEMPTS = 8
MODES = ("simulate", "semaphore", "http", "modem", "android")
SEMAPHORE_URL = "https://api.semaphore.co/api/v4/messages"


class TemporaryError(Exception):
    """The message could not go out now (no internet, service busy); try again later."""


class PermanentError(Exception):
    """The service refused the message; trying again will not help."""


def normalize_phone(text):
    """Accept 09XXXXXXXXX, 9XXXXXXXXX, 639XXXXXXXXX or +639XXXXXXXXX. Return +639XXXXXXXXX or ''."""
    digits = re.sub(r"\D", "", text or "")
    if len(digits) == 11 and digits.startswith("09"):
        return "+63" + digits[1:]
    if len(digits) == 10 and digits.startswith("9"):
        return "+63" + digits
    if len(digits) == 12 and digits.startswith("639"):
        return "+" + digits
    return ""


def sender_name(conn):
    """The name shown as the sender: Settings value, or the school name shortened.
    Phone networks allow 11 letters or digits."""
    name = db.get(conn, "sms_sender") or db.get(conn, "school_name")
    return clean_sender(name)


def clean_sender(name):
    return re.sub(r"[^A-Za-z0-9 ]", "", name or "").strip()[:11].strip()


def render(conn, template_key, **fields):
    template = db.get(conn, template_key)
    values = {"school": db.get(conn, "school_name"), "address": db.get(conn, "school_address"),
              "contact": db.get(conn, "emergency_contact")}
    values.update(fields)

    def repl(match):
        return str(values.get(match.group(1), ""))
    return re.sub(r"\{(\w+)\}", repl, template).strip()


def queue(conn, phone, body, kind, priority=5, now=None, sent_by=""):
    """Add a message to the outbox. Returns False when the phone number is not usable."""
    number = normalize_phone(phone)
    if not number or not body:
        return False
    created = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO sms_outbox(phone, body, kind, priority, created_at, sent_by) VALUES(?, ?, ?, ?, ?, ?)",
        (number, body, kind, priority, created, sent_by or ""))
    return True


def split_parts(body):
    return [body[i:i + MAX_LEN] for i in range(0, len(body), MAX_LEN)] or [""]


# ---------- online services ----------

def _http(url, data=None, method="POST", headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    req.add_header("User-Agent", "BantayTap/0.2")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")[:300]
        if exc.code == 429 or exc.code >= 500:
            raise TemporaryError(f"Service busy (HTTP {exc.code})")
        raise PermanentError(f"Refused (HTTP {exc.code}): {text}")
    except (urllib.error.URLError, OSError) as exc:
        raise TemporaryError(f"No internet or service unreachable: {getattr(exc, 'reason', exc)}")


class SemaphoreSender:
    def __init__(self, conn):
        self.apikey = db.get(conn, "semaphore_apikey").strip()
        self.sender = sender_name(conn)
        if not self.apikey:
            raise TemporaryError("Semaphore API key is not set in Settings > Text messages.")

    def send(self, phone, body):
        fields = {"apikey": self.apikey, "number": phone.lstrip("+"), "message": body}
        if self.sender:
            fields["sendername"] = self.sender
        status, text = _http(SEMAPHORE_URL, urllib.parse.urlencode(fields).encode(),
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            data = json.loads(text)
        except ValueError:
            raise PermanentError("Unexpected answer from Semaphore: " + text[:120])
        if isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("message_id"):
            if str(data[0].get("status", "")).lower() == "failed":
                raise PermanentError("Semaphore marked the message as failed")
            return "Semaphore #%s" % data[0]["message_id"]
        # errors come back as {"sendername": ["..."]} or similar
        raise PermanentError("Semaphore: " + text[:200])

    def close(self):
        pass


class HttpSender:
    """A configurable web API. Placeholders in the URL, body and headers:
    {phone} +639..., {phone63} 639..., {phone09} 09..., {message}, {sender}, {apikey}."""

    def __init__(self, conn):
        self.url = db.get(conn, "http_url").strip()
        self.method = (db.get(conn, "http_method") or "POST").upper()
        self.format = db.get(conn, "http_format") or "form"
        self.body = db.get(conn, "http_body")
        self.headers = db.get(conn, "http_headers")
        self.apikey = db.get(conn, "http_apikey")
        self.sender = sender_name(conn)
        if not self.url.startswith(("http://", "https://")):
            raise TemporaryError("The SMS service address (URL) is not set in Settings > Text messages.")

    def _fill(self, template, values, quote):
        def repl(m):
            v = values.get(m.group(1), m.group(0))
            return quote(v) if quote else v
        return re.sub(r"\{(\w+)\}", repl, template or "")

    def send(self, phone, body):
        values = {"phone": phone, "phone63": phone.lstrip("+"), "phone09": "0" + phone[3:],
                  "message": body, "sender": self.sender, "apikey": self.apikey}
        url = self._fill(self.url, values, urllib.parse.quote)
        headers = {}
        for line in self._fill(self.headers, values, None).splitlines():
            name, _, value = line.partition(":")
            if name.strip() and value.strip():
                headers[name.strip()] = value.strip()
        data = None
        if self.method == "POST":
            if self.format == "json":
                data = self._fill(self.body, values, lambda v: json.dumps(v)[1:-1]).encode()
                headers.setdefault("Content-Type", "application/json")
            else:
                data = self._fill(self.body, values, urllib.parse.quote_plus).encode()
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        status, text = _http(url, data, self.method, headers)
        if not 200 <= status < 300:
            raise PermanentError(f"HTTP {status}: {text[:150]}")
        # some services answer 200 even when they refuse, e.g. {"success": false, "error": "..."}
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        if isinstance(answer, dict) and (answer.get("success") is False or answer.get("ok") is False
                                         or str(answer.get("status", "")).lower() in ("failed", "error")):
            raise PermanentError("The service refused the text: " + text[:150])
        return text[:80]

    def close(self):
        pass


# ---------- GSM / LTE modem ----------

class ModemSender:
    """Sends through a USB modem with AT commands in text mode."""

    def __init__(self, port, baud):
        try:
            import serial  # pyserial; only needed in modem mode
        except ImportError:
            raise TemporaryError("pyserial is not installed (python -m pip install pyserial)")
        try:
            self.ser = serial.Serial(port, int(baud), timeout=2)
        except Exception as exc:
            raise TemporaryError(f"Modem not found on {port}: {exc}")
        self._command("AT")
        self._command("ATE0")
        self._command("AT+CMGF=1")

    def _read_until(self, markers, timeout):
        end = time.time() + timeout
        buf = b""
        while time.time() < end:
            buf += self.ser.read(self.ser.in_waiting or 1)
            text = buf.decode("latin-1", "replace")
            if "ERROR" in text:
                raise TemporaryError("Modem error: " + text.strip()[-80:])
            if any(m in text for m in markers):
                return text
        raise TemporaryError("Modem did not answer in time")

    def _command(self, cmd, timeout=5):
        self.ser.reset_input_buffer()
        self.ser.write((cmd + "\r").encode())
        return self._read_until(["OK"], timeout)

    def send(self, phone, body):
        for part in split_parts(body):
            self.ser.reset_input_buffer()
            self.ser.write(('AT+CMGS="%s"\r' % phone).encode())
            self._read_until([">"], 5)
            self.ser.write(part.encode("latin-1", "replace") + b"\x1a")
            self._read_until(["+CMGS", "OK"], 30)
        return "modem"

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


def make_sender(conn, mode):
    if mode == "semaphore":
        return SemaphoreSender(conn)
    if mode == "http":
        return HttpSender(conn)
    if mode == "modem":
        return ModemSender(db.get(conn, "modem_port"), db.get(conn, "modem_baud"))
    raise PermanentError("Unknown sending mode")


def _retry_at(attempts, now):
    wait = min(30, 2 ** max(0, attempts - 1))  # 1, 2, 4, 8, 16, 30 minutes
    return (now + timedelta(minutes=wait)).strftime("%Y-%m-%d %H:%M:%S")


def send_pending(conn, limit=10, now=None):
    """Send up to `limit` queued messages that are due, most urgent first.
    Returns how many were handled (sent, simulated or failed for good)."""
    from . import phones
    now = now or datetime.now()
    stamp_now = now.strftime("%Y-%m-%d %H:%M:%S")
    phones.expire_stale(conn, now)
    quiet = " AND priority <= %d" % phones.EMERGENCY if phones.quiet_now(conn, now) else ""
    rows = conn.execute(
        "SELECT * FROM sms_outbox WHERE status = 'queued' AND (next_try IS NULL OR next_try <= ?)" + quiet +
        " ORDER BY priority, id LIMIT ?", (stamp_now, limit)).fetchall()
    mode = db.get(conn, "sms_mode", "simulate")
    if mode == "android":
        # The phones fetch their own texts. Here only the backup service is used, for texts that
        # waited too long or when no phone is online.
        phones.release_stale_claims(conn)
        backup = db.get(conn, "sms_phone_fallback")
        if backup not in ("semaphore", "http", "modem") or not rows:
            return 0
        if phones.any_online(conn, now.timestamp()):
            try:
                after = max(1, int(db.get(conn, "sms_phone_fallback_after") or 10))
            except ValueError:
                after = 10
            cutoff = (now - timedelta(minutes=after)).strftime("%Y-%m-%d %H:%M:%S")
            rows = [r for r in rows if r["created_at"] <= cutoff]
        mode = backup
    if not rows:
        return 0
    if mode == "simulate":
        for row in rows:
            conn.execute("UPDATE sms_outbox SET status = 'simulated', sent_at = ?, channel = 'test' WHERE id = ?",
                         (stamp_now, row["id"]))
        return len(rows)

    fallback = db.get(conn, "sms_fallback") == "modem" and mode not in ("modem",) and \
        db.get(conn, "sms_mode") != "android"
    senders = {}

    def sender_for(m):
        if m not in senders:
            senders[m] = make_sender(conn, m)
        return senders[m]

    handled = 0
    try:
        for row in rows:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            channels = [mode] + (["modem"] if fallback else [])
            last_error, temporary = "", True
            for ch in channels:
                try:
                    sender_for(ch).send(row["phone"], row["body"])
                    conn.execute("UPDATE sms_outbox SET status = 'sent', sent_at = ?, error = NULL, channel = ?, "
                                 "attempts = attempts + 1 WHERE id = ?", (stamp, ch, row["id"]))
                    db.put(conn, "sms_last_error", "")
                    last_error = None
                    break
                except PermanentError as exc:
                    last_error, temporary = str(exc), False
                    break
                except TemporaryError as exc:
                    last_error = str(exc)
                    senders.pop(ch, None)
                except Exception as exc:  # anything unexpected: keep the gate running, retry later
                    last_error = str(exc)
                    senders.pop(ch, None)
            if last_error is None:
                handled += 1
                continue
            attempts = row["attempts"] + 1
            db.put(conn, "sms_last_error", f"{datetime.now():%Y-%m-%d %H:%M} {last_error}"[:300])
            if temporary and attempts < MAX_ATTEMPTS:
                conn.execute("UPDATE sms_outbox SET attempts = ?, next_try = ?, error = ? WHERE id = ?",
                             (attempts, _retry_at(attempts, now), last_error[:200], row["id"]))
                if any(w in last_error for w in ("internet", "not found", "pyserial", "not set", "Modem")):
                    break  # the rest would fail the same way; wait for the next round
            else:
                conn.execute("UPDATE sms_outbox SET status = 'failed', sent_at = ?, error = ?, attempts = ? "
                             "WHERE id = ?", (stamp, last_error[:200], attempts, row["id"]))
                handled += 1
    finally:
        for s in senders.values():
            s.close()
    return handled


def send_test(conn, phone):
    """Send one message right now with the current settings. Returns a short result text."""
    number = normalize_phone(phone)
    if not number:
        raise PermanentError("Enter a valid mobile number, like 09171234567.")
    mode = db.get(conn, "sms_mode", "simulate")
    body = f"{db.get(conn, 'school_name') or 'Bantay Tap'}: test message from Bantay Tap."
    if mode == "simulate":
        return "Test mode is on, so nothing was sent. Choose a sending mode first."
    if mode == "android":
        from . import phones
        queue(conn, number, body, "test", 0)
        if not phones.any_online(conn):
            return "Queued, but no phone is online. Open the Bantay Tap SMS app on the phone."
        return f"Handed to the phones for {number}. It should arrive within a minute."
    sender = make_sender(conn, mode)
    try:
        ref = sender.send(number, body)
    finally:
        sender.close()
    return f"Sent to {number} ({ref})."
