"""관중: 1군 홈 경기마다 관중 수를 정한다.

관중 = 구장 수용 인원 × 점유율. 점유율은 연고지 시장 크기에서 출발해 요일·달·홈 팀 성적·순위 싸움·
상대 팀 인기·더블헤더에 따라 오르내린다. 홈 개막전은 매진이다.
경기 결과에는 영향이 없다: 시즌 난수와 따로 쓰는 난수(`Season.crowd_rng`)로 정한다.
(나중에 입장 수입과 구단 예산에 쓸 값이다. 지금은 기록·표시만 한다.)
"""

from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .team import Team
from .finance import ticket_of
from .world import assist, market_of

if TYPE_CHECKING:
    from .season import Season

BASE_OCCUPANCY, MARKET_OCCUPANCY = 0.45, 0.45  # 기본 점유율 = 0.45 + 0.45 × 시장 크기 (서울 0.90, 제주 0.61)
WEEKDAY = {1: 0.78, 2: 0.78, 3: 0.82, 4: 0.95, 5: 1.25, 6: 1.15, 0: 0.9}  # 월(0)~일(6). 월요일은 잔여 경기뿐
MONTH = {3: 1.05, 4: 0.95, 5: 1.05, 6: 1.0, 7: 0.92, 8: 0.92, 9: 1.0, 10: 1.05}  # 한여름은 덥고 비가 잦다
FORM_EFFECT = 1.0  # 홈 팀 승률이 .600이면 +10%, .400이면 −10%
FORM_GAMES = 40  # 시즌 초에는 작년 순위로 본다. 이 경기 수를 치르면 올해 승률만 본다
RACE_FROM_MONTH = 8  # 이달부터 5위 싸움을 본다
RACE_GAMES, RACE_BONUS = 3.0, 1.08  # 5위와 3경기 차 안이면 +8%
OUT_GAMES, OUT_PENALTY = 10.0, 0.9  # 5위보다 10경기 넘게 뒤지면 −10%
POSTSEASON_SPOTS = 5
VISITOR_EFFECT = 0.15  # 상대 팀 시장 크기가 평균(0.6)보다 0.1 클 때마다 +1.5%
MAKEUP_FACTOR = 0.8  # 비로 밀려 붙은 더블헤더 1차전은 미리 표를 산 사람이 적다
NOISE = 0.07  # 경기마다 흔들림 (표준편차, 배율)
MIN_OCCUPANCY = 0.15
MIN_MARKET, MAX_MARKET = 0.15, 1.2  # 팬층 변화를 더한 시장 크기의 범위


def market(team: Team) -> float:
    """시장 크기: 구단에 정해 둔 값(새 게임 플레이어 구단은 난이도), 없으면 연고지 도시 (`engine/world.py`).
    팬층을 더하고, 포스트시즌 진출 뒤 관중 증가가 남았으면(난이도 도움) 그 값도 더한다."""
    base = team.market if team.market is not None else market_of(team.home_city)
    lift = assist(team).boost if team.boost > 0 else 0.0
    return max(MIN_MARKET, min(MAX_MARKET, base + team.fans + lift))


@dataclass
class Gate:
    """한 구단의 홈 관중 기록."""
    games: int = 0
    total: int = 0
    full: int = 0  # 매진 경기
    best: int = 0
    by_day: dict[int, list[int]] = field(default_factory=dict)  # 요일별 [경기, 관중]

    def add(self, n: int, capacity: int, weekday: int) -> None:
        self.games += 1
        self.total += n
        self.full += n >= capacity
        self.best = max(self.best, n)
        row = self.by_day.setdefault(weekday, [0, 0])
        row[0] += 1
        row[1] += n

    @property
    def avg(self) -> float:
        return self.total / self.games if self.games else 0.0


def _pct(season: Season, team: Team) -> float:
    """관중이 보는 홈 팀 성적: 시즌 초에는 작년 순위, 경기가 쌓이면 올해 승률."""
    st = season.standings[team]
    n = len(season.teams)
    log = team.record_log
    prev = 0.5 + (((n + 1) / 2 - log[-1]["rank"]) / (n - 1)) * 0.2 if log and n > 1 else 0.5  # 1위 .600, 꼴찌 .400
    w = min(1.0, st.games / FORM_GAMES)
    return (1 - w) * prev + w * (st.pct if st.games else 0.5)


def _race(season: Season, team: Team, day: dt.date) -> float:
    if day.month < RACE_FROM_MONTH or len(season.teams) <= POSTSEASON_SPOTS:
        return 1.0
    order = sorted(season.standings.values(), key=lambda s: s.pct, reverse=True)
    me = season.standings[team]
    fifth, sixth = order[POSTSEASON_SPOTS - 1], order[POSTSEASON_SPOTS]
    line = sixth if me in order[:POSTSEASON_SPOTS] else fifth  # 5위 안이면 6위와, 밖이면 5위와 견준다
    gap = abs(season.games_behind(me, line) if me is not line else 0.0)
    if me not in order[:POSTSEASON_SPOTS] and season.games_behind(me, fifth) > OUT_GAMES:
        return OUT_PENALTY
    return RACE_BONUS if gap <= RACE_GAMES else 1.0


def occupancy(season: Season, away: Team, home: Team, day: dt.date, makeup: bool) -> float:
    """노이즈를 넣기 전 점유율."""
    occ = BASE_OCCUPANCY + MARKET_OCCUPANCY * market(home)
    occ *= WEEKDAY.get(day.weekday(), 1.0) * MONTH.get(day.month, 1.0)
    occ *= 1 + FORM_EFFECT * (_pct(season, home) - 0.5)
    occ *= _race(season, home, day)
    occ *= 1 + VISITOR_EFFECT * (market(away) - 0.6)
    occ *= ticket_of(home)[1]  # 입장권 가격
    if makeup:
        occ *= MAKEUP_FACTOR
    return occ


def crowd(season: Season, away: Team, home: Team, day: dt.date, makeup: bool, opener: bool,
          rng: random.Random) -> int:
    """이 경기의 관중 수. opener: 그 구단의 홈 개막전 (매진)."""
    capacity = home.park.capacity
    noise = rng.gauss(1.0, NOISE)  # 개막전에도 뽑아 둔다 (난수 순서가 개막전 여부에 흔들리지 않게)
    if opener:
        return capacity
    occ = max(MIN_OCCUPANCY, min(1.0, occupancy(season, away, home, day, makeup) * noise))
    return round(capacity * occ)
