"""시즌 시상: 정규시즌이 끝난 뒤 부문별 1~10위와 MVP·신인왕·골든글러브.

비율 기록(타율·출루율·장타율·OPS·방어율·WHIP·승률)은 규정타석·규정이닝을 채운 선수만,
승률은 10승 이상만 순위에 든다 (KBO와 같다).

MVP·신인왕·골든글러브는 투표 대신 기여도(WAR, 대체 선수보다 팀에 더해 준 승수)로 정한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .player import Batter, Pitcher
from .stats import BattingLine, PitchingLine
from .team import Team

if TYPE_CHECKING:
    from .season import Season

TOP_N = 10
WIN_PCT_MIN_WINS = 10  # 승률 순위에 드는 최소 승수


def _rate(x: float) -> str:
    """타율처럼 1보다 작은 비율은 앞의 0을 뺀다 (.345)."""
    t = f"{x:.3f}"
    return t[1:] if t.startswith("0") else t


@dataclass
class AwardRow:
    rank: int
    player: Batter | Pitcher
    team: Team
    value: str  # 순위를 정한 기록 (".345", "38개")
    detail: str  # 곁들이는 기록
    label: str = ""  # 순위 대신 앞에 붙이는 글 (골든글러브의 수비 위치)


@dataclass
class AwardCategory:
    title: str  # 부문 ("타율")
    note: str  # 순위 기준 ("규정타석")
    rows: list[AwardRow]

    @property
    def winner(self) -> AwardRow | None:
        return self.rows[0] if self.rows else None


def _ranked(season: Season, title, note, pool, key, value, detail, reverse=True, top=TOP_N):
    players = sorted(pool, key=key, reverse=reverse)[:top]
    rows, rank, prev = [], 0, object()
    for i, x in enumerate(players, 1):
        k = key(x)
        if k != prev:  # 같은 기록이면 같은 순위
            rank, prev = i, k
        rows.append(AwardRow(rank, x, season.player_team[x], value(x), detail(x)))
    return AwardCategory(title, note, rows)


def batting_awards(season: Season, top: int = TOP_N) -> list[AwardCategory]:
    bl = season.batting
    qb = season.qualified_batters()
    every = [b for b in bl if bl[b].pa]

    def cat(*a, **kw):
        return _ranked(season, *a, top=top, **kw)

    return [
        cat("타율", "규정타석", qb, lambda b: bl[b].avg, lambda b: _rate(bl[b].avg),
            lambda b: f"{bl[b].ab}타수 {bl[b].h}안타"),
        cat("홈런", "", [b for b in every if bl[b].hr], lambda b: bl[b].hr, lambda b: f"{bl[b].hr}개",
            lambda b: f"장타율 {bl[b].slg:.3f}"),
        cat("타점", "", [b for b in every if bl[b].rbi], lambda b: bl[b].rbi, lambda b: f"{bl[b].rbi}점",
            lambda b: f"홈런 {bl[b].hr}"),
        cat("안타", "", [b for b in every if bl[b].h], lambda b: bl[b].h, lambda b: f"{bl[b].h}개",
            lambda b: f"타율 {bl[b].avg:.3f}"),
        cat("득점", "", [b for b in every if bl[b].r], lambda b: bl[b].r, lambda b: f"{bl[b].r}점",
            lambda b: f"출루율 {bl[b].obp:.3f}"),
        cat("도루", "", [b for b in every if bl[b].sb], lambda b: bl[b].sb, lambda b: f"{bl[b].sb}개",
            lambda b: f"실패 {bl[b].cs}"),
        cat("출루율", "규정타석", qb, lambda b: bl[b].obp, lambda b: _rate(bl[b].obp),
            lambda b: f"볼넷 {bl[b].bb}"),
        cat("장타율", "규정타석", qb, lambda b: bl[b].slg, lambda b: _rate(bl[b].slg),
            lambda b: f"홈런 {bl[b].hr}"),
        cat("OPS", "규정타석", qb, lambda b: bl[b].ops, lambda b: _rate(bl[b].ops),
            lambda b: f"{bl[b].obp:.3f}/{bl[b].slg:.3f}"),
    ]


def pitching_awards(season: Season, top: int = TOP_N) -> list[AwardCategory]:
    pl = season.pitching
    qp = season.qualified_pitchers()
    every = [p for p in pl if pl[p].games]

    def cat(*a, **kw):
        return _ranked(season, *a, top=top, **kw)

    def pct(p) -> float:
        line = pl[p]
        return line.wins / max(1, line.wins + line.losses)

    return [
        cat("다승", "", [p for p in every if pl[p].wins], lambda p: pl[p].wins,
            lambda p: f"{pl[p].wins}승", lambda p: f"{pl[p].losses}패 ERA {pl[p].era:.2f}"),
        cat("방어율", "규정이닝", qp, lambda p: pl[p].era, lambda p: f"{pl[p].era:.2f}",
            lambda p: f"{pl[p].innings}이닝", reverse=False),
        cat("탈삼진", "", [p for p in every if pl[p].k], lambda p: pl[p].k, lambda p: f"{pl[p].k}개",
            lambda p: f"{pl[p].innings}이닝"),
        cat("세이브", "", [p for p in every if pl[p].saves], lambda p: pl[p].saves,
            lambda p: f"{pl[p].saves}개", lambda p: f"{pl[p].games}경기 ERA {pl[p].era:.2f}"),
        cat("홀드", "", [p for p in every if pl[p].holds], lambda p: pl[p].holds,
            lambda p: f"{pl[p].holds}개", lambda p: f"{pl[p].games}경기 ERA {pl[p].era:.2f}"),
        cat("승률", f"{WIN_PCT_MIN_WINS}승 이상", [p for p in every if pl[p].wins >= WIN_PCT_MIN_WINS],
            pct, lambda p: _rate(pct(p)), lambda p: f"{pl[p].wins}승 {pl[p].losses}패"),
        cat("WHIP", "규정이닝", qp, lambda p: pl[p].whip, lambda p: f"{pl[p].whip:.2f}",
            lambda p: f"{pl[p].innings}이닝", reverse=False),
    ]


def format_awards(season: Season, top: int = TOP_N) -> str:
    """텍스트 시상 결과 (부문별 1위만)."""
    out = []
    for group, cats in (("타자", batting_awards(season, 1)), ("투수", pitching_awards(season, 1))):
        out.append(f"  [{group}]")
        for c in cats:
            w = c.winner
            who = f"{w.player.name} ({w.team.short}) {w.value}" if w else "없음"
            out.append(f"    {c.title}: {who}")
    return "\n".join(out)


# ---- 기여도 (WAR) ----
RUNS_PER_WIN = 10.0  # 득점 10점이 1승
REPLACEMENT_PER_PA = 20 / 600  # 대체 선수 타자는 600타석에 평균보다 20점 덜 낸다
REPLACEMENT_RA9 = {True: 1.0, False: 0.5}  # 대체 선수 투수의 9이닝당 실점: 리그 평균 + 이만큼 (선발, 구원)
# 수비 위치 보정 (162경기 선발 기준 득점). 포수·유격수는 맡기 어려워 더하고, 1루수·지명타자는 뺀다
POSITION_RUNS = {"C": 12.5, "SS": 7.5, "2B": 2.5, "3B": 2.5, "CF": 2.5, "LF": -7.5, "RF": -7.5, "1B": -12.5,
                 "DH": -17.5}
ERROR_RUNS = 0.75  # 실책 하나의 실점
WOBA_WEIGHTS = {"bb": 0.69, "hbp": 0.72, "single": 0.89, "d2": 1.27, "d3": 1.62, "hr": 2.10}
SB_RUNS, CS_RUNS = 0.2, -0.4

# ---- 자격 ----
ROOKIE_YEARS = 5  # 입단 5년 안
ROOKIE_PA, ROOKIE_OUTS = 60, 90  # 지난 시즌까지 1군 60타석·30이닝 이하
GLOVE_STARTS = 0.5  # 골든글러브: 그 자리에서 팀 경기의 절반 이상 선발
GLOVE_PITCHER = {"wins": 10, "saves": 30, "holds": 30}  # 투수는 규정이닝이나 이 중 하나 (144경기 기준)
TOP_HONOR = 5  # MVP·신인왕 후보로 보여 주는 수
GLOVE_SLOTS = [("투수", "P", 1), ("포수", "C", 1), ("1루", "1B", 1), ("2루", "2B", 1), ("3루", "3B", 1),
               ("유격", "SS", 1), ("외야", "OF", 3), ("지명", "DH", 1)]
OUTFIELD = ("LF", "CF", "RF")


def _woba(line: BattingLine) -> tuple[float, int]:
    """(wOBA 분자, 분모). 분모는 희생번트를 뺀 타석."""
    w = WOBA_WEIGHTS
    single = line.h - line.d2 - line.d3 - line.hr
    num = (w["bb"] * line.bb + w["hbp"] * line.hbp + w["single"] * single + w["d2"] * line.d2
           + w["d3"] * line.d3 + w["hr"] * line.hr)
    return num, line.pa - line.sh


def war_table(season: Season) -> dict[Batter | Pitcher, float]:
    """1군 정규시즌 기록으로 계산한 선수별 WAR."""
    out: dict[Batter | Pitcher, float] = {}
    league = BattingLine()
    for line in season.batting.values():
        league.add(line)
    lg_num, lg_den = _woba(league)
    lg_woba = lg_num / max(1, lg_den)
    scale = lg_woba / max(0.001, league.obp)  # wOBA 1점이 출루율 몇 점인지 (득점 환산에 쓴다)
    starts_pos: dict[str, int] = {}
    for (_, pos), n in season.starts_at.items():
        starts_pos[pos] = starts_pos.get(pos, 0) + n
    err_rate = {pos: season.errors_by_pos.get(pos, 0) / n for pos, n in starts_pos.items() if n}
    range_rate = {pos: season.range_by_pos.get(pos, 0.0) / n for pos, n in starts_pos.items() if n}
    starts: dict[Batter, dict[str, int]] = {}
    for (b, pos), n in season.starts_at.items():
        starts.setdefault(b, {})[pos] = n
    for b, line in season.batting.items():
        if not line.pa:
            continue
        num, den = _woba(line)
        bat = (num / max(1, den) - lg_woba) / scale * den if den else 0.0
        run = SB_RUNS * line.sb + CS_RUNS * line.cs
        mine = starts.get(b, {})
        pos_runs = sum(POSITION_RUNS.get(pos, 0.0) * n / 162 for pos, n in mine.items())
        expected_errors = sum(err_rate.get(pos, 0.0) * n for pos, n in mine.items() if pos != "DH")
        field = (expected_errors - line.e) * ERROR_RUNS
        # 수비 범위: 막은 실점(호수비 − 놓친 타구)에서 그 자리 평균만큼을 뺀다
        expected_range = sum(range_rate.get(pos, 0.0) * n for pos, n in mine.items() if pos != "DH")
        field += season.range_lines.get(b, (0, 0, 0.0))[2] - expected_range
        out[b] = (bat + run + pos_runs + field + REPLACEMENT_PER_PA * line.pa) / RUNS_PER_WIN
    pit = PitchingLine()
    for line in season.pitching.values():
        pit.add(line)
    lg_ra9 = pit.r * 27 / max(1, pit.outs)
    for p, line in season.pitching.items():
        if not line.outs:
            continue
        starter = line.gs * 2 >= line.games
        ra9 = line.r * 27 / line.outs
        out[p] = (lg_ra9 + REPLACEMENT_RA9[starter] - ra9) * line.outs / 27 / RUNS_PER_WIN
    return out


def _line_text(season: Season, x: Batter | Pitcher) -> str:
    if isinstance(x, Batter):
        b = season.batting[x]
        return f"{_rate(b.avg)} {b.hr}홈런 {b.rbi}타점"
    p = season.pitching[x]
    if p.saves >= 10 or p.holds >= 15:
        tail = f"{p.saves}세" if p.saves >= p.holds else f"{p.holds}홀"
        return f"{p.games}경기 {tail} ERA {p.era:.2f}"
    return f"{p.wins}승{p.losses}패 ERA {p.era:.2f}"


def _war_rows(season: Season, war: dict, pool, top: int) -> list[AwardRow]:
    ranked = sorted(pool, key=lambda x: -war[x])[:top]
    return [AwardRow(i, x, season.player_team[x], f"{war[x]:.1f}", _line_text(season, x))
            for i, x in enumerate(ranked, 1)]


def is_rookie(x: Batter | Pitcher) -> bool:
    """신인왕 자격: 입단 5년 안, 지난 시즌까지 1군 60타석·30이닝 이하.
    리그가 시작되기 전부터 있던 선수(draft_year 0)는 1군 기록을 몰라서 올해 입단한 선수(연차 0)만 넣는다."""
    if x.pro_years >= ROOKIE_YEARS or (not x.draft_year and x.pro_years > 0):
        return False
    return x.first_pa <= ROOKIE_PA if isinstance(x, Batter) else x.first_outs <= ROOKIE_OUTS


def _glove_pool(season: Season, war: dict) -> dict[str, list[Batter | Pitcher]]:
    """골든글러브 자리별 후보. 타자는 가장 많이 선발로 나선 자리 (외야는 셋을 합친다)."""
    pool: dict[str, list] = {key: [] for _, key, _ in GLOVE_SLOTS}
    by_player: dict[Batter, dict[str, int]] = {}
    for (b, pos), n in season.starts_at.items():
        key = "OF" if pos in OUTFIELD else pos
        d = by_player.setdefault(b, {})
        d[key] = d.get(key, 0) + n
    for b, d in by_player.items():
        if b not in war:
            continue
        key, n = max(d.items(), key=lambda kv: kv[1])
        if key in pool and n >= GLOVE_STARTS * season.team_games(season.player_team[b]):
            pool[key].append(b)
    scale = season.games_per_team / 144
    qualified = set(season.qualified_pitchers())
    for p, line in season.pitching.items():
        if p in war and (p in qualified or any(getattr(line, k) >= n * scale for k, n in GLOVE_PITCHER.items())):
            pool["P"].append(p)
    return pool


def honor_awards(season: Season, top: int = TOP_HONOR) -> list[AwardCategory]:
    """MVP·신인왕(WAR 순 후보), 골든글러브(자리별 수상자)."""
    war = war_table(season)
    mvp = AwardCategory("MVP", "WAR", _war_rows(season, war, list(war), top))
    rookies = AwardCategory("신인왕", "WAR", _war_rows(season, war, [x for x in war if is_rookie(x)], top))
    rows = []
    pool = _glove_pool(season, war)
    for label, key, n in GLOVE_SLOTS:
        for r in _war_rows(season, war, pool[key], n):
            r.rank, r.label = 1, label  # 자리마다 수상자는 모두 1위
            rows.append(r)
    glove = AwardCategory("골든글러브", "WAR", rows)
    return [mvp, rookies, glove]


def format_honors(season: Season) -> str:
    """텍스트 MVP·신인왕·골든글러브."""
    out = []
    for c in honor_awards(season, 1):
        if c.title == "골든글러브":
            out.append("    골든글러브: " + ", ".join(f"{r.label} {r.player.name}({r.team.short})" for r in c.rows))
            continue
        w = c.winner
        out.append(f"    {c.title}: " + (f"{w.player.name} ({w.team.short}) WAR {w.value}, {w.detail}" if w else "없음"))
    return "\n".join(out)
