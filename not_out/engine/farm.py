"""2군(퓨처스) 경기용 선수단.

2군 명단은 등록·말소로 매일 바뀌므로, 경기가 있는 날마다 그날의 2군 선수로
경기용 팀(FarmSquad)을 새로 짠다. 경기 자체는 1군과 같은 Game 엔진으로 진행한다.
휴식 차원에서 내려온 선수는 경기에 나서지 않고 쉰다.
"""

import random

from .player import Batter, Pitcher
from .team import BATTER_DRAIN, CATCHER_DRAIN_MULT, Team

LINEUP_NOISE = 12  # 2군은 여러 선수를 고루 써 본다: 기량 순서에 이만큼의 변동을 줘서 라인업을 정한다
LINEUP_GROUPS = {"OF": 3, "IF": 5, "C": 1}  # 내야수 5명 중 1명은 지명타자
READY_TIRED = 0.1  # 선발은 지난 등판의 피로가 이 비율 아래로 풀려야 다시 나선다


class FarmSquad(Team):
    """그날 2군 경기에 나서는 선수단. 회복은 Team.farm_day가 맡으므로 여기서는 소모만 계산한다."""

    def start_game(self, rest: bool = True) -> None:
        self.order_idx = 0
        self.bench_today = list(self.bench)
        for b in self.lineup:
            b.spend(BATTER_DRAIN * (CATCHER_DRAIN_MULT if b.position == "C" else 1.0))


def build_squad(club: Team, rng: random.Random, last_start: dict[Pitcher, int],
                games: dict[Pitcher, int] | None = None) -> FarmSquad | None:
    """club의 2군 선수로 오늘 경기용 팀을 짠다. 선수가 모자라면 None.

    games: 투수별 2군 등판 수. 접전이 아닐 때 등판이 적은 불펜부터 쓴다.
    """
    batters = [b for b in club.farm_batters if not b.resting]
    pitchers = [p for p in club.farm_pitchers if not p.resting]
    seen = {b: b.value + rng.gauss(0, LINEUP_NOISE) for b in batters}
    lineup: list[Batter] = []
    for group, n in LINEUP_GROUPS.items():
        pool = sorted((b for b in batters if b.group == group), key=lambda b: -seen[b])
        if len(pool) < n:
            return None
        lineup += pool[:n]
    lineup.sort(key=lambda b: -seen[b])  # 잘 치는 순서로 타순
    bench = [b for b in batters if b not in lineup]

    starters = [p for p in pitchers if p.is_starter]
    relievers = [p for p in pitchers if not p.is_starter]
    if not relievers:
        return None
    # 가장 오래 쉰 선발부터. 준비된 선발이 없으면 불펜에서 대체 선발
    ready = [p for p in starters if p.tired / p.max_pitches <= READY_TIRED]
    if ready:
        starter = min(ready, key=lambda p: (last_start.get(p, -1), -p.value))
    else:
        starter = max([p for p in relievers if p.rested] or relievers, key=lambda p: p.stamina)
        starter.spot = True
    squad = FarmSquad(
        name=f"{club.name} 2군", short=club.short, color=club.color,
        lineup=lineup, rotation=[starter], bullpen=[p for p in relievers if p is not starter], bench=bench,
    )
    squad.pitcher = starter
    if games is not None:
        # 2군은 전원이 체력이 넉넉해 체력 순서가 의미 없다: 등판이 적었던 투수부터, 같으면 기량 순
        squad.reliever_key = lambda p: (-games.get(p, 0), p.value)
    return squad
