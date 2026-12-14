#!/usr/bin/env bash
# install.sh - install or update the MiVB SMDR collector appliance.
#
# Supports Ubuntu / Debian and Rocky Linux / RHEL / AlmaLinux 8+.
# The collector service is always installed. Choose one or both optional features:
#   web      - call search web page, reports and CSV export (port 8080)
#   sheets   - send every call to a Google Sheet (Apps Script web app)
#
# Interactive:   sudo bash ./install.sh
# Unattended:    sudo bash ./install.sh --controller 192.168.100.133 --features web,sheets \
#                  --site-name 'Customer Name' \
#                  --sheets-url 'https://script.google.com/macros/s/.../exec' \
#                  --sheets-secret 'xxxx' --vm-pilots 4400 --vm-ports 4401-4416
#
# Re-running is safe: existing settings are kept and only the values you give are changed.
set -euo pipefail

APP=/opt/mivb-smdr
DATA=/var/lib/mivb-smdr
CONF_DIR=/etc/mivb-smdr
CONF=$CONF_DIR/mivb_smdr.ini
SVC_USER=mivb-smdr
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../mivb_smdr.py"; [[ -f "$SRC" ]] || SRC="$HERE/mivb_smdr.py"
OS_RELEASE=${OS_RELEASE:-/etc/os-release}
SYSTEMD_DIR=${SYSTEMD_DIR:-/etc/systemd/system}

CONTROLLER="" FEATURES="" WH_URL="" WH_SECRET="" WH_MODE="" WH_INTERVAL="" SITE=""
VM_PILOTS="" VM_PORTS="" WEB_USER="" WEB_PASS="" WEB_PORT="" ASSUME_YES=0

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
say()  { printf '%s\n' "$*"; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --controller)      CONTROLLER="$2"; shift 2;;
    --features)        FEATURES="$2"; shift 2;;
    --sheets-url|--webhook-url)       WH_URL="$2"; shift 2;;
    --sheets-secret|--webhook-secret) WH_SECRET="$2"; shift 2;;
    --send-mode|--webhook-mode)       WH_MODE="$2"; shift 2;;
    --site-name)       SITE="$2"; shift 2;;
    --interval)        WH_INTERVAL="$2"; shift 2;;
    --vm-pilots)       VM_PILOTS="$2"; shift 2;;
    --vm-ports)        VM_PORTS="$2"; shift 2;;
    --web-user)        WEB_USER="$2"; shift 2;;
    --web-password)    WEB_PASS="$2"; shift 2;;
    --web-port)        WEB_PORT="$2"; shift 2;;
    -y|--yes)          ASSUME_YES=1; shift;;
    -h|--help)         usage;;
    # backwards compatible: first bare argument(s) = controller IP(s)
    *)                 CONTROLLER="${CONTROLLER:+$CONTROLLER,}$1"; shift;;
  esac
done

[[ $EUID -eq 0 ]] || die "run with sudo: sudo bash ./install.sh"
[[ -f "$SRC" ]] || die "mivb_smdr.py not found next to the linux folder"

# ---------------------------------------------------------------- OS + Python
OS_PRETTY=$( . "$OS_RELEASE"; echo "${PRETTY_NAME:-${ID:-unknown}}" )
OS_IDS=$( . "$OS_RELEASE"; echo "${ID:-} ${ID_LIKE:-}" )
OS_FAMILY=""
case " $OS_IDS " in
  *" debian "*|*" ubuntu "*) OS_FAMILY=debian;;
  *" rhel "*|*" fedora "*|*" centos "*|*" rocky "*|*" almalinux "*) OS_FAMILY=rhel;;
esac
[[ -n "$OS_FAMILY" ]] || die "unsupported OS '$OS_PRETTY' (need Ubuntu/Debian or Rocky/RHEL)"
say "Detected: $OS_PRETTY ($OS_FAMILY)"

