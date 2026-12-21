#!/bin/bash
# Run ON THE JENKINS SERVER (Ubuntu 24.04):   sudo bash jenkins-server-setup.sh jenkins.yourdomain.com
# Installs Java, Jenkins (listening on localhost only), Python for the tests, and Caddy for automatic HTTPS.
set -euo pipefail

DOMAIN="${1:?Usage: sudo bash jenkins-server-setup.sh jenkins.yourdomain.com}"
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo"; exit 1; }
export DEBIAN_FRONTEND=noninteractive

echo ">> Checking that $DOMAIN already points to this server (needed for the HTTPS certificate)"
MYIP="$(curl -s https://checkip.amazonaws.com || true)"
if ! getent ahostsv4 "$DOMAIN" | awk '{print $1}' | grep -qx "$MYIP"; then
  echo "!! $DOMAIN does not point to $MYIP yet. Create the DNS A record first, wait a few minutes, then run this again."
  exit 1
fi

apt-get update
apt-get install -y ca-certificates curl gnupg unzip fontconfig openjdk-17-jre \
  python3 python3-venv python3-pip python3-dev build-essential git rsync openssh-client \
  debian-keyring debian-archive-keyring apt-transport-https

# --- Jenkins (official LTS repository)
curl -fsSL https://pkg.jenkins.io/debian-stable/jenkins.io-2023.key -o /usr/share/keyrings/jenkins-keyring.asc
echo "deb [signed-by=/usr/share/keyrings/jenkins-keyring.asc] https://pkg.jenkins.io/debian-stable binary/" > /etc/apt/sources.list.d/jenkins.list

# --- Caddy (official repository)
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list

apt-get update
apt-get install -y jenkins caddy

# Jenkins only listens on this machine; the world reaches it through HTTPS (Caddy)
mkdir -p /etc/systemd/system/jenkins.service.d
cat > /etc/systemd/system/jenkins.service.d/override.conf <<EOF
[Service]
Environment="JENKINS_LISTEN_ADDRESS=127.0.0.1"
EOF

cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
	reverse_proxy 127.0.0.1:8080
}
EOF

systemctl daemon-reload
systemctl enable --now jenkins
systemctl restart caddy

echo ">> Waiting for Jenkins to start (up to 3 minutes)"
for i in $(seq 1 60); do
  [ -f /var/lib/jenkins/secrets/initialAdminPassword ] && break
  sleep 3
done

echo
echo "Jenkins is listening on:"
ss -tlnp | grep ':8080' || true
echo "(it must show 127.0.0.1:8080, NOT 0.0.0.0:8080 or *:8080)"
echo
echo "Open https://$DOMAIN  and unlock Jenkins with this password:"
cat /var/lib/jenkins/secrets/initialAdminPassword
