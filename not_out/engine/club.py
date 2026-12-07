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
7) FA 시장: 10개 구단의 1~6이 끝난 뒤 한 번 열린다 (`engine/offseason.py`의 `_free_agency`).
   계약이 끝난 FA 자격 선수(프로 8년차부터, 그 시즌 1군)와 연봉 정리로 풀린 선수가 나온다.
   구단은 계약금 단계(없음·보통·높음)를 골라 조건을 내고, 선수는 계약금과 구단 매력(출전 기회·시장 크기와 팬층,
   원소속 구단이면 잔류 가산)을 보고 한 곳을 고른다. 연봉은 공식 그대로이고 협상은 없다.
   계약금은 잔고에서 한 번 나가고 연봉 총액에는 세지 않는다. 다른 구단이 데려가면 원소속 구단에 보상금을 준다.

결정(4~7)은 `FrontOffice`가 내린다: 컴퓨터 구단은 이 모듈의 자동 규칙, 플레이어 구단은 터미널·GUI에서.
난수를 쓰지 않는다. 금액 단위는 만원.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .attendance import market
from .finance import BROADCAST, DEFAULT_TICKET, HOME_SHARE, OPERATING, TICKETS, Ledger
from .player import FA_YEARS, Batter, Pitcher, contract_years
from .salary import CUT_LIMIT, MIN_SALARY, UNIT, market_value, money, salary
from .team import Team
from .world import EXPANSION_COST, assist

if TYPE_CHECKING:
    from .season import Season

# 팬층
FAN_PER_PCT = 0.3  # 승률 .600이면 +0.03, .400이면 −0.03
FAN_POSTSEASON = 0.02  # 포스트시즌 진출
FAN_CHAMPION = 0.02  # 우승 (진출 몫에 더해)
FAN_RETURN = 0.1  # 해마다 지금 팬층의 10%만큼 제자리로
FAN_MIN, FAN_MAX = -0.2, 0.4

# 연봉
SALARY_CAP = 800000  # 구단 연봉 총액 상한 80억 (120억에서 낮춤: 큰 시장 구단의 우승 쏠림을 줄인다)
FUNDS_FLOOR = -1000000  # 잔고가 이보다 적으면(−100억) 예산 안으로 연봉을 줄이고 빚을 조금씩 갚아야 한다
REPAY_SHARE = 0.1  # 바닥 아래면 바닥까지 모자란 돈의 이 비율을 해마다 갚는다 (연봉을 그만큼 덜 쓴다)
REPAY_MIN = 30000  # 갚는 돈은 적어도 3억
UNIT_REPAY = 1000  # 1,000만원 단위
TRIM_MIN_SALARY = 15000  # 1.5억 이상 받는 선수만 연봉 정리 대상
AUTO_SAFE_FUNDS = 300000  # 컴퓨터 구단: 잔고가 30억 넘게 있으면 적자가 예상돼도 정리하지 않는다
AUTO_MAX_CUTS = 3  # 컴퓨터 구단이 스스로 정리하는 최대 인원 (안전장치로 줄일 때는 제한 없음)

# 증축 (기본값. 어려움 플레이어 구단은 `engine/world.py`의 ASSISTS)
MAX_CAPACITY = 45000  # 모든 구단 같다
AUTO_EXPAND_RESERVE = 500000  # 컴퓨터 구단: 공사비를 내고도 50억이 남을 때만
AUTO_EXPAND_OCCUPANCY = 0.85  # 컴퓨터 구단: 지난 시즌 점유율이 이 이상일 때만

# 입장권 (컴퓨터 구단)
AUTO_RAISE_OCCUPANCY = 0.92  # 이 이상 차면 인상
AUTO_KEEP_RAISE = 0.8  # 이미 인상했으면 이 이상 차는 동안 그대로
AUTO_DISCOUNT_OCCUPANCY = 0.5  # 이 아래이고 잔고가 있으면 할인

