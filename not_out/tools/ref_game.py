"""고도(Godot) 이식용 기준 출력: 한 경기의 타석 결과 목록과 확률표.

시드와 두 팀을 받아 경기를 한 차례(play_next)씩 진행하고, 차례마다 중계 문장·타석 기록(Play)·주자 움직임(Move)과
그 타석에서 쓴 확률표(outcome_weights)를 JSON으로 적는다. 엔진은 건드리지 않고 바깥에서 엿본다
(확률표 계산은 난수를 쓰지 않아서 경기 결과가 바뀌지 않는다).

    uv run tools/ref_game.py --seed 7 --out /path/to/game_7.json            # teams.json의 앞 두 팀 (원정 0, 홈 1)
    uv run tools/ref_game.py --seed 7 --away 3 --home 웨일즈 --out g.json   # 번호나 약칭
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import engine.game as game_mod  # noqa: E402
from engine.at_bat import Outcome, outcome_weights  # noqa: E402
from engine.game import Game  # noqa: E402
from engine.team import load_teams  # noqa: E402

DATA = ROOT / "data" / "teams.json"
OUTCOMES = list(Outcome)


def pick(teams: list, key: str):
    if key.isdigit():
        return teams[int(key)]
    found = next((t for t in teams if key in (t.short, t.name)), None)
    if found is None:
        raise SystemExit(f"팀을 찾을 수 없습니다: {key} (가능: {', '.join(t.short for t in teams)})")
    return found


def name_of(x) -> str | None:
    return None if x is None else x.name


def run(seed: int, away_key: str, home_key: str) -> dict:
    teams = load_teams(DATA)
    away, home = pick(teams, away_key), pick(teams, home_key)
    if away is home:
        raise SystemExit("원정과 홈이 같은 팀입니다.")

    tables: list[dict] = []  # 이번 차례에 뽑은 타석의 입력과 확률표
    real = game_mod.resolve_at_bat

    def spy(b, p, rng, fatigue_penalty=0.0, batter_penalty=0.0, seen=0, park=None):
        w = outcome_weights(b, p, fatigue_penalty, batter_penalty, seen, park)
        outcome = real(b, p, rng, fatigue_penalty, batter_penalty, seen, park)
        tables.append({"batter": b.name, "pitcher": p.name, "fatigue_penalty": fatigue_penalty,
                       "batter_penalty": batter_penalty, "seen": seen, "park": name_of(park),
                       "weights": [w[o] for o in OUTCOMES], "outcome": outcome.name})
        return outcome

    game_mod.resolve_at_bat = spy
    try:
        g = Game(away, home, seed=seed, record_plays=True)
        steps = []
        while not g.is_over:
            tables.clear()
            lines = g.play_next()
            p = g.last_play
            steps.append({
                "lines": lines,
                "moves": [{"label": m.label, "inning": m.inning, "top": m.top, "outs": m.outs, "outs_after": m.outs_after,
                           "before": [name_of(r) for r in m.before], "after": [name_of(r) for r in m.after],
                           "scored": [r.name for r in m.scored]} for m in g.last_moves],
                "play": None if p is None else {
                    "kind": p.kind, "label": p.label, "batter": p.batter.name, "pitcher": p.pitcher.name,
                    "pitches": p.pitches, "seed": p.seed, "pos": p.pos, "looking": p.looking, "side": p.side,
                    "runs": p.runs, "inning": p.inning, "top": p.top, "outs": p.outs, "hit_run": p.hit_run,
                    "bases": [name_of(r) for r in p.bases], "after": [name_of(r) for r in p.after],
                    "scored": [r.name for r in p.scored], "out_at": [[r.name, base] for r, base in p.out_at],
                    "sequence": p.sequence(), "spot": list(p.spot()),
                },
                "at_bats": list(tables),
                "state": {"inning": g.inning, "top": g.top, "outs": g.outs, "score": list(g.score),
                          "bases": [name_of(r) for r in g.bases]},
            })
    finally:
        game_mod.resolve_at_bat = real
    return {
        "seed": seed, "away": away.name, "home": home.name, "park": g.park.name,
        "outcomes": [o.name for o in OUTCOMES],
        "steps": steps,
        "score": list(g.score), "innings": g.inning, "result_text": g.result_text,
        "line_score": g.line_score(), "pitching_summary": g.pitching_summary(), "log": g.log,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="고도 이식용 기준 출력 (한 경기의 타석 결과와 확률표)")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--away", default="0", help="원정 팀: teams.json 번호나 약칭 (기본 0)")
    ap.add_argument("--home", default="1", help="홈 팀: teams.json 번호나 약칭 (기본 1)")
    ap.add_argument("--out", type=Path, required=True, help="쓸 JSON 파일")
    args = ap.parse_args()
    data = run(args.seed, args.away, args.home)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    plays = sum(1 for s in data["steps"] if s["play"])
    tables = sum(len(s["at_bats"]) for s in data["steps"])
    print(f"{args.out}  ({args.out.stat().st_size:,} bytes)")
    print(f"{data['away']} {data['score'][0]} : {data['score'][1]} {data['home']} · 차례 {len(data['steps'])}, 타석 기록 {plays}, 확률표 {tables}")


if __name__ == "__main__":
    main()
