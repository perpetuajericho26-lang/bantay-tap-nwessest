"""Android phones and tablets as free text senders (the Bantay Tap SMS app).

The app on each phone asks this computer every few seconds, over the school WiFi, for texts to
send ("pull"), sends them through its SIM cards and reports back ("report"). Nothing goes
through the internet, so it keeps working when the internet is down.

This module decides which SIM sends what and when:
  - a random gap between texts on each SIM, shorter when many texts are waiting
  - a daily limit per SIM
  - a SIM that keeps failing is slowed down, then paused, and the admin is warned
  - quiet hours: only emergency texts are sent at night
  - emergency texts go first and skip the gap and the daily limit
  - network matching: Globe parents get texts from the Globe SIM, Smart parents from the Smart SIM
"""
import hashlib
import json
import random
import secrets
import time
from datetime import datetime, timedelta

from . import db

ONLINE_SECONDS = 60        # a phone that asked within this time is online
CLAIM_SECONDS = 120        # a text handed to a phone and not reported within this time is given out again
MATCH_WAIT_SECONDS = 120   # how long a text waits for a SIM on its own network before any SIM may take it
PAIR_MINUTES = 10
EMERGENCY = 1              # priority 0 and 1 are emergency texts
BUSY_QUEUE = 20            # with this many texts waiting, the shortest gap is used
MAX_ATTEMPTS = 3

# Philippine mobile prefixes. People can keep their number when they change network, so this is
# only a preference: a text still goes out from any SIM when no SIM of its network is free.
_GLOBE = set("0817 0905 0906 0915 0916 0917 0926 0927 0935 0936 0937 0945 0953 0954 0955 0956 0965 0966 "
             "0967 0975 0976 0977 0978 0979 0995 0996 0997".split())
_SMART = set("0813 0907 0908 0909 0910 0911 0912 0913 0914 0918 0919 0920 0921 0922 0923 0924 0925 0928 "
             "0929 0930 0931 0932 0933 0934 0938 0939 0940 0941 0942 0943 0944 0946 0947 0948 0949 0950 "
             "0951 0961 0963 0968 0969 0970 0973 0974 0981 0989 0998 0999".split())
_DITO = set("0895 0896 0897 0898 0991 0992 0993 0994".split())


def network_of_number(phone):
    """'globe', 'smart', 'dito' or '' for a number like +639171234567."""
    p = str(phone or "")
    if not p.startswith("+639") or len(p) != 13:
        return ""
    prefix = "0" + p[3:6]
    return "globe" if prefix in _GLOBE else "smart" if prefix in _SMART else "dito" if prefix in _DITO else ""


def network_of_carrier(name):
    n = " " + str(name or "").lower().replace("&", " ") + " "
    if "globe" in n or " tm " in n or "touch mobile" in n:
        return "globe"
    if "smart" in n or "tnt" in n or "talk n text" in n or " sun " in n or "sun cellular" in n:
        return "smart"
    if "dito" in n:
        return "dito"
    return ""


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _num(conn, key, default, low, high):
    try:
        return max(low, min(high, float(db.get(conn, key) or default)))
    except ValueError:
        return default


def settings(conn):
    lo = _num(conn, "sms_gap_min", 7, 2, 120)
    hi = max(lo, _num(conn, "sms_gap_max", 12, 2, 300))
    return {"gap_min": lo, "gap_max": hi,
            "daily_limit": int(_num(conn, "sms_daily_limit", 600, 1, 100000)),
            "pause_after": int(_num(conn, "sms_pause_after", 5, 1, 100)),
            "netmatch": db.get(conn, "sms_netmatch") != "0",
            "sticky": db.get(conn, "sms_sticky") != "0"}


# ---------- quiet hours (used by every sending mode) ----------

