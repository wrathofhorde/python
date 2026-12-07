"""터미널에서 한 구단의 오프시즌 결정을 직접 내린다 (`uv run main.py --league --team 호크스`).

엔진의 `FrontOffice`(자동 판단)를 이어받아 스토브리그의 돈 결정(연봉 정리·입장권 가격·구장 증축),
FA 조건(계약금 단계), 트레이드(제안하기·받은 제안), 외국인 재계약·영입, 감독·스카우트 평가와 드래프트 지명을 묻는다.
아무것도 입력하지 않고 Enter를 누르면 자동 판단(프런트 추천, 평판 1위, 스카우트 평가 1위)을 따른다.
플레이어에게는 구단이 아는 값만 보여 준다: 감독의 육성·운영 능력, 스카우트의 실력, 신인의 실제 잠재력,
외국인 후보의 실제 기량은 감춘다.
"""

from collections import Counter
from typing import Callable

from engine.club import FA_LEVELS, ClubView, FaLook, FreeAgent, expand_income, ticket_income
from engine.finance import TICKETS, signed
from engine.front_office import (EXPIRE, FIRE, KEEP, RENEW, Candidate, DraftTurn, ForeignCandidate, FrontOffice, Verdict,
                                 foreign_traits)
from engine.managers import FORTE_NOTE, forte
from engine.salary import money
from engine.trade import CASH_MAX, CASH_UNIT, MARGIN, PLAYER_TRADES, TradeDesk, TradeOffer, control_years
from engine.game import POSITION_NAMES
from engine.newplayer import COLLEGE_AGE
from engine.player import Pitcher
from engine.team import Manager, Scout, Team

SHOW_CANDIDATES = 10  # 지명 차례마다 보여 주는 후보 수 (스카우트 평가 순)
SHOW_FOREIGN = 10  # 외국인 영입 차례마다 보여 주는 후보 수 (추천 기준 순)
SHOW_FA = 20  # FA 시장에서 보여 주는 선수 수 (몸값 순, 우리 구단 선수는 모두)
ROLE_NAMES = {"SP": "선발", "RP": "불펜"}