find_python() {
  for p in python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3 python3.14; do
    local bin; bin=$(command -v "$p" 2>/dev/null) || continue
    if "$bin" -c 'import sys,sqlite3; sys.exit(0 if sys.version_info >= (3,8) else 1)' 2>/dev/null; then
      echo "$bin"; return 0
    fi
  done
  return 1
}
PY=$(find_python || true)
if [[ -z "$PY" ]]; then
  say "Python 3.8+ not found - installing..."
  if [[ $OS_FAMILY == debian ]]; then
    apt-get update -y && apt-get install -y python3
  else
    dnf install -y python3.11 || dnf install -y python39 || dnf install -y python3
  fi
  PY=$(find_python) || die "could not install Python 3.8 or newer"
fi
say "Using Python: $PY ($("$PY" -V 2>&1))"

# ---------------------------------------------------------------- questions
ask() {  # ask VAR "prompt" "default"
  local var=$1 prompt=$2 def=${3:-} ans
  if [[ -n "${!var}" ]]; then return; fi
  if [[ $ASSUME_YES -eq 1 || ! -t 0 ]]; then printf -v "$var" '%s' "$def"; return; fi
  read -r -p "$prompt${def:+ [$def]}: " ans
  printf -v "$var" '%s' "${ans:-$def}"
}
ask_secret() {
  local var=$1 prompt=$2 ans
  if [[ -n "${!var}" || $ASSUME_YES -eq 1 || ! -t 0 ]]; then return; fi
  read -r -s -p "$prompt: " ans; echo
  printf -v "$var" '%s' "$ans"
}

existing() {  # existing SECTION KEY  -> value from current config, if any
  [[ -f "$CONF" ]] || return 0
  "$PY" - "$CONF" "$1" "$2" <<'PYEOF'
import sys, configparser
cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"), strict=False)
cp.read(sys.argv[1])
print(cp.get(sys.argv[2], sys.argv[3], fallback=""))
PYEOF
}

ask CONTROLLER "MiVB controller IP address(es), comma separated" "$(existing collector hosts)"
[[ -n "$CONTROLLER" ]] || die "a controller IP is required (--controller)"
ask SITE "Customer / site name (shown on reports)" "$(existing collector site_name)"

if [[ -z "$FEATURES" ]]; then
  cur=""
  [[ -f "$SYSTEMD_DIR/mivb-smdr-web.service" ]] && cur="web"
  [[ -n "$(existing webhook url)" ]] && cur="${cur:+$cur,}sheets"
  if [[ $ASSUME_YES -eq 1 || ! -t 0 ]]; then
    FEATURES=${cur:-web}
  else
    say ""
    say "Which features?"
    say "  1) Web page only      (search, reports, CSV on port 8080)"
    say "  2) Google Sheets only (send every call to a Google Sheet - lightest)"
    say "  3) Both"
    read -r -p "Choose 1, 2 or 3${cur:+ [current: $cur]}: " choice
    case "${choice:-}" in
      1) FEATURES=web;; 2) FEATURES=sheets;; 3) FEATURES=web,sheets;;
      "") FEATURES=${cur:-web};; *) die "choose 1, 2 or 3";;
    esac
  fi
fi
WANT_WEB=0; WANT_HOOK=0
[[ ",$FEATURES," == *",web,"* ]] && WANT_WEB=1
[[ ",$FEATURES," == *",webhook,"* || ",$FEATURES," == *",sheets,"* ]] && WANT_HOOK=1
[[ $WANT_WEB -eq 1 || $WANT_HOOK -eq 1 ]] || die "--features must include web and/or sheets"

ask VM_PILOTS "Voicemail pilot number(s), e.g. 4400 (blank if none)" "$(existing voicemail pilots)"
ask VM_PORTS  "Voicemail port range, e.g. 4401-4416 (blank if none)" "$(existing voicemail ports)"

if [[ $WANT_HOOK -eq 1 ]]; then
  ask WH_URL "Google Apps Script web app URL (ends in /exec)" "$(existing webhook url)"
  [[ -n "$WH_URL" ]] || die "sheets feature needs --sheets-url"
  if [[ -z "$WH_SECRET" && -z "$(existing webhook secret)" ]]; then
    ask_secret WH_SECRET "Sheets shared secret (SHARED_SECRET in the Apps Script, input hidden)"
  fi
  ask WH_MODE "Send mode: per_call, batch or schedule" "$(existing webhook mode | grep . || echo batch)"
  ask WH_INTERVAL "Batch interval in minutes" "$(existing webhook interval_minutes | grep . || echo 1)"
