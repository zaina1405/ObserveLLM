#!/usr/bin/env bash
# Installs or updates the Fishbowl on a fresh Ubuntu server (Oracle's free Arm
# machine included). Safe to run again: it keeps your settings and the world.
#
#   ./deploy/setup.sh                      use <your-ip>.sslip.io as the address
#   ./deploy/setup.sh pet.example.com      use your own domain
set -euo pipefail
cd "$(dirname "$0")"

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user (usually 'ubuntu'), not as root." >&2
  exit 1
fi
if ! command -v apt-get >/dev/null; then
  echo "This script needs Ubuntu. When you create the Oracle machine, pick the Ubuntu image." >&2
  exit 1
fi

echo "== Installing Docker"
if ! command -v docker >/dev/null || ! sudo docker compose version >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq docker.io docker-compose-v2 docker-buildx curl openssl cron
fi
sudo systemctl enable --now docker cron

echo "== Opening ports 80 and 443"
# Oracle's Ubuntu images reject everything but SSH in the machine's own
# firewall, on top of the cloud firewall you set in the web console.
for port in 80 443; do
  if ! sudo iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null; then
    sudo iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
  fi
done
if [[ -d /etc/iptables ]]; then
  # Add only our two rules to the saved file. Saving the live table would also
  # save Docker's own rules, which it recreates by itself.
  for port in 80 443; do
    rule="-A INPUT -p tcp -m tcp --dport $port -j ACCEPT"
    if sudo test -f /etc/iptables/rules.v4 && ! sudo grep -qF -- "$rule" /etc/iptables/rules.v4; then
      sudo sed -i "0,/^-A INPUT/s//$rule\n-A INPUT/" /etc/iptables/rules.v4
    fi
  done
fi

set_env() {  # set_env NAME VALUE: replaces the line or adds it
  local tmp
  tmp=$(mktemp)
  grep -v "^$1=" .env >"$tmp" || true
  printf '%s=%s\n' "$1" "$2" >>"$tmp"
  cat "$tmp" >.env
  rm -f "$tmp"
}
get_env() { grep "^$1=" .env | tail -1 | cut -d= -f2- || true; }

echo "== Settings"
umask 077
touch .env
chmod 600 .env

domain="${1:-$(get_env DOMAIN)}"
if [[ -z "$domain" ]]; then
  ip=$(curl -fsS4 --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]')
  domain="${ip//./-}.sslip.io"  # a free name that points at this machine
fi
if [[ ! "$domain" =~ ^[a-zA-Z0-9.-]+$ ]]; then
  echo "'$domain' is not a domain name." >&2
  exit 1
fi
set_env DOMAIN "$domain"
set_env ENVIRONMENT production
set_env ALLOWED_HOSTS "$domain,127.0.0.1"
set_env PUBLIC_BASE_URL "https://$domain"
set_env TRUST_PROXY_HEADERS true
set_env LOG_JSON true
set_env PAYMENT_PROVIDER disabled
[[ -n "$(get_env ADMIN_TOKEN)" ]] || set_env ADMIN_TOKEN "$(openssl rand -hex 32)"
[[ -n "$(get_env PAYMENTS_WEBHOOK_SECRET)" ]] || set_env PAYMENTS_WEBHOOK_SECRET "$(openssl rand -hex 32)"
[[ -n "$(get_env DAILY_BUDGET_USD_GLOBAL)" ]] || set_env DAILY_BUDGET_USD_GLOBAL 1.00
[[ -n "$(get_env DAILY_BUDGET_USD_PER_CREATURE)" ]] || set_env DAILY_BUDGET_USD_PER_CREATURE 1.00

if [[ -z "$(get_env ANTHROPIC_API_KEY)" ]]; then
  echo "Paste your Claude API key and press Enter (nothing will show as you paste)."
  echo "Or just press Enter to run on free instinct for now."
  read -rs key || key=""
  echo
  if [[ -n "$key" ]]; then
    set_env ANTHROPIC_API_KEY "$key"
    set_env BRAIN_PROVIDER anthropic
  else
    set_env BRAIN_PROVIDER instinct
  fi
fi

echo "== Building and starting (a few minutes the first time)"
sudo docker compose up -d --build --remove-orphans

echo "== Nightly backup at 09:00 UTC"
here=$(pwd)
line="0 9 * * * root cd '$here' && docker compose exec -T app python -m app.backup >>/var/log/fishbowl-backup.log 2>&1"
echo "$line" | sudo tee /etc/cron.d/fishbowl-backup >/dev/null
sudo chmod 644 /etc/cron.d/fishbowl-backup

echo "== Waiting for the world to wake"
for _ in $(seq 1 60); do
  if sudo docker compose exec -T app python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" 2>/dev/null; then
    echo
    echo "It's alive: https://$domain"
    echo "If the page doesn't open, allow ports 80 and 443 in Oracle's web console (see deploy/README.md, step 2)."
    exit 0
  fi
  sleep 2
done
echo "It didn't start. The reason is usually in here:" >&2
sudo docker compose logs --tail 40 app >&2
exit 1
