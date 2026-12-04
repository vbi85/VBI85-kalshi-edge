"""One-screen health + results check. In the DigitalOcean droplet console:
    cd /opt/kalshi-edge && venv/bin/python tools/status.py"""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import config, db, gate, risk, shadow  # noqa: E402

db.init()
for svc in ("kalshi-edge-bot", "kalshi-edge-dash"):
    r = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True)
    print(f"{svc}: {r.stdout.strip() or r.stderr.strip()}")
print(f"last scan: {(db.get_setting('last_run') or 'never')[:16]} UTC   mode: {db.get_setting('mode', config.MODE)}")
print(f"odds key: {'SET' if config.ODDS_API_KEY else 'MISSING (bash deploy/set-odds-key.sh)'}   "
      f"credits left: {db.get_setting('odds_remaining', 'n/a')}   shadow: {','.join(config.SHADOW_STRATEGIES)}")
print(f"paper bankroll (all strategies): ${risk.bankroll('paper'):.2f}   open at risk: ${risk.open_exposure('paper'):.2f}")

since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
rows = db.all_positions("paper")
for name in config.ENABLED_STRATEGIES:
    s = gate.stats("paper", name)
    recent = [r for r in rows if r["strategy"] == name and r["status"] != "open" and (r["closed_at"] or "") >= since]
    wins = sum(1 for r in recent if (r["pnl"] or 0) > 0)
    print(f"\n{name.upper()} (own pot ${risk.bankroll('paper', strategy=name):.2f}): "
          f"{s['trades']} trades ({s['open']} open), P&L ${s['pnl']:+.2f}, "
          f"win rate {(s['win_rate'] or 0):.0%}")
    print(f"  last 3 days: {len(recent)} closed, {wins} won, ${sum(r['pnl'] or 0 for r in recent):+.2f}")
    if name in config.SHADOW_STRATEGIES:
        sh = shadow.stats(name)
        line = f"  shadow: {sh['logged']} would-be bets, {sh['graded']} graded"
        if sh["graded"]:
            line += (f", {sh['wins']} won, ${sh['pnl_per_contract']:+.2f}/contract, "
                     f"model {sh['brier_model']:.3f} vs market {sh['brier_market']:.3f}")
        print(line)
    for r in [r for r in rows if r["strategy"] == name][-3:]:
        money = "" if r["pnl"] is None else f"${r['pnl']:+.2f}"
        print(f"   {r['status']:<6} {r['side']:<3} {(r['title'] or r['ticker'])[:60]} {money}")

with db.conn() as c:
    ev = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 12")]
print("\nrecent log:")
for e in reversed(ev):
    print(f"  {e['at'][5:16]} {e['msg'][:110]}")
