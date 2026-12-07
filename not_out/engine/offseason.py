"""오프시즌: 시즌이 끝난 뒤 선수단을 한 해 뒤로 넘긴다.

순서는 1) 성장·노쇠  2) 나이·연차 +1, 계약 연수 −1  3) 외국인 재계약, 은퇴·방출  4) 스토브리그(구단별 돈 결정)
5) FA 시장  6) 트레이드  7) 감독·스카우트  8) 외국인 영입  9) 보직·포지션 변경  10) 신인 드래프트  11) 1군·2군 재편.
팀 구성(포지션·역할별 인원)은 그대로 유지한다: 팀은 나간 선수와 같은 포지션·역할의 신인만 지명하고,
FA는 같은 자리의 빈자리를 채우거나 같은 자리의 가장 약한 선수를 내보내고 들어온다.
"""

import math
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .awards import honor_awards, war_table
from .hall import add_season, farewell
from .club import (FA_LEVELS, FUNDS_FLOOR, SALARY_CAP, ClubView, FaLook, FaMove, FreeAgent, attraction, chance, club_view,
                   finish_building, force_cuts, free_agent, open_market, pick_offer, start_expansion, update_fans)
from .finance import TICKETS, Ledger, ledgers, signed
from .fmt import ljust
from .game import POSITION_NAMES
from .salary import FOREIGN_NEW_PAY, MIN_SALARY, money, salary
from .front_office import AUTO, Candidate, DraftTurn, ForeignCandidate, FrontOffice
from .newplayer import (COLLEGE_AGE, FOREIGN_POSITIONS, amateur_line, foreign_batter, foreign_name, foreign_pitcher,
                        rookie_batter, rookie_pitcher)
from .player import FA_YEARS, Batter, Pitcher, contract_years
from .managers import ManagerChange, develop_factor, log_season, manage_managers
from .scouting import ScoutChange, log_departure, log_pick, manage_scouts, trim_log
from .team import Manager, Scout, Team

if TYPE_CHECKING:
    from .season import Season

RATING_MIN, RATING_MAX = 20, 95

# ---- 성장: 잠재력까지 남은 거리의 일부만큼 오른다 ----
GROWTH_BY_AGE = [(22, 0.34), (25, 0.28), (27, 0.20), (29, 0.10)]  # (이 나이 이하, 한 해에 좁히는 비율)
GROWTH_LUCK = 0.45  # 성장 폭의 운 (표준편차, 평균 1배)
USAGE_FLOOR = 0.6  # 거의 못 뛴 선수도 이만큼은 성장한다. 충분히 뛰면 1.2배
FULL_PA = 350  # 1군+2군 타석이 이 정도면 충분히 뛴 것
FULL_OUTS = {True: 360, False: 150}  # 선발 120이닝, 불펜 50이닝
RATING_NOISE = 1.3  # 능력치마다 해마다 생기는 작은 변동

# ---- 노쇠: 이 나이를 넘으면 해마다 더 크게 떨어진다 ----
DECLINE_AGE = 29
SPEED_DECLINE_AGE = {"빠름": 30, "보통": 27, "느림": 25}  # 주력은 이 나이가 지나면 떨어진다 (등급별)
SPEED_GROWTH = {"빠름": 0.8, "보통": 0.3, "느림": 0.0}  # 어린 선수의 한 해 주력 성장
SPEED_GROWTH_AGE = 24  # 이 나이까지 주력이 오른다
# 타자 유형별로 성장 폭을 컨택·파워·선구안에 나누는 비율. 유형마다 평균 1이다.
# 컨택형이 가장 많아서 컨택 쪽을 조금 덜 키운다: 그대로 두면 리그 컨택이 파워보다 빨리 올라 타율이 오른다
STYLE_GROWTH = {"파워형": (0.75, 1.35, 0.9), "컨택형": (1.25, 0.85, 0.9), "균형형": (0.9, 0.9, 1.2)}
DECLINE_PER_YEAR = 0.8  # 30세 0.8, 33세 3.2, 36세 5.6 (내구력 50 기준, 능력치마다 배율이 다르다)
BATTER_DECLINE = {"contact": 0.8, "power": 0.9, "eye": 0.4, "speed": 1.2, "fielding": 0.7}
PITCHER_DECLINE = {"stuff": 1.0, "control": 0.5, "stamina": 0.8}

# ---- 은퇴·방출 ----
TURNOVER = 11  # 팀마다 한 해에 나가고 들어오는 최소 인원 (KBO 신인 드래프트 11라운드)
RETIRE_AGE = 40  # 이 나이가 되면 무조건 은퇴
FARM_RETIRE_AGE = 34  # 이 나이에 2군에서 시즌을 마쳤고 1군의 가장 약한 선수보다 못하면 은퇴
FAN_NEWS = 0.02  # 팬층이 이만큼 넘게 바뀌면 구단 소식에 남긴다
PROTECTED_YEARS = 3  # 입단 후 이 연차까지는 방출하지 않는다

# ---- 드래프트 ----
POOL_FACTOR = 1.5  # 포지션마다 리그 전체 빈자리의 이만큼 대상 선수가 나온다. 지명받지 못한 선수는 사라진다
# 스카우트가 보는 값 = 실제 값 + 모든 구단이 똑같이 놓치는 부분 + 그 구단 스카우트의 오차
SHARED_POTENTIAL_NOISE = 3.0  # 누구도 알 수 없는 부분 (표준편차)
SCOUT_POTENTIAL_NOISE = 5.5  # 실력 50인 스카우트가 잠재력을 볼 때의 오차
SCOUT_OVERALL_NOISE = 2.5  # 실력 50인 스카우트가 지금 기량을 볼 때의 오차
SCOUT_SKILL_EFFECT = 0.02  # 실력 1당 오차가 줄어드는 정도. 실력 80이면 오차 0.55배, 20이면 1.8배
FOCUS_ON, FOCUS_OFF = 0.7, 1.15  # 전문 분야는 오차 0.7배, 그 밖은 1.15배
GRADE_POTENTIAL_WEIGHT = 0.7  # 평가 = 잠재력 × 0.7 + 지금 기량 × 0.3
# 부족한 자리를 고려한 지명: 구단 선수단의 자리별 인원(ROSTER_SHAPE)에서 DRAFT_DRIFT명까지는 벗어나도 된다
ROSTER_SHAPE = {("B", "C"): 6, ("B", "1B"): 3, ("B", "2B"): 5, ("B", "3B"): 4, ("B", "SS"): 3, ("B", "LF"): 4,
                ("B", "CF"): 4, ("B", "RF"): 3, ("B", "DH"): 1, ("P", "SP"): 12, ("P", "RP"): 20}
DRAFT_DRIFT = 1
NEED_STARTERS = {("B", k): 1 for k in ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")} | {("P", "SP"): 5,
                                                                                         ("P", "RP"): 4}
NEED_SHARE = 0.3  # 자리별 앞날 전력(주전감의 기량, 25세 이하는 잠재력)이 리그 아래쪽 이 비율이면 부족한 자리
NEED_AGE = 25
NEED_BONUS = 3.0  # 자동 지명: 부족한 자리 선수의 평가에 더하는 값 (한 드래프트에 자리마다 한 번)

