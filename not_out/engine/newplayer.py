"""선수 한 명을 만드는 부품: 이름, 좌우, 수비력, 구종, 잠재력, 그리고 신인 선수.

tools/make_teams.py(처음 팀 풀 생성)와 engine/offseason.py(해마다 들어오는 신인)가 함께 쓴다.
"""

import random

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


def clamp(v: float) -> int:
    return max(20, min(95, round(v)))



# 2군 선수 기준값. 신인은 여기서 더 낮게 시작한다
# 포지션 그룹별 (포지션, (컨택, 파워, 선구안, 주력))
FARM_BATTER_TEMPLATES = {
    "C": [("C", (42, 38, 42, 30))],
    "IF": [("2B", (48, 36, 46, 58)), ("3B", (46, 50, 44, 44)), ("SS", (47, 38, 45, 62)), ("1B", (46, 54, 45, 36))],
    "OF": [("CF", (49, 38, 46, 66)), ("LF", (47, 52, 44, 50)), ("RF", (48, 48, 45, 54))],
}
# (역할, 인원, 구위, 제구, 체력) 기준값
FARM_PITCHERS = [("SP", 7, 44, 44, 58), ("RP", 11, 45, 43, 50)]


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


# ---- 투구 폼 ----
ARM_RATE = {  # 손별 비율. 좌완 언더핸드는 없다
    "R": {"오버핸드": 0.30, "스리쿼터": 0.58, "사이드암": 0.09, "언더핸드": 0.03},
    "L": {"오버핸드": 0.32, "스리쿼터": 0.64, "사이드암": 0.04, "언더핸드": 0.0},
}
# 폼과 잘 맞는 구종: 신인은 폼을 먼저 정하고 구종 비중에 이 배율을 곱한다.
# 처음 팀 데이터는 구종이 이미 있어서, 거꾸로 구종을 보고 폼 비율을 이만큼 기울인다
ARM_PITCH_BIAS = {
    "오버핸드": {"포크볼": 1.5, "커브": 1.5, "스플리터": 1.3},
    "스리쿼터": {},
    "사이드암": {"싱커": 3.0, "투심": 2.0, "슬라이더": 1.5, "포크볼": 0.3, "커브": 0.5},
    "언더핸드": {"싱커": 3.0, "커브": 1.5, "체인지업": 1.5, "포크볼": 0.3, "스플리터": 0.5},
}


def arm_for(r: random.Random, throws: str, repertoire: list[str]) -> str:
    """이미 구종이 있는 투수의 폼: 손별 비율을 구종에 맞게 기울여 뽑는다 (처음 팀 데이터용)."""
    weights = {}
    for arm, rate in ARM_RATE[throws].items():
        tilt = 1.0
        for name in repertoire[1:]:
            tilt *= ARM_PITCH_BIAS[arm].get(name, 1.0) ** 0.5
        weights[arm] = rate * tilt
    return r.choices(list(weights), weights=list(weights.values()), k=1)[0]


def rookie_pitcher_extras(r: random.Random, role: str) -> dict:
    """신인 투수의 손·폼·구종: 손과 폼을 먼저 정하고, 폼에 맞는 구종이 더 잘 나오게 뽑는다."""
    throws = "L" if r.random() < LEFTY_PITCHER_RATE else "R"
    rates = ARM_RATE[throws]
    arm = r.choices(list(rates), weights=list(rates.values()), k=1)[0]
    n = PITCH_COUNT[role] + r.choice(PITCH_COUNT_SHIFT)
    pool = {k: w * ARM_PITCH_BIAS[arm].get(k, 1.0) for k, w in PITCH_TYPES.items()}
    picks = []
    for _ in range(n - 1):
        pick = r.choices(list(pool), weights=list(pool.values()), k=1)[0]
        del pool[pick]
        picks.append(pick)
    picks.sort(key=list(PITCH_TYPES).index)
    return {"throws": throws, "arm": arm, "repertoire": ["직구"] + picks}


# ---- 잠재력 ----
# 잠재력은 타자는 컨택·파워·선구안의 평균, 투수는 구위·제구의 평균이 오를 수 있는 한계다
PEAK_AGE = 27  # 이 나이쯤이면 잠재력에 거의 닿는다
MAX_POTENTIAL = 90


def initial_career(r: random.Random, overall: float, age: int) -> dict:
    """이미 프로에 있는 선수의 잠재력과 연차. 어릴수록 더 오를 여지가 크다."""
    room = max(0.0, r.gauss(1.4 * max(0, PEAK_AGE - age), 4.0)) if age < PEAK_AGE else 0.0
    potential = min(MAX_POTENTIAL, round(overall + room))
    return {"potential": max(potential, round(overall)), "pro_years": max(0, age - r.choice([19, 19, 20, 23]))}