fi
if [[ $WANT_WEB -eq 1 ]]; then
  ask WEB_PORT "Web page port" "$(existing web port | grep . || echo 8080)"
  ask WEB_USER "Web page login username" "$(existing web username | grep . || echo admin)"
  if [[ -z "$WEB_PASS" && -z "$(existing web password)" ]]; then
    ask_secret WEB_PASS "Web page login password (input hidden)"
  fi
fi

# ---------------------------------------------------------------- files
id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /usr/sbin/nologin "$SVC_USER"
install -d -o root -g root -m 755 "$APP" "$CONF_DIR"
install -d -o "$SVC_USER" -g "$SVC_USER" -m 755 "$DATA"
install -o root -g root -m 755 "$SRC" "$APP/mivb_smdr.py"
[[ -f "$(dirname "$SRC")/default-logo.png" ]] && install -o root -g root -m 644 "$(dirname "$SRC")/default-logo.png" "$APP/default-logo.png"

if [[ ! -f "$CONF" ]]; then
  "$PY" "$APP/mivb_smdr.py" init -c "$CONF" >/dev/null
  say "Created $CONF"
fi
# config holds secrets: readable by root and the service account only
chown root:"$SVC_USER" "$CONF"; chmod 640 "$CONF"

set_ini() {  # set_ini SECTION KEY VALUE  (edits in place, keeps comments)
  "$PY" - "$CONF" "$1" "$2" "$3" <<'PYEOF'
import sys, re
path, sec, key, val = sys.argv[1:5]
if re.search(r"\s[;#]", val):
    sys.exit("ERROR: the value for %s contains a space followed by ; or # - the settings file would "
             "treat the rest as a comment. Choose a value without ' ;' or ' #'." % key)
lines = open(path, encoding="utf-8").read().splitlines()
start = None
for i, l in enumerate(lines):
    if l.strip().lower() == "[%s]" % sec.lower():
        start = i
        break
if start is None:
    lines += ["", "[%s]" % sec, "%s = %s" % (key, val)]
else:
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^\s*\[.+\]\s*$", lines[j]):
            end = j
            break
    for j in range(start + 1, end):
        if re.match(r"^\s*%s\s*[=:]" % re.escape(key), lines[j], re.I):
            lines[j] = "%s = %s" % (key, val)
            break
    else:
        ins = end
        while ins > start + 1 and not lines[ins - 1].strip():
            ins -= 1
        lines.insert(ins, "%s = %s" % (key, val))
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PYEOF
}

set_ini collector hosts "$CONTROLLER"
set_ini collector data_dir "$DATA"
[[ -n "$SITE" ]] && set_ini collector site_name "$SITE"
[[ -n "$VM_PILOTS" ]] && set_ini voicemail pilots "$VM_PILOTS"
[[ -n "$VM_PORTS" ]] && set_ini voicemail ports "$VM_PORTS"

if [[ $WANT_HOOK -eq 1 ]]; then
  set_ini webhook url "$WH_URL"
  if [[ "$WH_URL" == *script.google.com* ]]; then
    set_ini webhook target google_sheets
    set_ini webhook headers ""
    [[ -n "$WH_SECRET" ]] && set_ini webhook secret "$WH_SECRET"
  else
    set_ini webhook target generic
    [[ -n "$WH_SECRET" ]] && set_ini webhook headers "x-mitel-shared-secret: $WH_SECRET"
  fi
  [[ -n "$WH_MODE" ]] && set_ini webhook mode "$WH_MODE"
  [[ -n "$WH_INTERVAL" ]] && set_ini webhook interval_minutes "$WH_INTERVAL"
else
  set_ini webhook url ""
fi
if [[ $WANT_WEB -eq 1 ]]; then
  set_ini web port "$WEB_PORT"
  [[ -n "$WEB_USER" ]] && set_ini web username "$WEB_USER"
  [[ -n "$WEB_PASS" ]] && set_ini web password "$WEB_PASS"