# FA
FA_LEVELS = {"없음": 0.0, "보통": 0.5, "높음": 1.0}  # 계약금 단계: 시장 가치(연봉 1년치)의 이 배율, 잔고에서 한 번
# 다른 구단이 데려가면 원소속 구단에 지난해 연봉의 이 배율을 보상금으로 (연봉 정리로 풀린 선수는 없음).
# 보상금 때문에 아무 구단도 조건을 내지 않은 선수는 보상금 없이 한 번 더 묻는다
COMPENSATION = 1.5
# 선수가 보는 구단 매력 (계약금 높음이 +1.0)
PLAY_WEIGHT = 0.6  # 그 자리 주전이 보이면 +0.6, 주전 경쟁·백업이면 +0.3
MARKET_WEIGHT = 0.5  # 시장 크기(팬층 포함)가 평균(0.6)보다 0.1 크면 +0.05
STAY_WEIGHT = 0.25  # 원소속 구단 잔류 가산
PITCHER_SLOTS = {"SP": 5, "RP": 4}  # 출전 기회를 볼 때의 주전 자리 수 (타자는 그 포지션의 선발 자리 수)
BACKUP_SLOTS = {"B": 1, "SP": 2, "RP": 4}  # 그 뒤로 주전 경쟁·백업으로 보는 자리 수
# 컴퓨터 구단
AUTO_FA_RESERVE = 300000  # 계약금·보상금을 내고도 잔고가 30억 남아야 돈을 쓴다
AUTO_FA_DRAW = 3  # 쓸 수 있는 돈을 넘는 연봉은 (남는 잔고의 1/3)까지만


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
    # 계약이 끝나 FA 시장에 나갈 선수. 연봉 정리 때는 남는다고 보고 세지만(정리 대상은 아니다), 시장이 열리면 뺀다
    leaving: list[Batter | Pitcher] = field(default_factory=list)
    foreign: int = 0  # 다음 시즌 외국인 선수 연봉 (예상, pay에는 없다. 총액 상한에 넣지 않고 쓸 수 있는 돈에서 먼저 뺀다)
    allowed: int = 0  # FA 시장에서 감당할 적자: 연봉 정리 뒤 FA가 모두 남는다고 본 예상 적자 (없으면 0)
    crowds: list[int] = field(default_factory=list)  # 지난 시즌 홈 경기별 관중 (입장권 가격을 바꾸면 얼마나 달라질지 어림할 때)
    seats: int = 0  # 지난 시즌 관중석
    ticket: str = DEFAULT_TICKET  # 지난 시즌 입장권 가격

    @property
    def full(self) -> float:
        """지난 시즌 홈 경기 중 매진 비율."""
        return sum(n >= self.seats for n in self.crowds) / len(self.crowds) if self.crowds else 0.0

    @property
    def payroll(self) -> int:
        """다음 시즌 예상 연봉 총액."""
        return (sum(v for x, v in self.pay.items() if x not in self.released)
                + (self.rookies + len(self.released)) * MIN_SALARY)

    @property
    def budget(self) -> int:
        """다음 시즌 국내 선수 연봉에 쓸 수 있는 돈: 중계권 + 지난 시즌 정규시즌 입장 수입 − 운영비 − 외국인 선수 연봉."""
        return BROADCAST + self.book.gate_home + self.book.gate_away - OPERATING - self.foreign

    @property
    def repay(self) -> int:
        """바닥 아래면 다음 시즌에 갚을 돈 (바닥까지 모자란 돈의 1/10, 적어도 3억). 바닥 위면 0."""
        return repayment(self.funds)

    @property
    def limit(self) -> int:
        """바닥 아래일 때 다음 시즌 연봉의 한도: 쓸 수 있는 돈 − 갚을 돈."""
        return self.budget - self.repay

    @property
    def deficit(self) -> int:
        return self.payroll - self.budget

    def candidates(self, least: int = TRIM_MIN_SALARY) -> list[Batter | Pitcher]:
        """연봉 정리 대상 (예상 연봉 least 이상, 보통 1.5억), 몸값에 비해 기량이 처지는 선수부터."""
        xs = [x for x, v in self.pay.items()
              if v >= least and x not in self.released and x not in self.leaving]
        return sorted(xs, key=lambda x: -(self.pay[x] - market_value(x, self.level)))

    def overpaid(self, x: Batter | Pitcher) -> int:
        return round(self.pay[x] - market_value(x, self.level))

    @property
    def expand_seats(self) -> int:
        return assist(self.team).seats

    @property
    def expand_cost(self) -> int:
        return assist(self.team).cost

    @property
    def can_expand(self) -> bool:
        t = self.team
        return (not t.building and t.park.capacity + self.expand_seats <= MAX_CAPACITY
                and self.funds - self.expand_cost >= assist(t).floor)


