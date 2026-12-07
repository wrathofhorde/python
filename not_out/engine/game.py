"""경기 진행: 이닝·아웃·주자·점수 처리와 문자 중계 생성.

화면과 독립적으로 동작한다. UI는 `play_next()`를 한 번 부를 때마다
타석 하나가 진행되고, 새로 생긴 중계 문장 목록을 받는다.
"""

import math
import random
from collections import Counter
from dataclasses import dataclass, field, replace

from .ballpark import FOUL_FLY_SHARE, Ballpark
from .at_bat import Outcome, familiarity, pitch_style, pitches_thrown, platoon_edge, resolve_at_bat
from .fmt import ljust, width
from .play import OUTFIELD, Move, Play
from .player import Batter, Pitcher
from .stats import BattingLine, PitchingLine
from .team import Team

REGULATION_INNINGS = 9
MAX_INNINGS = 11  # 정규시즌 연장 11회까지 (KBO 2025년부터), 그래도 동점이면 무승부
POSTSEASON_INNINGS = 15  # 포스트시즌·타이브레이커는 15회까지
# 비로 멈춘 경기: 5회를 마쳤으면(5회초까지 마치고 홈 팀이 앞서도) 정식 경기(강우 콜드), 아니면 서스펜디드
RAIN_OFFICIAL_HALVES = 10
SUSPEND_UNOFFICIAL = True  # 정식 경기가 되기 전에 멈추면 서스펜디드(나중에 이어서). False면 노게임(처음부터 다시)
DROPPED_THIRD_STRIKE_RATE = 0.015  # 삼진 중 낫아웃(스트라이크 낫아웃) 발생 비율

# ---- 투수 체력 ----
# 피로도 = (이전 경기에서 남은 피로 + 오늘 투구 수) / 그 투수의 오늘 capacity
SP_ENERGY_PER_PITCH = 0.018  # 선발이 공 하나 던질 때 줄어드는 시즌 체력 (나이·내구력 배율 적용)
RP_ENERGY_PER_PITCH = 0.035  # 불펜은 연투 부담이 있어 공 하나당 더 크게 줄어든다
FATIGUE_START = 0.85  # 이 지점부터 구위·제구가 떨어지기 시작
FATIGUE_PENALTY = 40  # 피로도 1.0이면 -6, 1.25면 -16
MAX_FATIGUE_PENALTY = 30  # 아무리 지쳐도 이 이상은 안 깎는다
EMERGENCY_FATIGUE = 1.3  # 쉰 투수가 없어도 이 정도면 덜 지친 투수라도 올린다
STARTER_LIMIT = 1.0  # 선발 교체 기준 피로도
COMPLETE_GAME_LIMIT = 1.08  # 8회 이후 1실점 이하면 여기까지 허용 (완투 도전)
RELIEVER_INNING_SHARE = 0.45  # 불펜이 이만큼 던졌으면 다음 이닝엔 교체 (7회 이후)
LONG_RELIEF_SHARE = 0.70  # 6회 이전 롱릴리프는 더 길게
# ---- 수비 실책 ----
# 아웃이 될 타구를 수비수가 놓칠 확률 (수비력 50 기준). 타자는 1루에 나가고 밀려나는 주자만 진루한다
GROUND_ERROR_RATE = 0.054
FLY_ERROR_RATE = 0.013
FIELDING_SENSITIVITY = 0.035  # 수비력 1당 실책 확률 변화. 수비력 30이면 약 2배, 70이면 절반
OUT_OF_POSITION = 8  # 주 포지션이 아닌 자리를 볼 때 깎이는 수비력
# 타구가 가는 수비 위치 비중
GROUND_CHANCES = {"SS": 1.3, "3B": 1.2, "2B": 1.1, "1B": 0.3, "C": 0.25, "LF": 0.05, "CF": 0.05, "RF": 0.05}
FLY_CHANCES = {"LF": 1.0, "CF": 1.2, "RF": 1.0, "SS": 0.3, "2B": 0.3, "3B": 0.2, "1B": 0.1, "C": 0.15}
FOUL_FLY_SPOTS = ("C", "1B", "3B", "LF", "RF")  # 파울 플라이를 잡는 자리 (중계 문장)

# ---- 수비 범위: 범위가 넓은 수비수는 안타가 될 타구를 잡고(호수비), 좁은 수비수는 잡을 타구를 놓친다 ----
# 범위 = 수비력 (외야수는 수비력 0.6 + 주력 0.4), 주 포지션이 아니면 OUT_OF_POSITION만큼 깎는다
# 기준은 그 자리 리그 평균: 시즌을 시작할 때 1군 주전의 평균으로 잰다 (`Team.range_base`).
# 시즌 밖의 경기(GUI 한 경기 등)는 처음 팀 데이터 주전의 평균을 쓴다
RANGE_BASE = {"C": 54, "1B": 45, "2B": 52, "3B": 53, "SS": 59, "LF": 48, "CF": 60, "RF": 51}
RANGE_SAVE = 0.04  # 범위가 기준보다 10 넓을 때마다 그 수비수에게 간 안타의 4%를 잡는다
RANGE_MISS = 0.018  # 기준보다 10 좁을 때마다 그 수비수에게 간 아웃 타구의 1.8%가 안타가 된다 (아웃 타구가 안타보다 2.3배쯤 많다)
RANGE_OF_SPEED = 0.4
# 안타 타구가 간 수비 위치 비중
RANGE_HIT_CHANCES = {
    "single": {"SS": 1.0, "2B": 0.9, "3B": 0.7, "1B": 0.5, "LF": 0.9, "CF": 1.0, "RF": 0.9},
    "double": {"LF": 1.0, "CF": 1.1, "RF": 1.0, "3B": 0.3, "1B": 0.3},
    "triple": {"LF": 0.6, "CF": 1.2, "RF": 1.0},
}
RANGE_RUNS = {"single": 0.75, "double": 1.05, "triple": 1.3, "out": 0.75}  # 안타 ↔ 아웃 한 번이 바꾸는 실점

# ---- 감독의 운영 ----
# 운영 능력이 낮은 감독은 판단에 오차가 섞인다 (Team.sloppiness가 1일 때의 표준편차)
MISREAD_FATIGUE = 0.22  # 투수의 피로도를 이만큼 잘못 본다 (한 등판 동안 같은 쪽으로)
MISREAD_RATING = 13.0  # 불펜·대타를 고를 때 선수 평가를 이만큼 잘못 본다 (능력치 합계 단위)
MATCHUP_BATTERS = 3  # 구원투수를 고를 때 상대할 타자 몇 명과의 좌우 상성을 볼지
# 운영 성향: 유불리가 아닌 감독의 색깔
HOOK_SHIFT = {"길게": 0.025, "보통": 0.0, "일찍": -0.025}  # 선발 교체 기준 피로도에 더하는 값
PINCH_GAP = {"적극": 8, "보통": 10, "신중": 12}  # 대타가 지금 타자보다 이만큼은 좋아야 낸다
PINCH_COLD = 3.0  # 벤치에서 바로 나온 대타는 첫 타석에 능력치가 이만큼 깎인다

# ---- 작전: 도루·번트·대주자 ----
STEAL_BASE = 0.64  # 주력 50 주자가 평균 포수·우완 투수를 상대로 2루를 훔칠 확률
STEAL_READ = 0.07  # 그날 투수의 슬라이드 스텝·견제처럼 감독도 알 수 없는 부분 (성공률 표준편차)
STEAL_SPEED = 0.009  # 주력 1당 성공률 변화 (주력 70이면 0.82)
STEAL_CATCHER = 0.004  # 포수 수비력 1당 성공률 변화 (수비력이 높을수록 어렵다)
STEAL_LEFTY = 0.05  # 좌완 투수는 1루 주자를 묶어 둔다: 2루 도루 성공률 -5%p
STEAL_THIRD = 0.04  # 3루 도루는 2루 도루보다 이만큼 어렵다
STEAL_MIN, STEAL_MAX = 0.30, 0.95
STEAL_TRY = 5.5  # 감독이 보는 성공률이 기준을 넘는 만큼 × 이 값이 그 타석에 뛸 확률
STEAL_TRY_MAX = 0.45  # 한 타석에 뛸 확률의 상한
STEAL_THIRD_EXTRA = 0.06  # 3루 도루는 기준 성공률이 이만큼 더 높다
MISREAD_STEAL = 0.08  # 운영 능력이 낮은 감독이 도루 성공률을 잘못 보는 정도 (sloppiness 1일 때 표준편차)


@dataclass(frozen=True)
class PlayStyle:
    steal_need: float  # 감독이 보는 2루 도루 성공률이 이 이상이어야 뛴다
    bunt_inning: int  # 접전 번트를 대는 이닝
    bunt_lead: int  # 접전 번트: 이 점수 차까지 앞서 있어도 댄다 (뒤지고 있을 때는 1점 차까지)
    bunt_weak: float  # 타격 능력치 평균이 팀 주전 평균보다 이만큼 낮은 타자는 점수 차 2점 이내면 이닝과 무관하게 댄다


PLAY_STYLES = {
    "적극": PlayStyle(steal_need=0.63, bunt_inning=6, bunt_lead=1, bunt_weak=11),  # 8이면 약 1승 손해였다
    "보통": PlayStyle(steal_need=0.68, bunt_inning=7, bunt_lead=0, bunt_weak=11),
    "신중": PlayStyle(steal_need=0.73, bunt_inning=8, bunt_lead=0, bunt_weak=14),
}
BUNT_RATE = 0.85  # 번트 상황에서 실제로 번트를 대는 비율
BUNT_MAX_BAT = 3  # 타격 능력치 평균이 팀 주전 평균보다 이만큼 이상 높은 타자에게는 번트를 시키지 않는다
BUNT_SAC = 0.72  # 희생번트 성공 (타자 아웃, 주자 한 베이스씩 진루). 컨택 1당 +0.004
BUNT_CONTACT = 0.004
BUNT_HIT = 0.04  # 번트 안타. 주력 50 초과분 1당 +0.002
BUNT_HIT_SPEED = 0.002
BUNT_LEAD_OUT = 0.12  # 선행 주자가 다음 베이스에서 잡힌다 (타자는 1루)
# 나머지는 번트 실패 (뜬공·스리번트 삼진): 타자 아웃, 주자 그대로

PINCH_RUN_INNING = 8  # 대주자를 쓰는 이닝
PINCH_RUN_GAP = {"적극": 12, "보통": 15, "신중": 18}  # 대주자가 주자보다 주력이 이만큼은 빨라야 낸다

# 원포인트 릴리프: 접전 후반에 다음 타자 한 명과의 상성을 보고 투수를 바꾼다
ONE_POINT_INNING = 7
ONE_POINT_MAX_LEAD = 2  # 점수 차가 이 이내일 때
ONE_POINT_GAP = {"적극": 9, "보통": 11, "신중": 13}  # 새 투수가 그 타자 상대로 이만큼(구위+제구 합계 단위) 나아야 바꾼다
ONE_POINT_PER_GAME = 2  # 팀당 한 경기 최대
ONE_POINT_CORE = 4  # 상대 타선에서 타격 평가 상위 이만큼의 타자에게만 쓴다
ONE_POINT_RESERVE = 3  # 바꾼 뒤에도 쉰 불펜(마무리 포함)이 이만큼 남아야 한다
STEAL_UNDERHAND = 0.03  # 언더핸드는 투구 동작이 느려 도루 성공률이 오른다

WIN_GROUP_MAX_LEAD = 4  # 이보다 크게 앞서면 승리조를 아끼고 추격조를 쓴다

# ---- 대수비·스퀴즈·히트 앤드 런 ----
DEF_SUB_INNING = 8  # 이 이닝부터 수비에 들어갈 때 판단
DEF_SUB_MAX_LEAD = 3  # 1~3점 앞설 때만 (리드를 지키는 교체)
DEF_SUB_GAP = {"적극": 10, "보통": 13, "신중": 16}  # 벤치 선수가 그 자리에서 이만큼은 수비를 잘해야 바꾼다
DEF_SUB_KEY = 1.5  # 포수·2루수·유격수·중견수 자리는 수비력 차이를 이만큼 크게 본다
DEF_SUB_MAX = 2  # 한 번에 바꾸는 최대 인원

# ---- 올스타전 (exhibition) ----
EXHIBITION_INNINGS = 9  # 연장 없이 9회까지, 동점이면 무승부
EXHIBITION_PITCH_LIMIT = 35  # 투수는 1이닝씩. 한 이닝에 이만큼 던지면 이닝 중에도 바꾼다
EXHIBITION_SUB_INNING = 5  # 이 이닝부터 수비에 나갈 때 벤치 선수를 모두 내보낸다
SQUEEZE_INNING = 7  # 7회 이후 1점 차 이내 접전
SQUEEZE_RATE = {"적극": 0.30, "보통": 0.15, "신중": 0.05}  # 조건이 맞는 타석에서 스퀴즈를 지시하는 비율
SQUEEZE_SUCCESS = 0.62  # 스퀴즈 성공 (3루 주자 득점, 타자 아웃). 컨택 1당 +0.005, 최대 0.8
SQUEEZE_HIT = 0.05  # 번트 안타 (모두 산다). 주력 50 초과분 1당 +0.002
SQUEEZE_MIN_SPEED = 40  # 3루 주자가 이보다 느리면 하지 않는다
HIT_RUN_RATE = {"적극": 0.18, "보통": 0.10, "신중": 0.04}
HIT_RUN_CONTACT = 55  # 컨택이 이 이상이고 파워보다 높은 타자에게만
HIT_RUN_MIN_SPEED = 45
HIT_RUN_THIRD = 0.35  # 단타 때 1루 주자가 3루까지 가는 확률 보너스
HIT_RUN_HOME = 0.30  # 2루타 때 1루 주자가 홈까지 오는 확률 보너스
HIT_RUN_DOUBLED = 0.12  # 뜬공 아웃 때 1루 주자가 돌아오지 못해 더블 아웃

