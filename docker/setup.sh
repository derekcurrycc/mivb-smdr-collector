#!/usr/bin/env bash
# =====================================================================
#  MiVB SMDR Collector - setup wizard (Docker)
#
#  Run from this folder:   bash setup.sh
#
#  Asks a few questions, writes the .env settings file, starts the
#  container and runs the acceptance tests. Safe to run again at any
#  time to change settings or update to a new version - your current
#  answers are offered as defaults and your call history is kept.
# =====================================================================
set -uo pipefail
cd "$(dirname "$0")"

ENV_FILE=.env
CONTAINER=mivb-smdr
B=$'\e[1m'; G=$'\e[32m'; R=$'\e[31m'; Y=$'\e[33m'; N=$'\e[0m'
[[ -t 1 ]] || { B=""; G=""; R=""; Y=""; N=""; }

say()   { printf '%s\n' "$*"; }
ok()    { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
warn()  { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
bad()   { printf '  %s✘%s %s\n' "$R" "$N" "$*"; }
die()   { printf '\n%sSetup stopped:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }
title() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }

# ------------------------------------------------------------ Docker present?
title "MiVB SMDR Collector - setup"
DOCKER="docker"
if ! command -v docker >/dev/null 2>&1; then
  warn "Docker is not installed on this computer."
  read -r -p "  Install Docker now? [Y/n] " a || die "no answer (input ended)"
  [[ "${a:-Y}" =~ ^[Yy] ]] || die "Docker is required. See README.md, 'What you need'."
  curl -fsSL https://get.docker.com | sudo sh || die "Docker install failed."
  sudo usermod -aG docker "$USER" || true
  warn "Added $USER to the docker group - log out and back in later so 'docker' works without sudo."
fi
if ! docker info >/dev/null 2>&1; then
  if sudo -n true 2>/dev/null || sudo true; then
    DOCKER="sudo docker"
    sudo docker info >/dev/null 2>&1 || die "Docker is installed but not running. Try: sudo systemctl start docker"
  else
    die "Can't talk to Docker. Run as a user in the docker group, or with sudo."
  fi
fi
$DOCKER compose version >/dev/null 2>&1 || die "Docker Compose plugin missing. Install 'docker-compose-plugin' (included with get.docker.com)."
ok "Docker $($DOCKER version --format '{{.Server.Version}}' 2>/dev/null) with Compose is ready"

# ------------------------------------------------------------ current values
declare -A CUR=()
if [[ -f "$ENV_FILE" ]]; then
  while IFS= read -r line; do
    [[ "$line" =~ ^([A-Z_]+)=(.*)$ ]] || continue
    v="${BASH_REMATCH[2]}"; v="${v#\'}"; v="${v%\'}"; v="${v#\"}"; v="${v%\"}"
    CUR["${BASH_REMATCH[1]}"]="$v"
  done < "$ENV_FILE"
  ok "Found existing settings - press Enter to keep each current value"
fi
cur() { printf '%s' "${CUR[$1]:-${2:-}}"; }

ask() {  # ask VAR "Question" default
  local __v=$1 q=$2 d=${3:-} a
  read -r -p "  $q${d:+ [$d]}: " a || die "no answer (input ended)"
  printf -v "$__v" '%s' "${a:-$d}"
}
ask_secret() {  # ask_secret VAR "Question" has_current(0/1)
  local __v=$1 q=$2 has=$3 a
  read -r -s -p "  $q${has:+$([[ $has == 1 ]] && echo ' [Enter = keep current]')}: " a || die "no answer (input ended)"; echo
  printf -v "$__v" '%s' "$a"
}
check_value() {  # refuse characters that would break the settings file
  [[ "$2" == *"'"* || "$2" == *$'\n'* ]] && { bad "$1 can't contain a single quote ('). Please choose another."; return 1; }
  return 0
}

# ------------------------------------------------------------ 1. MiVB
title "1. MiVB controller"
say "  The MiVB IP address used for System Administration Tool. Cluster: separate with commas."
while :; do
  ask MIVB "MiVB IP address" "$(cur MIVB_CONTROLLER)"
  [[ -n "$MIVB" ]] || { bad "Required."; continue; }
  check_value "The address" "$MIVB" || continue
  allok=1
  IFS=',' read -ra HOSTS <<< "$MIVB"
  for h in "${HOSTS[@]}"; do
    h="${h// /}"
    if timeout 4 bash -c "exec 3<>/dev/tcp/$h/1752" 2>/dev/null; then
      ok "$h answers on SMDR port 1752"
    else
      allok=0; warn "$h is not answering on TCP 1752 (MiVB off, wrong IP, firewall, or SMDR not ready)"
    fi
  done
  [[ $allok == 1 ]] && break
  read -r -p "  Continue anyway? The collector keeps retrying until it connects. [y/N] " a || die "no answer (input ended)"
  [[ "${a:-N}" =~ ^[Yy] ]] && break
done

# ------------------------------------------------------------ 2. Time zone
title "2. Time zone"
say "  Must match the MiVB's time zone (SMDR times are local). Examples: America/New_York,"
say "  America/Chicago, America/Denver, America/Phoenix, America/Los_Angeles"
HOST_TZ=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo America/Chicago)
while :; do
  ask TZV "Time zone" "$(cur TZ "$HOST_TZ")"
  if [[ -d /usr/share/zoneinfo && ! -f "/usr/share/zoneinfo/$TZV" ]]; then
    bad "'$TZV' is not a known time zone name."; continue
  fi
  break
done

# ------------------------------------------------------------ 3. Customer name
title "3. Customer name"
say "  Shown as the page and report title, e.g. 'Acme Corp - call search'. Blank = 'MiVoice Business'."
while :; do ask SITE "Customer name" "$(cur SITE_NAME)"; check_value "The name" "$SITE" && break; done

# ------------------------------------------------------------ 4. Features
title "4. Features"
cf="$(cur FEATURES web,sheets)"
case "$cf" in web) d=2;; sheets) d=3;; *) d=1;; esac
say "  1) Web page + Google Sheet   (recommended)"
say "  2) Web page only              (search, reports, CSV)"
say "  3) Google Sheet only"
while :; do
  ask F "Choose 1, 2 or 3" "$d"
  case "$F" in 1) FEATURES=web,sheets; break;; 2) FEATURES=web; break;; 3) FEATURES=sheets; break;; *) bad "Type 1, 2 or 3.";; esac
