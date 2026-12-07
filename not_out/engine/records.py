"""저장할 기록: 시즌이 끝날 때와 오프시즌이 끝날 때 글자·숫자만으로 모아 둔다 (`engine/store.py`가 SQLite에 쓴다).

선수는 리그에서 매긴 번호(`pid`)로 가리킨다. 시즌 기록은 오프시즌이 선수의 나이·신인 자격을 바꾸기 전에
모아야 해서 `League.start_offseason`이 먼저 부르고, 이동 기록(FA·트레이드·지명·은퇴·방출)은 오프시즌이 끝나
새 선수에게 번호를 매긴 뒤 모은다. 모으는 일은 난수를 쓰지 않는다.
"""

import datetime as dt
from dataclasses import astuple, fields

from .stats import BattingLine, PitchingLine

BAT_FIELDS = [f.name for f in fields(BattingLine)]
PIT_FIELDS = [f.name for f in fields(PitchingLine)]


def box_of(g, kind: str, date: dt.date | None, crowd: int | None) -> dict:
    """한 경기의 점수와 선수별 기록. 경기가 끝나자마자 부른다."""
    a, h = g.score
    away_side = {id(x) for x in g.away.org_batters + g.away.org_pitchers}

    def side(x) -> str:
        return g.away.short if id(x) in away_side else g.home.short

    return {
        "kind": kind, "date": date.isoformat() if date else None, "away": g.away.short, "home": g.home.short,
        "away_runs": a, "home_runs": h, "innings": g.inning,
        "away_line": list(g.stats[0].line), "home_line": list(g.stats[1].line),
        "away_hits": g.stats[0].hits, "home_hits": g.stats[1].hits,
        "away_errors": g.stats[0].errors, "home_errors": g.stats[1].errors, "crowd": crowd,
        "win": getattr(g.winning_pitcher, "pid", 0) or None, "loss": getattr(g.losing_pitcher, "pid", 0) or None,
        "save": getattr(g.save_pitcher, "pid", 0) or None,
        "note": g.result_text if "끝내기" in g.result_text else ("강우 콜드" if g.called else ""),
        "bat": [(x.pid, side(x), i, astuple(line)) for i, (x, line) in enumerate(g.batting_lines.items())],
        "pit": [(x.pid, side(x), i, astuple(line)) for i, (x, line) in enumerate(g.pitching_lines.items())],
    }


def _team_of(teams) -> dict:
    return {id(x): t.short for t in teams for x in t.org_batters + t.org_pitchers}


def season_records(season) -> dict:
    """정규시즌·포스트시즌이 끝나고 오프시즌 전에: 선수별 시즌 성적, 순위, 수상, 경기 기록."""
    from .awards import batting_awards, honor_awards, pitching_awards, war_table

    teams = season.teams
    club = _team_of(teams)
    war = war_table(season)
    year = season.year
    stats = []  # (pid, 구단, 구분, 타자/투수, 나이, 기량, 기록 tuple, WAR)

    def add(level: str, lines: dict, owner) -> None:
        for x, line in lines.items():
            kind = "B" if isinstance(line, BattingLine) else "P"
            stats.append((x.pid, owner(x), level, kind, x.age, round(x.overall, 1), astuple(line),
                          round(war.get(x, 0.0), 2) if level == "1군" else None))

    add("1군", season.batting, lambda x: season.player_team[x].short if x in season.player_team else club.get(id(x), ""))
    add("1군", season.pitching, lambda x: season.player_team[x].short if x in season.player_team else club.get(id(x), ""))
    add("2군", season.farm_batting, lambda x: club.get(id(x), ""))
    add("2군", season.farm_pitching, lambda x: club.get(id(x), ""))
    post = season.postseason
    boxes = list(season.boxes)
    series = []
    if post is not None and post.series:
        bat, pit, owners = post.totals()
        add("포스트시즌", bat, lambda x: owners[x].short if x in owners else club.get(id(x), ""))
        add("포스트시즌", pit, lambda x: owners[x].short if x in owners else club.get(id(x), ""))
        for s in post.series:
            boxes += s.boxes
            series.append({"name": s.name, "high": s.high.short, "low": s.low.short, "high_rank": s.high_rank,
                           "low_rank": s.low_rank, "winner": s.winner.short if s.winner else None,
                           "score": s.score() if s.winner else "", "mvp": s.mvp.pid if s.mvp else None})

    order = season.final_order or [s.team for s in season.ranked()]
    standings = [{"team": t.short, "rank": i, **{k: getattr(season.standings[t], k) for k in ("w", "l", "t", "rs", "ra")}}
                 for i, t in enumerate(order, 1)]

    awards = []
    for cat in batting_awards(season) + pitching_awards(season):
        if cat.winner is not None:
            r = cat.winner
            awards.append((cat.title, 1, r.player.pid, r.team.short, r.value, r.detail))
    for cat in honor_awards(season):
        rows = cat.rows if cat.title == "골든글러브" else cat.rows[:1]
        for r in rows:
            title = f"골든글러브 {r.label}" if cat.title == "골든글러브" else cat.title
            awards.append((title, 1, r.player.pid, r.team.short, r.value, r.detail))
    if post is not None and post.champion is not None:
        awards.append(("우승", 1, None, post.champion.short, "", ""))
        for s in post.series:
            if s.mvp is not None:
                awards.append((f"{s.name} MVP", 1, s.mvp.pid, s.club[s.mvp].short, "", s.line_of(s.mvp).mvp_text()))
    return {"year": year, "stats": stats, "standings": standings, "awards": awards, "games": boxes,
            "series": series}