# ---- 신인 ----
ROOKIE_AGES = [19, 19, 19, 20, 22, 23, 23]  # 고졸이 조금 더 많다
COLLEGE_AGE = 22  # 이 나이 이상이면 대졸: 지금 기량은 높고 더 오를 여지는 적다
ROOKIE_GAP = {"고졸": 8, "대졸": 4}  # 2군 기준값보다 낮게 시작하는 폭
ROOKIE_ROOM = {"고졸": (10, 7), "대졸": (5, 5)}  # 잠재력까지 남은 폭의 (평균, 표준편차)
ROOKIE_MIN_ROOM = 2
_TEMPLATE = {pos: base for group in FARM_BATTER_TEMPLATES.values() for pos, base in group}
_TEMPLATE["DH"] = _TEMPLATE["1B"]
_PITCHER_BASE = {role: (stuff, control, stamina) for role, _, stuff, control, stamina in FARM_PITCHERS}


def make_name(r: random.Random, used: set[str]) -> str:
    """리그에 없는 이름을 만든다."""
    for _ in range(1000):
        n = r.choice(SURNAMES) + r.choice(GIVEN_FARM)
        if n not in used:
            break
    used.add(n)
    return n


def _rookie_body(r: random.Random) -> tuple[int, str, dict]:
    age = r.choice(ROOKIE_AGES)
    kind = "대졸" if age >= COLLEGE_AGE else "고졸"
    return age, kind, {"age": age, "durability": max(20, min(90, round(r.gauss(50, 13)))), "pro_years": 0}


def _potential(r: random.Random, overall: float, kind: str) -> int:
    mean, sd = ROOKIE_ROOM[kind]
    return min(MAX_POTENTIAL, round(overall + max(ROOKIE_MIN_ROOM, r.gauss(mean, sd))))


# ---- 타자 유형과 주력 등급 (신인) ----
STYLE_RATE = {"파워형": 0.35, "컨택형": 0.35, "균형형": 0.30}
STYLE_SHIFT = {"파워형": (-3, 3), "컨택형": (3, -3), "균형형": (0, 0)}  # (컨택, 파워)에 더하는 값
# 유형별 주력 등급 비율 (빠름, 보통, 느림): 빠른 선수는 주로 컨택형에서 나온다
LEGS_RATE = {"파워형": (0.05, 0.45, 0.50), "컨택형": (0.40, 0.50, 0.10), "균형형": (0.15, 0.60, 0.25)}
LEGS_SHIFT = {"빠름": 10, "보통": 0, "느림": -8}  # 포지션 기준 주력에 더하는 값


def rookie_batter(r: random.Random, position: str, used: set[str]) -> dict:
    age, kind, body = _rookie_body(r)
    gap = ROOKIE_GAP[kind]
    style = r.choices(list(STYLE_RATE), weights=list(STYLE_RATE.values()), k=1)[0]
    legs = r.choices(list(LEGS_SHIFT), weights=LEGS_RATE[style], k=1)[0]
    shift = (*STYLE_SHIFT[style], 0, LEGS_SHIFT[legs])
    c, p, e, sp = (clamp(b + s - (gap if i < 3 else 0) + r.gauss(0, 6 if i < 3 else 5))
                   for i, (b, s) in enumerate(zip(_TEMPLATE[position], shift)))
    d = {"name": make_name(r, used), "position": position, "contact": c, "power": p, "eye": e, "speed": sp,
         "style": style, "legs": legs, **body}
    d.update(batter_extras(r, position, farm=True))
    d["fielding"] = clamp(d["fielding"] - gap / 2)
    d["potential"] = _potential(r, (c + p + e) / 3, kind)
    return d


def rookie_pitcher(r: random.Random, role: str, used: set[str]) -> dict:
    age, kind, body = _rookie_body(r)
    gap = ROOKIE_GAP[kind]
    stuff, control, stamina = _PITCHER_BASE[role]
    s, c = clamp(stuff - gap + r.gauss(0, 6)), clamp(control - gap + r.gauss(0, 6))
    d = {"name": make_name(r, used), "stuff": s, "control": c, "stamina": clamp(stamina + r.gauss(0, 8)),
         "role": role, **body}
    d.update(rookie_pitcher_extras(r, role))
    d["potential"] = _potential(r, (s + c) / 2, kind)
    return d


def amateur_line(r: random.Random, d: dict) -> str:
    """드래프트 자료에 실리는 아마추어 성적. 경기를 돌리지 않고 능력치에서 바로 만든다 (표시용)."""
    school = "대학" if d["age"] >= COLLEGE_AGE else "고교"
    if "stuff" in d:
        era = max(0.8, 5.2 - (d["stuff"] + d["control"] - 70) * 0.085 + r.gauss(0, 0.5))
        k9 = max(3.0, 5.5 + (d["stuff"] - 35) * 0.16 + r.gauss(0, 0.8))
        return f"{school} ERA {era:.2f}, 9이닝당 삼진 {k9:.1f}"
    avg = max(0.180, 0.270 + (d["contact"] - 40) * 0.0045 + r.gauss(0, 0.02))
    hr = max(0, round((d["power"] - 38) * 0.22 + r.gauss(0, 1.2)))
    return f"{school} 타율 {f'{avg:.3f}'.lstrip('0')}, {hr}홈런"


