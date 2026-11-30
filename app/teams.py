"""Match a Kalshi game market (e.g. KXNBAGAME-26JAN16LALBOS-BOS) to the sportsbook team name
("Boston Celtics"). Two independent signals: the team code at the end of the ticker, and the
market's yes_sub_title. If they point to different teams we refuse to guess."""
import re

# full name (as the sportsbooks spell it): codes Kalshi or others may use
NBA = {
    "Atlanta Hawks": ["ATL"], "Boston Celtics": ["BOS"], "Brooklyn Nets": ["BKN", "BRK", "BK"],
    "Charlotte Hornets": ["CHA", "CHO"], "Chicago Bulls": ["CHI"], "Cleveland Cavaliers": ["CLE"],
    "Dallas Mavericks": ["DAL"], "Denver Nuggets": ["DEN"], "Detroit Pistons": ["DET"],
    "Golden State Warriors": ["GSW", "GS"], "Houston Rockets": ["HOU"], "Indiana Pacers": ["IND"],
    "Los Angeles Clippers": ["LAC"], "Los Angeles Lakers": ["LAL"], "Memphis Grizzlies": ["MEM"],
    "Miami Heat": ["MIA"], "Milwaukee Bucks": ["MIL"], "Minnesota Timberwolves": ["MIN"],
    "New Orleans Pelicans": ["NOP", "NO", "NOR"], "New York Knicks": ["NYK", "NY"],
    "Oklahoma City Thunder": ["OKC"], "Orlando Magic": ["ORL"], "Philadelphia 76ers": ["PHI"],
    "Phoenix Suns": ["PHX", "PHO"], "Portland Trail Blazers": ["POR"], "Sacramento Kings": ["SAC"],
    "San Antonio Spurs": ["SAS", "SA"], "Toronto Raptors": ["TOR"], "Utah Jazz": ["UTA", "UTAH"],
    "Washington Wizards": ["WAS", "WSH"],
}
NFL = {
    "Arizona Cardinals": ["ARI"], "Atlanta Falcons": ["ATL"], "Baltimore Ravens": ["BAL"],
    "Buffalo Bills": ["BUF"], "Carolina Panthers": ["CAR"], "Chicago Bears": ["CHI"],
    "Cincinnati Bengals": ["CIN"], "Cleveland Browns": ["CLE"], "Dallas Cowboys": ["DAL"],
    "Denver Broncos": ["DEN"], "Detroit Lions": ["DET"], "Green Bay Packers": ["GB", "GNB"],
    "Houston Texans": ["HOU"], "Indianapolis Colts": ["IND"], "Jacksonville Jaguars": ["JAX", "JAC"],
    "Kansas City Chiefs": ["KC", "KAN"], "Las Vegas Raiders": ["LV", "LVR"],
    "Los Angeles Chargers": ["LAC"], "Los Angeles Rams": ["LAR", "LA"], "Miami Dolphins": ["MIA"],
    "Minnesota Vikings": ["MIN"], "New England Patriots": ["NE", "NWE"], "New Orleans Saints": ["NO", "NOR"],
    "New York Giants": ["NYG"], "New York Jets": ["NYJ"], "Philadelphia Eagles": ["PHI"],
    "Pittsburgh Steelers": ["PIT"], "San Francisco 49ers": ["SF", "SFO"], "Seattle Seahawks": ["SEA"],
    "Tampa Bay Buccaneers": ["TB", "TAM"], "Tennessee Titans": ["TEN"], "Washington Commanders": ["WAS", "WSH"],
}
LEAGUES = {"NBA": NBA, "NFL": NFL}


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", "", (s or "").lower()).strip()


def _split(full):
    """'Los Angeles Lakers' -> ('los angeles', 'lakers'); 'Portland Trail Blazers' handled."""
    words = full.split()
    for city_len in (3, 2, 1):
        city = " ".join(words[:city_len])
        if city in ("Golden State", "Los Angeles", "New York", "New Orleans", "New England",
                    "Oklahoma City", "San Antonio", "San Francisco", "Green Bay", "Kansas City",
                    "Las Vegas", "Tampa Bay"):
            return _norm(city), _norm(" ".join(words[city_len:]))
    return _norm(words[0]), _norm(" ".join(words[1:]))


def by_code(league, ticker):
    code = (ticker or "").rsplit("-", 1)[-1].upper()
    hits = [full for full, codes in LEAGUES[league].items() if code in codes]
    return hits[0] if len(hits) == 1 else None


def by_name(league, text):
    """Match 'Boston', 'Celtics', 'Boston Celtics', 'Los Angeles L', 'LA Lakers', ..."""
    t = _norm(text).replace("la ", "los angeles ", 1) if _norm(text).startswith("la ") else _norm(text)
    if not t:
        return None
    hits = []
    for full in LEAGUES[league]:
        city, nick = _split(full)
        if t == _norm(full) or t == nick or nick and re.search(rf"\b{re.escape(nick)}\b", t):
            hits.append(full)
        elif t == city:
            hits.append(full)
        elif t.startswith(city + " ") and nick.startswith(t[len(city) + 1:]):   # "los angeles l"
            hits.append(full)
    hits = list(dict.fromkeys(hits))
    return hits[0] if len(hits) == 1 else None


def team_for(league, market):
    """The sportsbook name of the team this market's YES side is on, or None if unsure."""
    a = by_code(league, market.get("ticker"))
    b = by_name(league, market.get("yes_sub_title") or "")
    if a and b and a != b:
        return None
    return a or b
