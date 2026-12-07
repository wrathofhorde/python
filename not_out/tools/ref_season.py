"""고도(Godot) 이식용 기준 출력: 한 시즌을 여러 조건으로 치른 결과.

`uv run main.py --season --seed N` 의 글(일자별 결과·시상·포스트시즌·리포트)에 더해, 글로는 반올림돼 보이지 않는
값(선수 체력·피로, WAR, 관중, 연봉, 장부)과 화면이 쓰는 길(경기를 내주는 day_games(watch), 올스타전을 직접 치르기,
포스트시즌 경기를 하나씩 받기), 시즌 중 트레이드 창구(SeasonDesk)의 평가·추천까지 적는다.

    uv run tools/ref_season.py --out /path/to/season.json.gz   # .gz면 눌러서 쓴다

선수는 시즌을 만들 때의 구단 순서·명단 순서로 매긴 번호(0부터)로 가리킨다 (pid와 따로).
"""

import argparse
import gzip
import json
import sys
from dataclasses import astuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import trade  # noqa: E402
from engine.awards import (batting_awards, format_awards, format_honors, honor_awards,  # noqa: E402
                           pitching_awards, war_table)
from engine.finance import ledgers  # noqa: E402
from engine.player import Pitcher  # noqa: E402
from engine.season import Season  # noqa: E402
from engine.team import load_teams  # noqa: E402

DATA = ROOT / "data" / "teams.json"

SCENARIOS = [
    {"name": "기본 10팀 144경기", "teams": 10, "games": 144, "seed": 5},
    {"name": "플레이어 구단과 트레이드 창구", "teams": 10, "games": 144, "seed": 41, "year": 2028, "pids": True,
     "human": ["호크스"], "desk": True},
    {"name": "화면 경로 (경기 내주기·올스타 직접·포스트시즌 하나씩)", "teams": 8, "games": 140, "seed": 42, "year": 2030,
     "pids": True, "auto_star": False, "watch": 2, "post_plays": True},
    {"name": "2군 경기 없음", "teams": 6, "games": 30, "seed": 43, "farm": 0, "pids": True},
    {"name": "홀수 팀 (매일 상대가 바뀌는 일정)", "teams": 5, "games": 40, "seed": 44, "year": 2029},
    {"name": "4팀, 2군 20경기", "teams": 4, "games": 36, "seed": 45, "farm": 20, "pids": True},
    {"name": "감독 능력·구단 돈 사정·시장을 바꾼 리그", "teams": 10, "games": 144, "seed": 46, "year": 2031, "pids": True,
     "tactics": [20, 35, 50, 65, 80, 95, 10, 45, 60, 75], "desk": True,
     "clubs": [{"funds": -1500000}, {"funds": -300000, "ticket": "인상"}, {"funds": 700000, "fans": 0.08},
               {"funds": 2000000, "ticket": "할인"}, {"market": 0.3, "difficulty": "어려움", "boost": 2},
               {"fans": -0.1, "funds": -1200000}, {}, {"funds": 650000}, {"difficulty": "쉬움", "market": 0.9}, {}]},
    {"name": "3팀", "teams": 3, "games": 20, "seed": 47},
]


def build(sc: dict):
    teams = load_teams(DATA, sc["teams"])
    index = {}
    for t in teams:
        for x in t.org_batters + t.org_pitchers:
            index[id(x)] = len(index)
            if sc.get("pids"):
                x.pid = len(index)
    for i, t in enumerate(teams):
        if sc.get("tactics"):
            t.head.tactics = sc["tactics"][i % len(sc["tactics"])]
        for k, v in (sc.get("clubs") or [{}] * len(teams))[i].items():
            setattr(t, k, v)
    return teams, index