def offseason_records(report, teams, season=None) -> dict:
    """오프시즌이 끝난 뒤: 이동 기록(그 시즌 중 트레이드 포함), 은퇴·떠난 선수, 감독·스카우트 교체, 구단 재정."""
    moves = []  # (종류, pid, 떠난 구단, 간 구단, 내용)

    def who(x) -> int:
        return x.pid

    for tr in (season.trade_log.trades if season is not None else []):
        when = season.dates[tr.day].isoformat()
        moves.append(("트레이드", who(tr.x), tr.a.short, tr.b.short, f"시즌 중 {when}, {tr.kind}, 현금 {tr.cash}"))
        moves.append(("트레이드", who(tr.y), tr.b.short, tr.a.short, f"시즌 중 {when}, {tr.kind}, 현금 {-tr.cash}"))

    for t, x in report.retired:
        moves.append(("은퇴", who(x), t.short, None, f"{x.age}세"))
    cut = {id(x) for _, x, _ in report.money_cuts}
    traded_out = {id(x) for tr in report.trades for _, x in tr.dropped}  # 아래 트레이드 줄에서 따로 적는다
    for t, x in report.released:
        if id(x) in traded_out:
            continue
        moves.append(("연봉 정리" if id(x) in cut else "방출", who(x), t.short, None, ""))
    for m in report.fa_moves:
        detail = f"계약금 {m.level} {m.bonus}, 보상금 {m.compensation}, 연봉 {m.salary}" if m.team else "미계약"
        moves.append(("FA", who(m.player), m.origin.short, m.team.short if m.team else None, detail))
    for tr in report.trades:
        moves.append(("트레이드", who(tr.x), tr.a.short, tr.b.short, f"{tr.kind}, 현금 {tr.cash}"))
        moves.append(("트레이드", who(tr.y), tr.b.short, tr.a.short, f"{tr.kind}, 현금 {-tr.cash}"))
        for t, x in tr.dropped:
            moves.append(("방출", who(x), t.short, None, "트레이드 자리 비우기"))
    for p in report.picks:
        moves.append(("지명", who(p.player), None, p.team.short, f"{p.round}라운드 {p.number}순위, 평가 {p.grade:.1f}"))
    staff = []
    for kind, changes in (("감독", report.manager_changes), ("스카우트", report.scout_changes)):
        for c in changes:
            staff.append((kind, c.team.short, c.old.name, c.new.name if c.new else None, c.reason))
    funds = {t.short: t.funds for t in teams}
    finance = [{"team": t.short, "broadcast": b.broadcast, "gate_home": b.gate_home, "gate_away": b.gate_away,
                "gate_post": b.gate_post, "payroll": b.payroll, "operating": b.operating, "profit": b.profit,
                "funds": funds.get(t.short)} for t, b in report.books.items()]
    gone = [x for _, x in report.retired] + [m.player for m in report.fa_moves if m.team is None]
    return {"moves": moves, "staff": staff, "finance": finance,
            "retired": [(x.pid, x.to_dict(), "은퇴") for _, x in report.retired],
            "left": [(x.pid, x.to_dict(), "떠남") for x in gone if all(x is not y for _, y in report.retired)]}
