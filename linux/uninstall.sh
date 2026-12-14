#!/usr/bin/env bash
# uninstall.sh - remove the MiVB SMDR collector services and program.
# Keeps call data (/var/lib/mivb-smdr) and settings (/etc/mivb-smdr) unless you add --purge.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
for s in mivb-smdr-web mivb-smdr; do
  systemctl disable --now "$s.service" >/dev/null 2>&1 || true
  rm -f "/etc/systemd/system/$s.service"
done
systemctl daemon-reload
rm -rf /opt/mivb-smdr /usr/local/bin/mivb-smdr
if [[ "${1:-}" == "--purge" ]]; then
  rm -rf /var/lib/mivb-smdr /etc/mivb-smdr
  userdel mivb-smdr 2>/dev/null || true
  echo "Removed program, services, settings and all call data."
else
  echo "Removed program and services. Call data kept in /var/lib/mivb-smdr, settings in /etc/mivb-smdr."
  echo "Run 'sudo bash ./uninstall.sh --purge' to delete those too."
fi
