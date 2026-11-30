"""Backtest the "locked high" weather idea on real history before risking a paper dollar.

The idea: late in the afternoon the day's high has usually already happened. If Kalshi is
still selling the bracket that holds today's high-so-far below what it's worth, that's an
information edge (we know what the thermometer already said), not a forecast guess.

For every city and every settled day in the window, at each check hour (local standard
time) we look up:
  - the highest temperature observed so far (Iowa State's free ASOS archive, same stations
    Kalshi settles on),
  - what Kalshi was asking for each bracket at that hour (Kalshi's own hourly price history),
  - how the bracket actually settled.
Then we grade two simple rules, held to the result:
  A. Buy YES on the bracket that holds the high so far.
  B. Buy NO on brackets entirely BELOW the high so far (the high can't go back down).

Read-only. No API keys, no orders, $0. Run in the DigitalOcean droplet console:
    cd /opt/kalshi-edge && venv/bin/python tools/backtest_weather.py --days 45
Takes 10-30 minutes. Prints a scorecard and saves every graded trade to backtest_locked_high.csv."""
import argparse
import csv
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import nws  # noqa: E402
from app.fees import taker_fee  # noqa: E402
from app.kalshi import KalshiClient  # noqa: E402
from app.strategies.weather import ticker_date  # noqa: E402

IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"


# ---------------- data ----------------
def settled_markets(client, series, since):
    """Settled brackets for one city, from the live list and the historical archive."""
    found = {}
    try:
        for m in client.markets(series_ticker=series, status="settled", max_pages=15):
            found[m["ticker"]] = m
    except Exception as e:
        print(f"  {series}: live list failed ({e})")
    cursor = None
    for _ in range(15):                                   # older markets move to /historical
        params = {"series_ticker": series, "limit": 200}
        if cursor:
            params["cursor"] = cursor
        try:
            data = client._req("GET", "/historical/markets", params=params)
        except Exception:
            break
        for m in data.get("markets", []):
            found.setdefault(m["ticker"], m)
        cursor = data.get("cursor")
        if not cursor:
            break
    out = defaultdict(list)
    for m in found.values():
        d = ticker_date(m.get("event_ticker") or m["ticker"])
        if d and d >= since and (m.get("result") or "").lower() in ("yes", "no"):
            out[m.get("event_ticker")].append(m)
    return out