# ---- 이중 도루·홈 스틸 ----
DOUBLE_STEAL_SHARE = 0.5  # 1·2루에서 2루 주자가 3루를 훔칠 때 1루 주자도 같이 뛰는 비율 (이중 도루)
HOME_STEAL_SPEED = 70  # 이 주력 이상인 3루 주자만 홈 스틸을 노린다
HOME_STEAL_TRY = 0.04  # 조건이 맞는 타석에서 실제로 뛰는 비율 ('신중' 감독은 하지 않는다)
HOME_STEAL_BASE = 0.30  # 주력 70 주자의 홈 스틸 성공률. 주력 1당 +0.01, 좌완 투수(3루를 등진다)면 +0.08
HOME_STEAL_LEFTY = 0.08

# ---- 공이 빠지는 플레이·견제 ----
WILD_PITCH = 0.016  # 주자가 있는 타석에서 폭투가 나올 확률 (제구 50 기준)
WILD_PITCH_CONTROL = 0.03  # 제구 1당 배율 변화 (제구 30이면 약 1.8배, 70이면 0.55배)
PASSED_BALL = 0.004  # 포일 (포수 수비력 50 기준)
PASSED_BALL_SKILL = 0.035  # 포수 수비력 1당 배율 변화
BALK = 0.002  # 보크
PICKOFF_FIRST = 0.004  # 1루 주자(2루가 빈 경우) 견제사. 좌완 투수는 1루를 보고 던져 1.8배
PICKOFF_LEFTY = 1.8
PICKOFF_SECOND = 0.0012  # 2루 주자(3루가 빈 경우) 견제사

# ---- 주루사: 안타·희생플라이 때 한 베이스 더 가다 잡힌다 ----
# 주력 50 주자, 수비력 50 외야수 기준. 나머지(진루도 아웃도 아닌 경우)는 멈춘다
RUN_OUT = {"single_home": 0.05, "single_third": 0.025, "double_home": 0.06, "tag_up": 0.035}
RUN_OUT_SPEED = 0.025  # 주자 주력 1당 배율 (빠를수록 덜 잡힌다)
RUN_OUT_ARM = 0.02  # 외야수 수비력 1당 배율 (잘할수록 더 잡는다)

# ---- 수비 시프트 ----
SHIFT_PULL = 8  # 파워가 컨택보다 이만큼 이상 높은 좌타석 타자(파워 55 이상)에게 건다
SHIFT_MIN_POWER = 55
SHIFT_USE = 0.4  # 시프트를 거는 비율 = 0.4 + 0.5 × 운영 감각(awareness)
SHIFT_TO_OUT = 0.12  # 시프트에 걸리면 안타 중 이만큼이 땅볼 아웃
SHIFT_TO_HIT = 0.05  # 땅볼 아웃 중 이만큼은 비워 둔 쪽으로 빠지는 안타

# ---- 전진 수비: 3루 주자를 홈에서 막으려고 내야수가 앞으로 나온다 ----
INFIELD_IN_USE = 0.5  # 감독이 거는 비율 = 0.5 + 0.5 × 운영 감각 (7회 이후 그 주자가 동점·역전 점수, 2사 전)
INFIELD_IN_TO_HIT = 0.15  # 땅볼 아웃 중 이만큼이 앞으로 나온 내야를 빠지는 안타
INFIELD_IN_SCORE = 0.1  # 땅볼 아웃 때 (밀려나지 않는) 3루 주자가 홈에 들어오는 비율 (보통은 0.5)

# ---- 감독의 고의4구: 1루가 비고 득점권에 주자, 7회 이후 1점 차 안 ----
IBB_MIN = 50  # 타자 기량(컨택·파워·선구안 평균)이 이 이상이고
IBB_GAP = 6  # 다음 타자보다 이만큼 이상 높을 때
IBB_USE = 0.5  # 거르는 비율 = 0.5 + 0.5 × 운영 감각

# ---- 비디오 판독 ----
CHALLENGES = 2  # 팀당 한 경기 요청 횟수 (번복돼도 줄어든다)
CLOSE_PLAY = {"steal": 0.25, "pickoff": 0.4, "run": 0.12, "first_out": 0.04, "first_hit": 0.06}  # 접전이 되는 비율
MISCALL = 0.2  # 접전에서 심판이 처음에 틀리게 판정하는 비율
CHALLENGE_WRONG = 0.7  # 오심을 당한 팀이 판독을 요청할 확률 (+0.25 × awareness)
CHALLENGE_RIGHT = 0.35  # 맞는 판정에도 요청할 확률 (−0.25 × awareness)

POSITION_NAMES = {"C": "포수", "1B": "1루수", "2B": "2루수", "3B": "3루수", "SS": "유격수",
                  "LF": "좌익수", "CF": "중견수", "RF": "우익수"}

COMMENT = {
    Outcome.SINGLE: ["깔끔한 안타!", "내야를 빠져나가는 안타!", "중전 안타!", "밀어친 안타!"],
    Outcome.DOUBLE: ["외야를 가르는 2루타!", "펜스 앞까지 굴러가는 2루타!"],
    Outcome.TRIPLE: ["우중간 깊숙한 3루타!"],
    Outcome.HOME_RUN: ["담장을 넘어갑니다, 홈런!", "큼지막한 타구, 홈런!"],
    Outcome.STRIKEOUT: ["헛스윙 삼진.", "루킹 삼진.", "삼진으로 물러납니다."],
    Outcome.WALK: ["볼넷으로 출루."],
    Outcome.HIT_BY_PITCH: ["몸에 맞는 공으로 출루."],
    Outcome.GROUND_OUT: ["내야 땅볼 아웃.", "유격수 땅볼 아웃.", "2루수 땅볼 아웃."],
    Outcome.FLY_OUT: ["외야 뜬공 아웃.", "내야 플라이 아웃.", "중견수 뜬공 아웃."],
}


# 타석 결과 → (Play.kind, 그라운드에 띄울 짧은 결과)
PLAY_KIND = {
    Outcome.SINGLE: ("single", "안타"), Outcome.DOUBLE: ("double", "2루타"), Outcome.TRIPLE: ("triple", "3루타"),
    Outcome.HOME_RUN: ("home_run", "홈런"), Outcome.STRIKEOUT: ("strikeout", "삼진"),
    Outcome.WALK: ("walk", "볼넷"), Outcome.HIT_BY_PITCH: ("hit_by_pitch", "몸에 맞는 공"),
    Outcome.GROUND_OUT: ("ground_out", "땅볼 아웃"), Outcome.FLY_OUT: ("fly_out", "플라이 아웃"),
}


@dataclass
class TeamStats:
    runs: int = 0
    hits: int = 0
    at_bats: int = 0
    plate_appearances: int = 0
    strikeouts: int = 0
    walks: int = 0
    home_runs: int = 0
    errors: int = 0  # 수비 실책
    dropped: int = 0  # 낫아웃으로 내준 출루
    line: list[int] = field(default_factory=list)  # 이닝별 득점



def range_skill(b: Batter, pos: str) -> float:
    """수비 범위: 수비력 (외야수는 수비력 0.6 + 주력 0.4). 주 포지션이 아니면 OUT_OF_POSITION만큼 깎는다."""
    skill = b.fielding * (1 - RANGE_OF_SPEED) + b.speed * RANGE_OF_SPEED if pos in OUTFIELD else b.fielding
    return skill - (0 if b.position == pos else OUT_OF_POSITION)

