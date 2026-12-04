"""터미널에서 한 구단의 오프시즌 결정을 직접 내린다 (`uv run main.py --league --team 호크스`).

엔진의 `FrontOffice`(자동 판단)를 이어받아 감독·스카우트 평가와 드래프트 지명을 묻는다.
아무것도 입력하지 않고 Enter를 누르면 자동 판단(프런트 의견, 평판 1위, 스카우트 평가 1위)을 따른다.
플레이어에게는 구단이 아는 값만 보여 준다: 감독의 육성·운영 능력, 스카우트의 실력, 신인의 실제 잠재력은 감춘다.
"""

from collections import Counter
from typing import Callable

from engine.front_office import EXPIRE, FIRE, KEEP, RENEW, Candidate, DraftTurn, FrontOffice, Verdict
from engine.game import POSITION_NAMES
from engine.newplayer import COLLEGE_AGE
from engine.team import Manager, Scout, Team

SHOW_CANDIDATES = 10  # 지명 차례마다 보여 주는 후보 수 (스카우트 평가 순)
ROLE_NAMES = {"SP": "선발", "RP": "불펜"}


class ConsoleOffice(FrontOffice):
    def __init__(self, ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> None:
        self.ask, self.say = ask, say
        self.delegate_draft = False  # 이번 드래프트의 남은 지명을 스카우트에게 맡겼는지
        self.draft_year = 0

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
            self.say(f"    {i:>2}) {m.name}  평판 {m.reputation:>2}  {m.style}  선발 교체 {m.hook}, 대타 {m.pinch}, 작전 {m.play}")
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
            self.say("  번호로 지명, Enter = 스카우트 추천(평가 1위), a = 남은 지명을 모두 스카우트에게 맡기기")
        if self.delegate_draft:
            return best
        ranked = sorted(candidates, key=lambda c: -c.grade)[:SHOW_CANDIDATES]
        need = ", ".join(f"{_key_name(k)} {n}" if n > 1 else _key_name(k) for k, n in Counter(turn.open_keys).items())
        self.say(f"\n  {turn.round}라운드 전체 {turn.number}순위 — 빈자리: {need}")
        for i, c in enumerate(ranked, 1):
            self.say(f"    {i:>2}) {_describe(c)}")
        got = self._choose("  누구를 지명할까요? ", len(ranked), "a")
        if got == "a":
            self.delegate_draft = True
            return best
        return best if got is None else ranked[int(got) - 1]


def _key_name(key: tuple[str, str]) -> str:
    return POSITION_NAMES.get(key[1], key[1]) if key[0] == "B" else ROLE_NAMES.get(key[1], key[1]) + " 투수"


def _describe(c: Candidate) -> str:
    d = c.prospect.data
    school = "대졸" if d["age"] >= COLLEGE_AGE else "고졸"
    if "stuff" in d:
        kind = ("좌완" if d["throws"] == "L" else "우완") + " " + ROLE_NAMES.get(d["role"], d["role"])
    else:
        kind = f"{POSITION_NAMES.get(d['position'], d['position'])} {d['style']}"
    return (f"{d['name']}  {kind}, {school} {d['age']}세  평가 {c.grade:.1f}  본 잠재력 {c.seen_potential:.0f}"
            f"  — {c.prospect.line}")