# 1군 타자 구성 (주전 9명 + 벤치)
FIRST_TEAM_BATTERS = {"C": 2, "IF": 7, "OF": 5}

# ---- 보직·포지션 변경 (드래프트 전, 감독 판단) ----
# 타자: 자기 포지션에서 주전에 밀린 선수가 옮길 수 있는 자리의 주전보다 낫게 보이면 옮긴다
POSITION_MOVES = {"C": ("1B",), "SS": ("2B", "3B"), "2B": ("3B", "1B"), "3B": ("1B",), "CF": ("LF", "RF"),
                  "LF": ("RF",), "RF": ("LF",)}
MOVE_MARGIN = 6  # 감독이 보는 기량(능력치 합계)이 그 자리 주전보다 이만큼 이상 높아야 옮긴다
MOVE_DRIFT = 2  # 옮긴 뒤에도 두 자리 인원이 기본(ROSTER_SHAPE)에서 이만큼 안
MAX_POSITION_MOVES = 2  # 구단마다 한 해에 옮기는 타자 수
# 투수: 체력이 되는 불펜이 5선발보다 낫게 보이면 선발로, 로테이션 밖 선발이 불펜 4번째보다 낫게 보이면 불펜으로
ROLE_STAMINA = 50  # 선발로 돌릴 불펜 투수의 체력 하한
ROLE_AGE = 32  # 선발로 돌릴 불펜 투수의 나이 상한
ROLE_MARGIN = 4  # 감독이 보는 기량(구위+제구)이 이만큼 이상 높아야 바꾼다
ROLE_SETUP = 4  # 로테이션 밖 선발과 비교하는 불펜 순위

# ---- 외국인 선수: 구단마다 선발 2명·타자 1명, 1년 계약 ----
FOREIGN_SLOTS = {"P": 2, "B": 1}
FOREIGN_KEEP = 3.0  # 감독이 보는 지금 기량(평균 능력치)이 리그 1군 평균보다 이만큼 높아야 재계약한다
FOREIGN_MAX_AGE = 35  # 이 나이가 되면 재계약하지 않는다
FOREIGN_POOL = 3  # 빈자리 하나에 시장에 나오는 후보 수
FOREIGN_SCOUT_NOISE = 3.0  # 실력 50인 스카우트가 외국인 후보의 지금 기량을 볼 때의 오차 (해외 리그라 신인보다 조금 크다)
ROTATION_SIZE, BULLPEN_SIZE = 5, 9


@dataclass
class Change:
    player: Batter | Pitcher
    team: Team
    before: float
    after: float


@dataclass
class Prospect:
    data: dict  # 실제 능력치 (rookie_batter / rookie_pitcher)
    key: tuple[str, str]  # ("B", 포지션) 또는 ("P", 역할)
    line: str  # 아마추어 성적
    hidden: float = 0.0  # 모든 구단이 똑같이 잘못 보는 잠재력 오차

    @property
    def overall(self) -> float:
        d = self.data
        return (d["stuff"] + d["control"]) / 2 if "stuff" in d else (d["contact"] + d["power"] + d["eye"]) / 3


@dataclass
class Pick:
    number: int  # 전체 지명 순번
    round: int
    team: Team
    player: Batter | Pitcher
    grade: float  # 지명한 구단의 평가
    seen_potential: float  # 지명한 구단의 스카우트가 본 잠재력
    line: str


@dataclass
class OffseasonReport:
    year: int
    retired: list[tuple[Team, Batter | Pitcher]] = field(default_factory=list)
    released: list[tuple[Team, Batter | Pitcher]] = field(default_factory=list)
    rookies: list[tuple[Team, Batter | Pitcher]] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    promoted: list[tuple[Team, Batter | Pitcher]] = field(default_factory=list)  # 2군에서 새로 1군에 든 선수
    picks: list[Pick] = field(default_factory=list)  # 드래프트 지명 순서대로
    order: list[Team] = field(default_factory=list)  # 지명 순서 (그해 순위의 역순)
    pool_size: int = 0
    scout_changes: list[ScoutChange] = field(default_factory=list)
    manager_changes: list[ManagerChange] = field(default_factory=list)
    books: dict[Team, Ledger] = field(default_factory=dict)  # 지난 시즌 장부 (결산한 값)
    money_cuts: list[tuple[Team, Batter | Pitcher, int]] = field(default_factory=list)  # 연봉 정리로 내보낸 선수, 예상 연봉
    news: list[tuple[Team, str]] = field(default_factory=list)  # 구단 소식 (결산·팬층·입장권·증축·안전장치·FA)
    fa_moves: list[FaMove] = field(default_factory=list)  # FA 시장 결과 (몸값 순)
    renewed: int = 0  # 1군이 아니어서 시장에 나가지 않고 원소속 구단과 다시 계약한 FA 자격 선수
    trades: list = field(default_factory=list)  # 트레이드 (`engine/trade.py`의 Trade, 성사된 순서)
    moved: list[tuple[Team, str]] = field(default_factory=list)  # 보직·포지션 변경 (감독 판단, 드래프트 전)
    foreign_out: list[tuple[Team, Batter | Pitcher]] = field(default_factory=list)  # 재계약하지 않은 외국인 선수
    foreign_in: list[tuple[Team, Batter | Pitcher, float]] = field(default_factory=list)  # 새 외국인 선수, 스카우트가 본 기량
    hall: list[dict] = field(default_factory=list)  # 명예의 전당에 들어간 선수 (`engine/hall.py`)
    retired_numbers: list[tuple[Team, int, str]] = field(default_factory=list)  # 영구결번 (구단, 번호, 이름)

    def traded_in(self, team: Team) -> set:
        """이번 오프시즌 트레이드로 이 구단에 온 선수."""
        return {x for tr in self.trades for t, x in ((tr.a, tr.y), (tr.b, tr.x)) if t is team}

    def news_of(self, team: Team) -> list[str]:
        return [text for t, text in self.news if t is team]

    def format(self) -> str:
        def who(t: Team, x: Batter | Pitcher) -> str:
            kind = x.position if isinstance(x, Batter) else x.role
            return f"{x.name}({t.short} {kind} {x.age}세 기량 {x.overall:.0f})"

        out = [f"■ {self.year}년 오프시즌",
               f"  은퇴 {len(self.retired)}명, 방출 {len(self.released)}명, 신인 {len(self.rookies)}명,"
               f" 2군에서 1군으로 {len(self.promoted)}명"]
        best = sorted(self.retired, key=lambda tx: -tx[1].overall)[:5]
        if best:
            out.append("  [주요 은퇴] " + ", ".join(who(t, x) for t, x in best))
        up = sorted(self.changes, key=lambda c: c.before - c.after)[:5]
        out.append("  [크게 성장] " + ", ".join(f"{c.player.name}({c.team.short} {c.player.age}세 {c.before:.0f}→{c.after:.0f})" for c in up))
        down = sorted(self.changes, key=lambda c: c.after - c.before)[:5]
        out.append("  [크게 하락] " + ", ".join(f"{c.player.name}({c.team.short} {c.player.age}세 {c.before:.0f}→{c.after:.0f})" for c in down))
        for t, x, pay in self.money_cuts:
            out.append(f"  [연봉 정리] {who(t, x)} 예상 연봉 {money(pay)}")
        if self.foreign_in:
            out.append(f"  [외국인 선수] 재계약하지 않음 {len(self.foreign_out)}명, 새로 영입 {len(self.foreign_in)}명")
            for t, x, seen in self.foreign_in:
                out.append(f"    {who(t, x)} 스카우트가 본 기량 {seen:.0f}")
        if self.hall:
            out.append(f"  [명예의 전당] {len(self.hall)}명")
            for h in self.hall:
                out.append(f"    {h['name']} ({h['team']}, {h['seasons']}시즌, 리그 WAR {h['war']:.1f}, MVP {h['mvp']},"
                           f" 골든글러브 {h['gg']}, 점수 {h['score']:.1f})")
        if self.retired_numbers:
            out.append("  [영구결번] " + ", ".join(f"{t.short} {n}번 {name}" for t, n, name in self.retired_numbers))
        if self.fa_moves:
            moved = [m for m in self.fa_moves if m.moved]
            gone = [m for m in self.fa_moves if m.team is None]
            out.append(f"  [FA 시장] {len(self.fa_moves)}명 — 이적 {len(moved)}, 잔류"
                       f" {len(self.fa_moves) - len(moved) - len(gone)}, 미계약 {len(gone)}."
                       f" 계약금 {money(sum(m.bonus for m in self.fa_moves))},"
                       f" 보상금 {money(sum(m.compensation for m in self.fa_moves))}."
                       f" 2군 FA 자격 선수 {self.renewed}명은 원소속 구단과 재계약")
            for m in moved:
                out.append("    " + m.text())
        if self.trades:
            cash = sum(abs(tr.cash) for tr in self.trades)
            out.append(f"  [트레이드] {len(self.trades)}건, 현금 " + (money(cash) if cash else "없음"))
            for tr in self.trades:
                out.append(f"    {tr.text()}" + (f" ({tr.kind})" if tr.kind != "자동" else ""))
        for t in self.order or list(self.books):
            if self.news_of(t):
                out.append(f"  [구단 소식] {t.short} — " + " · ".join(self.news_of(t)))
        for c in self.manager_changes:
            out.append(("  [감독 교체] " if c.new else "  [감독 재계약] ") + c.text())
        for c in self.scout_changes:
            out.append(("  [스카우트 교체] " if c.new else "  [스카우트 재계약] ") + c.text())
        if self.picks:
            out.append(f"  [신인 드래프트] 대상 {self.pool_size}명 중 {len(self.picks)}명 지명."
                       f" 지명 순서(그해 순위의 역순): {' → '.join(t.short for t in self.order)}")
            for k in self.picks:
                if k.round > 1:
                    break
                x = k.player
                kind = x.position if isinstance(x, Batter) else f"{x.hand_label} {x.role}"
                school = "대졸" if x.age >= COLLEGE_AGE else "고졸"
                out.append(f"    1라운드 {k.number:>2}순위 {ljust(k.team.short, 9)}{x.name} ({kind}, {school} {x.age}세)"
                           f"  스카우트 {k.team.scout.skill}  본 잠재력 {k.seen_potential:.0f} / 실제 {x.potential}"
                           f"  기량 {x.overall:.0f}  — {k.line}")
            late = max((k for k in self.picks if k.round >= 4), key=lambda k: k.player.potential, default=None)
            if late:
                out.append(f"    하위 라운드의 숨은 재능: {late.round}라운드 {late.team.short} {late.player.name}"
                           f" (스카우트 {late.team.scout.skill}, 본 잠재력 {late.seen_potential:.0f}, 실제 {late.player.potential})")
        return "\n".join(out)


