"""구단 운영 (돈): 스토브리그의 경제 결정과 저절로 돌아가는 규칙.

오프시즌마다 구단별로 이 순서로 진행한다 (`run_offseason`).
1) 결산: 지난 시즌 장부의 수지를 잔고에 더한다.
2) 증축 완공: 지난해 시작한 관중석 공사가 끝난다.
3) 팬층 변화: 성적(승률·포스트시즌·우승)과 입장권 가격에 따라 시장 크기가 오르내린다.
   지금 팬층은 해마다 조금씩 제자리(0)로 돌아가려 해서, 한두 해 반짝해서는 크게 늘지 않는다.
4) 연봉 정리: 다음 시즌 예상 연봉이 예산보다 많으면 고액 선수를 방출할 수 있다 (빈자리는 드래프트로 채운다).
   안전장치: 연봉 총액 상한을 넘거나 잔고가 바닥(−100억) 아래면 꼭 줄여야 한다.
5) 입장권 가격: 할인·보통·인상.
6) 구장 증축: 잔고로 관중석 3,000석을 늘린다 (한 시즌 공사 뒤 다음 해부터).

결정(4~6)은 `FrontOffice`가 내린다: 컴퓨터 구단은 이 모듈의 자동 규칙, 플레이어 구단은 터미널·GUI에서.
난수를 쓰지 않는다. 금액 단위는 만원.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .finance import BROADCAST, OPERATING, TICKETS, Ledger
from .player import Batter, Pitcher
from .salary import MIN_SALARY, market_value, money, salary
from .team import Team

if TYPE_CHECKING:
    from .season import Season

# 팬층
FAN_PER_PCT = 0.3  # 승률 .600이면 +0.03, .400이면 −0.03
FAN_POSTSEASON = 0.02  # 포스트시즌 진출
FAN_CHAMPION = 0.02  # 우승 (진출 몫에 더해)
FAN_RETURN = 0.1  # 해마다 지금 팬층의 10%만큼 제자리로
FAN_MIN, FAN_MAX = -0.2, 0.4

# 연봉
SALARY_CAP = 1200000  # 구단 연봉 총액 상한 120억
FUNDS_FLOOR = -1000000  # 잔고가 이보다 적으면(−100억) 예산 안으로 연봉을 줄여야 한다
TRIM_MIN_SALARY = 15000  # 1.5억 이상 받는 선수만 연봉 정리 대상
AUTO_SAFE_FUNDS = 300000  # 컴퓨터 구단: 잔고가 30억 넘게 있으면 적자가 예상돼도 정리하지 않는다
AUTO_MAX_CUTS = 3  # 컴퓨터 구단이 스스로 정리하는 최대 인원 (안전장치로 줄일 때는 제한 없음)

# 증축
EXPANSION_SEATS = 3000
EXPANSION_COST = 800000  # 80억
MAX_CAPACITY = 30000
AUTO_EXPAND_RESERVE = 500000  # 컴퓨터 구단: 공사비를 내고도 50억이 남을 때만
AUTO_EXPAND_OCCUPANCY = 0.85  # 컴퓨터 구단: 지난 시즌 점유율이 이 이상일 때만

# 입장권 (컴퓨터 구단)
AUTO_RAISE_OCCUPANCY = 0.92  # 이 이상 차면 인상
AUTO_KEEP_RAISE = 0.8  # 이미 인상했으면 이 이상 차는 동안 그대로
AUTO_DISCOUNT_OCCUPANCY = 0.5  # 이 아래이고 잔고가 있으면 할인


@dataclass
class ClubView:
    """스토브리그에서 구단이 보는 돈 사정."""
    team: Team
    book: Ledger  # 지난 시즌 장부
    funds: int  # 결산 뒤 잔고
    occupancy: float  # 지난 시즌 평균 점유율
    pay: dict[Batter | Pitcher, int]  # 남은 선수의 다음 시즌 예상 연봉
    rookies: int  # 드래프트로 채울 빈자리 (최저 연봉으로 센다)
    level: float  # 리그 1군 평균 기량 (연봉 기준)
    must_cut: int = 0  # 안전장치: 이만큼은 꼭 줄여야 한다
    cut_reason: str = ""
    released: list[Batter | Pitcher] = field(default_factory=list)

    @property
    def payroll(self) -> int:
        """다음 시즌 예상 연봉 총액."""
        return (sum(v for x, v in self.pay.items() if x not in self.released)
                + (self.rookies + len(self.released)) * MIN_SALARY)

    @property
    def budget(self) -> int:
        """다음 시즌 연봉에 쓸 수 있는 돈: 중계권 + 지난 시즌 정규시즌 입장 수입 − 운영비."""
        return BROADCAST + self.book.gate_home + self.book.gate_away - OPERATING

    @property
    def deficit(self) -> int:
        return self.payroll - self.budget

    def candidates(self) -> list[Batter | Pitcher]:
        """연봉 정리 대상 (1.5억 이상), 몸값에 비해 기량이 처지는 선수부터."""
        xs = [x for x, v in self.pay.items() if v >= TRIM_MIN_SALARY and x not in self.released]
        return sorted(xs, key=lambda x: -(self.pay[x] - market_value(x, self.level)))

    def overpaid(self, x: Batter | Pitcher) -> int:
        return round(self.pay[x] - market_value(x, self.level))

    @property
    def can_expand(self) -> bool:
        t = self.team
        return not t.building and t.park.capacity + EXPANSION_SEATS <= MAX_CAPACITY and self.funds >= EXPANSION_COST


# ---------- 자동 규칙 (컴퓨터 구단, FrontOffice의 기본값) ----------

def auto_trim(view: ClubView) -> list[Batter | Pitcher]:
    """예상 적자가 있고 잔고가 넉넉하지 않으면, 몸값보다 기량이 처지는 고액 선수를 3명까지 내보낸다."""
    target = view.deficit if view.funds < AUTO_SAFE_FUNDS else 0
    out: list[Batter | Pitcher] = []
    cut = 0
    for x in view.candidates():
        if cut >= target or len(out) >= AUTO_MAX_CUTS or view.overpaid(x) <= 0:
            break
        out.append(x)
        cut += view.pay[x] - MIN_SALARY
    return out


def auto_ticket(view: ClubView) -> str:
    if view.occupancy >= AUTO_RAISE_OCCUPANCY or (view.team.ticket == "인상" and view.occupancy >= AUTO_KEEP_RAISE):
        return "인상"
    if view.occupancy < AUTO_DISCOUNT_OCCUPANCY and view.funds >= 0:
        return "할인"
    return "보통"


def auto_expand(view: ClubView) -> bool:
    return (view.can_expand and view.funds - EXPANSION_COST >= AUTO_EXPAND_RESERVE
            and view.occupancy >= AUTO_EXPAND_OCCUPANCY)


# ---------- 오프시즌 단계 ----------

def finish_building(team: Team) -> str | None:
    if not team.building:
        return None
    seats = team.building
    team.ballpark = replace(team.park, capacity=team.park.capacity + seats)
    team.building = 0
    return f"관중석 {seats:,}석 증축 완공 — 이제 {team.park.capacity:,}석"


def update_fans(team: Team, season: Season) -> float:
    """팬층 변화 (시즌 성적과 입장권 가격). 바뀐 양을 돌려준다."""
    st = season.standings[team]
    delta = FAN_PER_PCT * ((st.pct if st.games else 0.5) - 0.5) - FAN_RETURN * team.fans
    post = season.postseason
    if post is not None:
        if any(team in (sr.high, sr.low) for sr in post.series):
            delta += FAN_POSTSEASON
        if post.champion is team:
            delta += FAN_CHAMPION
    delta += TICKETS.get(season.tickets.get(team, "보통"), TICKETS["보통"])[2]
    before = team.fans
    team.fans = round(max(FAN_MIN, min(FAN_MAX, team.fans + delta)), 4)
    return team.fans - before


def club_view(team: Team, season: Season, book: Ledger, players: list[Batter | Pitcher], rookies: int,
              pay: dict[Batter | Pitcher, int] | None = None, funds: int | None = None) -> ClubView:
    """스토브리그에서 볼 돈 사정. pay가 없으면 다음 시즌 예상 연봉을 계산한다 (성장·노쇠를 반영한 뒤에 부른다)."""
    gate = season.gates[team]
    occ = gate.avg / season.capacity[team] if gate.games else 0.0
    level = season.talent_level
    pay = pay if pay is not None else {x: salary(x, level) for x in players}
    view = ClubView(team, book, team.funds if funds is None else funds, occ, pay, rookies, level)
    if view.payroll > SALARY_CAP:
        view.must_cut, view.cut_reason = view.payroll - SALARY_CAP, f"연봉 총액 상한 {money(SALARY_CAP)} 초과"
    if view.funds < FUNDS_FLOOR and view.deficit > view.must_cut:
        view.must_cut, view.cut_reason = view.deficit, f"잔고 {money(-view.funds)} 적자 (한도 {money(-FUNDS_FLOOR)})"
    return view


def preview_view(team: Team, season: Season) -> ClubView:
    """오프시즌 전에 미리 보는 돈 사정 (화면의 스토브리그용): 연봉은 이번 시즌 값, 잔고는 결산을 더한 값.
    실제 결정은 오프시즌에서 성장·노쇠를 반영한 예상 연봉으로 다시 따진다."""
    from .finance import ledgers
    book = ledgers(season)[team]
    pay = dict(season.payrolls[team].pay)
    return club_view(team, season, book, list(pay), 0, pay, team.funds + book.profit)


def force_cuts(view: ClubView, chosen: list[Batter | Pitcher]) -> list[Batter | Pitcher]:
    """고른 선수를 내보내고, 안전장치에 걸렸는데 모자라면 정리 대상 순서대로 더 내보낸다."""
    view.released = list(chosen)
    if not view.must_cut:
        return view.released
    for x in view.candidates():
        if view.payroll <= SALARY_CAP and (view.funds >= FUNDS_FLOOR or view.deficit <= 0):
            break
        view.released.append(x)
    return view.released


def start_expansion(team: Team) -> str:
    team.funds -= EXPANSION_COST
    team.building = EXPANSION_SEATS
    return (f"관중석 {EXPANSION_SEATS:,}석 증축 시작 (공사비 {money(EXPANSION_COST)}, 한 시즌 뒤 완공)")
