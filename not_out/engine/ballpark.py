"""구장: 구단마다 홈 구장이 있다. 담장 거리·높이가 장타 비율을, 돔 여부가 우천 취소를 정한다.
좌중간·우중간 깊이가 2루타·3루타를, 파울 지역 넓이가 파울 플라이 아웃을 정한다.

구장 팩터는 담장까지의 거리와 높이로 계산한다. 타자는 당겨 친 타구가 많아서, 좌타자는 우측 담장이,
우타자는 좌측 담장이 더 중요하다. 리그 전체 평균이 1이 되도록 10개 구장 평균으로 나눠 둔다
(구장 팩터는 리그 평균 대비 값이라, 구장을 넣어도 리그 전체 득점은 거의 그대로다).
"""

import math
from dataclasses import dataclass

BASE_CORNER = 100.0  # 기준 구장 좌우 담장 거리 (m)
BASE_CENTER = 122.0  # 기준 구장 가운데 담장 거리 (m)
BASE_WALL = 3.0  # 기준 담장 높이 (m)
PULL_SHARE, OPPO_SHARE, CENTER_SHARE = 0.5, 0.25, 0.25  # 홈런 타구 방향 비중 (당겨 친 쪽, 밀어 친 쪽, 가운데)
WALL_TO_DISTANCE = 1.2  # 담장이 1m 높으면 거리가 이만큼 먼 것과 같다
HR_PER_METER = 0.04  # 담장이 1m 멀면 홈런이 약 4% 준다
DOUBLE_PER_METER = 0.006  # 담장이 멀면 담장 앞에 떨어지는 2루타가 조금 는다
DOUBLE_PER_WALL = 0.02  # 높은 담장을 맞고 나오는 2루타
TRIPLE_PER_METER = 0.04  # 가운데가 깊으면 3루타가 는다
# 외야 모양: 좌중간·우중간이 좌우·가운데 담장으로 어림한 거리보다 1m 깊을 때마다
BASE_ALLEY = 113.0  # 기준 구장 좌중간·우중간 거리 (m)
ALLEY_DOUBLE = 0.015  # 2루타 +1.5% (외야수 사이를 가르는 타구)
ALLEY_TRIPLE = 0.05  # 3루타 +5%
ALLEY_HR = 0.012  # 홈런 −1.2% (좌중간·우중간으로 가는 홈런 타구의 몫)
# 파울 지역: 넓이 배율(기준 1.0)이 0.1 클 때마다 아웃이 아닌 타석 결과(안타·볼넷·삼진 등)가 0.6% 줄고
# 그만큼 파울 플라이 아웃이 된다
FOUL_OUT = 0.06
FOUL_FLY_SHARE = 0.12  # 중계 문장: 포수·1루수·3루수·좌익수·우익수 뜬공 중 이 비율 × 파울 지역 배율을 파울 플라이로 적는다


@dataclass(frozen=True)
class Ballpark:
    name: str
    dome: bool
    left: float  # 좌측 담장 거리 (m)
    center: float
    right: float
    wall: float  # 담장 높이 (m)
    capacity: int = 20000  # 관중석 (명)
    # 리그 평균 구장 값 (홈런·2루타·3루타·파울 지역 배율). 없으면 기본 리그 10개 구장 평균.
    # 새 게임처럼 구장 구성이 다른 리그는 그 리그 구장끼리의 평균을 넣어 둔다 (`league_norm`)
    norm: tuple[float, ...] | None = None
    alley: float = 0.0  # 좌중간·우중간이 좌우·가운데 담장으로 어림한 거리보다 깊은 정도 (m, 얕으면 −)
    foul: float = 1.0  # 파울 지역 넓이 배율 (기준 구장 1.0)

    @property
    def alley_distance(self) -> float:
        """좌중간·우중간 거리 (m): 좌우·가운데 담장으로 어림한 거리 + alley."""
        shift = ((self.left + self.right) / 2 - BASE_CORNER + self.center - BASE_CENTER) / 2
        return BASE_ALLEY + shift + self.alley

    def reach(self, side: str) -> float:
        """이 타석(L/R)의 타자가 넘겨야 하는 실질 거리. 기준 구장이면 100."""
        pull, oppo = (self.right, self.left) if side == "L" else (self.left, self.right)
        return (PULL_SHARE * pull + OPPO_SHARE * oppo + CENTER_SHARE * (self.center - (BASE_CENTER - BASE_CORNER))
                + WALL_TO_DISTANCE * (self.wall - BASE_WALL))

    def raw_factors(self, side: str) -> tuple[float, float, float]:
        """(홈런, 2루타, 3루타, 파울 지역) 배율. 리그 평균으로 나누기 전 값.
        파울 지역 배율은 아웃이 아닌 타석 결과 전체에 곱한다 (넓을수록 작다)."""
        gap = self.reach(side) - BASE_CORNER
        hr = math.exp(-HR_PER_METER * gap - ALLEY_HR * self.alley)
        double = (1 + DOUBLE_PER_METER * gap + DOUBLE_PER_WALL * (self.wall - BASE_WALL)) * (1 + ALLEY_DOUBLE * self.alley)
        triple = math.exp(TRIPLE_PER_METER * (self.center - BASE_CENTER) + ALLEY_TRIPLE * self.alley)
        foul = 1 - FOUL_OUT * (self.foul - 1)
        return hr, double, triple, foul

    def factors(self, side: str) -> tuple[float, float, float, float]:
        """(홈런, 2루타, 3루타, 파울 지역) 배율. 리그 평균 구장이 1."""
        raw = self.raw_factors(side)
        n = self.norm if self.norm and len(self.norm) == len(raw) else _NORM
        return tuple(r / m for r, m in zip(raw, n))  # type: ignore[return-value]

    @property
    def hr_factor(self) -> float:
        """좌우 타자 평균 홈런 팩터 (리포트용)."""
        return (self.factors("L")[0] + self.factors("R")[0]) / 2

    @property
    def label(self) -> str:
        roof = "돔" if self.dome else "야외"
        return (f"{self.name} ({roof}, 좌 {self.left:g}m · 중 {self.center:g}m · 우 {self.right:g}m, "
                f"좌중간·우중간 {self.alley_distance:.0f}m, 담장 {self.wall:g}m, 파울 지역 {self.foul:g}배)")