def _clamp(v: float) -> int:
    return max(RATING_MIN, min(RATING_MAX, round(v)))


def growth_rate(age: int) -> float:
    return next((rate for limit, rate in GROWTH_BY_AGE if age <= limit), 0.0)


def develop(x: Batter | Pitcher, usage: float, rng: random.Random, coaching: float = 1.0) -> None:
    """한 해의 성장과 노쇠. usage: 0~1, 그 시즌에 얼마나 뛰었는지. coaching: 감독의 육성 능력에 따른 배율."""
    if x.potential <= 0:
        x.potential = round(x.overall)
    gap = max(0.0, x.potential - x.overall)
    luck = max(0.0, min(2.2, rng.gauss(1.0, GROWTH_LUCK)))
    gain = gap * growth_rate(x.age) * (USAGE_FLOOR + (1.2 - USAGE_FLOOR) * usage) * luck * coaching
    aging = DECLINE_PER_YEAR * (1.3 - 0.6 * x.durability / 100)  # 내구력이 낮으면 더 빨리 늙는다
    old = max(0, x.age - DECLINE_AGE) * aging

    def step(attr: str, grow: float, weight: float, years_old: float = old) -> None:
        loss = max(0.0, rng.gauss(years_old * weight, 1.0)) if years_old > 0 else 0.0
        setattr(x, attr, _clamp(getattr(x, attr) + grow + rng.gauss(0, RATING_NOISE) - loss))

    if isinstance(x, Batter):
        for attr, share in zip(("contact", "power", "eye"), STYLE_GROWTH[x.style]):
            step(attr, gain * share, BATTER_DECLINE[attr])
        step("fielding", gain * 0.6, BATTER_DECLINE["fielding"])
        speed_up = SPEED_GROWTH[x.legs] if x.age <= SPEED_GROWTH_AGE else 0.0
        step("speed", speed_up, BATTER_DECLINE["speed"], max(0, x.age - SPEED_DECLINE_AGE[x.legs]) * aging)
    else:
        for attr in ("stuff", "control"):
            step(attr, gain, PITCHER_DECLINE[attr])
        step("stamina", 0.0, PITCHER_DECLINE["stamina"])


def future_value(x: Batter | Pitcher) -> float:
    """구단이 선수를 남길지 볼 때의 가치: 지금 기량 + 더 오를 여지 − 나이."""
    room = max(0.0, x.potential - x.overall)
    belief = 0.6 if x.age <= 25 else 0.3 if x.age <= 27 else 0.0
    return x.overall + room * belief - 0.8 * max(0, x.age - 27)


def _usage(x: Batter | Pitcher, season: "Season") -> float:
    if isinstance(x, Batter):
        return min(1.0, (season.batting[x].pa + season.farm_batting[x].pa) / FULL_PA)
    return min(1.0, (season.pitching[x].outs + season.farm_pitching[x].outs) / FULL_OUTS[x.is_starter])


def _domestic_pay(team: Team, level: float) -> int:
    return sum(salary(x, level) for x in team.org_batters + team.org_pitchers if not x.foreign)


def _role_fits(team: Team, roles: dict[Pitcher, str], level: float | None) -> bool:
    """보직을 roles대로 바꿔도 국내 연봉 총액이 상한 안이거나 줄어드는지. level이 없으면 따지지 않는다.
    스토브리그·FA·트레이드가 상한을 따진 뒤에 보직을 바꾸므로, 연봉이 오르는 보직 변경(불펜 → 선발 등)이
    상한을 넘기지 않게 한다."""
    if level is None:
        return True
    before = _domestic_pay(team, level)
    old = {p: p.role for p in roles}
    for p, role in roles.items():
        p.role = role
    after = _domestic_pay(team, level)
    for p, role in old.items():
        p.role = role
    return after <= before or after <= SALARY_CAP


