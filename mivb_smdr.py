#!/usr/bin/env python3
"""
mivb_smdr.py - Call history collector and reporter for Mitel MiVoice Business (MiVB).

MiVB streams SMDR (Station Message Detail Recording) records over TCP socket 1752.
The controller is the server; this script connects to it as a client, keeps the
connection up, saves every raw record, parses it into a SQLite database, and
produces CSV exports and an HTML call report.

Field positions come from the MiVB System Administration Tool help
("SMDR - Summary of Fields Tables" and "SMDR Extended Reporting").

Python 3.8+ standard library only. No third-party packages.

Commands
  collect   Connect to one or more MiVB controllers and record calls (runs forever)
  rawtest   Connect and print records to the screen (like telnet to port 1752)
  parse     Parse one record you paste in, to check the layout setting
  import    Load saved raw log files into the database (re-parse / backfill)
  export    Export calls to CSV for a date range
  report    Build an HTML call report for a date range

Run "python mivb_smdr.py <command> -h" for options.
"""

import argparse
import base64
import configparser
import csv
import datetime as dt
import hashlib
import html
import http.server
import io
import json
import logging
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.8.0"
DEFAULT_PORT = 1752

# --------------------------------------------------------------------------------------
# Record layouts (1-based, inclusive column numbers, exactly as in the MiVB help tables)
# --------------------------------------------------------------------------------------

def build_layout(name, extended_tta=False, meter_pulses=False):
    """Return {field: (first_col, last_col)} for the SMDR Options in force."""
    if name == "standard":
        L = {
            "long_call": (1, 1), "date": (2, 6), "start_time": (8, 13), "duration": (15, 22),
            "calling": (24, 27),
            "attendant": (28, 28) if extended_tta else (29, 29),
            "time_to_answer": (29, 32) if extended_tta else (30, 32),
            "digits_dialed": (34, 54) if meter_pulses else (34, 59),
            "completion": (60, 60), "speed_fwd": (61, 61), "called": (62, 65),
            "xfer_conf": (66, 66), "third_party": (68, 71), "account_code": (73, 84),
            "route_opt": (85, 85), "system_id": (86, 88), "mlpp": (90, 90),
            "ani": (92, 101), "dnis": (103, 112),
            "call_id": (114, 121), "call_seq": (122, 122), "assoc_call_id": (124, 131),
        }
        if meter_pulses:
            L["meter_pulses"] = (55, 59)
    elif name == "extended":  # Extended Digit Length
        L = {
            "long_call": (1, 1), "date": (2, 6), "start_time": (8, 13), "duration": (15, 24),
            "calling": (26, 32),
            "attendant": (33, 33) if extended_tta else (34, 34),
            "time_to_answer": (34, 37) if extended_tta else (35, 37),
            "digits_dialed": (39, 59) if meter_pulses else (39, 64),
            "completion": (65, 65), "speed_fwd": (66, 66), "called": (67, 73),
            "xfer_conf": (74, 74), "third_party": (76, 82), "account_code": (84, 95),
            "route_opt": (96, 96), "system_id": (97, 99), "mlpp": (101, 101),
            "ani": (103, 112), "dnis": (114, 120),
            "call_id": (122, 129), "call_seq": (130, 130), "assoc_call_id": (132, 139),
        }
        if meter_pulses:
            L["meter_pulses"] = (60, 64)
    elif name == "er1":  # SMDR Extended Reporting Level 1 (requires Ext Digit Length + Ext TTA + OLI)
        L = {
            "long_call": (1, 1), "date": (2, 6), "start_time": (8, 13), "duration": (15, 24),
            "calling": (26, 32), "attendant": (33, 33), "time_to_answer": (34, 37),
            "digits_dialed": (39, 59) if meter_pulses else (39, 64),
            "completion": (65, 65), "speed_fwd": (66, 66), "called": (67, 73),
            "ldn_called": (75, 81), "xfer_conf": (82, 82), "third_party": (84, 90),
            "account_code": (92, 103), "route_opt": (104, 104), "system_id": (105, 107),
            "mlpp": (109, 109), "ani": (111, 130), "dnis": (132, 141), "suite_id": (143, 149),
            "call_id": (151, 158), "call_seq": (160, 160), "assoc_call_id": (162, 169),
        }
        if meter_pulses:
            L["meter_pulses"] = (60, 64)
    elif name == "er2":  # Extended Reporting Level 1 + Level 2 (start time to the second)
        L = {
            "long_call": (1, 1), "date": (2, 6), "start_time": (8, 16), "duration": (18, 27),
            "calling": (29, 35), "attendant": (36, 36), "time_to_answer": (37, 40),
            "digits_dialed": (42, 62) if meter_pulses else (42, 67),
            "completion": (68, 68), "speed_fwd": (69, 69), "called": (70, 76),
            "ldn_called": (78, 84), "xfer_conf": (85, 85), "third_party": (87, 93),
            "account_code": (95, 106), "route_opt": (107, 107), "system_id": (108, 110),
            "mlpp": (112, 112), "ani": (114, 133), "dnis": (135, 144), "suite_id": (146, 152),
            "call_id": (154, 161), "call_seq": (163, 163), "assoc_call_id": (165, 172),
            "tbct_id": (174, 179), "calling_hotdesk": (181, 187), "called_hotdesk": (189, 195),
            "calling_location": (197, 201), "called_location": (203, 207),
        }
        if meter_pulses:
            L["meter_pulses"] = (63, 67)
    else:
        raise ValueError("Unknown layout '%s' (use standard, extended, er1, er2 or auto)" % name)
    return L


def detect_layout(line):
    """Guess the layout from where the colons in the Duration field sit."""
    s = line.rstrip("\r\n")
    def at(col):  # 1-based
        return s[col - 1] if len(s) >= col else ""
    if at(10) == ":" and at(13) == ":" and at(22) == ":" and at(25) == ":":
        return "er2"
    if at(19) == ":" and at(22) == ":":
        return "er1" if len(s.rstrip()) > 140 else "extended"
    if at(17) == ":" and at(20) == ":":
        return "standard"
    return None


# --------------------------------------------------------------------------------------
# Parsing and normalising
# --------------------------------------------------------------------------------------

TRUNK_RE = re.compile(r"^[TX]\d+$")
ATT_RE = re.compile(r"^AT{1,2}\d+$")
UNANSWERED_STATUS = {"B", "E", "O", "D", "S", "U"}

DB_COLUMNS = [
    "id", "received_at", "source_host", "layout", "call_start", "call_date", "start_time_raw",
    "duration_sec", "duration_raw", "long_call", "calling", "called", "third_party",
    "direction", "trunk", "extension", "time_to_answer_sec", "unanswered", "attendant",
    "digits_dialed", "meter_pulses", "completion", "speed_fwd", "xfer_conf", "ldn_called",
    "account_code", "route_opt", "system_id", "mlpp", "ani", "dnis", "suite_id",
    "call_id", "call_seq", "assoc_call_id", "tbct_id", "calling_hotdesk", "called_hotdesk",
    "calling_location", "called_location", "raw", "raw_hash",
]


def slice_fields(line, layout):
    out = {}
    for name, (a, b) in layout.items():
        out[name] = line[a - 1:b].strip() if len(line) >= a else ""
    return out


def party_kind(p):
    if not p:
        return ""
    if TRUNK_RE.match(p):
        return "trunk"
    if ATT_RE.match(p) or p.startswith("ATT"):
        return "attendant"
    return "station"


def parse_duration(s):
    m = re.match(r"^(\d+):(\d{2}):(\d{2})$", s)
    if not m:
        return None
    h, mi, se = map(int, m.groups())
    return h * 3600 + mi * 60 + se


def parse_start(date_s, time_s, received_at, clock):
    """Return (datetime or None). SMDR has no year, so take it from the receive time."""
    dm = re.match(r"^(\d{2})/(\d{2})$", date_s)
    tm = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([PpAa]?)$", time_s)
    if not dm or not tm:
        return None
    month, day = int(dm.group(1)), int(dm.group(2))
    hh, mm = int(tm.group(1)), int(tm.group(2))
    ss = int(tm.group(3) or 0)
    pm = tm.group(4).upper() == "P"
    if pm and hh < 12:
        hh += 12
    elif clock == 12 and not pm and hh == 12:
        hh = 0
    year = received_at.year
    try:
        d = dt.datetime(year, month, day, hh, mm, ss)
    except ValueError:
        return None
    # A record dated in the "future" belongs to last year (calls around New Year).
    if d - received_at > dt.timedelta(days=2):
        try:
            d = d.replace(year=year - 1)
        except ValueError:
            return None
    return d


def parse_record(line, layout_name="auto", extended_tta=False, meter_pulses=False,
                 clock=24, received_at=None, source_host=""):
    """Parse one SMDR line. Returns a dict ready for the database, or None for non-call lines."""
    raw = line.rstrip("\r\n").replace("\x00", "").replace("\x0c", "")
    if not raw.strip():
        return None
    received_at = received_at or dt.datetime.now().replace(microsecond=0)

    if "CLOCK MALFUNCTION" in raw:
        logging.warning("Controller reported CLOCK MALFUNCTION: %s", raw)

    name = layout_name
    if name == "auto":
        name = detect_layout(raw)
        if name is None:
            return None  # not a call record (banner, blank, etc.)
        if name in ("er1", "er2"):
            extended_tta = True
    f = slice_fields(raw, build_layout(name, extended_tta, meter_pulses))

    if not re.match(r"^\d{2}/\d{2}$", f.get("date", "")):
        return None

    start = parse_start(f["date"], f["start_time"], received_at, clock)
    dur = parse_duration(f["duration"])
    tta_raw = f.get("time_to_answer", "")
    tta = int(tta_raw) if tta_raw.isdigit() else None
    completion = f.get("completion", "")

    calling, called = f.get("calling", ""), f.get("called", "")
    ck, dk = party_kind(calling), party_kind(called)
    if ck == "trunk" and dk == "trunk":
        direction, trunk, ext = "tandem", calling, f.get("third_party", "")
    elif ck == "trunk":
        direction, trunk, ext = "inbound", calling, called
    elif dk == "trunk":
        direction, trunk, ext = "outbound", called, calling
    else:
        direction, trunk, ext = "internal", "", calling

    unanswered = 1 if ("*" in tta_raw or completion in UNANSWERED_STATUS) else 0

    rec = {k: f.get(k, "") for k in (
        "long_call", "calling", "called", "third_party", "attendant", "digits_dialed",
        "meter_pulses", "completion", "speed_fwd", "xfer_conf", "ldn_called", "account_code",
        "route_opt", "system_id", "mlpp", "ani", "dnis", "suite_id", "call_id", "call_seq",
        "assoc_call_id", "tbct_id", "calling_hotdesk", "called_hotdesk", "calling_location",
        "called_location")}
    rec.update({
        "received_at": received_at.isoformat(sep=" "),
        "source_host": source_host,
        "layout": name + ("+ett" if extended_tta and name in ("standard", "extended") else ""),
        "call_start": start.isoformat(sep=" ") if start else None,
        "call_date": start.date().isoformat() if start else None,
        "start_time_raw": f["start_time"],
        "duration_sec": dur,
        "duration_raw": f["duration"],
        "direction": direction,
        "trunk": trunk,
        "extension": ext,
        "time_to_answer_sec": tta,
        "unanswered": unanswered,
        "raw": raw,
        "raw_hash": hashlib.sha1((received_at.isoformat() + "|" + source_host + "|" + raw)
                                 .encode("utf-8", "replace")).hexdigest(),
    })
    return rec