def desk_dump(season, ix) -> dict:
    """마감일 아침(자동 트레이드 전)의 창구: 평가·추천·검사."""
    desk = trade.SeasonDesk(season, season.human)
    teams = desk.teams
    a = next((t for t in teams if t.short in season.human), teams[0])
    out = {
        "left": desk.left, "teams": [t.short for t in teams],
        "race": [desk.race[t] for t in teams], "cost": [desk.cost_weight(t) for t in teams],
        "views": [[v.payroll, v.budget, v.limit, v.funds, v.repay, v.occupancy, v.must_cut, v.cut_reason, v.foreign,
                   len(v.pay), v.seats, v.ticket, len(v.crowds), sum(v.crowds)] for v in (desk.views[t] for t in teams)],
        "shop": [[ix(x) for x in desk.shop(t)] for t in teams],
        "values": [[[ix(x), desk.value(t, x), desk.value(teams[(i + 1) % len(teams)], x), desk.pay(x)]
                    for x in desk.shop(t)[:10]] for i, t in enumerate(teams)],
        "a": a.short,
    }
    suggest = []
    for b in teams:
        if b is a:
            continue
        for y in desk.shop(b)[:6]:
            res = desk.suggest(a, b, y)
            row = [b.short, ix(y), None]
            if res is not None:
                offer, mine = res
                zero = trade.TradeOffer(a, offer.x, b, y, 0)
                row[2] = [ix(offer.x), offer.cash, mine, list(desk.gains(offer)), desk.needed_cash(zero),
                          desk.check(zero), desk.check(zero, auto=True), desk.gain(b, zero)]
            suggest.append(row)
    out["suggest"] = suggest
    best = []
    for i, x in enumerate(teams[:5]):
        for y in teams[i + 1:6]:
            deal = desk.best_deal(x, y)
            best.append([x.short, y.short, None if deal is None else
                         [deal[0], ix(deal[1].x), ix(deal[1].y), deal[1].cash]])
    out["best"] = best
    # 검사 문구: 같은 구단, 다른 갈래, 외국인, 현금 한도, 남의 선수
    b = next(t for t in teams if t is not a)
    xa, pa = a.starters[0], a.rotation[0]
    yb, pb = next(z for z in b.batters if z.group == xa.group), b.bullpen[0]
    foreign = next((z for z in a.org_batters + a.org_pitchers if z.foreign), None)
    checks = [desk.check(trade.TradeOffer(a, xa, a, a.starters[1])), desk.check(trade.TradeOffer(a, xa, b, pb)),
              desk.check(trade.TradeOffer(a, pa, b, pb)), desk.check(trade.TradeOffer(a, xa, b, yb, trade.CASH_MAX + 1000)),
              desk.check(trade.TradeOffer(a, yb, b, xa)), desk.check(trade.TradeOffer(a, xa, b, yb)),
              desk.check(trade.TradeOffer(a, xa, b, yb, 50000)), desk.check(trade.TradeOffer(a, xa, b, yb, -50000), auto=True)]
    if foreign is not None:
        mate = next((z for z in b.org_batters + b.org_pitchers if desk.same_kind(foreign, z)), None)
        if mate is not None:
            checks.append(desk.check(trade.TradeOffer(a, foreign, b, mate)))
    out["checks"] = checks
    return out


def award_rows(cats, ix) -> list:
    return [[c.title, c.note, [[r.rank, ix(r.player), r.team.short, r.value, r.detail, r.label] for r in c.rows]] for c in cats]