def rebuild_roster(team: Team, level: float | None = None) -> None:
    """기량 순으로 1군 28명을 다시 뽑는다. 나머지는 2군.
    level(연봉을 매길 리그 수준)이 있으면 새 마무리 때문에 국내 연봉 총액이 상한을 넘지 않게 고른다."""
    batters = team.org_batters
    left = list(batters)
    slots = team.slot_positions
    picked: list[Batter | None] = [None] * len(slots)
    for i, pos in enumerate(slots):  # 자리마다 그 포지션 선수 중 감독 평가가 가장 높은 선수
        fits = [b for b in left if b.position == pos != "DH"]
        if fits:
            picked[i] = max(fits, key=lambda b: team.judged_value(b, pos))
            left.remove(picked[i])
    for i in range(len(slots)):  # 지명타자와 맞는 선수가 없는 자리: 같은 그룹에서 타격이 가장 좋은 선수
        if picked[i] is None:
            picked[i] = max((b for b in left if b.group == team.slot_group(i)), key=lambda b: b.value)
            left.remove(picked[i])
    starters: list[Batter] = picked  # type: ignore[assignment]
    bench: list[Batter] = []
    for group, n in FIRST_TEAM_BATTERS.items():
        have = sum(1 for b in starters if b.group == group)
        pool = sorted((b for b in left if b.group == group), key=lambda b: -b.value)
        bench += pool[:max(0, n - have)]
    team.starters, team.bench = starters, bench
    team.farm_batters = [b for b in batters if b not in starters and b not in bench]
    team.lineup, team.bench_today = list(starters), list(bench)

    pitchers = team.org_pitchers
    sp = sorted((p for p in pitchers if p.is_starter), key=lambda p: -team.judged_pitcher(p))
    rp = sorted((p for p in pitchers if not p.is_starter), key=lambda p: -team.judged_pitcher(p))
    closer = next((p for p in rp[:3] if p.role == "CL"), None)  # 기존 마무리가 아직 상위권이면 그대로
    if closer is None:
        closer = next((c for c in rp if _role_fits(team, {p: "CL" if p is c else "RP" for p in rp}, level)), rp[0])
    for p in rp:
        p.role = "CL" if p is closer else "RP"
    pen = [p for p in rp if p is not closer][:BULLPEN_SIZE - 1] + [closer]
    team.rotation, team.bullpen = sp[:ROTATION_SIZE], pen
    team.rotation_order = list(team.rotation)
    team.farm_pitchers = [p for p in pitchers if p not in team.rotation and p not in pen]


def _count(team: Team, key: tuple[str, str]) -> int:
    return sum(_vacancy_key(x) == key for x in team.org_batters + team.org_pitchers)


def _room(team: Team, src: tuple[str, str], dst: tuple[str, str]) -> bool:
    """한 명을 src에서 dst로 옮겨도 두 자리 인원이 기본 ± MOVE_DRIFT 안인지."""
    return (_count(team, src) - 1 >= ROSTER_SHAPE[src] - MOVE_DRIFT
            and _count(team, dst) + 1 <= ROSTER_SHAPE[dst] + MOVE_DRIFT)


def change_positions(team: Team, level: float | None = None) -> list[str]:
    """감독이 보직과 포지션을 바꾼다. 바꾼 내용을 문장으로 돌려준다. 난수는 쓰지 않는다.
    level(연봉을 매길 리그 수준)이 있으면 국내 연봉 총액이 상한을 넘게 되는 불펜 → 선발은 하지 않는다."""
    out: list[str] = []
    for _ in range(MAX_POSITION_MOVES):
        best_at = {pos: max((team.judged_value(b, pos) for b in team.org_batters if b.position == pos), default=0.0)
                   for kind, pos in ROSTER_SHAPE if kind == "B"}
        moves = []
        for b in team.org_batters:
            if b.position not in POSITION_MOVES or team.judged_value(b, b.position) >= best_at[b.position]:
                continue  # 자기 자리의 주전감이면 그대로
            for to in POSITION_MOVES[b.position]:
                if b.throws == "L" and to in ("2B", "3B", "SS", "C"):
                    continue
                gain = team.judged_value(b, to) - best_at[to]
                if gain >= MOVE_MARGIN and _room(team, ("B", b.position), ("B", to)):
                    moves.append((gain, b.pid, b, to))
        if not moves:
            break
        _, _, b, to = max(moves, key=lambda m: (m[0], -m[1]))
        out.append(f"포지션 변경 {b.name} {POSITION_NAMES[b.position]}→{POSITION_NAMES[to]}")
        b.position = to
    sp = sorted((p for p in team.org_pitchers if p.is_starter), key=lambda p: (-team.judged_pitcher(p), p.pid))
    rp = sorted((p for p in team.org_pitchers if not p.is_starter), key=lambda p: (-team.judged_pitcher(p), p.pid))
    if len(sp) >= ROTATION_SIZE:
        fifth = team.judged_pitcher(sp[ROTATION_SIZE - 1])
        up = next((p for p in rp if p.stamina >= ROLE_STAMINA and p.age <= ROLE_AGE
                   and team.judged_pitcher(p) >= fifth + ROLE_MARGIN and _role_fits(team, {p: "SP"}, level)), None)
        if up is not None and _room(team, ("P", "RP"), ("P", "SP")):
            out.append(f"보직 변경 {up.name} 불펜→선발")
            up.role = "SP"
            rp.remove(up)
            sp = sorted(sp + [up], key=lambda p: (-team.judged_pitcher(p), p.pid))
    if len(rp) >= ROLE_SETUP:
        setup = team.judged_pitcher(rp[ROLE_SETUP - 1])
        down = next((p for p in sp[ROTATION_SIZE:] if team.judged_pitcher(p) >= setup + ROLE_MARGIN), None)
        if down is not None and _room(team, ("P", "SP"), ("P", "RP")):
            out.append(f"보직 변경 {down.name} 선발→불펜")
            down.role = "RP"
    return out


def foreign_kind(x: Batter | Pitcher) -> str:
    return "B" if isinstance(x, Batter) else "P"


def keep_foreign(team: Team, x: Batter | Pitcher, level: float) -> bool:
    """감독이 외국인 선수와 재계약할지 (난수 없이): 나이가 많지 않고, 감독이 보는 지금 기량이 리그 1군 평균보다
    FOREIGN_KEEP 이상 높으면. 잔고가 0 아래(빚)면 새 선수 연봉 상한(4억)보다 비싼 재계약은 하지 않는다."""
    seen = x.overall + team.misjudge(x) / (3 if isinstance(x, Batter) else 2)
    if team.funds < 0 and salary(x, level) > FOREIGN_NEW_PAY:
        return False
    return x.age < FOREIGN_MAX_AGE and seen >= level + FOREIGN_KEEP


def foreign_openings(team: Team) -> list[str]:
    """채워야 할 외국인 자리 ("P" 선발 / "B" 타자)."""
    have = [foreign_kind(x) for x in team.org_batters + team.org_pitchers if x.foreign]
    return [k for k, n in FOREIGN_SLOTS.items() for _ in range(n - have.count(k))]


