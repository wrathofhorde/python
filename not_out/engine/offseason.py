"""오프시즌: 시즌이 끝난 뒤 선수단을 한 해 뒤로 넘긴다.

순서는 1) 성장·노쇠  2) 나이·연차 +1  3) 은퇴·방출  4) 신인 드래프트  5) 1군·2군 재편.
팀 구성(포지션·역할별 인원)은 그대로 유지한다: 팀은 나간 선수와 같은 포지션·역할의 신인만 지명한다.
"""

import math
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .awards import war_table
from .club import club_view, finish_building, force_cuts, start_expansion, update_fans
from .finance import TICKETS, Ledger, ledgers, signed
from .fmt import ljust
from .salary import money
from .front_office import AUTO, Candidate, DraftTurn, FrontOffice
from .newplayer import COLLEGE_AGE, amateur_line, rookie_batter, rookie_pitcher
from .player import Batter, Pitcher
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

# 1군 타자 구성 (주전 9명 + 벤치)
FIRST_TEAM_BATTERS = {"C": 2, "IF": 7, "OF": 5}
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
    news: list[tuple[Team, str]] = field(default_factory=list)  # 구단 소식 (결산·팬층·입장권·증축·안전장치)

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


def rebuild_roster(team: Team) -> None:
    """기량 순으로 1군 28명을 다시 뽑는다. 나머지는 2군."""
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
    closer = next((p for p in rp[:3] if p.role == "CL"), rp[0])  # 기존 마무리가 아직 상위권이면 그대로
    for p in rp:
        p.role = "CL" if p is closer else "RP"
    pen = [p for p in rp if p is not closer][:BULLPEN_SIZE - 1] + [closer]
    team.rotation, team.bullpen = sp[:ROTATION_SIZE], pen
    team.rotation_order = list(team.rotation)
    team.farm_pitchers = [p for p in pitchers if p not in team.rotation and p not in pen]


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


def run_draft(order: list[Team], vacancies: dict[Team, list[tuple[str, str]]], rng: random.Random,
              used: set[str], year: int, report: OffseasonReport,
              offices: dict[str, FrontOffice] | None = None) -> None:
    """order 순서로 라운드마다 한 명씩, 팀의 빈자리가 다 찰 때까지 지명한다.
    offices: 구단 약칭별 결정 주체. 없는 구단은 스카우트의 평가 1위를 지명한다."""
    offices = offices or {}
    pool = make_pool([k for v in vacancies.values() for k in v], rng, used)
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
            fits = [Candidate(p, *view[id(p)]) for p in pool if p.key in open_keys]
            turn = DraftTurn(team, year, rnd, number + 1, list(open_keys))
            chosen = offices.get(team.short, AUTO).choose_pick(turn, fits)
            pick = chosen.prospect
            if not any(c.prospect is pick for c in fits):
                raise ValueError(f"{team.short}: 빈자리에 맞지 않거나 이미 지명된 선수 ({pick.data['name']})")
            pool.remove(pick)
            open_keys.remove(pick.key)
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
                  office: FrontOffice, report: OffseasonReport) -> list[tuple[Batter | Pitcher, int]]:
    """연봉 정리·입장권 가격·증축 결정. 내보낼 선수와 그 예상 연봉을 돌려준다."""
    view = club_view(team, season, book, players, vacancies)
    chosen = [x for x in office.trim_payroll(team, view) if x in view.pay]  # 남아 있는 선수만 (은퇴·방출된 선수는 뺀다)
    out = force_cuts(view, list(dict.fromkeys(chosen)))
    if view.must_cut:
        report.news.append((team, f"안전장치: {view.cut_reason} — 연봉 정리 {len(out)}명"))
    ticket = office.choose_ticket(team, view)
    if ticket in TICKETS and ticket != team.ticket:
        report.news.append((team, f"입장권 가격 {team.ticket} → {ticket}"))
        team.ticket = ticket
    if view.can_expand and office.decide_expansion(team, view):
        report.news.append((team, start_expansion(team)))
    return [(x, view.pay[x]) for x in out]


def run_offseason(teams: list[Team], season: "Season", rng: random.Random, year: int,
                  scout_pool: list[Scout] | None = None, manager_pool: list[Manager] | None = None,
                  expect: dict[Team, int] | None = None,
                  offices: dict[str, FrontOffice] | None = None) -> OffseasonReport:
    """expect: 시즌 전 전력 순위 (감독 평가에 쓴다). 없으면 실제 순위와 같다고 본다.
    offices: 구단 약칭별 결정 주체 (`engine/front_office.py`). 없는 구단은 컴퓨터가 자동으로 정한다."""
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
        for x in players:
            before = x.overall
            develop(x, _usage(x, season), rng, develop_factor(team))
            x.age += 1
            x.pro_years += 1
            report.changes.append(Change(x, team, before, x.overall))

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
        for x, pay in _stove_league(team, season, books[team], [x for x in players if x not in gone], len(gone),
                                    offices.get(team.short, AUTO), report):
            gone.append(x)
            report.released.append((team, x))
            report.money_cuts.append((team, x, pay))
        for x in gone:
            if x.draft_year:
                log_departure(team, x)
            for group in (team.starters, team.bench, team.farm_batters, team.rotation, team.bullpen, team.farm_pitchers):
                if x in group:
                    group.remove(x)
        vacancies[team] = [_vacancy_key(x) for x in gone]

    # 감독·스카우트 평가와 교체 후 신인 드래프트: 그해 순위가 낮은 팀부터
    order = [s.team for s in reversed(ranked)]
    report.manager_changes = manage_managers(order, manager_pool, rng, used, year, offices)
    report.scout_changes = manage_scouts(teams, order, scout_pool, rng, used, year, offices)
    run_draft(order, vacancies, rng, used, year, report, offices)
    for team in teams:
        trim_log(team, year)

    for team in teams:
        rebuild_roster(team)
        now_first = set(team.batters) | set(team.all_pitchers)
        report.promoted += [(team, x) for x in now_first if x not in was_first[team]]
    return report
