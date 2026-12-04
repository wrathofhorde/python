"""구단 장부: 한 시즌의 수입과 지출 (모기업 지원금 없음, 수입 안에서 운영).

수입
- 중계권료: 시즌 시작 때 전 구단에 같은 금액
- 입장 수입: 정규시즌 1군 경기의 관중 × 객단가(구단 몫). 홈 팀이 72%, 원정 팀이 28%를 가져간다
  (KBO가 오래 쓴 홈·원정 배분 방식). 그래서 관중이 적은 구단도 원정 경기에서 조금 번다.
  포스트시즌·2군·올스타전 입장 수입은 넣지 않는다.
지출
- 선수 연봉: 시즌 시작 때 구단 소속 전원(1군 + 2군)의 연봉 합 (`Season.payrolls`)
- 운영비: 코칭스태프·2군 운영·구장 관리·원정 비용을 합친 고정 금액

지금은 표시만 한다: 수지는 구단 잔고(`Team.funds`)에 쌓지만 경기 결과·결정에는 쓰지 않는다.
금액 단위는 만원.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .fmt import ljust, width
from .salary import money
from .team import Team

if TYPE_CHECKING:
    from .season import Season

BROADCAST = 500000  # 중계권료 50억 (구단마다 같은 금액)
TICKET = 0.8  # 관중 1명당 구단 몫 객단가 8,000원 (표값에서 판매 수수료·구장 사용료 등을 뺀 몫)
HOME_SHARE = 0.72  # 입장 수입 중 홈 팀 몫. 나머지는 원정 팀
OPERATING = 600000  # 운영비 60억


@dataclass
class Ledger:
    team: Team
    broadcast: int
    gate_home: int  # 홈 경기 입장 수입 중 우리 몫
    gate_away: int  # 원정 경기 입장 수입 중 우리 몫
    payroll: int
    operating: int

    @property
    def gate(self) -> int:
        return self.gate_home + self.gate_away

    @property
    def income(self) -> int:
        return self.broadcast + self.gate

    @property
    def spending(self) -> int:
        return self.payroll + self.operating

    @property
    def profit(self) -> int:
        return self.income - self.spending


def ledgers(season: Season) -> dict[Team, Ledger]:
    """이 시즌의 구단별 장부 (지금까지 치른 경기까지)."""
    home = {t: 0 for t in season.teams}
    away = {t: 0 for t in season.teams}
    for g, n in season.crowd_of.items():
        home[g.home] += n
        away[g.away] += n
    return {t: Ledger(t, BROADCAST, round(home[t] * TICKET * HOME_SHARE), round(away[t] * TICKET * (1 - HOME_SHARE)),
                      season.payrolls[t].total, OPERATING) for t in season.teams}


def signed(won: int) -> str:
    return ("+" if won > 0 else "−" if won < 0 else "") + money(abs(won))


def format_ledgers(season: Season) -> str:
    """구단별 수입·지출·수지 (수지 많은 순)."""
    books = ledgers(season)
    w = max(width(t.name) for t in season.teams) + 2
    rows = [ljust("구단", w) + " 중계권    입장    수입    연봉  운영비    지출      수지  (입장: 홈 + 원정)"]
    for t in sorted(season.teams, key=lambda t: -books[t].profit):
        b = books[t]
        rows.append(f"{ljust(t.name, w)}{money(b.broadcast):>6}{money(b.gate):>7}{money(b.income):>7}"
                    f"{money(b.payroll):>7}{money(b.operating):>7}{money(b.spending):>7}{signed(b.profit):>9}"
                    f"  ({money(b.gate_home)} + {money(b.gate_away)})")
    n = len(books)
    rows.append(f"  구단 평균 수입 {money(round(sum(b.income for b in books.values()) / n))},"
                f" 지출 {money(round(sum(b.spending for b in books.values()) / n))},"
                f" 흑자 {sum(b.profit > 0 for b in books.values())}개 구단"
                f" (중계권 {money(BROADCAST)}, 객단가 {TICKET * 10000:,.0f}원, 홈 {HOME_SHARE:.0%}·원정 {1 - HOME_SHARE:.0%},"
                f" 운영비 {money(OPERATING)})")
    return "\n".join(rows)