def sign_foreigners(order: list[Team], openings: dict[Team, list[str]], rng: random.Random, used: set[str],
                    level: float, report: OffseasonReport, offices: dict[str, FrontOffice] | None = None) -> None:
    """외국인 시장: 빈자리마다 후보 FOREIGN_POOL명이 나오고, 지명 순서대로 한 명씩 데려온다.
    자동은 선발이면 스카우트가 본 기량이 가장 높은 후보, 타자면 그 포지션 주전보다 가장 많이 나아 보이는 후보
    (`FrontOffice.choose_foreign`). 새 선수는 2군에 넣고 1군은 재편 때 다시 뽑는다."""
    offices = offices or {}
    need = [k for t in order for k in openings[t]]
    if not need:
        return
    spots, weights = list(FOREIGN_POSITIONS), list(FOREIGN_POSITIONS.values())
    pool: list[dict] = []
    for k in need:  # 후보 이름은 임시로 붙이고, 데려온 선수에게만 리그에 없는 이름을 다시 붙인다
        for _ in range(FOREIGN_POOL):
            pool.append(foreign_pitcher(rng, set(), level) if k == "P"
                        else foreign_batter(rng, rng.choices(spots, weights=weights, k=1)[0], set(), level))
    views = {t: [rng.gauss(0, FOREIGN_SCOUT_NOISE * scout_error(t.scout, ("P" if "stuff" in d else "B", "")))
                 for d in pool] for t in order}

    def seen(t: Team, i: int) -> float:
        d = pool[i]
        true = (d["stuff"] + d["control"]) / 2 if "stuff" in d else (d["contact"] + d["power"] + d["eye"]) / 3
        return true + views[t][i]

    left = list(range(len(pool)))
    while any(openings[t] for t in order):
        for team in order:
            if not openings[team]:
                continue
            kind = openings[team][0]
            fits = [i for i in left if ("stuff" in pool[i]) == (kind == "P")]

            def best_at(pos: str) -> float:
                return max((team.judged_value(b, pos) for b in team.org_batters if b.position == pos), default=0.0)

            if kind == "P":
                i = max(fits, key=lambda i: seen(team, i))
            else:
                i = max(fits, key=lambda i: 3 * seen(team, i) - best_at(pool[i]["position"]))
            office = offices.get(team.short)
            if office is not None:
                cands = [ForeignCandidate(j, kind, pool[j], seen(team, j),
                                          best_at(pool[j]["position"]) / 3 if kind == "B" else 0.0) for j in fits]
                advice = next(c for c in cands if c.id == i)
                got = office.choose_foreign(team, kind, cands, advice)
                i = got.id if got.id in fits else i
            left.remove(i)
            openings[team].pop(0)
            data = dict(pool[i], name=foreign_name(rng, used))
            x: Batter | Pitcher = Pitcher(**data) if kind == "P" else Batter(**data)
            (team.farm_pitchers if kind == "P" else team.farm_batters).append(x)
            report.foreign_in.append((team, x, seen(team, i)))
            what = f"{x.hand_label} 선발" if isinstance(x, Pitcher) else POSITION_NAMES.get(x.position, "지명타자")
            report.news.append((team, f"외국인 영입 {x.name} ({what}, {x.age}세, 연봉 {money(salary(x, level))})"))


def _vacancy_key(x: Batter | Pitcher) -> tuple[str, str]:
    return ("B", x.position) if isinstance(x, Batter) else ("P", "SP" if x.is_starter else "RP")


def make_pool(needs: list[tuple[str, str]], rng: random.Random, used: set[str]) -> list[Prospect]:
    """그해 드래프트 대상 선수. 리그 전체 빈자리보다 넉넉하게, 포지션 비율은 빈자리에 맞춘다."""
    counts: dict[tuple[str, str], int] = {}
    for key in needs:
        counts[key] = counts.get(key, 0) + 1
    pool = []
    for key, n in counts.items():
        for _ in range(int(n * POOL_FACTOR) + 1):
            d = rookie_batter(rng, key[1], used) if key[0] == "B" else rookie_pitcher(rng, key[1], used)
            p = Prospect(d, key, amateur_line(rng, d), rng.gauss(0, SHARED_POTENTIAL_NOISE))
            pool.append(p)
    return pool


def scout_error(scout: Scout, key: tuple[str, str]) -> float:
    """이 스카우트가 이 유형의 선수를 볼 때의 오차 배율 (1.0이 실력 50, 전문 분야 없음)."""
    mult = math.exp((50 - scout.skill) * SCOUT_SKILL_EFFECT)
    if scout.focus != "균형":
        mult *= FOCUS_ON if (scout.focus == "투수") == (key[0] == "P") else FOCUS_OFF
    return mult


def scout_view(scout: Scout, p: Prospect, rng: random.Random) -> tuple[float, float]:
    """스카우트가 본 (잠재력, 평가). 한 선수에 대한 평가는 드래프트 내내 바뀌지 않는다."""
    mult = scout_error(scout, p.key)
    seen_potential = p.data["potential"] + p.hidden + rng.gauss(0, SCOUT_POTENTIAL_NOISE * mult)
    seen_overall = p.overall + rng.gauss(0, SCOUT_OVERALL_NOISE * mult)
    return seen_potential, GRADE_POTENTIAL_WEIGHT * seen_potential + (1 - GRADE_POTENTIAL_WEIGHT) * seen_overall


def _future(x: Batter | Pitcher) -> float:
    return max(x.overall, x.potential) if x.age <= NEED_AGE else x.overall


def draft_needs(teams: list[Team], vacancies: dict[Team, list[tuple[str, str]]]) -> dict[Team, list[tuple[str, str]]]:
    """구단마다 부족한 자리: 앞날 전력이 리그 아래쪽(NEED_SHARE)인 자리, 빈자리를 채워도 인원이 모자란 자리."""
    score: dict[tuple[str, str], dict[Team, float]] = {}
    for key, n in NEED_STARTERS.items():
        for t in teams:
            vals = sorted((_future(x) for x in t.org_batters + t.org_pitchers if _vacancy_key(x) == key), reverse=True)
            vals = (vals + [0.0] * n)[:n]
            score.setdefault(key, {})[t] = sum(vals) / n
    low = max(1, round(len(teams) * NEED_SHARE))
    out: dict[Team, list[tuple[str, str]]] = {t: [] for t in teams}
    for key, by_team in score.items():
        for t in sorted(teams, key=lambda t: by_team[t])[:low]:
            out[t].append(key)
    for t in teams:
        for key, want in ROSTER_SHAPE.items():
            if _projected(t, vacancies[t], key) < want and key not in out[t]:
                out[t].append(key)
    return out


def _projected(team: Team, open_keys: list[tuple[str, str]], key: tuple[str, str]) -> int:
    """빈자리를 다 채웠을 때 그 자리 인원."""
    return sum(_vacancy_key(x) == key for x in team.org_batters + team.org_pitchers) + open_keys.count(key)


