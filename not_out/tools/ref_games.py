"""고도(Godot) 이식용 기준 출력: 여러 경기를 여러 조건으로 치른 결과.

`tools/ref_game.py`가 한 경기를 타석 단위로 자세히 적는다면, 이 도구는 경기 진행 전체가 같은지 보려고
조건을 바꿔 가며 많은 경기를 치르고 중계 문장 전부와 경기 뒤 기록·선수 상태를 적는다.

- single: 팀을 새로 읽어 한 경기씩 (시드·대진·화면 기록 여부를 바꿔 가며)
- series: 같은 팀들이 이어서 치르는 연전 (피로·시즌 체력·로테이션이 넘어간다). 감독 운영 능력·성향을 여러 값으로
- rain: 비로 멈추는 경기 (강우 콜드·서스펜디드 → 재개)
- refit: 서스펜디드로 멈춘 사이 타자·투수가 2군으로 내려간 경기
- special: 포스트시즌 15회, 올스타전(exhibition), 더블헤더 둘째 경기, 2군식 기용 순서(reliever_key), 운영 방침(policy)
- drive: 두 팀에 지시(Game.command)를 섞어 넣는 경기. 지시는 따로 둔 난수로 고른다 (C#도 같은 난수로 고른다)
- through: 한 팀의 지시를 기록해 두고 play_through로 다시 치른 경기

    uv run tools/ref_games.py --out /path/to/games.json.gz   # .gz면 눌러서 쓴다
"""

import argparse
import gzip
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import injury  # noqa: E402
from engine.game import MAX_INNINGS, POSTSEASON_INNINGS, Game  # noqa: E402
from engine.team import load_teams  # noqa: E402

DATA = ROOT / "data" / "teams.json"
HOOKS = ["길게", "보통", "일찍"]
STYLES = ["적극", "보통", "신중"]
BAT = ["games", "pa", "ab", "h", "d2", "d3", "hr", "bb", "hbp", "k", "r", "rbi", "e", "sb", "cs", "sh"]
PIT = ["games", "gs", "cg", "wins", "losses", "saves", "holds", "pitches", "outs", "h", "r", "er", "bb", "k", "hr", "gb", "fb"]


def fresh(setup: dict) -> list:
    """팀을 새로 읽고 선수 번호(pid)를 매긴 뒤 scenario의 설정을 입힌다."""
    teams = load_teams(DATA)
    pid = 0
    for t in teams:
        for x in t.org_batters + t.org_pitchers:
            pid += 1
            x.pid = pid
    for i, t in enumerate(teams):
        if setup.get("tactics"):
            tac, hook, pinch, play = setup["tactics"][i % len(setup["tactics"])]
            t.head.tactics, t.head.hook, t.head.pinch, t.head.play = tac, hook, pinch, play
        for k, v in setup.get("policy", {}).items():
            t.policy[k] = v
        if setup.get("reliever_key"):
            t.reliever_key = lambda p: (-(p.pid % 3), p.value)
    return teams


def pid_of(x):
    return None if x is None else x.pid


def bat(line) -> list:
    return [getattr(line, f) for f in BAT]


def pit(line) -> list:
    return [getattr(line, f) for f in PIT]


def step_of(g: Game, lines: list) -> dict:
    p = g.last_play
    return {
        "lines": lines,
        "moves": [[m.label, m.inning, m.top, m.outs, m.outs_after, [pid_of(r) for r in m.before],
                   [pid_of(r) for r in m.after], [r.pid for r in m.scored], pid_of(m.pitcher), pid_of(m.batter),
                   [[s.runs, s.hits, s.errors] for s in m.stats], pit(m.pitcher_line), bat(m.batter_line)]
                  for m in g.last_moves],
        "play": None if p is None else {
            "kind": p.kind, "label": p.label, "batter": p.batter.pid, "pitcher": p.pitcher.pid,
            "pitches": p.pitches, "seed": p.seed, "pos": p.pos, "looking": p.looking, "side": p.side,
            "runs": p.runs, "inning": p.inning, "top": p.top, "outs": p.outs, "hit_run": p.hit_run,
            "bases": [pid_of(r) for r in p.bases], "after": [pid_of(r) for r in p.after],
            "scored": [r.pid for r in p.scored], "out_at": [[r.pid, base] for r, base in p.out_at],
            "stats": [[s.runs, s.hits, s.at_bats, s.plate_appearances, s.strikeouts, s.walks, s.home_runs, s.errors,
                       s.dropped, list(s.line)] for s in p.stats],
            "pitcher_line": pit(p.pitcher_line), "batter_line": bat(p.batter_line),
            "sequence": "".join(p.sequence()), "spot": list(p.spot()),
            "batted": p.batted, "grounder": p.grounder,
        },
        "state": [g.inning, g.top, g.outs, list(g.score), [pid_of(r) for r in g.bases], g.steps],
    }


