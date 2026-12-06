"""팀 풀 데이터 생성기.

리그는 config.NUM_TEAMS 만큼 이 풀의 앞쪽 팀을 쓴다.
팀을 더 쓰고 싶으면 TEAM_POOL에 추가하고 다시 실행하면 된다.

    uv run tools/make_teams.py            # data/teams.json 재생성 (시드 고정)
    uv run tools/make_teams.py --seed 9   # 다른 선수 구성
"""

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "teams.json"
sys.path.insert(0, str(ROOT))

# 선수 한 명을 만드는 부품(이름, 좌우, 수비력, 구종, 잠재력)은 오프시즌 신인 생성과 함께 쓰도록 엔진에 있다
from engine.player import batter_style, leg_grade  # noqa: E402
from engine.newplayer import (  # noqa: E402
    FARM_BATTER_TEMPLATES, FARM_PITCHERS, GIVEN, GIVEN_FARM, SURNAMES, SWITCH_HITTERS,
    FOREIGN_POSITIONS, arm_for, batter_extras, clamp, foreign_batter, foreign_pitcher, initial_career, pitcher_extras,
)

# (연고지 팀명, 약칭, 내부용 팀 컬러, 감독 성향: 공격형 / 균형형 / 수비형 — engine/team.py의 MANAGER_STYLES)
TEAM_POOL = [
    ("서울 호크스", "호크스", "#1E5AA8", "균형형"),
    ("부산 웨일즈", "웨일즈", "#C8102E", "수비형"),
    ("인천 마린즈", "마린즈", "#0B2545", "공격형"),
    ("대구 블레이즈", "블레이즈", "#F26B21", "균형형"),
    ("광주 피닉스", "피닉스", "#6A1B9A", "공격형"),
    ("대전 스타즈", "스타즈", "#2E7D32", "수비형"),
    ("수원 나이츠", "나이츠", "#37474F", "균형형"),
    ("울산 샤크스", "샤크스", "#00838F", "공격형"),
    ("청주 레인저스", "레인저스", "#8D6E63", "수비형"),
    ("제주 오션스", "오션스", "#0288D1", "균형형"),
]

# 타순별 성향: (컨택, 파워, 선구안, 주력) 기준값
LINEUP_SLOTS = [
    ("CF", (60, 38, 57, 72)),
    ("2B", (58, 42, 54, 64)),
    ("RF", (60, 60, 58, 50)),
    ("1B", (55, 72, 55, 36)),
    ("3B", (54, 64, 50, 42)),
    ("LF", (53, 52, 50, 54)),
    ("DH", (50, 58, 47, 38)),
    ("C", (46, 44, 45, 30)),
    ("SS", (48, 34, 49, 68)),
]
ROTATION_SIZE = 4


BULLPEN_SIZE = 7  # 기본 불펜: 중간계투 6명 + 마무리 1명

# ---- KBO 1군 엔트리: 28명 등록, 경기당 26명 출장 ----
# 투수 14 (선발 5 + 중간계투 8 + 마무리 1), 포수 2, 내야수 7 (지명타자 포함), 외야수 5
ROSTER_SIZE = 28
EXTRA_STARTERS = 1  # 5선발
EXTRA_RELIEVERS = 2
# 벤치 타자 5명: (포지션, (컨택, 파워, 선구안, 주력))
# ---- 2군 37명: 투수 18 (선발 7 + 불펜 11), 포수 4, 내야수 9, 외야수 6 ----
ORG_SIZE = 65  # KBO 구단 소속 선수 정원 (외국인 선수 3명은 따로)
FOREIGN_PITCHERS = 2  # 외국인 선발 (타자는 1명)
FARM_BATTERS = {"C": 4, "IF": 9, "OF": 6}
BENCH_SLOTS = [
    ("C", (44, 40, 43, 30)),
    ("2B", (51, 38, 48, 60)),
    ("3B", (48, 54, 46, 44)),
    ("CF", (52, 40, 48, 68)),
    ("LF", (49, 56, 46, 50)),
]