def _swap_for(team: Team, open_keys: list[tuple[str, str]], key: tuple[str, str]) -> tuple[str, str] | None:
    """부족한 자리 key를 빈자리 대신 지명할 때 내줄 빈자리 (인원이 가장 남는 자리). 못 바꾸면 None."""
    if key in open_keys:
        return key
    if key not in ROSTER_SHAPE or _projected(team, open_keys, key) + 1 > ROSTER_SHAPE[key] + DRAFT_DRIFT:
        return None
    spare = [(v, _projected(team, open_keys, v) - ROSTER_SHAPE.get(v, 0)) for v in dict.fromkeys(open_keys)]
    spare = [(v, extra) for v, extra in spare if v in ROSTER_SHAPE and extra - 1 >= -DRAFT_DRIFT]
    if not spare:
        return None
    return max(spare, key=lambda ve: ve[1])[0]


def run_draft(order: list[Team], vacancies: dict[Team, list[tuple[str, str]]], rng: random.Random,
              used: set[str], year: int, report: OffseasonReport,
              offices: dict[str, FrontOffice] | None = None) -> None:
    """order 순서로 라운드마다 한 명씩, 팀의 빈자리가 다 찰 때까지 지명한다.
    offices: 구단 약칭별 결정 주체. 없는 구단은 스카우트의 평가 1위를 지명한다."""
    offices = offices or {}
    needs = draft_needs(order, vacancies)
    # 부족한 자리로 지명해도 다른 구단의 빈자리 몫이 모자라지 않게, 부족한 자리 수만큼 대상 선수를 더 만든다
    pool = make_pool([k for v in vacancies.values() for k in v] + [k for v in needs.values() for k in v], rng, used)
    report.pool_size, report.order = len(pool), list(order)
    views = {t: {id(p): scout_view(t.scout, p, rng) for p in pool} for t in order}
    number, rnd = 0, 0
    while any(vacancies[t] for t in order):
        rnd += 1
        for team in order:
            open_keys = vacancies[team]
            if not open_keys:
                continue
            view = views[team]
            wants = [k for k in needs[team] if _swap_for(team, open_keys, k) is not None]
            fits = [Candidate(p, *view[id(p)]) for p in pool if p.key in open_keys or p.key in wants]
            turn = DraftTurn(team, year, rnd, number + 1, list(open_keys), list(wants))
            chosen = offices.get(team.short, AUTO).choose_pick(turn, fits)
            pick = chosen.prospect
            if not any(c.prospect is pick for c in fits):
                raise ValueError(f"{team.short}: 빈자리에 맞지 않거나 이미 지명된 선수 ({pick.data['name']})")
            if pick.key in needs[team]:
                needs[team].remove(pick.key)
            open_keys.remove(_swap_for(team, open_keys, pick.key))
            pool.remove(pick)
            number += 1
            data = dict(pick.data, draft_year=year, draft_pick=number)
            if pick.key[0] == "B":
                player: Batter | Pitcher = Batter(**data)
                team.farm_batters.append(player)
            else:
                player = Pitcher(**data)
                team.farm_pitchers.append(player)
            seen, grade = view[id(pick)]
            report.picks.append(Pick(number, rnd, team, player, grade, seen, pick.line))
            log_pick(team, year, number, rnd, seen)
            report.rookies.append((team, player))


def _settle(team: Team, season: "Season", book: Ledger, report: OffseasonReport) -> None:
    """결산·증축 완공·팬층 변화 (`engine/club.py`)."""
    team.funds += book.profit
    report.news.append((team, f"결산 {signed(book.profit)} (수입 {money(book.income)}, 지출 {money(book.spending)})"
                               f" → 잔고 {signed(team.funds)}"))
    done = finish_building(team)
    if done:
        report.news.append((team, done))
    delta = update_fans(team, season)
    if abs(delta) >= FAN_NEWS:
        report.news.append((team, f"팬층 {'늘었다' if delta > 0 else '줄었다'} ({delta:+.2f}, 지금 {team.fans:+.2f})"))


def _stove_league(team: Team, season: "Season", book: Ledger, players: list[Batter | Pitcher], vacancies: int,
                  office: FrontOffice, report: OffseasonReport, leaving: list[Batter | Pitcher],
                  foreign: list[Batter | Pitcher]) -> tuple[ClubView, list[tuple[Batter | Pitcher, int]]]:
    """연봉 정리·입장권 가격·증축 결정. 돈 사정과, 내보낼 선수와 그 예상 연봉을 돌려준다.
    leaving(FA 시장에 나갈 선수)은 남는다고 보고 연봉에 세되 정리 대상에서는 뺀다.
    foreign(재계약한 외국인 선수)의 연봉과 새로 데려올 외국인의 연봉은 쓸 수 있는 돈에서 먼저 뺀다."""
    level = season.talent_level
    spend = sum(salary(x, level) for x in foreign) + FOREIGN_NEW_PAY * (sum(FOREIGN_SLOTS.values()) - len(foreign))
    view = club_view(team, season, book, players, vacancies, leaving=leaving, foreign=spend)
    # 남아 있는 선수만 (은퇴·방출된 선수와 FA 시장에 나갈 선수는 뺀다)
    chosen = [x for x in office.trim_payroll(team, view) if x in view.pay and x not in view.leaving]
    out = force_cuts(view, list(dict.fromkeys(chosen)))
    if view.must_cut:
        report.news.append((team, f"안전장치: {view.cut_reason} — 연봉 정리 {len(out)}명"))
    ticket = office.choose_ticket(team, view)
    if ticket in TICKETS and ticket != team.ticket:
        report.news.append((team, f"입장권 가격 {team.ticket} → {ticket}"))
        team.ticket = ticket
    if view.can_expand and office.decide_expansion(team, view):
        report.news.append((team, start_expansion(team)))
    return view, [(x, view.pay[x]) for x in out]


def _remove(team: Team, x: Batter | Pitcher) -> None:
    for group in (team.starters, team.bench, team.farm_batters, team.rotation, team.bullpen, team.farm_pitchers):
        if x in group:
            group.remove(x)


def _fa_look(team: Team, fa: FreeAgent, view: ClubView, open_keys: list[tuple[str, str]],
             signed: set) -> FaLook | None:
    """이 구단이 이 FA를 데려올 수 있으면 그 계산을, 없으면 None.
    자리: 같은 자리의 빈자리가 있으면 채우고, 없으면 같은 자리에서 가장 약한 국내 선수(입단 4년차부터, 이번 시장에서
    계약한 선수 빼고)를 내보낸다. 그 선수가 FA보다 낫거나 없으면 못 데려온다.
    돈: 연봉 총액 상한 안이고, 계약금 없음 조건의 보상금을 내도 잔고가 바닥(−100억) 위여야 한다.
    잔고가 이미 바닥 아래면 쓸 수 있는 돈 안에서만 데려온다 (안전장치와 같은 기준)."""
    if fa.released and team is fa.origin:
        return None
    drop = None
    if fa.key not in open_keys:
        same = [y for y in team.org_batters + team.org_pitchers
                if _vacancy_key(y) == fa.key and y not in signed and y.pro_years > PROTECTED_YEARS and not y.foreign]
        if not same:
            return None
        drop = min(same, key=future_value)
        if drop.overall >= fa.player.overall:
            return None
    payroll = view.payroll + fa.salary - (view.pay[drop] if drop is not None else MIN_SALARY)
    if payroll > SALARY_CAP or (view.funds < FUNDS_FLOOR and payroll > view.limit):
        return None
    play = chance(team, fa)
    look = FaLook(team, fa, view, payroll, drop, play, attraction(team, fa, play))
    return look if look.affordable("없음") else None


