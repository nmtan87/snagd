#!/usr/bin/env bash
# Run on the server (as root) by migrate_to_server.cmd after it has copied the data to /tmp/snagd-migrate.
set -euo pipefail
M=/tmp/snagd-migrate; APP=/opt/snagd/app; H=/opt/snagd
for f in snagd.db comps.db .env tunnel.json; do [ -f $M/$f ] || { echo "missing $M/$f"; exit 1; }; done
systemctl stop snagd-web snagd-poller snagd-watchdog snagd-tunnel 2>/dev/null || true
install -o snagd -g snagd -m 600 $M/.env $APP/.env
install -o snagd -g snagd -m 600 $M/snagd.db $APP/snagd.db
install -o snagd -g snagd -m 644 $M/comps.db $APP/comps.db
install -o snagd -g snagd -m 600 $M/tunnel.json $H/.cloudflared/tunnel.json
# Windows line endings -> Unix, then server-specific settings
sed -i 's/\r$//' $APP/.env
set_env() { grep -q "^$1=" $APP/.env && sed -i "s|^$1=.*|$1=$2|" $APP/.env || echo "$1=$2" >> $APP/.env; }
set_env PUBLIC_URL https://app.snagd.uk
set_env DEPOP_EVERY 3
set_env BACKUP_DIR $APP/backups
if ! grep -q "^SCRAPE_PROXY=." $APP/.env; then
  echo
  echo "Residential proxy for Vinted + Depop. Paste the proxy URL from your provider, like"
  echo "  http://USERNAME:PASSWORD@HOST:PORT   (choose UK / GB as the country)"
  read -r -s -p "Proxy URL (hidden as you paste): " PROXY </dev/tty; echo
  [ -n "$PROXY" ] && set_env SCRAPE_PROXY "$PROXY"
fi
chown snagd:snagd $APP/.env && chmod 600 $APP/.env
rm -rf $M
systemctl start snagd-web snagd-poller snagd-watchdog snagd-tunnel
sleep 8
echo
for s in snagd-web snagd-poller snagd-watchdog snagd-tunnel; do printf "%-16s %s\n" "$s" "$(systemctl is-active $s)"; done
curl -fsS -o /dev/null -w "app.snagd.uk answers: HTTP %{http_code}\n" https://app.snagd.uk/manifest.webmanifest || echo "app.snagd.uk not answering yet - give it a minute"
echo "Done. Snagd now runs on this server."