# --------------------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    %s,
    UNIQUE(raw_hash)
);
CREATE INDEX IF NOT EXISTS ix_calls_date ON calls(call_date);
CREATE INDEX IF NOT EXISTS ix_calls_ext ON calls(extension);
CREATE INDEX IF NOT EXISTS ix_calls_callid ON calls(call_id);
""" % ",\n    ".join("%s TEXT" % c if c not in ("duration_sec", "time_to_answer_sec", "unanswered")
                    else "%s INTEGER" % c for c in DB_COLUMNS[1:])


class Store:
    def __init__(self, path, queue_webhook=False):
        self.lock = threading.Lock()
        self.queue_webhook = queue_webhook
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.executescript(QUEUE_SCHEMA)
        self.db.commit()

    def insert(self, rec):
        cols = DB_COLUMNS[1:]
        with self.lock:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO calls (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
                [rec.get(c) for c in cols])
            if cur.rowcount and self.queue_webhook:
                self.db.execute("INSERT OR IGNORE INTO webhook_queue (call_rowid, queued_at) VALUES (?, ?)",
                                (cur.lastrowid, rec.get("received_at")))
            self.db.commit()
            return cur.rowcount


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------

SAMPLE_CONFIG = """\
; mivb_smdr.ini - settings for mivb_smdr.py

[collector]
; One or more MiVB controllers, comma separated (each cluster element sends its own SMDR).
hosts = 10.10.10.10
port = 1752
; Where the database, raw logs and collector log are written.
data_dir = ./smdr_data
; Seconds to wait before reconnecting after the link drops (doubles up to 300).
reconnect_seconds = 10
; Warn in the log if no records arrive for this many minutes (0 = off).
idle_warning_minutes = 120
; Customer / site name shown on the search page and reports.
site_name =
; Delete calls and raw logs older than this many days (0 = keep forever).
retention_days = 365
; Used by the "run" command (Docker): web and/or sheets. Empty = decide from the settings.
features =

[format]
; Must match the SMDR Options form on the controller.
; auto      = detect from each record (works for standard / extended / er1 / er2)
; standard  = Extended Digit Length = No
; extended  = Extended Digit Length = Yes
; er1       = SMDR Extended Reporting Level 1 = Yes
; er2       = SMDR Extended Reporting Level 1 and Level 2 = Yes
layout = auto
; "Extended Time To Answer" option (always on with er1 / er2).
extended_time_to_answer = no
; "Report Meter Pulses" option.
meter_pulses = no
; 24 if "Twenty-Four Hour Time Reporting" = Yes, otherwise 12.
clock = 24

[voicemail]
; Voicemail pilot / hunt group numbers, comma separated (e.g. 4400).
pilots =
; Voicemail port extensions: single numbers and ranges, comma separated (e.g. 4401-4416).
ports =

[web]
; Call search page:  python mivb_smdr.py serve   then browse to http://<this-pc>:8080
listen = 0.0.0.0
port = 8080
; Set both to require a login (strongly recommended - call history is sensitive).
username =
password =
; Most rows shown on the search page (CSV export is not limited).
max_results = 1000

