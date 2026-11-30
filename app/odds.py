"""Sportsbook odds (The Odds API, free tier) -> vig-free consensus win probabilities.

Free tier = 500 credits a month. One /odds call for one sport with h2h and up to 10 named
bookmakers costs 1 credit. The /events call (game list + start times) is free.
So: we look at the free game list often, and only spend a credit on odds when a game in
that sport starts soon, no more than once every SPORTS_POLL_MINUTES, and never more than
the day's share of what's left this month."""
import calendar
import time
from datetime import datetime, timezone

import requests

from . import config, db

BASE = "https://api.the-odds-api.com/v4"
SPORT_KEYS = {"NBA": "basketball_nba", "NFL": "americanfootball_nfl"}

_s = requests.Session()
_s.headers.update({"User-Agent": config.USER_AGENT})


def parse_time(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


# ---- probability math (no network) ------------------------------------------
def devig_two_way(price_a, price_b):
    """Decimal odds for both sides -> fair probability of side A, bookmaker margin removed."""
    if not price_a or not price_b or price_a <= 1 or price_b <= 1:
        return None
    a, b = 1 / price_a, 1 / price_b
    return a / (a + b)


def consensus(game, team):
    """Vig-free probability that `team` wins, from every book quoting both sides.
    Pinnacle (the sharpest book) counts PINNACLE_WEIGHT times. Returns
    (prob, n_books, spread_between_books, newest_update) or None."""
    probs, weights, newest = [], [], None
    for bk in game.get("bookmakers", []):
        for mk in bk.get("markets", []):
            if mk.get("key") != "h2h":
                continue
            prices = {o.get("name"): o.get("price") for o in mk.get("outcomes", [])}
            if len(prices) != 2 or team not in prices:
                continue                    # 3-way lines (draw) or missing team: skip this book
            other = next(n for n in prices if n != team)
            p = devig_two_way(prices[team], prices[other])
            if p is None:
                continue
            probs.append(p)
            weights.append(config.PINNACLE_WEIGHT if bk.get("key") == "pinnacle" else 1.0)
            upd = parse_time(mk.get("last_update") or bk.get("last_update"))
            if upd and (newest is None or upd > newest):
                newest = upd
    if not probs:
        return None
    prob = sum(p * w for p, w in zip(probs, weights)) / sum(weights)
    return prob, len(probs), max(probs) - min(probs), newest


# ---- credit budget -------------------------------------------------------------
def daily_allowance(remaining, now=None):
    """How many credits we may spend today: what's left (minus a reserve) spread evenly
    over the days left this month, so a quiet week leaves more for a busy Sunday."""
    now = now or datetime.now(timezone.utc)
    days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    usable = max(0, remaining - config.ODDS_RESERVE)
    return usable // max(days_left, 1)


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def credits_left():
    return db.get_setting("odds_remaining", 500)


def spent_today():
    rec = db.get_setting("odds_spent_day", {}) or {}
    return rec.get("n", 0) if rec.get("day") == _today() else 0


def _note_spend(resp, cost):
    rem = resp.headers.get("x-requests-remaining")
    if rem not in (None, ""):
        try:
            db.set_setting("odds_remaining", int(float(rem)))
        except ValueError:
            pass
    rec = db.get_setting("odds_spent_day", {}) or {}
    n = rec.get("n", 0) if rec.get("day") == _today() else 0
    db.set_setting("odds_spent_day", {"day": _today(), "n": n + cost})


def todays_share():
    """Credits allowed today, fixed from what we had at the start of the day."""
    return daily_allowance(credits_left() + spent_today())


def can_spend():
    return spent_today() < todays_share()


# ---- API calls -------------------------------------------------------------------
def _get(path, params):
    params = dict(params, apiKey=config.ODDS_API_KEY)
    r = _s.get(BASE + path, params=params, timeout=20)
    if r.status_code == 401:
        raise RuntimeError("Odds API key rejected (check ODDS_API_KEY)")
    if r.status_code == 429:
        raise RuntimeError("Odds API: out of credits or rate limited")
    return r


def events(sport_key):
    """Upcoming games (no odds). Free: does not use credits."""
    r = _get(f"/sports/{sport_key}/events", {"dateFormat": "iso"})
    r.raise_for_status()
    return r.json()


def odds(sport_key):
    """Moneyline (h2h) odds for every upcoming game in one sport. Costs 1 credit."""
    params = {"markets": "h2h", "oddsFormat": "decimal", "dateFormat": "iso"}
    if config.ODDS_BOOKMAKERS:
        params["bookmakers"] = ",".join(config.ODDS_BOOKMAKERS[:10])     # 10 books = 1 credit
    else:
        params["regions"] = "us"
    r = _get(f"/sports/{sport_key}/odds", params)
    if r.status_code == 422 and "bookmakers" in params:                 # a book key it doesn't know
        db.log_once("odds-books", "Odds API refused the bookmaker list; using region=us instead")
        params.pop("bookmakers")
        params["regions"] = "us"
        r = _get(f"/sports/{sport_key}/odds", params)
    r.raise_for_status()
    _note_spend(r, int(float(r.headers.get("x-requests-last") or 1)))
    return r.json()


class OddsBook:
    """Caches the free game list and the paid odds per sport, and decides when to pay."""

    def __init__(self):
        self.games = {}        # sport -> (events list, fetched_at)
        self.lines = {}        # sport -> (odds list, fetched_at)

    def schedule(self, league):
        key = SPORT_KEYS[league]
        cached = self.games.get(league)
        if not cached or time.time() - cached[1] > config.ODDS_EVENTS_MINUTES * 60:
            self.games[league] = (events(key), time.time())
        return self.games[league][0]

    def game_soon(self, league, now=None):
        now = now or datetime.now(timezone.utc)
        for g in self.schedule(league):
            t = parse_time(g.get("commence_time"))
            if t and 0 < (t - now).total_seconds() <= config.SPORTS_WINDOW_HOURS * 3600:
                return True
        return False

    def refresh(self, league, now=None):
        """Buy a fresh odds snapshot if a game is close, enough time has passed, and today's
        credit share isn't used up. Returns the odds list we have (fresh or cached)."""
        cached = self.lines.get(league)
        age_min = (time.time() - cached[1]) / 60 if cached else None
        due = age_min is None or age_min >= config.SPORTS_POLL_MINUTES
        if due and self.game_soon(league, now):
            if can_spend():
                self.lines[league] = (odds(SPORT_KEYS[league]), time.time())
                db.log(f"sports: bought {league} odds snapshot ({credits_left()} credits left this month, "
                       f"{spent_today()} of today's {todays_share()} used)")
            else:
                db.log_once(f"odds-cap:{league}", f"sports: today's odds credits used up; {league} waits for tomorrow")
        return self.lines.get(league, (None, 0))

    def snapshot_age_minutes(self, league):
        cached = self.lines.get(league)
        return None if not cached else (time.time() - cached[1]) / 60
