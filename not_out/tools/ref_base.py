"""고도(Godot) 이식용 기준 출력: 기반(난수·헬퍼·선수)과 타석 확률표.

다른 언어로 옮긴 엔진이 파이썬과 같은 값을 내는지 비교할 JSON을 뽑는다. 엔진의 규칙·수치는 건드리지 않는다.
실수는 JSON에 가장 짧은 표기로 적혀서, 다시 읽으면 같은 값(비트까지)이 된다.

    uv run tools/ref_base.py --out /path/to/ref     # rng.json helpers.json players.json at_bat.json
"""

import argparse
import datetime as dt
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.at_bat import (  # noqa: E402
    Outcome, familiarity, outcome_weights, pitch_style, pitches_thrown, platoon_edge, resolve_at_bat,
)
from engine.ballpark import DEFAULT_PARK, PARKS, league_norm, park_for  # noqa: E402
from engine.fmt import ljust, rjust, width  # noqa: E402
from engine.josa import josa  # noqa: E402
from engine.player import Batter, Pitcher, contract_years, first_contract  # noqa: E402
from engine.salary import money  # noqa: E402

DATA = ROOT / "data" / "teams.json"

INT_SEEDS = [0, 1, 5, 7, 42, 2**31 - 1, 2**32, 2**40 + 123, -3, 123456789012345678901234567890]
STR_SEEDS = ["", "view-7", "park-서울", "park-shape-제주", "5:3:draft", "number-호크스-12-구시현", "allstar-5", "world-11"]
FLOAT_SEEDS = [0.0, 0.5, 1.0, 1.5, 0.123456789, 0.7319939418114051, 12345.678, 0.9999999999999999, 3.0e-7]


def rng_script(rng: random.Random) -> list:
    """정해진 순서로 난수 메서드를 부르고 결과를 차례로 적는다 (엔진이 쓰는 메서드 전부)."""
    out: list = []

    def rec(name: str, value) -> None:
        out.append([name, value])

    for _ in range(10):
        rec("random", rng.random())
    for _ in range(5):  # 홀수 번: gauss가 남겨 둔 값이 다음 호출로 이어지는지
        rec("gauss(0,1)", rng.gauss(0, 1))
    rec("random", rng.random())
    for _ in range(4):
        rec("gauss(50,12)", rng.gauss(50, 12))
    for _ in range(5):
        rec("randrange(2**31)", rng.randrange(2**31))
    for _ in range(5):
        rec("randrange(10)", rng.randrange(10))
    for _ in range(3):
        rec("randrange(3,9)", rng.randrange(3, 9))
    rec("randrange(1)", rng.randrange(1))
    for _ in range(5):
        rec("randint(1,6)", rng.randint(1, 6))
    rec("randint(0,2**40)", rng.randint(0, 2**40))
    rec("randint(-5,5)", rng.randint(-5, 5))
    for _ in range(3):
        rec("uniform(1.08,1.22)", rng.uniform(1.08, 1.22))
    seq = ["a", "b", "c", "d", "e", "f", "g", "h", "i"]
    for _ in range(5):
        rec("choice(9)", rng.choice(seq))
    for _ in range(5):
        rec("choices(CWF,4,3,3)", rng.choices(("C", "W", "F"), weights=(4, 3, 3))[0])
    for _ in range(3):
        rec("choices(9)", rng.choices(seq)[0])
    rec("choices(9,k=4)", rng.choices(seq, weights=[0.1, 0.2, 0.3, 0.05, 0.05, 0.1, 0.1, 0.05, 0.05], k=4))
    deck = list(range(10))
    rng.shuffle(deck)
    rec("shuffle(10)", deck)
    one = [1]
    rng.shuffle(one)
    rec("shuffle(1)", one)
    for _ in range(3):
        rec("gauss(0,1)", rng.gauss(0, 1))
    rec("random", rng.random())
    return out