[webhook]
; Send calls to a Google Sheet (Apps Script web app URL ending in /exec), or to any JSON webhook.
; Leave url empty to turn this off.
url =
; auto = google_sheets when the URL is a script.google.com web app, otherwise generic
target = auto
; Google Sheets: must match SHARED_SECRET in the Apps Script
secret =
; per_call  = send within a few seconds of each call ending
; batch     = send everything waiting every interval_minutes
; schedule  = send only at the times listed (24h, comma separated)
mode = batch
interval_minutes = 1
times = 12:00, 17:30
; Most calls in one POST, and most POSTs (workflow runs) per hour. 0 = no limit.
max_batch = 200
max_posts_per_hour = 60
; Which calls to send: any of inbound, outbound, internal, tandem
directions = inbound, outbound, internal
; yes = only send missed calls (no answer / forwarded to voicemail / busy)
missed_only = no
; Extra HTTP headers, separated by |   e.g.  X-Api-Key: abc123 | X-Other: value
headers =
timeout_seconds = 20
"""


ENV_MAP = {
    # environment variable: (section, key)   - used by the Docker container (.env file)
    "MIVB_CONTROLLER": ("collector", "hosts"),
    "SMDR_PORT": ("collector", "port"),
    "DATA_DIR": ("collector", "data_dir"),
    "RECONNECT_SECONDS": ("collector", "reconnect_seconds"),
    "IDLE_WARNING_MINUTES": ("collector", "idle_warning_minutes"),
    "SITE_NAME": ("collector", "site_name"),
    "RETENTION_DAYS": ("collector", "retention_days"),
    "FEATURES": ("collector", "features"),
    "SMDR_LAYOUT": ("format", "layout"),
    "SMDR_EXTENDED_TTA": ("format", "extended_time_to_answer"),
    "SMDR_METER_PULSES": ("format", "meter_pulses"),
    "SMDR_CLOCK": ("format", "clock"),
    "VM_PILOTS": ("voicemail", "pilots"),
    "VM_PORTS": ("voicemail", "ports"),
    "WEB_USER": ("web", "username"),
    "WEB_PASSWORD": ("web", "password"),
    "WEB_PORT": ("web", "port"),
    "WEB_MAX_RESULTS": ("web", "max_results"),
    "SHEETS_URL": ("webhook", "url"),
    "SHEETS_SECRET": ("webhook", "secret"),
    "SEND_MODE": ("webhook", "mode"),
    "SEND_INTERVAL": ("webhook", "interval_minutes"),
    "SEND_TIMES": ("webhook", "times"),
    "SEND_MAX_PER_HOUR": ("webhook", "max_posts_per_hour"),
    "SEND_MAX_BATCH": ("webhook", "max_batch"),
    "SEND_DIRECTIONS": ("webhook", "directions"),
    "SEND_MISSED_ONLY": ("webhook", "missed_only"),
    "WEBHOOK_URL": ("webhook", "url"),
    "WEBHOOK_TARGET": ("webhook", "target"),
    "WEBHOOK_HEADERS": ("webhook", "headers"),
}
DEFAULT_CONFIG_NAME = "mivb_smdr.ini"


def load_config(path):
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"))
    cp.read_string(SAMPLE_CONFIG)  # defaults
    cp.set("collector", "hosts", "")
    if path:
        if os.path.exists(path):
            cp.read(path, encoding="utf-8")
        elif os.path.basename(path) != DEFAULT_CONFIG_NAME or not os.environ.get("MIVB_CONTROLLER"):
            sys.exit("Config file not found: %s  (run 'python mivb_smdr.py init' to create one)" % path)
    # Environment variables (Docker .env) override the file
    for var, (sec, key) in ENV_MAP.items():
        val = os.environ.get(var)
        if val is not None and val.strip() != "":
            cp.set(sec, key, val.strip())
    if os.environ.get("SHEETS_URL", "").strip():
        cp.set("webhook", "target", "google_sheets")
    c = cp["collector"]
    f = cp["format"]
    w = cp["webhook"]
    features = {x.strip().lower() for x in c.get("features", "").split(",") if x.strip()}
    if "webhook" in features:
        features.add("sheets")
    url = w.get("url", "").strip()
    if features and "sheets" not in features:
        url = ""  # sending turned off
    target = w.get("target", "auto").strip().lower()
    if target not in ("google_sheets", "generic"):
        target = "google_sheets" if "script.google.com" in url else "generic"
    return {
        "hosts": [h.strip() for h in c.get("hosts", "").split(",") if h.strip()],
        "port": c.getint("port", DEFAULT_PORT),
        "data_dir": c.get("data_dir", "./smdr_data"),
        "reconnect": c.getint("reconnect_seconds", 10),
        "idle_warn": c.getint("idle_warning_minutes", 120),
        "site_name": c.get("site_name", "").strip(),
        "retention_days": c.getint("retention_days", 365),
        "features": features,
        "layout": f.get("layout", "auto").strip().lower(),
        "ett": f.getboolean("extended_time_to_answer", False),
        "meter": f.getboolean("meter_pulses", False),
        "clock": f.getint("clock", 24),
        "vm_pilots": parse_numbers(cp["voicemail"].get("pilots", "")),
        "vm_ports": parse_numbers(cp["voicemail"].get("ports", "")),
        "web_listen": cp["web"].get("listen", "0.0.0.0"),
        "web_port": cp["web"].getint("port", 8080),
        "web_user": cp["web"].get("username", ""),
        "web_password": cp["web"].get("password", ""),
        "web_limit": cp["web"].getint("max_results", 1000),
        "brand": BRAND_COLOR,
        "wh_url": url,
        "wh_target": target,
        "wh_secret": w.get("secret", "").strip(),
        "wh_mode": w.get("mode", "batch").strip().lower(),
        "wh_interval": max(1, w.getint("interval_minutes", 1)),
        "wh_times": [t.strip().zfill(5) for t in w.get("times", "").split(",") if t.strip()],
        "wh_max_batch": max(1, w.getint("max_batch", 200)),
        "wh_max_per_hour": w.getint("max_posts_per_hour", 60),
        "wh_directions": {d.strip().lower() for d in w.get("directions", "").split(",") if d.strip()},
        "wh_missed_only": w.getboolean("missed_only", False),
        "wh_headers": dict((h.split(":", 1)[0].strip(), h.split(":", 1)[1].strip())
                           for h in w.get("headers", "").split("|") if ":" in h),
        "wh_timeout": w.getint("timeout_seconds", 30),
    }


BRAND_COLOR = "#0072CE"   # Mitel blue - fixed


_LOGO_CACHE = []


def load_logo(cfg=None):
    """The fixed Mitel MiVB SMDR Collector logo (default-logo.png next to this program).
    Returns (bytes, "image/png"), or (None, None) if the file is missing."""
    if not _LOGO_CACHE:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "default-logo.png")
        try:
            with open(path, "rb") as fh:
                _LOGO_CACHE.append((fh.read(), "image/png"))
        except OSError:
            _LOGO_CACHE.append((None, None))
    return _LOGO_CACHE[0]


def logo_data_uri(cfg):
    import base64 as b64
    data, ctype = load_logo(cfg)
    return "data:%s;base64,%s" % (ctype, b64.b64encode(data).decode()) if data else ""


def parse_numbers(text):
    """'4400, 4401-4404' -> {'4400','4401','4402','4403','4404'}"""
    out = set()
    for part in re.split(r"[,\s]+", text or ""):
        if not part:
            continue
        m = re.match(r"^(\d+)-(\d+)$", part)
        if m:
            a, b = m.groups()
            for n in range(int(a), int(b) + 1):
                out.add(str(n).zfill(len(a)))
        else:
            out.add(part)
    return out


def db_path(cfg):
    os.makedirs(cfg["data_dir"], exist_ok=True)
    return os.path.join(cfg["data_dir"], "smdr.sqlite")


# --------------------------------------------------------------------------------------
# Collector
# --------------------------------------------------------------------------------------

class HostCollector(threading.Thread):
    def __init__(self, host, cfg, store, stop_evt, echo=False):
        super().__init__(daemon=True, name="smdr-" + host)
        self.host, self.cfg, self.store, self.stop_evt, self.echo = host, cfg, store, stop_evt, echo
        self.raw_dir = os.path.join(cfg["data_dir"], "raw")
        os.makedirs(self.raw_dir, exist_ok=True)

    def raw_write(self, ts, line):
        safe_host = re.sub(r"[^A-Za-z0-9._-]", "_", self.host)
        path = os.path.join(self.raw_dir, "smdr-%s-%s.log" % (safe_host, ts.strftime("%Y-%m-%d")))
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("%s\t%s\n" % (ts.isoformat(sep=" "), line))

    def handle_line(self, line):
        line = line.replace("\x00", "").replace("\x0c", "").rstrip("\r")
        if not line.strip():
            return
        ts = dt.datetime.now().replace(microsecond=0)
        self.raw_write(ts, line)
        if self.echo:
            print(line, flush=True)
        try:
            rec = parse_record(line, self.cfg["layout"], self.cfg["ett"], self.cfg["meter"],
                               self.cfg["clock"], ts, self.host)
        except Exception:
            logging.exception("[%s] could not parse: %r", self.host, line)
            return
        if rec is None:
            logging.info("[%s] non-call line: %r", self.host, line)
            return
        if self.store:
            self.store.insert(rec)
        status_set("hosts", self.host, last_record=now_str())
        logging.debug("[%s] %s %s -> %s %ss", self.host, rec["direction"], rec["calling"],
                      rec["called"], rec["duration_sec"])

    def run(self):
        delay = self.cfg["reconnect"]
        while not self.stop_evt.is_set():
            sock = None
            try:
                logging.info("[%s] connecting to port %d ...", self.host, self.cfg["port"])
                sock = socket.create_connection((self.host, self.cfg["port"]), timeout=15)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                sock.settimeout(60)
                logging.info("[%s] connected - waiting for SMDR records", self.host)
                status_set("hosts", self.host, connected=True, since=now_str(), error="")
                delay = self.cfg["reconnect"]
                buf = b""
                last_data = time.time()
                warned = False
                while not self.stop_evt.is_set():
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        idle = self.cfg["idle_warn"]
                        if idle and not warned and time.time() - last_data > idle * 60:
                            logging.warning("[%s] no SMDR records for %d minutes - check COS "
                                            "SMDR options and the SMDR Options form", self.host, idle)
                            warned = True
                        continue
                    if not chunk:
                        raise ConnectionError("controller closed the connection")
                    last_data, warned = time.time(), False
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        self.handle_line(raw.decode("ascii", "replace"))
            except Exception as e:
                logging.warning("[%s] link down: %s - retrying in %ds", self.host, e, delay)
                status_set("hosts", self.host, connected=False, since=now_str(), error=str(e))
            finally:
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
            self.stop_evt.wait(delay)
            delay = min(delay * 2, 300)


STATUS = {"hosts": {}, "sender": {}}
STATUS_LOCK = threading.Lock()


def now_str():
    return dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def status_set(group, key, **values):
    with STATUS_LOCK:
        STATUS[group].setdefault(key, {}).update(values)


class StatusWriter(threading.Thread):
    """Writes data_dir/status.json every 5 s (read by the web page and the Docker health check)."""

    def __init__(self, cfg, store, stop_evt):
        super().__init__(daemon=True, name="status")
        self.cfg, self.store, self.stop_evt = cfg, store, stop_evt
        self.path = os.path.join(cfg["data_dir"], "status.json")

    def write(self):
        with self.store.lock:
            q = dict(self.store.db.execute("SELECT status, COUNT(*) FROM webhook_queue GROUP BY status").fetchall())
            today = self.store.db.execute("SELECT COUNT(*) FROM calls WHERE call_date = ?",
                                          (dt.date.today().isoformat(),)).fetchone()[0]
        with STATUS_LOCK:
            doc = {"version": VERSION, "updated": now_str(), "site": self.cfg.get("site_name", ""),
                   "hosts": STATUS["hosts"], "sender": STATUS["sender"].get("last", {}),
                   "sending_to": self.cfg["wh_target"] if self.cfg["wh_url"] else "",
                   "queue": q, "calls_today": today}
            data = json.dumps(doc, indent=1)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, self.path)

    def run(self):
        while True:
            try:
                self.write()
            except Exception:
                logging.exception("status: could not write status.json")
            if self.stop_evt.wait(5):
                return


class RetentionCleaner(threading.Thread):
    """Deletes calls and raw logs older than retention_days, once a day."""

    def __init__(self, cfg, store, stop_evt):
        super().__init__(daemon=True, name="retention")
        self.cfg, self.store, self.stop_evt = cfg, store, stop_evt

    def clean(self):
        days = self.cfg["retention_days"]
        if days <= 0:
            return
        cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        with self.store.lock:
            n = self.store.db.execute("DELETE FROM calls WHERE call_date < ?", (cutoff,)).rowcount
            self.store.db.execute("DELETE FROM webhook_queue WHERE call_rowid NOT IN (SELECT id FROM calls)")
            self.store.db.commit()
        removed = 0
        raw_dir = os.path.join(self.cfg["data_dir"], "raw")
        if os.path.isdir(raw_dir):
            for name in os.listdir(raw_dir):
                m = re.search(r"(\d{4}-\d{2}-\d{2})\.log$", name)
                if m and m.group(1) < cutoff:
                    os.remove(os.path.join(raw_dir, name))
                    removed += 1
        if n or removed:
            logging.info("retention: removed %d call(s) and %d raw log file(s) older than %s", n, removed, cutoff)

    def run(self):
        if self.stop_evt.wait(int(os.environ.get("RETENTION_FIRST_DELAY", "60"))):
            return
        while True:
            try:
                self.clean()
            except Exception:
                logging.exception("retention: cleanup failed")
            if self.stop_evt.wait(24 * 3600):
                return


def start_collector(cfg, echo=False):
    """Start collector, sender, status and retention threads. Returns (stop_event, collector_threads, store)."""
    if not cfg["hosts"]:
        sys.exit("No MiVB controller set: [collector] hosts, or MIVB_CONTROLLER in the .env file.")
    if cfg["wh_url"] and cfg["wh_mode"] not in ("per_call", "batch", "schedule"):
        sys.exit("Send mode must be per_call, batch or schedule")
    if cfg["wh_url"] and cfg["wh_target"] == "google_sheets" and not cfg["wh_secret"]:
        sys.exit("Google Sheets sending needs the shared secret: [webhook] secret, or SHEETS_SECRET in the .env file.")
    store = Store(db_path(cfg), queue_webhook=bool(cfg["wh_url"]))
    stop = threading.Event()
    threads = [HostCollector(h, cfg, store, stop, echo=echo) for h in cfg["hosts"]]
    for t in threads:
        status_set("hosts", t.host, connected=False, since=now_str(), error="starting")
        t.start()
    if cfg["wh_url"]:
        WebhookSender(cfg, store, stop).start()
    StatusWriter(cfg, store, stop).start()
    RetentionCleaner(cfg, store, stop).start()
    logging.info("mivb_smdr %s%s collecting from %s port %d (layout=%s, retention=%s days, sending=%s)",
                 VERSION, (" for " + cfg["site_name"]) if cfg["site_name"] else "", ", ".join(cfg["hosts"]),
                 cfg["port"], cfg["layout"], cfg["retention_days"] or "forever",
                 ("%s every %s min" % (cfg["wh_target"], cfg["wh_interval"]) if cfg["wh_mode"] == "batch"
                  else "%s %s" % (cfg["wh_target"], cfg["wh_mode"])) if cfg["wh_url"] else "off")
    return stop, threads, store


def wait_forever(stop, threads):
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("stopping")
        stop.set()


def cmd_collect(args):
    cfg = load_config(args.config)
    os.makedirs(cfg["data_dir"], exist_ok=True)
    setup_logging(os.path.join(cfg["data_dir"], "collector.log"), args.verbose)
    stop, threads, _ = start_collector(cfg, echo=args.echo)
    wait_forever(stop, threads)


def cmd_run(args):
    """Docker entry point: collector, plus the web page when FEATURES includes web."""
    cfg = load_config(args.config)
    os.makedirs(cfg["data_dir"], exist_ok=True)
    setup_logging(os.path.join(cfg["data_dir"], "collector.log"), args.verbose)
    web = (not cfg["features"]) or ("web" in cfg["features"])
    stop, threads, _ = start_collector(cfg)
    if web:
        t = threading.Thread(target=run_web_server, args=(cfg,), daemon=True, name="web")
        t.start()
    else:
        logging.info("web page off (FEATURES=%s)", ",".join(sorted(cfg["features"])))
    wait_forever(stop, threads)


def cmd_health(args):
    """Exit 0 when the collector is running (status.json updated in the last 2 minutes)."""
    cfg = load_config(args.config)
    path = os.path.join(cfg["data_dir"], "status.json")
    try:
        age = time.time() - os.path.getmtime(path)
        doc = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        print("UNHEALTHY: no status yet")
        sys.exit(1)
    hosts = ", ".join("%s %s" % (h, "connected" if v.get("connected") else "DISCONNECTED")
                      for h, v in doc.get("hosts", {}).items())
    q = doc.get("queue", {})
    print("%s: %s | calls today %s | queue pending %s, sent %s | last send: %s" % (
        "OK" if age < 120 else "UNHEALTHY (status %.0fs old)" % age, hosts, doc.get("calls_today", 0),
        q.get("pending", 0), q.get("sent", 0), doc.get("sender", {}).get("info", "-")))
    sys.exit(0 if age < 120 else 1)


def cmd_rawtest(args):
    cfg = load_config(args.config)
    hosts = [args.host] if args.host else cfg["hosts"]
    print("Connecting to %s:%d - make a test call; Ctrl+C to stop." % (hosts[0], cfg["port"]))
    with socket.create_connection((hosts[0], cfg["port"]), timeout=15) as s:
        s.settimeout(None)
        buf = b""
        try:
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    print("Controller closed the connection.")
                    return
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode("ascii", "replace").rstrip("\r")
                    print(line)
                    print("   detected layout: %s" % detect_layout(line))
        except KeyboardInterrupt:
            pass


# --------------------------------------------------------------------------------------
# parse / import / export / report
# --------------------------------------------------------------------------------------

def cmd_parse(args):
    cfg = load_config(args.config)
    line = args.record
    rec = parse_record(line, args.layout or cfg["layout"], cfg["ett"], cfg["meter"], cfg["clock"])
    print("Ruler:  " + "".join(str(i % 10) for i in range(1, len(line) + 1)))
    print("Record: " + line)
    if rec is None:
        print("Not recognised as a call record.")
        return
    for k in DB_COLUMNS[1:]:
        if k in ("raw", "raw_hash"):
            continue
        v = rec.get(k)
        if v not in (None, ""):
            print("  %-20s %s" % (k, v))


def cmd_import(args):
    cfg = load_config(args.config)
    store = Store(db_path(cfg))
    added = seen = 0
    for path in args.files:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                ln = ln.rstrip("\n")
                ts, host = None, args.host or ""
                if "\t" in ln:  # our own raw log format: timestamp<TAB>record
                    t, rest = ln.split("\t", 1)
                    try:
                        ts = dt.datetime.fromisoformat(t)
                        ln = rest
                        m = re.search(r"smdr-(.+)-\d{4}-\d{2}-\d{2}\.log$", os.path.basename(path))
                        if m and not args.host:
                            host = m.group(1)
                    except ValueError:
                        pass
                if ts is None:
                    ts = dt.datetime.fromtimestamp(os.path.getmtime(path)).replace(microsecond=0)
                rec = parse_record(ln, cfg["layout"], cfg["ett"], cfg["meter"], cfg["clock"], ts, host)
                if rec:
                    seen += 1
                    added += store.insert(rec)
    print("Parsed %d call records, %d new rows added to %s" % (seen, added, db_path(cfg)))


def date_range(args):
    today = dt.date.today()
    start = dt.date.fromisoformat(args.start) if args.start else today - dt.timedelta(days=7)
    end = dt.date.fromisoformat(args.end) if args.end else today
    return start.isoformat(), end.isoformat()


def fetch(cfg, start, end, extension=None):
    db = sqlite3.connect(db_path(cfg))
    db.row_factory = sqlite3.Row
    q = "SELECT * FROM calls WHERE call_date BETWEEN ? AND ?"
    p = [start, end]
    if extension:
        q += " AND (calling = ? OR called = ? OR third_party = ? OR extension = ?)"
        p += [extension] * 4
    q += " ORDER BY call_start, id"
    return [dict(r) for r in db.execute(q, p)]


BUSY_TEXT = {"B": "busy", "O": "busy", "D": "do not disturb", "S": "out of service",
             "U": "attendant unavailable", "E": "caller error"}
XFER_TEXT = {"T": "supervised transfer", "X": "unsupervised transfer", "C": "conference",
             "R": "requeue", "I": "interflow", "U": "path unavailable"}


def classify(r, cfg):
    """Work out who the caller was trying to reach and what happened to the call.

    Uses the Digits Dialed path (e.g. '5104 4400' = dialed 5104, then forwarded to the
    4400 voicemail pilot), the Call Forward flag, Time to Answer and the voicemail
    numbers from the [voicemail] section of the config.
    """
    pilots, ports = cfg.get("vm_pilots", set()), cfg.get("vm_ports", set())
    vm = pilots | ports

    def is_vm(n):
        return n in vm

    def label(n):
        return "%s (voicemail)" % n if is_vm(n) else n

    calling, called = r["calling"] or "", r["called"] or ""
    path = (r["digits_dialed"] or "").split()
    direction = r["direction"]

    # Intended party: first number dialed for internal calls, else the answering party.
    target = called
    if direction == "internal" and path and party_kind(path[0]) == "station":
        target = path[0]

    went_to_vm = is_vm(called) or any(p in pilots for p in path[1:])
    status = r["completion"] or ""

    if r["unanswered"]:
        disposition = "no answer"
        if status in BUSY_TEXT:
            disposition = BUSY_TEXT[status]
    elif went_to_vm and target == calling:
        disposition = "voicemail (own mailbox)"
    elif went_to_vm and not is_vm(target):
        disposition = "forwarded to voicemail"
    elif is_vm(target) or is_vm(called):
        disposition = "voicemail"
    elif (r["speed_fwd"] or "").upper() == "F" or (target and called and target != called):
        disposition = "forwarded to %s" % called
    else:
        disposition = "answered"

    notes = []
    if r.get("source_host") == DEMO_SOURCE:
        notes.append("DEMO sample call")
    if r["xfer_conf"] in XFER_TEXT:
        n = XFER_TEXT[r["xfer_conf"]]
        if r["third_party"]:
            n += " (other party %s)" % label(r["third_party"])
        notes.append(n)
    if len(path) > 1:
        notes.append("path " + " > ".join(label(p) for p in path))
    if r["account_code"]:
        notes.append("acct %s" % r["account_code"])

    missed_ext = ""
    if (disposition in ("no answer", "forwarded to voicemail") or disposition in BUSY_TEXT.values()) \
            and party_kind(target) == "station" and not is_vm(target) \
            and direction in ("internal", "inbound") and target != calling:
        missed_ext = target

    return {
        "target": target,
        "disposition": disposition,
        "notes": "; ".join(notes),
        "missed_ext": missed_ext,
        "is_vm_port": is_vm(called),
        "label": label,
        "is_vm": is_vm,
    }


EXPORT_COLS = ["call_start", "direction", "calling", "target", "called", "disposition", "third_party",
               "trunk", "duration_sec", "time_to_answer_sec", "unanswered", "completion", "speed_fwd",
               "xfer_conf", "digits_dialed", "notes", "ani", "dnis", "account_code", "system_id",
               "call_id", "call_seq", "assoc_call_id", "source_host", "raw"]


def cmd_export(args):
    cfg = load_config(args.config)
    start, end = date_range(args)
    rows = fetch(cfg, start, end, args.extension)
    out = args.out or "calls_%s_to_%s.csv" % (start, end)
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_COLS)
        for r in rows:
            c = classify(r, cfg)
            merged = dict(r, target=c["target"], disposition=c["disposition"], notes=c["notes"])
            w.writerow([merged.get(k) for k in EXPORT_COLS])
    print("Wrote %d calls to %s" % (len(rows), out))


def fmt_secs(s):
    s = int(s or 0)
    return "%d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)


def cmd_report(args):
    cfg = load_config(args.config)
    start, end = date_range(args)
    rows = fetch(cfg, start, end, args.extension)
    out = args.out or "call_report_%s_to_%s.html" % (start, end)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(build_report_html(rows, start, end, args.title, args.extension, cfg))
    print("Wrote report for %d calls to %s" % (len(rows), out))


def build_report_html(rows, start, end, title=None, extension=None, cfg=None):
    cfg = cfg or {}
    e = html.escape
    if not title:
        title = ("%s - call report" % cfg["site_name"]) if cfg.get("site_name") else None
    dirs = ["inbound", "outbound", "internal", "tandem"]
    tot = {d: {"n": 0, "secs": 0, "missed": 0} for d in dirs}
    by_day, by_hour, by_ext, by_trunk, by_disp = {}, [0] * 24, {}, {}, {}
    tta_vals = []
    classified = []

    def ext_row(x):
        return by_ext.setdefault(x, {"placed": 0, "received": 0, "answered": 0, "missed": 0,
                                     "vm": 0, "secs": 0})

    for r in rows:
        c = classify(r, cfg)
        classified.append((r, c))
        d = r["direction"] or "internal"
        t = tot.setdefault(d, {"n": 0, "secs": 0, "missed": 0})
        t["n"] += 1
        if not r["unanswered"]:
            t["secs"] += r["duration_sec"] or 0
        if c["missed_ext"]:
            t["missed"] += 1
        by_disp[c["disposition"]] = by_disp.get(c["disposition"], 0) + 1
        day = by_day.setdefault(r["call_date"] or "?", {k: 0 for k in dirs})
        day[d] = day.get(d, 0) + 1
        if r["call_start"]:
            by_hour[int(r["call_start"][11:13])] += 1

        calling, called, target = r["calling"] or "", r["called"] or "", c["target"]
        # Placed: the station that made the call
        if party_kind(calling) == "station" and not c["is_vm"](calling):
            x = ext_row(calling)
            x["placed"] += 1
            if not r["unanswered"]:
                x["secs"] += r["duration_sec"] or 0
        # Received / answered / missed: the station the caller was trying to reach
        if party_kind(target) == "station" and not c["is_vm"](target) and target != calling:
            x = ext_row(target)
            x["received"] += 1
            if c["disposition"] in ("answered",) or (called == target and not r["unanswered"]):
                x["answered"] += 1
                x["secs"] += r["duration_sec"] or 0
            if c["missed_ext"] == target:
                x["missed"] += 1
            if c["disposition"] == "forwarded to voicemail":
                x["vm"] += 1

        if r["trunk"]:
            tr = by_trunk.setdefault(r["trunk"], {"n": 0, "secs": 0})
            tr["n"] += 1
            tr["secs"] += r["duration_sec"] or 0
        if d == "inbound" and r["time_to_answer_sec"] is not None and not r["unanswered"]:
            tta_vals.append(r["time_to_answer_sec"])

    total = len(rows)
    inbound = tot["inbound"]
    answer_rate = ("%.1f%%" % (100.0 * (inbound["n"] - inbound["missed"]) / inbound["n"])) if inbound["n"] else "n/a"
    avg_tta = ("%.0f s" % (sum(tta_vals) / len(tta_vals))) if tta_vals else "n/a"
    missed_total = sum(t["missed"] for t in tot.values())
    maxh = max(by_hour) or 1

    def bar(v, m, color):
        w = int(100 * v / m) if m else 0
        return '<div class="bar" style="width:%d%%;background:%s"></div>' % (w, color)

    tiles = [
        ("Total calls", "{:,}".format(total)),
        ("Inbound", "{:,}".format(inbound["n"])),
        ("Outbound", "{:,}".format(tot["outbound"]["n"])),
        ("Internal", "{:,}".format(tot["internal"]["n"])),
        ("Missed (no answer / to VM)", "{:,}".format(missed_total)),
        ("Inbound answered", answer_rate),
        ("Avg inbound time to answer", avg_tta),
        ("Talk time", fmt_secs(sum(t["secs"] for t in tot.values()))),
    ]
    h = []
    h.append(("""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>""" + THEME_HEAD_JS + """<style>