SOLD_OUT_DEMAND = 1.1  # 매진된 경기는 관중석의 이 배율만큼 오려 했다고 본다 (어림)


def ticket_income(view: ClubView, name: str) -> int:
    """입장권 가격을 name으로 하면 지난 시즌과 같은 관중 흐름에서 홈 입장 수입이 얼마나 달라지나 (어림, 만원).
    지난 시즌 가격 그대로면 0. 경기마다 관중석을 넘는 몫은 버린다. 팬층 변화(다음 해부터)는 넣지 않는다."""
    p0, m0, _ = TICKETS.get(view.ticket, TICKETS[DEFAULT_TICKET])
    p1, m1, _ = TICKETS.get(name, TICKETS[DEFAULT_TICKET])
    if not view.crowds or not view.seats or (p0, m0) == (p1, m1):
        return 0
    before = after = 0.0
    for n in view.crowds:
        want = (view.seats * SOLD_OUT_DEMAND if n >= view.seats else n) * m1 / m0
        before += n * p0
        after += min(view.seats, want) * p1
    return round(view.book.gate_home * (after / before - 1)) if before else 0


def expand_income(view: ClubView) -> int:
    """증축한 관중석이 지난 시즌 점유율만큼 차면 한 해에 늘어나는 홈 입장 수입 (어림, 만원)."""
    seats = view.team.park.capacity
    return round(view.book.gate_home * view.expand_seats / seats) if seats else 0


# ---------- 자동 규칙 (컴퓨터 구단, FrontOffice의 기본값) ----------

def saving(view: ClubView) -> int:
    """난이도 도움을 받는 구단이 관중석을 더 늘릴 수 있는데 돈만 모자라면, 증축 자금으로 해마다 더 남길 돈. 아니면 0.
    자동 판단은 늘어난 입장 수입을 연봉에 다 써서 잔고가 공사비만큼 다시 오르지 못하기 때문이다."""
    t, a = view.team, assist(view.team)
    if (a.save and not t.building and t.park.capacity + a.seats <= MAX_CAPACITY
            and view.funds - a.cost < a.floor):
        return a.save
    return 0


def auto_trim(view: ClubView) -> list[Batter | Pitcher]:
    """예상 적자가 있고 잔고가 넉넉하지 않으면, 몸값보다 기량이 처지는 고액 선수를 3명까지 내보낸다.
    잔고가 0 아래(빚)이면 몸값만큼 하는 FA 자격 선수도 내보낸다 (FA 전 유망주는 남긴다).
    증축 자금을 모으는 구단(`saving`)은 적자에 그 돈을 더한 만큼까지."""
    target = (view.deficit if view.funds < AUTO_SAFE_FUNDS else 0) + saving(view)
    out: list[Batter | Pitcher] = []
    cut = 0
    for x in view.candidates():
        if cut >= target or len(out) >= AUTO_MAX_CUTS:
            break
        if view.overpaid(x) <= 0 and (view.funds >= 0 or x.pro_years < FA_YEARS):
            continue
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
    a = assist(view.team)
    if a.save:  # 증축 자금을 모으는 구단(어려움 도움): 지을 수 있으면 짓는다 (관중석만큼 관중이 늘어 본전을 찾는다)
        return view.can_expand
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
    help_ = assist(team)
    team.boost = max(0, team.boost - 1)  # 이번 시즌 몫을 썼다
    if help_.boost_years and post is not None and any(team in (sr.high, sr.low) for sr in post.series):
        team.boost = help_.boost_years
    before = team.fans
    team.fans = round(max(FAN_MIN, min(FAN_MAX, team.fans + delta)), 4)
    return team.fans - before