def final_of(g: Game, teams: list) -> dict:
    return {
        "score": list(g.score), "inning": g.inning, "top": g.top, "outs": g.outs, "steps": g.steps,
        "is_over": g.is_over, "result_text": g.result_text, "called": g.called, "no_game": g.no_game,
        "suspended": g.suspended, "resumed": g.resumed, "suspended_at": g.suspended_at,
        "winner": None if g.winner is None else g.winner.short,
        "line_score": g.line_score(), "pitching_summary": g.pitching_summary(),
        "batting": [[x.pid] + bat(line) for x, line in g.batting_lines.items()],
        "pitching": [[x.pid] + pit(line) for x, line in g.pitching_lines.items()],
        "team_stats": [[s.runs, s.hits, s.at_bats, s.plate_appearances, s.strikeouts, s.walks, s.home_runs, s.errors,
                        s.dropped, list(s.line)] for s in g.stats],
        "events": [[k, v] for k, v in g.events.items()],
        "errors_by_pos": [[k, v] for k, v in g.errors_by_pos.items()],
        "range_lines": [[x.pid] + list(v) for x, v in g.range_lines.items()],
        "range_by_pos": [[k, v] for k, v in g.range_by_pos.items()],
        "lineage": [[[[x.pid, role] for x, role in chain] for chain in side] for side in g.lineage],
        "pitchers_used": [[p.pid for p in used] for used in g.pitchers_used],
        "counts": [g.pinch_hits, g.pinch_runs, g.bunts, list(g.one_points), list(g.challenges)],
        "decisions": [pid_of(g.winning_pitcher), pid_of(g.losing_pitcher), pid_of(g.save_pitcher)],
        "split_lines": [[k] + bat(v) for k, v in g.split_lines.items()],
        "look_lines": [bat(v) for v in g.look_lines],
        "arm_lines": [[k[0], k[1]] + bat(v) for k, v in g.arm_lines.items()],
        "depth_lines": [[k[0], k[1]] + bat(v) for k, v in g.depth_lines.items()],
        "one_point_line": bat(g.one_point_line),
        "fatigue": [[p.pid, g.fatigue(p)] for used in g.pitchers_used for p in used],
        # 경기 뒤 두 팀 선수 상태 (다음 경기로 넘어가는 것)
        "batters": [[b.pid, b.energy, b.fatigue] for t in (g.away, g.home) for b in t.org_batters],
        "pitchers": [[p.pid, p.energy, p.tired, p.skip_days, p.spot] for t in (g.away, g.home) for p in t.org_pitchers],
        "teams": [[t.order_idx, [b.pid for b in t.lineup], list(t.slot_positions), [b.pid for b in t.bench_today],
                   t.pitcher.pid, [p.pid for p in t.rotation_order], t.skips, t.spot_starts, t.travel_days]
                  for t in (g.away, g.home)],
    }


def pick_commands(g: Game, drv: random.Random, sides: tuple) -> list:
    """다음 차례 앞에서 넣을 지시를 고른다 (옵션에 맞는 것도, 일부러 안 맞는 것도 섞는다)."""
    out = []
    for ti in sides:
        team = (g.away, g.home)[ti]
        opt = g.options(team)
        if not opt:
            continue
        r = drv.random()
        cmd = None
        if opt["side"] == "field":
            if opt["advice"] is not None and r < 0.6:
                cmd = {"c": "pitcher", "p": opt["advice"][1].pid}
            elif r < 0.03 and opt["pitchers"]:
                cmd = {"c": "pitcher", "p": opt["pitchers"][drv.randrange(len(opt["pitchers"]))].pid}
            elif r < 0.06:
                cmd = {"c": "walk"}
            elif r < 0.12:
                cmd = {"c": "infield"}
            elif r < 0.14:
                cmd = {"c": "manual", "on": not opt["manual"]}
        else:
            bench, runners = opt["pinch_hit"], list(opt["pinch_run"])
            if r < 0.03 and bench:
                cmd = {"c": "pinch_hit", "p": bench[drv.randrange(len(bench))].pid}
            elif r < 0.06 and bench and runners:
                cmd = {"c": "pinch_run", "p": bench[drv.randrange(len(bench))].pid, "b": runners[drv.randrange(len(runners))]}
            elif r < 0.12:
                cmd = {"c": "steal"}
            elif r < 0.17:
                cmd = {"c": "bunt"}
            elif r < 0.20:
                cmd = {"c": "squeeze"}
            elif r < 0.24:
                cmd = {"c": "swing"}
        if cmd is not None:
            cmd["s"] = g.steps
            cmd["t"] = ti
            out.append(cmd)
    return out


