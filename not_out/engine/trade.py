"""트레이드: 오프시즌 FA 시장 뒤, 감독·스카우트 평가와 드래프트 전에 한 번 열린다.

한 건은 선수 1:1 + 현금이다. 연봉은 공식 그대로 따라가고(협상 없음), 남은 계약(FA 계약 연수)도 그대로다.
현금은 구단 잔고에서 잔고로 옮긴다 (모기업 지원금 없음). 연봉 총액 상한 80억 안에서만.

구단이 보는 선수 가치 = 앞으로 몇 시즌(최대 3, 이 구단이 데리고 있을 수 있는 동안)의
    기량 가치 × 출전 기회 배율 − 연봉 × 돈 사정 배율 의 합.
- 앞으로의 기량: 나이·잠재력으로 어림한다 (성장은 오프시즌 성장의 평균 폭, 30세부터 노쇠).
- 데리고 있을 수 있는 동안: FA 자격 선수는 남은 계약, 그 전 선수는 FA 자격까지 남은 해 (곧 FA면 값이 작다).
- 출전 기회 배율: 그 구단에서 주전 1.0, 주전 경쟁·백업 0.6, 그 밖 0.3 (`engine/club.py`의 chance와 같은 기준).
- 돈 사정 배율: 잔고가 넉넉한(60억 이상) 구단 0.7, 보통 1.0, 잔고가 0 아래이고 적자가 예상되는 구단 1.4.
  그래서 가난한 구단은 비싼 베테랑을 싸고 젊은 선수와 현금으로 바꾸려 하고, 넉넉한 구단은 그 반대를 산다.
  현금도 같은 배율로 본다 (가난한 구단에 1억은 넉넉한 구단의 1억보다 값지다).
한 건을 받아들이는 기준: 받는 가치 − 주는 가치 ± 현금이 0.5억 넘게 이득일 때 (두 구단 모두).

자리: 팀 구성(포지션·역할별 인원)은 FA와 같은 규칙으로 지킨다. 내보낸 선수의 자리는 빈자리가 되어 드래프트로
채우고, 받은 선수는 같은 자리의 빈자리를 채우거나 같은 자리에서 가장 약한 선수(입단 4년차부터)를 내보낸다.
이번 오프시즌에 FA로 계약한 선수와 이번에 트레이드된 선수는 다시 트레이드하지 않는다.

순서: 1) 플레이어 구단의 제안 (`FrontOffice.propose_trades`)  2) 컴퓨터 구단이 플레이어 구단에 내는 제안
(`FrontOffice.answer_trade`, 2건까지)  3) 컴퓨터 구단끼리 (구단마다 한 해 1건까지, 서로 이득이 큰 거래부터).
난수를 쓰지 않는다. 금액 단위는 만원.

시즌 중 트레이드(`SeasonDesk`): 정규시즌 마감일(DEADLINE)까지 같은 갈래끼리 1:1 + 현금. 컴퓨터 구단끼리는
마감일 아침에 구단마다 AUTO_SEASON_TRADES건, 플레이어 구단은 GUI 허브에서 한 시즌 PLAYER_TRADES건까지.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .josa import josa
from .club import AUTO_FA_RESERVE, FUNDS_FLOOR, SALARY_CAP, ClubView, chance
from .player import FA_YEARS, Batter, Pitcher
from .salary import CUT_LIMIT, MIN_SALARY, PRE_FA_SHARE, ability_at, money
from .team import Team

if TYPE_CHECKING:
    from .offseason import OffseasonState

HORIZON = 3  # 가치를 보는 최대 시즌 수
PLAY_VALUE = {1.0: 1.0, 0.5: 0.6, 0.0: 0.3}  # 출전 기회 → 기량 가치 배율
COST_RICH, COST_NORMAL, COST_POOR = 0.7, 1.0, 1.4  # 돈 사정 배율 (연봉·현금)
RICH_FUNDS = 600000  # 잔고가 60억 이상이면 넉넉한 구단
MARGIN = 5000  # 이만큼(0.5억) 넘게 이득이어야 받아들인다
CASH_UNIT = 1000  # 현금은 1,000만원 단위
CASH_MAX = 300000  # 한 건에 얹는 현금은 30억까지
SHOP = 12  # 컴퓨터 구단이 거래를 찾을 때 구단마다 보는 선수: 지금 기량 상위와 앞으로의 기량 상위 이만큼씩
AUTO_TRADES = 1  # 컴퓨터 구단끼리 한 구단이 한 해에 하는 트레이드
OFFERS_TO_PLAYER = 2  # 컴퓨터 구단이 플레이어 구단에 내는 제안 수
PLAYER_TRADES = 3  # 플레이어 구단이 한 해에 성사시킬 수 있는 제안 수
# 컴퓨터 구단은 주전을 내주면서 지금 기량이 이보다 더 낮은 선수를 받지 않는다 (연봉을 아끼려고 전력을 깎지 않는다).
# 파는 구단은 예외: 돈 사정이 나쁜 구단, 시즌 중에는 포스트시즌에서 멀어진 구단, 오프시즌에는 SELL_AGE세 이상 선수
KEEP_GAP = 2.0
SELL_AGE = 32
# 앞으로의 기량 어림 (오프시즌 성장·노쇠의 평균 폭)
GROWTH_BY_AGE = [(22, 0.34), (25, 0.28), (27, 0.20), (29, 0.10)]
GROWTH_MEAN = 0.9  # 성장 폭 평균 배율 (출전 정도를 보통으로)
DECLINE_AGE, DECLINE_PER_YEAR, DECLINE_WEIGHT = 29, 0.8, 0.7


@dataclass
class TradeOffer:
    """제안: a가 x를 주고 b의 y를 받는다. cash는 a가 b에게 주는 현금 (음수면 b가 a에게)."""
    a: Team
    x: Batter | Pitcher
    b: Team
    y: Batter | Pitcher
    cash: int = 0


@dataclass
class Trade:
    """성사된 트레이드."""
    a: Team
    x: Batter | Pitcher  # a → b
    b: Team
    y: Batter | Pitcher  # b → a
    cash: int  # a → b
    kind: str  # 자동 / 제안 (플레이어가 냄) / 받음 (컴퓨터 구단이 플레이어 구단에 냄)
    dropped: list[tuple[Team, Batter | Pitcher]]  # 자리를 비우려 내보낸 선수

    def text(self) -> str:
        def who(x: Batter | Pitcher) -> str:
            kind = x.position if isinstance(x, Batter) else x.role
            return f"{x.name}({kind} {x.age}세 기량 {x.overall:.0f})"

        cash = ""
        if self.cash:
            payer, payee = (self.a, self.b) if self.cash > 0 else (self.b, self.a)
            cash = f" + 현금 {money(abs(self.cash))}({payer.short}→{payee.short})"
        drop = "".join(f", {t.short} {x.name} 방출" for t, x in self.dropped)
        return f"{self.a.short} {who(self.x)} ↔ {self.b.short} {who(self.y)}{cash}{drop}"


def _growth(age: int) -> float:
    return next((r for limit, r in GROWTH_BY_AGE if age <= limit), 0.0)


def control_years(x: Batter | Pitcher) -> int:
    """구단이 이 선수를 데리고 있을 수 있는 시즌 수 (FA 자격 선수는 남은 계약, 그 전은 FA 자격까지)."""
    left = x.contract if x.pro_years >= FA_YEARS else FA_YEARS - x.pro_years
    return max(1, left)


def outlook(x: Batter | Pitcher, level: float, pay: int) -> list[tuple[float, float]]:
    """앞으로 시즌마다 (기량 가치, 연봉). 첫 시즌은 지금 기량과 다음 시즌 예상 연봉 그대로."""
    out = []
    overall, age, salary = x.overall, x.age, float(pay)
    potential = max(x.potential, round(x.overall))
    for k in range(min(HORIZON, control_years(x))):
        if k:
            overall += max(0.0, potential - overall) * _growth(age) * GROWTH_MEAN
            overall -= max(0, age + 1 - DECLINE_AGE) * DECLINE_PER_YEAR * DECLINE_WEIGHT \
                * (1.3 - 0.6 * x.durability / 100)
            age += 1
            value = ability_at(x, overall, level)
            years = x.pro_years + k
            if years >= FA_YEARS:
                pay_k = value
            else:
                pay_k = MIN_SALARY + PRE_FA_SHARE * years / FA_YEARS * max(0.0, value - MIN_SALARY)
            salary = max(pay_k, CUT_LIMIT * salary)
        out.append((ability_at(x, overall, level), salary))
    return out


class TradeDesk:
    """트레이드 창구: 오프시즌 중간 상태(`OffseasonState`)를 받아 가치를 매기고, 제안을 따지고, 성사시킨다."""

    def __init__(self, state: OffseasonState) -> None:
        self.state = state
        self.teams = state.order  # 지명 순서 (그해 순위의 역순)
        self.views: dict[Team, ClubView] = state.views
        self.vacancies = state.vacancies
        self.level = state.season.talent_level
        self.report = state.report
        self.signed = {m.player for m in state.report.fa_moves if m.team is not None}  # FA로 계약한 선수
        self.moved: set = set()  # 이번에 트레이드된 선수
        self.count: dict[Team, int] = {t: 0 for t in self.teams}  # 컴퓨터 구단끼리 한 트레이드 수
        self.player_count: dict[Team, int] = {t: 0 for t in self.teams}  # 플레이어 구단이 성사시킨 제안 수
        self.human = set(state.offices)  # 플레이어 구단 약칭 (스스로 정하므로 전력을 깎는 거래도 막지 않는다)
        for t in self.teams:
            self.views[t].funds = t.funds

    # ---------- 가치 ----------

    def pay(self, x: Batter | Pitcher) -> int:
        """다음 시즌 예상 연봉 (어느 구단에 가도 같다)."""
        for v in self.views.values():
            if x in v.pay:
                return v.pay[x]
        from .salary import salary
        return salary(x, self.level)

    def cost_weight(self, team: Team) -> float:
        view = self.views[team]
        if team.funds < 0 and view.payroll > view.budget:
            return COST_POOR
        return COST_RICH if team.funds >= RICH_FUNDS else COST_NORMAL

    def value(self, team: Team, x: Batter | Pitcher) -> float:
        """이 구단이 보는 이 선수의 가치 (만원). 남의 선수면 데려온다고 보고, 우리 선수면 지금 자리로 본다."""
        play = PLAY_VALUE[chance(team, x)]
        w = self.cost_weight(team)
        return sum(play * v - w * s for v, s in outlook(x, self.level, self.pay(x)))

    def gains(self, offer: TradeOffer) -> tuple[float, float]:
        """두 구단이 보는 이득 (현금 포함, 만원)."""
        a, b = offer.a, offer.b
        ga = self.value(a, offer.y) - self.value(a, offer.x) - self.cost_weight(a) * offer.cash
        gb = self.value(b, offer.x) - self.value(b, offer.y) + self.cost_weight(b) * offer.cash
        return ga, gb

    def gain(self, team: Team, offer: TradeOffer) -> float:
        ga, gb = self.gains(offer)
        return ga if team is offer.a else gb

    def needed_cash(self, offer: TradeOffer) -> int:
        """상대(b)가 받아들이려면 a가 더 얹어야 할 현금 (어림, 만원). 이미 받아들이면 0."""
        short = MARGIN - self.gain(offer.b, offer)
        if short <= 0:
            return 0
        return _round_up(short / self.cost_weight(offer.b))

    # ---------- 전력 지키기 ----------

    def sells(self, team: Team, out: Batter | Pitcher) -> bool:
        """이 구단이 이 선수를 기량이 낮은 선수와도 바꿀 만한가 (파는 구단): 돈 사정이 나쁘거나 선수가 노장일 때."""
        return self.cost_weight(team) == COST_POOR or out.age >= SELL_AGE

    def unwilling(self, team: Team, out: Batter | Pitcher, inc: Batter | Pitcher) -> str:
        """컴퓨터 구단이 전력 때문에 이 맞교환을 받지 않으면 그 이유, 받으면 빈 문자열."""
        if team.short in self.human or inc.overall >= out.overall - KEEP_GAP:
            return ""
        if chance(team, out) < 1.0 or self.sells(team, out):
            return ""
        return f"{josa(team.short, "은는")} 주전 {josa(out.name, "을를")} 기량이 낮은 선수와 바꾸지 않아요"

    # ---------- 자리와 돈 ----------

    def _side(self, team: Team, out: Batter | Pitcher, inc: Batter | Pitcher) -> tuple[int, Batter | Pitcher | None, str]:
        """team이 out을 내보내고 inc를 받는다면: (다음 시즌 예상 연봉 총액, 내보낼 선수, 안 되는 이유)."""
        from .offseason import PROTECTED_YEARS, _vacancy_key, future_value
        view = self.views[team]
        keys = self.vacancies[team] + [_vacancy_key(out)]
        payroll = view.payroll - view.pay.get(out, 0) + MIN_SALARY + self.pay(inc)
        drop = None
        key = _vacancy_key(inc)
        if key in keys:
            payroll -= MIN_SALARY
        else:
            same = [z for z in team.org_batters + team.org_pitchers
                    if _vacancy_key(z) == key and z is not out and z not in self.signed and z not in self.moved
                    and z.pro_years > PROTECTED_YEARS and not z.foreign]
            if not same:
                return payroll, None, f"{team.short}에 자리를 비울 선수가 없어요"
            drop = min(same, key=future_value)
            payroll -= view.pay.get(drop, 0)
        if payroll > SALARY_CAP:
            return payroll, drop, f"{team.short} 연봉 총액이 상한 {money(SALARY_CAP)}을 넘어요"
        if team.funds < FUNDS_FLOOR and payroll > view.payroll and payroll > view.limit:
            return payroll, drop, f"{team.short} 잔고가 바닥 아래라 연봉을 늘릴 수 없어요"
        return payroll, drop, ""

    def check(self, offer: TradeOffer, auto: bool = False) -> str:
        """성사될 수 없으면 그 이유, 되면 빈 문자열. auto: 컴퓨터 구단이 현금을 낼 때는 잔고 30억을 남긴다."""
        a, b, x, y = offer.a, offer.b, offer.x, offer.y
        if a is b:
            return "같은 구단끼리는 못 해요"
        if x not in a.org_batters + a.org_pitchers or y not in b.org_batters + b.org_pitchers:
            return "이미 다른 곳으로 간 선수예요"
        for z in (x, y):
            if z.foreign:
                return f"{josa(z.name, "은는")} 외국인 선수라 트레이드할 수 없어요"
            if z in self.signed:
                return f"{josa(z.name, "은는")} 이번에 FA로 계약해서 트레이드할 수 없어요"
            if z in self.moved:
                return f"{josa(z.name, "은는")} 이번에 이미 트레이드됐어요"
        if abs(offer.cash) > CASH_MAX:
            return f"현금은 {money(CASH_MAX)}까지예요"
        for team, out, inc in ((a, x, y), (b, y, x)):
            why = self._side(team, out, inc)[2] or self.unwilling(team, out, inc)
            if why:
                return why
        if offer.cash:
            payer = a if offer.cash > 0 else b
            floor = AUTO_FA_RESERVE if auto else FUNDS_FLOOR
            if payer.funds - abs(offer.cash) < floor:
                return f"{payer.short} 잔고로는 현금 {money(abs(offer.cash))}을 낼 수 없어요"
        return ""

    def execute(self, offer: TradeOffer, kind: str) -> Trade:
        a, b, x, y = offer.a, offer.b, offer.x, offer.y
        pay_x, pay_y = self.pay(x), self.pay(y)
        sides = [(a, x, y, pay_y), (b, y, x, pay_x)]
        plans = [(team, out, inc, pay, self._side(team, out, inc)[1]) for team, out, inc, pay in sides]
        dropped = []
        for team, out, inc, pay, drop in plans:
            self._swap(team, out, inc, pay, drop)
            if drop is not None:
                dropped.append((team, drop))
        a.funds -= offer.cash
        b.funds += offer.cash
        for t in (a, b):
            self.views[t].funds = t.funds
        self.moved |= {x, y}
        trade = Trade(a, x, b, y, offer.cash, kind, dropped)
        self.report.trades.append(trade)
        self.report.news.append((a, f"트레이드 — {trade.text()}"))
        self.report.news.append((b, f"트레이드 — {trade.text()}"))
        return trade

    def _swap(self, team: Team, out: Batter | Pitcher, inc: Batter | Pitcher, pay: int,
              drop: Batter | Pitcher | None) -> None:
        from .offseason import _remove, _vacancy_key
        from .scouting import log_departure
        view = self.views[team]
        _remove(team, out)
        if out.draft_year:
            log_departure(team, out)
        view.pay.pop(out, None)
        self.vacancies[team].append(_vacancy_key(out))
        view.rookies += 1
        if drop is None:
            self.vacancies[team].remove(_vacancy_key(inc))
            view.rookies -= 1
        else:
            _remove(team, drop)
            view.pay.pop(drop, None)
            self.report.released.append((team, drop))
            if drop.draft_year:
                log_departure(team, drop)
        view.pay[inc] = pay
        (team.farm_batters if isinstance(inc, Batter) else team.farm_pitchers).append(inc)

    # ---------- 찾기 ----------

    def shop(self, team: Team, n: int = SHOP) -> list[Batter | Pitcher]:
        """컴퓨터 구단이 거래를 찾을 때 보는 선수: 지금 기량 상위 n명과 앞으로의 기량(지금 기량 + 어린 선수의 여지
        − 나이) 상위 n명. 베테랑과 유망주가 함께 들어간다."""
        from .offseason import future_value
        xs = [z for z in team.org_batters + team.org_pitchers
              if z not in self.signed and z not in self.moved and not z.foreign]
        now = sorted(xs, key=lambda z: -z.overall)[:n]
        later = sorted(xs, key=lambda z: -future_value(z))[:n]
        return now + [z for z in later if z not in now]

    def best_deal(self, a: Team, b: Team) -> tuple[float, TradeOffer] | None:
        """a와 b 사이에서 두 구단 모두 이득인 가장 좋은 1:1 + 현금 (두 구단 이득의 합이 큰 것).
        현금은 두 구단이 받아들일 수 있는 범위의 가운데."""
        wa, wb = self.cost_weight(a), self.cost_weight(b)
        sa, sb = self.shop(a), self.shop(b)
        va = {z: self.value(a, z) for z in sa + sb}
        vb = {z: self.value(b, z) for z in sa + sb}
        best = None
        for x in sa:
            for y in sb:
                ga, gb = va[y] - va[x], vb[x] - vb[y]  # 현금 전
                lo = (MARGIN - gb) / wb  # b가 받아들일 최소 현금 (a → b)
                hi = (ga - MARGIN) / wa  # a가 낼 수 있는 최대 현금
                lo_r, hi_r = max(_round_up(lo), -CASH_MAX), min(_round_down(hi), CASH_MAX)
                if lo_r > hi_r:
                    continue
                cash = max(lo_r, min(hi_r, _round_down((lo + hi) / 2)))
                score = (ga - wa * cash) + (gb + wb * cash)
                if best is not None and score <= best[0]:
                    continue
                offer = TradeOffer(a, x, b, y, cash)
                if self.check(offer, auto=True):
                    continue
                best = (score, offer)
        return best

    def suggest(self, a: Team, b: Team, y: Batter | Pitcher) -> tuple[TradeOffer, float] | None:
        """a(플레이어 구단)가 b의 y를 받으려면: a가 줄 선수(`shop`)와 b가 받아들일 최소 현금 중 a의 이득이 가장 큰 조건과
        그 이득 (어림, 만원). a에게 이득인 조건이 없으면 None. 현금이 음수면 b가 a에게 준다."""
        wa, wb = self.cost_weight(a), self.cost_weight(b)
        get_a, get_b = self.value(a, y), self.value(b, y)
        best = None
        for x in self.shop(a):
            ga = get_a - self.value(a, x)
            gb = self.value(b, x) - get_b
            cash = max(_round_up((MARGIN - gb) / wb), -CASH_MAX)  # b가 받아들일 최소 현금 (needed_cash와 같은 기준)
            if cash > CASH_MAX:
                continue
            mine = ga - wa * cash
            if mine <= 0 or (best is not None and mine <= best[1]):
                continue
            offer = TradeOffer(a, x, b, y, cash)
            if self.check(offer) or (cash < 0 and self.check(offer, auto=True)):
                continue
            best = (offer, mine)
        return best

    def offers_for(self, team: Team, n: int = OFFERS_TO_PLAYER) -> list[TradeOffer]:
        """컴퓨터 구단들이 이 구단(플레이어)에 내는 제안: 두 구단 모두 이득인 거래 중 좋은 것부터, 상대 구단마다 하나."""
        found = []
        for b in self.teams:
            if b is team:
                continue
            deal = self.best_deal(b, team)
            if deal is not None:
                found.append(deal)
        found.sort(key=lambda d: -d[0])
        return [offer for _, offer in found[:n]]

    def propose(self, offer: TradeOffer) -> tuple[bool, str]:
        """플레이어 구단(a)의 제안: 상대 컴퓨터 구단(b)이 이득이면 받아들인다."""
        if self.player_count[offer.a] >= PLAYER_TRADES:
            return False, f"한 해에 {PLAYER_TRADES}건까지예요"
        why = self.check(offer)
        if not why and offer.cash < 0:
            why = self.check(offer, auto=True)  # 상대 구단이 현금을 낼 때는 상대 잔고를 30억 남긴다
        if why:
            return False, why
        need = self.needed_cash(offer)
        if need:
            more = offer.cash + need
            hint = (f"현금을 {money(more)}까지 얹으면 받을 것 같아요" if more > 0 else
                    f"받는 현금을 {money(-more)}로 줄이면 받을 것 같아요")
            return False, f"{offer.b.short}에서 거절했어요 — " + (hint if abs(more) <= CASH_MAX else "가치 차이가 너무 커요")
        trade = self.execute(offer, "제안")
        self.player_count[offer.a] += 1
        return True, trade.text()

    def auto_trades(self, teams: list[Team]) -> None:
        """컴퓨터 구단끼리: 서로 이득이 가장 큰 거래부터, 구단마다 한 해 AUTO_TRADES건까지."""
        while True:
            free = [t for t in teams if self.count[t] < AUTO_TRADES]
            best = None
            for i, a in enumerate(free):
                for b in free[i + 1:]:
                    deal = self.best_deal(a, b)
                    if deal is not None and (best is None or deal[0] > best[0]):
                        best = deal
            if best is None:
                return
            offer = best[1]
            self.execute(offer, "자동")
            self.count[offer.a] += 1
            self.count[offer.b] += 1


def _round_up(won: float) -> int:
    return -int(-won // CASH_UNIT) * CASH_UNIT


def _round_down(won: float) -> int:
    return int(won // CASH_UNIT) * CASH_UNIT


def desk_of(state: OffseasonState) -> TradeDesk:
    if state.desk is None:
        state.desk = TradeDesk(state)
    return state.desk


def trade_window(state: OffseasonState) -> None:
    """트레이드 창구: 플레이어 구단의 제안과 받은 제안(화면에서 이미 마쳤으면 건너뜀), 그다음 컴퓨터 구단끼리."""
    desk = desk_of(state)
    players = [t for t in desk.teams if t.short in state.offices]
    if not state.player_done:
        for team in players:
            office = state.offices[team.short]
            office.propose_trades(team, desk)
            for offer in desk.offers_for(team):
                if desk.check(offer, auto=True):
                    continue  # 앞의 거래로 더는 안 되는 제안
                if office.answer_trade(team, offer, desk):
                    desk.execute(offer, "받음")
        state.player_done = True
    desk.auto_trades([t for t in desk.teams if t not in players])


# ---------- 시즌 중 트레이드 ----------

DEADLINE = (7, 31)  # 트레이드 마감 (월, 일): 이날까지의 경기일 전에 할 수 있다 (KBO)
AUTO_SEASON_TRADES = 1  # 컴퓨터 구단끼리 한 구단이 시즌 중에 하는 트레이드 (마감일에)
RACE_HOT, RACE_COLD = 1.5, 0.5  # 이번 시즌 남은 기량 가치 배율: 포스트시즌 경쟁 구단 / 멀어진 구단
RACE_NEAR, RACE_FAR = 3.0, 10.0  # 5위와의 승차가 이 안이면 경쟁, 이만큼 넘게 뒤지면 멀어짐


@dataclass
class SeasonLog:
    """시즌 중 트레이드 기록 (`TradeDesk.report` 자리)."""
    trades: list = None  # type: ignore[assignment]
    news: list = None  # type: ignore[assignment]
    released: list = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.trades, self.news, self.released = self.trades or [], self.news or [], self.released or []


class SeasonDesk(TradeDesk):
    """정규시즌 중 트레이드 창구 (마감일까지). 오프시즌 창구와 가치·제안 규칙은 같고 다른 점은:
    - 같은 갈래끼리만: 타자는 같은 포지션 그룹(포수·내야·외야), 투수는 선발끼리·불펜끼리. 받은 선수가 내보낸 선수의
      자리(1군 주전·벤치·로테이션·불펜, 2군)를 그대로 잇는다. 그래서 자리를 비울 방출은 없다.
    - 가치의 첫 시즌은 이번 시즌의 남은 몫(남은 경기일 비율)만 치고, 기량 가치는 포스트시즌 경쟁 구단이 1.5배,
      멀어진 구단이 0.5배로 본다 (경쟁 구단은 지금 잘하는 선수를, 멀어진 구단은 앞날을 산다).
    - 연봉: 그 선수의 이번 시즌 연봉 중 남은 몫을 받는 구단이 낸다 (`Payroll.adjust`).
    - 이번 시즌에 이미 트레이드된 선수, 다친 선수, 외국인 선수는 트레이드하지 않는다."""

    def __init__(self, season, human: set[str] | None = None) -> None:
        from .club import preview_view
        self.state = None
        self.season = season
        self.teams = [st.team for st in reversed(season.ranked())]
        self.views = {}
        for t in self.teams:
            view = preview_view(t, season)
            view.funds = t.funds  # 시즌 중 결산 전 잔고
            self.views[t] = view
        self.vacancies = {t: [] for t in self.teams}
        self.level = season.talent_level
        self.report = season.trade_log
        self.signed = set()
        self.moved = season.traded
        self.count = season.auto_trade_count
        self.player_count = season.player_trade_count
        self.human = human or set()
        days = len(season.days)
        self.left = max(0.0, (days - season.day_idx) / days)
        ranked = season.ranked()
        fifth = ranked[min(4, len(ranked) - 1)]
        self.race = {}
        for st in ranked:
            behind = ((fifth.w - st.w) + (st.l - fifth.l)) / 2
            self.race[st.team] = RACE_HOT if behind <= RACE_NEAR else RACE_COLD if behind > RACE_FAR else 1.0

    def value(self, team: Team, x: Batter | Pitcher) -> float:
        play = PLAY_VALUE[chance(team, x)]
        w = self.cost_weight(team)
        total = 0.0
        for k, (v, s) in enumerate(outlook(x, self.level, self.pay(x))):
            if k == 0:
                total += self.left * (self.race[team] * play * v - w * s)
            else:
                total += play * v - w * s
        return total

    def sells(self, team: Team, out: Batter | Pitcher) -> bool:
        """시즌 중에 파는 구단: 포스트시즌에서 멀어졌거나 돈 사정이 나쁜 구단 (나이는 보지 않는다)."""
        return self.race[team] == RACE_COLD or self.cost_weight(team) == COST_POOR

    @staticmethod
    def same_kind(x: Batter | Pitcher, y: Batter | Pitcher) -> bool:
        if isinstance(x, Batter) and isinstance(y, Batter):
            return x.group == y.group
        return isinstance(x, Pitcher) and isinstance(y, Pitcher) and x.is_starter == y.is_starter

    def shop(self, team: Team, n: int = SHOP) -> list[Batter | Pitcher]:
        return [z for z in super().shop(team, n) if not z.injury]

    def check(self, offer: TradeOffer, auto: bool = False) -> str:
        a, b, x, y = offer.a, offer.b, offer.x, offer.y
        if self.season.day_idx > self.season.deadline_idx:
            return "트레이드 마감이 지났어요"
        if a is b:
            return "같은 구단끼리는 못 해요"
        if x not in a.org_batters + a.org_pitchers or y not in b.org_batters + b.org_pitchers:
            return "이미 다른 곳으로 간 선수예요"
        if not self.same_kind(x, y):
            return "시즌 중에는 같은 갈래끼리만 바꿔요 (타자는 같은 포지션 그룹, 투수는 선발끼리·불펜끼리)"
        for z in (x, y):
            if z.foreign:
                return f"{josa(z.name, "은는")} 외국인 선수라 트레이드할 수 없어요"
            if z in self.moved:
                return f"{josa(z.name, "은는")} 이번 시즌에 이미 트레이드됐어요"
            if z.injury:
                return f"{josa(z.name, "은는")} 부상 중이에요"
        if abs(offer.cash) > CASH_MAX:
            return f"현금은 {money(CASH_MAX)}까지예요"
        for team, out, inc in ((a, x, y), (b, y, x)):
            view = self.views[team]
            payroll = view.payroll - self.pay(out) + self.pay(inc)
            if payroll > SALARY_CAP and payroll > view.payroll:
                return f"{team.short} 연봉 총액이 상한 {money(SALARY_CAP)}을 넘어요"
            if team.funds < FUNDS_FLOOR and payroll > view.payroll and payroll > view.limit:
                return f"{team.short} 잔고가 바닥 아래라 연봉을 늘릴 수 없어요"
            why = self.unwilling(team, out, inc)
            if why:
                return why
        if offer.cash:
            payer = a if offer.cash > 0 else b
            floor = AUTO_FA_RESERVE if auto else FUNDS_FLOOR
            if payer.funds - abs(offer.cash) < floor:
                return f"{payer.short} 잔고로는 현금 {money(abs(offer.cash))}을 낼 수 없어요"
        return ""

    def execute(self, offer: TradeOffer, kind: str) -> Trade:
        a, b, x, y = offer.a, offer.b, offer.x, offer.y
        season = self.season
        # 바꾸기 전에 적어 둔다: 역할은 서로 맞바꾸고(받은 선수가 내보낸 선수의 역할), 연봉은 이번 시즌에 정한 값 그대로
        pays = {x: self.pay(x), y: self.pay(y)}
        roles = {x: getattr(x, "role", None), y: getattr(y, "role", None)}
        for team, out, inc in ((a, x, y), (b, y, x)):
            _replace(team, out, inc, roles[out])
            season.player_team[inc] = team
            season.start_stint(inc)
            # 연봉: 이미 치른 몫은 보낸 구단, 남은 몫은 받은 구단 (선수 연봉 자체는 그대로 둔다)
            pay = pays[inc]
            done = round(pay * (1 - self.left))
            prs = season.payrolls
            src = b if team is a else a
            prs[src].pay.pop(inc, None)
            prs[src].adjust += done
            prs[team].pay[inc] = pay
            prs[team].adjust -= done
            self.views[team].pay.pop(out, None)
            self.views[team].pay[inc] = pay
        a.funds -= offer.cash
        b.funds += offer.cash
        for t in (a, b):
            self.views[t].funds = t.funds
        self.moved |= {x, y}
        trade = Trade(a, x, b, y, offer.cash, kind, [])
        trade.day = season.day_idx  # type: ignore[attr-defined]
        self.report.trades.append(trade)
        self.report.news.append((a, f"트레이드 — {trade.text()}"))
        self.report.news.append((b, f"트레이드 — {trade.text()}"))
        return trade

    def auto_trades(self, teams: list[Team] | None = None) -> None:
        free = [t for t in self.teams if t.short not in self.human]
        while True:
            open_ = [t for t in free if self.count.get(t, 0) < AUTO_SEASON_TRADES]
            best = None
            for i, a in enumerate(open_):
                for b in open_[i + 1:]:
                    deal = self.best_deal(a, b)
                    if deal is not None and (best is None or deal[0] > best[0]):
                        best = deal
            if best is None:
                return
            offer = best[1]
            self.execute(offer, "자동")
            self.count[offer.a] = self.count.get(offer.a, 0) + 1
            self.count[offer.b] = self.count.get(offer.b, 0) + 1

    def best_deal(self, a: Team, b: Team) -> tuple[float, TradeOffer] | None:
        """같은 갈래끼리만 따지는 best_deal (나머지는 오프시즌과 같다)."""
        wa, wb = self.cost_weight(a), self.cost_weight(b)
        sa, sb = self.shop(a), self.shop(b)
        va = {z: self.value(a, z) for z in sa + sb}
        vb = {z: self.value(b, z) for z in sa + sb}
        best = None
        for x in sa:
            for y in sb:
                if not self.same_kind(x, y):
                    continue
                ga, gb = va[y] - va[x], vb[x] - vb[y]
                lo = (MARGIN - gb) / wb
                hi = (ga - MARGIN) / wa
                lo_r, hi_r = max(_round_up(lo), -CASH_MAX), min(_round_down(hi), CASH_MAX)
                if lo_r > hi_r:
                    continue
                cash = max(lo_r, min(hi_r, _round_down((lo + hi) / 2)))
                score = (ga - wa * cash) + (gb + wb * cash)
                if best is not None and score <= best[0]:
                    continue
                offer = TradeOffer(a, x, b, y, cash)
                if self.check(offer, auto=True):
                    continue
                best = (score, offer)
        return best

    def suggest(self, a: Team, b: Team, y: Batter | Pitcher) -> tuple[TradeOffer, float] | None:
        wa, wb = self.cost_weight(a), self.cost_weight(b)
        get_a, get_b = self.value(a, y), self.value(b, y)
        best = None
        for x in self.shop(a):
            if not self.same_kind(x, y):
                continue
            ga = get_a - self.value(a, x)
            gb = self.value(b, x) - get_b
            cash = max(_round_up((MARGIN - gb) / wb), -CASH_MAX)
            if cash > CASH_MAX:
                continue
            mine = ga - wa * cash
            if mine <= 0 or (best is not None and mine <= best[1]):
                continue
            offer = TradeOffer(a, x, b, y, cash)
            if self.check(offer) or (cash < 0 and self.check(offer, auto=True)):
                continue
            best = (offer, mine)
        return best


def _replace(team: Team, out: Batter | Pitcher, inc: Batter | Pitcher, role: str | None = None) -> None:
    """out이 있던 자리(1군 주전·벤치·로테이션·불펜·2군)에 inc를 넣는다. role: out이 맡던 역할 (투수)."""
    if isinstance(out, Batter):
        for lst in (team.starters, team.bench, team.farm_batters):
            if out in lst:
                lst[lst.index(out)] = inc
                break
        for lst in (team.lineup, team.bench_today):
            if out in lst:
                lst[lst.index(out)] = inc
        inc.fatigue, inc.resting, inc.out_until = 0, False, 0
        team.reorder_batters()
    else:
        inc.role = role or out.role
        for lst in (team.rotation, team.rotation_order, team.bullpen, team.farm_pitchers):
            if out in lst:
                lst[lst.index(out)] = inc
        inc.tired, inc.skip_days, inc.spot, inc.resting, inc.out_until = 0.0, 0, False, False, 0
        team.win_pins = [p for p in team.win_pins if p != out.pid]
