#!/usr/bin/env bash
# =====================================================================
#  MiVB SMDR Collector - one-line installer
#
#  On the customer's Linux host, run:
#
#    curl -fsSL https://raw.githubusercontent.com/derekcurrycc/mivb-smdr-collector/main/install.sh | bash
#
#  Downloads the latest release into ~/mivb-smdr and starts the setup
#  wizard. Run the same command again to update: your settings (.env)
#  and call history are kept.
#
#  Options (set before "bash"):
#    MIVB_SMDR_DIR=/opt/mivb-smdr   install somewhere else
#    MIVB_SMDR_VERSION=v1.6.2       install a specific release
# =====================================================================
set -euo pipefail

WORK=""
cleanup() {
  # only ever removes the folder this script created
  if [[ -n "$WORK" && "$WORK" == */mivb-smdr-install.* && -d "$WORK" ]]; then
    rm -rf -- "$WORK"
  fi
}

main() {
  local OWNER="derekcurrycc"
  local REPO="mivb-smdr-collector"
  local ASSET="mivb-smdr.tar.gz"
  local DIR="${MIVB_SMDR_DIR:-$HOME/mivb-smdr}"
  local VERSION="${MIVB_SMDR_VERSION:-latest}"
  local BASE

  if [[ "$VERSION" == "latest" ]]; then
    BASE="https://github.com/$OWNER/$REPO/releases/latest/download"
  else
    BASE="https://github.com/$OWNER/$REPO/releases/download/$VERSION"
  fi
  BASE="${MIVB_SMDR_BASE_URL:-$BASE}"   # for testing

  local B=$'\e[1m' G=$'\e[32m' R=$'\e[31m' N=$'\e[0m'
  [[ -t 1 ]] || { B=""; G=""; R=""; N=""; }
  ok()  { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
  die() { printf '\n%sInstall stopped:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

  printf '\n%sMiVB SMDR Collector - installer%s\n' "$B" "$N"

  [[ "$(uname -s)" == "Linux" ]] || die "Run this on the Linux host, not on your own computer."
  command -v tar >/dev/null 2>&1 || die "'tar' is missing. Install it (sudo apt install tar / sudo dnf install tar) and try again."

  local FETCH
  if command -v curl >/dev/null 2>&1; then
    FETCH="curl -fsSL --retry 3 -o"
  elif command -v wget >/dev/null 2>&1; then
    FETCH="wget -q -O"
  else
    die "Neither curl nor wget is installed. Install curl (sudo apt install curl / sudo dnf install curl)."
  fi

  WORK="$(mktemp -d "${TMPDIR:-/tmp}/mivb-smdr-install.XXXXXX")" || die "Could not create a temporary folder."
  [[ -n "$WORK" && "$WORK" == */mivb-smdr-install.* && -d "$WORK" ]] || die "Could not create a temporary folder."
  trap 'cleanup' EXIT

  # ---------------------------------------------------------- download
  $FETCH "$WORK/$ASSET" "$BASE/$ASSET" \
    || die "Could not download $BASE/$ASSET. Check the host has internet access (HTTPS to github.com)."
  if $FETCH "$WORK/$ASSET.sha256" "$BASE/$ASSET.sha256" 2>/dev/null; then
    local want got
    want="$(awk '{print $1}' "$WORK/$ASSET.sha256")"
    got="$(sha256sum "$WORK/$ASSET" | awk '{print $1}')"
    [[ "$want" == "$got" ]] || die "Download is damaged (checksum mismatch). Run the command again."
    ok "Downloaded and verified"
  else
    ok "Downloaded"
  fi

  mkdir -p "$WORK/x"
  tar -xzf "$WORK/$ASSET" -C "$WORK/x" || die "Could not unpack the download."
  [[ -f "$WORK/x/mivb-smdr/setup.sh" ]] || die "The download does not look like the collector package."
  local NEWVER; NEWVER="$(cat "$WORK/x/mivb-smdr/VERSION" 2>/dev/null || echo unknown)"

  # ---------------------------------------------------------- install / update
  if [[ -f "$DIR/.env" ]]; then
    local OLDVER; OLDVER="$(cat "$DIR/VERSION" 2>/dev/null || echo "an earlier version")"
    cp -p "$DIR/.env" "$DIR/.env.before-update"
    ok "Updating $OLDVER to $NEWVER in $DIR (settings kept, backup in .env.before-update)"
  elif [[ -d "$DIR" && -n "$(ls -A "$DIR" 2>/dev/null)" ]]; then
    ok "Installing $NEWVER into existing folder $DIR"
  else
    ok "Installing $NEWVER into $DIR"
  fi
  mkdir -p "$DIR" || die "Could not create $DIR."
  # copy package files over; .env and anything else of the user's is left alone
  (cd "$WORK/x/mivb-smdr" && tar -cf - .) | (cd "$DIR" && tar -xf -) || die "Could not write to $DIR."
  chmod +x "$DIR/setup.sh" 2>/dev/null || true
  ok "Files ready in $DIR"

  # ---------------------------------------------------------- wizard
  printf '\nStarting the setup wizard...\n'
  cd "$DIR"
  cleanup
  if [[ -r /dev/tty ]] && { : </dev/tty; } 2>/dev/null; then
    exec bash ./setup.sh </dev/tty
  else
    printf '\nNo terminal available for questions. To finish, run:\n  cd %s && bash setup.sh\n' "$DIR"
  fi
}

main "$@"