fi

# Shortcut command: mivb-smdr <command>
#  - re-runs itself with sudo (the settings file holds secrets and is not world-readable)
#  - database commands run as the service account; report/export files are handed back to you
cat > /usr/local/bin/mivb-smdr <<WRAP
#!/usr/bin/env bash
if [[ \$EUID -ne 0 ]]; then exec sudo "\$0" "\$@"; fi
cmd="\${1:-}"; shift || true
case "\$cmd" in
  report|export)
    out=""; args=("\$@")
    for ((i=0; i<\${#args[@]}; i++)); do
      case "\${args[i]}" in -o|--out) out="\${args[i+1]:-}";; esac
    done
    "$PY" "$APP/mivb_smdr.py" "\$cmd" -c "$CONF" "\$@"; rc=\$?
    if [[ -n "\$out" && -n "\${SUDO_USER:-}" && -f "\$out" ]]; then chown "\$SUDO_USER": "\$out"; fi
    exit \$rc;;
  ""|-h|--help|--version)
    exec "$PY" "$APP/mivb_smdr.py" \$cmd "\$@";;
  *)
    exec runuser -u $SVC_USER -- "$PY" "$APP/mivb_smdr.py" "\$cmd" -c "$CONF" "\$@";;
esac
WRAP
chmod 755 /usr/local/bin/mivb-smdr

# ---------------------------------------------------------------- services
write_unit() {  # write_unit NAME TEMPLATE
  sed -e "s#@PYTHON@#$PY#g" -e "s#@APP@#$APP#g" -e "s#@CONF@#$CONF#g" -e "s#@DATA@#$DATA#g" \
      -e "s#@USER@#$SVC_USER#g" "$HERE/$2" > "$SYSTEMD_DIR/$1"
  chmod 644 "$SYSTEMD_DIR/$1"
}
write_unit mivb-smdr.service mivb-smdr.service
systemctl daemon-reload
systemctl enable mivb-smdr.service >/dev/null 2>&1 || true
systemctl restart mivb-smdr.service

if [[ $WANT_WEB -eq 1 ]]; then
  write_unit mivb-smdr-web.service mivb-smdr-web.service
  systemctl daemon-reload
  systemctl enable mivb-smdr-web.service >/dev/null 2>&1 || true
  systemctl restart mivb-smdr-web.service
  # open the firewall if one is active
  if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    firewall-cmd --permanent --add-port="${WEB_PORT}/tcp" >/dev/null && firewall-cmd --reload >/dev/null
    say "firewalld: opened ${WEB_PORT}/tcp"
  elif command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow "${WEB_PORT}/tcp" >/dev/null
    say "ufw: opened ${WEB_PORT}/tcp"
  fi
else
  if [[ -f "$SYSTEMD_DIR/mivb-smdr-web.service" ]]; then
    systemctl disable --now mivb-smdr-web.service >/dev/null 2>&1 || true
    rm -f "$SYSTEMD_DIR/mivb-smdr-web.service"
    systemctl daemon-reload
    say "Web page turned off (mivb-smdr-web removed)"
  fi
fi

# ---------------------------------------------------------------- summary
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
say ""
say "MiVB SMDR collector $("$PY" "$APP/mivb_smdr.py" --version) installed"
say "  Controller(s):  $CONTROLLER"
say "  Features:       $FEATURES"
say "  Settings:       $CONF"
say "  Status:         systemctl status mivb-smdr"
say "  Live log:       journalctl -u mivb-smdr -f"
[[ $WANT_WEB -eq 1 ]]  && say "  Search page:    http://${IP:-<this-ip>}:${WEB_PORT}/"
[[ $WANT_HOOK -eq 1 ]] && say "  Test sheet:     mivb-smdr test-sheets"
[[ $WANT_HOOK -eq 1 ]] && say "  Send queue:     mivb-smdr queue"
say "  Health:         mivb-smdr status"
say ""
say "Next: on the MiVB, set SMDR - External/Internal = Yes in the Class of Service, then make a test call."
