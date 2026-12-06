"""선수 능력치. 모든 능력치는 1~100, 50이 리그 평균.

eq=False: 동명이인이 있어도 선수 객체 자체로 기록을 구분하기 위해
객체 동일성으로 비교·해시한다.

시즌 체력(energy)
    100에서 시작해 출장할수록 줄고 쉬면 조금 회복한다. 줄어드는 속도는
    나이와 내구력(durability)이 정한다. 나이가 많을수록 빨리 줄고,
    내구력이 낮은 선수는 나이를 먹을수록 그 폭이 더 커진다.
    85 아래로 내려가면 능력치가 떨어지기 시작한다.
"""

from dataclasses import dataclass, field, fields

MIN_ENERGY = 20.0
PEAK_AGE = 27  # 이 나이까지는 나이로 인한 추가 소모가 없다
AGE_SLOPE = 0.06  # 내구력 50 기준, 27세 이후 1살마다 소모 +6%
CONDITION_FREE = 85  # 시즌 체력이 이 이상이면 능력치 저하 없음
CONDITION_PENALTY = 0.2  # 그 아래로 1 내려갈 때마다 능력치 -0.2 (체력 50이면 -7)

# ---- 타자 유형과 주력 등급 ----
# 처음 팀 데이터의 선수는 능력치로 정하고, 신인은 유형을 먼저 정한 뒤 그에 맞게 능력치를 만든다
STYLE_GAP = 6  # 파워가 컨택보다 이만큼 높으면 파워형, 반대면 컨택형, 그 사이는 균형형
FAST_SPEED = 62  # 주력이 이 이상이면 빠름
SLOW_SPEED = 40  # 이 이하면 느림

# ---- 계약 (FA) ----
FA_YEARS = 8  # 프로 이 연차부터 FA 자격: 계약이 끝나면 FA 시장에 나온다 (`engine/club.py`)
CONTRACT_YEARS = [(30, 4), (33, 3)]  # FA 계약 연수: (이 나이 이하, 연수). 그보다 많으면 2년
OLD_CONTRACT = 2


def contract_years(age: int) -> int:
    """FA 계약 연수 (계약하는 오프시즌의 나이로)."""
    return next((n for limit, n in CONTRACT_YEARS if age <= limit), OLD_CONTRACT)


def first_contract(age: int, pro_years: int) -> int:
    """리그 시작 전부터 있던 FA 자격 선수의 남은 계약 연수. 한 해에 몰려 FA가 되지 않게 나이·연차로 나눈다
    (난수 없이). FA 자격 전이면 0."""
    if pro_years < FA_YEARS:
        return 0
    return 1 + (age + pro_years) % contract_years(age)


def batter_style(contact: int, power: int) -> str:
    diff = power - contact
    return "파워형" if diff >= STYLE_GAP else "컨택형" if diff <= -STYLE_GAP else "균형형"


def leg_grade(speed: int) -> str:
    return "빠름" if speed >= FAST_SPEED else "느림" if speed <= SLOW_SPEED else "보통"


class _Body:
    """나이·내구력·시즌 체력 공통 로직."""

    age: int
    durability: int
    energy: float

    @property
    def drain_mult(self) -> float:
        """시즌 체력 소모 배율. 1.0이 27세 이하·내구력 50인 선수."""
        base = 1.15 - 0.3 * self.durability / 100  # 내구력 20 → 1.09, 80 → 0.91
        slope = AGE_SLOPE * (1.5 - self.durability / 100)  # 내구력이 낮으면 나이 영향이 더 크다
        young = -0.05 if self.age <= 23 else 0.0
        return base * (1 + young + slope * max(0, self.age - PEAK_AGE))

    @property
    def condition_penalty(self) -> float:
        """시즌 체력 저하로 깎이는 능력치."""
        return max(0.0, CONDITION_FREE - self.energy) * CONDITION_PENALTY

    def to_dict(self) -> dict:
        """저장할 값만: 시즌 체력·피로처럼 시즌마다 초기화되는 값(repr=False)은 뺀다."""
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.repr}  # type: ignore[arg-type]
        for key in ("foreign", "number", "career"):  # 국내 선수·번호 없음·경력 없음은 적지 않는다
            if not d.get(key):
                d.pop(key, None)
        return d

    def spend(self, amount: float) -> None:
        self.energy = max(MIN_ENERGY, self.energy - amount * self.drain_mult)

    def recover(self, amount: float) -> None:
        self.energy = min(100.0, self.energy + amount / self.drain_mult)


