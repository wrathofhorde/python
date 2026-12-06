"""타석 결과 확률 모델.

리그 평균(능력치 50 대 50)의 타석당 결과 비율을 기준으로,
타자·투수 능력치 차이에 따라 각 결과의 가중치를 늘리거나 줄인다.
"""

import math
import random
from enum import Enum

from .ballpark import Ballpark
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
    Outcome.STRIKEOUT: 0.195,
    Outcome.WALK: 0.086,
    Outcome.HIT_BY_PITCH: 0.010,
    Outcome.SINGLE: 0.157,
    Outcome.DOUBLE: 0.043,
    Outcome.TRIPLE: 0.004,
    Outcome.HOME_RUN: 0.022,
}
GROUND_OUT_SHARE = 0.55  # 나머지 아웃 중 땅볼 비율

# 능력치 차이 1당 영향력. 차이 30이면 약 1.57배
SENSITIVITY = 0.015


# 좌우 상성: 투수와 반대 손 타석이면 타자가, 같은 손이면 투수가 유리하다.
# 같은 손 대결이 더 많아서, 리그 평균이 변하지 않도록 두 값을 다르게 둔다
PLATOON_OPPOSITE = 2.2  # 반대 손 대결에서 타자의 컨택·파워·선구안에 더하는 점수
PLATOON_SAME = 1.8  # 같은 손 대결에서 깎는 점수


def platoon_edge(b: Batter, p: Pitcher) -> float:
    """좌우 상성으로 타자 능력치에 더해지는 점수 (음수면 불리)."""
    return PLATOON_OPPOSITE if b.side_against(p.throws) != p.throws else -PLATOON_SAME


# ---- 구종 ----
# 어떤 구종을 던지는지는 투수의 유형을, 몇 가지를 던지는지는 같은 타자를 다시 만났을 때의 버티는 힘을 정한다.
# 유형: 직구를 뺀 구종들의 특성을 평균한다 (구종이 많다고 특성이 쌓이지는 않는다).
#   same/opp 같은 손/반대 손 타자의 능력치를 깎는 점수, k 삼진 계산에서 구위에 더하는 점수,
#   bb 볼넷 계산에서 제구에서 깎는 점수, hr 홈런 계산에서 구위에 더하는 점수, gb 땅볼 비율 증가분
PITCH_TRAITS: dict[str, dict[str, float]] = {
    "슬라이더": {"same": 5},  # 같은 손 타자의 바깥쪽으로 달아난다
    "체인지업": {"opp": 5},  # 반대 손 타자의 타이밍을 뺏는다
    "커브": {"k": 4},
    "포크볼": {"k": 7, "bb": 3},  # 헛스윙을 많이 끌어내지만 볼이 되기 쉽다
    "스플리터": {"k": 5, "bb": 1.5},
    "커터": {"hr": 6},  # 배트 중심을 비껴가 장타가 줄어든다
    "투심": {"gb": 0.12, "k": -2},  # 맞혀 잡는 공: 땅볼이 늘고 삼진은 준다
    "싱커": {"gb": 0.18, "k": -3, "hr": 4},
}
_TRAIT_KEYS = ("same", "opp", "k", "bb", "hr", "gb")

# ---- 투구 폼 ----
# 구종 특성에 그대로 더한다. same/opp는 투수 기준 (+면 그 손 타자의 능력치를 깎는다).
# 사이드암·언더핸드는 같은 손 타자에게 강하고 반대 손 타자에게 약하다. 우완이 만나는 타자의 약 68%가
# 같은 손이라, 반대 손 쪽을 더 크게 잡아 리그 평균이 거의 변하지 않게 했다
ARM_TRAITS: dict[str, dict[str, float]] = {
    "오버핸드": {"k": 1, "gb": -0.03, "hr": -1},  # 높은 타점에서 내리꽂는다: 삼진·뜬공형
    "스리쿼터": {},
    "사이드암": {"same": 2, "opp": -4, "gb": 0.06},
    "언더핸드": {"same": 2, "opp": -3.5, "gb": 0.10},
}
UNDER_FIRST_LOOK = 2.0  # 언더핸드는 낯설다: 처음 만나는 타자에게 구위 +2 더
UNDER_FAMILIAR = 0.5  # 대신 다시 만날 때마다 0.5 더 깎인다
# 타순이 돌아 같은 타자를 다시 만날 때마다 구위가 깎인다. 구종이 많을수록 덜 깎인다
FIRST_LOOK = 1.0  # 처음 만나는 타자에게는 구위 +1
FAMILIAR_BASE = 4.0  # 3종 투수가 같은 타자를 한 번 더 만날 때마다 깎이는 구위
FAMILIAR_PER_PITCH = 1.6  # 구종이 하나 늘 때마다 그 폭이 줄어드는 정도
FAMILIAR_MIN = 0.3

_style_cache: dict[tuple[str, ...], dict[str, float]] = {}


def pitch_style(p: Pitcher) -> dict[str, float]:
    """직구를 뺀 구종 특성의 평균에 투구 폼 특성을 더한 값."""
    key = (p.arm, *p.repertoire)
    if key not in _style_cache:
        extra = [PITCH_TRAITS.get(name, {}) for name in p.repertoire[1:]]
        arm = ARM_TRAITS.get(p.arm, {})
        _style_cache[key] = {k: sum(t.get(k, 0.0) for t in extra) / max(1, len(extra)) + arm.get(k, 0.0)
                             for k in _TRAIT_KEYS}
    return _style_cache[key]