# ---- 외국인 선수 ----
# 구단마다 선발 2명·타자 1명. 해외 리그에서 뛰던 전성기 선수라 지금 기량이 리그 1군 평균보다 높고 더 오르지 않는다.
# 이름은 성만 쓴다 (리그에 같은 성이 있으면 다른 성)
FOREIGN_NAMES = [
    "스미스", "존슨", "윌리엄스", "브라운", "밀러", "데이비스", "가르시아", "로드리게스", "마르티네스", "에르난데스",
    "로페스", "곤살레스", "윌슨", "앤더슨", "테일러", "토머스", "무어", "마틴", "잭슨", "화이트",
    "해리스", "클라크", "루이스", "워커", "페레스", "산체스", "라미레스", "토레스", "리베라", "플로레스",
    "히메네스", "모랄레스", "카스티요", "멘도사", "바르가스", "오르티스", "레예스", "크루스", "디아스", "고메스",
    "켈리", "베일리", "쿠퍼", "하워드", "브룩스", "그레이", "왓슨", "헤이스", "포스터", "벨",
]
FOREIGN_EDGE = {"B": 9.0, "P": 3.0}  # 지금 기량(평균 능력치)이 리그 1군 평균보다 이만큼 높다 (평균, 타자·투수)
FOREIGN_SPREAD = 4.0  # 그 표준편차
FOREIGN_AGE = (29.5, 2.2)  # 나이 (평균, 표준편차), 26~34세
# 외국인 타자의 포지션 비율: 타격이 중요한 자리가 많다 (포수는 없다)
FOREIGN_POSITIONS = {"1B": 4, "LF": 3, "RF": 3, "3B": 2, "DH": 2, "CF": 1, "2B": 1, "SS": 1}
FOREIGN_PRO_YEARS = 9  # 해외에서 뛴 연차로 친다 (연봉은 시장 가치를 그대로 받는다)


FOREIGN_GIVEN = ["존", "마이크", "라이언", "에릭", "케빈", "호세", "카를로스", "루이스", "미겔", "닉"]  # 성이 모두 쓰였을 때 앞에 붙인다


def foreign_name(r: random.Random, used: set[str]) -> str:
    left = [n for n in FOREIGN_NAMES if n not in used]
    if not left:
        left = [f"{g} {n}" for g in FOREIGN_GIVEN for n in FOREIGN_NAMES if f"{g} {n}" not in used]
    n = r.choice(left)
    used.add(n)
    return n


def _foreign_body(r: random.Random) -> dict:
    age = max(26, min(34, round(r.gauss(*FOREIGN_AGE))))
    return {"age": age, "durability": max(20, min(90, round(r.gauss(50, 13)))), "pro_years": FOREIGN_PRO_YEARS,
            "contract": 1, "foreign": True}


def foreign_batter(r: random.Random, position: str, used: set[str], level: float) -> dict:
    """외국인 타자: 리그 1군 평균(level, 평균 능력치)보다 FOREIGN_EDGE쯤 높은 기량, 주로 파워형."""
    style = r.choices(list(STYLE_RATE), weights=(0.55, 0.2, 0.25), k=1)[0]
    legs = r.choices(list(LEGS_SHIFT), weights=LEGS_RATE[style], k=1)[0]
    target = level + r.gauss(FOREIGN_EDGE["B"], FOREIGN_SPREAD)
    dc, dp = STYLE_SHIFT[style]
    c, p, e = (clamp(target + 1.5 * d + r.gauss(0, 4)) for d in (dc, dp, -1))
    base_speed = _TEMPLATE[position][3] + 4
    d = {"name": foreign_name(r, used), "position": position, "contact": c, "power": p, "eye": e,
         "speed": clamp(base_speed + LEGS_SHIFT[legs] + r.gauss(0, 5)), "style": style, "legs": legs,
         **_foreign_body(r)}
    d.update(batter_extras(r, position, farm=False))
    d["potential"] = round((c + p + e) / 3)
    return d


def foreign_pitcher(r: random.Random, used: set[str], level: float) -> dict:
    """외국인 선발 투수: 리그 1군 평균보다 FOREIGN_EDGE쯤 높은 기량, 체력이 좋다."""
    target = level + r.gauss(FOREIGN_EDGE["P"], FOREIGN_SPREAD)
    s, c = clamp(target + 1 + r.gauss(0, 4)), clamp(target - 1 + r.gauss(0, 4))
    d = {"name": foreign_name(r, used), "stuff": s, "control": c, "stamina": clamp(64 + r.gauss(0, 7)),
         "role": "SP", **_foreign_body(r)}
    d.update(rookie_pitcher_extras(r, "SP"))
    d["potential"] = round((s + c) / 2)
    return d