def play(g: Game, spec: dict, steps: list | None, cmds_out: list | None = None) -> None:
    drv = random.Random(spec["drive"]) if "drive" in spec else None
    sides = tuple(spec.get("sides", (0, 1)))
    while not g.is_over:
        if drv is not None:
            for cmd in pick_commands(g, drv, sides):
                heard = g.command((g.away, g.home)[cmd["t"]], cmd)
                if cmds_out is not None:
                    cmds_out.append(cmd)
                if steps is not None:
                    steps.append({"command": cmd, "lines": heard})
        lines = g.play_next()
        if steps is not None:
            steps.append(step_of(g, lines))


def run_game(teams: list, spec: dict) -> dict:
    away, home = teams[spec["away"]], teams[spec["home"]]
    if spec.get("off_day"):
        away.off_day()
        home.off_day()
    if spec.get("travel"):
        away.travel_to(home)
        home.travel_to(home)
    g = Game(away, home, seed=spec["seed"], record_plays=spec.get("record", False),
             max_innings=spec.get("max_innings", MAX_INNINGS), doubleheader=spec.get("doubleheader", False),
             exhibition=spec.get("exhibition", False), rain_after=spec.get("rain_after"))
    steps = [] if spec.get("record") else None
    play(g, spec, steps)
    for r in spec.get("resume", []):
        if not g.suspended:
            break
        if spec.get("refit"):  # 멈춘 사이 1군을 떠난 선수: 3번 타순 타자와 마운드의 투수를 2군으로 내린다
            for t in (away, home):
                down = t.lineup[2]
                up = next((b for b in t.farm_batters if b.group == down.group), None)
                if up is not None and down in t.batters:
                    t.swap_batter(down, up)
                if t.farm_pitchers and t.pitcher in t.all_pitchers:
                    t.swap_pitcher(t.pitcher, t.farm_pitchers[0])
        g.resume(rain_after=r[0], doubleheader=r[1])
        play(g, spec, steps)
    out = {"spec": spec, "log": g.log, "final": final_of(g, teams)}
    if steps is not None:
        out["steps"] = steps
    if "injury" in spec and not g.suspended:
        hurt = injury.roll(g, spec.get("day", 0), random.Random(spec["injury"]))
        out["injuries"] = [[i.player.pid, i.part, i.days, i.back, i.text()] for i in hurt]
    return out


def run_through(setup: dict, spec: dict) -> dict:
    """한 팀의 지시를 기록해 두고(먼저 한 번 치른다), 새 팀으로 play_through에 넣어 다시 치른다."""
    teams = fresh(setup)
    g = Game(teams[spec["away"]], teams[spec["home"]], seed=spec["seed"])
    cmds: list = []
    play(g, spec, None, cmds)
    teams = fresh(setup)
    g2 = Game(teams[spec["away"]], teams[spec["home"]], seed=spec["seed"])
    g2.play_through(teams[(spec["away"], spec["home"])[spec["sides"][0]]], cmds)
    assert g2.log == g.log, "play_through가 처음 진행과 다르다"
    return {"spec": spec, "cmds": cmds, "log": g2.log, "final": final_of(g2, teams)}