class ConsoleOffice(FrontOffice):
    def __init__(self, ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> None:
        self.ask, self.say = ask, say
        self.delegate_draft = False  # 이번 드래프트의 남은 지명을 스카우트에게 맡겼는지
        self.draft_year = 0
        self.fa_market: list | None = None  # 지금 계획을 세운 FA 시장
        self.fa_plan: dict = {}  # FA별로 고른 계약금 단계 (None = 조건을 내지 않음). 없는 선수는 프런트 추천

    # ---------- 입력 ----------

    def _choose(self, prompt: str, n: int, extra: str = "") -> int | str | None:
        """1~n 번호, extra에 있는 글자, 또는 Enter(None)를 받을 때까지 묻는다."""
        while True:
            text = self.ask(prompt).strip().lower()
            if not text:
                return None
            if text in extra:
                return text
            if text.isdigit() and 1 <= int(text) <= n:
                return int(text)
            self.say(f"  1~{n}" + (f", {'/'.join(extra)}" if extra else "") + " 중에서 고르거나 Enter를 누르세요.")

    def _verdict(self, what: str, verdict: Verdict) -> Verdict:
        if verdict.expired:
            options = [(RENEW, "재계약"), (EXPIRE, "결별 (계약 만료)")]
        else:
            options = [(KEEP, "유임"), (FIRE, "해임")]
        advice = verdict.verdict + (f" — {verdict.reason}" if verdict.reason else "")
        self.say(f"  프런트 의견: {advice}")
        for i, (_, label) in enumerate(options, 1):
            self.say(f"    {i}) {label}")
        got = self._choose(f"  {what} 어떻게 할까요? [번호, Enter=프런트 의견] ", len(options))
        if got is None:
            return verdict
        return Verdict(options[int(got) - 1][0], verdict.reason, verdict.expired)

    # ---------- 스토브리그: 돈 ----------

    def _money_header(self, team: Team, view: ClubView) -> None:
        if getattr(self, "_shown", None) is view:
            return
        self._shown = view
        b = view.book
        self.say(f"\n■ {team.name} 스토브리그 — 구단 살림")
        self.say(f"  지난 시즌: 수입 {money(b.income)} (중계권 {money(b.broadcast)}, 입장 {money(b.gate)})"
                 f" − 지출 {money(b.spending)} (연봉 {money(b.payroll)}, 운영비 {money(b.operating)})"
                 f" = {signed(b.profit)}")
        self.say(f"  잔고 {signed(view.funds)}, 관중석 {team.park.capacity:,}석, 점유율 {view.occupancy:.0%},"
                 f" 팬층 {team.fans:+.2f}, 입장권 {team.ticket}")
        self.say(f"  다음 시즌 예상: 연봉 {money(view.payroll)} / 쓸 수 있는 돈 {money(view.budget)}"
                 f" → {'적자 ' + money(view.deficit) if view.deficit > 0 else '여유 ' + money(-view.deficit)}")

    def trim_payroll(self, team: Team, view: ClubView) -> list:
        self._money_header(team, view)
        advice = super().trim_payroll(team, view)
        cands = view.candidates()[:SHOW_CANDIDATES]
        if not cands:
            return advice
        self.say("\n  [고액 선수 내보내기] 연봉은 협상하지 않아요. 돈을 줄이려면 선수를 내보내요.")
        self.say("  내보내면 빈자리는 드래프트 신인(최저 연봉)으로 채워요. 몸값 대비 기량이 처지는 순서:")
        if view.must_cut:
            self.say(f"  ! 안전장치: {view.cut_reason}. {money(view.must_cut)} 이상 줄여야 해요 (모자라면 이 순서대로 더 내보내요)")
        for i, x in enumerate(cands, 1):
            kind = POSITION_NAMES.get(x.position, x.position) if hasattr(x, "position") else ROLE_NAMES.get(x.role, "마무리")
            mark = " ← 추천" if x in advice else ""
            self.say(f"    {i:>2}) {x.name}  {kind} {x.age}세  기량 {x.overall:.0f}  지난 WAR {x.last_war:+.1f}"
                     f"  예상 연봉 {money(view.pay[x])} (몸값 차 {signed(view.overpaid(x))}){mark}")
        while True:
            text = self.ask("  내보낼 선수 번호 (여러 명은 띄어 쓰기, 0 = 아무도 안 내보냄, Enter = 추천대로) ").strip()
            if not text:
                return advice
            if text == "0":
                return []
            nums = text.split()
            if all(n.isdigit() and 1 <= int(n) <= len(cands) for n in nums):
                return [cands[int(n) - 1] for n in nums]
            self.say(f"  1~{len(cands)} 번호를 띄어 쓰거나, 0 또는 Enter를 누르세요.")

    def choose_ticket(self, team: Team, view: ClubView) -> str:
        self._money_header(team, view)
        advice = super().choose_ticket(team, view)
        names = list(TICKETS)
        self.say("\n  [입장권 가격] 값을 올리면 관중이 줄고 팬층이 조금 줄어요. 내리면 반대예요."
                 f" 매진이 잦으면 올려도 자리가 차요 (지난 시즌 점유율 {view.occupancy:.0%}, 매진 {view.full:.0%}).")
        for i, n in enumerate(names, 1):
            price, crowd, fans = TICKETS[n]
            now = " (지금)" if n == team.ticket else ""
            mark = " ← 추천" if n == advice else ""
            diff = ticket_income(view, n)
            self.say(f"    {i}) {n}  객단가 ×{price:g}, 관중 ×{crowd:g}, 팬층 {fans:+.2f}/년,"
                     f" 홈 입장 수입 {signed(diff) if diff else '그대로'}{now}{mark}")
        got = self._choose("  다음 시즌 입장권 가격은? [번호, Enter=추천] ", len(names))
        return advice if got is None else names[int(got) - 1]

    def decide_expansion(self, team: Team, view: ClubView) -> bool:
        self._money_header(team, view)
        advice = super().decide_expansion(team, view)
        self.say(f"\n  [구장 증축] 관중석 {view.expand_seats:,}석을 늘려요: 공사비 {money(view.expand_cost)}는 지금 잔고에서 빠지고,"
                 f" 한 시즌 공사 뒤 {team.park.capacity + view.expand_seats:,}석이 돼요."
                 f" 지난 시즌 점유율이면 입장 수입이 한 해 약 {money(expand_income(view))} 늘어요."
                 + (f" 지으면 잔고가 {signed(view.funds - view.expand_cost)}(빚)이 돼요." if view.funds < view.expand_cost else "")
                 + f" 추천: {'증축' if advice else '보류'}")
        while True:
            text = self.ask("  증축할까요? [y/n, Enter=추천] ").strip().lower()
            if not text:
                return advice
            if text in ("y", "n"):
                return text == "y"
            self.say("  y 또는 n을 누르세요.")

    # ---------- FA ----------

    def offer_fa(self, team: Team, look: FaLook, market: list[FreeAgent]) -> str | None:
        """시장이 열리고 처음 물을 때 FA 목록을 한 번 보여 주고 선수별 조건을 받아 둔다. 고르지 않은 선수는 프런트 추천."""
        if self.fa_market is not market:
            self.fa_market = market
            self.fa_plan = self._plan_fa(team, look, market[market.index(look.fa):])
        if look.fa in self.fa_plan:
            return self.fa_plan[look.fa]
        return super().offer_fa(team, look, market)

    def _plan_fa(self, team: Team, look: FaLook, market: list[FreeAgent]) -> dict:
        view = look.view
        names = list(FA_LEVELS)
        shown = [f for f in market if f.origin is team] + [f for f in market if f.origin is not team][:SHOW_FA]
        shown.sort(key=lambda f: -f.value)
        self.say(f"\n■ {team.name} FA 시장 — 잔고 {signed(view.funds)}, 다음 시즌 예상 연봉 {money(view.payroll)}"
                 f" / 쓸 수 있는 돈 {money(view.budget)}")
        self.say("  연봉은 공식 그대로(협상 없음)이고, 조건은 계약금 단계만 내요: "
                 + ", ".join(f"{i} {n}(시장 가치 ×{FA_LEVELS[n]:g})" for i, n in enumerate(names, 1))
                 + ". 계약금·보상금은 잔고에서 바로 나가요.")
        self.say("  선수는 계약금과 구단 매력(출전 기회, 시장 크기·팬층, 원소속 구단 잔류 가산)을 보고 한 곳을 골라요."
                 " 몸값 순서로 한 명씩 계약하고, 자리·연봉 총액 상한·잔고가 안 되는 선수에게는 조건을 낼 수 없어요.")
        for i, f in enumerate(shown, 1):
            x = f.player
            kind = POSITION_NAMES.get(x.position, x.position) if hasattr(x, "position") else ROLE_NAMES.get(x.role, "마무리")
            where = "우리 구단" if f.origin is team else f.origin.short + (" 방출" if f.released else "")
            comp = f.compensation(team)
            self.say(f"    {i:>2}) {x.name}  {kind} {x.age}세  기량 {x.overall:.0f}  지난 WAR {x.last_war:+.1f}  ({where})"
                     f"  연봉 {money(f.salary)} {f.years}년  계약금 보통 {money(f.bonus('보통'))}·높음 {money(f.bonus('높음'))}"
                     + (f"  보상금 {money(comp)}" if comp else ""))
        while True:
            text = self.ask("  조건 (예: 3:2 5:1 7:0 — 번호:단계, 0 = 조건 안 냄, 나머지와 Enter = 프런트 추천) ").strip()
            if not text:
                return {}
            pairs = [t.split(":") for t in text.split()]
            if all(len(p) == 2 and p[0].isdigit() and 1 <= int(p[0]) <= len(shown) and p[1] in ("0", "1", "2", "3")
                   for p in pairs):
                return {shown[int(a) - 1]: (names[int(b) - 1] if b != "0" else None) for a, b in pairs}
            self.say(f"  번호(1~{len(shown)}):단계(0~3)를 띄어 쓰거나 Enter를 누르세요.")

    # ---------- 트레이드 ----------

    def _who(self, x, desk: TradeDesk) -> str:
        kind = POSITION_NAMES.get(x.position, x.position) if hasattr(x, "position") else ROLE_NAMES.get(x.role, "마무리")
        left = control_years(x)
        until = f"계약 {left}년" if x.pro_years >= 8 else f"FA까지 {left}년"
        return (f"{x.name}  {kind} {x.age}세  기량 {x.overall:.0f}  지난 WAR {x.last_war:+.1f}"
                f"  연봉 {money(desk.pay(x))}  {until}")

    def propose_trades(self, team: Team, desk: TradeDesk) -> None:
        others = [t for t in desk.teams if t is not team]
        self.say(f"\n■ {team.name} 트레이드 — 선수 1:1 + 현금 (한 해 {PLAYER_TRADES}건까지, 잔고 {signed(team.funds)})")
        self.say("  상대 구단은 앞으로 몇 시즌의 기량과 연봉, 자기 돈 사정으로 가치를 따져 이득이면 받아들여요."
                 " 받은 선수의 자리는 같은 자리의 빈자리를 채우거나 가장 약한 선수를 내보내요.")
        while desk.player_count[team] < PLAYER_TRADES:
            for i, t in enumerate(others, 1):
                self.say(f"    {i}) {t.name}  잔고 {signed(t.funds)}")
            got = self._choose("  어느 구단에 제안할까요? [번호, Enter=제안 끝] ", len(others))
            if got is None:
                return
            partner = others[int(got) - 1]
            theirs = desk.shop(partner, SHOW_FA)
            self.say(f"\n  [{partner.short} 선수]")
            for i, x in enumerate(theirs, 1):
                self.say(f"    {i:>2}) {self._who(x, desk)}")
            got = self._choose("  받을 선수는? [번호, Enter=취소] ", len(theirs))
            if got is None:
                continue
            y = theirs[int(got) - 1]
            ours = desk.shop(team, SHOW_FA)
            self.say("\n  [우리 선수]")
            for i, x in enumerate(ours, 1):
                self.say(f"    {i:>2}) {self._who(x, desk)}")
            got = self._choose("  줄 선수는? [번호, Enter=취소] ", len(ours))
            if got is None:
                continue
            x = ours[int(got) - 1]
            cash = self._ask_cash()
            ok, text = desk.propose(TradeOffer(team, x, partner, y, cash))
            self.say(("  성사: " if ok else "  안 됨: ") + text)

    def _ask_cash(self) -> int:
        while True:
            text = self.ask(f"  현금 (억, 우리가 주면 +, 받으면 −, 최대 {CASH_MAX // 10000}억, Enter=0) ").strip()
            if not text:
                return 0
            try:
                won = round(float(text) * 10000 / CASH_UNIT) * CASH_UNIT
            except ValueError:
                won = None
            if won is not None and abs(won) <= CASH_MAX:
                return won
            self.say(f"  −{CASH_MAX // 10000} ~ {CASH_MAX // 10000} 사이 숫자(억)를 넣으세요. 예: 3, −1.5")

    def answer_trade(self, team: Team, offer: TradeOffer, desk: TradeDesk) -> bool:
        advice = super().answer_trade(team, offer, desk)
        gain = desk.gain(team, offer)
        self.say(f"\n■ 트레이드 제안 — {offer.a.name}")
        self.say(f"  받는 선수: {self._who(offer.x, desk)}")
        self.say(f"  주는 선수: {self._who(offer.y, desk)}")
        if offer.cash:
            self.say(f"  현금: {money(abs(offer.cash))} " + ("받음" if offer.cash > 0 else "줌"))
        self.say(f"  프런트 의견: {'받기' if advice else '거절'} (우리 평가로 {signed(round(gain))}, 기준 {money(MARGIN)})")
        while True:
            text = self.ask("  받아들일까요? [y/n, Enter=프런트 의견] ").strip().lower()
            if not text:
                return advice
            if text in ("y", "n"):
                return text == "y"
            self.say("  y 또는 n을 누르세요.")

    # ---------- 외국인 선수 ----------

    def keep_foreign(self, team: Team, player, advice: bool) -> bool:
        x = player
        what = f"{x.hand_label} 선발" if isinstance(x, Pitcher) else POSITION_NAMES.get(x.position, "지명타자")
        self.say(f"\n■ {team.short} 외국인 재계약 — {x.name} ({what}, {x.age}세, 기량 {x.overall:.0f})")
        self.say(f"  감독 의견: {'재계약' if advice else '재계약 안 함'}")
        while True:
            text = self.ask("  재계약할까요? [y/n, Enter=감독 의견] ").strip().lower()
            if not text:
                return advice
            if text in ("y", "n"):
                return text == "y"
            self.say("  y 또는 n을 누르세요.")

    def choose_foreign(self, team: Team, kind: str, candidates: list[ForeignCandidate],
                       advice: ForeignCandidate) -> ForeignCandidate:
        def score(c: ForeignCandidate) -> float:
            return c.seen - (c.starter if kind == "B" else 0)
        ranked = sorted(candidates, key=lambda c: -score(c))[:SHOW_FOREIGN]
        if advice not in ranked:
            ranked[-1] = advice
        what = "선발 투수" if kind == "P" else "타자"
        self.say(f"\n■ {team.short} 외국인 {what} 영입 (스카우트 {team.scout.name}, 남은 후보 {len(candidates)}명)")
        self.say("  기량은 우리 스카우트가 본 값이에요. 이름은 계약할 때 정해져요.")
        for i, c in enumerate(ranked, 1):
            self.say(f"    {i:>2}) {_foreign_describe(c)}" + (" [추천]" if c is advice else ""))
        got = self._choose("  누구를 데려올까요? [번호, Enter=추천] ", len(ranked))
        return advice if got is None else ranked[int(got) - 1]

    # ---------- 감독 ----------

    def decide_manager(self, team: Team, verdict: Verdict) -> Verdict:
        m = team.head
        self.say(f"\n■ {team.name} 감독 평가")
        self.say(f"  {m.name} 감독: {m.style}, 선발 교체 {m.hook}, 대타 {m.pinch}, 작전 {m.play}, 평판 {m.reputation},"
                 f" {m.contract_end}년까지 계약")
        recent = ", ".join(f"{r['year']}년 {r['rank']}위(전력 {r['expect']}위)" for r in team.record_log[-3:])
        if recent:
            self.say(f"  최근 성적: {recent}")
        return self._verdict("감독을", verdict)

    def choose_manager(self, team: Team, pool: list[Manager]) -> Manager:
        ranked = sorted(pool, key=lambda m: -m.reputation)
        self.say(f"\n■ {team.short} 새 감독 고르기 (감독 풀, 평판 순)")
        for i, m in enumerate(ranked, 1):
            self.say(f"    {i:>2}) {m.name}  평판 {m.reputation:>2}  {m.style}  선발 교체 {m.hook}, 대타 {m.pinch}, 작전 {m.play}"
                     f"  — {FORTE_NOTE[forte(m)]}")
        got = self._choose("  누구를 데려올까요? [번호, Enter=평판 1위] ", len(ranked))
        return ranked[0] if got is None else ranked[int(got) - 1]

    # ---------- 스카우트 ----------

    def decide_scout(self, team: Team, verdict: Verdict) -> Verdict:
        s = team.scout
        since = f"{s.hired}년부터" if s.hired else "리그 시작부터"
        self.say(f"\n■ {team.name} 스카우트 평가")
        self.say(f"  {s.name} 스카우트: 전문 {s.focus}, 평판 {s.reputation}, {since}, {s.contract_end}년까지 계약")
        return self._verdict("스카우트를", verdict)

    def choose_scout(self, team: Team, pool: list[Scout]) -> Scout:
        ranked = sorted(pool, key=lambda s: -s.reputation)
        self.say(f"\n■ {team.short} 새 스카우트 고르기 (스카우트 풀, 평판 순)")
        for i, s in enumerate(ranked, 1):
            self.say(f"    {i:>2}) {s.name}  평판 {s.reputation:>2}  전문 {s.focus}")
        got = self._choose("  누구를 데려올까요? [번호, Enter=평판 1위] ", len(ranked))
        return ranked[0] if got is None else ranked[int(got) - 1]

    # ---------- 드래프트 ----------

    def choose_pick(self, turn: DraftTurn, candidates: list[Candidate]) -> Candidate:
        best = super().choose_pick(turn, candidates)
        if turn.year != self.draft_year:  # 새 드래프트: 다시 직접 지명한다
            self.draft_year, self.delegate_draft = turn.year, False
            sc = turn.team.scout
            self.say(f"\n■ {turn.year}년째 시즌 뒤 신인 드래프트 — {turn.team.name} (스카우트 {sc.name}, 전문 {sc.focus})")
            self.say("  번호로 지명, Enter = 스카우트 추천(평가 1위, 부족한 자리는 조금 높게), a = 남은 지명을 모두 스카우트에게 맡기기")
        if self.delegate_draft:
            return best
        ranked = sorted(candidates, key=lambda c: -c.grade)[:SHOW_CANDIDATES]
        need = ", ".join(f"{_key_name(k)} {n}" if n > 1 else _key_name(k) for k, n in Counter(turn.open_keys).items())
        if best not in ranked:
            ranked[-1] = best
        wants = f" · 부족한 자리(빈자리 대신): {', '.join(_key_name(k) for k in turn.needs)}" if turn.needs else ""
        self.say(f"\n  {turn.round}라운드 전체 {turn.number}순위 — 빈자리: {need}{wants}")
        for i, c in enumerate(ranked, 1):
            mark = " [추천]" if c is best else " [부족]" if c.prospect.key in turn.needs else ""
            self.say(f"    {i:>2}) {_describe(c)}{mark}")
        got = self._choose("  누구를 지명할까요? ", len(ranked), "a")
        if got == "a":
            self.delegate_draft = True
            return best
        return best if got is None else ranked[int(got) - 1]


def _key_name(key: tuple[str, str]) -> str:
    return POSITION_NAMES.get(key[1], key[1]) if key[0] == "B" else ROLE_NAMES.get(key[1], key[1]) + " 투수"


def _foreign_describe(c: ForeignCandidate) -> str:
    d = c.data
    if c.kind == "P":
        return f"{'좌완' if d['throws'] == 'L' else '우완'} 선발, {d['age']}세  본 기량 {c.seen:.1f}  — {', '.join(foreign_traits(c))}"
    pos = POSITION_NAMES.get(d["position"], "지명타자")
    mine = f"우리 주전 {c.starter:.1f}" if c.starter else "우리 주전 없음"
    return (f"{pos} ({_BATS.get(d['bats'], d['bats'])}), {d['age']}세  본 기량 {c.seen:.1f}  ({mine})"
            f"  — {', '.join(foreign_traits(c))}")


_BATS = {"R": "우타", "L": "좌타", "S": "양타"}


def _describe(c: Candidate) -> str:
    d = c.prospect.data
    school = "대졸" if d["age"] >= COLLEGE_AGE else "고졸"
    if "stuff" in d:
        kind = ("좌완" if d["throws"] == "L" else "우완") + " " + ROLE_NAMES.get(d["role"], d["role"])
    else:
        kind = f"{POSITION_NAMES.get(d['position'], d['position'])} {d['style']}"
    return (f"{d['name']}  {kind}, {school} {d['age']}세  평가 {c.grade:.1f}  본 잠재력 {c.seen_potential:.0f}"
            f"  — {c.prospect.line}")