def observations(station, start, end):
    """[(utc datetime, temp F)] for a station, from the Iowa State ASOS archive (free)."""
    params = [("station", station[1:] if station.startswith("K") else station), ("data", "tmpf"),
              ("year1", start.year), ("month1", start.month), ("day1", start.day),
              ("year2", end.year), ("month2", end.month), ("day2", end.day),
              ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"), ("missing", "empty"),
              ("trace", "empty"), ("direct", "no"), ("report_type", "3"), ("report_type", "4")]
    r = requests.get(IEM, params=params, timeout=120, headers={"User-Agent": "kalshi-edge backtest"})
    r.raise_for_status()
    rows = list(csv.reader(r.text.splitlines()))
    if not rows:
        return []
    head = [h.strip().lower() for h in rows[0]]
    vi, ti = head.index("valid"), head.index("tmpf")
    out = []
    for row in rows[1:]:
        try:
            t = datetime.strptime(row[vi].strip(), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            out.append((t, float(row[ti])))
        except (ValueError, IndexError):
            continue
    return out


def _price(block, field="close"):
    if not isinstance(block, dict):
        return None
    v = block.get(field + "_dollars")
    if v in (None, ""):
        v = block.get(field)
        if v in (None, ""):
            return None
        v = float(v)
        return v / 100 if v > 1 else v
    return float(v)


def candles(client, series, event, tickers, start_ts, end_ts):
    """{ticker: {end_ts: (yes_bid, yes_ask)}} hourly. Event endpoint first (1 call), then per market."""
    out = defaultdict(dict)

    def take(t, cs):
        for c in cs or []:
            out[t][int(c["end_period_ts"])] = (_price(c.get("yes_bid")), _price(c.get("yes_ask")))

    q = {"start_ts": start_ts, "end_ts": end_ts, "period_interval": 60}
    try:
        d = client._req("GET", f"/series/{series}/events/{event}/candlesticks", params=q)
        for t, cs in zip(d.get("market_tickers", []), d.get("market_candlesticks", [])):
            take(t, cs)
    except Exception:
        pass
    for t in tickers:
        if out.get(t):
            continue
        for path in (f"/series/{series}/markets/{t}/candlesticks", f"/historical/markets/{t}/candlesticks"):
            try:
                take(t, client._req("GET", path, params=q).get("candlesticks"))
                if out.get(t):
                    break
            except Exception:
                continue
    return out


# ---------------- bracket logic ----------------
def contains(m, temp):
    st, fl, cp = (m.get("strike_type") or "").lower(), m.get("floor_strike"), m.get("cap_strike")
    if st == "between" and fl is not None and cp is not None:
        return math.ceil(fl) <= temp <= math.floor(cp)
    if st == "greater" and fl is not None:
        return temp > fl
    if st == "less" and cp is not None:
        return temp < cp
    return None


def entirely_below(m, temp):
    """Every temperature in this bracket is lower than `temp` (so the final high can't land here)."""
    st, cp = (m.get("strike_type") or "").lower(), m.get("cap_strike")
    if st == "between" and cp is not None:
        return math.floor(cp) < temp
    if st == "less" and cp is not None:
        return math.ceil(cp) - 1 < temp
    return False


def pnl(price, won):
    """Per contract, bought at `price`, held to the result (no fee at settlement)."""
    return (1.0 if won else 0.0) - price - taker_fee(price, 10) / 10


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=45)
    ap.add_argument("--hours", default="13,14,15,16,17,18", help="check hours, local standard time")
    ap.add_argument("--cities", default="ALL")
    ap.add_argument("--out", default="backtest_locked_high.csv")
    a = ap.parse_args()
    hours = [int(h) for h in a.hours.split(",")]
    cities = list(nws.CITIES) if a.cities.upper() == "ALL" else [c.strip().upper() for c in a.cities.split(",")]
    today = datetime.now(timezone.utc).date()
    since = today - timedelta(days=a.days)
    client = KalshiClient()
    trades, rose_after = [], defaultdict(lambda: [0, 0])     # hour -> [days high rose later, days]

    for code in cities:
        series, station, _, _, off = nws.CITIES[code]
        events = settled_markets(client, series, since)
        if not events:
            print(f"{code}: no settled markets found in window")
            continue
        try:
            obs = observations(station, since - timedelta(days=1), today + timedelta(days=1))
        except Exception as e:
            print(f"{code}: temperature archive failed ({e}), skipping")
            continue
        print(f"{code}: {len(events)} days, {len(obs)} temperature readings", flush=True)
        for ev, ms in sorted(events.items()):
            day = ticker_date(ev)
            if not day or day >= today:
                continue
            d0, d1 = nws.climate_day_bounds_utc(day, off)
            cs = candles(client, series, ev, [m["ticker"] for m in ms],
                         int((d0 + timedelta(hours=min(hours) - 1)).timestamp()),
                         int((d0 + timedelta(hours=max(hours) + 1)).timestamp()))
            for h in hours:
                t_chk = d0 + timedelta(hours=h)
                so_far = [t for (ts, t) in obs if d0 <= ts < t_chk]
                if not so_far:
                    continue
                hi = math.floor(max(so_far) + 0.5)        # 50.5F -> 51, like the NWS rounds
                later = [t for (ts, t) in obs if t_chk <= ts < d1]
                rose_after[h][0] += 1 if later and math.floor(max(later) + 0.5) > hi else 0
                rose_after[h][1] += 1
                for m in ms:
                    q = cs.get(m["ticker"], {})
                    keys = [k for k in q if k <= int(t_chk.timestamp())]
                    if not keys or int(t_chk.timestamp()) - max(keys) > 3600:
                        continue
                    yb, ya = q[max(keys)]
                    won_yes = m["result"].lower() == "yes"
                    if contains(m, hi) and ya is not None and 0.05 <= ya <= 0.97:
                        trades.append(dict(rule="A_yes_on_high_so_far", city=code, day=day.isoformat(), hour=h,
                                           ticker=m["ticker"], hi_so_far=hi, side="yes", price=ya,
                                           won=int(won_yes), pnl=round(pnl(ya, won_yes), 4)))
                    if entirely_below(m, hi) and yb is not None:
                        na = round(1 - yb, 2)
                        if 0.50 <= na <= 0.98:
                            trades.append(dict(rule="B_no_below_high_so_far", city=code, day=day.isoformat(),
                                               hour=h, ticker=m["ticker"], hi_so_far=hi, side="no", price=na,
                                               won=int(not won_yes), pnl=round(pnl(na, not won_yes), 4)))

    if not trades:
        print("\nNo gradeable trades. Kalshi price history or the temperature archive came back empty. Tell Claude.")
        return
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(trades[0]))
        w.writeheader()
        w.writerows(trades)

    print(f"\n=== LOCKED-HIGH BACKTEST: {a.days} days, {len(cities)} cities, held to result, after fees ===")
    print(f"{'rule':<24}{'hour':>5}{'trades':>8}{'won':>7}{'avg px':>8}{'P&L/ct':>9}{'ROI':>8}")
    best = None
    for rule in ("A_yes_on_high_so_far", "B_no_below_high_so_far"):
        for h in hours:
            rs = [t for t in trades if t["rule"] == rule and t["hour"] == h]
            if not rs:
                continue
            n, won = len(rs), sum(t["won"] for t in rs)
            avg = sum(t["price"] for t in rs) / n
            tot = sum(t["pnl"] for t in rs)
            roi = tot / sum(t["price"] for t in rs)
            print(f"{rule[:23]:<24}{h:>4}h{n:>8}{won / n:>7.0%}{avg:>8.2f}{tot / n:>+9.3f}{roi:>+8.1%}")
            if n >= 60 and (best is None or roi > best[0]):
                best = (roi, rule, h, n)
    print("\nDays the high still went UP after the check hour (the risk this strategy takes):")
    print("  " + "  ".join(f"{h}h: {r[0]}/{r[1]}" for h, r in sorted(rose_after.items())))
    print(f"\nEvery trade saved to {os.path.abspath(a.out)}")
    if best and best[0] > 0.03:
        print(f"\nVERDICT: possible edge -> {best[1]} at {best[2]}h, {best[3]} trades, {best[0]:+.1%} ROI. "
              f"Worth a shadow test.")
    else:
        print("\nVERDICT: no rule shows a reliable edge (needs 60+ trades and +3% ROI). Don't build it.")


if __name__ == "__main__":
    main()