def boost_left(team: Team, season: Season) -> int:
    """오프시즌 뒤 다음 시즌부터 관중 증가(난이도 도움)가 남는 시즌 수. update_fans 전에 미리 볼 때."""
    a = assist(team)
    post = season.postseason
    if a.boost_years and post is not None and any(team in (sr.high, sr.low) for sr in post.series):
        return a.boost_years
    return max(0, team.boost - 1)


def boost_note(team: Team, season: Season) -> str:
    """스토브리그 화면에 보일 관중 증가 안내 (없으면 빈 글자)."""
    left = boost_left(team, season)
    if not left:
        return ""
    return f"포스트시즌 진출 효과: 앞으로 {left}시즌 관중 증가 (시장 크기 +{assist(team).boost:g})"


def club_view(team: Team, season: Season, book: Ledger, players: list[Batter | Pitcher], rookies: int,
              pay: dict[Batter | Pitcher, int] | None = None, funds: int | None = None,
              leaving: list[Batter | Pitcher] | None = None, foreign: int = 0) -> ClubView:
    """스토브리그에서 볼 돈 사정. pay가 없으면 다음 시즌 예상 연봉을 계산한다 (성장·노쇠를 반영한 뒤에 부른다).
    leaving: 계약이 끝나 FA 시장에 나갈 선수 (players에 들어 있어야 한다). players에 외국인 선수는 넣지 않고,
    그 연봉(예상)은 foreign으로 준다."""
    gate = season.gates[team]
    occ = gate.avg / season.capacity[team] if gate.games else 0.0
    level = season.talent_level
    pay = pay if pay is not None else {x: salary(x, level) for x in players}
    view = ClubView(team, book, team.funds if funds is None else funds, occ, pay, rookies, level,
                    leaving=list(leaving or []), foreign=foreign,
                    crowds=[n for g, n in season.crowd_of.items() if g.home is team],
                    seats=season.capacity[team], ticket=season.tickets.get(team, DEFAULT_TICKET))
    if view.payroll > SALARY_CAP:
        view.must_cut, view.cut_reason = view.payroll - SALARY_CAP, f"연봉 총액 상한 {money(SALARY_CAP)} 초과"
    if view.funds < FUNDS_FLOOR and view.payroll - view.limit > view.must_cut:
        view.must_cut = view.payroll - view.limit
        view.cut_reason = f"잔고 {money(-view.funds)} 적자 (한도 {money(-FUNDS_FLOOR)}, 해마다 {money(view.repay)}씩 갚기)"
    return view


PROJECT_MIN_GAMES = 5  # 홈·원정을 각각 이만큼 치른 뒤부터 지금까지의 경기당 입장 수입으로 한 시즌을 어림한다


def _full_season_book(team: Team, season: Season, book: Ledger, foreign: int) -> Ledger:
    """정규시즌 도중의 장부(지금까지 치른 경기까지)를 한 시즌치로 어림한다. 시즌 중 트레이드와 팀 분석이
    지금까지 번 입장 수입만으로 "다음 시즌 적자"를 보지 않게 한다. 아직 경기를 거의 안 했으면 수지 0으로 본다."""
    half = season.games_per_team / 2
    home = season.gates[team].games
    away = sum(1 for g in season.crowd_of if g.away is team)
    if home >= PROJECT_MIN_GAMES and away >= PROJECT_MIN_GAMES:
        return replace(book, gate_home=round(book.gate_home * max(1.0, half / home)),
                       gate_away=round(book.gate_away * max(1.0, half / away)))
    even = max(0, book.payroll + book.operating - book.broadcast)  # 수지가 0이 되는 입장 수입
    return replace(book, gate_home=round(even * HOME_SHARE), gate_away=even - round(even * HOME_SHARE))