done
WANT_WEB=0; WANT_SHEETS=0
[[ $FEATURES == *web* ]] && WANT_WEB=1
[[ $FEATURES == *sheets* ]] && WANT_SHEETS=1

# ------------------------------------------------------------ 5. Google Sheet
SHEETS_URL="$(cur SHEETS_URL)"; SHEETS_SECRET="$(cur SHEETS_SECRET)"; NEW_SECRET=0
if [[ $WANT_SHEETS == 1 ]]; then
  title "5. Google Sheet"
  say "  From the customer's call log sheet (see google-sheets/SETUP.md): the web app URL ending in /exec."
  [[ "$SHEETS_URL" == *PASTE-YOUR-ID* ]] && SHEETS_URL=""
  while :; do
    ask SHEETS_URL "Web app URL" "$SHEETS_URL"
    [[ "$SHEETS_URL" =~ ^https://script\.google\.com/.+/exec$ ]] && break
    bad "That doesn't look like an Apps Script web app URL (https://script.google.com/.../exec)."
  done
  [[ "$SHEETS_SECRET" == CHANGE-ME ]] && SHEETS_SECRET=""
  has=0; [[ -n "$SHEETS_SECRET" ]] && has=1
  say "  Shared secret: links the collector to this sheet. The same value goes in the sheet"
  say "  (MiVB Call Log > Set shared secret)."
  if [[ $has == 1 ]]; then dflt=K; q="K = keep current, G = generate a new one, P = paste one"; else dflt=G; q="G = generate a new one, P = paste one"; fi
  while :; do
    ask choice "$q" "$dflt"
    case "${choice^^}" in
      K) [[ $has == 1 ]] && break ;;
      G) SHEETS_SECRET=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'); NEW_SECRET=1; break ;;
      P) say "  Paste the secret and press Enter. ${B}Nothing shows on screen as you paste or type - that is normal.${N}"
         ask_secret s "Secret" 0
         [[ ${#s} -ge 16 ]] || { bad "Use at least 16 characters."; continue; }
         check_value "The secret" "$s" || continue
         SHEETS_SECRET="$s"; break ;;
    esac
    bad "Type ${q//, / or }."
  done
fi

# ------------------------------------------------------------ 6. Web page
WEB_USER="$(cur WEB_USER admin)"; WEB_PASSWORD="$(cur WEB_PASSWORD)"; WEB_PORT="$(cur WEB_PUBLISH_PORT 8080)"
if [[ $WANT_WEB == 1 ]]; then
  title "6. Web page login"
  ask WEB_USER "Username" "$WEB_USER"
  [[ "$WEB_PASSWORD" == CHANGE-ME ]] && WEB_PASSWORD=""
  has=0; [[ -n "$WEB_PASSWORD" ]] && has=1
  while :; do
    say "  (Nothing shows on screen while you type the password - that is normal.)"
    ask_secret p "Password (8+ characters)" "$has"
    if [[ -z "$p" && $has == 1 ]]; then break; fi
    [[ ${#p} -ge 8 ]] || { bad "At least 8 characters."; continue; }
    check_value "The password" "$p" || continue
    ask_secret p2 "Repeat password" 0
    [[ "$p" == "$p2" ]] || { bad "Passwords don't match."; continue; }
    WEB_PASSWORD="$p"; break
  done
  while :; do
    ask WEB_PORT "Web page port" "$WEB_PORT"
    [[ "$WEB_PORT" =~ ^[0-9]+$ && $WEB_PORT -ge 1 && $WEB_PORT -le 65535 ]] || { bad "Enter a port number."; continue; }
    if command -v ss >/dev/null 2>&1 && ss -ltnH "sport = :$WEB_PORT" 2>/dev/null | grep -q . \
       && ! $DOCKER ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -q "^$CONTAINER .*:$WEB_PORT->"; then
      bad "Port $WEB_PORT is already in use on this computer. Pick another (e.g. 8081)."; continue
    fi
    break
  done
fi

# ------------------------------------------------------------ 7. Voicemail
title "7. Voicemail (recommended)"
say "  Lets reports show 'forwarded to voicemail' and missed calls correctly. Leave blank if not used."
ask VM_PILOTS "Voicemail pilot number(s), e.g. 4400" "$(cur VM_PILOTS)"
ask VM_PORTS "Voicemail port extensions, e.g. 4401-4416" "$(cur VM_PORTS)"

# ------------------------------------------------------------ confirm
title "Summary"
say "  MiVB:          $MIVB"
say "  Time zone:     $TZV"
say "  Customer name: ${SITE:-(none)}"
say "  Features:      $FEATURES"
[[ $WANT_SHEETS == 1 ]] && say "  Google Sheet:  ${SHEETS_URL:0:60}..."
[[ $WANT_WEB == 1 ]] && say "  Web page:      port $WEB_PORT, user $WEB_USER"
say "  Voicemail:     pilot ${VM_PILOTS:-none}, ports ${VM_PORTS:-none}"
read -r -p "  Save and start? [Y/n] " a || die "no answer (input ended)"
[[ "${a:-Y}" =~ ^[Yy] ]] || die "Nothing changed."

# ------------------------------------------------------------ write .env
[[ -f "$ENV_FILE" ]] && cp "$ENV_FILE" "$ENV_FILE.bak"
q() { printf "'%s'" "$1"; }
umask 077
{
  echo "# MiVB SMDR Collector settings - written by setup.sh on $(date '+%Y-%m-%d %H:%M')"
  echo "# Re-run 'bash setup.sh' to change, or edit and run 'docker compose up -d'."
  echo "MIVB_CONTROLLER=$(q "$MIVB")"
  echo "TZ=$(q "$TZV")"
  echo "SITE_NAME=$(q "$SITE")"
  echo "FEATURES=$(q "$FEATURES")"
  echo "SHEETS_URL=$(q "$SHEETS_URL")"
  echo "SHEETS_SECRET=$(q "$SHEETS_SECRET")"
  echo "SEND_MODE=$(q "$(cur SEND_MODE batch)")"
  echo "SEND_INTERVAL=$(q "$(cur SEND_INTERVAL 1)")"
  echo "WEB_USER=$(q "$WEB_USER")"
  echo "WEB_PASSWORD=$(q "$WEB_PASSWORD")"
  echo "WEB_PUBLISH_PORT=$(q "$WEB_PORT")"
  echo "VM_PILOTS=$(q "$VM_PILOTS")"
  echo "VM_PORTS=$(q "$VM_PORTS")"
  # keep any advanced settings that were set by hand
  for k in RETENTION_DAYS SMDR_PORT SMDR_LAYOUT SMDR_EXTENDED_TTA SMDR_METER_PULSES SMDR_CLOCK \
           SEND_DIRECTIONS SEND_MISSED_ONLY SEND_MAX_PER_HOUR SEND_MAX_BATCH SEND_TIMES HTTPS_PROXY; do
    [[ -n "${CUR[$k]:-}" ]] && echo "$k=$(q "${CUR[$k]}")"
  done
} > "$ENV_FILE"
chmod 600 "$ENV_FILE"
ok "Settings saved to $ENV_FILE"

# ------------------------------------------------------------ start
title "Starting the collector"
$DOCKER compose up -d --build 2>&1 | tail -n 4
say "  Waiting for the health check..."
state=""
for i in $(seq 1 40); do
  state=$($DOCKER inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER" 2>/dev/null || echo missing)
  [[ "$state" == healthy || "$state" == unhealthy || "$state" == missing || "$state" == exited ]] && break
  sleep 3
done
[[ "$state" == healthy ]] && ok "Container is running and healthy" || bad "Container state: $state - see: docker compose logs"
sleep 3

# ------------------------------------------------------------ acceptance tests
title "Acceptance tests"
PASS=1
for i in $(seq 1 10); do   # give it up to ~30 s to connect
  st=$($DOCKER compose exec -T "$CONTAINER" smdr status 2>&1)
  [[ "$st" == OK* && "$st" != *DISCONNECTED* ]] && break
  sleep 3
done
if [[ "$st" == *DISCONNECTED* || "$st" != OK* ]]; then
  PASS=0; bad "MiVB connection: $st"
else
  ok "MiVB connection: ${st#OK: }"
fi
if [[ $WANT_SHEETS == 1 ]]; then
  if [[ $NEW_SECRET == 1 ]]; then
    warn "New Google secret generated. Set it in the customer's Google Sheet:"
    say  "      1. Open the spreadsheet itself (not the Apps Script editor)."
    say  "      2. Click the ${B}MiVB Call Log${N} menu at the top, after Help."
    say  "      3. Choose ${B}2. Set shared secret...${N}, paste the value below, click OK."
    say  "      Do not type it into the code."
    say  ""
    say  "      $SHEETS_SECRET"
    say  ""
    read -r -p "  Press Enter once it's saved in the sheet... " _
  fi
  t=$($DOCKER compose exec -T "$CONTAINER" smdr test-sheets 2>&1)
  if [[ "$t" == OK* ]]; then ok "Google Sheet: ${t#OK: } (a TEST RECORD row was added)"; else PASS=0; bad "Google Sheet: $t"; fi
fi
if [[ $WANT_WEB == 1 ]]; then
  code=$(curl -s -o /dev/null -w '%{http_code}' -u "$WEB_USER:$WEB_PASSWORD" "http://127.0.0.1:$WEB_PORT/" 2>/dev/null || echo 000)
  if [[ "$code" == 200 ]]; then ok "Web page answers on port $WEB_PORT"; else PASS=0; bad "Web page: HTTP $code on port $WEB_PORT"; fi
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
title "Done"
[[ $WANT_WEB == 1 ]] && say "  Web page:    http://${IP:-<this-host>}:$WEB_PORT   (user: $WEB_USER)"
say "  Status:      $DOCKER compose exec $CONTAINER smdr status"
say "  Live log:    $DOCKER compose logs -f"
say "  Change:      bash setup.sh"
say ""
if [[ $PASS == 1 ]]; then
  say "  ${G}All checks passed.${N} Finish the acceptance test: make a test call, hang up, and"
  say "  check it appears on the web page / in the sheet within about a minute."
  say ""
  say "  Optional - add 10 sample calls (marked DEMO) to show the customer what calls look like:"
  say "    $DOCKER compose exec $CONTAINER smdr demo"
  say "  Remove them before handover:  $DOCKER compose exec $CONTAINER smdr demo --remove"
else
  say "  ${Y}Some checks failed${N} - see the troubleshooting table in README.md, then run 'bash setup.sh' again."
fi