def run(sc: dict) -> dict:
    teams, index = build(sc)

    def ix(x):
        return None if x is None else index[id(x)]

    season = Season(teams, sc["games"], seed=sc["seed"], farm_games=sc.get("farm", 117), year=sc.get("year", 2027),
                    auto_all_star=sc.get("auto_star", True))
    season.human = set(sc.get("human", []))
    out: dict = {"setup": sc}
    out["start"] = {
        "dates": [d.isoformat() for d in season.dates],
        "days": [[[a.short, h.short] for a, h in day] for day in season.days],
        "farm_days": [[[a.short, h.short] for a, h in day] for day in season.farm_days],
        "farm_games": season.farm_games, "deadline_idx": season.deadline_idx,
        "all_star_date": season.all_star_date.isoformat(), "talent_level": season.talent_level,
        "range_base": [[k, v] for k, v in season.range_base.items()],
        "payrolls": [[t.short, pr.total, pr.first_total, pr.foreign, [[ix(x), v] for x, v in pr.pay.items()]]
                     for t, pr in season.payrolls.items()],
    }
    watch = teams[sc["watch"]] if "watch" in sc else None
    day_text = []
    star_played = None
    while not season.is_over:
        if sc.get("desk") and season.day_idx == season.deadline_idx:
            out["desk"] = desk_dump(season, ix)
        if not season.auto_all_star and season.all_star is None and season.dates[season.day_idx] >= season.all_star_date:
            star = season.select_all_stars()  # 화면처럼: 선수를 뽑고 경기는 직접 치른다
            g = star.new_game(record_plays=True)
            g.play_all()
            star.finish()
            star_played = len(g.log)
        day = season.day_idx + 1
        if watch is not None:
            for g in season.day_games(watch):  # 내준 경기를 조금 진행하다 돌려준다 (나머지는 시즌이 마저 치른다)
                for _ in range(25):
                    if not g.is_over:
                        g.play_next()
            games = season.day_played
        else:
            games = season.play_day()
        day_text.append(season.format_day(day, games))
    out["day_text"] = day_text
    out["awards_text"] = format_awards(season)
    out["honors_text"] = format_honors(season)
    out["awards"] = award_rows(batting_awards(season) + pitching_awards(season) + honor_awards(season), ix)
    out["war"] = [[ix(x), v] for x, v in war_table(season).items()]
    if sc.get("post_plays"):
        n = 0
        for g in season.postseason_games(record_plays=True):
            n += 1
            if n % 2:  # 번갈아: 받은 쪽이 끝까지 치르거나, 조금만 치르고 돌려주거나
                g.play_all()
            else:
                for _ in range(30):
                    if not g.is_over:
                        g.play_next()
        post = season.postseason
    else:
        post = season.play_postseason()
    out["post_text"] = post.format()
    out["post"] = {
        "champion": post.champion.short if post.champion else None, "end": post.end.isoformat() if post.end else None,
        "series": [[s.name, s.high.short, s.low.short, s.high_rank, s.low_rank, list(s.wins), s.ties,
                    s.winner.short if s.winner else None, ix(s.mvp), s.status(), s.score() if s.winner else "",
                    s.game_no, [g.text() for g in s.games], len(s.boxes),
                    [[ix(x), list(astuple(l))] for x, l in s.batting.items()],
                    [[ix(x), list(astuple(l))] for x, l in s.pitching.items()]] for s in post.series],
        "tiebreaks": list(season.tiebreaks), "final_order": [t.short for t in season.final_order],
    }
    out["report"] = season.format_report()
    star = season.all_star
    out["all_star"] = None if star is None else {
        "date": star.date.isoformat(), "home": star.home, "away": star.away, "seed": star.seed,
        "host": star.host.short if star.host else None, "venue": star.venue.name, "result": star.result_text,
        "managers": [[k, *v] for k, v in star.managers.items()],
        "picks": [[ix(k.player), k.team.short, k.side, k.kind, k.pos, k.line, k.score, k.short] for k in star.picks],
        "lineups": [[sq.short, [ix(b) for b in sq.starters], list(sq.slot_positions), [ix(b) for b in sq.bench],
                     [ix(p) for p in sq.rotation], [ix(p) for p in sq.bullpen]] for sq in star.squads.values()],
        "mvp": ix(star.mvp.player) if star.mvp else None, "mvp_line": star.mvp_line,
        "played": [ix(b) for b in star.played], "log_lines": star_played,
    }
    people = [x for t in teams for x in t.org_batters + t.org_pitchers]  # 트레이드 뒤의 구단별 명단 순서
    out["players"] = [
        [ix(x), season.player_team[x].short, x.energy, x.injury, x.hurt_until, x.out_until, x.resting,
         *([x.role, x.tired, x.skip_days, x.spot] if isinstance(x, Pitcher) else [x.position, x.fatigue, 0, False]),
         list(astuple(season.pitching[x] if isinstance(x, Pitcher) else season.batting[x])),
         list(astuple(season.farm_pitching[x] if isinstance(x, Pitcher) else season.farm_batting[x])),
         list(astuple(season.stint_pit[x] if isinstance(x, Pitcher) else season.stint_bat[x])),
         season.energy_mid.get(x)]
        for x in people]
    out["teams"] = [
        [t.short, [ix(b) for b in t.starters], list(t.slot_positions), [ix(b) for b in t.bench],
         [ix(p) for p in t.rotation], [ix(p) for p in t.bullpen], [ix(b) for b in t.farm_batters],
         [ix(p) for p in t.farm_pitchers], [ix(p) for p in t.rotation_order], t.funds, t.skips, t.spot_starts,
         t.travel_days, season.errors[t]] for t in teams]
    out["standings"] = [[s.team.short, s.w, s.l, s.t, s.rs, s.ra, "".join(s.results), s.streak, s.pct]
                        for s in season.ranked()]
    out["farm_standings"] = [[s.team.short, s.w, s.l, s.t, s.rs, s.ra] for s in season.ranked(season.farm_standings)]
    books = ledgers(season)
    out["numbers"] = {
        "crowd_days": season.crowd_days,
        "gates": [[t.short, g.games, g.total, g.full, g.best, g.avg, [[d, *v] for d, v in g.by_day.items()]]
                  for t, g in season.gates.items()],
        "payrolls": [[t.short, pr.total, pr.adjust, pr.first_total, pr.foreign, len(pr.pay)]
                     for t, pr in season.payrolls.items()],
        "ledgers": [[t.short, b.broadcast, b.gate_home, b.gate_away, b.gate_post, b.payroll, b.operating, b.profit]
                    for t, b in books.items()],
        "events": [[k, v] for k, v in season.events.items()],
        "range_lines": [[ix(b), *v] for b, v in season.range_lines.items()],
        "range_by_pos": [[k, v] for k, v in season.range_by_pos.items()],
        "errors_by_pos": [[k, v] for k, v in season.errors_by_pos.items()],
        "starts_at": [[ix(b), pos, n] for (b, pos), n in season.starts_at.items()],
        "travel": [season.travel_record, season.travel_runs],
        "counts": [season.relief_apps, season.starter_outs, season.starter_pitches, season.complete_games,
                   season.pinch_hits, season.pinch_runs, season.bunts, season.one_points, season.farm_cancelled,
                   len(season.results), len(season.days), season.regular_days, season.farm_day_idx],
    }
    out["moves"] = [[m.day, m.team.short, m.kind, ix(m.down), ix(m.up), m.note, m.up_note] for m in season.moves]
    out["injuries"] = [[i.day, i.team.short, ix(i.player), i.part, i.days, i.back] for i in season.injuries]
    out["trades"] = [[tr.day, tr.kind, tr.a.short, ix(tr.x), tr.b.short, ix(tr.y), tr.cash, tr.text()]
                     for tr in season.trade_log.trades]
    out["news"] = [[t.short, text] for t, text in season.trade_log.news]
    out["boxes"] = [[b["kind"], b["date"], b["away"], b["home"], b["away_runs"], b["home_runs"], b["innings"],
                     b["away_line"], b["home_line"], b["away_hits"], b["home_hits"], b["away_errors"], b["home_errors"],
                     b["crowd"], b["win"], b["loss"], b["save"], b["note"],
                     [[pid, side, i, sum(line)] for pid, side, i, line in b["bat"]],
                     [[pid, side, i, sum(line)] for pid, side, i, line in b["pit"]]]
                    for b in season.boxes + [b for s in post.series for b in s.boxes]]
    out["final_dates"] = [d.isoformat() for d in season.dates]
    out["final_days"] = [[[a.short, h.short] for a, h in day] for day in season.days]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    data = {"scenarios": [run(sc) for sc in SCENARIOS]}
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if args.out.suffix == ".gz":
        with gzip.GzipFile(args.out, "wb", mtime=0) as f:
            f.write(text.encode("utf-8"))
    else:
        args.out.write_text(text, encoding="utf-8")
    days = sum(len(s["day_text"]) for s in data["scenarios"])
    print(f"{len(data['scenarios'])}개 시즌, 경기일 {days}일 → {args.out} ({args.out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