def preview_view(team: Team, season: Season) -> ClubView:
    """오프시즌 전에 미리 보는 돈 사정 (화면의 스토브리그용): 연봉은 이번 시즌 값, 잔고는 결산을 더한 값.
    실제 결정은 오프시즌에서 성장·노쇠를 반영한 예상 연봉으로 다시 따진다."""
    from .finance import ledgers
    book = ledgers(season)[team]
    pr = season.payrolls[team]
    if not season.is_over:
        book = _full_season_book(team, season, book, pr.foreign)
    pay = {x: v for x, v in pr.pay.items() if not x.foreign}
    leaving = [x for x in fa_preview([team], season) if x.player in pr.first]  # 계약이 끝나 FA 시장에 나갈 1군 선수
    return club_view(team, season, book, list(pay), 0, pay, team.funds + book.profit, [f.player for f in leaving],
                     pr.foreign)


def force_cuts(view: ClubView, chosen: list[Batter | Pitcher]) -> list[Batter | Pitcher]:
    """고른 선수를 내보내고, 안전장치에 걸렸는데 모자라면 정리 대상 순서대로 더 내보낸다.
    잔고가 바닥 아래면 1.5억 아래 선수도 대상이다 (최저 연봉보다 많이 받는 FA 자격 선수).
    FA 자격 전 선수(연봉이 시장 가치보다 싼 유망주)는 안전장치로 내보내지 않는다 (플레이어가 고르면 나간다).
    유망주를 다 내보내면 성적·관중이 함께 무너져 더 깊이 빠지기 때문이다."""
    view.released = list(chosen)
    if not view.must_cut:
        return view.released
    least = TRIM_MIN_SALARY if view.funds >= FUNDS_FLOOR else MIN_SALARY + 1
    for x in view.candidates(least):
        if view.payroll <= SALARY_CAP and (view.funds >= FUNDS_FLOOR or view.payroll <= view.limit):
            break
        if x.pro_years >= FA_YEARS:
            view.released.append(x)
    return view.released


def repayment(funds: int) -> int:
    """잔고가 바닥 아래면 해마다 갚을 돈, 아니면 0."""
    if funds >= FUNDS_FLOOR:
        return 0
    return max(REPAY_MIN, round((FUNDS_FLOOR - funds) * REPAY_SHARE / UNIT_REPAY) * UNIT_REPAY)


def open_market(view: ClubView) -> None:
    """FA 시장이 열릴 때: 감당할 적자를 적어 두고, 시장에 나간 선수를 연봉에서 빼 빈자리(최저 연봉)로 센다."""
    view.allowed = max(0, view.deficit)
    for x in view.leaving:
        view.pay.pop(x, None)
        view.rookies += 1
    view.funds = view.team.funds  # 증축 공사비를 뺀 지금 잔고


def start_expansion(team: Team) -> str:
    a = assist(team)
    team.funds -= a.cost
    team.building = a.seats
    return f"관중석 {a.seats:,}석 증축 시작 (공사비 {money(a.cost)}, 한 시즌 뒤 완공)"


# ---------- FA ----------

def _round(won: float) -> int:
    return round(won / UNIT) * UNIT


@dataclass(eq=False)
class FreeAgent:
    """FA 시장에 나온 선수."""
    player: Batter | Pitcher
    origin: Team  # 원소속 구단
    salary: int  # 다음 시즌 연봉 (공식, 어느 구단에 가도 같다)
    value: int  # 시장 가치 (계약금의 기준)
    released: bool = False  # 연봉 정리로 풀린 선수: 보상금이 없고 원소속 구단은 다시 데려가지 않는다
    waived: bool = False  # 첫 번째로 물었을 때 조건이 없어 보상금 없이 다시 묻는 중
    paid: int | None = None  # 미리 보기(`fa_preview`)만: 이번 시즌 연봉. 시장이 열릴 때 지난해 연봉이 이 값이 된다

    @property
    def years(self) -> int:
        return contract_years(self.player.age)

    @property
    def key(self) -> tuple[str, str]:
        x = self.player
        return ("B", x.position) if isinstance(x, Batter) else ("P", "SP" if x.is_starter else "RP")

    def bonus(self, level: str) -> int:
        return _round(self.value * FA_LEVELS[level])

    @property
    def last_salary(self) -> int:
        """보상금의 기준인 지난해 연봉 (미리 보기면 이번 시즌 연봉)."""
        return self.player.last_salary if self.paid is None else self.paid

    @property
    def has_compensation(self) -> bool:
        return not self.released and not self.waived and self.last_salary > 0

    def compensation(self, team: Team) -> int:
        if not self.has_compensation or team is self.origin:
            return 0
        return _round(COMPENSATION * self.last_salary)