def familiarity(p: Pitcher, seen: int) -> float:
    """이 경기에서 seen번 상대해 본 타자에게 깎이는 구위 (처음이면 음수 = 투수 유리)."""
    step = max(FAMILIAR_MIN, FAMILIAR_BASE - FAMILIAR_PER_PITCH * (len(p.repertoire) - 3))
    if p.arm == "언더핸드":
        return (step + UNDER_FAMILIAR) * seen - FIRST_LOOK - UNDER_FIRST_LOOK
    return step * seen - FIRST_LOOK


# 타석 결과별 투구 수 분포 (평균 약 3.8구)
_PITCHES_STRIKEOUT = [3, 4, 4, 5, 5, 5, 6, 6, 7]
_PITCHES_WALK = [4, 5, 5, 6, 6, 7, 8]
_PITCHES_HBP = [1, 2, 3, 4, 5]
_PITCHES_IN_PLAY = [1, 1, 2, 2, 3, 3, 3, 4, 4, 5, 5, 6]


def pitches_thrown(outcome: Outcome, rng: random.Random) -> int:
    """이 타석에서 투수가 던진 공 개수."""
    if outcome == Outcome.STRIKEOUT:
        return rng.choice(_PITCHES_STRIKEOUT)
    if outcome == Outcome.WALK:
        return rng.choice(_PITCHES_WALK)
    if outcome == Outcome.HIT_BY_PITCH:
        return rng.choice(_PITCHES_HBP)
    return rng.choice(_PITCHES_IN_PLAY)


def _mod(diff: float) -> float:
    return math.exp(diff * SENSITIVITY)


def outcome_weights(
    b: Batter, p: Pitcher, fatigue_penalty: float = 0.0, batter_penalty: float = 0.0, seen: int = 0,
    park: Ballpark | None = None,
) -> dict[Outcome, float]:
    """fatigue_penalty: 지친 투수의 구위·제구에서, batter_penalty: 지친 타자의 능력치에서 깎는 점수.
    seen: 이 경기에서 이 타자가 이 투수를 이미 상대한 횟수. park: 경기하는 구장 (장타 비율이 바뀐다)."""
    style = pitch_style(p)
    same = b.side_against(p.throws) == p.throws
    edge = platoon_edge(b, p) - style["same" if same else "opp"]
    contact = b.contact - batter_penalty + edge
    power = b.power - batter_penalty + edge
    eye = b.eye - batter_penalty + edge
    speed = b.speed - batter_penalty
    stuff = p.stuff - fatigue_penalty - familiarity(p, seen)
    control = p.control - fatigue_penalty
    w = {
        Outcome.STRIKEOUT: BASE_RATES[Outcome.STRIKEOUT] * _mod(stuff + style["k"] - contact),
        Outcome.WALK: BASE_RATES[Outcome.WALK] * _mod(eye - control + style["bb"]),
        Outcome.HIT_BY_PITCH: BASE_RATES[Outcome.HIT_BY_PITCH] * _mod((50 - control) / 2),
        Outcome.SINGLE: BASE_RATES[Outcome.SINGLE] * _mod(contact - stuff),
        Outcome.DOUBLE: BASE_RATES[Outcome.DOUBLE] * _mod((power + contact) / 2 - stuff),
        Outcome.TRIPLE: BASE_RATES[Outcome.TRIPLE] * _mod((speed - 50) * 2),
        Outcome.HOME_RUN: BASE_RATES[Outcome.HOME_RUN] * _mod(power - stuff - style["hr"]),
    }
    if park is not None:  # 담장을 넘지 못한 타구는 뜬공 아웃·2루타가 된다 (나머지가 아웃으로 채워진다)
        hr, d2, d3, foul = park.factors(b.side_against(p.throws))
        w[Outcome.HOME_RUN] *= hr
        w[Outcome.DOUBLE] *= d2
        w[Outcome.TRIPLE] *= d3
    else:
        foul = 1.0
    rest = max(0.0, 1.0 - sum(w.values()))
    ground = GROUND_OUT_SHARE + style["gb"]
    w[Outcome.GROUND_OUT] = rest * ground
    w[Outcome.FLY_OUT] = rest * (1 - ground)
    if foul != 1.0:  # 파울 지역이 넓으면 파울 플라이로 잡혀 타석이 끝난다: 아웃이 아닌 결과가 줄고 뜬공 아웃이 는다
        moved = 0.0
        for k in w:
            if k not in (Outcome.GROUND_OUT, Outcome.FLY_OUT):
                moved += w[k] * (1 - foul)
                w[k] *= foul
        w[Outcome.FLY_OUT] = max(0.0, w[Outcome.FLY_OUT] + moved)
    return w


def resolve_at_bat(
    b: Batter, p: Pitcher, rng: random.Random, fatigue_penalty: float = 0.0, batter_penalty: float = 0.0,
    seen: int = 0, park: Ballpark | None = None,
) -> Outcome:
    w = outcome_weights(b, p, fatigue_penalty, batter_penalty, seen, park)
    return rng.choices(list(w.keys()), weights=list(w.values()), k=1)[0]