def dump_rng() -> dict:
    rows = []
    for kind, seeds in (("int", INT_SEEDS), ("str", STR_SEEDS), ("float", FLOAT_SEEDS)):
        for s in seeds:
            # 큰 정수는 JSON 숫자로 못 읽는 쪽이 있어 글자로 적는다
            rows.append({"kind": kind, "seed": str(s) if kind == "int" else s, "calls": rng_script(random.Random(s))})
    # 씨앗을 다시 주면 gauss가 남겨 둔 값도 지워진다
    r = random.Random(3)
    r.gauss(0, 1)
    r.seed(3)
    reseed = [r.gauss(0, 1), r.gauss(0, 1), r.random()]
    # 긴 줄: 624개 상태가 여러 번 도는지
    r = random.Random(20261207)
    long_run = [r.random() for _ in range(2000)][-5:]
    return {"python": sys.version.split()[0], "seeds": rows, "reseed": reseed, "long_run_tail": long_run}


def dump_helpers() -> dict:
    halves = [0.5, 1.5, 2.5, 3.5, -0.5, -1.5, -2.5, 0.49999999999999994, 2.4999999999999996, 1e15 + 0.5, 4503599627370497.5,
              7.3, -7.3, 7.5, 7.7, 1234.5, 1235.5, 0.0, -0.0, 99.99]
    digits = [(2.675, 2), (0.125, 2), (0.375, 2), (1.005, 2), (2.5, 0), (0.05, 1), (0.15, 1), (0.25, 1), (0.35, 1), (4.449, 1),
              (0.2605, 3), (0.2615, 3), (4.015, 2), (4.025, 2), (-0.125, 2), (123456.789, 1), (1e-7, 3), (0.3, 1), (15.85, 1),
              (5.55, 1), (1.45, 1), (2.345, 2), (1000000.125, 2)]
    ints = [(1250, -2), (1350, -2), (-1250, -2), (15, -1), (25, -1), (-15, -1), (12345, -2), (5, -1), (149, -2), (150, -2)]
    divs = [(7, 2), (-7, 2), (7, -2), (-7, -2), (0, 5), (-1, 10000), (-10000, 10000), (-10001, 10000), (123456, 10000), (5, 5),
            (-5, 5), (-1, 3), (1, -3)]
    fdivs = [(7.5, 2.0), (-7.5, 2.0), (7.5, -2.0), (-0.5, 1.0), (5.0, 0.3)]
    fmt_values = [0.0, 0.5, 1.5, 2.5, 0.125, 0.375, 2.675, 0.05, 0.15, 0.25, 0.35, 4.5, 4.015, 0.2605, 0.2615, 15.85, 99.95, 1234.5,
                  -0.05, -1.5, 0.004, 0.0005, 0.9995, 100.0, 122.0, 99.5, 3.2, 1.3, 0.8, 1e-5, 123456.0, 1234567.0, 0.1, 1 / 3]
    specs = [".0f", ".1f", ".2f", ".3f", ".1%", ".0%", "+.1f", "+.2f", "+.3f", "+.0f", ",.0f", "g", ">7.2f", ">8,.0f", "+5.1f"]
    int_values = [0, 7, 999, 1000, 12345, 1234567, -1, -1000, -1234567]
    sums = [[0.1] * 10, [0.195, 0.086, 0.01, 0.158, 0.043, 0.004, 0.022], [1e16, 1.0, -1e16], [1.0, 1e100, 1.0, -1e100],
            [0.1, 0.2, 0.3], [3, 0.1, 0.2], [1, 2, 3], [], [0.12, 0.0, 0.18, 0.06], [1e-16, 1.0, 1e-16, 1e-16, 1e-16]]
    words = ["호크스", "웨일즈", "서울", "부산", "구시현", "노준혁", "김철", "ABC", "", "팀1", "돔"]
    pairs = ["은는", "을를", "이가", "과와", "으로"]
    texts = ["서울 호크스", "ABC", "가a나b", "", "1루수", "―", "ㄱ"]
    days = [(2024, 2, 28), (2024, 2, 29), (2024, 12, 31), (2025, 3, 31), (2026, 3, 28), (2026, 12, 7), (2027, 1, 1),
            (2100, 2, 28), (2000, 2, 29), (1999, 12, 31), (2038, 7, 31)]
    steps = [-400, -1, 0, 1, 2, 7, 30, 59, 365, 366, 1000]
    return {
        "round": [[x, round(x)] for x in halves],
        "round_digits": [[x, n, round(x, n)] for x, n in digits],
        "round_int": [[x, n, round(x, n)] for x, n in ints],
        "floordiv": [[a, b, a // b, a % b] for a, b in divs],
        "floordiv_float": [[a, b, a // b, a % b] for a, b in fdivs],
        "format": [[x, spec, format(x, spec)] for x in fmt_values for spec in specs],
        "format_int": [[n, format(n, ","), format(n, ">6,"), format(n, "+d")] for n in int_values],
        "sum": [[xs, sum(xs)] for xs in sums],
        "josa": [[w, p, josa(w, p)] for w in words for p in pairs],
        "width": [[t, width(t), ljust(t, 8) + "|", rjust(t, 8) + "|"] for t in texts],
        "money": [[n, money(n)] for n in (0, 3000, 9999, 10000, 10500, 12500, 13500, 158000, 800000, 1234567, 99950, 100050)],
        "dates": [
            {"date": list(d), "weekday": dt.date(*d).weekday(), "ordinal": dt.date(*d).toordinal(),
             "plus": [[k, list((dt.date(*d) + dt.timedelta(days=k)).timetuple()[:3])] for k in steps]}
            for d in days
        ],
        "contract": [[age, pro, contract_years(age), first_contract(age, pro)] for age in range(18, 42) for pro in (0, 3, 7, 8, 9, 12, 15)],
    }


def batter_row(b: Batter) -> dict:
    row = {"to_dict": b.to_dict(), "value": b.value, "overall": b.overall, "group": b.group, "hand_label": b.hand_label,
           "side_vs_R": b.side_against("R"), "side_vs_L": b.side_against("L"), "contract": b.contract,
           "drain_mult": b.drain_mult, "bat_rating": b.bat_rating, "condition_penalty": b.condition_penalty}
    b.spend(37.5)
    row["after_spend"] = [b.energy, b.condition_penalty, b.bat_rating]
    b.recover(4.0)
    row["after_recover"] = b.energy
    b.energy = 100.0
    return row


def pitcher_row(p: Pitcher) -> dict:
    row = {"to_dict": p.to_dict(), "value": p.value, "overall": p.overall, "hand_label": p.hand_label, "arm_label": p.arm_label,
           "is_starter": p.is_starter, "contract": p.contract, "drain_mult": p.drain_mult, "max_pitches": p.max_pitches,
           "capacity": p.capacity, "recovery": p.recovery, "rested": p.rested,
           "style": pitch_style(p), "familiarity": [familiarity(p, n) for n in range(4)]}
    p.spend(52.0)
    p.spot = True
    p.tired = 31.0
    row["after_spend"] = [p.energy, p.capacity, p.rested, p.condition_penalty]
    p.energy, p.spot, p.tired = 100.0, False, 0.0
    return row


def load_rosters() -> list[dict]:
    """teams.json의 선수를 그대로 선수 객체로 만든다 (Team 없이: Team은 다음 단계에서 옮긴다)."""
    teams = []
    for t in json.loads(DATA.read_text(encoding="utf-8")):
        farm = t.get("farm", {})
        teams.append({
            "name": t["name"], "short": t["short"],
            "batters": [Batter(**b) for key in ("lineup", "bench") for b in t.get(key, [])]
                       + [Batter(**b) for b in farm.get("batters", [])],
            "pitchers": [Pitcher(**p) for key in ("rotation", "bullpen") for p in t.get(key, [])]
                        + [Pitcher(**p) for p in farm.get("pitchers", [])],
            "first_team": (len(t["lineup"]) + len(t.get("bench", [])), len(t["rotation"]) + len(t["bullpen"])),
        })
    return teams


def dump_players(teams: list[dict]) -> dict:
    return {"teams": [{"name": t["name"], "short": t["short"],
                       "batters": [batter_row(b) for b in t["batters"]],
                       "pitchers": [pitcher_row(p) for p in t["pitchers"]]} for t in teams]}


OUTCOMES = list(Outcome)


def dump_at_bat(teams: list[dict]) -> dict:
    parks = {name: {"label": p.label, "alley_distance": p.alley_distance, "hr_factor": p.hr_factor,
                    "reach": [p.reach("L"), p.reach("R")],
                    "raw": [list(p.raw_factors("L")), list(p.raw_factors("R"))],
                    "factors": [list(p.factors("L")), list(p.factors("R"))]}
             for name, p in {**PARKS, "기준": DEFAULT_PARK}.items()}
    # 타자(1군) × 다음 팀 투수(1군), 조건 4가지. 값: 결과 9종의 가중치 (Outcome 순서)
    grid = []
    for i, t in enumerate(teams):
        other = teams[(i + 1) % len(teams)]
        home_park, away_park = park_for(other["name"]), park_for(t["name"])
        cases = [(0.0, 0.0, 0, None), (3.5, 1.2, 1, home_park), (7.25, 0.0, 2, home_park), (0.0, 4.0, 3, away_park)]
        nb, np_ = t["first_team"][0], other["first_team"][1]
        rows = []
        for bi, b in enumerate(t["batters"][:nb]):
            for pi, p in enumerate(other["pitchers"][:np_]):
                for ci, (fat, pen, seen, park) in enumerate(cases):
                    w = outcome_weights(b, p, fat, pen, seen, park)
                    rows.append([bi, pi, ci, platoon_edge(b, p), [w[o] for o in OUTCOMES]])
        grid.append({"batting": i, "pitching": (i + 1) % len(teams),
                     "cases": [[fat, pen, seen, park.name if park else None] for fat, pen, seen, park in cases],
                     "rows": rows})
    # 난수를 쓰는 부분: 투구 수와 타석 결과 뽑기
    rng = random.Random(11)
    thrown = [[o.name, [pitches_thrown(o, rng) for _ in range(12)]] for o in OUTCOMES]
    rng = random.Random(12)
    draws = []
    t0, t1 = teams[0], teams[1]
    park = park_for(t1["name"])
    for n in range(300):
        b = t0["batters"][n % t0["first_team"][0]]
        p = t1["pitchers"][(n // 3) % t1["first_team"][1]]
        draws.append(resolve_at_bat(b, p, rng, (n % 5) * 1.5, (n % 3) * 0.8, n % 4, park if n % 2 else None).name)
    return {"outcomes": [[o.name, o.value, o.is_hit, o.is_at_bat] for o in OUTCOMES],
            "norm": list(league_norm(list(PARKS.values()))), "parks": parks, "grid": grid,
            "pitches_thrown": thrown, "draws": draws}


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{path}  ({path.stat().st_size:,} bytes)")


def main() -> None:
    ap = argparse.ArgumentParser(description="고도 이식용 기준 출력 (기반·타석 확률표)")
    ap.add_argument("--out", type=Path, required=True, help="JSON을 쓸 폴더")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    write(args.out / "rng.json", dump_rng())
    write(args.out / "helpers.json", dump_helpers())
    write(args.out / "players.json", dump_players(load_rosters()))
    write(args.out / "at_bat.json", dump_at_bat(load_rosters()))


if __name__ == "__main__":
    main()