def free_agent(x: Batter | Pitcher, origin: Team, level: float, released: bool = False) -> FreeAgent:
    return FreeAgent(x, origin, salary(x, level), _round(market_value(x, level)), released)


def fa_due(x: Batter | Pitcher) -> bool:
    """오프시즌 전에 보면 이번 오프시즌에 계약이 끝나 FA가 되는 선수인지 (연차·계약 연수를 넘기기 전 값으로 본다)."""
    return not x.foreign and x.pro_years + 1 >= FA_YEARS and x.contract <= 1


def fa_preview(teams: list[Team], season: Season) -> list[FreeAgent]:
    """오프시즌 전에 미리 보는 FA (화면의 스토브리그용): 이번 시즌 1군 선수 중 이번 오프시즌에 계약이 끝나는 FA 자격 선수.
    연봉은 지금 기량으로 어림한 값이다. 실제 시장은 성장·노쇠·은퇴와 연봉 정리 뒤에 열린다."""
    level = season.talent_level
    out = []
    for t in teams:
        for x in t.batters + t.all_pitchers:
            if fa_due(x):
                now = season.payrolls[t].pay.get(x, 0) if t in season.payrolls else 0
                value = _round(market_value(x, level))
                out.append(FreeAgent(x, t, max(value, _round(CUT_LIMIT * now)), value, paid=now))
    return sorted(out, key=lambda f: -f.value)


def chance(team: Team, fa: FreeAgent | Batter | Pitcher) -> float:
    """출전 기회: 그 자리에서 이 선수보다 나은 동료가 주전 자리 수보다 적으면 1(주전),
    백업 자리까지 안이면 0.5(주전 경쟁·백업), 그보다 많으면 0. FA가 아닌 선수(트레이드)도 받는다."""
    x = fa.player if isinstance(fa, FreeAgent) else fa
    if isinstance(x, Batter):
        mates = [b for b in team.org_batters if b.position == x.position and b is not x]
        slots, backup = team.slot_positions.count(x.position) or 1, BACKUP_SLOTS["B"]
    else:
        role = "SP" if x.is_starter else "RP"
        mates = [p for p in team.org_pitchers if p.is_starter == x.is_starter and p is not x]
        slots, backup = PITCHER_SLOTS[role], BACKUP_SLOTS[role]
    better = sum(1 for y in mates if y.overall > x.overall)
    return 1.0 if better < slots else 0.5 if better < slots + backup else 0.0


def attraction(team: Team, fa: FreeAgent, play: float) -> float:
    """계약금을 빼고 선수가 보는 구단 매력: 출전 기회 + 시장 크기와 팬층 + 원소속 구단 잔류 가산."""
    return PLAY_WEIGHT * play + MARKET_WEIGHT * (market(team) - 0.6) + (STAY_WEIGHT if team is fa.origin else 0.0)


