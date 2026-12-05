"""구단 분석 보고서: 자리별 전력 등급, 내년 위험, 올라올 유망주, 프런트 추천 전략.

화면의 오프시즌 첫 화면과 스토브리그·트레이드의 "팀 분석" 탭이 읽는다. 실제 능력치로 따진다 (스카우트 능력과 무관).
시즌이 끝난 뒤(오프시즌 전, `before=True`)에도, 오프시즌 중간(성장·노쇠·FA 시장 뒤, `before=False`)에도 부를 수 있다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean

from .club import ClubView, chance, fa_due
from .offseason import RETIRE_AGE
from .player import Batter, Pitcher
from .salary import money
from .team import Team

SPOT_NAMES = {"C": "포수", "1B": "1루수", "2B": "2루수", "3B": "3루수", "SS": "유격수", "LF": "좌익수",
              "CF": "중견수", "RF": "우익수", "DH": "지명타자", "SP": "선발", "RP": "불펜"}
PITCHER_SPOTS = {"SP": 5, "RP": 4}  # 투수 자리의 주전 수 (FA 출전 기회와 같은 값)
GRADE_SHARE = 0.3  # 리그 위쪽 이 비율은 강함, 아래쪽 이 비율은 약함 (10구단이면 3위까지 / 8위부터)
DECLINE_RISK_AGE = 33  # 다음 시즌 이 나이 이상인 주전은 하락 위험 (노쇠 폭 0.8 × (나이 − 29)가 3을 넘는다)
OVERPAID_RISK = 10000  # 몸값이 기량에 비해 이만큼(1억) 넘게 비싸면 몸값 부담
PROSPECT_AGE = 25  # 이 나이 이하의 2군·백업만 유망주로 본다
PROSPECT_ROOM = 3  # 잠재력이 지금 기량보다 이만큼은 높아야 유망주
NEEDS_SHOWN = 3  # 추천 전략에 적는 보강 자리 수
NEEDS_MAX = 4  # 보강 표시를 다는 자리 수 (약한 팀은 거의 모든 자리가 약해서 급한 자리만)
WEIGHTS = {"bat": 0.5, "SP": 0.3, "RP": 0.2}  # 종합 전력: 타선 · 선발 · 불펜 비중
RICH = 100000  # 다음 시즌 여유가 이만큼(10억) 넘으면 FA로 보강하라고 권한다


@dataclass
class Spot:
    """한 자리 (타자 포지션 하나, 또는 선발·불펜)."""
    key: str  # C, 1B, ... DH, SP, RP
    players: list[Batter | Pitcher]  # 주전 (타자 1명, 선발 5명, 불펜 4명. 그 자리 선수가 없으면 비어 있다)
    score: float  # 주전 평균 기량 (없으면 0)
    league: float  # 리그 같은 자리의 평균
    rank: int  # 리그 순위 (1이 가장 강함)
    teams: int
    war: float  # 주전의 WAR 합 (시즌 직후면 이번 시즌, 오프시즌 중이면 지난 시즌 기록)
    risks: list[str] = field(default_factory=list)  # "홍길동 계약 끝(FA)" 같은 내년 위험
    leaving: bool = False  # 주전이 떠날 수 있다 (FA·은퇴)
    prospects: list[Batter | Pitcher] = field(default_factory=list)  # 이 자리를 이어받을 만한 유망주
    need: bool = False

    @property
    def name(self) -> str:
        return SPOT_NAMES.get(self.key, self.key)

    @property
    def grade(self) -> str:
        if not self.players:
            return "없음"
        top = max(1, round(self.teams * GRADE_SHARE))
        return "강함" if self.rank <= top else "약함" if self.rank > self.teams - top else "보통"

    @property
    def diff(self) -> float:
        return self.score - self.league


@dataclass
class TeamReport:
    team: Team
    spots: list[Spot]
    ranks: dict[str, int]  # 종합 / 타선 / 선발 / 불펜 리그 순위
    teams: int
    room: int | None  # 다음 시즌 연봉 여유 (쓸 수 있는 돈 − 예상 연봉, 음수면 적자). 모르면 None
    funds: int
    strategy: list[str]

    @property
    def needs(self) -> list[Spot]:
        """보강할 자리, 급한 순서."""
        return sorted((s for s in self.spots if s.need), key=_urgency)

    def spot_of(self, x: Batter | Pitcher) -> Spot | None:
        key = x.position if isinstance(x, Batter) else "SP" if x.is_starter else "RP"
        return next((s for s in self.spots if s.key == key), None)

    def wanted(self, x: Batter | Pitcher) -> bool:
        """이 선수(FA·트레이드 대상)가 보강할 자리를 메울 수 있는지: 그 자리가 필요하고 지금 주전보다 낫다."""
        s = self.spot_of(x)
        if s is None or not s.need:
            return False
        return not s.players or x.overall > min(p.overall for p in s.players)

    def fit(self, x: Batter | Pitcher) -> str:
        """우리 구단에 오면: 주전 / 경쟁 / 백업."""
        play = chance(self.team, x)
        return "주전" if play >= 1 else "경쟁" if play > 0 else "백업"


def _urgency(s: Spot) -> tuple:
    return (bool(s.players), -s.rank, s.diff)


def _lineup(team: Team) -> dict[str, list[Batter | Pitcher]]:
    """자리별 주전: 타자는 타순 수비 위치마다 그 포지션의 가장 나은 선수 (지명타자는 없으면 남은 타자 중 가장 나은 선수),
    투수는 선발·불펜 기량 상위."""
    out: dict[str, list[Batter | Pitcher]] = {}
    used: set[Batter] = set()
    slots = sorted(team.slot_positions, key=lambda p: p == "DH")  # 지명타자는 맨 나중에
    for pos in slots:
        same = [b for b in team.org_batters if b.position == pos and b not in used]
        if not same and pos == "DH":
            same = [b for b in team.org_batters if b not in used]
        if same:
            b = max(same, key=lambda b: b.overall)
            used.add(b)
            out.setdefault(pos, []).append(b)
        else:
            out.setdefault(pos, [])
    for key, n in PITCHER_SPOTS.items():
        pool = [p for p in team.org_pitchers if p.is_starter == (key == "SP")]
        out[key] = sorted(pool, key=lambda p: -p.overall)[:n]
    return out


def _score(players: list) -> float:
    return mean(x.overall for x in players) if players else 0.0


def _rank(value: float, values: list[float]) -> int:
    return 1 + sum(1 for v in values if v > value + 1e-9)


def team_report(team: Team, teams: list[Team], view: ClubView | None = None, war: dict | None = None,
                before: bool = True) -> TeamReport:
    """team의 분석 보고서. view가 있으면 돈 사정(여유·몸값 부담)도 본다. war가 없으면 선수의 지난 시즌 WAR을 쓴다.
    before: 오프시즌 전 (나이·연차를 넘기기 전)이면 True."""
    lineups = {t: _lineup(t) for t in teams}
    mine = lineups[team]
    starters = {x for xs in mine.values() for x in xs}
    keys = [k for k in SPOT_NAMES if k in team.slot_positions or k in PITCHER_SPOTS]
    spots: list[Spot] = []
    for key in keys:
        players = mine.get(key, [])
        values = [_score(lineups[t].get(key, [])) for t in teams]
        score = _score(players)
        spot = Spot(key, players, score, mean(values), _rank(score, values), len(teams),
                    sum(war.get(x, 0.0) if war is not None else x.last_war for x in players))
        _risks(spot, view, before)
        spot.prospects = _prospects(team, key, players, starters)
        spot.need = (spot.grade in ("약함", "없음")
                     or (spot.leaving and not spot.prospects and spot.grade != "강함"))
        spots.append(spot)
    for s in sorted((s for s in spots if s.need), key=_urgency)[NEEDS_MAX:]:
        s.need = False

    league = {k: mean(_score(lineups[u].get(k, [])) for u in teams)
              for k in {p for u in teams for p in u.slot_positions} | set(PITCHER_SPOTS)}

    def power(t: Team) -> dict[str, float]:
        """자리마다 리그 평균과의 차이: 타선은 타순 자리 평균, 종합은 WEIGHTS로 섞는다."""
        diffs = {"bat": mean(_score(lineups[t].get(k, [])) - league[k] for k in t.slot_positions)}
        for k in PITCHER_SPOTS:
            diffs[k] = _score(lineups[t][k]) - league[k]
        diffs["all"] = sum(WEIGHTS[k] * diffs[k] for k in WEIGHTS)
        return diffs

    powers = {t: power(t) for t in teams}
    ranks = {k: _rank(powers[team][k], [powers[t][k] for t in teams]) for k in ("all", "bat", "SP", "RP")}
    room = view.limit - view.payroll if view is not None else None
    funds = view.funds if view is not None else team.funds
    report = TeamReport(team, spots, ranks, len(teams), room, funds, [])
    report.strategy = _strategy(report)
    return report


def _risks(spot: Spot, view: ClubView | None, before: bool) -> None:
    for x in spot.players:
        age = x.age + 1 if before else x.age  # 다음 시즌 나이
        parts = []
        if before and age >= RETIRE_AGE:
            parts.append(f"은퇴({age}세)")
        elif before and fa_due(x):
            parts.append("계약 끝(FA)")
        if parts:
            spot.leaving = True
        elif age >= DECLINE_RISK_AGE:
            parts.append(f"{age}세 하락")
        if not spot.leaving and view is not None and x in view.pay and view.overpaid(x) >= OVERPAID_RISK:
            parts.append(f"몸값 {money(view.pay[x])}")
        if parts:
            spot.risks.append(f"{x.name} " + "·".join(parts))


def _prospects(team: Team, key: str, players: list, starters: set) -> list[Batter | Pitcher]:
    if key == "DH":
        return []  # 지명타자는 누구나 칠 수 있어서 따로 보지 않는다
    if key in PITCHER_SPOTS:
        pool = [p for p in team.org_pitchers if p.is_starter == (key == "SP")]
    else:
        pool = [b for b in team.org_batters if b.position == key]
    bar = min((x.overall for x in players), default=0.0)
    young = [x for x in pool if x not in starters and x.age <= PROSPECT_AGE
             and x.potential - x.overall >= PROSPECT_ROOM and x.potential > bar]
    return sorted(young, key=lambda x: -x.potential)[:2]


def _strategy(r: TeamReport) -> list[str]:
    n, ranks = r.teams, r.ranks
    lines = [f"전력 리그 {ranks['all']}위 (타선 {ranks['bat']}위 · 선발 {ranks['SP']}위 · 불펜 {ranks['RP']}위)"]
    needs = r.needs[:NEEDS_SHOWN]
    if needs:
        lines.append("보강할 자리: " + ", ".join(s.name for s in needs))
    else:
        lines.append("크게 빈 자리는 없어요. 떠날 선수만 붙잡으면 돼요")
    if r.room is not None:
        if r.funds < 0 and r.room < 0:
            lines.append(f"돈: 다음 시즌 적자 약 {money(-r.room)}, 잔고 −{money(-r.funds)} — 몸값 부담 선수를 정리하고, "
                         "보강은 트레이드나 유망주로 해요")
        elif r.room < 0:
            lines.append(f"돈: 다음 시즌 적자 약 {money(-r.room)} — 큰 FA는 어렵고, 트레이드로 메우는 게 나아요")
        elif r.room < RICH:
            lines.append(f"돈: 다음 시즌 여유 약 {money(r.room)} — FA는 한 명 정도, 나머지는 트레이드로 메워요")
        else:
            lines.append(f"돈: 다음 시즌 여유 약 {money(r.room)} — FA 시장에서 보강할 수 있어요")
    young = sum(1 for s in r.spots for x in s.prospects if x.potential >= s.league)  # 리그 평균 주전감
    top = max(1, round(n * GRADE_SHARE))
    rich = r.room is not None and r.room >= RICH
    if ranks["all"] <= top and r.room is not None and r.room < 0:
        lines.append("방향: 우승 도전 — 주전은 지키고, 비싼 백업이나 하락할 고참을 정리해 돈을 맞춰요")
    elif ranks["all"] <= top:
        lines.append("방향: 우승 도전 — 약한 자리 하나를 메우고 주전을 지켜요")
    elif ranks["all"] > n - top:
        if rich:
            lines.append("방향: 재건 — 남는 돈으로 FA를 데려와 급한 자리를 메우고, 유망주는 2군에서 키워요")
        elif young >= 3:
            lines.append(f"방향: 육성 — 주전감 유망주 {young}명에게 자리를 주고 돈을 아껴요")
        else:
            lines.append("방향: 재건 — 나이 든 비싼 선수를 정리하고 젊은 선수를 트레이드로 모아요")
    else:
        lines.append("방향: 중위권 — 보강할 자리부터 채우면 가을야구를 노릴 수 있어요")
    return lines


def format_report(r: TeamReport) -> str:
    """터미널용 글 보고서."""
    out = [f"{r.team.name} 팀 분석", *("  " + x for x in r.strategy), ""]
    for s in r.spots:
        who = ", ".join(f"{x.name} {x.overall:.0f}" for x in s.players[:2]) or "없음"
        if len(s.players) > 2:
            who += f" 외 {len(s.players) - 2}명"
        mark = " *보강" if s.need else ""
        out.append(f"  {s.name:<4} {s.grade} {s.rank}위 ({s.diff:+.1f}) WAR {s.war:.1f} · {who}{mark}")
        if s.risks:
            out.append("      위험: " + ", ".join(s.risks))
        if s.prospects:
            out.append("      유망주: " + ", ".join(f"{x.name} {x.age}세 {x.overall:.0f}→{x.potential}" for x in s.prospects))
    return "\n".join(out)
