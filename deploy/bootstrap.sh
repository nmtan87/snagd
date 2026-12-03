#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server for Snagd. Run as root:
#   curl -fsSL <raw url> | bash      (or: bash bootstrap.sh)
set -euo pipefail
REPO="git@github.com:nmtan87/snagd.git"
HOME_DIR=/opt/snagd
APP=$HOME_DIR/app

echo "== 1/8 system packages and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git python3-venv python3-pip sqlite3 ufw unattended-upgrades fail2ban curl >/dev/null
dpkg-reconfigure -f noninteractive unattended-upgrades
timedatectl set-timezone Europe/London

echo "== 2/8 swap (small servers run out of memory during pip installs)"
if ! swapon --show | grep -q swapfile; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== 3/8 firewall: SSH only (the website arrives through the Cloudflare tunnel, no open web ports)"
ufw default deny incoming >/dev/null; ufw default allow outgoing >/dev/null
ufw allow OpenSSH >/dev/null; ufw --force enable >/dev/null

echo "== 4/8 SSH: keys only"
if [ -s /root/.ssh/authorized_keys ]; then
  sed -i -E 's/^#?PasswordAuthentication .*/PasswordAuthentication no/; s/^#?PermitRootLogin .*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
  rm -f /etc/ssh/sshd_config.d/50-cloud-init.conf
  systemctl reload ssh || systemctl reload sshd
else
  echo "   !! no SSH key in /root/.ssh/authorized_keys - leaving password login on. Add your key, then re-run."
fi

echo "== 5/8 snagd user (no root rights, except restarting its own services)"
id snagd >/dev/null 2>&1 || useradd --system --create-home --home-dir $HOME_DIR --shell /bin/bash snagd
cat > /etc/sudoers.d/snagd <<'SUDO'
snagd ALL=(root) NOPASSWD: /usr/bin/systemctl restart snagd-web, /usr/bin/systemctl restart snagd-poller, /usr/bin/systemctl restart snagd-watchdog, /usr/bin/systemctl restart snagd-tunnel, /usr/bin/systemctl restart snagd-web snagd-poller snagd-watchdog
SUDO
chmod 440 /etc/sudoers.d/snagd

echo "== 6/8 code from GitHub (read-only deploy key)"
sudo -u snagd mkdir -p $HOME_DIR/.ssh && chmod 700 $HOME_DIR/.ssh
[ -f $HOME_DIR/.ssh/id_ed25519 ] || sudo -u snagd ssh-keygen -q -t ed25519 -N "" -C "snagd-server" -f $HOME_DIR/.ssh/id_ed25519
sudo -u snagd bash -c "ssh-keyscan -q github.com >> $HOME_DIR/.ssh/known_hosts 2>/dev/null"
export GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=accept-new"
cd $HOME_DIR      # git run as snagd must not start inside /root, which it can't read
until sudo -u snagd -H env GIT_SSH_COMMAND="$GIT_SSH_COMMAND" git ls-remote "$REPO" >/dev/null 2>&1; do
  echo
  echo "   Add this as a deploy key: github.com/nmtan87/snagd -> Settings -> Deploy keys -> Add deploy key"
  echo "   (title: snagd-server, leave 'Allow write access' OFF):"
  echo
  cat $HOME_DIR/.ssh/id_ed25519.pub
  echo
  read -r -p "   Press Enter once it's added... " </dev/tty
  sudo -u snagd -H env GIT_SSH_COMMAND="$GIT_SSH_COMMAND" git ls-remote "$REPO" 2>&1 | tail -2 | sed 's/^/   github says: /' || true
done
[ -d $APP/.git ] || sudo -u snagd -H env GIT_SSH_COMMAND="$GIT_SSH_COMMAND" git clone -q "$REPO" $APP

echo "== 7/8 Python environment"
sudo -u snagd python3 -m venv $HOME_DIR/venv
sudo -u snagd $HOME_DIR/venv/bin/pip install -q --upgrade pip
sudo -u snagd $HOME_DIR/venv/bin/pip install -q -r $APP/requirements.txt pytest httpx

echo "== 8/8 cloudflared + services"
if ! command -v cloudflared >/dev/null; then
  mkdir -p --mode=0755 /usr/share/keyrings
  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
  echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" > /etc/apt/sources.list.d/cloudflared.list
  apt-get update -qq && apt-get install -y -qq cloudflared >/dev/null
fi
sudo -u snagd mkdir -p $HOME_DIR/.cloudflared $APP/backups
cp $APP/deploy/systemd/*.service $APP/deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q snagd-web snagd-poller snagd-watchdog snagd-tunnel snagd-deploy.timer
systemctl start snagd-deploy.timer
echo
echo "Server ready. Next: run migrate_to_server.cmd on your PC to move the data across and switch over."
