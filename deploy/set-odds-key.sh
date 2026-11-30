#!/usr/bin/env bash
# Saves your free The Odds API key so Sports can price Kalshi games against the sportsbooks.
set -e
cd /opt/kalshi-edge
echo "Paste your key from the-odds-api.com (the email they sent you), then Enter:"
read -r KEY
KEY="$(echo "$KEY" | tr -d '[:space:]')"
[ ${#KEY} -ge 20 ] || { echo "That key looks too short. Run this again."; exit 1; }
venv/bin/python - "$KEY" <<'PY'
import sys, re
key = sys.argv[1]
s = open(".env").read()
if re.search(r"^ODDS_API_KEY=", s, re.M):
    s = re.sub(r"^ODDS_API_KEY=.*$", lambda m: f"ODDS_API_KEY={key}", s, flags=re.M)
else:
    s += f"\nODDS_API_KEY={key}\n"
open(".env", "w").write(s)
PY
chmod 600 .env
echo "Checking the key (this uses 0 credits)..."
if venv/bin/python -c "
from app import odds
g = odds.events('basketball_nba')
print(f'Key works. {len(g)} upcoming NBA games found.')
"; then
  systemctl restart kalshi-edge-bot
  echo "Done. Sports is on (paper). Check the dashboard in an hour or so."
else
  echo "The key didn't work. Copy it again from the email and re-run this."
fi
