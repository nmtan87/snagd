#!/usr/bin/env bash
# Runs every few minutes (snagd-deploy.timer): if GitHub has new commits, pull, test, restart.
# A change that fails the tests is rolled back and never goes live.
set -uo pipefail
cd /opt/snagd/app
git fetch -q origin main || exit 0
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
PREV=$(git rev-parse HEAD)
git reset -q --hard origin/main
/opt/snagd/venv/bin/pip install -q -r requirements.txt pytest httpx
if /opt/snagd/venv/bin/python -m pytest -q -p no:cacheprovider tests > /opt/snagd/app/deploy_last_test.txt 2>&1; then
  sudo -n systemctl restart snagd-web snagd-poller snagd-watchdog
  echo "$(date '+%d/%m %H:%M') deployed $(git log -1 --format='%h %s')" >> /opt/snagd/app/deploy_log.txt
else
  git reset -q --hard "$PREV"
  echo "$(date '+%d/%m %H:%M') REJECTED $(git rev-parse --short origin/main): tests failed, kept $(git rev-parse --short HEAD)" >> /opt/snagd/app/deploy_log.txt
fi