def scenarios() -> list:
    n = 10
    tactics = [[25, "길게", "적극", "적극"], [40, "보통", "신중", "보통"], [50, "일찍", "보통", "신중"],
               [65, "보통", "적극", "적극"], [85, "길게", "보통", "보통"], [95, "일찍", "신중", "신중"],
               [15, "일찍", "적극", "보통"], [55, "보통", "보통", "적극"], [72, "길게", "신중", "보통"], [33, "보통", "적극", "신중"]]
    out = []
    # 한 경기씩: 시드 1~60, 대진을 돌려 가며. 셋 중 하나는 화면 기록을 켠다
    for s in range(1, 61):
        a = s % n
        h = (a + 1 + (s * 3) % (n - 1)) % n
        out.append({"name": f"single-{s}", "setup": {"tactics": tactics} if s % 2 else {},
                    "games": [{"away": a, "home": h, "seed": s * 37 + 5, "record": s % 3 == 0, "injury": s + 9000}]})
    # 연전: 같은 팀들이 120경기 (팀당 24경기). 감독 능력·성향을 여러 값으로
    games = []
    for d in range(24):
        order = list(range(n))
        random.Random(1000 + d).shuffle(order)
        for k in range(0, n, 2):
            games.append({"away": order[k], "home": order[k + 1], "seed": 50000 + d * 10 + k, "injury": 70000 + d * 10 + k,
                          "day": d, "off_day": d % 7 == 6, "travel": d % 3 == 0, "record": (d * 5 + k) % 11 == 0})
    out.append({"name": "series-tactics", "setup": {"tactics": tactics}, "games": games})
    games = [dict(g, seed=g["seed"] + 111111, injury=g["injury"] + 5) for g in games[:60]]
    out.append({"name": "series-default", "setup": {}, "games": games})
    # 비: 반 이닝 2~17 뒤에 멈춘다. 서스펜디드는 이어서 (다시 비, 더블헤더 둘째 경기 포함)
    games = []
    for i, rain in enumerate(list(range(2, 18)) * 3):
        games.append({"away": i % n, "home": (i + 3) % n, "seed": 800 + i, "rain_after": rain, "record": i % 4 == 0,
                      "resume": [[rain + 3 if i % 3 == 0 else None, i % 2 == 0], [None, False]], "injury": 880 + i})
    out.append({"name": "rain", "setup": {"tactics": tactics}, "games": games})
    games = [{"away": i % n, "home": (i + 4) % n, "seed": 850 + i, "rain_after": 2 + i % 7, "record": i % 4 == 1, "refit": True,
              "resume": [[None, i % 2 == 1]], "injury": 890 + i} for i in range(28)]
    out.append({"name": "refit", "setup": {"tactics": tactics}, "games": games})
    # 특별한 경기
    games = [{"away": i % n, "home": (i + 5) % n, "seed": 3000 + i, "max_innings": POSTSEASON_INNINGS, "record": i % 5 == 0}
             for i in range(40)]
    out.append({"name": "postseason", "setup": {"tactics": tactics}, "games": games})
    games = [{"away": i % n, "home": (i + 2) % n, "seed": 4000 + i, "exhibition": True, "max_innings": 9, "record": i % 4 == 0}
             for i in range(20)]
    out.append({"name": "exhibition", "setup": {}, "games": games})
    games = [{"away": i % n, "home": (i + 4) % n, "seed": 5000 + i, "doubleheader": i % 2 == 1} for i in range(30)]
    out.append({"name": "doubleheader", "setup": {"tactics": tactics}, "games": games})
    games = [{"away": i % n, "home": (i + 1) % n, "seed": 6000 + i} for i in range(30)]
    out.append({"name": "reliever-key", "setup": {"tactics": tactics, "reliever_key": True}, "games": games})
    for j, policy in enumerate([{"shift": "항상", "infield": "항상", "walk": "안 함"}, {"shift": "안 함", "infield": "안 함"},
                                {"hook": "일찍", "pinch": "적극", "play": "적극", "style": "수비형"},
                                {"hook": "길게", "pinch": "신중", "play": "신중", "style": "공격형"}]):
        games = [{"away": i % n, "home": (i + 7) % n, "seed": 7000 + j * 100 + i} for i in range(20)]
        out.append({"name": f"policy-{j}", "setup": {"tactics": tactics, "policy": policy}, "games": games})
    # 지시를 섞어 넣는 경기
    games = [{"away": i % n, "home": (i + 6) % n, "seed": 9000 + i, "drive": 12345 + i, "record": i % 3 == 0,
              "rain_after": 7 if i % 10 == 9 else None, "resume": [[None, False]]} for i in range(60)]
    out.append({"name": "drive", "setup": {"tactics": tactics}, "games": games})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="고도 이식용 기준 출력 (여러 조건의 경기)")
    ap.add_argument("--out", type=Path, required=True, help="쓸 JSON 파일")
    args = ap.parse_args()
    result = []
    total = 0
    for sc in scenarios():
        teams = fresh(sc["setup"])
        games = [run_game(teams, spec) for spec in sc["games"]]
        total += len(games)
        result.append({"name": sc["name"], "setup": sc["setup"], "games": games})
    setup = {"tactics": [[30, "보통", "적극", "적극"], [90, "일찍", "보통", "보통"]]}
    through = [run_through(setup, {"away": i % 10, "home": (i + 3) % 10, "seed": 11000 + i, "drive": 777 + i, "sides": [i % 2]})
               for i in range(20)]
    total += len(through)
    result.append({"name": "through", "setup": setup, "through": through})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n"
    if args.out.suffix == ".gz":  # 크기가 커서 보통은 눌러서 둔다 (mtime을 0으로 두어 내용이 같으면 파일도 같다)
        with open(args.out, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as f:
            f.write(text.encode("utf-8"))
    else:
        args.out.write_text(text, encoding="utf-8")
    print(f"{args.out}  ({args.out.stat().st_size:,} bytes) · 시나리오 {len(result)}개, 경기 {total}개")


if __name__ == "__main__":
    main()
