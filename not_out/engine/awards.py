"""시즌 시상: 정규시즌이 끝난 뒤 부문별 1~10위. 1위가 그 부문 타이틀 홀더다.

비율 기록(타율·출루율·장타율·OPS·평균자책·WHIP·승률)은 규정타석·규정이닝을 채운 선수만,
승률은 10승 이상만 순위에 든다 (KBO와 같다).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .player import Batter, Pitcher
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


@dataclass
class AwardCategory:
    title: str  # 부문 ("타율")
    prize: str  # 1위 타이틀 ("타격왕")
    note: str  # 순위 기준 ("규정타석")
    rows: list[AwardRow]

    @property
    def winner(self) -> AwardRow | None:
        return self.rows[0] if self.rows else None


def _ranked(season: Season, title, prize, note, pool, key, value, detail, reverse=True, top=TOP_N):
    players = sorted(pool, key=key, reverse=reverse)[:top]
    rows, rank, prev = [], 0, object()
    for i, x in enumerate(players, 1):
        k = key(x)
        if k != prev:  # 같은 기록이면 같은 순위
            rank, prev = i, k
        rows.append(AwardRow(rank, x, season.player_team[x], value(x), detail(x)))
    return AwardCategory(title, prize, note, rows)


def batting_awards(season: Season, top: int = TOP_N) -> list[AwardCategory]:
    bl = season.batting
    qb = season.qualified_batters()
    every = [b for b in bl if bl[b].pa]

    def cat(*a, **kw):
        return _ranked(season, *a, top=top, **kw)

    return [
        cat("타율", "타격왕", "규정타석", qb, lambda b: bl[b].avg, lambda b: _rate(bl[b].avg),
            lambda b: f"{bl[b].ab}타수 {bl[b].h}안타"),
        cat("홈런", "홈런왕", "", [b for b in every if bl[b].hr], lambda b: bl[b].hr, lambda b: f"{bl[b].hr}개",
            lambda b: f"장타율 {bl[b].slg:.3f}"),
        cat("타점", "타점왕", "", [b for b in every if bl[b].rbi], lambda b: bl[b].rbi, lambda b: f"{bl[b].rbi}점",
            lambda b: f"홈런 {bl[b].hr}"),
        cat("안타", "최다 안타", "", [b for b in every if bl[b].h], lambda b: bl[b].h, lambda b: f"{bl[b].h}개",
            lambda b: f"타율 {bl[b].avg:.3f}"),
        cat("득점", "득점왕", "", [b for b in every if bl[b].r], lambda b: bl[b].r, lambda b: f"{bl[b].r}점",
            lambda b: f"출루율 {bl[b].obp:.3f}"),
        cat("도루", "도루왕", "", [b for b in every if bl[b].sb], lambda b: bl[b].sb, lambda b: f"{bl[b].sb}개",
            lambda b: f"실패 {bl[b].cs}"),
        cat("출루율", "출루왕", "규정타석", qb, lambda b: bl[b].obp, lambda b: _rate(bl[b].obp),
            lambda b: f"볼넷 {bl[b].bb}"),
        cat("장타율", "장타왕", "규정타석", qb, lambda b: bl[b].slg, lambda b: _rate(bl[b].slg),
            lambda b: f"홈런 {bl[b].hr}"),
        cat("OPS", "OPS 1위", "규정타석", qb, lambda b: bl[b].ops, lambda b: _rate(bl[b].ops),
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
        cat("다승", "다승왕", "", [p for p in every if pl[p].wins], lambda p: pl[p].wins,
            lambda p: f"{pl[p].wins}승", lambda p: f"{pl[p].losses}패 ERA {pl[p].era:.2f}"),
        cat("평균자책", "평균자책왕", "규정이닝", qp, lambda p: pl[p].era, lambda p: f"{pl[p].era:.2f}",
            lambda p: f"{pl[p].innings}이닝", reverse=False),
        cat("탈삼진", "탈삼진왕", "", [p for p in every if pl[p].k], lambda p: pl[p].k, lambda p: f"{pl[p].k}개",
            lambda p: f"{pl[p].innings}이닝"),
        cat("세이브", "세이브왕", "", [p for p in every if pl[p].saves], lambda p: pl[p].saves,
            lambda p: f"{pl[p].saves}개", lambda p: f"{pl[p].games}경기 ERA {pl[p].era:.2f}"),
        cat("홀드", "홀드왕", "", [p for p in every if pl[p].holds], lambda p: pl[p].holds,
            lambda p: f"{pl[p].holds}개", lambda p: f"{pl[p].games}경기 ERA {pl[p].era:.2f}"),
        cat("승률", "승률왕", f"{WIN_PCT_MIN_WINS}승 이상", [p for p in every if pl[p].wins >= WIN_PCT_MIN_WINS],
            pct, lambda p: _rate(pct(p)), lambda p: f"{pl[p].wins}승 {pl[p].losses}패"),
        cat("WHIP", "WHIP 1위", "규정이닝", qp, lambda p: pl[p].whip, lambda p: f"{pl[p].whip:.2f}",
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
            out.append(f"    {c.prize}: {who}")
    return "\n".join(out)