# 도시별 홈 구장. 돔은 서울·울산·제주 세 곳. 숫자는 좌·중·우 거리, 담장 높이, 관중석, 그리고
# 좌중간·우중간 깊이(어림한 거리보다 몇 m 깊은지)와 파울 지역 넓이 배율
PARKS: dict[str, Ballpark] = {
    "서울": Ballpark("서울 돔", True, 99, 122, 99, 4.0, 25000, alley=0, foul=1.0),
    "부산": Ballpark("부산 해안 야구장", False, 95, 118, 95, 6.0, 23000, alley=-1, foul=0.8),  # 짧지만 담장이 높다, 관중석이 그라운드에 붙어 있다
    "인천": Ballpark("인천 항구 구장", False, 96, 120, 96, 2.5, 23000, alley=-1, foul=0.9),  # 타자 친화
    "대구": Ballpark("대구 팔각 구장", False, 99, 122, 99, 3.2, 24000, alley=-4, foul=1.0),  # 좌중간·우중간이 얕은 팔각형이다
    "광주": Ballpark("광주 필드", False, 99, 121, 97, 3.0, 20500, alley=1, foul=1.1),
    "대전": Ballpark("대전 볼파크", False, 100, 122, 95, 7.0, 17000, alley=0, foul=1.2),  # 우측이 짧은 대신 높은 담장
    "수원": Ballpark("수원 성곽 구장", False, 98, 120, 98, 4.0, 18500, alley=2, foul=1.0),  # 둥근 외야
    "울산": Ballpark("울산 돔", True, 101, 123, 101, 3.5, 18000, alley=2, foul=1.3),
    "청주": Ballpark("청주 시민 구장", False, 97, 116, 97, 3.5, 10500, alley=-2, foul=0.8),  # 가장 작은 구장
    "제주": Ballpark("제주 돔", True, 102, 125, 102, 3.2, 16000, alley=4, foul=1.3),  # 가장 큰 구장
}
DEFAULT_PARK = Ballpark("기준 구장", False, BASE_CORNER, BASE_CENTER, BASE_CORNER, BASE_WALL)


def league_norm(parks: list[Ballpark]) -> tuple[float, ...]:
    """구장들의 평균 (홈런, 2루타, 3루타, 파울 지역) 배율. 리그 평균 구장이 1이 되도록 나누는 값."""
    rows = [p.raw_factors(side) for p in parks for side in ("L", "R")]
    return tuple(sum(r[i] for r in rows) / len(rows) for i in range(len(rows[0])))


_NORM = league_norm(list(PARKS.values()))  # 기본 리그 10개 구장


def park_for(team_name: str) -> Ballpark:
    """구단 이름의 첫 단어(도시)로 홈 구장을 찾는다. 없는 도시는 기준 구장."""
    return PARKS.get(team_name.split()[0] if team_name else "", DEFAULT_PARK)