class Game:
    def __init__(self, away: Team, home: Team, seed: int | None = None, record_plays: bool = False,
                 max_innings: int = MAX_INNINGS, doubleheader: bool = False, exhibition: bool = False,
                 park: Ballpark | None = None, rain_after: int | None = None):
        """record_plays: 타석마다 화면 연출용 기록(last_play)을 남긴다. 시즌 시뮬레이션은 끄고 GUI만 켠다.
        max_innings: 연장 상한 (포스트시즌 15). doubleheader: 같은 날 둘째 경기라 하루치 회복을 하지 않는다.
        exhibition: 올스타전. 투수는 1이닝씩 던지고, 중반에 벤치 선수가 모두 나온다.
        park: 경기하는 구장 (없으면 홈 팀 구장). rain_after: 이만큼 반 이닝을 마친 뒤 비가 쏟아져 경기가 멈춘다
        (강우 콜드, 서스펜디드 또는 노게임). None이면 비가 오지 않는다."""
        self.exhibition = exhibition
        self.doubleheader = doubleheader  # 같은 날 둘째 경기 (화면 안내용)
        self.park = park or home.park
        self.rain_after = rain_after
        self.called = ""  # "강우 콜드" / "서스펜디드" / "노게임": 비로 멈춘 경기
        self.no_game = False  # 정식 경기가 되기 전에 멈춰 기록을 남기지 않는 경기
        self.suspended = False  # 정식 경기가 되기 전에 멈춰, 나중에 그 자리부터 이어서 치를 경기
        self.resumed = 0  # 서스펜디드 뒤 이어서 치른 횟수
        self.suspended_at: list[str] = []  # 멈춘 시점 ("4회말")
        self._snapshot: dict[Team, tuple] = {}  # 멈출 때 팀의 라인업·벤치·마운드·타순 위치
        self._charged: dict[Pitcher, int] = {}  # 이미 피로(tired)·시즌 체력에 반영한 투구 수 (서스펜디드 전)
        self.away = away
        self.max_innings = max_innings
        self.home = home
        self.rng = random.Random(seed)
        # 화면 연출용 난수 (투구 순서·타구 위치). 경기 난수와 따로 써서 결과에 영향을 주지 않는다
        self.view_rng = random.Random(None if seed is None else f"view-{seed}")
        self.record_plays = record_plays
        self.last_play: Play | None = None  # 마지막 타석의 기록. 도루 실패로 끝난 차례나 기록을 끈 경기면 None
        # 기록을 끈 경기에서는 하나를 돌려쓴다 (중계 문장을 만들 때 수비 위치가 필요하다)
        self._play: Play = Play(kind="", label="", batter=None, pitcher=None, pitches=0, seed=0.0)
        self.last_moves: list[Move] = []  # 마지막 차례에서 타석 전에 주자가 움직인 일 (도루·견제사·폭투 등)
        self._scored_now: list[Batter] = []  # 지금 기록 중인 일에서 홈을 밟은 주자
        self._move_label = ""
        self.stats = [TeamStats(), TeamStats()]  # 0: 원정, 1: 홈
        self.inning = 1
        self.top = True
        self.outs = 0
        self.bases: list[Batter | None] = [None, None, None]
        self.is_over = False
        self.result_text = ""
        self.log: list[str] = []
        away.start_game(rest=not doubleheader)
        home.start_game(rest=not doubleheader)
        self.batting_lines: dict[Batter, BattingLine] = {}
        self.pitching_lines: dict[Pitcher, PitchingLine] = {}
        self.pinch_hits = 0
        self.pinch_runs = 0
        self.bunts = 0  # 번트 시도
        self.one_points = [0, 0]  # 팀별 원포인트 교체 횟수
        self.one_point_line = BattingLine()  # 원포인트로 올라온 투수가 노린 타자의 결과
        self._one_point: dict[Pitcher, Batter] = {}  # 원포인트로 올라온 투수 → 노린 타자
        self._faced: dict[Pitcher, int] = {}  # 이 경기에서 투수가 상대한 타자 수
        self.arm_lines: dict[tuple[str, str], BattingLine] = {}  # (투구 폼, 같은 손/반대 손)별 피타격
        # 좌우 상성별 타격 기록: 투수와 같은 손 타석 / 반대 손 타석
        self.split_lines = {"same": BattingLine(), "opp": BattingLine()}
        self._unearned: set[Batter] = set()  # 실책·낫아웃으로 나간 주자 (들어와도 비자책)
        self._lost_outs = 0  # 이번 이닝에 실책·낫아웃으로 놓친 아웃
        self.errors_by_pos: dict[str, int] = {}  # 수비 위치별 실책
        # 수비 범위 기록: 선수별 [호수비(안타를 아웃으로), 놓친 타구(아웃을 안타로), 막은 실점(놓치면 −)]
        self.range_lines: dict[Batter, list[float]] = {}
        self.range_by_pos: dict[str, float] = {}  # 수비 위치별 막은 실점
        self._range_catch: tuple[Batter, str] | None = None  # 이번 타석에 호수비한 수비수 (아웃 처리를 맡는다)
        self._seen: dict[tuple[Pitcher, Batter], int] = {}  # 이 경기에서 투수가 타자를 상대한 횟수
        self.look_lines = [BattingLine(), BattingLine(), BattingLine()]  # 첫/두 번째/세 번째 이상 대결
        self._misreads: dict[Pitcher, float] = {}  # 감독이 그 투수의 피로도를 잘못 보는 정도
        self._cold: set[Batter] = set()  # 대타로 나와 아직 첫 타석을 마치지 않은 타자
        self.depth_lines: dict[tuple[int, int], BattingLine] = {}  # 선발투수의 (구종 수, 대결 횟수)별 피타격
        # 타순 자리별로 나온 선수와 역할 (선발은 수비 위치, 교체는 대타·대주자·대수비 위치). 경기 뒤 기록표용.
        # 대타·대주자가 그대로 수비에 나가면 '대타 LF'처럼 수비 위치가 붙는다
        self.lineage: list[list[list[tuple[Batter, str]]]] = [
            [[(b, pos)] for b, pos in zip(t.lineup, t.slot_positions)] for t in (away, home)
        ]
        self._hit_run = False  # 이번 타석에 히트 앤드 런을 걸었는지
        # ---- 플레이어 지시 (`command`) ----
        self.steps = 0  # 지금까지 진행한 차례 수 (play_next를 부른 횟수). 지시가 몇 번째 차례 앞에서 나왔는지 가리킨다
        self._order: tuple[Team, str] | None = None  # 다음 차례의 공격 작전: steal / bunt / squeeze / swing
        self._act: str | None = None  # 이번 차례에 쓰는 공격 작전
        self._held: set[Pitcher] = set()  # 지시로 올린 투수: 한 타자를 상대하기 전에는 감독이 바꾸지 않는다
        self._walk_order: Team | None = None  # 다음 타자를 고의4구로 내보내라는 지시를 낸 수비 팀
        self._infield_order: Team | None = None  # 다음 타석에 전진 수비를 하라는 지시를 낸 수비 팀
        self._infield_in = False  # 이번 타석에 수비 팀이 전진 수비를 하는지
        # 투수 교체를 플레이어가 직접 하는 팀: 감독이 바꿀 때라고 보면 바꾸지 않고 멈춰서 advice에 추천을 남긴다
        self.manual: set[Team] = set()
        self.advice: tuple[Team, str, Pitcher] | None = None  # (팀, 이유, 추천 투수): 이번 차례가 멈춘 까닭
        self._advised = False  # 지난 차례가 추천으로 멈췄다: 이번 차례는 감독 판단 없이 그대로 진행한다
        self._quiet: tuple | None = None  # (이닝, 초말, 투수): 이 반 이닝에 이 투수로는 다시 추천하지 않는다
        self._ordered: set[Batter] = set()  # 지시로 낸 대타: 감독이 그 타석에 다시 대타를 내지 않는다
        for team in (away, home):
            for b in team.lineup:
                self.batting_lines[b] = BattingLine(games=1)
            self.pitching_lines[team.pitcher] = PitchingLine(games=1, gs=1)
        self.pitchers_used: list[list[Pitcher]] = [[away.pitcher], [home.pitcher]]
        self.winning_pitcher: Pitcher | None = None
        self.losing_pitcher: Pitcher | None = None
        self.save_pitcher: Pitcher | None = None
        self._resp: dict[Batter, Pitcher] = {}  # 주자를 내보낸 책임 투수
        self._entry_lead: dict[Pitcher, int] = {}  # 구원 등판 당시 점수 차
        self._hold_cands: list[Pitcher] = []
        self._w_cand: Pitcher | None = None  # 지금 경기가 끝나면 승리투수
        self._l_cand: Pitcher | None = None
        self._inning_start = False
        self._no_rbi = False  # 병살·낫아웃처럼 타점이 안 붙는 플레이
        # 폭투·포일·보크·견제사·주루사·이중 도루·홈 스틸·시프트·비디오 판독 횟수 (리그 집계용)
        self.events: Counter[str] = Counter()
        self.challenges = [CHALLENGES, CHALLENGES]  # 팀별 남은 비디오 판독 요청
        self._notes: list[str] = []  # 이번 타석 중계 문장 뒤에 붙일 말 (주루사·판독)
        self._sure_call = False  # 1루 접전을 판정한 타석: 실책 판정을 하지 않는다
        self._infield_hit = False
        self._pending: list[str] = [f"■ {self.park.name}"]  # 구장
        self._start_half()
        self.log.extend(self._pending)  # 1회초 시작 문구
        self._pending = []

    # ---------- 공개 API ----------

    @property
    def batting_idx(self) -> int:
        return 0 if self.top else 1

    @property
    def batting(self) -> Team:
        return self.away if self.top else self.home

    @property
    def fielding(self) -> Team:
        return self.home if self.top else self.away

    @property
    def score(self) -> tuple[int, int]:
        return self.stats[0].runs, self.stats[1].runs

    @property
    def winner(self) -> Team | None:
        a, h = self.score
        return self.away if a > h else self.home if h > a else None

    def inning_label(self) -> str:
        return f"{self.inning}회{'초' if self.top else '말'}"

    def base_label(self) -> str:
        occ = [str(i + 1) for i, r in enumerate(self.bases) if r]
        if not occ:
            return "주자 없음"
        if len(occ) == 3:
            return "만루"
        return ",".join(occ) + "루"

    def play_next(self) -> list[str]:
        """타석 하나를 진행하고 새로 생긴 중계 문장을 돌려준다."""
        if self.is_over:
            return []
        lines = self._pending
        self._pending = []
        self.last_play = None
        self.last_moves = []
        self.steps += 1
        self.advice = None
        if self._advised:  # 추천으로 멈췄던 차례 뒤: 플레이어가 바꿨거나 그대로 간다
            self._advised = False
        elif self._manage_pitching(lines):
            self._advised = True  # 직접 교체하는 팀에 추천을 남기고 타석 전에 멈춘다
            self.log.extend(lines)
            return lines
        order, self._order = self._order, None
        self._act = order[1] if order is not None and order[0] is self.batting else None
        walk, self._walk_order = self._walk_order, None
        infield, self._infield_order = self._infield_order, None
        self._infield_in = False
        self._maybe_pinch_run(lines)
        # 타석 전(투구 사이)의 일: 견제, 도루, 폭투·포일·보크
        for event in (self._maybe_pickoff, self._maybe_steal, self._maybe_loose_ball):
            snap = self._snap_move() if self.record_plays else None
            event(lines)
            if snap is not None:
                self._record_move(snap)
            if self._is_walk_off():  # 홈 스틸·폭투로 끝내기
                return self._walk_off(lines)
            if self.outs >= 3:  # 견제사·도루 실패로 이닝 종료. 타자는 다음 이닝 선두로 나온다
                return self._close(lines)
        self._maybe_pinch_hit(lines)
        if walk is not self.fielding and self._wants_walk():
            walk = self.fielding
        if walk is not self.fielding:
            self._infield_in = self._wants_infield_in(infield is self.fielding)
        batter = self.batting.next_batter()
        pitcher = self.fielding.pitcher
        self._resp[batter] = pitcher
        st = self.stats[self.batting_idx]
        bl = self.batting_lines[batter]
        pl = self.pitching_lines[pitcher]
        situation = f"[{self.inning_label()} {self.outs}사 {self.base_label()}]"
        if self.record_plays:
            self._play = Play(
                kind="", label="", batter=batter, pitcher=pitcher, pitches=0, seed=self.view_rng.random(),
                side=batter.side_against(pitcher.throws), inning=self.inning, top=self.top, outs=self.outs,
                bases=list(self.bases), stats=[replace(t, line=list(t.line)) for t in self.stats],
                pitcher_line=replace(pl), batter_line=replace(bl),
            )
        play = self._play

        seen = self._seen.get((pitcher, batter), 0)
        self._seen[pitcher, batter] = seen + 1
        self._faced[pitcher] = self._faced.get(pitcher, 0) + 1
        cold = PINCH_COLD if batter in self._cold else 0.0
        self._cold.discard(batter)

        runs_before, outs_before = st.runs, self.outs
        self._scored_now = []
        self._no_rbi = False
        self._notes = []
        self._sure_call = False
        self._range_catch = None
        self._infield_hit = False  # 1루 접전 끝에 세이프가 된 내야 안타
        self._hit_run = False
        act, self._act = self._act, None
        if walk is self.fielding:
            text = self._intentional_walk(batter, st, bl)
        elif act == "squeeze" and self._can_squeeze():
            text = self._squeeze(batter, st, bl, pl)
        elif act == "bunt" and self._can_bunt():
            text = self._bunt(batter, st, bl, pl)
        elif act != "swing" and self._wants_squeeze(batter):
            text = self._squeeze(batter, st, bl, pl)
        elif act != "swing" and self._wants_bunt(batter):
            text = self._bunt(batter, st, bl, pl)
        else:
            self._hit_run = act != "swing" and self._wants_hit_run(batter)
            text = self._swing(batter, pitcher, st, bl, pl, seen, cold)
            if self._infield_in:
                text = "전진 수비. " + text
            if self._hit_run:
                self.events["히트 앤드 런"] += 1
                if self._play.kind not in ("walk", "hit_by_pitch"):  # 볼넷이면 주자가 그냥 걸어간다
                    text = "히트 앤드 런! " + text
        if self._notes:
            text += " " + " ".join(self._notes)
        scored = st.runs - runs_before
        pl.outs += min(self.outs, 3) - outs_before
        if not self._no_rbi:
            bl.rbi += scored
        if scored:
            a, h = self.score
            text += f" {scored}점 득점! ({self.away.short} {a} : {h} {self.home.short})"
        lines.append(f"{situation} {batter.name}: {text}")
        if self.record_plays:
            play.runs = scored
            play.hit_run = self._hit_run and play.kind not in ("walk", "hit_by_pitch")
            play.after = list(self.bases)
            play.scored = list(self._scored_now)
            if self._is_walk_off():
                play.label = "끝내기 " + ("홈런" if play.kind == "home_run" else "안타" if play.kind in
                                         ("single", "double", "triple") else play.label)
            self.last_play = play

        if self._is_walk_off():
            return self._walk_off(lines)
        return self._close(lines)

    def _snap_move(self) -> Move:
        """타석 전 일이 일어나기 전 상황을 찍어 둔다 (화면 연출용)."""
        self._scored_now = []
        self._move_label = ""
        batting = self.batting
        return Move(label="", before=list(self.bases), after=[], inning=self.inning, top=self.top, outs=self.outs,
                    pitcher=self.fielding.pitcher, batter=batting.lineup[batting.order_idx],
                    stats=[replace(t, line=list(t.line)) for t in self.stats],
                    pitcher_line=replace(self.pitching_lines[self.fielding.pitcher]),
                    batter_line=replace(self.batting_lines[batting.lineup[batting.order_idx]]))

    def _record_move(self, m: Move) -> None:
        if m.before == self.bases and m.outs == self.outs and not self._scored_now:
            return  # 아무 일도 없었다
        m.label, m.after, m.scored, m.outs_after = self._move_label, list(self.bases), list(self._scored_now), self.outs
        self.last_moves.append(m)

    def _walk_off(self, lines: list[str]) -> list[str]:
        self._finish(walk_off=True)
        lines.extend(self._pending)
        self._pending = []
        self.log.extend(lines)
        return lines

    def _close(self, lines: list[str]) -> list[str]:
        """타석(또는 도루 실패) 뒤 이닝 종료를 처리하고 이번에 나온 중계 문장을 돌려준다."""
        if self.outs >= 3:
            self._end_half()
        lines.extend(self._pending)
        self._pending = []
        self.log.extend(lines)
        return lines

    def _swing(self, batter: Batter, pitcher: Pitcher, st: TeamStats, bl: BattingLine, pl: PitchingLine,
               seen: int, cold: float) -> str:
        """보통의 타석: 결과를 뽑아 기록하고 주자를 처리한다."""
        outcome = resolve_at_bat(
            batter, pitcher, self.rng, self._fatigue_penalty(pitcher), batter.condition_penalty + cold, seen, self.park
        )
        prefix = ""
        if self._shift_on(batter, pitcher):
            self.events["시프트"] += 1
            if outcome == Outcome.SINGLE and self.rng.random() < SHIFT_TO_OUT:
                outcome = Outcome.GROUND_OUT
                self.events["시프트 아웃"] += 1
                prefix = "시프트에 걸렸습니다! "
            elif outcome == Outcome.GROUND_OUT and self.rng.random() < SHIFT_TO_HIT:
                outcome = Outcome.SINGLE
                self.events["시프트 안타"] += 1
                prefix = "시프트로 비워 둔 쪽으로 빠집니다! "
        if self._infield_in:
            self.events["전진 수비"] += 1
            if outcome == Outcome.GROUND_OUT and self.rng.random() < INFIELD_IN_TO_HIT:
                outcome = Outcome.SINGLE
                self.events["전진 수비 안타"] += 1
                prefix = "앞으로 나온 내야를 빠져나갑니다! "
        outcome, note = self._range_play(outcome)
        prefix += note
        if not note:  # 호수비·놓친 타구는 1루 접전을 따로 보지 않는다
            outcome = self._first_base_call(outcome)
        n = pitches_thrown(outcome, self.rng)
        pl.pitches += n
        self._play.pitches = n
        st.plate_appearances += 1
        same = batter.side_against(pitcher.throws) == pitcher.throws
        look = min(seen, 2)
        tracked = [bl, self.split_lines["same" if same else "opp"], self.look_lines[look]]
        tracked.append(self.arm_lines.setdefault((pitcher.arm, "same" if same else "opp"), BattingLine()))
        if self._one_point.get(pitcher) is batter and self._faced[pitcher] == 1:
            tracked.append(self.one_point_line)
        if pitcher.is_starter and pl.gs:
            tracked.append(self.depth_lines.setdefault((len(pitcher.repertoire), look), BattingLine()))
        for line in tracked:
            line.pa += 1
            if outcome.is_at_bat:
                line.ab += 1
            if outcome.is_hit:
                line.h += 1
            if outcome == Outcome.DOUBLE:
                line.d2 += 1
            elif outcome == Outcome.TRIPLE:
                line.d3 += 1
            elif outcome == Outcome.HOME_RUN:
                line.hr += 1
            elif outcome == Outcome.STRIKEOUT:
                line.k += 1
            elif outcome == Outcome.WALK:
                line.bb += 1
            elif outcome == Outcome.HIT_BY_PITCH:
                line.hbp += 1
        if outcome.is_at_bat:
            st.at_bats += 1
        if outcome.is_hit:
            st.hits += 1
            pl.h += 1
        if outcome == Outcome.HOME_RUN:
            pl.hr += 1
        elif outcome == Outcome.STRIKEOUT:
            pl.k += 1
        elif outcome == Outcome.WALK:
            pl.bb += 1
        elif outcome == Outcome.GROUND_OUT:
            pl.gb += 1
        elif outcome == Outcome.FLY_OUT:
            pl.fb += 1

        text = prefix + self._apply(outcome, batter, st)
        if self._is_walk_off():
            # 결승점이 들어오는 순간 경기 종료: 홈런이 아닌 장타는 끝내기 안타로 기록
            if outcome == Outcome.HOME_RUN:
                text = "끝내기 홈런!"
            elif outcome.is_hit:
                text = "끝내기 안타!"
            else:
                text = f"{text} 끝내기!"
        return text

    def play_all(self) -> list[str]:
        while not self.is_over:
            self.play_next()
        return self.log

    # ---------- 플레이어 지시 ----------
    # 감독(AI)이 경기를 운영하는 중에 플레이어가 끼어든다. 지시는 다음 차례(play_next)부터 듣는다.
    # 지시는 경기 난수를 쓰지 않아서, 같은 차례 앞에서 같은 지시를 다시 넣으면 결과가 같다 (이어 하기).

    def _can_bunt(self) -> bool:
        """희생번트: 2사 전 1루나 2루에 주자가 있고 3루는 비었을 때."""
        return self.outs < 2 and not self.bases[2] and bool(self.bases[0] or self.bases[1])

    def _can_squeeze(self) -> bool:
        return self.outs < 2 and self.bases[2] is not None

    def options(self, team: Team) -> dict:
        """team이 다음 차례 앞에서 낼 수 있는 지시.
        수비면 {"side": "field", "pitchers": 바꿀 수 있는 불펜, "walk": 고의4구 지시를 냈는지, "manual": 투수 교체를
        직접 하는지, "advice": 멈춘 까닭이면 (이유, 감독이 추천한 투수)}, 공격이면 {"side": "bat", "pinch_hit": 벤치,
        "pinch_run": {베이스: 주자}, "steal": 뛸 주자 또는 None, "bunt", "squeeze": 가능 여부}."""
        if self.is_over or self.exhibition or team not in (self.away, self.home):
            return {}
        if team is self.fielding:
            used = self.pitchers_used[0 if team is self.away else 1]
            return {"side": "field", "pitcher": team.pitcher,
                    "pitchers": [p for p in team.bullpen if p not in used and p is not team.pitcher],
                    "batter": self.batting.lineup[self.batting.order_idx], "walk": self._walk_order is team,
                    "infield": self._infield_order is team, "can_infield": self._can_infield_in(),
                    "manual": team in self.manual,
                    "advice": self.advice[1:] if self.advice is not None and self.advice[0] is team else None}
        target = self._steal_target()
        return {"side": "bat", "batter": team.lineup[team.order_idx], "pinch_hit": list(team.bench_today),
                "pinch_run": {i: r for i, r in enumerate(self.bases) if r is not None and r in team.lineup},
                "steal": target[0] if target else None, "bunt": self._can_bunt(), "squeeze": self._can_squeeze(),
                "order": self._order[1] if self._order is not None else None}

    def _member(self, team: Team, pid: int):
        return next((x for x in team.org_batters + team.org_pitchers if x.pid == pid), None)

    def command(self, team: Team, cmd: dict) -> list[str]:
        """지시 하나를 넣는다. cmd: {"c": pitcher·walk·manual·pinch_hit·pinch_run·steal·bunt·squeeze·swing,
        "p": 선수 pid, "b": 대주자를 낼 베이스(0~2), "on": manual이면 직접 할지}. 들은 지시는 중계 문장을 돌려주고, 지금 낼 수 없는 지시면 빈 목록."""
        opt = self.options(team)
        kind = cmd.get("c")
        x = self._member(team, cmd["p"]) if "p" in cmd else None
        lines: list[str] = []
        if kind == "pitcher" and opt.get("side") == "field" and x in opt["pitchers"]:
            fi = 0 if team is self.away else 1
            self._bring_in(x, self.stats[fi].runs - self.stats[1 - fi].runs, "지시", lines)
            self._held.add(x)
        elif kind == "walk" and opt.get("side") == "field":
            self._walk_order = team
            lines.append(f"  ↳ 고의4구 지시({team.short}): {opt['batter'].name}")
        elif kind == "infield" and opt.get("side") == "field" and opt["can_infield"]:
            self._infield_order = team
            lines.append(f"  ↳ 전진 수비 지시({team.short})")
        elif kind == "manual" and opt:
            on = bool(cmd.get("on", True))
            if on != (team in self.manual):
                (self.manual.add if on else self.manual.discard)(team)
                lines.append(f"  ↳ 투수 교체({team.short}): {'직접 합니다' if on else '감독에게 맡깁니다'}")
        elif kind == "pinch_hit" and opt.get("side") == "bat" and x in opt["pinch_hit"]:
            idx = team.order_idx
            old = team.lineup[idx]
            team.lineup[idx] = x
            self.lineage[self.batting_idx][idx].append((x, "대타"))
            self._cold.add(x)
            self._ordered.add(x)
            team.bench_today.remove(x)
            self.batting_lines[x] = BattingLine(games=1)
            self.pinch_hits += 1
            lines.append(f"  ↳ 대타({team.short}): {old.name} → {x.name}")
        elif kind == "pinch_run" and opt.get("side") == "bat" and x in opt["pinch_hit"] and cmd.get("b") in opt["pinch_run"]:
            base = cmd["b"]
            runner = self.bases[base]
            idx = team.lineup.index(runner)
            team.lineup[idx] = x
            self.lineage[self.batting_idx][idx].append((x, "대주자"))
            team.bench_today.remove(x)
            self.bases[base] = x
            self._resp[x] = self._resp.get(runner, self.fielding.pitcher)
            if runner in self._unearned:
                self._unearned.add(x)
            self.batting_lines[x] = BattingLine(games=1)
            self.pinch_runs += 1
            lines.append(f"  ↳ 대주자({team.short}): {runner.name} → {x.name}")
        elif opt.get("side") == "bat" and (kind == "swing" or (kind == "steal" and opt["steal"] is not None)
                                           or (kind in ("bunt", "squeeze") and opt[kind])):
            self._order = (team, kind)
            label = f"{opt['steal'].name} 도루" if kind == "steal" else {"bunt": "희생번트", "squeeze": "스퀴즈", "swing": "강공"}[kind]
            lines.append(f"  ↳ 작전({team.short}): {label}")
        if lines:
            lines[0] = lines[0].replace("투수 교체(", "투수 교체 지시(", 1)
            self.log.extend(lines)
        return lines

    def play_through(self, team: Team | None, cmds: list[dict]) -> None:
        """끝까지 진행하면서 기록해 둔 지시(cmd["s"]: 몇 번째 차례 앞에서 냈는지)를 그 차례 앞에서 다시 넣는다."""
        todo = sorted(cmds, key=lambda c: c["s"])
        i = 0
        while not self.is_over:
            while team is not None and i < len(todo) and todo[i]["s"] <= self.steps:
                self.command(team, todo[i])
                i += 1
            self.play_next()

    # ---------- 득점 기록 ----------

    def _score(self, st: TeamStats, runner: Batter, home_run: bool = False, earned: bool = True) -> None:
        """득점 1점. 끝내기 결승점이 난 뒤에는 홈런이 아니면 더 인정하지 않는다. earned=False: 포일 득점(비자책)."""
        if self.record_plays:
            self._scored_now.append(runner)
        if self._is_walk_off() and not home_run:
            return
        opp_runs = self.stats[1 - self.batting_idx].runs
        resp = self._resp.get(runner, self.fielding.pitcher)
        if st.runs == opp_runs:  # 리드를 잡는 점수
            self._w_cand, self._l_cand = self.batting.pitcher, resp
        elif st.runs + 1 == opp_runs:  # 동점이 되는 점수
            self._w_cand = self._l_cand = None
        st.runs += 1
        st.line[-1] += 1
        self.batting_lines[runner].r += 1
        self.pitching_lines[resp].r += 1
        # 자책점: 실책으로 나간 주자이거나, 실책이 없었으면 이미 끝났을 이닝이면 비자책
        if earned and runner not in self._unearned and self.outs + self._lost_outs < 3:
            self.pitching_lines[resp].er += 1

    # ---------- 투수 운용 ----------

    def fatigue(self, p: Pitcher) -> float:
        """피로도. 1.0이면 그 투수의 체력을 다 쓴 상태."""
        return (p.tired + self.pitching_lines[p].pitches - self._charged.get(p, 0)) / p.capacity

    def _fatigue_penalty(self, p: Pitcher) -> float:
        """오늘 경기의 피로 + 시즌 체력 저하로 깎이는 구위·제구."""
        in_game = max(0.0, self.fatigue(p) - FATIGUE_START) * FATIGUE_PENALTY
        return min(MAX_FATIGUE_PENALTY, in_game + p.condition_penalty)

    def _judged_fatigue(self, team: Team, p: Pitcher) -> float:
        """감독이 보는 피로도. 운영 능력이 낮으면 실제와 어긋난다 (한 등판 동안은 같은 쪽으로)."""
        if p not in self._misreads:
            sd = MISREAD_FATIGUE * team.sloppiness
            self._misreads[p] = self.rng.gauss(0, sd) if sd else 0.0
        return self.fatigue(p) + self._misreads[p]

    def _misjudge(self, team: Team) -> float:
        """선수 한 명을 평가할 때 섞이는 오차 (능력치 합계 단위)."""
        sd = MISREAD_RATING * team.sloppiness
        return self.rng.gauss(0, sd) if sd else 0.0

    def _matchup(self, p: Pitcher) -> float:
        """이 투수가 다음 타자들을 상대할 때의 좌우·구종 상성 이득 (구위+제구 합계 단위, 양수면 투수 유리)."""
        team = self.batting
        total = 0.0
        for i in range(MATCHUP_BATTERS):
            b = team.lineup[(team.order_idx + i) % len(team.lineup)]
            same = b.side_against(p.throws) == p.throws
            total += pitch_style(p)["same" if same else "opp"] - platoon_edge(b, p)
        return 2 * total / MATCHUP_BATTERS

    def _third_time(self, team: Team, p: Pitcher) -> float:
        """다음 타자가 이 투수를 세 번째 이상 만날 때 깎일 구위를 피로도로 환산한 값.

        구종이 적은 투수일수록 크다. 운영 능력이 높은 감독일수록 이걸 교체 판단에 넣는다.
        """
        nxt = self.batting.lineup[self.batting.order_idx]
        seen = self._seen.get((p, nxt), 0)
        if seen < 2:
            return 0.0
        return team.awareness * max(0.0, familiarity(p, seen)) / FATIGUE_PENALTY

    def _manage_pitching(self, lines: list[str]) -> bool:
        """타석 전에 수비 팀 감독(AI)이 투수 교체를 판단한다.
        투수 교체를 직접 하는 팀(manual)이면 바꾸지 않고 advice에 추천을 남긴 뒤 True (차례를 멈춘다)."""
        inning_start, self._inning_start = self._inning_start, False
        team = self.fielding
        fi = 1 - self.batting_idx
        p = team.pitcher
        pl = self.pitching_lines[p]
        if self.exhibition:
            self._exhibition_pitching(lines, inning_start)
            return False
        if p in self._held:
            if not self._faced.get(p, 0):
                return False  # 지시로 올린 투수는 한 타자는 상대한다
            self._held.discard(p)
        f = self._judged_fatigue(team, p)  # 감독이 보는 피로도
        lead = self.stats[fi].runs - self.stats[self.batting_idx].runs
        save_situation = self.inning >= REGULATION_INNINGS and 1 <= lead <= 3

        started = p is self.pitchers_used[fi][0]
        reason = None
        if started:
            going_for_cg = self.inning >= 8 and pl.r <= 1
            limit = (COMPLETE_GAME_LIMIT if going_for_cg else STARTER_LIMIT) + HOOK_SHIFT[team.tactic("hook")]
            judged = f + self._third_time(team, p)
            if judged >= limit or (inning_start and judged >= limit - 0.1):
                reason = "투구 수"
            elif pl.r >= 7 or (pl.r >= 5 and self.inning <= 4):
                reason = "대량 실점"
            elif inning_start and save_situation and not (going_for_cg and f < STARTER_LIMIT):
                reason = "마무리"
        else:
            share = RELIEVER_INNING_SHARE if self.inning >= 7 else LONG_RELIEF_SHARE
            if f >= 1.0 or (inning_start and pl.pitches >= share * p.capacity):
                reason = "투구 수"
            elif pl.r >= 4:
                reason = "실점"
            elif inning_start and save_situation and p.role != "CL":
                reason = "마무리"
            elif p in self._one_point and self._faced.get(p, 0) >= 1 and self._bad_matchup(p):
                reason = "원포인트 임무 끝"
        new = None
        if reason is None:
            new = self._one_point_pick(team, p, lead, save_situation)
            if new is None:
                return False
            reason = "원포인트"

        if new is None:
            new = self._pick_reliever(team, lead, save_situation, want_closer=reason == "마무리")
        if new is None and f >= EMERGENCY_FATIGUE:
            unused = [x for x in team.bullpen if x not in self.pitchers_used[fi]]
            if unused:  # 쉰 투수가 없으면 그나마 덜 지친 투수
                new = min(unused, key=lambda x: x.tired / x.max_pitches)
        if new is None:
            return False  # 남은 투수가 없으면 지쳐도 계속 던진다
        if team in self.manual:
            here = (self.inning, self.top, p)
            if self._quiet == here:
                return False  # 이 반 이닝에 이 투수로 이미 추천했다
            self._quiet = here
            self.advice = (team, reason, new)
            return True
        if reason == "원포인트":
            self.one_points[fi] += 1
            self._one_point[new] = self.batting.lineup[self.batting.order_idx]
        self._bring_in(new, lead, reason, lines)
        return False

    def _bring_in(self, new: Pitcher, lead: int, reason: str, lines: list[str]) -> None:
        """수비 팀 투수를 new로 바꾼다."""
        team = self.fielding
        fi = 1 - self.batting_idx
        p = team.pitcher
        pl = self.pitching_lines[p]
        started = p is self.pitchers_used[fi][0]
        if not started and 1 <= self._entry_lead[p] <= 3 and pl.outs >= 1 and lead > 0:
            self._hold_cands.append(p)
        team.pitcher = new
        self.pitchers_used[fi].append(new)
        self.pitching_lines[new] = PitchingLine(games=1)
        self._entry_lead[new] = lead
        tag = f" 원포인트 — {self._one_point[new].name} 상대" if reason == "원포인트" else ""
        lines.append(
            f"  ↳ 투수 교체({team.short}): {p.name} → {new.name}{tag}"
            f"  [{p.name} {pl.innings}이닝 {pl.r}실점 {pl.pitches}구]"
        )

    def _exhibition_pitching(self, lines: list[str], inning_start: bool) -> None:
        """올스타전: 투수는 1이닝씩 던진다. 명단 순서대로 아직 안 던진 투수가 나온다."""
        team = self.fielding
        fi = 1 - self.batting_idx
        pl = self.pitching_lines[team.pitcher]
        if not ((inning_start and pl.outs >= 3) or pl.pitches >= EXHIBITION_PITCH_LIMIT):
            return
        new = next((x for x in team.bullpen if x not in self.pitchers_used[fi]), None)
        if new is not None:
            self._bring_in(new, self.stats[fi].runs - self.stats[self.batting_idx].runs, "올스타", lines)

    def _edge_vs(self, p: Pitcher, b: Batter) -> float:
        """투수가 이 타자를 상대할 때의 좌우·폼·구종 상성 이득 (구위+제구 합계 단위, 양수면 투수 유리)."""
        same = b.side_against(p.throws) == p.throws
        return 2 * (pitch_style(p)["same" if same else "opp"] - platoon_edge(b, p))

    def _bad_matchup(self, p: Pitcher) -> bool:
        """원포인트로 올라온 투수에게 다음 타자가 불리한 상대인지 (상성이 투수에게 손해)."""
        b = self.batting.lineup[self.batting.order_idx]
        return self._edge_vs(p, b) < 0

    def _one_point_pick(self, team: Team, p: Pitcher, lead: int, save_situation: bool) -> Pitcher | None:
        """접전 후반, 다음 타자 한 명을 잡을 투수로 바꿀지 판단한다. 바꿀 투수를 돌려준다."""
        fi = 0 if team is self.away else 1
        if (team.reliever_key is not None or self.inning < ONE_POINT_INNING or abs(lead) > ONE_POINT_MAX_LEAD
                or self.one_points[fi] >= ONE_POINT_PER_GAME or p.role == "CL" or save_situation
                or self._faced.get(p, 0) < 1 or self.rng.random() >= team.awareness):
            return None
        used = self.pitchers_used[fi]
        rested = [x for x in team.bullpen if x not in used and x.rested]
        cands = [x for x in rested if x.role != "CL"]
        if len(rested) - 1 < ONE_POINT_RESERVE or not cands:
            return None
        b = self.batting.lineup[self.batting.order_idx]
        core = sorted((x.bat_rating for x in self.batting.lineup), reverse=True)[ONE_POINT_CORE - 1]
        if b.bat_rating < core or not (any(self.bases) or self.inning >= 8):
            return None  # 상대 중심 타자(타격 상위 4명)에게만. 7회에는 주자가 있을 때만

        def judged(x: Pitcher, penalty: float) -> float:
            return x.stuff + x.control - 2 * penalty + self._edge_vs(x, b) + self._misjudge(team)

        now = judged(p, max(0.0, self._judged_fatigue(team, p) - FATIGUE_START) * FATIGUE_PENALTY + p.condition_penalty)
        scores = {x: judged(x, x.condition_penalty) for x in cands}
        best = max(cands, key=scores.__getitem__)
        if scores[best] - now < ONE_POINT_GAP[team.tactic("pinch")]:
            return None
        return best

    def _maybe_pinch_hit(self, lines: list[str]) -> None:
        """7회 이후 지고 있거나 동점인 승부처에서 약한 타자 대신 벤치의 더 좋은 타자를 낸다."""
        team = self.batting
        if self.inning < 7 or not team.bench_today or team.lineup[team.order_idx] in self._ordered:
            return
        diff = self.stats[self.batting_idx].runs - self.stats[1 - self.batting_idx].runs
        if diff > 0 or diff < -4:
            return
        if not (self.bases[1] or self.bases[2] or self.inning >= REGULATION_INNINGS):
            return
        idx = team.order_idx
        batter = team.lineup[idx]
        any_position = team.slot_positions[idx] == "DH"
        cands = [b for b in team.bench_today if any_position or b.group == batter.group]
        if not cands:
            return
        pitcher = self.fielding.pitcher

        def rating(b: Batter) -> float:  # 감독이 보는 오늘의 타격 기대치 (좌우 상성 포함, 오차 포함)
            return b.bat_rating + 3 * platoon_edge(b, pitcher) + self._misjudge(team)

        seen = {b: rating(b) for b in cands}
        best = max(cands, key=seen.__getitem__)
        if seen[best] - rating(batter) < PINCH_GAP[team.tactic("pinch")]:
            return
        team.lineup[idx] = best
        self.lineage[self.batting_idx][idx].append((best, "대타"))
        self._cold.add(best)
        team.bench_today.remove(best)
        self.batting_lines[best] = BattingLine(games=1)
        self.pinch_hits += 1
        lines.append(f"  ↳ 대타({team.short}): {batter.name} → {best.name}")

    # ---------- 작전: 대주자·도루·번트 ----------

    def _lead(self) -> int:
        """공격 팀 기준 점수 차 (앞서면 양수)."""
        return self.stats[self.batting_idx].runs - self.stats[1 - self.batting_idx].runs

    def _maybe_pinch_run(self, lines: list[str]) -> None:
        """8회 이후 1점 차 이내 접전에서 느린 주자 대신 벤치의 빠른 선수를 낸다."""
        team = self.batting
        if self.inning < PINCH_RUN_INNING or not team.bench_today or not -1 <= self._lead() <= 0:
            return
        gap = PINCH_RUN_GAP[team.tactic("pinch")]
        for base in (2, 1, 0):  # 앞선 주자부터 한 명만
            runner = self.bases[base]
            if runner is None or runner not in team.lineup:
                continue
            idx = team.lineup.index(runner)
            any_position = team.slot_positions[idx] == "DH"
            cands = [b for b in team.bench_today if any_position or b.group == runner.group]
            if not cands:
                continue
            # 운영 능력이 낮으면 주력을 잘못 본다 (능력치 합계 단위 오차의 절반)
            seen = {b: b.speed + self._misjudge(team) / 2 for b in cands}
            fast = max(cands, key=seen.__getitem__)
            if seen[fast] - runner.speed < gap:
                continue
            team.lineup[idx] = fast
            self.lineage[self.batting_idx][idx].append((fast, "대주자"))
            team.bench_today.remove(fast)
            self.bases[base] = fast
            self._resp[fast] = self._resp.get(runner, self.fielding.pitcher)
            if runner in self._unearned:
                self._unearned.add(fast)
            self.batting_lines[fast] = BattingLine(games=1)
            self.pinch_runs += 1
            lines.append(f"  ↳ 대주자({team.short}): {runner.name} → {fast.name}")
            return

    def steal_chance(self, runner: Batter, to_third: bool) -> float:
        """이 주자가 지금 투수·포수를 상대로 다음 베이스를 훔칠 확률."""
        team = self.fielding
        p = STEAL_BASE + (runner.speed - runner.condition_penalty - 50) * STEAL_SPEED
        if "C" in team.slot_positions:
            i = team.slot_positions.index("C")
            catcher = team.lineup[i]
            arm = catcher.fielding - (0 if catcher.position == "C" else OUT_OF_POSITION)
            p -= (arm - 50) * STEAL_CATCHER
        if to_third:
            p -= STEAL_THIRD
        elif team.pitcher.throws == "L":
            p -= STEAL_LEFTY
        if team.pitcher.arm == "언더핸드":
            p += STEAL_UNDERHAND
        return max(STEAL_MIN, min(STEAL_MAX, p))

    def _situation(self) -> str:
        return f"[{self.inning_label()} {self.outs}사 {self.base_label()}]"

    def _out_between_pitches(self) -> None:
        """타석 밖에서 잡은 아웃 (도루 실패·견제사)."""
        self.outs += 1
        self.pitching_lines[self.fielding.pitcher].outs += 1

    def _maybe_steal(self, lines: list[str]) -> None:
        """타석 전에 공격 팀 감독이 도루를 지시한다.

        앞 베이스가 빈 주자 한 명이 뛰는 게 기본이고, 1·2루면 두 주자가 같이 뛰는 이중 도루,
        2사 3루 접전 후반에는 아주 가끔 홈 스틸을 한다.
        """
        r1, r2, r3 = self.bases
        if self._act == "steal":  # 지시한 도루: 앞 베이스가 빈 주자 한 명이 뛴다
            self._act = None
            target = self._steal_target()
            if target is not None:
                runner, base = target
                self._steal_attempt(lines, runner, base, False, self.steal_chance(runner, base == 1))
            return
        lead = self._lead()
        if (self.inning >= 7 and (lead >= 5 or lead <= -4)) or lead >= 7 or lead <= -6:
            return  # 승부가 기운 경기에서는 뛰지 않는다
        if r3 and self._maybe_steal_home(lines, r3, lead):
            return
        if r2 and not r3 and self.outs < 2:
            runner, base = r2, 1
        elif r1 and not r2:
            runner, base = r1, 0
        else:
            return
        team = self.batting
        to_third = base == 1
        need = PLAY_STYLES[team.tactic("play")].steal_need + (STEAL_THIRD_EXTRA if to_third else 0.0)
        p = self.steal_chance(runner, to_third)
        sd = math.hypot(STEAL_READ, MISREAD_STEAL * team.sloppiness)
        judged = p + self.rng.gauss(0, sd)
        if judged <= need or self.rng.random() >= min(STEAL_TRY_MAX, (judged - need) * STEAL_TRY):
            return
        double = bool(to_third and r1 and self.rng.random() < DOUBLE_STEAL_SHARE)
        self._steal_attempt(lines, runner, base, double, p)

    def _steal_target(self) -> tuple[Batter, int] | None:
        """지시로 뛸 주자와 그 주자의 베이스(0: 1루, 1: 2루). 2루 주자가 3루를, 아니면 1루 주자가 2루를."""
        r1, r2, r3 = self.bases
        if r2 and not r3:
            return r2, 1
        if r1 and not r2:
            return r1, 0
        return None

    def _steal_attempt(self, lines: list[str], runner: Batter, base: int, double: bool, p: float) -> None:
        """도루를 시도한다. double: 1·2루에서 두 주자가 같이 뛰는 이중 도루."""
        r1 = self.bases[0]
        to_third = base == 1
        bl = self.batting_lines[runner]
        target = "3루" if to_third else "2루"
        situation = self._situation()
        safe, note = self._close_call("steal", self.rng.random() < p)
        self.bases[base] = None
        if double:
            self.events["이중 도루"] += 1
            self.bases[0], self.bases[1] = None, r1  # 뒤 주자는 2루까지 간다 (앞 주자가 잡히면 도루로 치지 않는다)
            if safe:
                self.bases[2] = runner
                bl.sb += 1
                self.batting_lines[r1].sb += 1
                self._move_label = "이중 도루 성공"
                lines.append(f"{situation} {runner.name}·{r1.name}: 이중 도루 성공!{note}")
            else:
                bl.cs += 1
                self._out_between_pitches()
                self._move_label = "이중 도루 · 앞 주자 아웃"
                lines.append(f"{situation} {runner.name}·{r1.name}: 이중 도루, 앞 주자 {runner.name} 3루에서 아웃. "
                             f"{r1.name}은 2루로.{note}")
            return
        if safe:
            self.bases[base + 1] = runner
            bl.sb += 1
            self._move_label = f"{target} 도루 성공"
            lines.append(f"{situation} {runner.name}: {target} 도루 성공!{note}")
        else:
            bl.cs += 1
            self._out_between_pitches()
            self._move_label = f"{target} 도루 실패"
            lines.append(f"{situation} {runner.name}: {target} 도루 실패, 태그 아웃.{note}")

    def _maybe_steal_home(self, lines: list[str], runner: Batter, lead: int) -> bool:
        """2사 3루, 7회 이후 동점이거나 1점 지고 있을 때 빠른 3루 주자가 홈을 훔친다. 뛰었으면 True."""
        team = self.batting
        if (self.outs != 2 or self.inning < 7 or not -1 <= lead <= 0 or runner.speed < HOME_STEAL_SPEED
                or team.tactic("play") == "신중" or self.rng.random() >= HOME_STEAL_TRY):
            return False
        p = HOME_STEAL_BASE + (runner.speed - HOME_STEAL_SPEED) * 0.01
        if self.fielding.pitcher.throws == "L":
            p += HOME_STEAL_LEFTY
        situation = self._situation()
        safe, note = self._close_call("steal", self.rng.random() < p)
        self.events["홈 스틸"] += 1
        self.bases[2] = None
        bl = self.batting_lines[runner]
        if safe:
            self.events["홈 스틸 성공"] += 1
            bl.sb += 1
            st = self.stats[self.batting_idx]
            self._score(st, runner)
            a, h = self.score
            self._move_label = "홈 스틸 성공"
            lines.append(f"{situation} {runner.name}: 홈 스틸 성공! 1점 득점! "
                         f"({self.away.short} {a} : {h} {self.home.short}){note}")
        else:
            bl.cs += 1
            self._out_between_pitches()
            self._move_label = "홈 스틸 실패"
            lines.append(f"{situation} {runner.name}: 홈 스틸 시도, 홈에서 태그 아웃.{note}")
        return True

    def _maybe_pickoff(self, lines: list[str]) -> None:
        """투수의 견제구에 주자가 잡힌다. 1루 주자(좌완이면 더 자주)와 2루 주자."""
        r1, r2, r3 = self.bases
        if r1 and not r2:
            runner, base = r1, 0
            rate = PICKOFF_FIRST * (PICKOFF_LEFTY if self.fielding.pitcher.throws == "L" else 1.0)
        elif r2 and not r3:
            runner, base, rate = r2, 1, PICKOFF_SECOND
        else:
            return
        if self.rng.random() >= rate:
            return
        situation = self._situation()
        safe, note = self._close_call("pickoff", False)
        if safe:  # 오심으로 살았다
            if note:
                lines.append(f"{situation} 견제구! {runner.name} 귀루.{note}")
            return
        self.events["견제사"] += 1
        self.bases[base] = None
        self._out_between_pitches()
        self._move_label = "견제사"
        lines.append(f"{situation} 견제구! {runner.name} {base + 1}루에서 견제사.{note}")

    def _catcher_skill(self) -> float:
        team = self.fielding
        if "C" not in team.slot_positions:
            return 50.0
        c = team.lineup[team.slot_positions.index("C")]
        return c.fielding - (0 if c.position == "C" else OUT_OF_POSITION)

    def _maybe_loose_ball(self, lines: list[str]) -> None:
        """주자가 있을 때 폭투·포일·보크로 모든 주자가 한 베이스씩 간다."""
        if not any(self.bases):
            return
        p = self.fielding.pitcher
        control = p.control - self._fatigue_penalty(p)
        wp = WILD_PITCH * math.exp((50 - control) * WILD_PITCH_CONTROL)
        pb = PASSED_BALL * math.exp((50 - self._catcher_skill()) * PASSED_BALL_SKILL)
        roll = self.rng.random()
        if roll < wp:
            kind = "폭투"
        elif roll < wp + pb:
            kind = "포일"
        elif roll < wp + pb + BALK:
            kind = "보크"
        else:
            return
        self.events[kind] += 1
        situation = self._situation()
        st = self.stats[self.batting_idx]
        r1, r2, r3 = self.bases
        self._move_label = f"{kind} · 주자 진루"
        text = f"{situation} {kind}! 주자 한 베이스씩 진루."
        if r3:
            self._score(st, r3, earned=kind != "포일")
            a, h = self.score
            text += f" 3루 주자 {r3.name} 득점! ({self.away.short} {a} : {h} {self.home.short})"
        self.bases = [None, r1, r2]
        lines.append(text)

    def _close_call(self, kind: str, safe: bool) -> tuple[bool, str]:
        """접전 판정과 비디오 판독. safe는 실제 결과(공격 팀이 살았는지).

        접전이면 심판이 MISCALL 비율로 틀리고, 손해를 본 팀이 남은 요청이 있으면 판독을 요청한다.
        최종 판정과 중계에 붙일 말을 돌려준다.
        """
        if self.rng.random() >= CLOSE_PLAY[kind]:
            return safe, ""
        return self._umpire(safe)

    def _umpire(self, safe: bool) -> tuple[bool, str]:
        call = safe if self.rng.random() >= MISCALL else not safe
        hurt = 1 - self.batting_idx if call else self.batting_idx  # 세이프 판정이면 수비 팀이 손해
        team = (self.away, self.home)[hurt]
        aw = team.awareness
        want = CHALLENGE_WRONG + 0.25 * aw if call != safe else CHALLENGE_RIGHT - 0.25 * aw
        if not self.challenges[hurt] or self.rng.random() >= want:
            if call != safe:
                self.events["오심"] += 1
            return call, ""
        self.challenges[hurt] -= 1
        self.events["판독"] += 1
        if call != safe:
            self.events["번복"] += 1
            return safe, f" ({team.short} 비디오 판독 요청 — {'세이프로' if safe else '아웃으로'} 번복!)"
        return call, f" ({team.short} 비디오 판독 요청 — 원심 유지)"

    def _shift_on(self, batter: Batter, pitcher: Pitcher) -> bool:
        """당겨 치는 좌타석 거포에게 수비 팀이 내야 시프트를 거는지. 2·3루에 주자가 있으면 걸지 않는다.
        운영 방침(`Team.policy["shift"]`)이 있으면 감독 판단 대신 그대로 (항상: 이런 타자에게는 늘, 안 함: 걸지 않는다)."""
        if self.bases[1] or self.bases[2] or batter.side_against(pitcher.throws) != "L":
            return False
        if batter.power < SHIFT_MIN_POWER or batter.power - batter.contact < SHIFT_PULL:
            return False
        mode = self.fielding.policy.get("shift")  # 운영 방침: 항상 / 안 함 (없으면 감독 판단)
        if mode is not None:
            return mode == "항상"
        return self.rng.random() < SHIFT_USE + 0.5 * self.fielding.awareness

    def _can_infield_in(self) -> bool:
        """전진 수비: 2사 전 3루에 주자가 있을 때."""
        return self.outs < 2 and self.bases[2] is not None

    def _wants_infield_in(self, ordered: bool) -> bool:
        """수비 팀이 이번 타석에 전진 수비를 하는지. 지시(ordered)나 운영 방침(`Team.policy["infield"]`: 항상 / 안 함)이
        있으면 그대로, 없으면 감독이 7회 이후 3루 주자가 동점·역전 점수일 때 운영 감각만큼 건다."""
        if not self._can_infield_in():
            return False
        if ordered:
            return True
        mode = self.fielding.policy.get("infield")
        if mode is not None:
            return mode == "항상"
        fi = 0 if self.fielding is self.away else 1
        lead = self.stats[fi].runs - self.stats[1 - fi].runs
        if self.inning < 7 or not 0 <= lead <= 1:
            return False
        return self.rng.random() < INFIELD_IN_USE + 0.5 * self.fielding.awareness

    def _wants_walk(self) -> bool:
        """감독이 다음 타자를 고의4구로 거르는지: 1루가 비고 득점권에 주자가 있을 때, 7회 이후 1점 차 안에서 강타자 뒤에
        약한 타자가 있으면 운영 감각만큼. 운영 방침(`Team.policy["walk"]`)이 "안 함"이면 거르지 않는다."""
        if self.bases[0] or not (self.bases[1] or self.bases[2]) or self.inning < 7:
            return False
        team = self.fielding
        if team.policy.get("walk") == "안 함":
            return False
        fi = 0 if team is self.away else 1
        if abs(self.stats[fi].runs - self.stats[1 - fi].runs) > 1:
            return False
        lineup, i = self.batting.lineup, self.batting.order_idx
        batter, after = lineup[i], lineup[(i + 1) % len(lineup)]
        if batter.overall < IBB_MIN or batter.overall - after.overall < IBB_GAP:
            return False
        return self.rng.random() < IBB_USE + 0.5 * team.awareness

    def _first_base_call(self, outcome: Outcome) -> Outcome:
        """1루 접전: 땅볼 아웃·내야 안타를 심판이 반대로 볼 수 있다. 병살 상황이 아닐 때만."""
        if outcome not in (Outcome.GROUND_OUT, Outcome.SINGLE) or (self.bases[0] and self.outs < 2):
            return outcome
        hit = outcome == Outcome.SINGLE
        if self.rng.random() >= CLOSE_PLAY["first_hit" if hit else "first_out"]:
            return outcome
        self._sure_call = True
        safe, note = self._umpire(hit)
        if note:
            self._notes.append("1루 접전" + note)
        self._infield_hit = safe
        return Outcome.SINGLE if safe else Outcome.GROUND_OUT

    def _outfield_arm(self, pos: str | None = None) -> float:
        """공을 받은 외야수의 수비력 (pos가 없으면 외야수 중 한 명)."""
        team = self.fielding
        slots = [(b, p) for b, p in zip(team.lineup, team.slot_positions) if p in ("LF", "CF", "RF")]
        if pos is not None:
            slots = [s for s in slots if s[1] == pos] or slots
        if not slots:
            return 50.0
        b, p = self.rng.choice(slots)
        return b.fielding - (0 if b.position == p else OUT_OF_POSITION)

    def _send(self, runner: Batter, p_safe: float, kind: str, arm: float, target: str) -> str:
        """한 베이스 더 가는 주자: 'safe' / 'out'(주루사) / 'hold'(멈춤)."""
        p_out = RUN_OUT[kind] * math.exp((50 - runner.speed) * RUN_OUT_SPEED + (arm - 50) * RUN_OUT_ARM)
        roll = self.rng.random()
        if roll >= p_safe + p_out:
            return "hold"
        safe, note = self._close_call("run", roll < p_safe)
        if safe:
            if note:
                self._notes.append(f"{runner.name} {target} 접전{note}")
            return "safe"
        self.outs += 1
        self.events["주루사"] += 1
        self._play.label += " · 주루사"
        if self.record_plays:
            self._play.out_at.append((runner, 4 if target == "홈" else 3))
        self._notes.append(f"{runner.name} {target}까지 뛰다 아웃!{note}")
        return "out"

    def _wants_bunt(self, batter: Batter) -> bool:
        """무사 1루·2루·1,2루에서 희생번트를 댈지. 접전 후반이나 약한 타자일 때."""
        if self.outs or self.bases[2] or not (self.bases[0] or self.bases[1]):
            return False
        team = self.batting
        bat = (batter.contact + batter.power + batter.eye) / 3
        avg = sum(b.contact + b.power + b.eye for b in team.lineup) / (3 * len(team.lineup))
        if bat >= avg + BUNT_MAX_BAT:
            return False
        style = PLAY_STYLES[team.tactic("play")]
        lead = self._lead()
        late = self.inning >= style.bunt_inning and -1 <= lead <= style.bunt_lead
        weak = bat < avg - style.bunt_weak and abs(lead) <= 2
        return (late or weak) and self.rng.random() < BUNT_RATE

    def _bunt(self, batter: Batter, st: TeamStats, bl: BattingLine, pl: PitchingLine) -> str:
        """번트 결과: 희생번트 성공 / 번트 안타 / 선행 주자 아웃 / 번트 실패."""
        rng = self.rng
        self.bunts += 1
        n = rng.randint(1, 4)
        pl.pitches += n
        self._play.pitches = n
        self._play.kind = "bunt"
        if self.record_plays:
            self._play.pos = self.view_rng.choice(("1B", "3B", "C"))
        st.plate_appearances += 1
        bl.pa += 1
        r1, r2, _ = self.bases
        p_hit = BUNT_HIT + max(0, batter.speed - 50) * BUNT_HIT_SPEED
        p_sac = min(0.85, BUNT_SAC + (batter.contact - 50) * BUNT_CONTACT)
        roll = rng.random()
        if roll < p_hit:
            st.at_bats += 1
            st.hits += 1
            bl.ab += 1
            bl.h += 1
            pl.h += 1
            self.bases = [batter, r1, r2]
            self._play.label = "번트 안타"
            return "기습 번트 안타! 주자 모두 진루."
        if roll < p_hit + p_sac:
            bl.sh += 1
            self.outs += 1
            self.bases = [None, r1, r2]
            self._play.label = "희생번트"
            return "희생번트 성공. 주자 한 베이스씩 진루."
        st.at_bats += 1
        bl.ab += 1
        self.outs += 1
        if roll < p_hit + p_sac + BUNT_LEAD_OUT:
            # 선행 주자가 다음 베이스에서 아웃, 뒤 주자와 타자는 진루
            if r2:
                self.bases = [batter, r1, None]
            else:
                self.bases = [batter, None, None]
            self._play.label = "선행 주자 아웃"
            return "번트가 강했습니다. 선행 주자 아웃, 타자는 1루."
        self._play.label = "번트 실패"
        return "번트 실패, 뜬공으로 물러납니다."

    def _bat_vs_team(self, batter: Batter) -> tuple[float, float]:
        """(이 타자의 타격 능력치 평균, 그날 팀 주전 평균)."""
        team = self.batting
        bat = (batter.contact + batter.power + batter.eye) / 3
        avg = sum(b.contact + b.power + b.eye for b in team.lineup) / (3 * len(team.lineup))
        return bat, avg

    def _wants_squeeze(self, batter: Batter) -> bool:
        """7회 이후 1점 차 이내, 2사 전 3루 주자가 있을 때 팀 평균보다 약한 타자에게 스퀴즈를 시킨다."""
        r3 = self.bases[2]
        if r3 is None or self.outs >= 2 or self.inning < SQUEEZE_INNING or not -1 <= self._lead() <= 1:
            return False
        if r3.speed < SQUEEZE_MIN_SPEED:
            return False
        bat, avg = self._bat_vs_team(batter)
        if bat >= avg:
            return False
        return self.rng.random() < SQUEEZE_RATE[self.batting.tactic("play")]

    def _squeeze(self, batter: Batter, st: TeamStats, bl: BattingLine, pl: PitchingLine) -> str:
        """스퀴즈 번트: 성공(3루 주자 득점, 타자 아웃) / 번트 안타 / 실패(3루 주자 홈에서 아웃, 타자 1루)."""
        rng = self.rng
        self.events["스퀴즈"] += 1
        n = rng.randint(1, 3)
        pl.pitches += n
        self._play.pitches = n
        self._play.kind = "bunt"
        if self.record_plays:
            self._play.pos = self.view_rng.choice(("1B", "3B", "C"))
        st.plate_appearances += 1
        bl.pa += 1
        r1, r2, r3 = self.bases
        p_hit = SQUEEZE_HIT + max(0, batter.speed - 50) * 0.002
        p_sac = min(0.8, SQUEEZE_SUCCESS + (batter.contact - 50) * 0.005)
        roll = rng.random()
        if roll < p_hit:
            st.at_bats += 1
            st.hits += 1
            bl.ab += 1
            bl.h += 1
            pl.h += 1
            self._score(st, r3)
            self.bases = [batter, r1, r2]
            self._play.label = "스퀴즈 번트 안타"
            return "스퀴즈! 번트 안타까지, 주자 모두 삽니다."
        if roll < p_hit + p_sac:
            self.events["스퀴즈 성공"] += 1
            bl.sh += 1
            self._score(st, r3)
            self.outs += 1
            self.bases = [None, r1, r2]
            self._play.label = "스퀴즈 성공"
            return "스퀴즈 성공! 3루 주자가 홈을 밟습니다."
        st.at_bats += 1
        bl.ab += 1
        self.outs += 1
        self.bases = [batter, r1, r2]
        self._play.label = "스퀴즈 실패"
        return f"스퀴즈 실패, 3루 주자 {r3.name} 홈에서 아웃. 타자는 1루."

    def _wants_hit_run(self, batter: Batter) -> bool:
        """1루 주자(2루가 빔), 2사 전, 컨택이 좋은 타자일 때 히트 앤드 런을 건다."""
        r1, r2, _ = self.bases
        if not r1 or r2 or self.outs >= 2 or r1.speed < HIT_RUN_MIN_SPEED:
            return False
        if batter.contact < HIT_RUN_CONTACT or batter.contact < batter.power:
            return False
        lead = self._lead()
        if (self.inning >= 7 and (lead >= 5 or lead <= -4)) or lead >= 7 or lead <= -6:
            return False
        return self.rng.random() < HIT_RUN_RATE[self.batting.tactic("play")]

    def _hit_run_steal(self) -> None:
        """히트 앤드 런에 타자가 삼진: 뛰던 1루 주자는 도루와 같다."""
        runner = self.bases[0]
        safe, note = self._close_call("steal", self.rng.random() < self.steal_chance(runner, False))
        bl = self.batting_lines[runner]
        self.bases[0] = None
        if safe:
            self.bases[1] = runner
            bl.sb += 1
            self._notes.append(f"뛰던 {runner.name} 2루 도루 성공.{note}")
        else:
            bl.cs += 1
            self.outs += 1
            self._play.label += " · 더블 아웃"
            self._notes.append(f"뛰던 {runner.name}도 2루에서 아웃, 삼진 더블 아웃!{note}")

    def _skill_at(self, b: Batter, pos: str) -> float:
        return b.fielding - (0 if b.position == pos else OUT_OF_POSITION)

    def _maybe_defensive_sub(self) -> None:
        """8회 이후 1~3점 앞선 팀이 수비에 들어갈 때, 수비가 약한 선수를 벤치의 수비 좋은 선수로 바꾼다."""
        team = self.fielding
        fi = 1 - self.batting_idx
        lead = self.stats[fi].runs - self.stats[self.batting_idx].runs
        if self.inning < DEF_SUB_INNING or not 1 <= lead <= DEF_SUB_MAX_LEAD:
            return
        gap = DEF_SUB_GAP[team.tactic("pinch")]
        for _ in range(DEF_SUB_MAX):
            best = None
            for idx, (b, pos) in enumerate(zip(team.lineup, team.slot_positions)):
                if pos == "DH":
                    continue
                weight = DEF_SUB_KEY if pos in ("C", "2B", "SS", "CF") else 1.0
                cur = self._skill_at(b, pos)
                for x in team.bench_today:
                    if x.group != b.group:
                        continue
                    # 운영 능력이 낮으면 수비력을 잘못 본다 (대주자와 같은 크기)
                    gain = (self._skill_at(x, pos) - cur + self._misjudge(team) / 2) * weight
                    if gain >= gap and (best is None or gain > best[0]):
                        best = (gain, idx, x, pos)
            if best is None:
                return
            _, idx, x, pos = best
            old = team.lineup[idx]
            team.lineup[idx] = x
            team.bench_today.remove(x)
            self.batting_lines[x] = BattingLine(games=1)
            self.lineage[fi][idx].append((x, pos))
            self.events["대수비"] += 1
            self._pending.append(f"  ↳ 대수비({team.short}): {old.name} → {x.name} ({POSITION_NAMES.get(pos, pos)})")

    def _pick_reliever(self, team: Team, lead: int, save_situation: bool, want_closer: bool) -> Pitcher | None:
        used = self.pitchers_used[0 if team is self.away else 1]
        avail = [p for p in team.bullpen if p not in used and p.rested]
        if not avail:
            return None
        closers = [p for p in avail if p.role == "CL"]
        if want_closer:
            return closers[0] if closers else None
        if save_situation and closers:
            return closers[0]
        others = [p for p in avail if p.role != "CL"] or avail  # 마무리는 아껴 둔다
        if team.reliever_key is None:
            # 1군: 승리조는 1~WIN_GROUP_MAX_LEAD점 앞서거나 7회 이후 동점일 때, 그 외에는 추격조.
            # 해당 조에 쉰 투수가 없으면 다른 조에서 빌려 쓴다
            winning = 1 <= lead <= WIN_GROUP_MAX_LEAD or (lead == 0 and self.inning >= 7)
            win = team.win_group
            others = [p for p in others if (p in win) == winning] or others
        if self.inning >= 7 and abs(lead) <= 2:
            # 접전 후반: 지금 컨디션 기준으로 가장 좋은 투수
            # (운영 능력이 높으면 다음 타자들과의 좌우 상성까지 보고, 낮으면 평가에 오차가 섞인다)
            def judged(p: Pitcher) -> float:
                return (p.stuff + p.control - 2 * p.condition_penalty
                        + team.awareness * self._matchup(p) + self._misjudge(team))

            return max(others, key=judged)
        if team.reliever_key:  # 팀이 따로 정한 기용 순서 (2군)
            return max(others, key=team.reliever_key)
        # 그 외: 시즌 체력이 가장 많이 남은 투수부터 써서 부담을 나눈다
        return max(others, key=lambda p: (round(p.energy), -(p.stuff + p.control)))

    # ---------- 타석 결과 처리 ----------

    def _speed_bonus(self, runner: Batter, scale: float) -> float:
        return (runner.speed - 50) / scale

    def _force_advance(self, batter: Batter, st: TeamStats) -> None:
        """볼넷·사구·낫아웃처럼 밀어내기 진루."""
        r1, r2, r3 = self.bases
        if r1:
            if r2:
                if r3:
                    self._score(st, r3)
                self.bases[2] = r2
            self.bases[1] = r1
        self.bases[0] = batter

    def _intentional_walk(self, batter: Batter, st: TeamStats, bl: BattingLine) -> str:
        """고의4구 (지시·감독 판단): 공을 던지지 않고 타자를 1루로 보낸다. 볼넷으로 기록하고 난수는 쓰지 않는다."""
        pl = self.pitching_lines[self.fielding.pitcher]
        self._play.kind, self._play.label = "walk", "고의4구"
        self._play.pitches = 0
        st.plate_appearances += 1
        bl.pa += 1
        bl.bb += 1
        pl.bb += 1
        st.walks += 1
        self.events["고의4구"] += 1
        self._force_advance(batter, st)
        return "고의4구로 1루에 내보냅니다."

    def _apply(self, outcome: Outcome, batter: Batter, st: TeamStats) -> str:
        rng = self.rng
        r1, r2, r3 = self.bases
        comment = rng.choice(COMMENT[outcome])
        play = self._play
        play.kind, play.label = PLAY_KIND[outcome]

        if outcome == Outcome.STRIKEOUT:
            play.looking = comment.startswith("루킹")
            st.strikeouts += 1
            can_run = self.bases[0] is None or self.outs == 2
            if can_run and rng.random() < DROPPED_THIRD_STRIKE_RATE:
                self.stats[1 - self.batting_idx].dropped += 1
                self._no_rbi = True
                self._lost_outs += 1
                self._unearned.add(batter)
                self._force_advance(batter, st)
                play.kind, play.label = "dropped_third", "낫아웃"
                return "삼진! 그런데 포수가 공을 놓쳤습니다 — 낫아웃, 1루 세이프!"
            self.outs += 1
            if self._hit_run and self.outs < 3 and self.bases[0] and not self.bases[1]:
                self._hit_run_steal()
            return comment

        if outcome in (Outcome.WALK, Outcome.HIT_BY_PITCH):
            st.walks += 1
            self._force_advance(batter, st)
            return comment

        if outcome == Outcome.HOME_RUN:
            st.home_runs += 1
            for r in (r1, r2, r3, batter):
                if r:
                    self._score(st, r, home_run=True)
            self.bases = [None, None, None]
            return comment

        if outcome == Outcome.TRIPLE:
            for r in (r3, r2, r1):
                if r:
                    self._score(st, r)
            self.bases = [None, None, batter]
            return comment

        if outcome == Outcome.DOUBLE:
            new: list[Batter | None] = [None, batter, None]
            for r in (r3, r2):
                if r:
                    self._score(st, r)
            if r1 and self._is_walk_off():
                new[2] = r1  # 끝내기. 1루 주자는 3루까지 가 있다 (화면 연출용)
            elif r1:
                bonus = HIT_RUN_HOME if self._hit_run else 0.0
                res = self._send(r1, 0.35 + bonus + self._speed_bonus(r1, 200), "double_home", self._outfield_arm(), "홈")
                if res == "safe":
                    self._score(st, r1)
                elif res == "hold":
                    new[2] = r1
            self.bases = new
            return comment

        if outcome == Outcome.SINGLE:
            if self._infield_hit:
                comment = play.label = "내야 안타"
                comment += "!"
            new = [batter, None, None]
            if r3:
                self._score(st, r3)
            if self._is_walk_off():  # 남은 주자는 한 베이스씩만 간다 (화면 연출용)
                self.bases = [batter, r1, r2]
                return comment
            arm = self._outfield_arm() if r1 or r2 else 50.0
            if r2:
                res = self._send(r2, 0.55 + self._speed_bonus(r2, 200), "single_home", arm, "홈")
                if res == "safe":
                    self._score(st, r2)
                elif res == "hold":
                    new[2] = r2
            if r1 and self.outs >= 3:
                new[1] = r1  # 홈 승부로 이닝이 끝났다. 1루 주자는 2루까지 가 있다 (화면 연출용)
            elif r1:
                res = "hold"
                if new[2] is None:
                    bonus = HIT_RUN_THIRD if self._hit_run else 0.0
                    res = self._send(r1, 0.25 + bonus + self._speed_bonus(r1, 300), "single_third", arm, "3루")
                if res == "safe":
                    new[2] = r1
                elif res == "hold":
                    new[1] = r1
            self.bases = new
            return comment

        if outcome in (Outcome.GROUND_OUT, Outcome.FLY_OUT):
            fielder, pos = self._error_on(outcome)
            if fielder:
                self.stats[1 - self.batting_idx].errors += 1
                self.batting_lines[fielder].e += 1
                self._no_rbi = True
                self._lost_outs += 1
                self._unearned.add(batter)
                self._force_advance(batter, st)  # 밀려나는 주자만 진루
                kind = "땅볼" if outcome == Outcome.GROUND_OUT else "뜬공"
                play.kind, play.label = "error", f"{POSITION_NAMES.get(pos, '야수')} 실책 ({kind})"
                return f"{POSITION_NAMES.get(pos, '야수')} {fielder.name}의 실책! {kind}을 놓쳐 타자 주자 세이프."

        if outcome == Outcome.GROUND_OUT:
            if r1 and self.outs < 2 and not self._hit_run and rng.random() < 0.45:  # 히트 앤드 런이면 주자가 먼저 뛰어 병살이 없다
                self.outs += 2
                self.bases[0] = None
                self._no_rbi = True
                if self.outs < 3:
                    self._advance_unforced(st)
                play.kind, play.label = "double_play", "병살타"
                return "병살타! 더블 플레이로 투 아웃."
            self.outs += 1
            if self.outs < 3:
                self._advance_on_ground_out(st)
            play.label = f"{POSITION_NAMES.get(play.pos, "야수")} 땅볼 아웃"
            return play.label + "."  # 타구를 처리한 수비수에 맞춘 문장

        if outcome == Outcome.FLY_OUT:
            play.label = f"{POSITION_NAMES.get(play.pos, "야수")} 플라이 아웃"
            if play.pos in FOUL_FLY_SPOTS and self.view_rng.random() < FOUL_FLY_SHARE * self.park.foul:
                play.label = f"{POSITION_NAMES[play.pos]} 파울 플라이 아웃"  # 연출용 난수: 경기 결과는 그대로
            comment = play.label + "."
            self.outs += 1
            if self._hit_run and self.outs < 3 and self.bases[0] and rng.random() < HIT_RUN_DOUBLED:
                runner = self.bases[0]
                self.bases[0] = None
                self.outs += 1
                play.label += " · 더블 아웃"
                if self.record_plays:
                    play.out_at.append((runner, 1))  # 1루로 돌아오다 아웃
                return comment + f" 뛰던 1루 주자 {runner.name} 귀루하지 못해 더블 아웃!"
            deep = play.pos in OUTFIELD  # 내야 뜬공에는 주자가 태그업하지 않는다
            if self.outs < 3 and r3 and deep:
                arm = self._outfield_arm(play.pos)
                res = self._send(r3, 0.55 + self._speed_bonus(r3, 200), "tag_up", arm, "홈")
                if res != "hold":
                    self.bases[2] = None
                if res == "safe":
                    self._score(st, r3)
                    comment += " 3루 주자 태그업, 희생플라이!"
                    play.label = f"{POSITION_NAMES.get(play.pos, "야수")} 희생플라이"
                elif res == "out":
                    self._no_rbi = True
            if self.outs < 3 and deep and self.bases[1] and not self.bases[2] and rng.random() < 0.25:
                self.bases[2], self.bases[1] = self.bases[1], None
            return comment

        raise ValueError(outcome)

    def _range_note(self, b: Batter, pos: str, plays: tuple[int, int], runs: float) -> None:
        line = self.range_lines.setdefault(b, [0, 0, 0.0])
        line[0] += plays[0]
        line[1] += plays[1]
        line[2] += runs
        self.range_by_pos[pos] = self.range_by_pos.get(pos, 0.0) + runs

    def _range_play(self, outcome: Outcome) -> tuple[Outcome, str]:
        """수비 범위: 안타 타구는 그쪽 수비수의 범위가 넓으면 잡히고, 아웃 타구는 범위가 좁으면 빠진다."""
        kind = {Outcome.SINGLE: "single", Outcome.DOUBLE: "double", Outcome.TRIPLE: "triple"}.get(outcome)
        if kind is None and outcome not in (Outcome.GROUND_OUT, Outcome.FLY_OUT):
            return outcome, ""
        if kind is not None:
            chances = RANGE_HIT_CHANCES[kind]
        else:
            chances = {k: v for k, v in (GROUND_CHANCES if outcome == Outcome.GROUND_OUT else FLY_CHANCES).items()
                       if outcome == Outcome.FLY_OUT or k not in OUTFIELD}  # 외야 땅볼 몫은 실책 비중이라 뺀다
        team = self.fielding
        slots = [(b, pos) for b, pos in zip(team.lineup, team.slot_positions) if pos in chances]
        if not slots:
            return outcome, ""
        fielder, pos = self.rng.choices(slots, weights=[chances[p] for _, p in slots], k=1)[0]
        base = team.range_base.get(pos, RANGE_BASE.get(pos, 50))
        gap = (range_skill(fielder, pos) - base) / 10
        name = POSITION_NAMES.get(pos, "야수")
        if kind is not None and gap > 0 and self.rng.random() < RANGE_SAVE * gap:
            self._range_note(fielder, pos, (1, 0), RANGE_RUNS[kind])
            self._range_catch = (fielder, pos)
            self.events["호수비"] += 1
            infield = pos not in OUTFIELD and kind == "single"
            return (Outcome.GROUND_OUT if infield else Outcome.FLY_OUT), f"{name} {fielder.name}의 호수비! "
        if kind is None and gap < 0 and self.rng.random() < RANGE_MISS * -gap:
            self._range_note(fielder, pos, (0, 1), -RANGE_RUNS["out"])
            self.events["놓친 타구"] += 1
            return Outcome.SINGLE, f"{name} {fielder.name}이(가) 따라가지 못합니다! "
        return outcome, ""

    def _error_on(self, outcome: Outcome) -> tuple[Batter | None, str]:
        """이 타구를 처리할 수비수를 정하고, 실책이면 그 선수와 수비 위치를 돌려준다."""
        team = self.fielding
        if self._range_catch is not None:  # 호수비로 잡은 타구는 그 수비수가 처리하고 실책이 없다
            self._play.pos = self._range_catch[1]
            return None, ""
        chances = GROUND_CHANCES if outcome == Outcome.GROUND_OUT else FLY_CHANCES
        slots = [(b, pos) for b, pos in zip(team.lineup, team.slot_positions) if pos in chances]
        if not slots:
            return None, ""
        fielder, pos = self.rng.choices(slots, weights=[chances[pos] for _, pos in slots], k=1)[0]
        self._play.pos = pos  # 타구가 간 곳 (중계 문장과 화면 연출용)
        if not self._sure_call:  # 1루 접전으로 판정이 끝난 타구는 실책이 없다
            rate = GROUND_ERROR_RATE if outcome == Outcome.GROUND_OUT else FLY_ERROR_RATE
            skill = fielder.fielding - (0 if fielder.position == pos else OUT_OF_POSITION)
            if self.rng.random() < rate * math.exp((50 - skill) * FIELDING_SENSITIVITY):
                self.errors_by_pos[pos] = self.errors_by_pos.get(pos, 0) + 1
                return fielder, pos
        if outcome == Outcome.GROUND_OUT and pos in OUTFIELD:
            # 외야수 몫은 내야를 빠져나간 땅볼을 더듬는 실책 비중이다. 아웃이면 내야수가 처리한 것으로 적는다.
            # 연출용 난수로 골라 경기 결과는 그대로다
            infield = [(b, p) for b, p in slots if p not in OUTFIELD]
            if infield:
                self._play.pos = self.view_rng.choices(infield, weights=[chances[p] for _, p in infield], k=1)[0][1]
        return None, ""

    def _advance_unforced(self, st: TeamStats) -> None:
        """병살 뒤 남은 주자: 3루 주자 득점, 2루 주자 3루로."""
        _, r2, r3 = self.bases
        if r3:
            self._score(st, r3)
            self.bases[2] = None
        if r2 and not self.bases[2]:
            self.bases[2], self.bases[1] = r2, None

    def _advance_on_ground_out(self, st: TeamStats) -> None:
        """타자 아웃 후 주자 진루. 밀려나는 주자는 반드시 진루."""
        r1, r2, r3 = self.bases
        new: list[Batter | None] = [None, None, None]
        if r3:
            if (r1 and r2) or self.rng.random() < (INFIELD_IN_SCORE if self._infield_in else 0.5):
                self._score(st, r3)
            else:
                new[2] = r3
        if r2:
            if new[2] is None and (r1 or self.rng.random() < 0.6):
                new[2] = r2
            else:
                new[1] = r2
        if r1:
            new[1] = r1
        self.bases = new

    # ---------- 이닝·경기 흐름 ----------

    def _start_half(self) -> None:
        self.outs = 0
        self._lost_outs = 0
        self.bases = [None, None, None]
        self._inning_start = True
        self.stats[self.batting_idx].line.append(0)
        a, h = self.score
        self._pending.append(
            f"── {self.inning_label()} {self.batting.name} 공격 "
            f"({self.away.short} {a} : {h} {self.home.short}) ──"
        )
        if self.exhibition:
            self._exhibition_subs()
        else:
            self._maybe_defensive_sub()
        self._mark_fielded_subs()

    def _exhibition_subs(self) -> None:
        """올스타전: 중반부터 수비에 나갈 때, 아직 안 나온 벤치 선수를 같은 포지션(없으면 같은 그룹) 자리에 모두 내보낸다."""
        team = self.fielding
        if self.inning < EXHIBITION_SUB_INNING or not team.bench_today:
            return
        fi = 1 - self.batting_idx
        for idx, pos in enumerate(team.slot_positions):
            old = team.lineup[idx]
            if len(self.lineage[fi][idx]) > 1:  # 이미 바뀐 자리
                continue
            cands = ([x for x in team.bench_today if x.position == pos]
                     or [x for x in team.bench_today if pos == "DH" or x.group == old.group])
            if not cands:
                continue
            x = cands[0]
            team.lineup[idx] = x
            team.bench_today.remove(x)
            self.batting_lines[x] = BattingLine(games=1)
            self.lineage[fi][idx].append((x, pos))
            self._pending.append(f"  ↳ 선수 교체({team.short}): {old.name} → {x.name} ({POSITION_NAMES.get(pos, '지명타자')})")

    def _mark_fielded_subs(self) -> None:
        """대타·대주자로 나온 선수가 그대로 수비에 나가면 기록표 역할에 그 수비 위치를 붙인다 ('대타 LF')."""
        fi = 1 - self.batting_idx
        for idx, (b, pos) in enumerate(zip(self.fielding.lineup, self.fielding.slot_positions)):
            chain = self.lineage[fi][idx]
            x, role = chain[-1]
            if pos != "DH" and x is b and role in ("대타", "대주자"):
                chain[-1] = (x, f"{role} {pos}")

    def _is_walk_off(self) -> bool:
        a, h = self.score
        return not self.top and self.inning >= REGULATION_INNINGS and h > a

    def _end_half(self) -> None:
        a, h = self.score
        if self.top:
            if self.inning >= REGULATION_INNINGS and h > a:
                self._finish()
                return
        else:
            if self.inning >= REGULATION_INNINGS and a != h:
                self._finish()
                return
            if self.inning >= self.max_innings:
                self._finish()
                return
        if self.rain_after is not None and self.halves_done >= self.rain_after:
            self._call_for_rain()
            return
        if self.top:
            self.top = False
        else:
            self.top = True
            self.inning += 1
        self._start_half()

    @property
    def halves_done(self) -> int:
        """마친 반 이닝 수 (지금 반 이닝을 막 마친 시점에서 부른다)."""
        return (self.inning - 1) * 2 + (1 if self.top else 2)

    def _call_for_rain(self) -> None:
        """비로 경기를 멈춘다. 5회를 마쳤으면 그 점수로 끝나는 강우 콜드, 아니면 서스펜디드(또는 노게임)."""
        a, h = self.score
        done = self.halves_done
        official = done >= RAIN_OFFICIAL_HALVES or (done == RAIN_OFFICIAL_HALVES - 1 and h > a)
        self._pending.append(f"  ☂ 빗줄기가 굵어져 경기가 중단됩니다 ({self.inning_label()} 종료)")
        if not official and SUSPEND_UNOFFICIAL:
            self._suspend()
            return
        self.called = "강우 콜드" if official else "노게임"
        self.no_game = not official
        self._finish()

    def _suspend(self) -> None:
        """서스펜디드: 승패를 정하지 않고 멈춘다. 오늘 던진 공은 피로로 넘기고, 팀 상태는 이어서 치를 때 되돌린다."""
        self.is_over = True
        self.suspended = True
        self.called = "서스펜디드"
        self.suspended_at.append(self.inning_label())
        self._charge_pitchers()
        self._snapshot = {t: (list(t.lineup), list(t.bench_today), t.pitcher, t.order_idx) for t in (self.away, self.home)}
        a, h = self.score
        self.result_text = f"서스펜디드 {a}:{h} ({self.inning_label()} 종료 후 중단)"
        self._pending.append(f"■ 경기 중단 — {self.result_text}")

    def resume(self, rain_after: int | None = None, doubleheader: bool = False) -> None:
        """서스펜디드 경기를 멈춘 자리(다음 반 이닝)부터 이어서 치를 준비를 한다. 그 뒤 play_next / play_all.
        rain_after: 이어서 치르는 날 비가 다시 오면, 처음부터 센 반 이닝 수. doubleheader: 같은 날 둘째 경기."""
        assert self.suspended
        self.doubleheader = doubleheader
        for fi, t in enumerate((self.away, self.home)):
            t.resume_game(*self._snapshot[t], rest=not doubleheader)
            self._refit(fi, t)
        self.is_over = False
        self.suspended = False
        self.called = ""
        self.resumed += 1
        self.rain_after = rain_after
        self.result_text = ""
        a, h = self.score
        self._pending.append(f"■ 서스펜디드 경기 재개 — {self.suspended_at[-1]} 종료 시점, "
                             f"{self.away.short} {a} : {h} {self.home.short}")
        if self.top:
            self.top = False
        else:
            self.top = True
            self.inning += 1
        self._start_half()

    def _refit(self, fi: int, team: Team) -> None:
        """서스펜디드 재개: 멈춘 뒤 1군을 떠난 선수(부상·2군행·트레이드)를 지금 1군 선수로 바꾼다.
        이 경기에 이미 나왔던 선수는 다시 나오지 못한다."""
        played = {b for chain in self.lineage[fi] for b, _ in chain}
        active = team.batters
        for idx, old in enumerate(team.lineup):
            if old in active:
                continue
            pos = team.slot_positions[idx]
            pool = list(team.bench_today) + [b for b in active
                                             if b not in played and b not in team.lineup and b not in team.bench_today]
            fits = ([b for b in pool if b.position == pos] or [b for b in pool if pos == "DH" or b.group == old.group]
                    or pool)
            if not fits:
                continue
            x = fits[0]
            team.lineup[idx] = x
            if x in team.bench_today:
                team.bench_today.remove(x)
            self.batting_lines[x] = BattingLine(games=1)
            self.lineage[fi][idx].append((x, pos))
            self._pending.append(f"  ↳ 선수 교체({team.short}): {old.name} → {x.name} ({POSITION_NAMES.get(pos, '지명타자')})")
        p = team.pitcher
        if p not in team.all_pitchers:
            used = self.pitchers_used[fi]
            pool = [x for x in team.bullpen if x not in used] or [x for x in team.rotation if x not in used]
            if pool:
                new = min(pool, key=lambda x: x.tired / x.max_pitches)
                team.pitcher = new
                used.append(new)
                self.pitching_lines[new] = PitchingLine(games=1)
                self._entry_lead[new] = self.stats[fi].runs - self.stats[1 - fi].runs
                self._pending.append(f"  ↳ 투수 교체({team.short}): {p.name} → {new.name}")

    def _charge_pitchers(self) -> None:
        """던진 공을 투수의 피로와 시즌 체력에 반영한다 (이미 반영한 만큼은 빼고)."""
        for p, line in self.pitching_lines.items():
            fresh = line.pitches - self._charged.get(p, 0)
            p.tired += fresh  # 오늘 던진 만큼 피로가 다음 경기로 넘어간다
            p.spend(fresh * (SP_ENERGY_PER_PITCH if line.gs else RP_ENERGY_PER_PITCH))
            p.spot = False
            self._charged[p] = line.pitches

    def _finish(self, walk_off: bool = False) -> None:
        self.is_over = True
        a, h = self.score
        winner = None if self.no_game else self.winner
        if winner:
            self._decide_pitchers(0 if winner is self.away else 1)
        for used in self.pitchers_used:
            if len(used) == 1 and not self.no_game:
                self.pitching_lines[used[0]].cg = 1
        self._charge_pitchers()
        if a > h:
            self.result_text = f"{self.away.name} 승리 {a}:{h}"
        elif h > a:
            self.result_text = f"{self.home.name} {'끝내기 ' if walk_off else ''}승리 {h}:{a}"
        else:
            self.result_text = f"무승부 {a}:{h}"
        if self.no_game:
            self.result_text = f"노게임 {a}:{h} (기록 없음, 다시 치른다)"
        elif self.called:
            self.result_text = f"{self.called} {self.result_text}"
        self._pending.append(f"■ 경기 종료 — {self.result_text}")

    def _decide_pitchers(self, wi: int) -> None:
        """승리·패전·세이브·홀드 투수 결정."""
        pls = self.pitching_lines
        used = self.pitchers_used[wi]
        w = self._w_cand or used[-1]
        # 선발이 5이닝을 못 채우면 승리는 가장 오래 던진 구원투수에게
        if w is used[0] and pls[w].outs < 15 and len(used) > 1:
            w = max(used[1:], key=lambda p: pls[p].outs)
        l = self._l_cand or self.pitchers_used[1 - wi][0]
        self.winning_pitcher, self.losing_pitcher = w, l
        pls[w].wins += 1
        pls[l].losses += 1
        last = used[-1]
        if last is not w and len(used) > 1:
            if (self._entry_lead[last] <= 3 and pls[last].outs >= 3) or pls[last].outs >= 9:
                self.save_pitcher = last
                pls[last].saves += 1
        for p in self._hold_cands:
            if p not in (w, l, self.save_pitcher):
                pls[p].holds += 1

    # ---------- 출력 도우미 ----------

    def pitching_summary(self) -> str:
        rows = []
        for team, used in ((self.away, self.pitchers_used[0]), (self.home, self.pitchers_used[1])):
            rows.append(f"[{team.name} 투수]")
            for p in used:
                pl = self.pitching_lines[p]
                mark = "승" if p is self.winning_pitcher else "패" if p is self.losing_pitcher else \
                    "세" if p is self.save_pitcher else "홀" if pl.holds else " "
                rows.append(
                    f"  {mark} {ljust(p.name, 8)}{p.hand_label} {pl.innings:>4}이닝 {pl.pitches:>3}구  "
                    f"피안타 {pl.h}  실점 {pl.r}({pl.er}자책)  볼넷 {pl.bb}  삼진 {pl.k}"
                    f"  [{'·'.join(p.repertoire)}]"
                )
        return "\n".join(rows)

    def line_score(self) -> str:
        n = max(len(self.stats[0].line), len(self.stats[1].line), REGULATION_INNINGS)
        name_w = max(width(self.away.short), width(self.home.short), 4) + 1
        head = ljust("팀", name_w) + " ".join(f"{i + 1:>2}" for i in range(n)) + " |  R  H  E"
        rows = [head]
        for team, st in ((self.away, self.stats[0]), (self.home, self.stats[1])):
            cells = []
            for i in range(n):
                if i < len(st.line):
                    cells.append(f"{st.line[i]:>2}")
                else:
                    cells.append(" X" if team is self.home and self.is_over else "  ")
            rows.append(
                ljust(team.short, name_w) + " ".join(cells) + f" | {st.runs:>2} {st.hits:>2} {st.errors:>2}"
            )
        return "\n".join(rows)

