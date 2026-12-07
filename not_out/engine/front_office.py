"""구단 프런트: 오프시즌에 구단이 내리는 결정.

오프시즌의 결정 자리는 열두 곳이다.
1) 감독: 평가 결과(유임·재계약·해임·만료)를 따를지
2) 새 감독: 감독 풀에서 누구를 데려올지
3) 스카우트: 평가 결과를 따를지, 새 스카우트로 누구를 데려올지
4) 신인 드래프트: 차례마다 누구를 지명할지
5) 연봉 정리: 고액 선수를 내보낼지 (`engine/club.py`)
6) 입장권 가격: 할인·보통·인상
7) 구장 증축: 잔고로 관중석을 늘릴지
8) FA: 시장에 나온 선수마다 조건(계약금 단계)을 낼지 (`engine/club.py`)
9) 트레이드 제안: 다른 구단에 선수 1:1 + 현금을 제안할지 (`engine/trade.py`)
10) 받은 트레이드: 컴퓨터 구단의 제안을 받아들일지
11) 외국인 재계약: 1년 계약이 끝난 외국인 선수와 다시 계약할지
12) 외국인 영입: 빈 외국인 자리에 시장의 후보 중 누구를 데려올지

`FrontOffice`는 컴퓨터 구단의 자동 판단이다. 플레이어가 맡은 구단은 이 클래스를 이어받아 원하는 자리만
바꿔 끼운다 (`League.offices`, `run_offseason(offices=...)`). 이 모듈의 메서드는 난수를 쓰지 않는다:
결정을 바꿔도 다른 구단의 결과나 난수 순서가 흔들리지 않게 하려는 것이다.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .team import Manager, Scout, Team

if TYPE_CHECKING:
    from .club import ClubView, FaLook, FreeAgent
    from .offseason import Prospect
    from .trade import TradeDesk, TradeOffer

# 평가 결과. 계약 기간 중이면 "유임" 또는 "해임", 계약이 끝났으면 "재계약" 또는 "만료"(결별)
KEEP, RENEW, FIRE, EXPIRE = "유임", "재계약", "해임", "만료"
PLAYER_REASON = "구단 결정"  # 플레이어가 평가 결과를 뒤집었을 때 남기는 사유


@dataclass
class Verdict:
    """프런트가 감독·스카우트를 평가한 결과."""
    verdict: str  # 유임 / 재계약 / 해임 / 만료
    reason: str  # 사유 (유임이면 빈 문자열일 수 있다)
    expired: bool  # 계약이 이번 해로 끝나는지

    @property
    def leaves(self) -> bool:
        return self.verdict in (FIRE, EXPIRE)


@dataclass
class Candidate:
    """드래프트에서 지명할 수 있는 선수와 우리 스카우트의 보고서."""
    prospect: "Prospect"
    seen_potential: float  # 우리 스카우트가 본 잠재력
    grade: float  # 우리 스카우트의 평가 (잠재력 × 0.7 + 지금 기량 × 0.3)


@dataclass
class DraftTurn:
    """지명 차례 하나."""
    team: Team
    year: int
    round: int
    number: int  # 전체 지명 순번 (이번 차례가 몇 번째인지)
    open_keys: list[tuple[str, str]]  # 아직 채우지 못한 빈자리 (나간 선수의 포지션·역할)
    needs: list[tuple[str, str]] = field(default_factory=list)  # 부족한 자리 (빈자리 대신 지명할 수 있다)


@dataclass
class ForeignCandidate:
    """외국인 시장의 후보와 우리 스카우트의 보고서. 이름은 계약할 때 붙는다."""
    id: int  # 이번 시장의 후보 번호 (답을 저장할 때 쓴다)
    kind: str  # "P" 선발 / "B" 타자
    data: dict  # 능력치 (실제 값이라 화면에는 seen만 보여 준다)
    seen: float  # 우리 스카우트가 본 지금 기량 (평균 능력치)
    starter: float = 0.0  # 타자: 그 포지션 우리 구단 최고 선수를 감독이 보는 기량 (평균 능력치, 없으면 0)

    @property
    def position(self) -> str:
        return "SP" if self.kind == "P" else self.data["position"]


def foreign_traits(c: ForeignCandidate) -> list[str]:
    """스카우트 보고서에 적히는 후보의 특징 (짧은 말 몇 개). 기량 숫자는 스카우트 눈이라 틀릴 수 있지만
    어떤 유형인지와 몸 상태는 그대로 적힌다. 같은 기량이면 팀에 맞는 유형을 고를 거리."""
    d = c.data
    out = []
    if c.kind == "P":
        gap = d["stuff"] - d["control"]
        out.append("구위형 (삼진이 많고 볼넷도 있음)" if gap >= 5 else "제구형 (볼넷이 적고 맞혀 잡음)" if gap <= -5
                   else "구위·제구 균형")
        if d["stamina"] >= 69:
            out.append("이닝을 길게 던짐")
        elif d["stamina"] <= 59:
            out.append("이닝이 짧음")
    else:
        out.append({"파워형": "장타형", "컨택형": "정교한 타격"}.get(d.get("style", ""), "타격 균형"))
        if d["eye"] >= max(d["contact"], d["power"]):
            out.append("선구안이 좋음")
        if d.get("legs") == "빠름":
            out.append("발이 빠름")
        elif d.get("legs") == "느림":
            out.append("발이 느림")
        if d["position"] != "DH":
            out.append("수비 좋음" if d["fielding"] >= 58 else "수비 불안" if d["fielding"] <= 42 else "수비 보통")
    if d["durability"] >= 63:
        out.append("몸이 튼튼함")
    elif d["durability"] <= 37:
        out.append("부상이 잦았음")
    return out


class FrontOffice:
    """컴퓨터 구단의 자동 판단. 메서드를 바꿔 끼우면 그 결정만 달라진다."""

    def decide_manager(self, team: Team, verdict: Verdict) -> Verdict:
        """감독 평가 결과를 받아 최종 결정을 돌려준다. 자동은 평가를 그대로 따른다."""
        return verdict

    def choose_manager(self, team: Team, pool: list[Manager]) -> Manager:
        """새 감독. pool에는 지금 데려올 수 있는 사람만 있다. 자동은 평판 1위."""
        return max(pool, key=lambda m: m.reputation)

    def decide_scout(self, team: Team, verdict: Verdict) -> Verdict:
        """스카우트 평가 결과를 받아 최종 결정을 돌려준다. 자동은 평가를 그대로 따른다."""
        return verdict

    def choose_scout(self, team: Team, pool: list[Scout]) -> Scout:
        """새 스카우트. 자동은 평판 1위."""
        return max(pool, key=lambda s: s.reputation)

    def choose_pick(self, turn: DraftTurn, candidates: list[Candidate]) -> Candidate:
        """이번 차례에 지명할 선수. candidates는 빈자리나 부족한 자리(turn.needs)에 맞는 선수뿐이다.
        자동은 우리 스카우트의 평가에 부족한 자리면 NEED_BONUS를 더해 1위."""
        from .offseason import NEED_BONUS
        return max(candidates, key=lambda c: c.grade + (NEED_BONUS if c.prospect.key in turn.needs else 0))

    def trim_payroll(self, team: Team, view: "ClubView") -> list:
        """내보낼 선수 (보통 view.candidates()의 고액 선수, 남아 있는 선수면 누구든). 자동은 예상 적자일 때
        몸값보다 처지는 선수를 3명까지.
        안전장치(view.must_cut)에 걸렸는데 모자라면 엔진이 정리 대상 순서대로 더 내보낸다."""
        from .club import auto_trim
        return auto_trim(view)

    def choose_ticket(self, team: Team, view: "ClubView") -> str:
        """다음 시즌 입장권 가격 (할인·보통·인상). 자동은 지난 시즌 점유율로 정한다."""
        from .club import auto_ticket
        return auto_ticket(view)

    def decide_expansion(self, team: Team, view: "ClubView") -> bool:
        """관중석 증축을 시작할지 (view.can_expand일 때만 묻는다). 자동은 잔고가 넉넉하고 관중이 찰 때."""
        from .club import auto_expand
        return auto_expand(view)

    def offer_fa(self, team: Team, look: "FaLook", market: list["FreeAgent"]) -> str | None:
        """FA 한 명에게 낼 계약금 단계 ("없음"·"보통"·"높음"), 내지 않으면 None. market은 이번 시장의 FA 전체
        (몸값 순, 이 순서대로 한 명씩 계약한다). 엔진은 자리·총액 상한·잔고 한도(−100억)를 넘지 않는 구단에만 묻고,
        고른 단계의 계약금을 낼 수 없으면 낼 수 있는 단계로 낮춘다. 자동은 주전으로 쓸 선수에게, 잔고가 넉넉한 만큼."""
        from .club import auto_offer
        return auto_offer(look)

    def keep_foreign(self, team: Team, player, advice: bool) -> bool:
        """1년 계약이 끝난 외국인 선수와 재계약할지. advice는 감독의 판단 (나이·기량·잔고). 자동은 그대로 따른다."""
        return advice

    def choose_foreign(self, team: Team, kind: str, candidates: list[ForeignCandidate],
                       advice: ForeignCandidate) -> ForeignCandidate:
        """빈 외국인 자리(kind: "P" 선발 / "B" 타자)에 데려올 후보. candidates는 아직 남은 그 종류 후보 전체.
        자동(advice)은 선발이면 스카우트가 본 기량 1위, 타자면 그 포지션 주전보다 가장 많이 나아 보이는 후보."""
        return advice

    def propose_trades(self, team: Team, desk: "TradeDesk") -> None:
        """플레이어 구단이 트레이드를 제안하는 자리: desk.propose(TradeOffer(...))로 내고 결과를 받는다.
        자동은 제안하지 않는다 (컴퓨터 구단끼리의 거래는 창구가 따로 찾는다)."""

    def answer_trade(self, team: Team, offer: "TradeOffer", desk: "TradeDesk") -> bool:
        """컴퓨터 구단이 낸 제안(team은 offer.b)을 받아들일지. 자동은 우리 구단이 보는 이득이 0.5억 넘을 때."""
        from .trade import MARGIN
        return desk.gain(team, offer) > MARGIN


AUTO = FrontOffice()


def overruled(before: Verdict, after: Verdict) -> Verdict:
    """결정이 평가와 다른데 사유를 따로 적지 않았으면 "구단 결정"으로 남긴다."""
    if after.verdict == before.verdict or after.reason != before.reason:
        return after
    return Verdict(after.verdict, PLAYER_REASON, after.expired)