""" + THEME_CSS.replace("%", "%%") + """
body{font-family:Segoe UI,Arial,sans-serif;margin:24px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:16px;margin:28px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
.sub{color:var(--soft);font-size:13px}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}
.tile{border:1px solid var(--tile);border-radius:8px;padding:10px 14px;min-width:130px}
.tile b{display:block;font-size:20px} .tile span{font-size:12px;color:var(--soft)}
img.logo{max-height:64px;max-width:260px;margin-bottom:10px;background:var(--logo-bg);padding:var(--logo-pad);border-radius:8px}
table{border-collapse:collapse;font-size:13px;width:100%%;max-width:1100px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);vertical-align:top} th{background:var(--th)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:10px;border-radius:2px} .barcell{width:40%%}
.pill{display:inline-block;padding:1px 7px;border-radius:9px;font-size:12px;background:var(--pill)}
.p-missed{background:var(--miss-bg);color:var(--miss-fg)} .p-vm{background:var(--vm-bg);color:var(--vm-fg)} .p-ok{background:var(--ok-bg);color:var(--ok-fg)}
.note{color:var(--soft);font-size:12px} td.ts{white-space:nowrap}
@media print{@page{size:landscape;margin:12mm}
 body{margin:0;font-size:11px} table{max-width:none;font-size:10.5px} th,td{padding:3px 6px}
 h2{break-after:avoid} tr{break-inside:avoid} thead{display:table-header-group}
 .tiles{gap:6px} .tile{padding:6px 10px;min-width:100px} .tile b{font-size:16px}
 .pill{white-space:nowrap;-webkit-print-color-adjust:exact;print-color-adjust:exact}
 .bar{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
</style></head><body>""") % e(title or "MiVoice Business call report"))
    logo = logo_data_uri(cfg)
    brand = cfg.get("brand", "#0072CE")
    h.append("<style>h1{color:%s} h2{border-bottom-color:%s} th{background:%s14}</style>" % (brand, brand, brand))
    if logo:
        h.append("<img class='logo' src='%s' alt=''>" % logo)
    h.append("<h1>%s</h1><div class='sub'>%s to %s%s &middot; generated %s from MiVB SMDR</div>" % (
        e(title or "MiVoice Business call report"), start, end,
        (" &middot; extension %s" % e(extension)) if extension else "",
        dt.datetime.now().strftime("%Y-%m-%d %H:%M")))
    h.append("<div class='tiles'>%s</div>" % "".join(
        "<div class='tile'><b>%s</b><span>%s</span></div>" % (e(v), e(k)) for k, v in tiles))

    h.append("<h2>Calls by direction</h2><table><tr><th>Direction</th><th class=n>Calls</th>"
             "<th class=n>Talk time</th><th class=n>Avg duration</th><th class=n>Missed</th></tr>")
    for d in dirs:
        t = tot[d]
        if t["n"]:
            h.append("<tr><td>%s</td><td class=n>%d</td><td class=n>%s</td><td class=n>%s</td><td class=n>%d</td></tr>"
                     % (d.title(), t["n"], fmt_secs(t["secs"]), fmt_secs(t["secs"] / t["n"]), t["missed"]))
    h.append("</table>")

    h.append("<h2>Call outcomes</h2><table><tr><th>Outcome</th><th class=n>Calls</th></tr>")
    for k, v in sorted(by_disp.items(), key=lambda kv: -kv[1]):
        h.append("<tr><td>%s</td><td class=n>%d</td></tr>" % (e(k), v))
    h.append("</table>")

    h.append("<h2>Extensions</h2><table><tr><th>Extension</th><th class=n>Calls placed</th>"
             "<th class=n>Calls received</th><th class=n>Answered</th><th class=n>Missed</th>"
             "<th class=n>Of which to voicemail</th><th class=n>Talk time</th></tr>")
    for ext, x in sorted(by_ext.items(), key=lambda kv: -(kv[1]["placed"] + kv[1]["received"])):
        h.append("<tr><td>%s</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td>"
                 "<td class=n>%d</td><td class=n>%s</td></tr>" % (e(ext), x["placed"], x["received"], x["answered"],
                                                                 x["missed"], x["vm"], fmt_secs(x["secs"])))
    h.append("</table>")

    h.append("<h2>Calls by day</h2><table><tr><th>Date</th><th class=n>Inbound</th><th class=n>Outbound</th>"
             "<th class=n>Internal</th><th class=n>Total</th><th class=barcell></th></tr>")
    maxd = max([sum(v.values()) for v in by_day.values()] or [1])
    for day in sorted(by_day):
        v = by_day[day]
        s = sum(v.values())
        h.append("<tr><td>%s</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td><td class=n>%d</td>"
                 "<td class=barcell>%s</td></tr>" % (e(day), v.get("inbound", 0), v.get("outbound", 0),
                                                    v.get("internal", 0), s, bar(s, maxd, "#3b6fd9")))
    h.append("</table>")

    h.append("<h2>Calls by hour of day</h2><table><tr><th>Hour</th><th class=n>Calls</th><th class=barcell></th></tr>")
    for hr in range(24):
        if by_hour[hr]:
            h.append("<tr><td>%02d:00</td><td class=n>%d</td><td class=barcell>%s</td></tr>"
                     % (hr, by_hour[hr], bar(by_hour[hr], maxh, "#3b6fd9")))
    h.append("</table>")

    if by_trunk:
        h.append("<h2>Trunk usage</h2><table><tr><th>Trunk</th><th class=n>Calls</th><th class=n>Talk time</th></tr>")
        for tr, v in sorted(by_trunk.items(), key=lambda kv: -kv[1]["n"]):
            h.append("<tr><td>%s</td><td class=n>%d</td><td class=n>%s</td></tr>" % (e(tr), v["n"], fmt_secs(v["secs"])))
        h.append("</table>")

    h.append("<h2>Call detail</h2><table><tr><th>Start</th><th>Direction</th><th>From</th><th>To (dialed)</th>"
             "<th>Ended at</th><th>Outcome</th><th class=n>Duration</th><th class=n>Ring&nbsp;(s)</th><th>Notes</th></tr>")
    for r, c in classified[-2000:]:
        disp = c["disposition"]
        cls = "p-missed" if c["missed_ext"] or r["unanswered"] else ("p-vm" if "voicemail" in disp else "p-ok")
        h.append("<tr><td class=ts>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td><span class='pill %s'>%s</span></td>"
                 "<td class=n>%s</td><td class=n>%s</td><td class=note>%s</td></tr>" % (
                     e(r["call_start"] or ""), e(r["direction"] or ""),
                     e(r["ani"] if r["direction"] == "inbound" and r["ani"] else (r["calling"] or "")),
                     e(c["label"](c["target"]) if c["target"] else ""), e(c["label"](r["called"] or "")),
                     cls, e(disp), fmt_secs(r["duration_sec"]),
                     "" if r["time_to_answer_sec"] is None else r["time_to_answer_sec"], e(c["notes"])))
    if len(rows) > 2000:
        h.append("<tr><td colspan=9>Showing the last 2,000 calls. Use the CSV export for the full list.</td></tr>")
    h.append("</table></body></html>")
    return "\n".join(h)


# --------------------------------------------------------------------------------------
# Web search page  (python mivb_smdr.py serve)
# --------------------------------------------------------------------------------------

SEARCH_FIELDS = ["calling", "called", "third_party", "digits_dialed", "ani", "dnis",
                 "account_code", "extension", "trunk", "call_id", "assoc_call_id"]
OUTCOME_GROUPS = {
    "answered": lambda d: d == "answered",
    "missed": lambda d: d in ("no answer", "forwarded to voicemail") or d in BUSY_TEXT.values(),
    "voicemail": lambda d: "voicemail" in d,
}


def search_calls(cfg, q="", start=None, end=None, ext="", direction="", outcome="", limit=1000):
    """Search the call database. q matches any number field; phone punctuation is ignored."""
    db = sqlite3.connect("file:%s?mode=ro" % db_path(cfg), uri=True)
    db.row_factory = sqlite3.Row
    where, params = ["1=1"], []
    if start:
        where.append("call_date >= ?"); params.append(start)
    if end:
        where.append("call_date <= ?"); params.append(end)
    q = (q or "").strip()
    if q:
        digits = re.sub(r"[\s().+\-]", "", q)  # "(612) 555-1000" -> "6125551000"
        terms = {q, digits} if digits else {q}
        ors = []
        for t in terms:
            for f in SEARCH_FIELDS:
                ors.append("%s LIKE ?" % f); params.append("%" + t + "%")
            # digits dialed can contain spaces (call path)
            ors.append("REPLACE(digits_dialed,' ','') LIKE ?"); params.append("%" + t + "%")
        where.append("(" + " OR ".join(ors) + ")")
    if ext:
        where.append("(calling = ? OR called = ? OR third_party = ? OR extension = ? "
                     "OR (' ' || digits_dialed || ' ') LIKE ?)")
        params += [ext, ext, ext, ext, "% " + ext + " %"]
    if direction:
        where.append("direction = ?"); params.append(direction)
    sql = "SELECT * FROM calls WHERE %s ORDER BY call_start DESC, id DESC" % " AND ".join(where)
    rows = [dict(r) for r in db.execute(sql, params)]
    db.close()
    out = []
    for r in rows:
        c = classify(r, cfg)
        if outcome and not OUTCOME_GROUPS.get(outcome, lambda d: True)(c["disposition"]):
            continue
        out.append((r, c))
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------------------
# Light / dark theme for the web page and reports
#   Auto follows the viewer's device setting (prefers-color-scheme); a switch on the
#   search page lets each viewer force Light or Dark (remembered in their browser).
#   Printing always uses the light colors.
# --------------------------------------------------------------------------------------

_LIGHT = ("--bg:#ffffff;--fg:#1b1b1f;--muted:#555b66;--soft:#666b75;--panel:#f6f6f9;--border:#cfd2d9;"
          "--line:#ececf1;--field:#ffffff;--link:#0b57d0;--th:#f6f6f9;--tile:#e2e2e8;--pill:#eef1f8;"
          "--miss-bg:#fde8e8;--miss-fg:#9b1c1c;--vm-bg:#fff4dd;--vm-fg:#8a5a00;--ok-bg:#e7f6ec;--ok-fg:#1e6b3a;"
          "--good:#1e8e3e;--warn:#c5221f;--mark-bg:#fff1a8;--mark-fg:inherit;--logo-bg:transparent;--logo-pad:0;"
          "color-scheme:light")
_DARK = ("--bg:#14161b;--fg:#e6e7ea;--muted:#a7acb6;--soft:#9aa0aa;--panel:#1e222a;--border:#3a404b;"
         "--line:#2a2f38;--field:#101217;--link:#7ab4ff;--th:#232833;--tile:#343a45;--pill:#2a3040;"
         "--miss-bg:#4a1d1d;--miss-fg:#ffb4ae;--vm-bg:#4a3a12;--vm-fg:#ffd98a;--ok-bg:#173d27;--ok-fg:#9be3b4;"
         "--good:#4cc27a;--warn:#ff6b6b;--mark-bg:#6b5a00;--mark-fg:#ffffff;--logo-bg:#ffffff;--logo-pad:6px 10px;"
         "color-scheme:dark")
THEME_CSS = (":root{%s}:root[data-theme=dark]{%s}"
             "@media (prefers-color-scheme:dark){:root:not([data-theme=light]){%s}}"
             "@media print{:root,:root[data-theme=dark],:root:not([data-theme=light]){%s}}"
             "body{background:var(--bg);color:var(--fg)} a{color:var(--link)}" % (_LIGHT, _DARK, _DARK, _LIGHT))
# Runs before the page draws, so a saved choice never flashes the wrong colors.
THEME_HEAD_JS = ("<script>try{var t=localStorage.getItem('mivb-theme');"
                 "if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t)}catch(e){}</script>")
THEME_SWITCH = (
    "<label class='theme'>Theme<select id='theme' aria-label='Color theme'>"
    "<option value='auto'>Auto</option><option value='light'>Light</option><option value='dark'>Dark</option>"
    "</select></label>"
    "<script>(function(){var s=document.getElementById('theme'),r=document.documentElement;"
    "try{s.value=localStorage.getItem('mivb-theme')||'auto'}catch(e){}"
    "s.onchange=function(){var v=s.value;if(v==='auto')r.removeAttribute('data-theme');else r.setAttribute('data-theme',v);"
    "try{localStorage.setItem('mivb-theme',v)}catch(e){}}})()</script>")


def status_bar_html(cfg):
    """One line under the heading: MiVB link state, calls today, Google Sheets queue."""
    e = html.escape
    try:
        path = os.path.join(cfg["data_dir"], "status.json")
        age = time.time() - os.path.getmtime(path)
        doc = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return "<div class='status'>Collector status not available yet.</div>"
    parts = []
    if age > 120:
        parts.append("<b class='bad'>Collector not running</b>")
    for h, v in doc.get("hosts", {}).items():
        if v.get("connected"):
            parts.append("<span class='ok'>&#9679;</span> MiVB %s connected" % e(h))
        else:
            parts.append("<span class='bad'>&#9679;</span> MiVB %s disconnected%s" % (
                e(h), (" (%s)" % e(v.get("error", ""))) if v.get("error") else ""))
    n_today = doc.get("calls_today", 0)
    parts.append("%s call%s today" % (n_today, "" if n_today == 1 else "s"))
    if doc.get("sending_to"):
        q = doc.get("queue", {})
        s_ = doc.get("sender", {})
        txt = "Google Sheets" if doc["sending_to"] == "google_sheets" else "Webhook"
        pend = q.get("pending", 0)
        bit = "%s: %d waiting" % (txt, pend)
        if s_.get("last_ok"):
            bit += ", last sent %s" % e(s_["last_ok"][11:16])
        if s_.get("ok") is False:
            bit = "<span class='bad'>%s - last attempt failed: %s</span>" % (bit, e(s_.get("info", "")))
        parts.append(bit)
    parts.append("v%s" % e(doc.get("version", VERSION)))
    return "<div class='status'>%s</div>" % " &middot; ".join(parts)


def search_page_html(cfg, params, results, limit):
    e = html.escape
    g = lambda k: e(params.get(k, ""))

    def opt(name, value, label):
        sel = " selected" if params.get(name, "") == value else ""
        return "<option value='%s'%s>%s</option>" % (value, sel, label)

    qs = "&".join("%s=%s" % (k, urllib.parse.quote(v)) for k, v in params.items() if v)
    h = ["""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>MiVB call search</title>""" + THEME_HEAD_JS + """<style>
""" + THEME_CSS + """
body{font-family:Segoe UI,Arial,sans-serif;margin:24px}
h1{font-size:22px;margin:0 0 12px}
form{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;background:var(--panel);padding:14px;border-radius:8px;max-width:1150px}
label{display:flex;flex-direction:column;font-size:12px;color:var(--muted);gap:3px}
input,select{font:inherit;padding:6px 8px;border:1px solid var(--border);border-radius:5px;background:var(--field);color:var(--fg)}
.topbar{height:5px;margin:-24px -24px 18px} .head{display:flex;align-items:center;gap:16px;margin-bottom:12px;max-width:1150px}
.head h1{margin:0} img.logo{max-height:64px;max-width:260px;background:var(--logo-bg);padding:var(--logo-pad);border-radius:8px}
label.theme{margin-left:auto;flex-direction:row;align-items:center;gap:6px} label.theme select{padding:3px 6px;font-size:12px}
input[name=q]{width:220px} button{font:inherit;padding:7px 16px;border:0;border-radius:5px;background:#3b6fd9;color:#fff;cursor:pointer}
a.btn{font-size:13px;margin-left:4px}
.meta{margin:14px 0 8px;font-size:13px;color:var(--muted)}
table{border-collapse:collapse;font-size:13px;width:100%;max-width:1150px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);vertical-align:top} th{background:var(--th);position:sticky;top:0}
td.n{text-align:right;font-variant-numeric:tabular-nums} td.ts{white-space:nowrap}
.pill{display:inline-block;padding:1px 7px;border-radius:9px;font-size:12px;white-space:nowrap}
.p-missed{background:var(--miss-bg);color:var(--miss-fg)} .p-vm{background:var(--vm-bg);color:var(--vm-fg)} .p-ok{background:var(--ok-bg);color:var(--ok-fg)}
.note{color:var(--soft);font-size:12px} mark{background:var(--mark-bg);color:var(--mark-fg)}
.status{font-size:13px;color:var(--muted);margin:-6px 0 14px} .ok{color:var(--good)} .bad{color:var(--warn)}
@media print{@page{size:landscape;margin:12mm} form,label.theme{display:none} body{margin:0;font-size:11px}
 table{max-width:none;font-size:10.5px} th,td{padding:3px 6px} th{position:static} tr{break-inside:avoid}
 .pill,mark{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
</style></head><body>""",
         "<div class='topbar'></div><div class='head'>%s<h1>%s</h1>%s</div>%s" % (
             "<img class='logo' src='/logo' alt=''>" if load_logo(cfg)[0] else "",
             e(("%s - call search" % cfg["site_name"]) if cfg.get("site_name") else "MiVoice Business call search"),
             THEME_SWITCH, status_bar_html(cfg)),
         "<style>button{background:%s} .topbar{background:%s}</style>" % (cfg.get("brand", "#0072CE"),
                                                                         cfg.get("brand", "#0072CE")),
         "<form method='get' action='/'>",
         "<label>Phone number, extension or text<input name='q' value='%s' placeholder='e.g. 612-555-1000 or 5103' autofocus></label>" % g("q"),
         "<label>From<input type='date' name='from' value='%s'></label>" % g("from"),
         "<label>To<input type='date' name='to' value='%s'></label>" % g("to"),
         "<label>Extension involved<input name='ext' value='%s' size=8></label>" % g("ext"),
         "<label>Direction<select name='direction'>%s</select></label>" % "".join(
             opt("direction", v, l) for v, l in [("", "Any"), ("inbound", "Inbound"), ("outbound", "Outbound"),
                                                ("internal", "Internal"), ("tandem", "Tandem")]),
         "<label>Outcome<select name='outcome'>%s</select></label>" % "".join(
             opt("outcome", v, l) for v, l in [("", "Any"), ("answered", "Answered"), ("missed", "Missed"),
                                              ("voicemail", "Voicemail")]),
         "<button type='submit'>Search</button>",
         "<a class='btn' href='/export.csv?%s'>Download CSV</a>" % e(qs),
         "<a class='btn' href='/report?%s' target='_blank'>Summary report</a>" % e(qs),
         "</form>"]
    more = " (showing the newest %d &mdash; narrow the search to see more)" % limit if len(results) >= limit else ""
    h.append("<div class='meta'>%d call%s found%s</div>" % (len(results), "" if len(results) == 1 else "s", more))
    hl = params.get("q", "").strip()
    hl_digits = re.sub(r"[\s().+\-]", "", hl)

    def mark(text):
        t = e(text or "")
        for term in {hl, hl_digits}:
            if term and len(term) >= 2:
                t = re.sub("(%s)" % re.escape(e(term)), r"<mark>\1</mark>", t)
        return t

    h.append("<table><tr><th>Start</th><th>Direction</th><th>From</th><th>To (dialed)</th><th>Ended at</th>"
             "<th>Outcome</th><th>Duration</th><th>Ring (s)</th><th>Caller ID / DNIS</th><th>Notes</th></tr>")
    for r, c in results:
        disp = c["disposition"]
        cls = "p-missed" if c["missed_ext"] or r["unanswered"] else ("p-vm" if "voicemail" in disp else "p-ok")
        frm = r["ani"] if r["direction"] == "inbound" and r["ani"] else (r["calling"] or "")
        to = c["target"] if r["direction"] != "outbound" else (r["digits_dialed"] or r["called"] or "")
        idinfo = " / ".join(x for x in [r["ani"] or "", r["dnis"] or ""] if x)
        h.append("<tr><td class=ts>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                 "<td><span class='pill %s'>%s</span></td><td class=n>%s</td><td class=n>%s</td><td>%s</td><td class=note>%s</td></tr>" % (
                     e(r["call_start"] or ""), e(r["direction"] or ""), mark(frm),
                     mark(c["label"](to) if to else ""), mark(c["label"](r["called"] or "")),
                     cls, e(disp), fmt_secs(r["duration_sec"]),
                     "" if r["time_to_answer_sec"] is None else r["time_to_answer_sec"],
                     mark(idinfo), mark(c["notes"])))
    h.append("</table></body></html>")
    return "\n".join(h)


def make_handler(cfg, user, password, limit):
    token = None
    if user and password:
        token = "Basic " + base64.b64encode(("%s:%s" % (user, password)).encode()).decode()

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "mivb-smdr/" + VERSION

        def log_message(self, fmt, *a):
            logging.info("web %s %s", self.address_string(), fmt % a)

        def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if "Cache-Control" not in (extra or {}):
                self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if token and self.headers.get("Authorization") != token:
                return self.send(401, "Login required", "text/plain",
                                 {"WWW-Authenticate": 'Basic realm="MiVB call search"'})
            url = urllib.parse.urlsplit(self.path)
            qd = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            params = {k: qd.get(k, "") for k in ("q", "from", "to", "ext", "direction", "outcome")}
            today = dt.date.today().isoformat()
            if url.path == "/" and not any(params.values()):
                params["from"] = params["to"] = today
            for k in ("from", "to"):
                if params[k] and not re.match(r"^\d{4}-\d{2}-\d{2}$", params[k]):
                    params[k] = ""
            try:
                if url.path == "/":
                    res = search_calls(cfg, params["q"], params["from"], params["to"], params["ext"],
                                       params["direction"], params["outcome"], limit)
                    return self.send(200, search_page_html(cfg, params, res, limit))
                if url.path == "/logo":
                    data, ctype = load_logo(cfg)
                    if not data:
                        return self.send(404, "No logo configured", "text/plain")
                    return self.send(200, data, ctype, {"Cache-Control": "max-age=3600"})
                if url.path == "/export.csv":
                    res = search_calls(cfg, params["q"], params["from"], params["to"], params["ext"],
                                       params["direction"], params["outcome"], 10 ** 9)
                    buf = io.StringIO()
                    w = csv.writer(buf)
                    w.writerow(EXPORT_COLS)
                    for r, c in reversed(res):
                        m = dict(r, target=c["target"], disposition=c["disposition"], notes=c["notes"])
                        w.writerow([m.get(k) for k in EXPORT_COLS])
                    return self.send(200, "﻿" + buf.getvalue(), "text/csv; charset=utf-8",
                                     {"Content-Disposition": 'attachment; filename="calls.csv"'})
                if url.path == "/report":
                    res = search_calls(cfg, params["q"], params["from"], params["to"], params["ext"],
                                       params["direction"], params["outcome"], 10 ** 9)
                    rows = [r for r, c in reversed(res)]
                    return self.send(200, build_report_html(rows, params["from"] or "start", params["to"] or today,
                                                            None, params["ext"] or None, cfg))
                return self.send(404, "Not found", "text/plain")
            except sqlite3.OperationalError as ex:
                return self.send(500, "Database not ready yet (%s). Has the collector received any calls?" % e_(ex),
                                 "text/plain")

    return Handler


def e_(x):
    return html.escape(str(x))


def run_web_server(cfg):
    host, port = cfg["web_listen"], cfg["web_port"]
    if not cfg["web_password"]:
        logging.warning("No web password set - anyone who can reach port %d can search call history. "
                        "Set WEB_USER / WEB_PASSWORD (or [web] username/password).", port)
    srv = http.server.ThreadingHTTPServer((host, port),
                                          make_handler(cfg, cfg["web_user"], cfg["web_password"], cfg["web_limit"]))
    logging.info("Call search page on port %d", port)
    srv.serve_forever()


def cmd_serve(args):
    cfg = load_config(args.config)
    setup_logging(None, False)
    try:
        run_web_server(cfg)
    except KeyboardInterrupt:
        pass


# --------------------------------------------------------------------------------------
# Webhook sender  (sends parsed calls to Workflow Studio, Power Automate, n8n, etc.)
# --------------------------------------------------------------------------------------

QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS webhook_queue (
    call_rowid INTEGER PRIMARY KEY,
    queued_at TEXT,
    sent_at TEXT,
    status TEXT DEFAULT 'pending',
    attempts INTEGER DEFAULT 0,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_queue_status ON webhook_queue(status);
"""


def call_payload(r, c):
    """One call as the JSON object sent to the webhook."""
    return {
        "record_id": r["id"],
        "uid": (r.get("raw_hash") or "")[:20],   # permanent unique key: survives reinstalls and new databases
        "call_start": r["call_start"],
        "call_date": r["call_date"],
        "direction": r["direction"],
        "from": r["ani"] if r["direction"] == "inbound" and r["ani"] else r["calling"],
        "calling_party": r["calling"],
        "dialed": c["target"] if r["direction"] != "outbound" else (r["digits_dialed"] or r["called"]),
        "ended_at": r["called"],
        "outcome": c["disposition"],
        "missed_extension": c["missed_ext"],
        "duration_sec": r["duration_sec"],
        "ring_sec": r["time_to_answer_sec"],
        "caller_id": r["ani"],
        "dnis": r["dnis"],
        "trunk": r["trunk"],
        "transfer": XFER_TEXT.get(r["xfer_conf"] or "", ""),
        "third_party": r["third_party"],
        "account_code": r["account_code"],
        "notes": c["notes"],
        "system_id": r["system_id"],
        "call_id": r["call_id"],
        "source_host": r["source_host"],
        "raw": r["raw"],
    }


def hook_filter_ok(r, c, cfg):
    if r["direction"] not in cfg["wh_directions"]:
        return False
    if cfg["wh_missed_only"] and not c["missed_ext"]:
        return False
    return True


class WebhookSender(threading.Thread):
    """Sends queued calls to the webhook URL according to the [webhook] settings.

    mode = per_call  : sends within a few seconds of each call ending (one or more calls per POST)
    mode = batch     : sends everything waiting every interval_minutes
    mode = schedule  : sends only at the listed times of day
    max_posts_per_hour caps how often the workflow is triggered in any mode.
    """

    def __init__(self, cfg, store, stop_evt):
        super().__init__(daemon=True, name="webhook")
        self.cfg, self.store, self.stop_evt = cfg, store, stop_evt
        self.sent_times = []
        self.last_batch = time.time()
        self.fired_today = set()
        self.backoff_until = 0
        self.backoff = 30

    def due(self):
        now = time.time()
        mode = self.cfg["wh_mode"]
        if now < self.backoff_until:
            return False
        if mode == "batch":
            return now - self.last_batch >= self.cfg["wh_interval"] * 60
        if mode == "schedule":
            hm = dt.datetime.now().strftime("%H:%M")
            key = dt.date.today().isoformat() + hm
            if hm in self.cfg["wh_times"] and key not in self.fired_today:
                self.fired_today.add(key)
                return True
            return False
        return True  # per_call

    def rate_ok(self):
        cap = self.cfg["wh_max_per_hour"]
        now = time.time()
        self.sent_times = [t for t in self.sent_times if now - t < 3600]
        return not cap or len(self.sent_times) < cap

    def pending(self, limit):
        with self.store.lock:
            cur = self.store.db.execute(
                "SELECT c.* FROM webhook_queue q JOIN calls c ON c.id = q.call_rowid "
                "WHERE q.status = 'pending' ORDER BY q.call_rowid LIMIT ?", (limit,))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def mark(self, ids, status, err=None):
        if not ids:
            return
        now = dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")
        with self.store.lock:
            self.store.db.executemany(
                "UPDATE webhook_queue SET status=?, sent_at=?, attempts=attempts+1, last_error=? WHERE call_rowid=?",
                [(status, now if status != "pending" else None, err, i) for i in ids])
            self.store.db.commit()

    def send_once(self):
        """Send one batch. Returns True if more calls are still waiting."""
        rows = self.pending(self.cfg["wh_max_batch"] * 3)
        if not rows:
            return False
        keep, skip = [], []
        for r in rows:
            c = classify(r, self.cfg)
            (keep if hook_filter_ok(r, c, self.cfg) else skip).append((r, c))
        self.mark([r["id"] for r, _ in skip], "skipped")
        keep = keep[: self.cfg["wh_max_batch"]]
        if not keep:
            return len(rows) > len(skip)
        ok, err = post_webhook(self.cfg, [call_payload(r, c) for r, c in keep])
        ids = [r["id"] for r, _ in keep]
        self.sent_times.append(time.time())
        status_set("sender", "last", attempt=now_str(), ok=ok, info=err)
        if ok:
            status_set("sender", "last", last_ok=now_str())
            self.mark(ids, "sent")
            self.backoff = 30
            logging.info("send: sent %d call(s)", len(ids))
            return True
        self.mark(ids, "pending", err)
        self.backoff_until = time.time() + self.backoff
        logging.warning("send: send failed (%s) - %d call(s) kept, retrying in %ds", err, len(ids), self.backoff)
        self.backoff = min(self.backoff * 2, 1800)
        return False

    def run(self):
        logging.info("send: mode=%s url=%s", self.cfg["wh_mode"], self.cfg["wh_url"])
        while not self.stop_evt.wait(2 if self.cfg["wh_mode"] == "per_call" else 5):
            try:
                if not self.due():
                    continue
                self.last_batch = time.time()
                # drain the queue in batches, respecting the hourly cap
                while self.rate_ok() and self.send_once():
                    if self.cfg["wh_mode"] == "per_call":
                        break
            except Exception:
                logging.exception("send: unexpected error")


def http_request(method, url, data=None, headers=None, timeout=30):
    """Minimal HTTP(S) client on http.client: header names are sent exactly as written
    and HTTPS_PROXY / HTTP_PROXY are honoured. Returns (status, headers_dict, body_bytes)."""
    import http.client
    import ssl
    u = urllib.parse.urlsplit(url)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    port = u.port or (443 if u.scheme == "https" else 80)
    proxy = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")) if u.scheme == "https" else \
        (os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy"))
    if proxy:
        p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        host, hport = p.hostname, p.port or 8080
    else:
        host, hport = u.hostname, port
    if u.scheme == "https":
        conn = http.client.HTTPSConnection(host, hport, timeout=timeout, context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(host, hport, timeout=timeout)
    if proxy:
        conn.set_tunnel(u.hostname, port)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        hdrs = [("User-Agent", "mivb-smdr/" + VERSION)] + list((headers or {}).items())
        if data is not None:
            hdrs.append(("Content-Length", str(len(data))))
        for k, v in hdrs:
            conn.putheader(k, v)
        conn.endheaders(data)
        resp = conn.getresponse()
        body = resp.read(1024 * 1024)
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def post_webhook(cfg, calls, test=False, extra=None):
    """Send one batch. Returns (ok, info).

    google_sheets: the secret goes in the JSON body (Apps Script cannot read headers).
    Apps Script answers POST with a 302; the real result ({"ok": true/false}) is behind the
    redirect, so it is fetched and checked - a batch only counts as sent when ok is true.
    generic: any 2xx/3xx response counts as sent.
    """
    body = {
        "source": "mivb-smdr",
        "version": VERSION,
        "site": cfg.get("site_name", ""),
        "sent_at": dt.datetime.now().replace(microsecond=0).isoformat(sep=" "),
        "count": len(calls),
        "test": test,
        "calls": calls,
    }
    if extra:
        body.update(extra)
    sheets = cfg.get("wh_target") == "google_sheets"
    if sheets:
        body["secret"] = cfg.get("wh_secret", "")
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    headers.update(cfg["wh_headers"])
    try:
        code, rh, rb = http_request("POST", cfg["wh_url"], data, headers, cfg["wh_timeout"])
        hops = 0
        while code in (301, 302, 303, 307, 308) and rh.get("location") and hops < 5:
            hops += 1
            loc = urllib.parse.urljoin(cfg["wh_url"], rh["location"])
            if code in (307, 308):
                code, rh, rb = http_request("POST", loc, data, headers, cfg["wh_timeout"])
            else:
                code, rh, rb = http_request("GET", loc, None, {}, cfg["wh_timeout"])
    except Exception as ex:
        return False, str(ex)
    text = rb.decode("utf-8", "replace").strip()
    if not sheets:
        if 200 <= code < 400:
            return True, "HTTP %d" % code
        return False, "HTTP %d%s" % (code, (" - " + text[:200]) if text else "")
    # Google Sheets: insist on the script's own JSON answer
    if code >= 400:
        return False, "HTTP %d from Google%s" % (code, (" - " + text[:200]) if text else "")
    try:
        res = json.loads(text)
    except ValueError:
        hint = ""
        if "<html" in text.lower() or "accounts.google.com" in text:
            hint = " (Google returned a web page - check the Apps Script is deployed as a Web app with access 'Anyone')"
        return False, "Apps Script did not return JSON%s" % hint
    if res.get("ok") and extra and extra.get("action"):
        if "removed" not in res:
            return False, "the sheet's script is older than v1.7.0 and cannot remove rows"
        return True, "%s demo row(s) removed from the sheet" % res["removed"]
    if res.get("ok"):
        return True, "%s row(s) written to the sheet, %s duplicate(s) skipped" % (
            res.get("written", "?"), res.get("skipped_duplicates", 0))
    return False, "Apps Script: %s" % res.get("error", "unknown error")


def cmd_webhook_test(args):
    cfg = load_config(args.config)
    if not cfg["wh_url"]:
        sys.exit("Sending is not set up: SHEETS_URL in the .env file (or [webhook] url).")
    sample = {
        "record_id": 0, "uid": "test-" + dt.datetime.now().strftime("%Y%m%d%H%M%S"), "call_start": dt.datetime.now().replace(microsecond=0).isoformat(sep=" "),
        "call_date": dt.date.today().isoformat(), "direction": "inbound", "from": "6125551000",
        "calling_party": "T0001", "dialed": "5103", "ended_at": "4401", "outcome": "forwarded to voicemail",
        "missed_extension": "5103", "duration_sec": 42, "ring_sec": None, "caller_id": "6125551000",
        "dnis": "5103", "trunk": "T0001", "transfer": "", "third_party": "", "account_code": "",
        "notes": "TEST RECORD from mivb_smdr webhook-test", "system_id": "133", "call_id": "",
        "source_host": "test", "raw": "",
    }
    ok, info = post_webhook(cfg, [sample], test=True)
    print(("OK: " if ok else "FAILED: ") + info)
    sys.exit(0 if ok else 1)


def cmd_webhook_queue(args):
    """Queue past calls for sending (backfill), or show queue status."""
    cfg = load_config(args.config)
    store = Store(db_path(cfg))
    if args.start or args.end:
        start, end = date_range(args)
        with store.lock:
            n = store.db.execute(
                "INSERT OR IGNORE INTO webhook_queue (call_rowid, queued_at) "
                "SELECT id, datetime('now','localtime') FROM calls WHERE call_date BETWEEN ? AND ?",
                (start, end)).rowcount
            store.db.commit()
        print("Queued %d call(s) from %s to %s. The running collector will send them." % (n, start, end))
    with store.lock:
        for status, n, err in store.db.execute(
                "SELECT status, COUNT(*), MAX(last_error) FROM webhook_queue GROUP BY status"):
            print("  %-8s %d%s" % (status, n, ("   last error: %s" % err) if err and status == "pending" else ""))



# --------------------------------------------------------------------------------------
# Demo calls: a handful of sample calls to show the web page and Google Sheet working
# --------------------------------------------------------------------------------------

DEMO_SOURCE = "demo"
DEMO_COUNT = 10


def _er2_line(fields):
    """Build one ER2 SMDR record from {(first_col, last_col): value}."""
    buf = [" "] * 207
    for (a, z), v in fields.items():
        v = str(v)[:z - a + 1].ljust(z - a + 1)
        buf[a - 1:z] = list(v)
    return "".join(buf).rstrip()


def _demo_parties(store, cfg):
    vm = cfg.get("vm_pilots", set()) | cfg.get("vm_ports", set())
    exts, trunks, sysid = [], [], ""
    with store.lock:
        for (n,) in store.db.execute(
                "SELECT extension FROM calls WHERE extension <> '' AND source_host <> ? "
                "GROUP BY extension ORDER BY COUNT(*) DESC LIMIT 20", (DEMO_SOURCE,)):
            if n and party_kind(n) == "station" and n not in vm and len(n) <= 7 and n not in exts:
                exts.append(n)
        for (t,) in store.db.execute(
                "SELECT trunk FROM calls WHERE trunk <> '' AND source_host <> ? "
                "GROUP BY trunk ORDER BY COUNT(*) DESC LIMIT 4", (DEMO_SOURCE,)):
            trunks.append(t)
        row = store.db.execute("SELECT system_id FROM calls WHERE system_id <> '' AND source_host <> ? "
                               "ORDER BY id DESC LIMIT 1", (DEMO_SOURCE,)).fetchone()
        if row:
            sysid = row[0]
    for n in ("5101", "5102", "5103", "5104", "5105"):
        if len(exts) >= 5:
            break
        if n not in exts:
            exts.append(n)
    trunks = [t for t in trunks if TRUNK_RE.match(t or "")] or ["T0001", "T0002"]
    return exts[:5], trunks, sysid


def demo_records(store, cfg, now=None):
    """Ten realistic calls that ended during the last hour, as ER2 SMDR lines."""
    import random
    rnd = random.Random()
    now = (now or dt.datetime.now()).replace(microsecond=0)
    a, b, c, d, e = _demo_parties(store, cfg)[0]
    trunks, sysid = _demo_parties(store, cfg)[1:]
    pilots = sorted(cfg.get("vm_pilots", set()))
    ports = sorted(cfg.get("vm_ports", set()))
    def ext_num():
        return "555%04d" % rnd.randint(100, 9999)
    def caller():
        return "%03d555%04d" % (rnd.choice([212, 312, 415, 512, 612, 720]), rnd.randint(100, 9999))
    T = lambda: rnd.choice(trunks)
    # (direction label, calling, digits dialed, called, ring, completion, fwd, xfer, third, ani, dnis, dur)
    plan = [
        (T(), b, b, "0004", " ", " ", " ", "", caller(), b, 214),
        (T(), a, a, "0006", " ", " ", "T", c, caller(), a, 398),
        (T(), c, c, "****", " ", " ", " ", "", caller(), c, 22),
        (a, "9" + ext_num(), T(), "0012", " ", " ", " ", "", "", "", 305),
        (b, "9" + ext_num(), T(), "0009", " ", " ", " ", "", "", "", 127),
        (a, b, b, "0003", "I", " ", " ", "", "", "", 162),
        (b, d, d, "****", "I", " ", " ", "", "", "", 18),
        None,  # forwarded to voicemail (needs voicemail numbers)
        (T(), d, d, "0005", " ", " ", " ", "", caller(), d, 541),
        (e, "9" + ext_num(), T(), "0007", " ", " ", " ", "", "", "", 76),
    ]
    if pilots and ports:
        plan[7] = (a, "%s %s" % (e, pilots[0]), ports[0], "0002", "I", "F", " ", "", "", "", 35)
    else:
        plan[7] = (e, a, a, "0002", "I", " ", " ", "", "", "", 94)
    lines = []
    start = now - dt.timedelta(minutes=55)
    for i, (calling, digits, called, ring, comp, fwd, xfer, third, ani, dnis, dur) in enumerate(plan):
        t0 = start + dt.timedelta(minutes=5 * i, seconds=rnd.randint(0, 50))
        if t0 + dt.timedelta(seconds=dur) > now - dt.timedelta(seconds=30):
            t0 = now - dt.timedelta(seconds=dur + 30)
        line = _er2_line({
            (2, 6): t0.strftime("%m/%d"), (8, 16): t0.strftime("%H:%M:%S"),
            (18, 27): "%04d:%02d:%02d" % (dur // 3600, dur % 3600 // 60, dur % 60),
            (29, 35): calling, (37, 40): ring, (42, 67): digits, (68, 68): comp, (69, 69): fwd,
            (70, 76): called, (85, 85): xfer, (87, 93): third, (108, 110): sysid,
            (114, 133): ani, (135, 144): dnis,
        })
        lines.append((t0 + dt.timedelta(seconds=dur), line))
    return lines


def _confirm(question, assume_yes):
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        sys.exit("Add --yes to confirm (no keyboard available to ask).")
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_demo(args):
    cfg = load_config(args.config)
    sending = bool(cfg["wh_url"])
    sheets = sending and cfg.get("wh_target") == "google_sheets"
    store = Store(db_path(cfg), queue_webhook=sending)

    if args.remove:
        with store.lock:
            n = store.db.execute("SELECT COUNT(*) FROM calls WHERE source_host = ?", (DEMO_SOURCE,)).fetchone()[0]
        print("Demo calls in the call history: %d" % n)
        if not _confirm("Remove all demo calls%s?" % (" from the call history and the Google Sheet" if sheets else ""),
                        args.yes):
            print("Nothing changed.")
            return
        with store.lock:
            store.db.execute("DELETE FROM webhook_queue WHERE call_rowid IN "
                             "(SELECT id FROM calls WHERE source_host = ?)", (DEMO_SOURCE,))
            n = store.db.execute("DELETE FROM calls WHERE source_host = ?", (DEMO_SOURCE,)).rowcount
            store.db.commit()
        print("  Removed %d demo call(s) from the call history (web page)." % n)
        if sheets:
            ok, info = post_webhook(cfg, [], extra={"action": "remove_demo"})
            if ok:
                print("  " + info + ".")
            else:
                print("  Google Sheet: could not remove the demo rows (%s)." % info)
                print("  Delete them by hand: filter the Source column for 'demo' and delete those rows,")
                print("  or update the sheet's script and use MiVB Call Log > Remove demo rows.")
        return

    print("This adds %d sample calls, marked DEMO, to the call history%s." %
          (DEMO_COUNT, " and the Google Sheet" if sheets else ""))
    print("Remove them before handing over to the customer:  smdr demo --remove")
    if not _confirm("Add the sample calls?", args.yes):
        print("Nothing changed.")
        return
    added = 0
    for received, line in demo_records(store, cfg):
        rec = parse_record(line, "er2", True, False, 24, received, DEMO_SOURCE)
        if rec:
            added += store.insert(rec)
    print("  Added %d sample call(s), all ended in the last hour." % added)
    if not cfg["features"] or "web" in cfg["features"]:
        print("  Web page: they show now (today's calls). Notes say 'DEMO sample call'.")
    if sending:
        mins = cfg.get("wh_interval", 1) if cfg.get("wh_mode") == "batch" else None
        print("  Google Sheet: the running collector sends them%s. Source column = demo." %
              (" within about %s minute(s)" % mins if mins else " at the next scheduled send"))

# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def setup_logging(path=None, verbose=False):
    import logging.handlers
    handlers = [logging.StreamHandler(sys.stdout)]
    if path:
        handlers.append(logging.handlers.RotatingFileHandler(path, maxBytes=5 * 1024 * 1024,
                                                             backupCount=3, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", handlers=handlers, force=True)


def cmd_init(args):
    if os.path.exists(args.config):
        sys.exit("%s already exists - not overwriting." % args.config)
    with open(args.config, "w", encoding="utf-8") as fh:
        fh.write(SAMPLE_CONFIG)
    print("Created %s - edit hosts and the [format] section to match the SMDR Options form." % args.config)


def main(argv=None):
    p = argparse.ArgumentParser(description="MiVoice Business SMDR call history collector and reporter")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_, aliases=()):
        sp = sub.add_parser(name, help=help_, aliases=list(aliases))
        sp.add_argument("-c", "--config", default=os.environ.get("MIVB_SMDR_CONFIG", DEFAULT_CONFIG_NAME), help="config file (default mivb_smdr.ini; Docker uses environment variables)")
        sp.set_defaults(fn=fn)
        return sp

    add("init", cmd_init, "create a starter mivb_smdr.ini")
    add("serve", cmd_serve, "run the call search web page")
    sp = add("run", cmd_run, "Docker: run the collector, plus the web page if FEATURES includes web")
    sp.add_argument("-v", "--verbose", action="store_true")
    add("health", cmd_health, "show status; exit 1 if the collector is not running (Docker health check)",
        aliases=["status"])
    add("webhook-test", cmd_webhook_test, "send one sample call to the Google Sheet / webhook",
        aliases=["test-sheets"])
    sp = add("webhook-queue", cmd_webhook_queue, "show the send queue, or queue past calls (--from/--to)",
        aliases=["queue"])
    sp.add_argument("--from", dest="start", help="queue calls from this date (YYYY-MM-DD)")
    sp.add_argument("--to", dest="end", help="queue calls up to this date (default today)")
    sp = add("demo", cmd_demo, "add 10 sample calls (marked DEMO) to show the web page and sheet; --remove takes them out")
    sp.add_argument("--remove", action="store_true", help="remove all demo calls (call history and Google Sheet)")
    sp.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    sp = add("collect", cmd_collect, "connect to the controller(s) and record calls")
    sp.add_argument("--echo", action="store_true", help="also print each record to the screen")
    sp.add_argument("-v", "--verbose", action="store_true")
    sp = add("rawtest", cmd_rawtest, "connect and print raw records (connectivity test)")
    sp.add_argument("--host", help="controller IP (default: first host in config)")
    sp = add("parse", cmd_parse, "parse one pasted record and show every field")
    sp.add_argument("record", help="the SMDR line, in quotes")
    sp.add_argument("--layout", help="override layout: standard, extended, er1, er2, auto")
    sp = add("import", cmd_import, "load raw log files into the database")
    sp.add_argument("files", nargs="+")
    sp.add_argument("--host", help="label for the source controller")
    for name, fn, h in (("export", cmd_export, "export calls to CSV"),
                        ("report", cmd_report, "build an HTML call report")):
        sp = add(name, fn, h)
        sp.add_argument("--from", dest="start", help="start date YYYY-MM-DD (default: 7 days ago)")
        sp.add_argument("--to", dest="end", help="end date YYYY-MM-DD (default: today)")
        sp.add_argument("--extension", help="only calls involving this extension")
        sp.add_argument("-o", "--out", help="output file")
        if name == "report":
            sp.add_argument("--title", help="report title (e.g. the customer name)")

    args = p.parse_args(argv)
    if args.cmd not in ("collect", "run", "serve"):
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    args.fn(args)


if __name__ == "__main__":
    main()
