"""Sports edge: Kalshi game-winner prices vs the sportsbooks' vig-free consensus.

We don't pick winners (the sharp money already does that better than any model we'd
build). The bet is that Kalshi sometimes lags the sportsbooks. If the books say a team
wins 62% of the time and Kalshi sells that team at 53c, we buy. Then:
  - Kalshi catches up to the books before the game -> sell, edge captured ("caught_up").
  - Game starts first -> hold to the final result (no selling on in-game swings).

Guards: fresh odds only (no trades on a stale snapshot), 3+ books quoting the game, books
must agree with each other, entries stop 10 min before start, no in-play trading."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .. import config, db, teams
from ..fees import taker_fee
from ..kalshi import ask_size, quotes, volume
from ..odds import OddsBook, consensus, parse_time
from .base import Candidate, Strategy
from .weather import ticker_date

ET = ZoneInfo("America/New_York")


def _start_from_notes(notes):
    for part in (notes or "").split():
        if part.startswith("start="):
            return parse_time(part[6:])
    return None


def match_game(league, ev_markets, games, event_ticker):
    """Find the sportsbook game for one Kalshi event: both teams must match and the date
    must agree (Kalshi's ticker date is the US Eastern game date). Returns
    (game, {ticker: team}) or (None, why)."""
    names = {m["ticker"]: teams.team_for(league, m) for m in ev_markets}
    if len(names) != 2 or None in names.values() or len(set(names.values())) != 2:
        return None, f"couldn't name both teams ({', '.join(str(v) for v in names.values())})"
    want = set(names.values())
    day = ticker_date(event_ticker)
    hits = []
    for g in games or []:
        if {g.get("home_team"), g.get("away_team")} != want:
            continue
        t = parse_time(g.get("commence_time"))
        if day and t and abs((t.astimezone(ET).date() - day).days) > 1:
            continue
        hits.append(g)
    if len(hits) != 1:
        return None, "no sportsbook game found" if not hits else "two matching games"
    return hits[0], names


class SportsStrategy(Strategy):
    name = "sports"

    def __init__(self, book=None):
        self.book = book or OddsBook()
        self.fair = {}           # ticker -> (prob YES, start time)
        self._reported = {}      # league -> snapshot age we last summarized
        self._seen = {}          # league -> stats for the current snapshot

    def leagues(self):
        return [lg for lg in config.SPORTS_LEAGUES if lg in config.SPORTS_SERIES]

    def scan(self, client):
        if not config.ODDS_API_KEY:
            db.log_once("sports-nokey", "sports: no ODDS_API_KEY yet, sports is idle "
                        "(run: bash deploy/set-odds-key.sh)")
            return []
        out = []
        now = datetime.now(timezone.utc)
        for league in self.leagues():
            try:
                markets = client.markets(series_ticker=config.SPORTS_SERIES[league], status="open")
            except Exception as e:
                db.log_once(f"sp-k:{league}", f"sports {league}: Kalshi fetch failed: {e}")
                continue
            if not markets:
                continue
            try:
                games, _ = self.book.refresh(league, now)
            except Exception as e:
                db.log_once(f"sp-o:{league}", f"sports {league}: odds fetch failed: {e}")
                continue
            age = self.book.snapshot_age_minutes(league)
            if not games or age is None:
                continue
            by_event = {}
            for m in markets:
                by_event.setdefault(m.get("event_ticker"), []).append(m)
            self._seen[league] = {"matched": 0, "unmatched": 0, "in_window": 0, "best": None}
            for ev, ms in by_event.items():
                best = self._evaluate(league, ev, ms, games, now, fresh=age <= config.ODDS_MAX_AGE_MIN)
                if best:
                    out.append(best)
            self._summarize(league, age)
        return out

    def _summarize(self, league, age):
        """One log line per new odds snapshot: games matched, how close Kalshi is to the books."""
        if age > config.LOOP_MINUTES + 1 or self._reported.get(league) == round(age):
            return
        if league in self._reported and age >= self._reported[league]:
            return
        self._reported[league] = round(age)
        s = self._seen[league]
        b = s["best"]
        gap = (f"biggest gap {b[0]*100:+.0f}c after fees ({b[1]}); need +{config.SPORTS_MIN_EDGE*100:.0f}c"
               if b else "no priced games in window")
        db.log(f"sports {league}: {s['matched']} Kalshi games matched to books "
               f"({s['unmatched']} not), {s['in_window']} start within {config.SPORTS_WINDOW_HOURS:g}h, {gap}")

    def _evaluate(self, league, ev, markets, games, now, fresh=True):
        seen = self._seen.setdefault(league, {"matched": 0, "unmatched": 0, "in_window": 0, "best": None})
        game, names = match_game(league, markets, games, ev)
        if game is None:
            seen["unmatched"] += 1
            db.log_once(f"sp-match:{ev}", f"sports {ev}: skipped, {names}")
            return None
        seen["matched"] += 1
        start = parse_time(game["commence_time"])
        probs = {}
        for t, team in names.items():
            c = consensus(game, team)
            if c is None:
                return None
            p, n_books, spread, _ = c
            if n_books < config.SPORTS_MIN_BOOKS or spread > config.SPORTS_MAX_BOOK_SPREAD:
                db.log_once(f"sp-books:{ev}", f"sports {ev}: books disagree or too few "
                            f"({n_books} books, {spread*100:.0f} pt spread), skipping")
                return None
            probs[t] = (p, n_books)
            self.fair[t] = (p, start)          # used for exits, even if we don't enter now
        if not fresh:
            return None
        mins_to_start = (start - now).total_seconds() / 60
        if mins_to_start < config.SPORTS_STOP_MINUTES or mins_to_start > config.SPORTS_WINDOW_HOURS * 60:
            return None
        seen["in_window"] += 1
        best = None
        for m in markets:
            if m.get("result") or (m.get("status") or "active") not in ("active", "open"):
                continue
            if volume(m) < config.MIN_VOLUME:
                continue
            p, n_books = probs[m["ticker"]]
            yb, ya, nb, na = quotes(m)
            for side, prob, ask, bid in (("yes", p, ya, yb), ("no", 1 - p, na, nb)):
                if ask is None or not (config.MIN_PRICE <= ask <= config.MAX_PRICE):
                    continue
                edge = prob - (ask + taker_fee(ask, 10) / 10)
                if seen["best"] is None or edge > seen["best"][0]:
                    seen["best"] = (edge, f"{names[m['ticker']]} {side.upper()} @ {ask*100:.0f}c vs books {prob*100:.0f}%")
                if edge < config.SPORTS_MIN_EDGE:
                    continue
                mid = (ask + bid) / 2 if bid is not None else ask
                if abs(prob - mid) > config.MAX_DISAGREE:
                    continue
                team = names[m["ticker"]]
                title = f"{league} · {game['away_team']} at {game['home_team']} · " \
                        f"{start.astimezone(ET):%a %b %-d %-I:%M%p} ET"
                c = Candidate(self.name, m["ticker"], ev, title, side, round(prob, 4), ask, round(mid, 4),
                              notes=(f"team={team.replace(' ', '_')} books={n_books} "
                                     f"start={start.isoformat().replace('+00:00', 'Z')}"),
                              min_edge=config.SPORTS_MIN_EDGE, ask_size=ask_size(m, side))
                if best is None or edge > best[0]:
                    best = (edge, c)
        return best[1] if best else None

    # ---- exits ---------------------------------------------------------
    def _start(self, position):
        f = self.fair.get(position["ticker"])
        return f[1] if f else _start_from_notes(position.get("notes"))

    def hold_to_settle(self, position, market):
        """Once the game is on, no more selling: in-game swings are noise to this strategy."""
        start = self._start(position)
        return start is not None and datetime.now(timezone.utc) >= start

    def fair_value(self, position, market):
        f = self.fair.get(position["ticker"])
        if not f or datetime.now(timezone.utc) >= f[1]:
            return None
        league = next((lg for lg, s in config.SPORTS_SERIES.items() if position["ticker"].startswith(s + "-")), None)
        age = self.book.snapshot_age_minutes(league) if league else None
        if age is None or age > config.ODDS_MAX_AGE_MIN * 3:
            return None
        return f[0] if position["side"] == "yes" else 1 - f[0]


def team_label(p):
    """'Boston Celtics' from a position's notes."""
    for part in (p.get("notes") or "").split():
        if part.startswith("team="):
            return part[5:].replace("_", " ")
    return ""

