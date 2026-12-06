"""연봉: 기량·포지션(역할)·지난 시즌 성적·연차로 정해지는 숫자 하나 (협상 없음).

1) 기량 가치 = 최저 연봉 × e^(K × (기량 + 포지션 가산 − 기준)) × 역할 배율.
   기준은 그해 리그 1군 평균 기량보다 10 낮은 값이다: 리그 평균 선수는 약 1.6억, 평균보다 10 높으면 약 8억.
   리그 전체 기량이 해마다 오르내려도 연봉 수준은 흔들리지 않게 평균과 견준 값으로 매긴다.
   기량은 타격(투수는 구위·제구)만 보므로, 수비 부담이 큰 포지션(포수·유격수 등)에 기량 점수를 더해 준다.
2) 성적 가치 = 최저 연봉 + 지난 시즌 1군 WAR × WAR 1승 값. 리그에서 한 시즌을 보낸 선수만 있다.
3) 시장 가치 = 기량 가치와 성적 가치의 평균 (성적이 없으면 기량 가치만).
4) FA 자격(프로 8년)을 얻기 전에는 시장 가치를 다 받지 못한다: 최저 연봉 위로 얹는 몫이 연차에 비례해
   신인 0%에서 7년차 52%까지 오른다. 8년차부터는 시장 가치를 그대로 받는다.
5) 삭감 한도: 지난해 연봉의 70% 아래로는 깎지 않는다. 기량이 떨어지는 베테랑도 몇 해에 걸쳐 천천히 내려간다.
단위는 만원이고 100만원 단위로 반올림한다.

지금은 표시만 한다: 시즌을 시작할 때 구단별로 한 번 계산해 두고(`Season.payrolls`), 경기 결과·난수에는 영향이 없다.
지난해 연봉과 WAR은 오프시즌에 선수에 적어 둔다 (`last_salary`, `last_war`).
(구단 총액 상한·연봉 정리·FA 계약의 기준이다. FA 자격(`FA_YEARS`)은 `engine/player.py`에 있다.)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .player import FA_YEARS, Batter, Pitcher
from .team import Team

MIN_SALARY = 3000  # 최저 연봉 (만원)
LEVEL_GAP = 10  # 리그 1군 평균 기량보다 이만큼 낮은 선수까지는 시장 가치도 최저 연봉
DEFAULT_LEVEL = 50.0  # 리그 평균을 모를 때 쓰는 값
GROWTH = 0.165  # 기량 1마다 시장 가치 약 18% 증가
ROLE_FACTOR = {"RP": 0.6, "CL": 0.7}  # 불펜은 같은 기량이라도 덜 받는다. 선발·타자는 1.0
# 포지션 가산 (기량 점수). 기량은 타격만 보므로 수비 부담이 큰 자리에 더해 준다
POSITION_BONUS = {"C": 6, "SS": 5, "2B": 3, "CF": 3, "3B": 1, "LF": 0, "RF": 0, "1B": -1, "DH": -3}
WAR_PRICE = 17000  # 지난 시즌 WAR 1승의 값 (만원). 1군 선수 전체로 보면 기량 가치와 합이 비슷해지는 값
PERFORMANCE_WEIGHT = 0.5  # 시장 가치에서 성적 가치의 비중
CUT_LIMIT = 0.7  # 지난해 연봉의 이 비율 아래로는 깎지 않는다
PRE_FA_SHARE = 0.6  # FA 전에는 (시장 가치 − 최저)의 이 비율 × 연차/FA_YEARS만 얹는다
UNIT = 100  # 반올림 단위 (만원)
# 외국인 선수: 1년 계약이라 해마다 시장 가치(성적 포함)를 받되 상한이 있다. 삭감 한도·FA 전 비율은 없다.
# 구단 연봉 총액 상한(`engine/club.py`)에는 넣지 않는다 (KBO처럼 따로)
FOREIGN_NEW_PAY = 40000  # 처음 계약하는 외국인 선수의 연봉 상한 4억
FOREIGN_MAX_PAY = 100000  # 재계약한 외국인 선수의 연봉 상한 10억


def league_level(teams: list[Team]) -> float:
    """리그 1군 선수의 평균 기량."""
    xs = [x.overall for t in teams for x in t.batters + t.all_pitchers]
    return sum(xs) / len(xs) if xs else DEFAULT_LEVEL


def ability_value(x: Batter | Pitcher, level: float = DEFAULT_LEVEL) -> float:
    """기량 가치 (만원, 반올림 전). level: 리그 1군 평균 기량."""
    return ability_at(x, x.overall, level)


def ability_at(x: Batter | Pitcher, overall: float, level: float = DEFAULT_LEVEL) -> float:
    """이 선수의 기량이 overall일 때의 기량 가치 (트레이드에서 앞으로의 기량을 값으로 볼 때)."""
    if isinstance(x, Pitcher):
        rating, factor = overall, ROLE_FACTOR.get(x.role, 1.0)
    else:
        rating, factor = overall + POSITION_BONUS.get(x.position, 0), 1.0
    return max(float(MIN_SALARY), MIN_SALARY * math.exp(GROWTH * (rating - level + LEVEL_GAP)) * factor)


def performance_value(x: Batter | Pitcher) -> float | None:
    """지난 시즌 1군 성적 가치 (만원). 리그에서 시즌을 보낸 적이 없으면 None."""
    if not x.last_salary:
        return None
    return MIN_SALARY + WAR_PRICE * max(0.0, x.last_war)


def market_value(x: Batter | Pitcher, level: float = DEFAULT_LEVEL) -> float:
    """FA 시장에서 받을 만한 연봉 (만원, 반올림 전)."""
    a, p = ability_value(x, level), performance_value(x)
    return a if p is None else (1 - PERFORMANCE_WEIGHT) * a + PERFORMANCE_WEIGHT * p


def salary(x: Batter | Pitcher, level: float = DEFAULT_LEVEL) -> int:
    """이번 시즌 연봉 (만원)."""
    m = market_value(x, level)
    if x.foreign:
        cap = FOREIGN_MAX_PAY if x.last_salary else FOREIGN_NEW_PAY
        return round(min(cap, m) / UNIT) * UNIT
    share = 1.0 if x.pro_years >= FA_YEARS else PRE_FA_SHARE * x.pro_years / FA_YEARS
    pay = max(MIN_SALARY + share * (m - MIN_SALARY), CUT_LIMIT * x.last_salary)
    return round(pay / UNIT) * UNIT


@dataclass
class Payroll:
    """한 구단의 연봉 (시즌 시작 때 명단 기준)."""
    pay: dict[Batter | Pitcher, int]  # 구단 소속 선수 전원 (1군 + 2군)
    first: set[Batter | Pitcher]  # 시즌 시작 때 1군 등록 선수
    adjust: int = 0  # 시즌 중 트레이드로 보낸 선수의 이미 치른 몫(+)과 받은 선수의 남이 치른 몫(−) (`engine/trade.py`)

    @property
    def total(self) -> int:
        return sum(self.pay.values()) + self.adjust

    @property
    def foreign(self) -> int:
        """외국인 선수 연봉 합 (총액 상한에 넣지 않는다)."""
        return sum(v for x, v in self.pay.items() if x.foreign)

    @property
    def first_total(self) -> int:
        return sum(v for x, v in self.pay.items() if x in self.first)

    def top(self, n: int = 1) -> list[tuple[Batter | Pitcher, int]]:
        return sorted(self.pay.items(), key=lambda kv: -kv[1])[:n]


def payroll(team: Team, level: float = DEFAULT_LEVEL) -> Payroll:
    return Payroll({x: salary(x, level) for x in team.org_batters + team.org_pitchers},
                   set(team.batters + team.all_pitchers))


def money(won: int) -> str:
    """만원 단위 금액을 읽기 좋게: 3000 → "3,000만", 158000 → "15.8억"."""
    return f"{won:,}만" if won < 10000 else f"{won / 10000:.1f}억"
