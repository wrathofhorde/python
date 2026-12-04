"""새 게임의 리그 구성: 난이도, 연고지 도시, 구단 이름, 구장.

새 게임을 시작할 때 플레이어는
1) 난이도(쉬움·보통·어려움)를 고르고 — 플레이어 구단의 관중석과 관중 규모(시장 크기)가 정해진다,
2) 전국 20개 도시 중에서 연고지를 고르고 — 연고지는 이름과 권역만 정한다. 실제로는 작은 도시라도
   관중은 난이도대로 온다 (자기 고향을 고르고도 쉽게 풀어 갈 수 있게),
3) 구단 이름을 목록에서 고른다.
나머지 9개 구단은 권역별 몫(수도권 2~4팀, 영남 2~5팀 …)을 지키며 다른 도시에 흩어 놓는다. 플레이어가 고른
도시도 그 권역의 몫을 하나 차지하므로, 고른 곳에 따라 권역별 구단 배치가 달라진다.
컴퓨터 구단의 관중석은 도시 규모(시장 크기)에 흔들림을 더해 정하고, 선수단(data/teams.json의 10개)은 무작위로 나눈다.
어려움이면 플레이어 구단이 받은 선수단의 비싼 FA 자격 선수를 젊은 유망주로 바꿔 연봉을 쓸 수 있는 돈에 맞춘다
(첫해는 약하지만 몇 년 뒤 큰다).

기본 리그(서울 호크스 ~ 제주 오션스, 난이도 없이 `--season` 등으로 돌릴 때)는 이 모듈을 거치지 않고 그대로다.
같은 시드 + 같은 선택이면 같은 리그가 만들어진다.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, replace

from .ballpark import BASE_CORNER, PARKS, Ballpark, league_norm


@dataclass(frozen=True)
class City:
    name: str
    region: str  # 권역
    market: float  # 시장 크기 (0~1): 인구와 야구 열기를 섞어 잡은 값. 관중 점유율의 출발점
    dome: bool = False  # 새로 만드는 구장이 돔인지 (기본 리그 도시는 기본 리그 구장을 그대로 쓴다)


CITIES: list[City] = [
    City("서울", "수도권", 1.0), City("인천", "수도권", 0.7), City("수원", "수도권", 0.6),
    City("성남", "수도권", 0.5), City("고양", "수도권", 0.5, dome=True), City("용인", "수도권", 0.45),
    City("부천", "수도권", 0.4),
    City("춘천", "강원", 0.3), City("강릉", "강원", 0.3),
    City("대전", "충청", 0.6), City("청주", "충청", 0.4), City("천안", "충청", 0.4),
    City("광주", "호남", 0.7), City("전주", "호남", 0.45),
    City("대구", "대구·경북", 0.75), City("포항", "대구·경북", 0.35),
    City("부산", "부산·울산·경남", 0.9), City("울산", "부산·울산·경남", 0.5), City("창원", "부산·울산·경남", 0.55),
    City("제주", "제주", 0.35),
]
CITY = {c.name: c for c in CITIES}
DEFAULT_MARKET = 0.5

# 권역별 구단 수 (최소, 최대). 10개 구단일 때 최소 합 6, 나머지 4팀은 시장 크기에 비례해 뽑는다
REGIONS: dict[str, tuple[int, int]] = {
    "수도권": (2, 4), "강원": (0, 1), "충청": (1, 2), "호남": (1, 2),
    "대구·경북": (1, 2), "부산·울산·경남": (1, 3), "제주": (0, 1),
}
MARKET_WEIGHT_POWER = 1.5  # 남은 자리를 뽑을 때 시장 크기의 이 제곱에 비례 (큰 도시가 더 잘 뽑힌다)

# 구단 이름과 팀 컬러. 앞 10개는 기본 리그 이름
NICKNAMES: list[tuple[str, str]] = [
    ("호크스", "#1E5AA8"), ("웨일즈", "#C8102E"), ("마린즈", "#0B2545"), ("블레이즈", "#F26B21"),
    ("피닉스", "#6A1B9A"), ("스타즈", "#2E7D32"), ("나이츠", "#37474F"), ("샤크스", "#00838F"),
    ("레인저스", "#8D6E63"), ("오션스", "#0288D1"),
    ("타이탄즈", "#5D4037"), ("썬더스", "#FBC02D"), ("팰컨스", "#455A64"), ("울브즈", "#546E7A"),
    ("코메츠", "#3949AB"), ("바이킹스", "#AD1457"), ("크라운즈", "#B8860B"), ("스톰즈", "#00695C"),
    ("레이븐스", "#212121"), ("볼츠", "#F9A825"),
]

@dataclass(frozen=True)
class Difficulty:
    capacity: int  # 플레이어 구단의 관중석 (관중 수입의 상한)
    market: float  # 플레이어 구단의 시장 크기 (연고지 도시와 상관없이 이 값으로 관중이 온다)
    prospects: bool = False  # 플레이어 구단의 비싼 FA 자격 선수를 젊은 유망주로 바꿔 연봉을 쓸 수 있는 돈에 맞춘다


# 경기당 관중(평균적인 날): 쉬움 약 22,500명 (서울급), 보통 약 13,400명 (리그 중간), 어려움 약 6,700명 (제주급)
DIFFICULTIES: dict[str, Difficulty] = {
    "쉬움": Difficulty(25000, 1.0), "보통": Difficulty(18000, 0.65), "어려움": Difficulty(11000, 0.35, prospects=True),
}
DIFFICULTY_KEYS = {"easy": "쉬움", "normal": "보통", "hard": "어려움"}  # 명령줄용

# 컴퓨터 구단 관중석 = 기본 + 시장 크기 × 기울기 + 흔들림, 500석 단위
CAPACITY_BASE, CAPACITY_SLOPE, CAPACITY_NOISE = 9000, 16000, 1500
CAPACITY_MIN, CAPACITY_MAX, CAPACITY_UNIT = 9000, 26000, 500


@dataclass(frozen=True)
class Setup:
    """새 게임에서 플레이어가 고른 것."""
    difficulty: str  # 쉬움 / 보통 / 어려움
    city: str
    nickname: str

    @property
    def team_name(self) -> str:
        return f"{self.city} {self.nickname}"


def market_of(city: str) -> float:
    c = CITY.get(city)
    return c.market if c else DEFAULT_MARKET


def city_park(city: City) -> Ballpark:
    """도시의 구장 모양. 기본 리그 도시는 기본 리그 구장, 다른 도시는 도시 이름으로 정해지는 구장 (매번 같다)."""
    if city.name in PARKS:
        return PARKS[city.name]
    rng = random.Random(f"park-{city.name}")
    corner = BASE_CORNER + round(rng.uniform(-5, 2.5) * 2) / 2  # 95~102.5m
    tilt = round(rng.uniform(-2, 2) * 2) / 2  # 좌우가 조금 다르다
    center = corner + rng.choice([20, 21, 22, 23, 24])
    wall = round(rng.uniform(2.4, 6.0), 1)
    kind = "돔" if city.dome else rng.choice(["야구장", "볼파크", "필드", "시민 구장"])
    return Ballpark(f"{city.name} {kind}", city.dome, corner + tilt, center, corner - tilt, wall)


def capacity_for(city: City, rng: random.Random) -> int:
    n = CAPACITY_BASE + CAPACITY_SLOPE * city.market + rng.gauss(0, CAPACITY_NOISE)
    n = round(n / CAPACITY_UNIT) * CAPACITY_UNIT
    return int(min(CAPACITY_MAX, max(CAPACITY_MIN, n)))


def place_cities(first: City, count: int, rng: random.Random) -> list[City]:
    """플레이어 도시(first)를 넣고 권역별 몫을 지키며 나머지 도시를 고른다. 플레이어 도시가 맨 앞."""
    chosen = [first]
    have = {r: 0 for r in REGIONS}
    have[first.region] += 1

    def pick(cands: list[City]) -> None:
        city = rng.choices(cands, weights=[c.market ** MARKET_WEIGHT_POWER for c in cands])[0]
        chosen.append(city)
        have[city.region] += 1

    # 1) 최소 몫부터 (시장이 큰 권역 먼저: 팀 수가 적을 때 큰 권역이 먼저 찬다)
    order = sorted(REGIONS, key=lambda r: -max(c.market for c in CITIES if c.region == r))
    for region in order:
        while have[region] < REGIONS[region][0] and len(chosen) < count:
            pick([c for c in CITIES if c.region == region and c not in chosen])
    # 2) 남은 자리: 최대 몫이 남은 권역의 도시 중에서 시장 크기에 비례해
    while len(chosen) < count:
        cands = [c for c in CITIES if c not in chosen and have[c.region] < REGIONS[c.region][1]]
        if not cands:
            raise ValueError(f"도시가 모자랍니다 ({count}개 구단)")
        pick(cands)
    return chosen


def build_league(pool: list[dict], setup: Setup, seed: int | None, count: int = 10) -> list[dict]:
    """선수단 풀(Team.to_dict 형태)로 새 게임 리그의 구단들을 만든다. 플레이어 구단이 맨 앞."""
    if setup.difficulty not in DIFFICULTIES:
        raise ValueError(f"난이도: {', '.join(DIFFICULTIES)} 중 하나 (받은 값 {setup.difficulty})")
    if setup.city not in CITY:
        raise ValueError(f"도시를 찾을 수 없습니다: {setup.city}")
    names = dict(NICKNAMES)
    if setup.nickname not in names:
        raise ValueError(f"구단 이름을 찾을 수 없습니다: {setup.nickname}")
    if count > len(pool):
        raise ValueError(f"팀 풀에 {len(pool)}개 팀뿐입니다 (요청 {count}개)")
    rng = random.Random(None if seed is None else f"world-{seed}")
    cities = place_cities(CITY[setup.city], count, rng)
    others = [n for n, _ in NICKNAMES if n != setup.nickname]
    rng.shuffle(others)
    nicknames = [setup.nickname] + others[:count - 1]
    rosters = [dict(t) for t in pool[:count]]
    rng.shuffle(rosters)
    level = DIFFICULTIES[setup.difficulty]
    if level.prospects:
        rosters[0] = _prospect_roster(rosters, rng)
    capacity = [level.capacity] + [capacity_for(c, rng) for c in cities[1:]]
    parks = [replace(city_park(c), capacity=n) for c, n in zip(cities, capacity)]
    norm = league_norm(parks)
    teams = []
    for city, nick, park, roster in zip(cities, nicknames, parks, rosters):
        roster.update(name=f"{city.name} {nick}", short=nick, color=names[nick], city=city.name,
                      park=asdict(replace(park, norm=norm)))
        teams.append(roster)
    teams[0]["market"] = level.market  # 플레이어 구단: 도시 대신 난이도의 시장 크기
    return teams


PROSPECT_PAYROLL = 360000  # 유망주 선수단의 첫 시즌 연봉 총액 목표 (어려움 구단이 쓸 수 있는 돈 약 36억)
PROSPECT_AGES = (21, 24)  # 바꿔 넣는 유망주 나이
PROSPECT_DROP = (8, 12)  # 지금 기량은 바꾼 선수보다 능력치마다 이만큼 낮고
PROSPECT_ROOM = (6, 12)  # 잠재력은 바꾼 선수의 지금 기량보다 이만큼 높다


def _prospect_roster(rosters: list[dict], rng: random.Random) -> dict:
    """rosters[0](플레이어 구단)의 FA 자격 선수를 연봉이 높은 순서로 젊은 유망주로 바꿔,
    첫 시즌 연봉 총액이 PROSPECT_PAYROLL 아래가 될 때까지. 자리(포지션·역할·1군/2군)는 그대로다."""
    from .newplayer import MAX_POTENTIAL, make_name
    from .player import FA_YEARS, Batter
    from .salary import league_level, salary
    from .team import Team
    teams = [Team.from_dict(d) for d in rosters]
    level = league_level(teams)
    team = teams[0]
    used = {x.name for t in teams for x in t.org_batters + t.org_pitchers}
    xs = team.org_batters + team.org_pitchers
    total = sum(salary(x, level) for x in xs)
    for x in sorted([x for x in xs if x.pro_years >= FA_YEARS], key=lambda x: -salary(x, level)):
        if total <= PROSPECT_PAYROLL:
            break
        before = salary(x, level)
        old = x.overall
        drop = rng.randint(*PROSPECT_DROP)
        if isinstance(x, Batter):
            x.contact, x.power, x.eye = (max(20, v - drop) for v in (x.contact, x.power, x.eye))
        else:
            x.stuff, x.control = (max(20, v - drop) for v in (x.stuff, x.control))
        x.age = rng.randint(*PROSPECT_AGES)
        x.pro_years = min(FA_YEARS - 1, max(1, x.age - 20))
        x.potential = min(MAX_POTENTIAL, round(old + rng.randint(*PROSPECT_ROOM)))
        x.contract, x.last_salary, x.last_war = 0, 0, 0.0
        x.name = make_name(rng, used)
        used.add(x.name)
        total += salary(x, level) - before
    d = team.to_dict()
    d.update({k: v for k, v in rosters[0].items() if k not in d})
    return d


def expected_crowd(market: float, capacity: int) -> int:
    """요일·달·성적 보정 없이 본 경기당 관중 (참고값)."""
    from .attendance import BASE_OCCUPANCY, MARKET_OCCUPANCY
    return round(capacity * min(1.0, BASE_OCCUPANCY + MARKET_OCCUPANCY * market))


def format_setup(teams: list[dict], player: dict) -> str:
    """새 게임 리그 구성: 구단별 연고지·권역·구장·관중석·예상 관중 (플레이어 구단에 ▶).
    teams는 Team.to_dict 형태, player는 {"team": 약칭, "difficulty": 난이도, "city": 도시}."""
    from .fmt import ljust
    out = [f"■ 새 게임 — 난이도 {player['difficulty']}, {player['city']} {player['team']}",
           "  구단              권역            구장                   관중석  예상 관중"]
    for d in teams:
        city = CITY.get(d.get("city", ""))
        park = d.get("park", {})
        seats = park.get("capacity", 0)
        mark = "▶" if d["short"] == player["team"] else " "
        roof = " (돔)" if park.get("dome") else ""
        crowd = expected_crowd(d.get("market", city.market if city else DEFAULT_MARKET), seats)
        out.append(f" {mark}{ljust(d['name'], 16)} {ljust(city.region if city else '-', 15)} "
                   f"{ljust(park.get('name', '-') + roof, 20)} {seats:>7,} {crowd:>9,}")
    return "\n".join(out)