@dataclass(eq=False)
class Batter(_Body):
    name: str
    position: str
    contact: int = 50  # 컨택: 안타 확률, 삼진 회피
    power: int = 50  # 파워: 장타·홈런
    eye: int = 50  # 선구안: 볼넷
    speed: int = 50  # 주력: 3루타, 추가 진루
    age: int = 27
    durability: int = 50  # 내구력: 시즌 체력이 얼마나 잘 버티는지
    throws: str = "R"  # 던지는 손: R / L
    bats: str = "R"  # 치는 타석: R / L / S(스위치)
    fielding: int = 50  # 수비력: 낮을수록 실책이 잦다
    potential: int = 0  # 잠재력: 컨택·파워·선구안 평균이 오를 수 있는 한계 (0이면 지금 기량)
    pro_years: int = 5  # 프로 연차
    draft_year: int = 0  # 지명된 해 (0이면 드래프트 이전부터 있던 선수)
    draft_pick: int = 0  # 그해 전체 지명 순번
    first_pa: int = 0  # 지난 시즌까지 1군 타석 (리그에서 쌓은 것만. 신인왕 자격)
    last_salary: int = 0  # 지난 시즌 연봉 (만원, 0이면 리그에서 받은 적 없음. 삭감 한도)
    last_war: float = 0.0  # 지난 시즌 1군 WAR (연봉의 성적 가치)
    contract: int = -1  # 남은 계약 시즌 수 (FA 자격 선수만. 0이면 이번 오프시즌에 FA, −1이면 리그 시작 때 정한다)
    foreign: bool = False  # 외국인 선수: 1년 계약, 해마다 재계약하거나 바꾼다 (`engine/offseason.py`)
    style: str = ""  # 타자 유형: 파워형 / 컨택형 / 균형형. 성장할 때 어느 능력치가 더 오르는지
    legs: str = ""  # 주력 등급: 빠름 / 보통 / 느림. 주력이 오르는 폭과 떨어지기 시작하는 나이
    pid: int = 0  # 리그에서 매긴 선수 번호 (기록을 잇는 열쇠, 0이면 아직 없음. `engine/league.py`)
    number: int = 0  # 등번호 (구단 안에서 겹치지 않는다, `engine/hall.py`)
    career: dict = field(default_factory=dict)  # 리그 경력 {war, mvp, gg, teams: {약칭: [1군 시즌, WAR, 등번호]}}
    energy: float = field(default=100.0, repr=False)  # 시즌 체력
    # 연속 출장 피로. 쌓이면 벤치 선수에게 하루 맡기고 쉰다
    fatigue: int = field(default=0, repr=False)
    out_until: int = field(default=0, repr=False)  # 말소 후 다시 등록할 수 있는 날
    resting: bool = field(default=False, repr=False)  # 휴식 차원에서 2군에 내려가 있는지
    injury: str = field(default="", repr=False)  # 다친 부위 (다치지 않았으면 빈 문자열, `engine/injury.py`)
    hurt_until: int = field(default=0, repr=False)  # 다 나아서 다시 등록할 수 있는 경기일

    def __post_init__(self) -> None:
        # 유형이 없는 데이터(예전 저장 파일)는 지금 능력치로 정한다
        if not self.style:
            self.style = batter_style(self.contact, self.power)
        if not self.legs:
            self.legs = leg_grade(self.speed)
        if self.contract < 0:
            self.contract = first_contract(self.age, self.pro_years)

    @property
    def value(self) -> int:
        """감독이 보는 기본 기량 (체력 상태와 무관)."""
        return self.contact + self.power + self.eye

    @property
    def overall(self) -> float:
        """잠재력과 같은 단위의 지금 기량."""
        return self.value / 3

    @property
    def group(self) -> str:
        """포지션 그룹: C 포수 / OF 외야수 / IF 내야수(지명타자 포함)."""
        if self.position == "C":
            return "C"
        return "OF" if self.position in ("LF", "CF", "RF") else "IF"

    def side_against(self, pitcher_throws: str) -> str:
        """이 투수를 상대로 서는 타석. 스위치 히터는 항상 투수 손의 반대쪽."""
        if self.bats == "S":
            return "L" if pitcher_throws == "R" else "R"
        return self.bats

    @property
    def hand_label(self) -> str:
        """예: 우투좌타, 우투양타."""
        t = "우" if self.throws == "R" else "좌"
        return t + "투" + {"R": "우", "L": "좌", "S": "양"}[self.bats] + "타"

    @property
    def bat_rating(self) -> float:
        return self.contact + self.power + self.eye - 3 * self.condition_penalty