def _ask_offers(order: list[Team], fa: FreeAgent, market: list[FreeAgent], views: dict[Team, ClubView],
                vacancies: dict[Team, list[tuple[str, str]]], signed: set,
                offices: dict[str, FrontOffice]) -> list[tuple[FaLook, str]]:
    """구단마다 이 FA에게 낼 조건을 묻는다 (데려올 수 있는 구단만)."""
    levels = list(FA_LEVELS)
    offers: list[tuple[FaLook, str]] = []
    for team in order:
        look = _fa_look(team, fa, views[team], vacancies[team], signed)
        if look is None:
            continue
        level = offices.get(team.short, AUTO).offer_fa(team, look, market)
        if level is None:
            continue
        if level not in FA_LEVELS:
            raise ValueError(f"{team.short}: FA 계약금 단계는 {', '.join(levels)} 중 하나 ({level})")
        while not look.affordable(level):  # 낼 수 없으면 한 단계씩 낮춘다 ("없음"은 _fa_look에서 확인했다)
            level = levels[levels.index(level) - 1]
        offers.append((look, level))
    return offers


def _free_agency(order: list[Team], pool: list[FreeAgent], views: dict[Team, ClubView],
                 vacancies: dict[Team, list[tuple[str, str]]], offices: dict[str, FrontOffice],
                 report: OffseasonReport) -> None:
    """FA 시장: 몸값이 높은 선수부터 한 명씩, 지명 순서(그해 순위의 역순)로 구단마다 조건을 묻고 선수가 한 곳을 고른다.
    아무 구단도 조건을 내지 않았는데 보상금이 걸린 선수면 보상금 없이 한 번 더 묻는다.
    계약하면 그 구단의 2군에 넣고(1군은 마지막에 다시 뽑는다), 빈자리를 하나 쓰거나 같은 자리 선수를 내보낸다."""
    for team in order:
        open_market(views[team])
    market = sorted(pool, key=lambda f: -f.value)
    signed: set = set()
    stays: dict[Team, list[str]] = {}  # 잔류한 선수는 구단마다 한 줄로 모아 소식에 남긴다
    for fa in market:
        x = fa.player
        offers = _ask_offers(order, fa, market, views, vacancies, signed, offices)
        if not offers and fa.has_compensation:
            fa.waived = True
            offers = _ask_offers(order, fa, market, views, vacancies, signed, offices)
        got = pick_offer(offers)
        if got is None:
            report.fa_moves.append(FaMove(x, fa.origin, None, released=fa.released))
            if not fa.released:
                if x.draft_year:
                    log_departure(fa.origin, x)
                report.news.append((fa.origin, f"FA {x.name} 미계약 — 리그를 떠남"))
            continue
        look, level = got
        team, view = look.team, look.view
        bonus, comp = fa.bonus(level), look.compensation
        team.funds -= bonus + comp
        view.funds -= bonus + comp
        if comp:
            fa.origin.funds += comp
            views[fa.origin].funds += comp
        if look.drop is None:
            vacancies[team].remove(fa.key)
            view.rookies -= 1
        else:
            d = look.drop
            _remove(team, d)
            del view.pay[d]
            report.released.append((team, d))
            if d.draft_year:
                log_departure(team, d)
        view.pay[x] = fa.salary
        (team.farm_batters if isinstance(x, Batter) else team.farm_pitchers).append(x)
        x.contract = fa.years
        signed.add(x)
        move = FaMove(x, fa.origin, team, level, bonus, comp, fa.salary, fa.years, fa.released, len(offers))
        report.fa_moves.append(move)
        deal = f"{move.years}년 연봉 {money(move.salary)}" + (f", 계약금 {money(bonus)}" if bonus else "")
        if not move.moved:
            stays.setdefault(team, []).append(f"{x.name}({move.years}년" + (f" 계약금 {money(bonus)}" if bonus else "") + ")")
            continue
        if not fa.released and x.draft_year:
            log_departure(fa.origin, x)
        dropped = f", {look.drop.name} 방출" if look.drop is not None else ""
        report.news.append((team, f"FA {x.name} 영입 — {fa.origin.short}에서 ({deal}"
                                  + (f", 보상금 {money(comp)}" if comp else "") + f"{dropped})"))
        if not fa.released:
            report.news.append((fa.origin, f"FA {x.name} {team.short}로 이적" + (f" — 보상금 +{money(comp)}" if comp else "")))
    for team in order:
        if team in stays:
            report.news.append((team, "FA 잔류 " + ", ".join(stays[team])))


@dataclass
class OffseasonState:
    """오프시즌 중간 상태: FA 시장까지 마친 뒤 트레이드 → 감독·스카우트 → 드래프트로 넘길 것."""
    teams: list[Team]
    season: "Season"
    rng: random.Random
    year: int
    scout_pool: list[Scout]
    manager_pool: list[Manager]
    offices: dict[str, FrontOffice]
    report: OffseasonReport
    order: list[Team]  # 지명 순서 (그해 순위의 역순)
    vacancies: dict[Team, list[tuple[str, str]]]
    views: dict[Team, ClubView]
    was_first: dict[Team, set]
    used: set[str]
    player_done: bool = False  # 플레이어 구단의 트레이드를 화면에서 이미 마쳤는지 (GUI)
    desk: object = None  # 트레이드 창구 (`engine/trade.py`의 TradeDesk, 처음 열 때 만든다)


def run_offseason(teams: list[Team], season: "Season", rng: random.Random, year: int,
                  scout_pool: list[Scout] | None = None, manager_pool: list[Manager] | None = None,
                  expect: dict[Team, int] | None = None,
                  offices: dict[str, FrontOffice] | None = None) -> OffseasonReport:
    """expect: 시즌 전 전력 순위 (감독 평가에 쓴다). 없으면 실제 순위와 같다고 본다.
    offices: 구단 약칭별 결정 주체 (`engine/front_office.py`). 없는 구단은 컴퓨터가 자동으로 정한다.
    start_offseason(FA 시장까지) → trade_window(트레이드) → finish_offseason(감독·스카우트·드래프트·재편)."""
    from .trade import trade_window
    state = start_offseason(teams, season, rng, year, scout_pool, manager_pool, expect, offices)
    trade_window(state)
    return finish_offseason(state)