def make_pool(seed: int) -> list[dict]:
    rng = random.Random(seed)
    used: set[str] = set()

    def name(r: random.Random) -> str:
        given = GIVEN_FARM if r is not rng and len(used) >= 280 else GIVEN
        while True:
            n = r.choice(SURNAMES) + r.choice(given)
            if n not in used:
                used.add(n)
                return n

    teams = []
    pit_adjs = []
    bat_adjs = []
    for full, short, color, manager in TEAM_POOL:
        bat_adj = rng.gauss(0, 3)  # 팀 전력 차이
        pit_adj = rng.gauss(0, 3)
        pit_adjs.append(pit_adj)
        bat_adjs.append(bat_adj)
        lineup = []
        for pos, base in LINEUP_SLOTS:
            c, p, e, s = (clamp(b + bat_adj + rng.gauss(0, 5)) for b in base)
            lineup.append({"name": name(rng), "position": pos, "contact": c, "power": p, "eye": e, "speed": s})
        rotation = []
        for i in range(ROTATION_SIZE):
            ace = (ROTATION_SIZE - 1 - i) * 2.5  # 1선발이 가장 강함
            rotation.append({
                "name": name(rng),
                "stuff": clamp(50 + ace + pit_adj + rng.gauss(0, 5)),
                "control": clamp(50 + ace + pit_adj + rng.gauss(0, 5)),
                "stamina": clamp(60 + rng.gauss(0, 8)),
                "role": "SP",
            })
        teams.append({"name": full, "short": short, "color": color, "manager": manager, "rotation": rotation, "lineup": lineup})

    # 불펜은 별도 난수로 만들어, 불펜 구성을 바꿔도 기존 타자·선발이 그대로 유지되게 한다
    rng2 = random.Random(seed + 1)
    for team, pit_adj in zip(teams, pit_adjs):
        bullpen = []
        for i in range(BULLPEN_SIZE):
            closer = i == BULLPEN_SIZE - 1
            bonus = 8 if closer else 0
            bullpen.append({
                "name": name(rng2),
                "stuff": clamp(50 + bonus + pit_adj + rng2.gauss(0, 5)),
                "control": clamp(48 + bonus + pit_adj + rng2.gauss(0, 5)),
                "stamina": clamp(50 + rng2.gauss(0, 8)),
                "role": "CL" if closer else "RP",
            })
        team["bullpen"] = bullpen

    # 28명 엔트리를 채우는 추가 선수도 별도 난수로 만든다 (기존 선수 유지)
    rng3 = random.Random(seed + 2)
    for team, pit_adj, bat_adj in zip(teams, pit_adjs, bat_adjs):
        for i in range(EXTRA_STARTERS):
            team["rotation"].append({
                "name": name(rng3),
                "stuff": clamp(47 - 2 * i + pit_adj + rng3.gauss(0, 5)),
                "control": clamp(47 - 2 * i + pit_adj + rng3.gauss(0, 5)),
                "stamina": clamp(60 + rng3.gauss(0, 8)),
                "role": "SP",
            })
        for _ in range(EXTRA_RELIEVERS):
            team["bullpen"].append({
                "name": name(rng3),
                "stuff": clamp(48 + pit_adj + rng3.gauss(0, 5)),
                "control": clamp(46 + pit_adj + rng3.gauss(0, 5)),
                "stamina": clamp(50 + rng3.gauss(0, 8)),
                "role": "RP",
            })
        bench = []
        for pos, base in BENCH_SLOTS:
            c, p, e, sp = (clamp(b + bat_adj + rng3.gauss(0, 5)) for b in base)
            bench.append({"name": name(rng3), "position": pos, "contact": c, "power": p, "eye": e, "speed": sp})
        team["bench"] = bench
        total = len(team["lineup"]) + len(bench) + len(team["rotation"]) + len(team["bullpen"])
        assert total == ROSTER_SIZE, (team["name"], total)

    # 나이와 내구력(시즌 체력이 얼마나 잘 버티는지)도 별도 난수로 부여
    rng4 = random.Random(seed + 3)
    for team in teams:
        for player in team["lineup"] + team["bench"] + team["rotation"] + team["bullpen"]:
            player["age"] = max(19, min(39, round(rng4.gauss(27.5, 4.2))))
            player["durability"] = max(20, min(90, round(rng4.gauss(50, 13))))

    # 2군: 1군 28명 + 2군 37명 = 구단 소속 선수 65명 (KBO 정원)
    rng5 = random.Random(seed + 4)

    def body() -> dict:
        return {
            "age": max(19, min(38, round(rng5.gauss(24.5, 4.0)))),
            "durability": max(20, min(90, round(rng5.gauss(50, 13)))),
        }

    for team, pit_adj, bat_adj in zip(teams, pit_adjs, bat_adjs):
        batters, pitchers = [], []
        for group, count in FARM_BATTERS.items():
            templates = FARM_BATTER_TEMPLATES[group]
            for i in range(count):
                pos, base = templates[i % len(templates)]
                c, pw, e, sp = (clamp(b + bat_adj * 0.5 + rng5.gauss(0, 6)) for b in base)
                batters.append({"name": name(rng5), "position": pos, "contact": c, "power": pw, "eye": e,
                                "speed": sp, **body()})
        for role, count, stuff, control, stamina in FARM_PITCHERS:
            for _ in range(count):
                pitchers.append({
                    "name": name(rng5),
                    "stuff": clamp(stuff + pit_adj * 0.5 + rng5.gauss(0, 6)),
                    "control": clamp(control + pit_adj * 0.5 + rng5.gauss(0, 6)),
                    "stamina": clamp(stamina + rng5.gauss(0, 8)),
                    "role": role,
                    **body(),
                })
        team["farm"] = {"batters": batters, "pitchers": pitchers}
        assert ROSTER_SIZE + len(batters) + len(pitchers) == ORG_SIZE, team["name"]

    # 좌우, 수비력, 구종도 별도 난수로 부여 (기존 능력치 유지)
    rng6 = random.Random(seed + 5)
    for team in teams:
        first = team["lineup"] + team["bench"]
        for b in first + team["farm"]["batters"]:
            b.update(batter_extras(rng6, b["position"], farm=b not in first))
        for p in team["rotation"] + team["bullpen"] + team["farm"]["pitchers"]:
            p.update(pitcher_extras(rng6, p["role"]))
    righties = [b for t in teams for b in t["lineup"] + t["bench"] + t["farm"]["batters"] if b["throws"] == "R"]
    for b in rng6.sample(righties, SWITCH_HITTERS):
        b["bats"] = "S"

    # 잠재력과 프로 연차도 별도 난수로 부여 (기존 능력치 유지)
    rng7 = random.Random(seed + 6)
    for team in teams:
        for b in team["lineup"] + team["bench"] + team["farm"]["batters"]:
            b.update(initial_career(rng7, (b["contact"] + b["power"] + b["eye"]) / 3, b["age"]))
        for p in team["rotation"] + team["bullpen"] + team["farm"]["pitchers"]:
            p.update(initial_career(rng7, (p["stuff"] + p["control"]) / 2, p["age"]))

    # 구단 스카우트도 별도 난수로 부여 (선수 능력치 유지)
    rng8 = random.Random(seed + 7)
    for team in teams:
        team["scout"] = {
            "name": name(rng8),
            "skill": max(20, min(90, round(rng8.gauss(50, 15)))),
            "focus": rng8.choice(["균형", "균형", "투수", "타자"]),
        }
    for team in teams:  # 평판은 실력을 어느 정도만 반영한다 (engine/scouting.py의 REPUTATION_NOISE와 같은 폭)
        skill = team["scout"]["skill"]
        team["scout"].update(reputation=max(15, min(95, round(skill + rng8.gauss(0, 8)))), hired=0)
    for team in teams:  # 계약이 한꺼번에 끝나지 않도록 남은 기간을 다르게 둔다 (스카우트 계약은 4년)
        team["scout"]["contract_end"] = rng8.randint(2, 4)

    # 감독: 성향은 TEAM_POOL에서, 육성 능력·평판·계약은 별도 난수로 (감독 계약은 3년)
    rng9 = random.Random(seed + 8)
    for team in teams:
        develop = max(20, min(90, round(rng9.gauss(50, 14))))
        team["head"] = {
            "name": name(rng9), "style": team["manager"], "develop": develop,
            "reputation": max(15, min(95, round(develop + rng9.gauss(0, 8)))),
            "hired": 0, "contract_end": rng9.randint(1, 3),
        }

    # 감독의 운영 능력과 운영 성향도 별도 난수로 (기존 값 유지)
    rng10 = random.Random(seed + 9)
    for team in teams:
        team["head"].update(
            tactics=max(20, min(90, round(rng10.gauss(50, 14)))),
            hook=rng10.choice(["길게", "보통", "일찍"]),
            pinch=rng10.choice(["적극", "보통", "신중"]),
        )

    # 감독의 작전 성향(도루·번트)도 별도 난수로 (기존 값 유지)
    rng11 = random.Random(seed + 10)
    for team in teams:
        team["head"]["play"] = rng11.choice(["적극", "보통", "신중"])

    # 투수의 투구 폼도 별도 난수로 (기존 값 유지). 이미 가진 구종에 맞게 비율을 기울인다
    rng12 = random.Random(seed + 11)
    for team in teams:
        for p in team["rotation"] + team["bullpen"] + team["farm"]["pitchers"]:
            p["arm"] = arm_for(rng12, p["throws"], p["repertoire"])

    # 외국인 선수도 별도 난수로 (기존 선수 유지): 구단마다 선발 2명은 로테이션의 가장 약한 두 명 자리에,
    # 타자 1명은 외국인 시장과 같은 비율로 뽑은 포지션의 주전 자리에 들어가고, 밀린 선수는 2군으로 간다 (구단 소속 68명)
    rng13 = random.Random(seed + 12)
    first = [x for t in teams for x in t["lineup"] + t["bench"] + t["rotation"] + t["bullpen"]]
    level = sum((x["contact"] + x["power"] + x["eye"]) / 3 if "contact" in x else (x["stuff"] + x["control"]) / 2
                for x in first) / len(first)
    names = {x["name"] for t in teams for x in t["lineup"] + t["bench"] + t["rotation"] + t["bullpen"]
             + t["farm"]["batters"] + t["farm"]["pitchers"]}
    for team in teams:
        weak = sorted(team["rotation"], key=lambda p: p["stuff"] + p["control"])[:FOREIGN_PITCHERS]
        for old in weak:
            i = team["rotation"].index(old)
            team["rotation"][i] = foreign_pitcher(rng13, names, level)
            team["farm"]["pitchers"].append(old)
        pos = rng13.choices(list(FOREIGN_POSITIONS), weights=list(FOREIGN_POSITIONS.values()), k=1)[0]
        old = next(b for b in team["lineup"] if b["position"] == pos)
        i = team["lineup"].index(old)
        team["lineup"][i] = foreign_batter(rng13, pos, names, level)
        team["farm"]["batters"].append(old)
    return teams


def add_batter_types(teams: list[dict]) -> list[dict]:
    """타자 유형과 주력 등급: 난수 없이 지금 능력치로 정한다 (기존 능력치는 그대로)."""
    for team in teams:
        for b in team["lineup"] + team["bench"] + team["farm"]["batters"]:
            b["style"] = batter_style(b["contact"], b["power"])
            b["legs"] = leg_grade(b["speed"])
    return teams


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=2026)
    args = p.parse_args()
    OUT.write_text(json.dumps(add_batter_types(make_pool(args.seed)), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{OUT} — {len(TEAM_POOL)}개 팀 생성")


if __name__ == "__main__":
    main()
