"""팀 풀 데이터 생성기.

리그는 config.NUM_TEAMS 만큼 이 풀의 앞쪽 팀을 쓴다.
팀을 더 쓰고 싶으면 TEAM_POOL에 추가하고 다시 실행하면 된다.

    uv run tools/make_teams.py            # data/teams.json 재생성 (시드 고정)
    uv run tools/make_teams.py --seed 9   # 다른 선수 구성
"""

import argparse
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "teams.json"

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

SURNAMES = list("김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지엄채원천방공현")
GIVEN = [
    "민준", "서준", "도윤", "예준", "시우", "하준", "주원", "지호", "지후", "준우",
    "현우", "준서", "도현", "건우", "우진", "선우", "서진", "민재", "현준", "연우",
    "유준", "정우", "승우", "승현", "시윤", "준혁", "은우", "지환", "승민", "지훈",
    "유찬", "윤우", "민성", "준영", "시후", "진우", "지원", "수호", "재윤", "시현",
    "태윤", "한결", "태민", "동현", "재민", "성민", "민혁", "태양", "강민", "동혁",
    "재현", "은찬", "시원", "태경", "준혁", "승호", "현수", "우빈", "도훈", "상우",
]
# 2군 선수용 추가 이름 (기존 선수 이름이 바뀌지 않도록 별도 목록으로 둔다)
GIVEN_FARM = GIVEN + [
    "성현", "재원", "지성", "태현", "영준", "민호", "정민", "경민", "세준", "형준",
    "동욱", "상현", "기현", "주환", "병찬", "석진", "용준", "인호", "창민", "효준",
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


def clamp(v: float) -> int:
    return max(20, min(95, round(v)))


BULLPEN_SIZE = 7  # 기본 불펜: 중간계투 6명 + 마무리 1명

# ---- KBO 1군 엔트리: 28명 등록, 경기당 26명 출장 ----
# 투수 14 (선발 5 + 중간계투 8 + 마무리 1), 포수 2, 내야수 7 (지명타자 포함), 외야수 5
ROSTER_SIZE = 28
EXTRA_STARTERS = 1  # 5선발
EXTRA_RELIEVERS = 2
# 벤치 타자 5명: (포지션, (컨택, 파워, 선구안, 주력))
# ---- 2군 37명: 투수 18 (선발 7 + 불펜 11), 포수 4, 내야수 9, 외야수 6 ----
ORG_SIZE = 65  # KBO 구단 소속 선수 정원
FARM_BATTERS = {"C": 4, "IF": 9, "OF": 6}
FARM_BATTER_TEMPLATES = {
    "C": [("C", (42, 38, 42, 30))],
    "IF": [("2B", (48, 36, 46, 58)), ("3B", (46, 50, 44, 44)), ("SS", (47, 38, 45, 62)), ("1B", (46, 54, 45, 36))],
    "OF": [("CF", (49, 38, 46, 66)), ("LF", (47, 52, 44, 50)), ("RF", (48, 48, 45, 54))],
}
# (역할, 인원, 구위, 제구, 체력) 기준값
FARM_PITCHERS = [("SP", 7, 44, 44, 58), ("RP", 11, 45, 43, 50)]

BENCH_SLOTS = [
    ("C", (44, 40, 43, 30)),
    ("2B", (51, 38, 48, 60)),
    ("3B", (48, 54, 46, 44)),
    ("CF", (52, 40, 48, 68)),
    ("LF", (49, 56, 46, 50)),
]


# ---- 좌우 ----
LEFTY_PITCHER_RATE = 0.28
# 왼손으로 던지는 야수는 1루수·외야수·지명타자뿐이다
LEFT_THROW_RATE = {"1B": 0.30, "LF": 0.22, "CF": 0.22, "RF": 0.22, "DH": 0.15}
LEFT_THROWER_BATS_RIGHT = 0.06  # 좌투우타 (드묾)
RIGHT_THROWER_BATS_LEFT = 0.28  # 우투좌타
SWITCH_HITTERS = 4  # 스위치 히터(우투양타) 수: 리그 전체 650명의 1% 미만

# ---- 수비력: 포지션별 기준값 ----
FIELDING_BASE = {"C": 52, "SS": 56, "2B": 54, "CF": 55, "3B": 51, "RF": 50, "LF": 47, "1B": 47, "DH": 38}

# ---- 구종: 직구는 누구나, 나머지는 비중대로 뽑는다 ----
PITCH_TYPES = {"슬라이더": 9, "체인지업": 6, "커브": 6, "포크볼": 4, "커터": 3, "투심": 3, "싱커": 2, "스플리터": 2}
PITCH_COUNT = {"SP": 4, "RP": 3, "CL": 3}  # 기준 구종 수. 여기서 ±1
PITCH_COUNT_SHIFT = [-1, 0, 0, 0, 1]


def batter_extras(r: random.Random, position: str, farm: bool) -> dict:
    throws = "L" if r.random() < LEFT_THROW_RATE.get(position, 0.0) else "R"
    roll = r.random()
    if throws == "L":
        bats = "R" if roll < LEFT_THROWER_BATS_RIGHT else "L"
    else:
        bats = "L" if roll < RIGHT_THROWER_BATS_LEFT else "R"
    fielding = clamp(FIELDING_BASE[position] - (3 if farm else 0) + r.gauss(0, 8))
    return {"throws": throws, "bats": bats, "fielding": fielding}


def pitcher_extras(r: random.Random, role: str) -> dict:
    n = PITCH_COUNT[role] + r.choice(PITCH_COUNT_SHIFT)
    pool = dict(PITCH_TYPES)
    picks = []
    for _ in range(n - 1):
        pick = r.choices(list(pool), weights=list(pool.values()), k=1)[0]
        del pool[pick]
        picks.append(pick)
    picks.sort(key=list(PITCH_TYPES).index)
    return {"throws": "L" if r.random() < LEFTY_PITCHER_RATE else "R", "repertoire": ["직구"] + picks}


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
    return teams


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=2026)
    args = p.parse_args()
    OUT.write_text(json.dumps(make_pool(args.seed), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{OUT} — {len(TEAM_POOL)}개 팀 생성")


if __name__ == "__main__":
    main()