def start_offseason(teams: list[Team], season: "Season", rng: random.Random, year: int,
                    scout_pool: list[Scout] | None = None, manager_pool: list[Manager] | None = None,
                    expect: dict[Team, int] | None = None,
                    offices: dict[str, FrontOffice] | None = None) -> OffseasonState:
    """결산·성장·은퇴·방출·스토브리그·FA 시장까지. 화면은 여기서 멈춰 트레이드를 받은 뒤 finish_offseason을 부른다."""
    report = OffseasonReport(year)
    offices = offices or {}
    books = report.books = ledgers(season)  # 오프시즌에 입장권·관중석이 바뀌기 전에 결산한다
    scout_pool = scout_pool if scout_pool is not None else []
    manager_pool = manager_pool if manager_pool is not None else []
    used = ({x.name for t in teams for x in t.org_batters + t.org_pitchers} | {t.scout.name for t in teams}
            | {t.head.name for t in teams} | {s.name for s in scout_pool} | {m.name for m in manager_pool})
    ranked = season.ranked()
    for rank, st in enumerate(ranked, 1):
        log_season(st.team, year, rank, (expect or {}).get(st.team, rank), st.w)
    was_first: dict[Team, set] = {}
    vacancies: dict[Team, list[tuple[str, str]]] = {}
    war = war_table(season)
    honors = {c.title: c for c in honor_awards(season, 1)}
    mvp = honors["MVP"].winner.player if honors["MVP"].winner else None
    gloves = {r.player for r in honors["골든글러브"].rows}
    fa_pool: list[FreeAgent] = []
    views: dict[Team, ClubView] = {}
    for team in teams:
        _settle(team, season, books[team], report)
        first = was_first[team] = set(team.batters) | set(team.all_pitchers)
        players: list[Batter | Pitcher] = team.org_batters + team.org_pitchers
        for x in players:  # 1군 기록을 쌓는다 (신인왕 자격), 지난해 연봉·WAR을 적어 둔다 (다음 연봉)
            if isinstance(x, Batter):
                x.first_pa += season.batting[x].pa if x in season.batting else 0
            else:
                x.first_outs += season.pitching[x].outs if x in season.pitching else 0
            x.last_war = round(war.get(x, 0.0), 2)
            x.last_salary = season.payrolls[team].pay.get(x, 0) if team in season.payrolls else 0
            if x in war:  # 1군에서 뛴 시즌: 리그 경력에 더한다 (`engine/hall.py`)
                add_season(x, team, war[x], x is mvp, x in gloves)
        for x in players:
            before = x.overall
            develop(x, _usage(x, season), rng, develop_factor(team))
            x.age += 1
            x.pro_years += 1
            if x.contract > 0:
                x.contract -= 1
            report.changes.append(Change(x, team, before, x.overall))

        # 외국인 선수: 1년 계약이 끝나면 감독이 재계약할지 정한다. 국내 선수의 은퇴·방출·FA·연봉 정리와는 따로 간다
        office = offices.get(team.short, AUTO)
        for x in [x for x in players if x.foreign]:
            if office.keep_foreign(team, x, keep_foreign(team, x, season.talent_level)):
                x.contract = 1
            else:
                _remove(team, x)
                report.foreign_out.append((team, x))
                report.news.append((team, f"외국인 {x.name} 재계약 안 함 ({x.age}세 기량 {x.overall:.0f})"))
        foreign = [x for x in players if x.foreign and (team, x) not in report.foreign_out]
        players = [x for x in players if not x.foreign]
        gone: list[Batter | Pitcher] = []
        # 1군에서 가장 약한 타자·투수: 2군에 있던 노장이 이보다 못하면 은퇴한다
        floor = {Batter: min(b.overall for b in team.batters), Pitcher: min(p.overall for p in team.all_pitchers)}
        for x in players:
            fading = x.age >= FARM_RETIRE_AGE and x not in first and x.overall <= floor[type(x)]
            if x.age >= RETIRE_AGE or fading:
                gone.append(x)
                report.retired.append((team, x))
        cuts = sorted((x for x in players if x not in gone and x not in first and x.pro_years > PROTECTED_YEARS),
                      key=future_value)
        for x in cuts[:max(0, TURNOVER - len(gone))]:
            gone.append(x)
            report.released.append((team, x))
        # 계약이 끝난 FA 자격 선수: 그 시즌 1군이었으면 시장에 나가고, 아니면 원소속 구단과 다시 계약한다
        leaving = []
        for x in players:
            if x not in gone and x.pro_years >= FA_YEARS and x.contract == 0:
                if x in first:
                    leaving.append(x)
                else:
                    x.contract = contract_years(x.age)
                    report.renewed += 1
        level = season.talent_level
        fa_pool += [free_agent(x, team, level) for x in leaving]
        view, money_out = _stove_league(team, season, books[team], [x for x in players if x not in gone],
                                        len(gone), offices.get(team.short, AUTO), report, leaving, foreign)
        views[team] = view
        for x, pay in money_out:
            gone.append(x)
            report.released.append((team, x))
            report.money_cuts.append((team, x, pay))
            fa_pool.append(free_agent(x, team, level, released=True))
        for x in gone:
            if x.draft_year:
                log_departure(team, x)
        for x in gone + leaving:
            _remove(team, x)
        vacancies[team] = [_vacancy_key(x) for x in gone + leaving]

    # FA 시장 (그해 순위가 낮은 팀부터 묻는다)
    order = [s.team for s in reversed(ranked)]
    _free_agency(order, fa_pool, views, vacancies, offices, report)
    # 리그를 떠나는 선수 (은퇴, FA 미계약): 명예의 전당과 영구결번
    for x in [x for _, x in report.retired] + [m.player for m in report.fa_moves if m.team is None]:
        hall, numbers = farewell(x, season.year, teams)
        if hall is not None:
            report.hall.append(hall)
            home = next((t for t in teams if t.short == hall["team"]), None)
            if home is not None:
                report.news.append((home, f"명예의 전당 헌액 {x.name} (리그 WAR {hall['war']:.1f})"))
        for t, n in numbers:
            report.retired_numbers.append((t, n, x.name))
            report.news.append((t, f"영구결번 {n}번 {x.name}"))
    return OffseasonState(teams, season, rng, year, scout_pool, manager_pool, offices, report, order, vacancies,
                          views, was_first, used)


def finish_offseason(state: OffseasonState) -> OffseasonReport:
    """감독·스카우트 평가와 교체, 외국인 영입, 보직·포지션 변경, 신인 드래프트(그해 순위가 낮은 팀부터), 1군·2군 재편."""
    teams, rng, year, offices, report = state.teams, state.rng, state.year, state.offices, state.report
    order, vacancies, used, was_first = state.order, state.vacancies, state.used, state.was_first
    manager_pool, scout_pool = state.manager_pool, state.scout_pool
    report.manager_changes = manage_managers(order, manager_pool, rng, used, year, offices)
    report.scout_changes = manage_scouts(teams, order, scout_pool, rng, used, year, offices)
    sign_foreigners(order, {t: foreign_openings(t) for t in order}, rng, used, state.season.talent_level, report,
                    offices)
    for team in order:
        for text in change_positions(team, state.season.talent_level):
            report.news.append((team, text))
            report.moved.append((team, text))
    run_draft(order, vacancies, rng, used, year, report, offices)
    for team in teams:
        trim_log(team, year)

    for team in teams:
        rebuild_roster(team, state.season.talent_level)
        now_first = set(team.batters) | set(team.all_pitchers)
        # FA·트레이드로 온 선수는 2군에서 올라온 게 아니다
        joined = ({m.player for m in report.fa_moves if m.team is team} | report.traded_in(team)
                  | {x for t, x, _ in report.foreign_in if t is team})
        report.promoted += [(team, x) for x in now_first if x not in was_first[team] and x not in joined]
    return report