@dataclass(eq=False)
class Pitcher(_Body):
    name: str
    stuff: int = 50  # 구위: 삼진, 피안타 억제
    control: int = 50  # 제구: 볼넷 억제
    stamina: int = 50  # 체력: 한 경기에 던질 수 있는 공 개수를 결정
    role: str = "SP"  # SP 선발 / RP 중간계투 / CL 마무리
    age: int = 27
    durability: int = 50
    throws: str = "R"  # 던지는 손: R 우완 / L 좌완
    repertoire: list[str] = field(default_factory=lambda: ["직구"])  # 구종 (선발 4종, 불펜 3종 안팎)
    arm: str = "스리쿼터"  # 투구 폼: 오버핸드 / 스리쿼터 / 사이드암 / 언더핸드 (예전 저장 파일은 스리쿼터)
    potential: int = 0  # 잠재력: 구위·제구 평균이 오를 수 있는 한계 (0이면 지금 기량)
    pro_years: int = 5  # 프로 연차
    draft_year: int = 0  # 지명된 해 (0이면 드래프트 이전부터 있던 선수)
    draft_pick: int = 0  # 그해 전체 지명 순번
    first_outs: int = 0  # 지난 시즌까지 1군에서 잡은 아웃 (리그에서 쌓은 것만. 신인왕 자격)
    last_salary: int = 0  # 지난 시즌 연봉 (만원, 0이면 리그에서 받은 적 없음. 삭감 한도)
    last_war: float = 0.0  # 지난 시즌 1군 WAR (연봉의 성적 가치)
    contract: int = -1  # 남은 계약 시즌 수 (FA 자격 선수만. 0이면 이번 오프시즌에 FA, −1이면 리그 시작 때 정한다)
    foreign: bool = False  # 외국인 선수
    pid: int = 0  # 리그에서 매긴 선수 번호 (기록을 잇는 열쇠, 0이면 아직 없음. `engine/league.py`)
    number: int = 0  # 등번호 (구단 안에서 겹치지 않는다, `engine/hall.py`)
    career: dict = field(default_factory=dict)  # 리그 경력 {war, mvp, gg, teams: {약칭: [1군 시즌, WAR, 등번호]}}
    energy: float = field(default=100.0, repr=False)  # 시즌 체력
    # 이전 경기에서 넘어온 피로(공 개수 단위). 하루 쉴 때마다 recovery만큼 회복
    tired: float = field(default=0.0, repr=False)
    skip_days: int = field(default=0, repr=False)  # 로테이션을 거르고 쉬는 남은 일수
    spot: bool = field(default=False, repr=False)  # 오늘 대체 선발로 나서는 불펜 투수
    out_until: int = field(default=0, repr=False)  # 말소 후 다시 등록할 수 있는 날
    resting: bool = field(default=False, repr=False)  # 휴식 차원에서 2군에 내려가 있는지
    injury: str = field(default="", repr=False)  # 다친 부위 (다치지 않았으면 빈 문자열, `engine/injury.py`)
    hurt_until: int = field(default=0, repr=False)  # 다 나아서 다시 등록할 수 있는 경기일

    def __post_init__(self) -> None:
        if self.contract < 0:
            self.contract = first_contract(self.age, self.pro_years)

    @property
    def value(self) -> int:
        """감독이 보는 기본 기량 (체력 상태와 무관)."""
        return self.stuff + self.control

    @property
    def overall(self) -> float:
        """잠재력과 같은 단위의 지금 기량."""
        return self.value / 2

    @property
    def hand_label(self) -> str:
        return "우완" if self.throws == "R" else "좌완"

    @property
    def arm_label(self) -> str:
        """던지는 손과 투구 폼. 예: 우완 사이드암, 좌완 오버핸드."""
        return f"{self.hand_label} {self.arm}"

    @property
    def is_starter(self) -> bool:
        return self.role == "SP"

    @property
    def max_pitches(self) -> float:
        """시즌 체력이 온전할 때 무리 없이 던질 수 있는 투구 수."""
        if self.is_starter:
            return 80 + self.stamina * 0.4  # 체력 60 → 104구, 80 → 112구
        return 12 + self.stamina * 0.4  # 체력 50 → 32구

    @property
    def capacity(self) -> float:
        """오늘 던질 수 있는 투구 수: 시즌 체력이 떨어지면 줄어든다."""
        cap = self.max_pitches * (0.75 + 0.25 * self.energy / 100)
        return cap * 2.0 if self.spot else cap  # 대체 선발은 평소의 두 배까지

    @property
    def recovery(self) -> float:
        """하루에 회복하는 피로량."""
        return self.max_pitches * (0.25 if self.is_starter else 0.6)

    @property
    def rested(self) -> bool:
        """오늘 등판 가능한 상태인지 (불펜 기용 판단용)."""
        return self.tired / self.max_pitches <= 0.35
