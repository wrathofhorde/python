"""타석 결과 확률 모델.

리그 평균(능력치 50 대 50)의 타석당 결과 비율을 기준으로,
타자·투수 능력치 차이에 따라 각 결과의 가중치를 늘리거나 줄인다.
"""

import math
import random
from enum import Enum

from .player import Batter, Pitcher


class Outcome(Enum):
    STRIKEOUT = "삼진"
    WALK = "볼넷"
    HIT_BY_PITCH = "몸에 맞는 공"
    SINGLE = "안타"
    DOUBLE = "2루타"
    TRIPLE = "3루타"
    HOME_RUN = "홈런"
    GROUND_OUT = "땅볼 아웃"
    FLY_OUT = "뜬공 아웃"

    @property
    def is_hit(self) -> bool:
        return self in (Outcome.SINGLE, Outcome.DOUBLE, Outcome.TRIPLE, Outcome.HOME_RUN)

    @property
    def is_at_bat(self) -> bool:
        """타수에 포함되는지 (볼넷·사구 제외)."""
        return self not in (Outcome.WALK, Outcome.HIT_BY_PITCH)


# 리그 평균 타석당 비율
BASE_RATES = {
    Outcome.STRIKEOUT: 0.185,
    Outcome.WALK: 0.095,
    Outcome.HIT_BY_PITCH: 0.010,
    Outcome.SINGLE: 0.170,
    Outcome.DOUBLE: 0.048,
    Outcome.TRIPLE: 0.004,
    Outcome.HOME_RUN: 0.030,
}
GROUND_OUT_SHARE = 0.55  # 나머지 아웃 중 땅볼 비율

# 능력치 차이 1당 영향력. 차이 30이면 약 1.57배
SENSITIVITY = 0.015


def _mod(diff: float) -> float:
    return math.exp(diff * SENSITIVITY)


def outcome_weights(b: Batter, p: Pitcher) -> dict[Outcome, float]:
    w = {
        Outcome.STRIKEOUT: BASE_RATES[Outcome.STRIKEOUT] * _mod(p.stuff - b.contact),
        Outcome.WALK: BASE_RATES[Outcome.WALK] * _mod(b.eye - p.control),
        Outcome.HIT_BY_PITCH: BASE_RATES[Outcome.HIT_BY_PITCH] * _mod((50 - p.control) / 2),
        Outcome.SINGLE: BASE_RATES[Outcome.SINGLE] * _mod(b.contact - p.stuff),
        Outcome.DOUBLE: BASE_RATES[Outcome.DOUBLE] * _mod((b.power + b.contact) / 2 - p.stuff),
        Outcome.TRIPLE: BASE_RATES[Outcome.TRIPLE] * _mod((b.speed - 50) * 2),
        Outcome.HOME_RUN: BASE_RATES[Outcome.HOME_RUN] * _mod(b.power - p.stuff),
    }
    rest = max(0.0, 1.0 - sum(w.values()))
    w[Outcome.GROUND_OUT] = rest * GROUND_OUT_SHARE
    w[Outcome.FLY_OUT] = rest * (1 - GROUND_OUT_SHARE)
    return w


def resolve_at_bat(b: Batter, p: Pitcher, rng: random.Random) -> Outcome:
    w = outcome_weights(b, p)
    return rng.choices(list(w.keys()), weights=list(w.values()), k=1)[0]