def _minutes(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def quiet_now(conn, now=None):
    """True during quiet hours, when only emergency texts are sent."""
    start, end = _minutes(db.get(conn, "sms_quiet_start")), _minutes(db.get(conn, "sms_quiet_end"))
    if start is None or end is None or start == end:
        return False
    now = now or datetime.now()
    t = now.hour * 60 + now.minute
    return (start <= t < end) if start < end else (t >= start or t < end)


def expire_stale(conn, now=None):
    """Texts that were not sent on the day they were made are dropped (except emergencies), so
    parents never get yesterday's "arrived at 6:52 AM" the next morning."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d 00:00:00")
    n = conn.execute("UPDATE sms_outbox SET status = 'expired', error = 'Not sent on the day it was made.' "
                     "WHERE status = 'queued' AND priority > ? AND created_at < ?", (EMERGENCY, today)).rowcount
    return n


def release_stale_claims(conn, now_ts=None):
    """Texts handed to a phone that never answered go back in the queue."""
    now_ts = now_ts or time.time()
    return conn.execute("UPDATE sms_outbox SET status = 'queued', device_id = NULL, sim_slot = NULL, claimed_at = NULL, "
                        "attempts = attempts + 1 WHERE status = 'sending' AND claimed_at < ?",
                        (now_ts - CLAIM_SECONDS,)).rowcount


# ---------- pairing ----------

def new_pair_code(conn, now_ts=None):
    code = f"{secrets.randbelow(10**6):06d}"
    db.put(conn, "sms_pair_code", _hash(code))
    db.put(conn, "sms_pair_expires", str((now_ts or time.time()) + PAIR_MINUTES * 60))
    return code


def pair(conn, code, name, model="", now=None):
    """Exchange a pairing code from the admin screen for a device token. Returns the token."""
    now = now or datetime.now()
    expected, expires = db.get(conn, "sms_pair_code"), float(db.get(conn, "sms_pair_expires") or 0)
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if not expected or len(code) != 6 or time.time() > expires or not secrets.compare_digest(_hash(code), expected):
        raise ValueError("The pairing code is wrong or has expired. Make a new one in Bantay Tap: "
                         "Settings > Text messages > Pair a phone.")
    db.put(conn, "sms_pair_code", "")                      # one use only
    token = secrets.token_urlsafe(32)
    name = (str(name or "").strip() or str(model or "").strip() or "Android phone")[:40]
    conn.execute("INSERT INTO sms_devices(name, model, token_hash, created_at, active) VALUES(?, ?, ?, ?, 1)",
                 (name, str(model or "")[:60], _hash(token), now.strftime("%Y-%m-%d %H:%M:%S")))
    db.add_log(conn, "admin", "sms_phone_paired", name, now)
    return token


def device_for(conn, token):
    if not token:
        return None
    return conn.execute("SELECT * FROM sms_devices WHERE token_hash = ? AND active = 1", (_hash(token),)).fetchone()


# ---------- the app asks for texts ----------

def _update_device(conn, dev, info, ip, now_ts, today):
    sims = []
    for s in (info.get("sims") or [])[:4]:
        try:
            slot = int(s.get("slot"))
        except (TypeError, ValueError):
            continue
        if not 0 <= slot <= 3:
            continue
        carrier = str(s.get("carrier") or "")[:40]
        sims.append(slot)
        row = conn.execute("SELECT * FROM sms_sims WHERE device_id = ? AND slot = ?", (dev["id"], slot)).fetchone()
        if row is None:
            conn.execute("INSERT INTO sms_sims(device_id, slot, carrier, network, day) VALUES(?, ?, ?, ?, ?)",
                         (dev["id"], slot, carrier, network_of_carrier(carrier), today))
        else:
            conn.execute("UPDATE sms_sims SET carrier = ?, network = ?, present = 1 WHERE device_id = ? AND slot = ?",
                         (carrier, network_of_carrier(carrier), dev["id"], slot))
    if info.get("sims") is not None:
        q = "UPDATE sms_sims SET present = 0 WHERE device_id = ?"
        if sims:
            q += " AND slot NOT IN (%s)" % ",".join(str(s) for s in sims)
        conn.execute(q, (dev["id"],))
    # a new day starts every SIM's count again
    conn.execute("UPDATE sms_sims SET day = ?, sent_today = 0, failed_today = 0 WHERE device_id = ? AND day <> ?",
                 (today, dev["id"], today))
    keep = {k: info.get(k) for k in ("battery", "charging", "app", "android", "wifi", "notice") if k in info}
    conn.execute("UPDATE sms_devices SET last_seen = ?, ip = ?, info = ? WHERE id = ?",
                 (now_ts, ip, json.dumps(keep)[:500], dev["id"]))


def _gap(cfg, waiting, fail_streak, rnd):
    share = min(1.0, waiting / BUSY_QUEUE)
    gap = cfg["gap_max"] - (cfg["gap_max"] - cfg["gap_min"]) * share
    gap *= rnd.uniform(0.85, 1.15)                          # people do not text at exact intervals
    gap = max(cfg["gap_min"], min(cfg["gap_max"], gap))
    if fail_streak >= 2:
        gap *= 2                                            # trouble: slow down
    return gap


def _online_networks(conn, now_ts, skip, limit, today):
    """Networks of the other SIMs that can send right now (online, not paused, under the daily limit)."""
    rows = conn.execute(
        "SELECT s.network, s.device_id, s.slot FROM sms_sims s JOIN sms_devices d ON d.id = s.device_id "
        "WHERE d.active = 1 AND d.last_seen > ? AND s.present = 1 AND s.paused_until < ? "
        "AND NOT (s.day = ? AND s.sent_today >= ?)",
        (now_ts - ONLINE_SECONDS, now_ts, today, limit)).fetchall()
    return {r["network"] for r in rows if r["network"] and (r["device_id"], r["slot"]) != skip}


# ---------- sticky sender: each parent always gets texts from the same SIM ----------

def _sim_sets(conn, now_ts, limit, today):
    """(SIMs that exist on an active phone, SIMs that can send right now)."""
    rows = conn.execute(
        "SELECT s.device_id, s.slot, s.network, d.last_seen, s.paused_until, s.day, s.sent_today "
        "FROM sms_sims s JOIN sms_devices d ON d.id = s.device_id WHERE d.active = 1 AND s.present = 1").fetchall()
    exists = {(r["device_id"], r["slot"]): r["network"] for r in rows}
    ready = {(r["device_id"], r["slot"]) for r in rows
             if r["last_seen"] > now_ts - ONLINE_SECONDS and r["paused_until"] < now_ts
             and not (r["day"] == today and r["sent_today"] >= limit)}
    return exists, ready


def _sticky_owner(conn, phone, exists, ready, netmatch, now):
    """The SIM this parent's texts come from. A new number goes to the SIM with the fewest parents
    (on the parent's network first, when network matching is on). Returns None if no SIM is ready."""
    row = conn.execute("SELECT device_id, slot FROM sms_sticky WHERE phone = ?", (phone,)).fetchone()
    if row is not None and (row["device_id"], row["slot"]) in exists:
        return (row["device_id"], row["slot"])
    if not ready:
        return None
    counts = {k: 0 for k in ready}
    for r in conn.execute("SELECT device_id, slot, COUNT(*) AS n FROM sms_sticky GROUP BY device_id, slot"):
        if (r["device_id"], r["slot"]) in counts:
            counts[(r["device_id"], r["slot"])] = r["n"]
    pool = list(counts)
    net = network_of_number(phone) if netmatch else ""
    if net and any(exists.get(k) == net for k in pool):
        pool = [k for k in pool if exists.get(k) == net]
    owner = min(pool, key=lambda k: (counts[k], k))
    conn.execute("INSERT OR REPLACE INTO sms_sticky(phone, device_id, slot, since) VALUES(?, ?, ?, ?)",
                 (phone, owner[0], owner[1], now.strftime("%Y-%m-%d %H:%M:%S")))
    return owner


def sticky_counts(conn):
    return {(r["device_id"], r["slot"]): r["n"] for r in conn.execute(
        "SELECT device_id, slot, COUNT(*) AS n FROM sms_sticky GROUP BY device_id, slot")}


def spread_again(conn):
    """Forget every parent's SIM, so they are split evenly again over the SIMs there are now
    (after adding a tablet). Parents may then get texts from a different number."""
    return conn.execute("DELETE FROM sms_sticky").rowcount


def pull(conn, dev, info, ip="", now=None, rnd=None):
    """Called by the app. Returns {'messages': [...], 'wait': seconds until it should ask again}."""
    now = now or datetime.now()
    now_ts = now.timestamp()
    rnd = rnd or random
    today = now.strftime("%Y-%m-%d")
    _update_device(conn, dev, info or {}, ip, now_ts, today)
    release_stale_claims(conn, now_ts)
    if db.get(conn, "sms_mode") != "android":
        return {"messages": [], "wait": 15, "note": "Bantay Tap is not set to send through phones."}
    expire_stale(conn, now)
    cfg = settings(conn)
    quiet = quiet_now(conn, now)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    due = ("status = 'queued' AND (next_try IS NULL OR next_try <= ?)" +
           (" AND priority <= %d" % EMERGENCY if quiet else ""))
    waiting = conn.execute("SELECT COUNT(*) FROM sms_outbox WHERE " + due, (stamp,)).fetchone()[0]
    out, next_wait = [], 10.0
    sims = conn.execute("SELECT * FROM sms_sims WHERE device_id = ? AND present = 1 ORDER BY slot",
                        (dev["id"],)).fetchall()
    if cfg["sticky"]:
        exists, ready = _sim_sets(conn, now_ts, cfg["daily_limit"], today)
    for sim in sims:
        if sim["paused_until"] > now_ts:
            continue
        if sim["paused_until"] and sim["fail_streak"] >= cfg["pause_after"]:
            # a pause has ended: try again carefully
            conn.execute("UPDATE sms_sims SET fail_streak = 2, paused_until = 0, paused_reason = '' "
                         "WHERE device_id = ? AND slot = ?", (dev["id"], sim["slot"]))
        candidates = conn.execute("SELECT * FROM sms_outbox WHERE " + due + " ORDER BY priority, id LIMIT ?",
                                  (stamp, 400 if cfg["sticky"] else 40)).fetchall()
        if not candidates:
            break
        urgent = candidates[0]["priority"] <= EMERGENCY
        if not urgent:
            if sim["next_at"] > now_ts:
                next_wait = min(next_wait, sim["next_at"] - now_ts)
                continue
            if sim["sent_today"] >= cfg["daily_limit"]:
                continue
        others = (_online_networks(conn, now_ts, (dev["id"], sim["slot"]), cfg["daily_limit"], today)
                  if cfg["netmatch"] else set())
        chosen = None
        for m in candidates:
            if m["priority"] > EMERGENCY and urgent:
                break                                       # emergencies first
            if cfg["sticky"] and not urgent:
                owner = _sticky_owner(conn, m["phone"], exists, ready, cfg["netmatch"], now)
                if owner is not None and owner != (dev["id"], sim["slot"]) and owner in ready:
                    continue                                # this parent's own SIM will send it
                chosen = m                                  # ours, or its SIM is off, paused or full today
                break
            net = network_of_number(m["phone"])
            age = now_ts - datetime.strptime(m["created_at"], "%Y-%m-%d %H:%M:%S").timestamp()
            if (cfg["netmatch"] and net and sim["network"] and net != sim["network"] and net in others
                    and age < MATCH_WAIT_SECONDS and not urgent):
                continue                                    # a SIM on the parent's network will take it
            chosen = m
            break
        if chosen is None:
            continue
        got = conn.execute("UPDATE sms_outbox SET status = 'sending', device_id = ?, sim_slot = ?, claimed_at = ? "
                           "WHERE id = ? AND status = 'queued'", (dev["id"], sim["slot"], now_ts, chosen["id"])).rowcount
        if not got:
            continue
        gap = 3.0 if urgent else _gap(cfg, waiting, sim["fail_streak"], rnd)
        conn.execute("UPDATE sms_sims SET next_at = ? WHERE device_id = ? AND slot = ?",
                     (now_ts + gap, dev["id"], sim["slot"]))
        next_wait = min(next_wait, gap)
        waiting -= 1
        out.append({"id": chosen["id"], "phone": chosen["phone"], "body": chosen["body"], "slot": sim["slot"]})
    return {"messages": out, "wait": round(max(2.0, min(10.0, next_wait)), 1)}


# ---------- the app reports what happened ----------

def report(conn, dev, results, now=None):
    now = now or datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    cfg = settings(conn)
    done = 0
    for r in (results or [])[:50]:
        try:
            mid = int(r.get("id"))
        except (TypeError, ValueError):
            continue
        row = conn.execute("SELECT * FROM sms_outbox WHERE id = ? AND device_id = ? AND status = 'sending'",
                           (mid, dev["id"])).fetchone()
        if row is None:
            continue
        slot = row["sim_slot"]
        sim = conn.execute("SELECT * FROM sms_sims WHERE device_id = ? AND slot = ?", (dev["id"], slot)).fetchone()
        label = f"phone:{dev['name']} SIM {(slot or 0) + 1}"
        if r.get("ok"):
            conn.execute("UPDATE sms_outbox SET status = 'sent', sent_at = ?, error = NULL, channel = ?, "
                         "attempts = attempts + 1 WHERE id = ?", (stamp, label[:60], mid))
            conn.execute("UPDATE sms_sims SET sent_today = sent_today + 1, fail_streak = 0, last_ok = ? "
                         "WHERE device_id = ? AND slot = ?", (stamp, dev["id"], slot))
            db.put(conn, "sms_last_error", "")
        else:
            error = (str(r.get("error") or "The phone could not send the text.")).strip()[:200]
            attempts = row["attempts"] + 1
            if attempts < MAX_ATTEMPTS:
                conn.execute("UPDATE sms_outbox SET status = 'queued', device_id = NULL, sim_slot = NULL, "
                             "claimed_at = NULL, attempts = ?, error = ?, next_try = ? WHERE id = ?",
                             (attempts, error, (now + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"), mid))
            else:
                conn.execute("UPDATE sms_outbox SET status = 'failed', sent_at = ?, error = ?, attempts = ?, "
                             "channel = ? WHERE id = ?", (stamp, error, attempts, label[:60], mid))
            streak = (sim["fail_streak"] if sim else 0) + 1
            conn.execute("UPDATE sms_sims SET fail_streak = ?, failed_today = failed_today + 1, last_error = ? "
                         "WHERE device_id = ? AND slot = ?", (streak, error, dev["id"], slot))
            db.put(conn, "sms_last_error", f"{now:%Y-%m-%d %H:%M} {label}: {error}"[:300])
            if streak >= cfg["pause_after"] and sim and not sim["paused_until"] > now.timestamp():
                reason = (f"Paused after {streak} failed texts in a row. Last error: {error} "
                          "Check the SIM's load or promo and its signal.")
                conn.execute("UPDATE sms_sims SET paused_until = ?, paused_reason = ? WHERE device_id = ? AND slot = ?",
                             (now.timestamp() + 30 * 60, reason[:300], dev["id"], slot))
                db.add_log(conn, "system", "sms_sim_paused", f"{label}: {error}", now)
        done += 1
    return {"ok": True, "saved": done}


# ---------- for the admin screen ----------

def overview(conn, now=None):
    now = now or datetime.now()
    now_ts = now.timestamp()
    devices = []
    parents = sticky_counts(conn)
    for d in conn.execute("SELECT * FROM sms_devices WHERE active = 1 ORDER BY id").fetchall():
        try:
            info = json.loads(d["info"] or "{}")
        except ValueError:
            info = {}
        sims = []
        for s in conn.execute("SELECT * FROM sms_sims WHERE device_id = ? AND present = 1 ORDER BY slot", (d["id"],)):
            today = s["day"] == now.strftime("%Y-%m-%d")
            sims.append({"slot": s["slot"], "carrier": s["carrier"], "network": s["network"],
                         "sent_today": s["sent_today"] if today else 0, "failed_today": s["failed_today"] if today else 0,
                         "paused": s["paused_until"] > now_ts, "reason": s["paused_reason"],
                         "last_error": s["last_error"] or "", "parents": parents.get((d["id"], s["slot"]), 0)})
        seen = d["last_seen"] or 0
        devices.append({"id": d["id"], "name": d["name"], "model": d["model"], "online": now_ts - seen < ONLINE_SECONDS,
                        "last_seen": datetime.fromtimestamp(seen).strftime("%Y-%m-%d %H:%M") if seen else "",
                        "battery": info.get("battery"), "charging": info.get("charging"), "app": info.get("app"),
                        "notice": info.get("notice") or "", "sims": sims})
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    waiting = conn.execute("SELECT COUNT(*) FROM sms_outbox WHERE status IN ('queued', 'sending') "
                           "AND (next_try IS NULL OR next_try <= ?)", (stamp,)).fetchone()[0]
    cfg = settings(conn)
    active = sum(1 for d in devices if d["online"] for s in d["sims"] if not s["paused"])
    per_sim = (cfg["gap_min"] + cfg["gap_max"]) / 2 if waiting < BUSY_QUEUE else cfg["gap_min"]
    eta = round(waiting * per_sim / active / 60) if active and waiting else None
    return {"devices": devices, "waiting": waiting, "active_sims": active, "eta_minutes": eta,
            "quiet": quiet_now(conn, now), "settings": cfg}


def resume(conn, device_id, slot):
    conn.execute("UPDATE sms_sims SET paused_until = 0, paused_reason = '', fail_streak = 0 "
                 "WHERE device_id = ? AND slot = ?", (device_id, slot))


def remove(conn, device_id):
    conn.execute("UPDATE sms_devices SET active = 0, token_hash = '' WHERE id = ?", (device_id,))
    conn.execute("DELETE FROM sms_sticky WHERE device_id = ?", (device_id,))     # its parents get another SIM
    conn.execute("UPDATE sms_outbox SET status = 'queued', device_id = NULL, sim_slot = NULL, claimed_at = NULL "
                 "WHERE status = 'sending' AND device_id = ?", (device_id,))


def any_online(conn, now_ts=None):
    now_ts = now_ts or time.time()
    return conn.execute("SELECT COUNT(*) FROM sms_devices WHERE active = 1 AND last_seen > ?",
                        (now_ts - ONLINE_SECONDS,)).fetchone()[0] > 0