@dataclass
class FaLook:
    """한 구단이 FA 한 명을 데려온다면 (엔진이 계산해 `FrontOffice.offer_fa`에 넘긴다)."""
    team: Team
    fa: FreeAgent
    view: ClubView  # 우리 구단 돈 사정 (잔고는 시장에서 쓴 돈을 뺀 지금 값)
    payroll: int  # 데려오면 다음 시즌 예상 연봉 총액
    drop: Batter | Pitcher | None  # 자리를 비우려 내보낼 같은 자리의 가장 약한 선수 (빈자리가 있으면 None)
    play: float  # 출전 기회 (0, 0.5, 1)
    attract: float  # 계약금을 뺀 우리 구단 매력

    @property
    def compensation(self) -> int:
        return self.fa.compensation(self.team)

    def cost(self, level: str) -> int:
        """잔고에서 바로 나가는 돈: 계약금 + 보상금."""
        return self.fa.bonus(level) + self.compensation

    def affordable(self, level: str) -> bool:
        """잔고에서 나갈 돈이 없거나, 내고도 잔고가 바닥(−100억) 위면."""
        cost = self.cost(level)
        return cost == 0 or self.view.funds - cost >= FUNDS_FLOOR

    def score(self, level: str) -> float:
        """이 조건을 받은 선수가 보는 점수."""
        return self.attract + FA_LEVELS[level]


@dataclass
class FaMove:
    """FA 한 명의 결과."""
    player: Batter | Pitcher
    origin: Team
    team: Team | None  # 계약한 구단 (없으면 미계약으로 리그를 떠남)
    level: str = ""
    bonus: int = 0
    compensation: int = 0
    salary: int = 0
    years: int = 0
    released: bool = False
    offers: int = 0  # 조건을 낸 구단 수

    @property
    def moved(self) -> bool:
        return self.team is not None and self.team is not self.origin

    def text(self) -> str:
        x = self.player
        kind = x.position if isinstance(x, Batter) else x.role
        who = f"{x.name}({kind} {x.age}세 기량 {x.overall:.0f}, {self.origin.short}{' 방출' if self.released else ''})"
        if self.team is None:
            return f"{who} 미계약 — 리그를 떠남 (조건 {self.offers}곳)"
        deal = f"{self.years}년, 연봉 {money(self.salary)}, 계약금 {self.level}" + (f" {money(self.bonus)}" if self.bonus else "")
        if not self.moved:
            return f"{who} 잔류 — {deal} (조건 {self.offers}곳)"
        comp = f", 보상금 {money(self.compensation)}" if self.compensation else ""
        return f"{who} → {self.team.short} — {deal}{comp} (조건 {self.offers}곳)"


def auto_offer(look: FaLook) -> str | None:
    """컴퓨터 구단: 주전으로 쓸 선수(원소속 구단은 주전 경쟁까지)이면, 잔고가 넉넉한 만큼 높은 계약금을 낸다.
    쓸 수 있는 돈을 넘는 연봉은 연봉 정리 때 받아들인 적자(FA가 모두 남는다고 본 값)나
    남는 잔고의 1/3 가운데 큰 쪽까지만 감당한다. 증축 자금을 모으는 구단(`saving`)은 계약금 없이 쓸 수 있는 돈 안에서만."""
    if look.play < (0.5 if look.team is look.fa.origin else 1.0):
        return None
    if saving(look.view) and (look.cost("보통") > 0 or look.payroll > look.view.budget):
        # 증축 자금을 모으는 동안은 계약금 없이, 쓸 수 있는 돈 안에서만
        if look.payroll > look.view.budget or _offer_level(look) is None:
            return None
        return "없음"
    return _offer_level(look)


def _offer_level(look: FaLook) -> str | None:
    over = look.payroll - look.view.budget - look.view.allowed
    for level in reversed(list(FA_LEVELS)):
        cost = look.cost(level)
        left = look.view.funds - cost
        if cost and left < AUTO_FA_RESERVE:
            continue
        if over > 0 and over + look.view.allowed > max(0, left) / AUTO_FA_DRAW:
            continue
        return level
    return None


def pick_offer(looks: list[tuple[FaLook, str]]) -> tuple[FaLook, str] | None:
    """선수가 고르는 조건: 점수가 가장 높은 곳. 같으면 원소속 구단, 그다음은 먼저 낸 구단 (지명 순서)."""
    best = None
    for look, level in looks:
        key = (look.score(level), look.team is look.fa.origin)
        if best is None or key > best[0]:
            best = (key, look, level)
    return None if best is None else (best[1], best[2])
