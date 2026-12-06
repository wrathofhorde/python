"""부상: 1군 정규시즌 경기에 나간 선수가 다칠 수 있다.

경기가 끝나면 그 경기에 나간 선수마다 한 번씩 부상을 굴린다 (경기 난수와 따로 쓰는 부상 난수).
다친 선수는 다음 날 감독이 부상자 명단에 올리고(2군으로 말소, `engine/roster.py`) 2군에서 대체 선수를 올린다.
다 나으면 휴식을 마친 선수처럼 1군 자리를 되찾거나 2군에서 경쟁한다. 2군 경기와 포스트시즌에는 다치지 않는다.

확률은 출장 한 번(타자는 타석에 선 경기, 투수는 등판)마다 기본 확률 × 몸 상태:
- 몸 상태: 나이·내구력으로 정해지는 체력 소모 배율(`drain_mult`)과 시즌 체력. 시즌 체력이 TIRED_FROM 아래로
  내려갈수록 위험이 커진다 (체력 60이면 1.5배).
- 포수는 CATCHER_MULT배.
기간은 부위마다 정한 보통 기간에 흩어짐을 곱하고, 부상자 명단 최소 기간(MIN_DAYS)보다 짧지 않다.
"""

import math
import random
from dataclasses import dataclass

from .player import Batter, Pitcher

BATTER_RATE = 0.0032  # 타자: 출장 한 경기마다
STARTER_RATE = 0.011  # 선발 투수: 선발 등판마다
RELIEVER_RATE = 0.0035  # 불펜 투수: 등판마다
CATCHER_MULT = 1.3
TIRED_FROM = 80  # 시즌 체력이 이 아래면 1 내려갈 때마다 위험 +2.5%
TIRED_SLOPE = 0.025
MIN_DAYS = 10  # 부상자 명단 최소 기간 (KBO)
SPREAD = 0.5  # 기간 흩어짐 (로그 정규, 보통 기간의 0.6~1.6배 안쪽이 대부분)

# 부위: (이름, 뽑힐 비중, 보통 기간(일))
BATTER_PARTS = [("햄스트링", 5, 21), ("옆구리", 4, 20), ("허리", 4, 14), ("발목", 3, 14), ("손목", 2, 25),
                ("무릎", 2, 35), ("손가락 골절", 1, 45)]
PITCHER_PARTS = [("팔꿈치", 4, 35), ("어깨", 3, 30), ("옆구리", 3, 22), ("허리", 2, 14), ("손가락 물집", 2, 12),
                 ("팔꿈치 인대", 1, 200)]  # 인대 수술은 시즌 아웃


@dataclass
class Injury:
    day: int  # 다친 경기일 (0부터)
    team: object  # Team
    player: Batter | Pitcher
    part: str
    days: int  # 예상 결장 일수

    @property
    def back(self) -> int:
        """다 나아서 다시 등록할 수 있는 경기일."""
        return self.day + 1 + self.days

    def text(self) -> str:
        span = "시즌 아웃 예상" if self.days >= 120 else f"약 {self.days}일"
        return f"{self.player.name} 부상 ({self.part}, {span})"


def risk(x: Batter | Pitcher, starter: bool = False) -> float:
    base = (STARTER_RATE if starter else RELIEVER_RATE) if isinstance(x, Pitcher) else BATTER_RATE
    if isinstance(x, Batter) and x.position == "C":
        base *= CATCHER_MULT
    tired = 1 + TIRED_SLOPE * max(0.0, TIRED_FROM - x.energy)
    return base * x.drain_mult * tired


def roll(g, day: int, rng: random.Random) -> list[Injury]:
    """경기에 나간 선수마다 부상을 굴린다. 다치지 않은 선수는 난수를 한 번, 다친 선수는 세 번(부위·기간) 쓴다."""
    out = []
    for team in (g.away, g.home):
        mine = set(team.org_batters) | set(team.org_pitchers)
        for x, line in g.batting_lines.items():
            if x in mine and line.pa and isinstance(x, Batter) and rng.random() < risk(x):
                out.append(_hurt(x, team, day, rng))
        for x, line in g.pitching_lines.items():
            if x in mine and rng.random() < risk(x, starter=line.gs > 0):
                out.append(_hurt(x, team, day, rng))
    return out


def _hurt(x: Batter | Pitcher, team, day: int, rng: random.Random) -> Injury:
    parts = PITCHER_PARTS if isinstance(x, Pitcher) else BATTER_PARTS
    name, _, typical = rng.choices(parts, weights=[w for _, w, _ in parts], k=1)[0]
    days = max(MIN_DAYS, round(typical * math.exp(rng.gauss(0, SPREAD))))
    return Injury(day, team, x, name, days)
