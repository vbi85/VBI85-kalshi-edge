"""All settings live in .env. Defaults are deliberately conservative."""
import os
from dotenv import load_dotenv

load_dotenv()


def _f(name, default):
    return float(os.getenv(name, default))


def _i(name, default):
    return int(os.getenv(name, default))


def _b(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# ---- Mode ---------------------------------------------------------------
# MODE is the *requested* mode. Live only happens if the gate also passes.
MODE = os.getenv("MODE", "paper").lower()          # paper | live
KALSHI_ENV = os.getenv("KALSHI_ENV", "prod").lower()  # prod | demo (demo = Kalshi's fake-money exchange)

BASE_URLS = {
    "prod": "https://api.elections.kalshi.com/trade-api/v2",
    "demo": "https://demo-api.kalshi.co/trade-api/v2",
}
BASE_URL = os.getenv("KALSHI_BASE_URL", BASE_URLS.get(KALSHI_ENV, BASE_URLS["prod"]))
KALSHI_KEY_ID = os.getenv("KALSHI_KEY_ID", "")
KALSHI_PRIVATE_KEY_PATH = os.getenv("KALSHI_PRIVATE_KEY_PATH", "")

# ---- Bankroll & risk ----------------------------------------------------
PAPER_BANKROLL = _f("PAPER_BANKROLL", 200)        # matches the $200 live plan
MAX_PER_TRADE = _f("MAX_PER_TRADE", 10)           # dollars at risk per position
MAX_OPEN_EXPOSURE = _f("MAX_OPEN_EXPOSURE", 60)   # dollars at risk across all open positions
# Each strategy gets its own slice so one can't starve the other (weather used $59.86 of $60
# on Nov 10 and Mentions never got a dollar).
STRATEGY_BUDGET = {"weather": _f("WEATHER_BUDGET", 50), "mentions": _f("MENTIONS_BUDGET", 10),
                   "sports": _f("SPORTS_BUDGET", 50)}
DAILY_LOSS_LIMIT = _f("DAILY_LOSS_LIMIT", 20)     # per strategy: stop ITS new trades for the day after this
KELLY_FRACTION = _f("KELLY_FRACTION", 0.25)       # quarter-Kelly sizing

# ---- Edge rules ---------------------------------------------------------
MIN_EDGE = _f("MIN_EDGE", 0.08)          # model prob minus all-in cost, per contract
MIN_PRICE = _f("MIN_PRICE", 0.10)        # skip lottery tickets
MAX_PRICE = _f("MAX_PRICE", 0.85)        # skip pennies-in-front-of-steamroller
TAKE_PROFIT = _f("TAKE_PROFIT", 0.12)    # backup: sell +12c if our edge has mostly shrunk
FEE_RATE = _f("FEE_RATE", 0.07)          # Kalshi taker fee multiplier
MIN_VOLUME = _i("MIN_VOLUME", 50)        # skip dead markets
# If our model disagrees with the market by more than this, assume WE are wrong and skip.
MAX_DISAGREE = _f("MAX_DISAGREE", 0.20)
NO_FADE_FAVORITE = _b("NO_FADE_FAVORITE", True)   # never bet NO on the market's top bracket
# Exits
STOP_LOSS = _f("STOP_LOSS", 0.15)            # price down this much -> re-check, exit if edge is gone
STOP_KEEP_EDGE = _f("STOP_KEEP_EDGE", 0.10)  # ...only hold through a drop if model still sees this much edge
# Blind hard stop (exit at X% loss whatever the model says). OFF by default: on Nov 10 it
# sold 5 weather bets on normal intraday swings and cost $13 of a $14 day (Philly would have won).
HARD_STOP = _f("HARD_STOP", 0.0)
# Cheap contracts (longshots): small fixed stake, held to the result instead of stopped out.
CHEAP_PRICE = _f("CHEAP_PRICE", 0.30)
CHEAP_MAX_STAKE = _f("CHEAP_MAX_STAKE", 3.0)

# ---- Weather model ------------------------------------------------------
# Forecast error (std dev, deg F) by how far out the settlement day is.
SIGMA_NEXT_DAY = _f("SIGMA_NEXT_DAY", 2.6)
SIGMA_SAME_DAY = _f("SIGMA_SAME_DAY", 2.0)
WEATHER_CITIES = [c.strip() for c in os.getenv(
    "WEATHER_CITIES", "ALL").split(",") if c.strip()]
# Market's center vs our forecast center: a gap this big usually means a wrong station/day.
MAX_MEAN_GAP = _f("MAX_MEAN_GAP", 4.0)

# ---- Mentions model -----------------------------------------------------
# Optional fixed list of series tickers; blank = auto-discover "mention"/"say" series.
MENTION_SERIES = [s.strip() for s in os.getenv("MENTION_SERIES", "").split(",") if s.strip()]
# Anything financial is excluded (you trade no financial markets).
MENTION_EXCLUDE = [w.strip().upper() for w in os.getenv(
    "MENTION_EXCLUDE", "EARNINGS,EARN,FOMC,FED,POWELL,CEO,STOCK,CRYPTO,BITCOIN,BTC,ETH,DIVIDEND,SOLANA,INVEST,NASDAQ,DOW,SP500,TSLA,NVDA,AAPL,MSFT,AMZN,META,GOOG,TARIFFRATE").split(",") if w.strip()]
MENTION_MIN_HISTORY = _i("MENTION_MIN_HISTORY", 4)      # past events with this exact word
MENTION_PRIOR_WEIGHT = _f("MENTION_PRIOR_WEIGHT", 3)    # pulls thin history toward series average
MENTION_MIN_HOURS = _f("MENTION_MIN_HOURS", 2)          # don't enter close to / during the event
MENTION_MAX_MOVE = _f("MENTION_MAX_MOVE", 0.15)         # price jumped this much in 24h = event live, skip
MENTION_MAX_PER_TRADE = _f("MENTION_MAX_PER_TRADE", 5)  # half size: weakest data of the set
MENTION_MIN_EDGE = _f("MENTION_MIN_EDGE", 0.10)
MENTION_REFRESH_HOURS = _f("MENTION_REFRESH_HOURS", 6)  # re-find active series / history this often

# ---- Sports model -------------------------------------------------------
# Kalshi game-winner prices vs the sportsbooks' vig-free consensus (The Odds API, free tier).
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
# Up to 10 named books = 1 credit per call. Pinnacle is the sharpest line in the world.
ODDS_BOOKMAKERS = [b.strip() for b in os.getenv(
    "ODDS_BOOKMAKERS", "pinnacle,draftkings,fanduel,betmgm,williamhill_us,betrivers,bovada,betonlineag,lowvig,fanatics"
).split(",") if b.strip()]
ODDS_RESERVE = _i("ODDS_RESERVE", 20)                  # credits never spent (safety margin)
ODDS_EVENTS_MINUTES = _i("ODDS_EVENTS_MINUTES", 60)    # re-read the free game schedule this often
ODDS_MAX_AGE_MIN = _f("ODDS_MAX_AGE_MIN", 30)          # never ENTER on odds older than this
PINNACLE_WEIGHT = _f("PINNACLE_WEIGHT", 3)             # sharp book counts 3x in the consensus
SPORTS_LEAGUES = [s.strip().upper() for s in os.getenv("SPORTS_LEAGUES", "NBA,NFL").split(",") if s.strip()]
SPORTS_SERIES = {"NBA": os.getenv("SPORTS_SERIES_NBA", "KXNBAGAME"),
                 "NFL": os.getenv("SPORTS_SERIES_NFL", "KXNFLGAME")}
SPORTS_MIN_EDGE = _f("SPORTS_MIN_EDGE", 0.06)          # 6c+ under the consensus, after fees
SPORTS_MIN_BOOKS = _i("SPORTS_MIN_BOOKS", 3)
SPORTS_MAX_BOOK_SPREAD = _f("SPORTS_MAX_BOOK_SPREAD", 0.05)   # books 5+ pts apart = news/line moving: skip
SPORTS_WINDOW_HOURS = _f("SPORTS_WINDOW_HOURS", 4)     # only look at games starting within this
SPORTS_STOP_MINUTES = _f("SPORTS_STOP_MINUTES", 10)    # no entries this close to start
SPORTS_POLL_MINUTES = _f("SPORTS_POLL_MINUTES", 40)    # at most one paid odds snapshot per league per this

# Shadow strategies keep scanning and get graded, but put $0 at risk.
# Mentions since Nov 11 (odds less accurate than the market's); forecast Weather since Nov 30
# (17 days, -$138.70, market more accurate than the model over 280 settled).
SHADOW_STRATEGIES = [s.strip() for s in os.getenv("SHADOW_STRATEGIES", "mentions,weather").split(",") if s.strip()]

ENABLED_STRATEGIES = [s.strip() for s in os.getenv(
    "ENABLED_STRATEGIES", "weather,mentions,sports").split(",") if s.strip()]

# ---- Loop ---------------------------------------------------------------
LOOP_MINUTES = _i("LOOP_MINUTES", 10)

# ---- Live gate (approval tests before real money) ----------------------
GATE_MIN_DAYS = _i("GATE_MIN_DAYS", 21)
GATE_MIN_SETTLED = _i("GATE_MIN_SETTLED", 60)
GATE_MIN_ROI = _f("GATE_MIN_ROI", 0.05)
GATE_MAX_DRAWDOWN = _f("GATE_MAX_DRAWDOWN", 0.25)
LIVE_PIN = os.getenv("LIVE_PIN", "")

# ---- Logging / alerts ---------------------------------------------------
SHEETS_WEBHOOK_URL = os.getenv("SHEETS_WEBHOOK_URL", "")
SHEETS_WEBHOOK_SECRET = os.getenv("SHEETS_WEBHOOK_SECRET", "")
ALERT_TZ = os.getenv("ALERT_TZ", "America/Chicago")
SUMMARY_HOUR = _i("SUMMARY_HOUR", 7)                    # morning email at/after this local hour
DASH_URL = os.getenv("DASH_URL", "http://165.245.194.132:8090")

# ---- Dashboard ----------------------------------------------------------
DASH_USER = os.getenv("DASH_USER", "burt")
DASH_PASSWORD = os.getenv("DASH_PASSWORD", "change-me")
DASH_PORT = _i("DASH_PORT", 8090)

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.dirname(__file__)), "edge.db"))
USER_AGENT = os.getenv("USER_AGENT", "kalshi-edge-bot (personal research)")
