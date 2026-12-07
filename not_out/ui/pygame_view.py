"""세로형(스마트폰 비율) pygame 경기 진행 화면.

위에서부터 이닝별 점수판, 그라운드(주자·투수·타자), 투수·타자 카드, 중계 피드, 버튼.

조작: 화면 탭/스페이스 = 다음 타석, I = 이닝 끝까지, A = 자동 진행 토글,
      E = 경기 끝까지, R = 새 경기, ESC = 종료
      중계 피드는 마우스 휠이나 끌어서 지난 문장을 본다.

새 경기는 홈 팀을 10개 구단 차례로 돌린다. 그라운드는 홈 구장 모양(담장 거리·높이, 돔)을 따른다.
시즌 모드(season)는 정규시즌이 끝난 상태에서 시작한다: 시상식(부문별 1~10위)과 순위를 본 뒤
포스트시즌을 한 경기씩 보거나 결과만 낸다. 리그(league)를 같이 주면 포스트시즌 뒤 오프시즌을 거쳐
다음 시즌 정규시즌을 진행하고, 다시 시상식부터 본다 (해마다 되풀이).
"""

from pathlib import Path

import math
import random
import threading
from collections import Counter, deque
from dataclasses import replace
from types import SimpleNamespace

import pygame
from pygame import freetype, gfxdraw

from engine import Game, load_teams
from engine.awards import batting_awards, honor_awards, pitching_awards, war_table
from engine.ballpark import BASE_CENTER, BASE_CORNER, BASE_WALL
from engine.postseason import ROUNDS, date_label
from engine.club import (FA_LEVELS, FUNDS_FLOOR, MAX_CAPACITY, SALARY_CAP, boost_note, expand_income, fa_preview,
                         preview_view, ticket_income)
from engine.finance import TICKETS, ledgers, signed
from engine.front_office import AUTO, EXPIRE, FIRE, KEEP, RENEW, FrontOffice, Verdict, foreign_traits
from engine.josa import josa
from engine.league import League
from engine.player import Batter
from engine.managers import FORTE_NOTE, STYLE_NOTE, forte
from engine.team import HOOK_STYLES, MANAGER_STYLES, PINCH_STYLES, PLAY_STYLES, WIN_GROUP_SIZE
from engine.report import GRADE_SHARE, TeamReport, fa_outlook, team_report
from engine.world import (CITIES, DIFFICULTIES, NICKNAMES, REGIONS, TEAM_COLORS, Setup, assist, check_nickname,
                          expected_crowd)
from engine.trade import CASH_MAX, PLAYER_TRADES, SeasonDesk, TradeOffer, control_years, desk_of
from engine.salary import MIN_SALARY
from engine.salary import money
from engine.season import FIRST_SEASON, RAIN_LAST_HALF
from engine.newplayer import COLLEGE_AGE
from engine.offseason import FOREIGN_MAX_AGE, keep_foreign
from engine.salary import FOREIGN_NEW_PAY
from engine.store import DB_PATH, open_store
from ui.gui_save import GUI_SLOTS, GuiSave, slot_name
from engine.play import BALL, CALLED, FOUL, HIT_BY_PITCH, IN_PLAY, SWINGING, count_after

W, H = 390, 844  # iPhone 14 정도의 논리 해상도
FPS = 30
AUTO_INTERVAL_MS = 600  # 자동 진행: 한 타석 연출이 끝나고 다음 타석까지
PITCH_MS = 480  # 공 하나 (앞 절반은 날아가는 시간, 뒤 절반은 판정 표시)
FLIGHT_MS = {"ground": 650, "fly": 950, "home_run": 1200, "line": 600}
RESULT_MS = 1200  # 결과를 그라운드에 띄워 두는 시간
BASE_MS = 420  # 주자가 한 베이스를 가는 시간
MOVE_HOLD_MS = 900  # 타석 전 일(도루·견제사·폭투) 결과를 띄워 두는 시간
RUN_HOLD_MS = 350  # 주자가 다 들어간 뒤 잠깐 멈춤
RAIN_HOLD_MS = 2600  # 비로 경기가 멈춘 뒤 기록표로 넘어가기 전에 그라운드의 비를 보여 주는 시간
RAIN_STREAKS = {False: 45, True: 150}  # 빗줄기 수 (가랑비, 굵은 비)
OUT_REACH = 0.8  # 아웃된 주자는 다음 베이스 앞 이만큼에서 멈춘다 (베이스 하나 = 1)
THROW_MS = 260  # 내야 송구 하나 (땅볼을 잡아 베이스로, 병살은 두 번)
DRAG_SLOP = 8  # 이보다 적게 움직이면 끌기가 아니라 탭

BG = (18, 24, 32)
PANEL = (30, 40, 52)
CARD = (38, 50, 64)
TEXT = (230, 235, 240)
WHITE = (255, 255, 255)  # 중계 피드에서 강조할 문장
DIM = (178, 188, 202)  # 보조 글씨. 어두운 패널 위에서 대비 약 7:1
FAINT = (95, 106, 122)  # 누를 수 없는 버튼 글씨에만 쓴다
ACCENT = (255, 196, 61)
CHANGE = (120, 180, 255)  # 투수 교체·대타 같은 운영 문장
MINE = (110, 205, 255)  # 시상식·순위에서 맡은 구단 선수·구단 글씨
MINE_BG = (36, 66, 104)  # 맡은 구단 줄의 바탕
GRASS_A = (52, 128, 74)  # 외야 잔디 (깎은 결 두 가지 색)
GRASS_B = (46, 116, 67)
FOUL_GRASS = (40, 98, 60)
DOME_ROOF = (58, 66, 80)  # 돔 구장: 담장 밖 관중석 자리를 지붕 색으로
DOME_RIM = (120, 132, 150)
WALL = (24, 62, 84)
WALL_TOP = (240, 214, 90)
TRACK = (128, 96, 66)
DIRT = (176, 132, 90)
LINE = (240, 240, 232)
POLE = (255, 214, 90)
BASE = (235, 235, 230)
RUNNER = (255, 196, 61)
OUT_ON = (230, 80, 70)
OUT_OFF = (70, 82, 98)
BALL_ON = (90, 200, 120)
STRIKE_ON = (255, 196, 61)
CALL_KO = {BALL: "볼", CALLED: "스트라이크", SWINGING: "헛스윙", FOUL: "파울", IN_PLAY: "타격", HIT_BY_PITCH: "몸에 맞는 공"}
BTN = (52, 120, 220)
BTN_ALT = (70, 82, 98)

POS_KO = {"C": "포수", "1B": "1루수", "2B": "2루수", "3B": "3루수", "SS": "유격수",
          "LF": "좌익수", "CF": "중견수", "RF": "우익수", "DH": "지명타자"}
# 수비수 위치 (홈 기준, d 단위: 가로, 세로). 1루·2루·유격·3루·좌익·중견·우익
INFIELD_SPOTS = [(1.12, 1.38), (0.52, 1.95), (-0.52, 1.95), (-1.12, 1.38)]
OUTFIELD_SPOTS = [(-27, 0.74), (0, 0.78), (27, 0.74)]  # (각도, 담장까지 거리 비율)
POS_SHORT = {"C": "포수", "1B": "1루", "2B": "2루", "3B": "3루", "SS": "유격", "LF": "좌익", "CF": "중견",
             "RF": "우익", "DH": "지명"}
ROLE_KO = {"SP": "선발", "RP": "중계", "CL": "마무리"}

FONT_CANDIDATES = ["applesdgothicneo", "malgungothic", "nanumgothic", "notosanscjkkr"]

# 화면 배치 (y, 높이)
TOP_H = 48
LINE_Y, LINE_H = 52, 86
FIELD_Y, FIELD_H = 146, 250
CARD_Y, CARD_H = 404, 80
FEED_Y = 492
BTN_Y, BTN_H = H - 76, 56
STOVE_CANDIDATES = 8  # 스토브리그 화면의 고액 선수 내보내기(연봉 정리) 후보 수
STOVE_FA = 15  # 스토브리그 FA 탭에 보여 주는 선수 수 (우리 구단 선수 먼저, 나머지는 몸값 순)
TRADE_ROWS = 10  # 트레이드 화면에서 구단마다 보여 주는 선수 수 (기량 순)
TRADE_CASH_STEP = 10000  # 현금 버튼 한 번에 1억
# 오프시즌 결정 단계 (단계 표시에는 짧은 이름)
STEPS = [("report", "분석"), ("money", "살림"), ("fa", "FA"), ("trade", "트레이드"), ("staff", "코치진"),
         ("draft", "드래프트")]
DRAFT_SHOWN = 10  # 지명 차례마다 보여 주는 후보 수 (스카우트 평가 순)
PICKS_SHOWN = 12  # 지명 화면 아래의 앞선 지명 수
DESK_PAGES = [("hub", "오늘"), ("policy", "운영 방침"), ("lineup", "타순"), ("pitch", "투수진"), ("record", "기록")]  # 정규시즌 허브 탭
# 기록 탭: 통산 순위로 볼 기록 (Store.career_leaders의 키, 이름, 기준)
CAREER_ROWS = {"bat": [("hr", "홈런", ""), ("h", "안타", ""), ("rbi", "타점", ""), ("sb", "도루", ""),
                       ("avg", "타율", "3,000타수 이상"), ("war", "WAR", "")],
               "pit": [("wins", "승", ""), ("saves", "세이브", ""), ("holds", "홀드", ""), ("k", "탈삼진", ""),
                       ("era", "평균자책", "1,000이닝 이상"), ("war", "WAR", "")]}
DESK_EVENTS = ("policy", "lineup", "rotation", "closer", "win", "strade")  # 허브에서 바꾼 운영 (진행 기록)
POLICY_KEYS = [  # (키, 이름, 고를 값, 설명): 운영 방침 화면
    ("hook", "선발 교체", HOOK_STYLES, "길게: 선발을 오래 던지게 해요. 일찍: 지치기 전에 불펜으로 넘겨요."),
    ("pinch", "대타·대주자", PINCH_STYLES, "적극: 대타·대주자·대수비·원포인트 교체를 자주 해요. 신중: 차이가 클 때만."),
    ("play", "작전", PLAY_STYLES, "적극: 도루·희생번트·스퀴즈·히트 앤드 런을 자주 걸어요."),
    ("style", "주전 기용", tuple(MANAGER_STYLES), "2루·유격·중견 주전을 고를 때 타격(공격형)과 수비(수비형) 중 어디를 볼지."),
    ("shift", "수비 시프트", ("항상", "안 함"), "당겨 치는 좌타석 거포에게 거는 내야 시프트. 감독에게 맡기면 운영 감각만큼 걸어요."),
    ("infield", "전진 수비", ("항상", "안 함"), "3루 주자가 있을 때(2사 전) 내야를 앞으로 당겨 땅볼에 홈을 막아요. 대신 내야를 빠지는 안타가 늘어요. 감독은 7회 이후 그 주자가 동점·역전 점수일 때 걸어요."),
    ("walk", "고의4구", ("안 함",), "감독은 7회 이후 1점 차 안에서 1루가 비고 득점권에 주자가 있으면, 강타자 뒤에 약한 타자가 있을 때 걸러요."),
    ("relief", "투수 교체", ("직접",), "직접: 화면으로 보는 경기에서 감독이 바꿀 때라고 보면 멈추고 추천을 보여 줘요. 결과만 내는 경기는 감독이 바꿔요."),
]
POLICY_BASE = {"shift": "운영 감각대로", "infield": "운영 감각대로", "walk": "감독 판단", "relief": "감독이 바꿈"}  # 감독 성향이 따로 없는 운영 방침 항목
SPOT_FA = 6  # 보강 후보 화면에 보여 주는 FA 수
FA_STATES = ["맡김", "없음", "보통", "높음", "안 냄"]  # FA 조건: 누를 때마다 이 순서로 바뀐다 (맡김 = 프런트 추천)
FOREIGN_STATES = ["맡김", "재계약", "안 함"]  # 외국인 재계약: 누를 때마다 이 순서로 바뀐다 (맡김 = 감독 판단)
FOREIGN_SHOWN = 10  # 외국인 영입 차례마다 보여 주는 후보 수 (추천 기준 순)
FIELD_AREA = pygame.Rect(16, FIELD_Y, W - 32, FIELD_H)
PX_PER_METER = 3.5  # 구장마다 다른 담장 거리를 그릴 때 1m당 화면 거리 (차이가 보이도록 조금 과장)
WALL_PX, WALL_PX_PER_METER = 5, 0.8  # 담장 두께: 기준 높이 3m에서 5픽셀, 1m 높을 때마다 더


# 글자 크기 기준: 가장 작은 글씨 13px, 읽는 글씨(중계·기록) 15px, 이름·버튼 18px
# 글꼴은 저장소에 넣어 둔 무료 글꼴(SIL OFL)을 쓴다. 본문은 도현체, 제목·이름·버튼·숫자 강조는 블랙한산스.
# 두 글꼴에 없는 기호(·, →, —, ■, ▼ 등)는 고딕 A1로, 그래도 없으면 애플 SD 고딕 Neo로 그린다
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
GAME_FONTS = {"regular": "DoHyeon-Regular.ttf", "medium": "DoHyeon-Regular.ttf",
              "semibold": "BlackHanSans-Regular.ttf", "bold": "BlackHanSans-Regular.ttf"}
FALLBACK_FONTS = {"regular": "GothicA1-Medium.ttf", "medium": "GothicA1-Medium.ttf",
                  "semibold": "GothicA1-Bold.ttf", "bold": "GothicA1-Bold.ttf"}
# 애플 SD 고딕 Neo는 한 파일(.ttc)에 굵기가 여러 개 들어 있어 번호로 고른다
SD_GOTHIC = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
SD_WEIGHTS = {"regular": 0, "medium": 2, "semibold": 4, "bold": 6}
SYMBOLS = "/System/Library/Fonts/Apple Symbols.ttf"  # 위 글꼴 어디에도 없는 기호(☂)


def _face(path: str, size: int, index: int = 0) -> freetype.Font:
    f = freetype.Font(path, size, font_index=index)
    f.pad = True  # 글자마다 높이가 들쭉날쭉하지 않게 줄 높이로 맞춘다
    f.antialiased = True
    return f


class _FaceFont:
    """pygame.freetype 글꼴을 pygame.font.Font처럼 쓰게 감싼다 (render, size, get_height).
    fallbacks: 첫 글꼴에 없는 글자를 차례로 찾아 그릴 글꼴들. 글자 줄(baseline)은 첫 글꼴에 맞춘다."""

    def __init__(self, path: str, size: int, index: int = 0, fallbacks: list[tuple[str, int]] = ()):
        self.f = _face(path, size, index)
        self.chain = [self.f] + [_face(p, size, i) for p, i in fallbacks]
        self.pick: dict[str, freetype.Font] = {}  # 글자 → 그릴 글꼴

    def _font_for(self, ch: str) -> freetype.Font:
        f = self.pick.get(ch)
        if f is None:
            f = next((x for x in self.chain if x.get_metrics(ch)[0] is not None), self.f)
            self.pick[ch] = f
        return f

    def _runs(self, text: str) -> list[tuple[freetype.Font, str]]:
        """같은 글꼴로 그릴 글자끼리 묶는다."""
        runs: list[tuple[freetype.Font, str]] = []
        for ch in text:
            f = self._font_for(ch)
            if runs and runs[-1][0] is f:
                runs[-1] = (f, runs[-1][1] + ch)
            else:
                runs.append((f, ch))
        return runs

    def render(self, text: str, antialias: bool, color) -> pygame.Surface:
        if not text:
            return pygame.Surface((1, self.get_height()), pygame.SRCALPHA)
        runs = self._runs(text)
        if len(runs) == 1 and runs[0][0] is self.f:
            return self.f.render(text, color)[0]
        out = pygame.Surface(self.size(text), pygame.SRCALPHA)
        x, base = 0, self.f.get_sized_ascender()
        for f, part in runs:
            surf = f.render(part, color)[0]
            out.blit(surf, (x, base - f.get_sized_ascender()))
            x += f.get_rect(part).width
        return out

    def size(self, text: str) -> tuple[int, int]:
        if not text:
            return (0, self.get_height())
        return (sum(f.get_rect(part).width for f, part in self._runs(text)), self.get_height())

    def get_height(self) -> int:
        return self.f.get_sized_height()


FONT_FILES: dict[str, str] = {}  # 굵기 → 글꼴 파일. 비어 있지 않으면 GAME_FONTS 대신 쓴다 (글꼴 비교용)


def _font(size: int, weight: str = "regular"):
    main = FONT_FILES.get(weight) or str(FONT_DIR / GAME_FONTS[weight])
    if Path(main).exists():
        fallbacks = [(str(FONT_DIR / FALLBACK_FONTS[weight]), 0)]
        if Path(SD_GOTHIC).exists():
            fallbacks.append((SD_GOTHIC, SD_WEIGHTS[weight]))
        fallbacks.append((SYMBOLS, 0))
        return _FaceFont(main, size, 0, [(p, i) for p, i in fallbacks if Path(p).exists()])
    if Path(SD_GOTHIC).exists():
        return _FaceFont(SD_GOTHIC, size, SD_WEIGHTS[weight])
    bold = weight in ("semibold", "bold")
    for name in FONT_CANDIDATES:
        path = pygame.font.match_font(name, bold=bold)
        if path:
            return pygame.font.Font(path, size)
    return pygame.font.SysFont(None, size, bold=bold)


def _rgb(color: str) -> tuple[int, int, int]:
    """'#RRGGBB'를 (r, g, b)로."""
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _wrap(text: str, font: pygame.font.Font, width: int, first_width: int | None = None) -> list[str]:
    """한글은 띄어쓰기가 적어서 글자 단위로 줄바꿈. 첫 줄만 폭을 따로 줄 수 있다."""
    lines, cur = [], ""
    limit = width if first_width is None else first_width
    for ch in text:
        if font.size(cur + ch)[0] > limit:
            lines.append(cur)
            cur = ch.lstrip()
            limit = width
        else:
            cur += ch
    if cur or not lines:
        lines.append(cur)
    return lines


def _entry_color(entry: str) -> tuple[int, int, int]:
    if entry.startswith("──") or entry.startswith("■"):
        return WHITE
    if entry.lstrip().startswith("↳"):
        return CHANGE
    if "득점" in entry or "홈런" in entry or "낫아웃" in entry:
        return WHITE
    return DIM


class GameView:
    def __init__(self, data_path: Path, seed: int | None, star=None, season=None, league=None, rain: bool = False,
                 menu: dict | None = None):
        """star: 올스타전(engine.allstar.AllStar). 있으면 선발 결과 화면부터 보여 주고, 경기 시작을 누르면 올스타전을 치른다.
        season: 정규시즌을 마친 engine.season.Season. 있으면 시상식 화면부터 보여 주고 포스트시즌으로 넘어간다.
        league: season을 만든 engine.league.League. 있으면 포스트시즌 뒤 오프시즌 → 다음 시즌으로 이어 간다.
        rain: 보통 경기(새 경기)마다 야외 구장이면 경기 중에 비가 와서 멈춘다 (멈추는 시점은 무작위).
        menu: 시즌 모드 시작 화면 {"teams", "games", "farm_games", "seed", "setup", "db"(저장 파일, 없으면 기본),
            "slot"(1~3)}. 있으면 슬롯 고르기(이어 하기 / 새 게임) 화면부터 보여 주고, 진행을 saves/not_out.db의
            GUI 슬롯에 저장한다. setup(새 게임 구성)이 있으면 시작 화면 없이 바로 새 게임 (slot, 없으면 빈 슬롯)."""
        self.data_path = data_path
        self.menu = menu
        self.store = open_store(menu.get("db") or DB_PATH) if menu is not None else None
        self.save: GuiSave | None = None  # 고른 슬롯 (시작 화면에서 정한다)
        self.replaying = False  # 저장한 진행 기록을 다시 따라가는 중 (그동안은 기록하지 않는다)
        self.office_preset: list[dict] = []  # 이어 하기: 저장한 감독·스카우트·드래프트 답
        self.worker: threading.Thread | None = None  # 오프시즌 뒷부분(감독·스카우트·드래프트)을 돌리는 스레드
        self.worker_out: dict = {}
        self.staff: dict | None = None  # 감독·스카우트·드래프트 결정 화면 (작업 스레드가 묻는 동안)
        self.title: dict | None = None  # 시작 화면·새 게임 화면
        self.rain = rain
        self.seed = seed
        self.star = star
        self.season = None
        self.league = league
        self.offseason = None  # 이 시즌 뒤 오프시즌 리포트 (진행했으면)
        self.busy: tuple[str, str] | None = None  # (할 일, 안내 문구): 한 프레임 안내를 그린 뒤 오래 걸리는 일을 한다
        self.busy_shown = False
        self.hall = season is not None  # 시즌 끝 화면 (시상식·순위·포스트시즌·리그)
        self.desk: dict | None = None  # 정규시즌 허브 (플레이어 구단의 경기를 하루씩)
        self.watching = False  # 허브에서 우리 경기를 화면으로 보는 중
        self.player_team = None
        self.orders: dict | None = None  # 경기 중 작전 창
        self.game_cmds: list[dict] = []  # 보는 경기에서 넣은 지시 (몇 번째 차례 앞에서 냈는지와 함께)
        self.btn_order: pygame.Rect | None = None
        self.hall_btns: list[tuple[pygame.Rect, str]] = []
        if season is not None:
            self._open_season(season)
        self.game_no = 0
        self.picking = star is not None  # 올스타 선발 결과 화면
        self.star_tab = 0  # 선발 결과 화면: 0 원정 군, 1 홈 군
        self.star_scroll = 0
        self.star_rows: list[pygame.Rect] = []
        freetype.init()
        self.f_title = _font(22, "bold")
        self.f_big = _font(18, "bold")
        self.f_mid = _font(15, "medium")
        self.f_mid_b = _font(15, "bold")
        self.f_small = _font(15, "medium")  # 중계 문장, 카드 기록, 기록표
        self.f_tiny = _font(13, "medium")  # 가장 작은 글씨: 머리글, 상황 표시, 포지션
        gap = 8
        self.btn_next = pygame.Rect(16, BTN_Y, 150, BTN_H)
        self.btn_inning = pygame.Rect(self.btn_next.right + gap, BTN_Y, 96, BTN_H)
        self.btn_auto = pygame.Rect(self.btn_inning.right + gap, BTN_Y, W - 16 - self.btn_inning.right - gap, BTN_H)
        self.feed_rect = pygame.Rect(16, FEED_Y, W - 32, BTN_Y - 10 - FEED_Y)
        self._park = None
        self._field_bg = self._build_field_bg(FIELD_AREA)  # 그라운드 배경과 좌표(self._geo)
        self.drag, self.dragged, self.now = None, False, 0
        if menu is not None:
            if menu.get("setup") is not None:
                self.title = {"step": "wait", "rects": [], "slot": self._first_slot(menu.get("slot"))}
                self._start_new(menu["setup"])
            else:
                self.title = {"step": "home", "rects": []}
        elif star is None and season is None:
            self.new_game()  # 올스타전은 경기 시작을 누를 때, 포스트시즌은 경기 보기를 누를 때 만든다

    def new_game(self) -> None:
        if self.star is not None:
            if self.star.game is not None:
                return  # 올스타전은 한 번만
            self._set_game(self.star.new_game(record_plays=True))
            return
        if self.season is not None:
            return  # 포스트시즌 경기는 시즌 끝 화면에서 고른다
        # 홈 팀을 차례로 돌려 구장이 바뀌게 한다. 원정 팀은 나머지에서 고른다
        teams = load_teams(self.data_path)
        rng = random.Random(self.seed)
        if self.game_no == 0:
            self.first_home = rng.randrange(len(teams))
        home = teams[(self.first_home + self.game_no) % len(teams)]
        away = rng.choice([t for t in teams if t is not home])
        rain_after = rng.randint(1, RAIN_LAST_HALF) if self.rain and not home.park.dome else None
        self.game_no += 1
        self._set_game(Game(away, home, seed=self.seed, record_plays=True, rain_after=rain_after))
        self.seed = None if self.seed is None else self.seed + 1

    def _open_season(self, season) -> None:
        """정규시즌을 마친 시즌의 시상식 화면을 처음부터 연다."""
        self.season = season
        self.awards = (batting_awards(season), pitching_awards(season), honor_awards(season))
        self.hall, self.hall_tab, self.hall_scroll = True, 0, 0
        self.post_iter = None  # 포스트시즌 경기를 하나씩 내주는 생성기
        self.post_next = None  # 다음에 치를 포스트시즌 경기 (아직 안 치름)
        self.offseason = None
        self.report_cache: TeamReport | None = None  # 시즌 직후 보고서 (스토브리그 동안 같이 쓴다)
        self.stove: dict | None = None  # 스토브리그 결정 화면 (플레이어 구단, 오프시즌 직전)
        self.trade: dict | None = None  # 트레이드 화면 (플레이어 구단, 오프시즌 FA 시장 뒤)
        self.off_state = None  # FA 시장까지 마친 오프시즌 중간 상태 (트레이드 화면 동안)
        mine = self.league.player["team"] if self.league is not None and self.league.player else None
        self.player_team = next((t for t in season.teams if t.short == mine), None)
        self.popup: tuple[str, list[str]] | None = None  # (제목, 줄): 누르면 닫히는 알림
        if self.player_team is not None:
            book = ledgers(season)[self.player_team]
            funds = self.player_team.funds + book.profit
            lines = [f"정규시즌 수지 {signed(book.profit)} (수입 {money(book.income)}, 지출 {money(book.spending)})",
                     f"이대로면 잔고 {signed(funds)}"]
            if book.profit < 0:
                lines.append("오프시즌 스토브리그에서 고액 선수 내보내기·입장권 가격·구장 증축을 정할 수 있어요."
                             " 포스트시즌에 나가면 입장 수입이 더 들어와요.")
            self.popup = (f"{self.player_team.name} 살림", lines)

    def _set_game(self, game: Game) -> None:
        """보여 줄 경기를 바꾸고 화면 상태를 처음으로 돌린다."""
        self.game = game
        self.orders, self.game_cmds = None, []
        self._layout_buttons()
        if self.game.park is not self._park:  # 구장마다 담장 모양이 다르다
            self._park = self.game.park
            self._field_bg = self._build_field_bg(FIELD_AREA)
        self.box_tab = 0  # 경기 뒤 기록표: 0 원정, 1 홈, 2 중계
        self.box_scroll = 0  # 기록표를 내린 줄 수
        self.tab_rects: list[pygame.Rect] = []
        self.feed: list[str] = list(self.game.log)
        self.latest_from = 0  # 마지막 진행으로 새로 들어온 문장의 시작 위치
        self.auto = False
        self.last_step = 0
        self.scroll = 0  # 피드를 위로 올린 줄 수 (0 = 최신)
        self.drag: tuple[int, int] | None = None  # (시작 y, 시작 scroll)
        self.dragged = False
        self._lines_cache: list[tuple[str, str, tuple[int, int, int], bool]] = []
        self._cache_key = (-1, -1)
        self.anim: dict | None = None  # 지금 보여 주는 타석 연출
        self.rain_from: int | None = None  # 비로 경기가 멈춘 장면을 보여 주기 시작한 때
        self.now = getattr(self, "now", 0)

    def _layout_buttons(self) -> None:
        """아래 버튼: 다음 타석 · 이닝 끝 · 자동, 우리 구단 경기면 작전 버튼을 더한다."""
        gap = 8
        if self._mine_in_game():
            self.btn_next = pygame.Rect(16, BTN_Y, 116, BTN_H)
            self.btn_inning = pygame.Rect(self.btn_next.right + gap, BTN_Y, 74, BTN_H)
            self.btn_auto = pygame.Rect(self.btn_inning.right + gap, BTN_Y, 66, BTN_H)
            self.btn_order = pygame.Rect(self.btn_auto.right + gap, BTN_Y, W - 16 - self.btn_auto.right - gap, BTN_H)
        else:
            self.btn_next = pygame.Rect(16, BTN_Y, 150, BTN_H)
            self.btn_inning = pygame.Rect(self.btn_next.right + gap, BTN_Y, 96, BTN_H)
            self.btn_auto = pygame.Rect(self.btn_inning.right + gap, BTN_Y, W - 16 - self.btn_inning.right - gap, BTN_H)
            self.btn_order = None

    def step(self, animate: bool = True) -> None:
        """타석 하나를 진행한다. 결과는 엔진이 바로 정하고, 화면은 투구·타구를 차례로 보여 준 뒤 중계 문장을 붙인다."""
        self.finish_anim()  # 앞 타석 연출이 남아 있으면 문장부터 붙인다
        lines = self.game.play_next()
        play = self.game.last_play
        moves = [(m, self._move_runs(m)) for m in self.game.last_moves]
        if self._advised():  # 투수 교체를 직접 하는데 감독이 바꿀 때라고 본다: 멈추고 수비 지시를 연다
            self._append(lines)
            self.auto = False
            self.orders = {"page": "menu", "base": None, "scroll": 0, "hits": []}
            return
        if not animate or (play is None and not moves):
            self._append(lines)
            return
        pre = [(m, runs, self._run_ms(runs) + MOVE_HOLD_MS) for m, runs in moves]
        first = moves[0][0] if moves else play
        self.anim = {"play": play, "moves": pre, "pre_ms": sum(d for _, _, d in pre), "t0": self.now,
                     "lines": lines, "half": (first.inning, first.top)}
        if play is None:
            return
        seq = play.sequence()
        kind = ("home_run" if play.kind == "home_run" else "ground" if play.grounder
                else "line" if play.kind in ("single", "error") else "fly")
        runs = self._play_runs(play, FLIGHT_MS[kind])
        self.anim.update(seq=seq, counts=count_after(seq), flight=kind, flight_ms=FLIGHT_MS[kind],
                         target=self._target(play), runs=runs, run_ms=self._run_ms(runs))

    # ---------- 주자 움직임 ----------

    @staticmethod
    def _find(bases: list, r) -> int | None:
        return next((k for k, x in enumerate(bases) if x is r), None)

    def _runs_between(self, before: list, after: list, scored: list, out_reach: float = OUT_REACH,
                      out_at: dict | None = None) -> list:
        """주자마다 움직임 하나. 베이스 번호: 0 홈(타자), 1·2·3루, 4 홈인.

        r 주자, frm 출발, to 도착, out 아웃 여부, delay 출발 시각(밀리초, 음수면 타격·포구보다 먼저),
        dur 걸리는 시간(None이면 거리 × BASE_MS), via 먼저 뛰어 가 있던 곳(여기서 기다렸다가 to로 간다).
        out_at: 한 베이스 더 가다 잡힌 주자의 아웃된 베이스 {id(주자): 베이스}.
        """
        runs = []
        for i, r in enumerate(before):
            if r is None:
                continue
            k = self._find(after, r)
            if k is not None:
                to, out = k + 1, False
            elif any(x is r for x in scored):
                to, out = 4, False
            elif out_at and id(r) in out_at:
                to, out = out_at[id(r)] - (1 - OUT_REACH), True  # 그 베이스 바로 앞에서 아웃
            else:
                to, out = i + 1 + out_reach, True
            runs.append(SimpleNamespace(r=r, frm=i + 1, to=to, out=out, delay=0.0, dur=None, via=None, void=False))
        return runs

    def _move_runs(self, m) -> list:
        runs = self._runs_between(m.before, m.after, m.scored, 0.0 if m.label == "견제사" else OUT_REACH)
        for run in runs:
            if run.out and run.to == run.frm:
                run.dur = 0.6 * BASE_MS  # 견제구가 베이스에 닿는 시간
        return runs

    def _play_runs(self, play, flight_ms: int) -> list:
        out_at = {id(r): b for r, b in play.out_at}
        runs = self._runs_between(play.bases, play.after, play.scored, out_at=out_at)
        b = play.batter
        k = self._find(play.after, b)
        to, out = None, False
        if k is not None:
            to = k + 1
        elif any(x is b for x in play.scored):
            to = 4
        elif play.grounder:
            to, out = 0.9, True  # 1루 앞에서 아웃
        if to is not None:
            runs.append(SimpleNamespace(r=b, frm=0, to=to, out=out, delay=0.0, dur=None, via=None, void=False))
        if play.kind == "double_play" and play.outs + 2 >= 3:
            # 이닝을 끝내는 병살: 엔진은 남은 주자를 제자리에 두지만, 앞 주자들은 타구와 함께 한 베이스씩 뛴다.
            # 3루 주자는 홈을 밟아도 득점이 아니다 (void)
            for run in runs:
                if not run.out and run.frm >= 2 and run.to == run.frm:
                    run.to = run.frm + 1
                    run.void = run.to >= 4
        if play.hit_run and play.bases and play.bases[0] is not None:
            # 히트 앤드 런: 1루 주자는 마지막 공을 던질 때 이미 뛴다
            run = next(x for x in runs if x.r is play.bases[0])
            early = PITCH_MS / 2 if play.batted else PITCH_MS
            if play.kind == "fly_out":  # 뜬공이면 돌아와야 한다 (못 돌아오면 1루 앞에서 아웃)
                run.delay = -(early + flight_ms)
                doubled = run.out and any(x is run.r and at == 1 for x, at in play.out_at)
                run.via = 1.85 if doubled else 1.6
                if doubled:
                    run.to = 1 + (1 - OUT_REACH)
            else:
                run.delay = -early
        if play.grounder:
            # 땅볼 아웃은 공이 수비수에게 닿고 송구가 베이스에 올 때 난다. 병살은 앞 주자부터
            outs = sorted((x for x in runs if x.out and x.via is None), key=lambda x: -x.to)
            for n, run in enumerate(outs):
                run.delay, run.dur = 0.0, flight_ms + (n + 1) * THROW_MS
        return runs

    @staticmethod
    def _run_end(run) -> float:
        """이 주자가 다 뛰는 시각 (밀리초, 타격·포구 기준)."""
        d = run.to - (run.frm if run.via is None else run.via)
        dur = run.dur if run.dur is not None else abs(d) * BASE_MS
        return (run.delay if run.via is None else 0.0) + dur

    def _run_ms(self, runs: list) -> int:
        far = max((self._run_end(run) for run in runs), default=0)
        return round(max(far, 0.6 * BASE_MS))

    @staticmethod
    def _run_pos(run, e: float) -> tuple[float, bool, bool]:
        """e밀리초 때 (위치, 출발했는지, 다 뛰었는지)."""
        if run.via is not None:
            if e < 0:  # 먼저 뛰어 나가 기다린다
                gap = run.via - run.frm
                x = run.frm + math.copysign(min(abs(gap), max(0.0, e - run.delay) / BASE_MS), gap)
                return x, e > run.delay, False
            frm, t = run.via, e
        else:
            frm, t = run.frm, e - run.delay
        d = run.to - frm
        dur = run.dur if run.dur is not None else abs(d) * BASE_MS
        f = 1.0 if dur <= 0 else min(1.0, max(0.0, t) / dur)
        return frm + d * f, t > 0 or run.via is not None, t >= dur

    def _run_state(self, runs: list, e: float, pts: dict) -> tuple[list, list]:
        """e밀리초 때의 (베이스에 선 주자 3칸, 달리는 주자 [(x, y, 이름, 아웃, 구간)])."""
        path = [pts["home"], *pts["bases"], pts["home"]]
        bases, movers = [None, None, None], []
        for run in runs:
            x, started, done = self._run_pos(run, e)
            stays = run.to == run.frm and run.via is None  # 제자리 (견제사 포함)
            if not started or (stays and not (run.out and done)):
                if run.frm >= 1:  # 아직 안 뛴 타자는 타석 이름표로 보인다
                    bases[run.frm - 1] = run.r
                continue
            if done and not run.out and run.to <= 3:
                bases[int(run.to) - 1] = run.r
                continue
            if done and (run.to >= 4 or e > self._run_end(run) + RUN_HOLD_MS + 500):
                continue  # 홈인했거나 아웃되어 물러났다
            k = min(3, int(x))
            f = x - k
            (ax, ay), (bx, by) = path[k], path[k + 1]
            movers.append((ax + (bx - ax) * f, ay + (by - ay) * f, run.r.name, run.out and done, k))
        return bases, movers

    def _run_counts(self, runs: list, e: float) -> tuple[int, int]:
        """e밀리초까지 (아웃된 주자 수, 홈을 밟은 주자 수)."""
        outs = home = 0
        for run in runs:
            if self._run_pos(run, e)[2]:
                outs += run.out
                home += (not run.out) and run.to >= 4 and not run.void
        return outs, home

    @staticmethod
    def _with_runs(st, delta: int, inning: int):
        """점수판 한 팀 줄에 delta점을 더한(뺀) 사본. 주자가 홈을 밟는 순간에 맞춰 점수를 보여 준다."""
        line = list(st.line)
        if delta and 0 < inning <= len(line):
            line[inning - 1] += delta
        return SimpleNamespace(line=line, runs=st.runs + delta, hits=st.hits, errors=st.errors)

    def _append(self, lines: list[str]) -> None:
        self.latest_from = len(self.feed)
        self.feed.extend(lines)
        self.scroll = 0

    def finish_anim(self) -> None:
        if self.anim is not None:
            self._append(self.anim["lines"])
            self.anim = None
        self.last_step = self.now

    def finish_inning(self) -> None:
        g = self.game
        half = self.anim["half"] if self.anim else (g.inning, g.top)
        start = len(self.feed)
        self.finish_anim()
        while not g.is_over and (g.inning, g.top) == half and self.orders is None:
            self.step(animate=False)
        self.latest_from = start

    def finish_game(self) -> None:
        start = len(self.feed)
        self.finish_anim()
        while not self.game.is_over and self.orders is None:
            self.step(animate=False)
        self.latest_from = start

    # ---------- 연출 시간표 ----------

    def _phase(self) -> dict:
        """지금 연출 단계: pitch(공 i번째, 진행 u) / flight(진행 t) / result(진행 t) / done."""
        a = self.anim
        el = self.now - a["t0"]
        for k, (_, _, dur) in enumerate(a["moves"]):  # 타석 전 일: 도루·견제사·폭투
            if el < dur:
                return {"name": "pre", "k": k, "e": el, "i": 0, "u": 0.0}
            el -= dur
        if a["play"] is None:
            return {"name": "done", "i": 0, "u": 0.0}
        n = len(a["seq"])
        play = a["play"]
        batted = play.batted
        pitch_end = (n - 0.5) * PITCH_MS if batted else n * PITCH_MS
        flight_end = pitch_end + (a["flight_ms"] if batted else 0)
        run_start = flight_end if play.kind == "fly_out" else pitch_end  # 뜬공은 잡은 뒤 태그업
        end = max(flight_end + RESULT_MS, run_start + a["run_ms"] + RUN_HOLD_MS)
        e = el - run_start
        if el < pitch_end:
            i = min(n - 1, int(el // PITCH_MS))
            return {"name": "pitch", "i": i, "u": (el - i * PITCH_MS) / PITCH_MS, "e": e}
        if el < flight_end:
            return {"name": "flight", "i": n - 1, "u": 1.0, "t": (el - pitch_end) / a["flight_ms"], "e": e}
        if el < end:
            return {"name": "result", "i": n - 1, "u": 1.0, "t": (el - flight_end) / (end - flight_end), "e": e}
        return {"name": "done", "i": n - 1, "u": 1.0}

    def _scene(self) -> SimpleNamespace:
        """화면에 그릴 상황. 연출 중에는 타석 시작 때 상황을 보여 주고, 결과가 뜰 때 실제 상황으로 바꾼다."""
        g = self.game
        sc = SimpleNamespace(away=g.away, home=g.home, is_over=g.is_over, balls=0, strikes=0, call="",
                             phase=None, play=None)
        if self.anim is None:
            nb = g.batting.lineup[g.batting.order_idx]
            p = g.fielding.pitcher
            sc.__dict__.update(stats=g.stats, batting_idx=g.batting_idx, label=g.inning_label(), batting=g.batting,
                               fielding=g.fielding, outs=g.outs, bases=g.bases, pitcher=p,
                               pitcher_line=g.pitching_lines.get(p), batter=nb, batter_line=g.batting_lines.get(nb),
                               order_no=g.batting.order_idx + 1)
            return sc
        a, play = self.anim, self.anim["play"]
        ph = self._phase()
        sc.movers = []
        if ph["name"] == "pre" or play is None:
            return self._pre_scene(sc, ph)
        bi = 0 if play.top else 1
        teams = (g.away, g.home)
        lineup = teams[bi].lineup
        sc.__dict__.update(is_over=False, batting_idx=bi, label=f"{play.inning}회{'초' if play.top else '말'}",
                           batting=teams[bi], fielding=teams[1 - bi], pitcher=play.pitcher, batter=play.batter,
                           order_no=lineup.index(play.batter) + 1 if play.batter in lineup else 0,
                           phase=ph, play=play)
        i, u = ph["i"], ph["u"]
        shown = i + (1 if u >= 0.5 else 0)  # 판정이 나온 공 개수
        if shown:
            sc.balls, sc.strikes = a["counts"][shown - 1]
            sc.call = CALL_KO[a["seq"][shown - 1]]
        sc.bases, sc.movers = self._run_state(a["runs"], ph["e"], self._field_points())
        run_outs = sum(run.out for run in a["runs"])
        outs_done, home_done = self._run_counts(a["runs"], ph["e"])
        if ph["name"] in ("pitch", "flight"):
            sc.stats = list(play.stats)
            sc.stats[bi] = self._with_runs(play.stats[bi], home_done, play.inning)
            sc.outs = min(3, play.outs + outs_done)
            sc.pitcher_line = replace(play.pitcher_line, pitches=play.pitcher_line.pitches + shown)
            sc.batter_line = play.batter_line
            return sc
        changed = (g.inning, g.top) != (play.inning, play.top)
        stats = list(g.stats)
        if changed and not g.is_over:  # 다음 공격 이닝 칸은 아직 보여 주지 않는다
            o = g.stats[1 - bi]
            stats[1 - bi] = SimpleNamespace(line=o.line[:-1], runs=o.runs, hits=o.hits, errors=o.errors)
        # 점수와 아웃은 주자가 홈을 밟거나 아웃되는 순간에 맞춘다
        late = max(0, stats[bi].runs - (play.stats[bi].runs + home_done))
        if late:
            stats[bi] = self._with_runs(stats[bi], -late, play.inning)
        sc.stats = stats
        final = 3 if changed else min(3, g.outs)
        sc.outs = max(play.outs, final - (run_outs - outs_done))
        sc.pitcher_line = g.pitching_lines.get(play.pitcher)
        sc.batter_line = g.batting_lines.get(play.batter)
        return sc

    def _pre_scene(self, sc: SimpleNamespace, ph: dict) -> SimpleNamespace:
        """타석 전 일(도루 등)을 보여 주는 동안의 상황. 끝난 뒤(타석 없이 이닝이 끝났을 때)는 마지막 일의 결과."""
        g = self.game
        moves = self.anim["moves"]
        k = ph.get("k", len(moves) - 1)
        m, runs, _ = moves[k]
        e = ph.get("e", 10 ** 6)
        arrived = e >= self._run_ms(runs)
        bi = 0 if m.top else 1
        teams = (g.away, g.home)
        lineup = teams[bi].lineup
        sc.bases, sc.movers = self._run_state(runs, e, self._field_points())
        stats = list(m.stats)
        stats[bi] = self._with_runs(m.stats[bi], self._run_counts(runs, e)[1], m.inning)
        # 카드 기록: 일어나기 전 것을 보여 주고, 끝나면 그다음 일(또는 타석) 직전 것으로 바꾼다
        p_line, b_line = m.pitcher_line, m.batter_line
        if arrived:
            play = self.anim["play"]
            if k + 1 < len(moves):
                p_line, b_line = moves[k + 1][0].pitcher_line, moves[k + 1][0].batter_line
            elif play is not None:
                p_line = play.pitcher_line if play.pitcher is m.pitcher else g.pitching_lines.get(m.pitcher)
                b_line = play.batter_line if play.batter is m.batter else g.batting_lines.get(m.batter)
            else:
                p_line, b_line = g.pitching_lines.get(m.pitcher), g.batting_lines.get(m.batter)
        sc.__dict__.update(is_over=False, batting_idx=bi, label=f"{m.inning}회{'초' if m.top else '말'}",
                           batting=teams[bi], fielding=teams[1 - bi], pitcher=m.pitcher, batter=m.batter,
                           order_no=lineup.index(m.batter) + 1 if m.batter in lineup else 0, phase=ph,
                           stats=stats, outs=min(3, m.outs_after if arrived else m.outs),
                           pitcher_line=p_line, batter_line=b_line, move=m if arrived else None, move_runs=runs)
        return sc

    # ---------- 그리기 ----------

    def draw(self, s: pygame.Surface) -> None:
        if self.title is not None:
            self._draw_title(s)
            self._draw_busy(s)
            return
        if self.picking:
            self._draw_star(s)
            return
        if self.desk is not None and not self.watching and self.trade is not None:
            self._draw_trade(s)  # 시즌 중 트레이드 (마감일까지)
            return
        if self.desk is not None and not self.watching:
            self._draw_desk(s)
            if self.popup is not None and self.busy is None:
                self._draw_popup(s)
            self._draw_busy(s)
            return
        if self.hall:
            if self.staff is not None:
                self._draw_staff(s)
            elif self.worker is not None:
                self._draw_wait(s)  # 작업 스레드가 선수단을 바꾸는 중이라 시상식 화면을 그리지 않는다
            elif self.trade is not None:
                self._draw_trade(s)
            elif self.stove is not None:
                self._draw_stove(s)
            else:
                self._draw_hall(s)
            if self.popup is not None and self.busy is None:
                self._draw_popup(s)
            self._draw_busy(s)
            return
        self.sc = self._scene()
        s.fill(BG)
        self._draw_top(s)
        self._draw_linescore(s)
        if self.sc.is_over and not self._rain_hold():
            self._draw_box(s)  # 경기가 끝나면 점수판 아래를 선수별 기록으로
        else:
            self._draw_field(s)
            self._draw_rain(s)
            self._draw_cards(s)
            self._draw_feed(s, self.feed_rect)
        if self.orders is not None:
            self._draw_orders(s)
        self._draw_buttons(s)

    def _draw_busy(self, s: pygame.Surface) -> None:
        if self.busy is None:
            return
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 160))
        s.blit(shade, (0, 0))
        self._pill(s, self.busy[1], (W // 2, H // 2), BG, ACCENT, self.f_big)
        self.busy_shown = True

    # ---------- 비 ----------

    def _rain_hold(self) -> bool:
        """비로 멈춘 직후 그라운드에 비를 보여 주는 중인지."""
        return self.rain_from is not None and self.now - self.rain_from < RAIN_HOLD_MS

    def _rain_level(self) -> int:
        """0 맑음, 1 가랑비(멈추기 한 이닝 전부터), 2 굵은 비(멈춘 뒤)."""
        g = self.game
        if g.called and g.is_over and self.anim is None:
            return 2
        if g.rain_after is None or g.is_over:
            return 0
        half = (g.inning - 1) * 2 + (0 if g.top else 1)  # 지금 반 이닝 (0부터)
        return 1 if half >= g.rain_after - 2 else 0

    def _draw_rain(self, s: pygame.Surface) -> None:
        level = self._rain_level()
        if not level:
            return
        area = FIELD_AREA
        heavy = level == 2
        layer = pygame.Surface(area.size, pygame.SRCALPHA)
        if heavy:
            layer.fill((10, 16, 28, 90))  # 하늘이 어두워진다
        n, w, h = RAIN_STREAKS[heavy], area.width, area.height
        speed = 0.9 if heavy else 0.6  # 1ms에 내려오는 픽셀
        length = 14 if heavy else 9
        for i in range(n):
            x0 = (i * 97 + (i * i) % 53) % (w + 40) - 20
            y = (i * 61 + self.now * speed) % (h + length) - length
            x = x0 - y * 0.25  # 바람에 비스듬히
            pygame.draw.aaline(layer, (190, 210, 235, 150 if heavy else 110), (x, y), (x - length * 0.25, y + length))
        s.blit(layer, area.topleft)
        if heavy:
            g = self.game
            text = "☂ 서스펜디드 · 나중에 이어서" if g.suspended else f"☂ {g.called}"
            self._banner_text(s, text, TEXT, (52, 84, 128))

    def _draw_top(self, s: pygame.Surface) -> None:
        g = self.sc
        title = self.f_title.render("낫아웃", True, ACCENT)
        s.blit(title, (16, 12))
        sub = self.f_tiny.render(self._top_sub(), True, DIM)
        s.blit(sub, (16 + title.get_width() + 8, 20))
        label = (("경기 중단" if self.game.suspended else "경기 종료") if g.is_over
                 else f"{g.label} · {g.batting.short} 공격")
        chip = self.f_mid_b.render(label, True, BG)
        r = chip.get_rect()
        r.inflate_ip(20, 8)
        r.topright = (W - 16, 12)
        pygame.draw.rect(s, OUT_OFF if g.is_over else ACCENT, r, border_radius=r.height // 2)
        s.blit(chip, chip.get_rect(center=r.center))

    def _top_sub(self) -> str:
        """맨 위 제목 옆 작은 글씨: 포스트시즌이면 시리즈와 몇 차전, 아니면 구장 이름과 돔·야외."""
        post = self.season.postseason if self.season is not None else None
        if post is not None and post.series:
            s = post.series[-1]
            return f"{s.name} {s.game_no}차전"  # 보고 있는 경기는 다음 경기를 꺼낼 때 시리즈에 들어간다
        park = self.game.park
        return f"{park.name} · {'돔' if park.dome else '야외'}"

    def _draw_linescore(self, s: pygame.Surface) -> None:
        g = self.sc
        area = pygame.Rect(16, LINE_Y, W - 32, LINE_H)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        n = max(9, len(g.stats[0].line), len(g.stats[1].line))
        name_w, rhe_w = 70, 28  # 이름 칸: 네 글자 팀 이름(블레이즈)까지
        inn_x = area.x + 10 + name_w
        inn_w = (area.right - 10 - 3 * rhe_w - inn_x) / n
        rhe_x = area.right - 10 - 3 * rhe_w
        head_y = area.y + 8

        def center_text(txt, font, color, x, y, w):
            t = font.render(txt, True, color)
            s.blit(t, (x + (w - t.get_width()) / 2, y))

        for i in range(n):
            center_text(str(i + 1), self.f_tiny, DIM, inn_x + i * inn_w, head_y, inn_w)
        for j, lab in enumerate("RHE"):
            center_text(lab, self.f_tiny, DIM, rhe_x + j * rhe_w, head_y, rhe_w)

        cur = len(g.stats[g.batting_idx].line) - 1  # 지금 공격 중인 이닝 칸
        for row, team in enumerate((g.away, g.home)):
            y = area.y + 28 + row * 26
            st = g.stats[row]
            active = not g.is_over and row == g.batting_idx
            if active:
                hl = pygame.Rect(inn_x + cur * inn_w, y - 2, inn_w, 22)
                pygame.draw.rect(s, CARD, hl, border_radius=5)
            pygame.draw.circle(s, pygame.Color(team.color), (area.x + 16, y + 9), 5)
            s.blit(self.f_mid_b.render(team.short, True, TEXT if active else DIM), (area.x + 26, y))
            for i in range(n):
                if i < len(st.line):
                    txt, color = str(st.line[i]), (ACCENT if st.line[i] else TEXT)
                elif row == 1 and g.is_over and i == len(st.line) and i < n and not self.game.called:
                    txt, color = "X", DIM  # 9회말 공격 없이 끝남 (비로 멈춘 경기는 빈칸)
                else:
                    continue
                center_text(txt, self.f_mid, color, inn_x + i * inn_w, y + 1, inn_w)
            for j, val in enumerate((st.runs, st.hits, st.errors)):
                font = self.f_mid_b if j == 0 else self.f_mid
                center_text(str(val), font, TEXT, rhe_x + j * rhe_w, y + 1, rhe_w)

    def _pill(self, s: pygame.Surface, text: str, center: tuple[int, int], fg, bg, font=None) -> pygame.Rect:
        font = font or self.f_small
        t = font.render(text, True, fg)
        r = t.get_rect(center=center).inflate(12, 6)
        r.clamp_ip(pygame.Rect(20, 0, W - 40, H))
        pygame.draw.rect(s, bg, r, border_radius=r.height // 2)
        s.blit(t, t.get_rect(center=r.center))
        return r

    def _mover_spot(self, x: int, y: int, text: str, leg: int, taken: list[pygame.Rect]) -> tuple[int, int]:
        """달리는 주자 이름표 자리. 다른 이름표(투수·타자·주자)와 겹치지 않는 첫 자리를 고른다.
        홈→1루는 오른쪽, 3루→홈은 왼쪽(길 바깥쪽)을 먼저, 나머지는 머리 위를 먼저 본다."""
        w, h = self.f_tiny.size(text)
        w, h = w + 12, h + 6
        up, down = (x, y - 16), (x, y + 16)
        right, left = (x + w // 2 + 10, y), (x - w // 2 - 10, y)
        order = {0: (right, up, down, left), 3: (left, up, down, right), 2: (up, left, right, down)}.get(
            leg, (up, right, left, down))
        inside = FIELD_AREA.inflate(-8, -8)
        for c in order:
            r = pygame.Rect(0, 0, w, h)
            r.center = c
            if inside.contains(r) and r.collidelist(taken) < 0:
                return c
        return order[0]

    def _banner_box(self, text: str) -> tuple[pygame.Rect, object]:
        """결과 배너 자리와 글꼴. 길면 B·S·O 칸 오른쪽으로 밀고, 그래도 넘치면 글씨를 줄인다."""
        area = FIELD_AREA
        lo, hi = area.x + 8 + 74 + 6, area.right - 8
        for font in (self.f_big, self.f_mid_b, self.f_tiny):
            w, h = font.size(text)
            r = pygame.Rect(0, 0, w + 28, h + 14)
            r.center = (area.centerx, area.y + 42)  # 담장 바로 아래 (주자·수비수를 덜 가린다)
            if r.left < lo:
                r.left = lo
            if r.right <= hi:
                break
        return r, font

    def _field_geometry(self, area: pygame.Rect) -> dict:
        cx = area.centerx
        hy = area.bottom - 26
        d = 54  # 홈에서 1·3루까지 가로·세로 거리 (베이스 사이 거리 = d * 1.41)
        return {
            "home": (cx, hy), "mound": (cx, hy - d),
            "bases": [(cx + d, hy - d), (cx, hy - 2 * d), (cx - d, hy - d)],  # 1, 2, 3루
            "d": d,
            # 외야 담장: 파울 폴 쪽은 짧고 가운데가 깊다. 구장의 좌·중·우 거리만큼 기준 구장에서 늘이고 줄인다
            "fence": lambda t: 172 + 28 * math.cos(math.radians(t) * 2) + PX_PER_METER * self._fence_gap(t),
            "wall": WALL_PX + round(WALL_PX_PER_METER * ((self._park.wall if self._park else BASE_WALL) - BASE_WALL)),
        }

    def _fence_gap(self, t: float) -> float:
        """angle t도 방향 담장이 기준 구장보다 먼 거리 (m)."""
        park = self._park
        if park is None:
            return 0.0
        corner = park.left if t < 0 else park.right
        c = math.cos(math.radians(t) * 2)
        here = corner + (park.center - corner) * c
        return here - (BASE_CORNER + (BASE_CENTER - BASE_CORNER) * c)

    def _fan(self, geo: dict, extra: float = 0, scale: float = 1.0, steps: int = 48) -> list[tuple[float, float]]:
        """홈을 꼭짓점으로 하는 페어 지역 부채꼴 (각도 -45~45도)."""
        hx, hy = geo["home"]
        pts = [(hx, hy)]
        for i in range(steps + 1):
            t = -45 + 90 * i / steps
            r = geo["fence"](t) * scale + extra
            a = math.radians(t)
            pts.append((hx + r * math.sin(a), hy - r * math.cos(a)))
        return pts

    def _build_field_bg(self, area: pygame.Rect) -> pygame.Surface:
        """선수와 상관없는 그라운드 배경. 한 번만 그려 둔다."""
        surf = pygame.Surface(area.size)  # 불투명하게 그려야 안티앨리어싱 가장자리가 어두워지지 않는다
        geo = self._field_geometry(pygame.Rect(0, 0, *area.size))
        hx, hy = geo["home"]
        d = geo["d"]

        def poly(pts, color):
            pts = [(round(x), round(y)) for x, y in pts]
            gfxdraw.filled_polygon(surf, pts, color)
            gfxdraw.aapolygon(surf, pts, color)

        def disc(c, r, color):
            gfxdraw.filled_circle(surf, round(c[0]), round(c[1]), r, color)
            gfxdraw.aacircle(surf, round(c[0]), round(c[1]), r, color)

        # 관중석과 파울 지역. 야외 구장은 담장 바깥까지 초록, 돔은 담장 바깥을 지붕 색으로
        park = self._park
        dome = park is not None and park.dome
        surf.fill(DOME_ROOF if dome else FOUL_GRASS)
        fan_out = self._fan(geo, extra=14)
        foul = [(fan_out[1][0] - 40, hy + 40)] + fan_out[1:] + [(fan_out[-1][0] + 40, hy + 40)]
        poly(foul, FOUL_GRASS)
        if dome:
            pygame.draw.aalines(surf, DOME_RIM, False, fan_out[1:])
        # 워닝 트랙과 외야 잔디 (부채꼴 조각마다 깎은 결 무늬)
        poly(self._fan(geo), TRACK)
        hxf, hyf = geo["home"]

        def ring_pt(t, frac, extra=0.0):
            r = geo["fence"](t) * frac + extra
            ang = math.radians(t)
            return (hxf + r * math.sin(ang), hyf - r * math.cos(ang))

        wedges, rings = 10, (0.0, 0.42, 0.7, 1.0)
        for i in range(wedges):
            t0, t1 = -45 + 90 * i / wedges, -45 + 90 * (i + 1) / wedges
            ts = [t0 + (t1 - t0) * k / 6 for k in range(7)]
            for j in range(len(rings) - 1):
                f0, f1 = rings[j], rings[j + 1]
                ex = -7 if j == len(rings) - 2 else 0  # 바깥 고리는 트랙만큼 줄인다
                outer = [ring_pt(t, f1, ex) for t in ts]
                inner = [ring_pt(t, f0) for t in reversed(ts)] if f0 else [(hxf, hyf)]
                poly(outer + inner, GRASS_A if (i + j) % 2 == 0 else GRASS_B)
        # 외야 담장과 파울 폴
        wall = [ring_pt(-45 + 90 * k / 60, 1.0, 2) for k in range(61)]
        pygame.draw.lines(surf, WALL, False, [(round(x), round(y)) for x, y in wall], geo["wall"])
        pygame.draw.aalines(surf, WALL_TOP, False, [ring_pt(-45 + 90 * k / 60, 1.0, -1) for k in range(61)])
        # 내야 흙: 마운드를 중심으로 한 큰 호 + 홈 주변
        mx, my = geo["mound"]
        r_dirt = d * 1.42
        arc = []
        for i in range(73):
            a = math.radians(i * 5)
            x, y = mx + r_dirt * math.cos(a), my - r_dirt * math.sin(a)
            if abs(x - hx) <= hy - y:  # 페어 지역 안쪽만
                arc.append((x, y))
        arc.sort(key=lambda p: math.atan2(-(p[1] - hy), p[0] - hx))
        poly([(hx, hy)] + arc, DIRT)
        disc((hx, hy), round(d * 0.36), DIRT)
        # 내야 잔디 (베이스 길을 흙으로 남긴다)
        b1, b2, b3 = geo["bases"]
        inset = 7
        poly([(hx, hy - inset * 1.6), (b1[0] - inset * 1.6, b1[1]), (b2[0], b2[1] + inset * 1.6),
              (b3[0] + inset * 1.6, b3[1])], GRASS_A)
        # 마운드
        disc((mx, my), 9, DIRT)
        pygame.draw.rect(surf, BASE, (mx - 4, my - 1, 8, 2))
        # 파울 라인
        for sign in (1, -1):
            r = geo["fence"](45 * sign)
            end = (hx + sign * r * 0.7071, hy - r * 0.7071)
            pygame.draw.aaline(surf, LINE, (hx, hy), end)
            pygame.draw.line(surf, POLE, end, (end[0], end[1] - 9), 2)  # 파울 폴
        # 타석
        for sign in (1, -1):
            pygame.draw.rect(surf, LINE, (hx + sign * 10 - (8 if sign < 0 else 0), hy - 8, 8, 14), 1)
        if park is not None:
            # 담장 거리 (좌·중·우, m). 구장 이름은 맨 위 줄에 쓴다
            for t, dist in ((-40, park.left), (0, park.center), (40, park.right)):
                lab = self.f_tiny.render(f"{dist:g}", True, LINE)
                x, y = ring_pt(t, 1.0, -geo["wall"] - 12)
                surf.blit(lab, lab.get_rect(center=(round(x), round(y))))
        self._geo = geo
        # 둥근 모서리: 흰 둥근 사각형과 겹쳐 바깥을 투명하게
        out = pygame.Surface(area.size, pygame.SRCALPHA)
        pygame.draw.rect(out, (255, 255, 255, 255), out.get_rect(), border_radius=12)
        out.blit(surf, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        return out

    def _field_points(self) -> dict:
        """그라운드 위 주요 지점 (화면 좌표): 홈, 마운드, 1·2·3루, 수비 위치별 자리."""
        ox, oy = FIELD_AREA.topleft
        geo = self._geo
        hx, hy = geo["home"][0] + ox, geo["home"][1] + oy
        d = geo["d"]
        pts = {"home": (hx, hy), "mound": (geo["mound"][0] + ox, geo["mound"][1] + oy),
               "bases": [(x + ox, y + oy) for x, y in geo["bases"]], "C": (hx, hy - 16)}
        for pos, (fx, fy) in zip(("1B", "2B", "SS", "3B"), INFIELD_SPOTS):
            pts[pos] = (hx + fx * d, hy - fy * d)
        for pos, (t, frac) in zip(("LF", "CF", "RF"), OUTFIELD_SPOTS):
            pts[pos] = self._polar(t, frac)
        return pts

    def _polar(self, angle: float, frac: float) -> tuple[float, float]:
        """홈에서 angle도(−45 3루 선 ~ 45 1루 선), 그 방향 담장까지의 frac배 거리인 지점."""
        ox, oy = FIELD_AREA.topleft
        hx, hy = self._geo["home"][0] + ox, self._geo["home"][1] + oy
        r = self._geo["fence"](max(-45, min(45, angle))) * frac
        return (hx + r * math.sin(math.radians(angle)), hy - r * math.cos(math.radians(angle)))

    def _target(self, play) -> tuple[float, float] | None:
        """타구가 가는 곳. 아웃·실책은 처리한 수비수 자리, 안타·홈런은 엔진이 정한 방향과 거리."""
        if not play.batted:
            return None
        pts = self._field_points()
        rng = random.Random(play.seed + 0.25)
        if play.pos in pts and play.kind not in ("single", "double", "triple", "home_run"):
            x, y = pts[play.pos]
            return (x + rng.uniform(-6, 6), y + rng.uniform(-5, 5))
        return self._polar(*play.spot())

    def _draw_field(self, s: pygame.Surface) -> None:
        g = self.sc
        area = FIELD_AREA
        s.blit(self._field_bg, area.topleft)
        pts = self._field_points()
        home, mound, bases = pts["home"], pts["mound"], pts["bases"]
        ph, play = g.phase, g.play
        name = ph["name"] if ph else None

        # 수비수 (투수·포수 제외, 수비 팀 색). 공을 처리하는 수비수는 흰 테두리를 두껍게
        if not g.is_over:
            color = pygame.Color(g.fielding.color)
            for pos in ("1B", "2B", "SS", "3B", "LF", "CF", "RF"):
                p = (round(pts[pos][0]), round(pts[pos][1]))
                if play and play.pos == pos and name in ("flight", "result") and play.kind not in (
                        "single", "double", "triple", "home_run"):
                    gfxdraw.filled_circle(s, *p, 8, (255, 255, 255, 90))
                gfxdraw.filled_circle(s, *p, 4, color)
                gfxdraw.aacircle(s, *p, 4, BASE)

        # 베이스와 주자
        for (bx, by), runner in zip(bases, g.bases):
            bx, by = round(bx), round(by)
            on = runner is not None and not g.is_over
            if on:
                gfxdraw.filled_circle(s, bx, by, 11, (255, 196, 61, 70))
            sq = 6
            q = [(bx, by - sq), (bx + sq, by), (bx, by + sq), (bx - sq, by)]
            gfxdraw.filled_polygon(s, q, RUNNER if on else BASE)
            gfxdraw.aapolygon(s, q, RUNNER if on else BASE)
        hx, hy = round(home[0]), round(home[1])
        pygame.draw.polygon(s, BASE, [(hx - 5, hy - 4), (hx + 5, hy - 4), (hx + 5, hy + 1), (hx, hy + 6), (hx - 5, hy + 1)])

        # 결과 배너 (그리는 것은 맨 나중). 자리를 먼저 정해 판정 표시와 겹치면 판정을 감춘다
        banner = None
        if name == "pre" or (ph and play is None):
            m = getattr(g, "move", None)
            if m is not None:
                bad = "실패" in m.label or "아웃" in m.label or m.label == "견제사"
                good = "성공" in m.label
                bg, fg = (OUT_ON, TEXT) if bad else (ACCENT, BG) if good else (BALL_ON, BG)
                banner = (m.label + (f"  {len(m.scored)}점!" if m.scored else ""), fg, bg)
        elif name == "result":
            banner = self._banner_look(play)
        banner_rect = self._banner_box(banner[0])[0] if banner else None
        self._draw_count(s, area, g, banner_rect)

        # 주자 이름 (1·3루는 베이스 바깥쪽 아래, 2루는 위)
        offsets = ((30, 17), (0, -18), (-30, 17))
        taken = []  # 이미 놓은 이름표 (달리는 주자 이름표가 피해 간다)
        for (bx, by), (dx, dy), runner in zip(bases, offsets, g.bases):
            if runner is not None:
                taken.append(self._pill(s, runner.name, (round(bx + dx), round(by + dy)), BG, RUNNER))

        p = g.pitcher
        taken.append(self._pill(s, p.name, (round(mound[0]), round(mound[1] + 18)), TEXT,
                                (16, 44, 30), self.f_tiny))
        nb = g.batter
        side = nb.side_against(p.throws)
        # 타자는 치는 타석 쪽에 이름을 둔다 (우타 = 홈의 왼쪽)
        bx = hx - 52 if side == "R" else hx + 52
        ran = name in ("flight", "result") and any(run.frm == 0 for run in self.anim["runs"])
        if not ran:  # 뛰어나간 타자는 주자로 그린다
            taken.append(self._pill(s, nb.name, (bx, hy + 2), BG, BASE))

        # 달리는 주자: 점과 이름. 아웃되면 빨간색. 이름표는 다른 이름표를 피해 놓는다
        movers = [(round(x), round(y), f"{nm} 아웃" if out else nm, out, leg)
                  for x, y, nm, out, leg in getattr(g, "movers", [])]
        for x, y, _, out, _ in movers:
            gfxdraw.filled_circle(s, x, y, 6, OUT_ON if out else RUNNER)
            gfxdraw.aacircle(s, x, y, 6, BG)
        taken += [pygame.Rect(x - 7, y - 7, 14, 14) for x, y, _, _, _ in movers]
        for x, y, text, out, leg in sorted(movers, key=lambda v: not v[3]):  # 아웃 이름표 먼저
            spot = self._mover_spot(x, y, text, leg, taken)
            taken.append(self._pill(s, text, spot, TEXT if out else BG, OUT_ON if out else RUNNER, self.f_tiny))

        s.set_clip(area)  # 담장을 넘어간 공이 점수판 위로 나가지 않게
        if name == "pre":
            self._draw_throw(s, ph, pts, getattr(g, "move_runs", []))
        elif ph and play is not None:
            self._draw_ball(s, ph, pts)
        s.set_clip(None)
        if banner:
            self._banner_text(s, *banner)

    def _draw_count(self, s: pygame.Surface, area: pygame.Rect, g, banner_rect: pygame.Rect | None = None) -> None:
        """왼쪽 위 B·S·O 표시와 오른쪽 위 방금 던진 공의 판정."""
        box = pygame.Rect(area.x + 8, area.y + 8, 74, 58)
        pygame.draw.rect(s, (16, 40, 28), box, border_radius=8)
        rows = (("B", min(g.balls, 3), 3, BALL_ON), ("S", min(g.strikes, 2), 2, STRIKE_ON),
                ("O", 0 if g.is_over else min(g.outs, 2), 2, OUT_ON))
        for k, (lab, on, slots, color) in enumerate(rows):
            y = box.y + 11 + k * 18
            s.blit(self.f_small.render(lab, True, TEXT), (box.x + 8, y - 9))
            for i in range(slots):
                pygame.draw.circle(s, color if i < on else OUT_OFF, (box.x + 28 + i * 16, y), 5)
        if g.call and g.phase and g.phase["name"] in ("pitch", "flight", "result"):
            shown = g.phase["i"] + (1 if g.phase["u"] >= 0.5 else 0)
            txt = f"{shown}구 {g.call}"
            t = self.f_mid_b.render(txt, True, BG)
            r = t.get_rect().inflate(16, 8)
            r.topright = (area.right - 8, area.y + 8)
            if banner_rect is not None and r.colliderect(banner_rect.inflate(8, 0)):
                return  # 긴 결과 배너에 자리를 내준다
            pygame.draw.rect(s, STRIKE_ON if g.call != "볼" else BALL_ON, r, border_radius=r.height // 2)
            s.blit(t, t.get_rect(center=r.center))

    def _draw_ball(self, s: pygame.Surface, ph: dict, pts: dict) -> None:
        a = self.anim
        home, mound = pts["home"], pts["mound"]
        name = ph["name"]
        if name == "pitch" and ph["u"] < 0.5:
            # 투수가 던진 공이 홈으로 (볼은 조금 빗나간다)
            u = ph["u"] / 0.5
            miss = 9 if a["seq"][ph["i"]] in (BALL, HIT_BY_PITCH) else 0
            side = 1 if ph["i"] % 2 else -1
            x = mound[0] + (home[0] + side * miss - mound[0]) * u
            y = mound[1] + 6 + (home[1] - 6 - mound[1] - 6) * u
            self._ball(s, (x, y), 2.5 + u)
            return
        target = a["target"]
        if target is None or name not in ("flight", "result"):
            return
        play = a["play"]
        t = ph["t"] if name == "flight" else 1.0
        if name == "result" and play.kind == "home_run":
            return  # 담장을 넘어갔다
        if name == "result" and play.grounder:
            # 땅볼을 잡은 수비수가 베이스로 던진다 (병살은 앞 주자 베이스를 거쳐 1루로)
            path = [pts["home"], *pts["bases"], pts["home"]]
            src, t0 = target, a["flight_ms"]
            for run in sorted((x for x in a["runs"] if x.out and x.dur is not None), key=lambda x: x.dur):
                dst = path[min(4, math.ceil(run.to))]
                if ph["e"] < run.dur:
                    u = max(0.0, (ph["e"] - t0) / (run.dur - t0))
                    self._ball(s, (src[0] + (dst[0] - src[0]) * u, src[1] + (dst[1] - src[1]) * u), 3)
                    return
                src, t0 = dst, run.dur
            if src is not target:
                self._ball(s, src, 3)
                return
        kind = a["flight"]
        ease = 1 - (1 - t) ** 2 if kind == "ground" else t
        x = home[0] + (target[0] - home[0]) * ease
        y = home[1] - 8 + (target[1] - home[1] + 8) * ease
        peak = {"ground": 0, "line": 16, "fly": 46, "home_run": 70}[kind]
        h = peak * 4 * t * (1 - t)
        if kind == "ground":
            h = abs(math.sin(t * math.pi * 3)) * 6 * (1 - t)
        # 지나온 길 (희미하게)
        for k in range(1, 6):
            tt = max(0.0, t - k * 0.05)
            e = 1 - (1 - tt) ** 2 if kind == "ground" else tt
            px = home[0] + (target[0] - home[0]) * e
            py = home[1] - 8 + (target[1] - home[1] + 8) * e
            hh = abs(math.sin(tt * math.pi * 3)) * 6 * (1 - tt) if kind == "ground" else peak * 4 * tt * (1 - tt)
            gfxdraw.filled_circle(s, round(px), round(py - hh), 2, (255, 255, 255, 120 - k * 20))
        gfxdraw.filled_ellipse(s, round(x), round(y + 1), 4, 2, (0, 0, 0, 90))  # 그림자
        self._ball(s, (x, y - h), 3.5 + h / 30)

    def _ball(self, s: pygame.Surface, p: tuple[float, float], r: float) -> None:
        x, y, r = round(p[0]), round(p[1]), max(2, round(r))
        gfxdraw.filled_circle(s, x, y, r, (255, 255, 255))
        gfxdraw.aacircle(s, x, y, r, (200, 200, 200))

    def _banner_look(self, play) -> tuple[str, tuple, tuple]:
        """타석 결과 배너의 (글, 글자색, 바탕색)."""
        k = play.kind
        if k in ("single", "double", "triple", "home_run") or play.label.startswith("끝내기") or play.label == "번트 안타":
            bg, fg = ACCENT, BG
        elif k in ("strikeout",):
            bg, fg = OUT_ON, TEXT
        elif k in ("walk", "hit_by_pitch"):
            bg, fg = BALL_ON, BG
        elif k in ("error", "dropped_third"):
            bg, fg = CHANGE, BG
        else:
            bg, fg = BASE, BG
        return play.label + (f"  {play.runs}점!" if play.runs else ""), fg, bg

    def _banner_text(self, s: pygame.Surface, text: str, fg, bg) -> None:
        """결과를 그라운드 위에 크게 띄운다."""
        r, font = self._banner_box(text)
        t = font.render(text, True, fg)
        pygame.draw.rect(s, bg, r, border_radius=r.height // 2)
        s.blit(t, t.get_rect(center=r.center))

    def _draw_throw(self, s: pygame.Surface, ph: dict, pts: dict, runs: list) -> None:
        """타석 전 아웃(견제사·도루 실패)의 송구: 견제는 투수가, 도루는 포수가 던진다."""
        path = [pts["home"], *pts["bases"], pts["home"]]
        for run in runs:
            end = self._run_end(run)
            if not run.out or ph["e"] >= end:
                continue
            base = path[min(4, math.ceil(run.to))]
            src = pts["mound"] if run.to == run.frm or run.to > 3 else pts["home"]
            start = 0.0 if run.to == run.frm else end * 0.35  # 포수는 공을 받은 뒤 던진다
            if ph["e"] < start:
                continue
            u = (ph["e"] - start) / (end - start)
            self._ball(s, (src[0] + (base[0] - src[0]) * u, src[1] + (base[1] - src[1]) * u), 3)

    def _draw_cards(self, s: pygame.Surface) -> None:
        g = self.sc
        w = (W - 32 - 8) // 2
        left = pygame.Rect(16, CARD_Y, w, CARD_H)
        right = pygame.Rect(left.right + 8, CARD_Y, w, CARD_H)
        for r in (left, right):
            pygame.draw.rect(s, PANEL, r, border_radius=12)

        p = g.pitcher
        pl = g.pitcher_line
        role = ROLE_KO.get(p.role, p.role)
        p_line = f"{pl.innings}이닝 {pl.r}실점 {pl.k}K · {pl.pitches}구" if pl else ""
        self._card_text(s, left, f"투수 · {g.fielding.short} {role}", f"{p.name}", p_line,
                        tag=p.arm_label)

        nb = g.batter
        bl = g.batter_line
        side = {"R": "우타", "L": "좌타"}[nb.side_against(p.throws)]
        if bl and bl.pa:
            parts = [f"{bl.ab}타수 {bl.h}안타"]
            if bl.hr:
                parts.append(f"{bl.hr}홈런")
            if bl.rbi:
                parts.append(f"{bl.rbi}타점")
            if bl.bb + bl.hbp:
                parts.append(f"{bl.bb + bl.hbp}사구")
            b_line = " ".join(parts)
        else:
            b_line = "오늘 첫 타석"
        self._card_text(s, right, f"타자 · {g.order_no}번 {self._batter_role(nb, bl)}",
                        nb.name, b_line, tag=side)

    def _batter_role(self, b, bl) -> str:
        """타자 카드의 자리: 대타로 나와 첫 타석이면 '대타', 아니면 그 타순의 수비 위치."""
        g = self.sc
        if not g.order_no:
            return POS_KO.get(b.position, b.position)
        chain = self.game.lineage[g.batting_idx][g.order_no - 1]
        role = next((r for x, r in reversed(chain) if x is b), "")
        if role == "대타" and not (bl and bl.pa):
            return "대타"
        pos = g.batting.slot_positions[g.order_no - 1]
        return POS_KO.get(pos, pos)

    # ---------- 경기 뒤 선수별 기록 ----------

    def _box_batters(self, idx: int) -> list[tuple[str, object, str, bool]]:
        """(타순 표시, 타자, 그날 역할, 교체 선수 여부). 타순마다 선발 다음에 들어온 차례대로 둔다."""
        rows = []
        for i, chain in enumerate(self.game.lineage[idx]):
            for j, (b, role) in enumerate(chain):
                sub, _, pos = role.partition(" ")  # '대타 LF': 대타로 나와 좌익수 수비 → '타·좌익'
                label = f"{sub[1]}·{POS_SHORT.get(pos, pos)}" if pos else POS_SHORT.get(role, role)
                rows.append((str(i + 1) if j == 0 else "", b, label, j > 0))
        return rows

    def _draw_box(self, s: pygame.Surface) -> None:
        g = self.game
        area = pygame.Rect(16, FIELD_Y, W - 32, BTN_Y - 10 - FIELD_Y)
        self.box_rect = area
        pygame.draw.rect(s, PANEL, area, border_radius=12)

        # 결과와 승·패·세 (서스펜디드·강우 콜드처럼 길면 글씨를 줄인다)
        font = next((f for f in (self.f_big, self.f_mid_b) if f.size(g.result_text)[0] <= area.width - 24), self.f_tiny)
        t = font.render(g.result_text, True, ACCENT)
        s.blit(t, (area.centerx - t.get_width() // 2, area.y + 12))
        dec = "   ".join(f"{lab} {p.name}" for lab, p in (("승", g.winning_pitcher), ("패", g.losing_pitcher),
                                                         ("세", g.save_pitcher)) if p is not None)
        if self.star is not None and self.star.mvp is not None:
            k = self.star.mvp
            dec = f"MVP {k.player.name} ({k.team.short}) · {self.star.mvp_line}"
        if dec:
            d = self.f_small.render(dec, True, TEXT)
            s.blit(d, (area.centerx - d.get_width() // 2, area.y + 40))

        # 탭: 원정 / 홈 / 중계
        labels = (g.away.short, g.home.short, "중계")
        tw = (area.width - 24 - 16) // 3
        self.tab_rects = []
        for i, lab in enumerate(labels):
            r = pygame.Rect(area.x + 12 + i * (tw + 8), area.y + 66, tw, 32)
            self.tab_rects.append(r)
            on = i == self.box_tab
            pygame.draw.rect(s, BTN if on else CARD, r, border_radius=10)
            if i < 2:
                pygame.draw.circle(s, pygame.Color((g.away, g.home)[i].color), (r.x + 14, r.centery), 4)
            lt = self.f_mid_b.render(lab, True, TEXT)
            s.blit(lt, lt.get_rect(center=r.center))

        body = pygame.Rect(area.x, area.y + 106, area.width, area.bottom - area.y - 112)
        if self.box_tab == 2:
            self._draw_feed(s, body, panel=False)
            return
        self._draw_box_table(s, body, self.box_tab)

    def _draw_box_table(self, s: pygame.Surface, body: pygame.Rect, idx: int) -> None:
        g = self.game
        name_w, col_w, row_h = 112, 33, 22
        x0 = body.x + 10
        rows: list[tuple] = [("head", "타자", ("타수", "안타", "홈런", "타점", "득점", "4사", "삼진"))]
        for no, b, role, sub in self._box_batters(idx):
            bl = g.batting_lines[b]
            rows.append(("bat", no, b, role, sub, (bl.ab, bl.h, bl.hr, bl.rbi, bl.r, bl.bb + bl.hbp, bl.k)))
        rows.append(("gap",))
        rows.append(("head", "투수", ("이닝", "투구", "안타", "실점", "자책", "볼넷", "삼진")))
        for p in g.pitchers_used[idx]:
            pl = g.pitching_lines[p]
            mark = "승" if pl.wins else "패" if pl.losses else "세" if pl.saves else "홀" if pl.holds else ""
            rows.append(("pit", p, mark, (pl.innings, pl.pitches, pl.h, pl.r, pl.er, pl.bb, pl.k)))

        visible = (body.height) // row_h
        self.box_scroll = max(0, min(self.box_scroll, len(rows) - visible))
        prev = s.get_clip()
        s.set_clip(body)
        y = body.y
        for row in rows[self.box_scroll:self.box_scroll + visible + 1]:
            kind = row[0]
            if kind == "gap":
                y += row_h // 2
                continue
            if kind == "head":
                s.blit(self.f_small.render(row[1], True, ACCENT), (x0, y + 2))
                for j, lab in enumerate(row[2]):
                    t = self.f_tiny.render(lab, True, TEXT)
                    s.blit(t, (x0 + name_w + j * col_w + (col_w - t.get_width()) / 2, y + 4))
                pygame.draw.line(s, CARD, (x0, y + row_h - 1), (body.right - 10, y + row_h - 1))
            elif kind == "bat":
                _, no, b, pos, sub, vals = row
                s.blit(self.f_small.render(no, True, DIM), (x0, y + 2))
                nx = x0 + (26 if sub else 16)
                if sub:
                    s.blit(self.f_tiny.render("└", True, DIM), (x0 + 12, y + 3))
                nt = self.f_small.render(b.name, True, TEXT)
                s.blit(nt, (nx, y + 2))
                s.blit(self.f_tiny.render(pos, True, DIM), (nx + nt.get_width() + 5, y + 4))
                self._box_vals(s, vals, x0 + name_w, col_w, y, hot=(1, 2, 3))
            else:
                _, p, mark, vals = row
                nt = self.f_small.render(p.name, True, TEXT)
                s.blit(nt, (x0 + 16, y + 2))
                if mark:
                    s.blit(self.f_tiny.render(mark, True, ACCENT), (x0 + 16 + nt.get_width() + 5, y + 4))
                self._box_vals(s, vals, x0 + name_w, col_w, y, hot=(6,))
            y += row_h
        s.set_clip(prev)
        if self.box_scroll + visible < len(rows):
            self._pill(s, "▼ 아래로 더 있어요", (body.centerx, body.bottom - 10), BG, DIM, self.f_tiny)

    def _box_vals(self, s, vals, x, col_w, y, hot=()) -> None:
        for j, v in enumerate(vals):
            color = ACCENT if j in hot and v not in (0, "0") else TEXT
            t = self.f_small.render(str(v), True, color)
            s.blit(t, (x + j * col_w + (col_w - t.get_width()) / 2, y + 2))

    def _card_text(self, s, r: pygame.Rect, head: str, name: str, line: str, tag: str = "") -> None:
        s.blit(self.f_tiny.render(head, True, TEXT), (r.x + 12, r.y + 9))
        nt = self.f_big.render(name, True, TEXT)
        s.blit(nt, (r.x + 12, r.y + 26))
        if tag:
            tt = self.f_tiny.render(tag, True, ACCENT)
            if r.x + 12 + nt.get_width() + 6 + tt.get_width() <= r.right - 8:
                s.blit(tt, (r.x + 12 + nt.get_width() + 6, r.y + 32))
        lt = _wrap(line, self.f_small, r.width - 20)[0]
        s.blit(self.f_small.render(lt, True, TEXT), (r.x + 12, r.y + 54))

    def _feed_lines(self, width: int) -> list[tuple[str, str, tuple[int, int, int], bool]]:
        """(앞머리, 본문, 색, 새 문장 여부) 줄 목록. 앞머리는 [1회초 0사 1루] 같은 상황 표시."""
        key = (len(self.feed), self.latest_from)
        if key == self._cache_key:
            return self._lines_cache
        out = []
        for idx, entry in enumerate(self.feed):
            color = _entry_color(entry)
            new = idx >= self.latest_from
            prefix, body = "", entry.strip() if entry.lstrip().startswith("↳") else entry
            if entry.startswith("[") and "] " in entry:
                prefix, body = entry[1:].split("] ", 1)
                prefix = prefix.split(" ", 1)[1] if " " in prefix else prefix  # 이닝은 위에 있으니 뺀다
            pw = self.f_tiny.size(prefix)[0] + 8 if prefix else 0
            for i, line in enumerate(_wrap(body, self.f_small, width, width - pw)):
                out.append((prefix if i == 0 else "", line, color, new))
        self._lines_cache, self._cache_key = out, key
        return out

    def _draw_feed(self, s: pygame.Surface, area: pygame.Rect, panel: bool = True) -> None:
        if panel:
            pygame.draw.rect(s, PANEL, area, border_radius=12)
        inner_w = area.width - 32
        line_h = 22
        lines = self._feed_lines(inner_w)
        max_lines = (area.height - 16) // line_h
        self.scroll = max(0, min(self.scroll, len(lines) - max_lines))
        end = len(lines) - self.scroll
        visible = lines[max(0, end - max_lines):end]

        prev_clip = s.get_clip()
        s.set_clip(area)
        y = area.y + 8
        for prefix, line, color, new in visible:
            x = area.x + 18
            if new and self.scroll == 0 and not self.game.is_over:
                pygame.draw.rect(s, WHITE, (area.x + 8, y + 2, 3, line_h - 4))
            if prefix:
                t = self.f_tiny.render(prefix, True, DIM)
                s.blit(t, (x, y + 3))
                x += t.get_width() + 8
            s.blit(self.f_small.render(line, True, color), (x, y))
            y += line_h
        s.set_clip(prev_clip)

        if self.scroll:
            self._pill(s, f"▼ 최신으로 ({self.scroll}줄 위)", (area.centerx, area.bottom - 16), BG, DIM, self.f_tiny)

    def _draw_buttons(self, s: pygame.Surface) -> None:
        over = self.sc.is_over
        for rect, label, color in (
            (self.btn_next, ("돌아가기" if self.desk is not None else "이어서 보기" if self.game.suspended
                             else "명단 보기" if self.star else "포스트시즌" if self.season else "새 경기")
             if over else "다음 타석", BTN),
            (self.btn_inning, "이닝 끝", BTN_ALT),
            (self.btn_auto, "정지" if self.auto else "자동", OUT_ON if self.auto else BTN_ALT),
            *([(self.btn_order, "작전", BTN if self.orders is not None else (150, 104, 40))] if self.btn_order else []),
        ):
            if over and rect is not self.btn_next:
                color = (44, 52, 64)
            pygame.draw.rect(s, color, rect, border_radius=14)
            t = self.f_big.render(label, True, TEXT if not (over and rect is not self.btn_next) else FAINT)
            s.blit(t, t.get_rect(center=rect.center))

    # ---------- 올스타 선발 결과 ----------

    def _star_sides(self) -> tuple[str, str]:
        return self.star.away, self.star.home

    def _draw_star(self, s: pygame.Surface) -> None:
        star = self.star
        s.fill(BG)
        title = self.f_title.render("올스타전", True, ACCENT)
        s.blit(title, (16, 12))
        d = star.date
        sub = self.f_tiny.render(f"{star.year}년 {d.month}월 {d.day}일(토)", True, DIM)
        s.blit(sub, (16 + title.get_width() + 8, 20))
        played = star.game is not None and star.game.is_over
        chip = self.f_mid_b.render("경기 종료" if played else "선발 결과", True, BG)
        r = chip.get_rect().inflate(20, 8)
        r.topright = (W - 16, 12)
        pygame.draw.rect(s, OUT_OFF if played else ACCENT, r, border_radius=r.height // 2)
        s.blit(chip, chip.get_rect(center=r.center))

        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        self.box_rect = area
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        y = area.y + 12
        if played:  # 결과와 MVP
            t = self.f_big.render(star.result_text, True, ACCENT)
            s.blit(t, (area.centerx - t.get_width() // 2, y))
            y += 28
            if star.mvp:
                k = star.mvp
                line = f"MVP {k.player.name} ({k.side} · {k.team.short})"
                t = self.f_mid_b.render(line, True, TEXT)
                s.blit(t, (area.centerx - t.get_width() // 2, y))
                y += 22
                t = self.f_small.render(star.mvp_line, True, DIM)
                s.blit(t, (area.centerx - t.get_width() // 2, y))
                y += 26
        else:
            t = self.f_small.render("팬 투표 베스트 12와 감독 추천 12명. 성적은 전반기 기록", True, DIM)
            s.blit(t, (area.centerx - t.get_width() // 2, y))
            y += 26

        # 탭: 원정 군 / 홈 군
        sides = self._star_sides()
        tw = (area.width - 24 - 8) // 2
        self.tab_rects = []
        for i, side in enumerate(sides):
            tr = pygame.Rect(area.x + 12 + i * (tw + 8), y, tw, 32)
            self.tab_rects.append(tr)
            pygame.draw.rect(s, BTN if i == self.star_tab else CARD, tr, border_radius=10)
            pygame.draw.circle(s, pygame.Color(star.squads[side].color), (tr.x + 14, tr.centery), 4)
            home = " (홈)" if side == star.home else ""
            lt = self.f_mid_b.render(f"{side} 올스타{home}", True, TEXT)
            s.blit(lt, lt.get_rect(center=tr.center))
        y += 40
        side = sides[self.star_tab]
        boss, club = star.managers[side]
        t = self.f_small.render(f"감독 {boss} ({club})", True, DIM)
        s.blit(t, (area.x + 14, y))
        y += 26

        # 명단 (스크롤)
        body = pygame.Rect(area.x, y, area.width, area.bottom - 8 - y)
        rows: list[tuple] = []
        for kind, label in (("베스트", "팬 투표 베스트 12"), ("추천", "감독 추천")):
            rows.append(("head", label))
            rows += [("pick", k) for k in star.side_picks(side) if k.kind == kind]
        row_h = 24
        visible = body.height // row_h
        self.star_scroll = max(0, min(self.star_scroll, len(rows) - visible))
        prev = s.get_clip()
        s.set_clip(body)
        ry = body.y
        x0 = body.x + 14
        for row in rows[self.star_scroll:self.star_scroll + visible + 1]:
            if row[0] == "head":
                s.blit(self.f_small.render(row[1], True, ACCENT), (x0, ry + 3))
                pygame.draw.line(s, CARD, (x0, ry + row_h - 1), (body.right - 14, ry + row_h - 1))
            else:
                k = row[1]
                mvp = star.mvp is k
                s.blit(self.f_tiny.render(_star_pos(k.pos), True, DIM), (x0, ry + 5))
                nt = self.f_small.render(k.player.name, True, ACCENT if mvp else TEXT)
                s.blit(nt, (x0 + 44, ry + 3))
                tag = k.team.short + (" MVP" if mvp else "")
                s.blit(self.f_tiny.render(tag, True, ACCENT if mvp else DIM), (x0 + 48 + nt.get_width(), ry + 5))
                st = self.f_tiny.render(k.short, True, TEXT)
                s.blit(st, (body.right - 14 - st.get_width(), ry + 5))
            ry += row_h
        s.set_clip(prev)
        if self.star_scroll + visible < len(rows):
            self._pill(s, "▼ 아래로 더 있어요", (body.centerx, body.bottom - 10), BG, DIM, self.f_tiny)

        # 버튼: 경기 시작 (끝났으면 기록 보기)
        label = "기록 보기" if star.game is not None else "경기 시작"
        wide = pygame.Rect(16, BTN_Y, W - 32, BTN_H)
        pygame.draw.rect(s, BTN, wide, border_radius=14)
        t = self.f_big.render(label, True, TEXT)
        s.blit(t, t.get_rect(center=wide.center))
        self.star_btn = wide

    def _handle_star(self, ev: pygame.event.Event) -> bool:
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                return False
            if ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._start_star()
        elif ev.type == pygame.MOUSEWHEEL:
            self.star_scroll -= ev.y * 2
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.drag = (ev.pos[1], self.star_scroll, True)
            self.dragged = False
        elif ev.type == pygame.MOUSEMOTION and self.drag is not None:
            dy = ev.pos[1] - self.drag[0]
            if abs(dy) > DRAG_SLOP:
                self.dragged = True
            if self.dragged:
                self.star_scroll = self.drag[1] - dy // 24
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            dragged, self.drag = self.dragged, None
            if dragged:
                return True
            for i, r in enumerate(self.tab_rects):
                if r.collidepoint(ev.pos):
                    self.star_tab, self.star_scroll = i, 0
            if getattr(self, "star_btn", None) is not None and self.star_btn.collidepoint(ev.pos):
                self._start_star()
        return True

    def _start_star(self) -> None:
        """경기 시작 (이미 치렀으면 경기 기록으로 돌아간다)."""
        if self.star.game is None:
            self.new_game()
        self.picking = False
        self.drag = None

    # ---------- 시즌 끝: 시상식·순위·포스트시즌 ----------

    @property
    def hall_tabs(self) -> tuple[str, ...]:
        base = ("순위", "수상", "투수", "타자", "포스트시즌")
        return base + ("리그",) if self.league is not None else base

    def _hall_rows(self) -> list[tuple]:
        """지금 탭의 줄. ("head", 제목, 오른쪽 작은 글씨) / ("award", AwardRow) / ("text", 글, 색) / ("cols", 칸들, 색)."""
        season, tab = self.season, self.hall_tabs[self.hall_tab]
        rows: list[tuple] = []
        if tab in ("타자", "투수", "수상"):
            if tab == "수상":
                rows.append(("text", "투표 대신 WAR(대체 선수보다 팀에 더한 승수)로 뽑아요", DIM))
            for c in self.awards[{"타자": 0, "투수": 1, "수상": 2}[tab]]:
                w = c.winner
                rows.append(("head", c.title, c.note))
                if w is None:
                    rows.append(("text", "    기록 없음", DIM))
                rows += [("award", r) for r in c.rows]
                rows.append(("gap",))
            return rows
        if tab == "순위":
            ranked = season.ranked()
            top = ranked[0]
            rows.append(("cols", ["", "팀", "경기", "승", "패", "무", "승률", "차"], DIM))
            for i, st in enumerate(ranked, 1):
                gb = season.games_behind(st, top)
                rows.append(("cols", [str(i), st.team.short, str(st.games), str(st.w), str(st.l), str(st.t),
                                      f"{st.pct:.3f}"[1:] if st.pct < 1 else "1.000", f"{gb:g}" if gb else "-"],
                             MINE if st.team is self.player_team else ACCENT if i <= 5 else TEXT))
                if i == 5 and len(ranked) > 5:
                    rows.append(("line",))
            rows.append(("text", "1~5위가 포스트시즌에 나가요", DIM))
            rows += [("text", t, DIM) for t in season.tiebreaks]
            n, total = season.crowd_total()
            rows.append(("gap",))
            rows.append(("head", "관중", f"경기당 {total / max(1, n):,.0f}명"))
            for t in sorted(season.teams, key=lambda t: -season.gates[t].avg):
                g = season.gates[t]
                rows.append(("text", f"    {t.short}  {g.avg:,.0f}명 · 점유율 {g.avg / t.park.capacity:.0%}"
                             + (f" · 매진 {g.full}" if g.full else ""), TEXT))
            pays = season.payrolls
            rows.append(("gap",))
            rows.append(("head", "연봉", f"구단 평균 {money(round(sum(p.total for p in pays.values()) / len(pays)))}"))
            rows.append(("text", "기량·연차로 정한 값이에요 (아직 경기에는 영향 없음)", DIM))
            for t in sorted(season.teams, key=lambda t: -pays[t].total):
                (x, v), = pays[t].top()
                rows.append(("text", f"    {t.short}  {money(pays[t].total)} · 최고 {x.name} {money(v)}", TEXT))
            books = ledgers(season)
            rows.append(("gap",))
            rows.append(("head", "구단 장부", f"흑자 {sum(b.profit > 0 for b in books.values())}개 구단"))
            rows.append(("text", "수입(중계권 + 입장) − 지출(연봉 + 운영비) (아직 경기에는 영향 없음)", DIM))
            for t in sorted(season.teams, key=lambda t: -books[t].profit):
                b = books[t]
                rows.append(("text", f"    {t.short}  {signed(b.profit)} · 수입 {money(b.income)} · 지출 {money(b.spending)}",
                             TEXT if b.profit >= 0 else DIM))
            return rows
        if tab == "리그":
            return self._league_rows()
        post = season.postseason
        if post is None:  # 시작 전: 대진
            order = [st.team for st in season.ranked()]
            n = min(5, len(order))
            rows.append(("text", "정규시즌 순위대로 계단식으로 올라가요", DIM))
            climber = f"{n}위 {order[n - 1].short}"
            for r in ROUNDS:
                if r.seed >= n:
                    continue
                rows.append(("head", r.name, f"{r.need}승" + (" (4위 1승 안고 시작)" if r.tie_to_high else "")))
                rows.append(("text", f"    {r.seed}위 {order[r.seed - 1].name} 대 {climber}", TEXT))
                climber = f"{r.name} 승자"
            return rows
        rows += [("text", t, DIM) for t in season.tiebreaks]
        for sr in post.series:
            if len(rows) > 1:
                rows.append(("gap",))
            rows.append(("head", sr.name, sr.score() if sr.winner else sr.status()))
            rows.append(("text", f"    {sr.high_rank}위 {sr.high.name} 대 {sr.low_rank}위 {sr.low.name}", TEXT))
            rows += [("text", f"    {g.text()}", DIM) for g in sr.games]
            if sr.winner is not None:
                done = "우승" if sr is post.series[-1] and post.champion is not None else "진출"
                rows.append(("text", f"    → {sr.winner.name} {done}", ACCENT))
            if sr.mvp is not None:
                rows.append(("text", f"    MVP {sr.mvp.name} ({sr.club[sr.mvp].short}) {sr.line_of(sr.mvp).mvp_text()}",
                             TEXT))
        g = self.post_next
        if g is not None:
            sr = post.series[-1]
            rows.append(("gap",))
            rows.append(("text", f"다음: {sr.name} {sr.game_no}차전 {date_label(sr.next_day)}", ACCENT))
            rows.append(("text", f"    {g.away.short} 대 {g.home.short} ({g.park.name})", TEXT))
        if post.champion is not None:
            rows.append(("gap",))
            rows.append(("head", f"{post.champion.name} 우승", ""))
            for line in post.format_leaders()[1:]:  # "부문: 1위, 2위, 3위"를 한 줄씩
                what, _, who = line.strip().partition(": ")
                rows.append(("text", f"포스트시즌 {what}", ACCENT))
                rows += [("text", f"    {i}. {x}", TEXT) for i, x in enumerate(who.split(", "), 1)]
        return rows

    def _league_rows(self) -> list[tuple]:
        """리그 탭: 리그 연혁(최근 해부터)과 이 시즌 뒤 오프시즌 리포트."""
        rows: list[tuple] = []
        if self.league.history:
            rows.append(("head", "리그 연혁", ""))
            for h in reversed(self.league.history):
                rows.append(("text", f"{h['season']}  우승 {h['champion']} ({h['record']})", ACCENT))
                rows.append(("text", f"    정규 1위 {h['first']} {h['first_record']}", TEXT))
                rows.append(("text", f"    경기당 {h['rpg']}점 · 타율 " + f"{h['avg']:.3f}".lstrip("0") + f" · ERA {h['era']:.2f}", DIM))
                if "crowd_avg" in h:
                    rows.append(("text", f"    관중 {h['crowd']:,}명 (경기당 {h['crowd_avg']:,}명)", DIM))
                if "payroll" in h:
                    rows.append(("text", f"    연봉 구단 평균 {money(h['payroll'])}", DIM))
                if "profits" in h:
                    black = sum(v > 0 for v in h["profits"].values())
                    rows.append(("text", f"    흑자 {black}개 구단 · 적자 {len(h['profits']) - black}개 구단", DIM))
            rows.append(("gap",))
        if self.offseason is None:
            rows.append(("head", "오프시즌", ""))
            rows.append(("text", "포스트시즌이 끝나면 오프시즌(성장·은퇴·방출·신인 드래프트·감독 교체)을 진행하고 "
                                 "다음 시즌으로 넘어가요", DIM))
        else:
            lines = self.offseason.format().split("\n")
            rows.append(("head", lines[0].lstrip("■ ").strip(), f"다음은 {self.league.calendar_year} 시즌"))
            for line in lines[1:]:
                t = line.strip()
                if t.startswith("["):  # [주요 은퇴] 권승호(...), ...
                    what, _, rest = t[1:].partition("] ")
                    rows.append(("text", what, ACCENT))
                    if " — " in rest or what == "신인 드래프트":  # 감독 교체·재계약처럼 한 문장인 줄
                        rows.append(("text", "    " + rest, TEXT))
                    else:  # 선수 목록은 한 명씩
                        rows += [("text", "    " + x, TEXT) for x in rest.split(", ")]
                else:
                    rows.append(("text", ("    " if line.startswith("    ") else "") + t, TEXT if t else DIM))
        return rows

    def _wrap_rows(self, rows: list[tuple], width: int) -> list[tuple]:
        """길어서 넘치는 글 줄은 들여 쓴 채로 여러 줄로 나눈다."""
        out = []
        for row in rows:
            if row[0] != "text" or self.f_small.size(row[1])[0] <= width:
                out.append(row)
                continue
            text = row[1]
            indent = text[:len(text) - len(text.lstrip())] + "    "
            parts = _wrap(text, self.f_small, width - self.f_small.size(indent)[0], first_width=width)
            out.append(("text", parts[0], row[2]))
            out += [("text", indent + p.lstrip(), row[2]) for p in parts[1:]]
        return out

    def _hall_buttons(self) -> list[tuple[str, str, tuple]]:
        """(할 일, 글씨, 색). 할 일: start / watch / sim / none."""
        if self.post_iter is None:
            return [("start", "포스트시즌 시작", BTN)]
        if self.post_next is not None:
            return [("watch", "경기 보기", BTN), ("sim", "결과만", BTN_ALT)]
        if self.league is None:
            return [("none", "포스트시즌 끝", (44, 52, 64))]
        if self.offseason is None:
            return [("offseason", "오프시즌 진행", BTN)]
        return [("next", f"{self.league.calendar_year} 시즌 진행", BTN)]

    def _draw_hall(self, s: pygame.Surface) -> None:
        season = self.season
        s.fill(BG)
        title = self.f_title.render(f"{season.year} 시즌 시상식", True, ACCENT)
        s.blit(title, (16, 12))
        post = season.postseason
        state = ("정규시즌 끝" if post is None else f"{post.champion.short} 우승" if post.champion
                 else "포스트시즌")
        chip = self.f_mid_b.render(state, True, BG)
        r = chip.get_rect().inflate(20, 8)
        r.topright = (W - 16, 12)
        pygame.draw.rect(s, ACCENT if post is None or post.champion else BALL_ON, r, border_radius=r.height // 2)
        s.blit(chip, chip.get_rect(center=r.center))

        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        y = area.y + 12
        n = len(self.hall_tabs)
        # 탭 너비: 글씨 너비에 남는 자리를 똑같이 나눠 더한다 ("포스트시즌"처럼 긴 이름도 같은 글꼴로)
        labels = self.hall_tabs
        text_w = [self.f_mid_b.size(label)[0] for label in labels]
        extra = (area.width - 24 - 6 * (n - 1) - sum(text_w)) / n
        self.tab_rects = []
        x = area.x + 12
        for i, (label, w) in enumerate(zip(labels, text_w)):
            right = area.right - 12 if i == n - 1 else round(x + w + extra)
            tr = pygame.Rect(round(x), y, right - round(x), 32)
            self.tab_rects.append(tr)
            pygame.draw.rect(s, BTN if i == self.hall_tab else CARD, tr, border_radius=10)
            lt = self.f_mid_b.render(label, True, TEXT)
            s.blit(lt, lt.get_rect(center=tr.center))
            x = right + 6
        y += 44

        body = pygame.Rect(area.x, y, area.width, area.bottom - 8 - y)
        rows = self._wrap_rows(self._hall_rows(), body.width - 28)
        row_h = 24
        visible = body.height // row_h
        self.hall_scroll = max(0, min(self.hall_scroll, len(rows) - visible))
        prev = s.get_clip()
        s.set_clip(body)
        ry = body.y
        x0, x1 = body.x + 14, body.right - 14
        for row in rows[self.hall_scroll:self.hall_scroll + visible + 1]:
            kind = row[0]
            if kind == "head":
                s.blit(self.f_mid_b.render(row[1], True, ACCENT), (x0, ry + 2))
                if row[2]:
                    t = self.f_tiny.render(row[2], True, DIM)
                    s.blit(t, (x1 - t.get_width(), ry + 5))
                pygame.draw.line(s, CARD, (x0, ry + row_h - 1), (x1, ry + row_h - 1))
            elif kind == "award":
                a = row[1]
                first = a.rank == 1
                mine = self.player_team is not None and a.team is self.player_team
                color = ACCENT if first else TEXT
                if mine:  # 맡은 구단 선수는 바탕을 깔고 이름·구단을 파랗게
                    pygame.draw.rect(s, MINE_BG, (x0 - 6, ry + 1, x1 - x0 + 12, row_h - 2), border_radius=6)
                lt = self.f_tiny.render(a.label or f"{a.rank}", True, color if first else DIM)
                s.blit(lt, (x0 + 2, ry + 5))
                nx = x0 + (max(24, lt.get_width() + 10) if a.label else 24)  # 골든글러브는 순위 대신 자리
                nt = self.f_small.render(a.player.name, True, MINE if mine else color)
                s.blit(nt, (nx, ry + 3))
                s.blit(self.f_tiny.render(a.team.short, True, MINE if mine else DIM), (nx + 4 + nt.get_width(), ry + 5))
                vt = (self.f_mid_b if first else self.f_small).render(a.value, True, color)
                s.blit(vt, (x1 - vt.get_width(), ry + 3))
                dt_ = self.f_tiny.render(a.detail, True, DIM)
                s.blit(dt_, (x1 - 62 - dt_.get_width(), ry + 5))
            elif kind == "text":
                s.blit(self.f_small.render(row[1], True, row[2]), (x0, ry + 3))
            elif kind == "cols":
                xs = (0, 26, 112, 150, 182, 214, 244, 300)  # 순위, 팀, 경기, 승, 패, 무, 승률, 게임차
                if row[2] is MINE:
                    pygame.draw.rect(s, MINE_BG, (x0 - 6, ry + 1, x1 - x0 + 12, row_h - 2), border_radius=6)
                for j, (cx, txt) in enumerate(zip(xs, row[1])):
                    font = self.f_mid_b if j == 1 and row[2] is not DIM else self.f_small
                    s.blit(font.render(txt, True, row[2]), (x0 + cx, ry + 3))
            elif kind == "line":
                pygame.draw.line(s, OUT_ON, (x0, ry + row_h // 2), (x1, ry + row_h // 2))
            ry += row_h
        s.set_clip(prev)
        if self.hall_scroll + visible < len(rows):
            self._pill(s, "▼ 아래로 더 있어요", (body.centerx, body.bottom - 10), BG, DIM, self.f_tiny)

        # 버튼
        btns = self._hall_buttons()
        gap = 8
        widths = [W - 32] if len(btns) == 1 else [220, W - 32 - 220 - gap]
        x = 16
        self.hall_btns = []
        for (what, label, color), bw in zip(btns, widths):
            rect = pygame.Rect(x, BTN_Y, bw, BTN_H)
            pygame.draw.rect(s, color, rect, border_radius=14)
            t = self.f_big.render(label, True, TEXT if what != "none" else FAINT)
            s.blit(t, t.get_rect(center=rect.center))
            self.hall_btns.append((rect, what))
            x += bw + gap

    def _handle_hall(self, ev: pygame.event.Event) -> bool:
        if self.busy is not None:
            return True  # 오프시즌·다음 시즌을 진행하는 동안은 입력을 받지 않는다
        if self.popup is not None:  # 알림: 누르거나 키를 치면 닫힌다
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                return False
            if (ev.type == pygame.MOUSEBUTTONUP and ev.button == 1) or ev.type == pygame.KEYDOWN:
                self.popup = None
            return True
        if self.staff is not None:
            return self._handle_staff(ev)
        if self.worker is not None:
            return not (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE)
        if self.trade is not None:
            return self._handle_trade(ev)
        if self.stove is not None:
            return self._handle_stove(ev)
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                return False
            if ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._hall_action(self._hall_buttons()[0][0])
            elif ev.key == pygame.K_s:
                self._hall_action("sim")
            elif ev.key in (pygame.K_LEFT, pygame.K_RIGHT):
                step = 1 if ev.key == pygame.K_RIGHT else -1
                self.hall_tab, self.hall_scroll = (self.hall_tab + step) % len(self.hall_tabs), 0
        elif ev.type == pygame.MOUSEWHEEL:
            self.hall_scroll -= ev.y * 2
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.drag = (ev.pos[1], self.hall_scroll, True)
            self.dragged = False
        elif ev.type == pygame.MOUSEMOTION and self.drag is not None:
            dy = ev.pos[1] - self.drag[0]
            if abs(dy) > DRAG_SLOP:
                self.dragged = True
            if self.dragged:
                self.hall_scroll = self.drag[1] - dy // 24
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            dragged, self.drag = self.dragged, None
            if dragged:
                return True
            for i, r in enumerate(self.tab_rects):
                if r.collidepoint(ev.pos):
                    self.hall_tab, self.hall_scroll = i, 0
            for rect, what in self.hall_btns:
                if rect.collidepoint(ev.pos):
                    self._hall_action(what)
        return True

    def _hall_action(self, what: str) -> None:
        """start: 포스트시즌 대진으로. watch: 다음 경기를 화면으로 본다. sim: 다음 경기 결과만 낸다."""
        if what == "start" and self.post_iter is None:
            self.post_iter = self.season.postseason_games(record_plays=True)
            self._next_post_game()
            self._log({"e": "start"})
            self.hall_tab, self.hall_scroll = self.hall_tabs.index("포스트시즌"), 0
        elif what == "watch" and self.post_next is not None:
            self._set_game(self.post_next)
            self.hall = False
            self.drag = None
            self._manual_from_policy()
        elif what == "offseason" and self.offseason is None:
            if self.player_team is not None and self.stove is None:
                self._open_stove()  # 1 팀 분석 → 2 구단 살림 → 3 FA, 오프시즌 뒤 4 트레이드
            else:
                self.busy = ("offseason", "오프시즌을 진행하는 중...")
        elif what == "next" and self.offseason is not None:
            self.busy = ("next", f"{self.league.calendar_year} 정규시즌을 진행하는 중...")
        elif what == "sim" and self.post_next is not None:
            self.post_next.play_all()
            self._next_post_game()
            self._log({"e": "game"})
            self.hall_tab = self.hall_tabs.index("포스트시즌")
            self.hall_scroll = 10 ** 6  # 맨 아래(방금 결과와 다음 경기)로

    # ---------- 팀 분석 보고서와 보강 후보 (스토브리그·트레이드의 1단계) ----------

    def _season_report(self) -> TeamReport:
        """시즌이 끝난 뒤(오프시즌 전) 플레이어 구단의 보고서. 스토브리그 동안 한 번 만들어 같이 쓴다."""
        if self.report_cache is None:
            team, season = self.player_team, self.season
            self.report_cache = team_report(team, season.teams, preview_view(team, season), war_table(season))
        return self.report_cache

    def _trade_report(self) -> TeamReport:
        tr = self.trade
        if tr["report"] is None:
            team = self.player_team
            desk = tr["desk"]
            war = war_table(desk.season) if isinstance(desk, SeasonDesk) else None  # 시즌 중에는 올해 기록으로
            tr["report"] = team_report(team, desk.teams, desk.views[team], war, before=False)
            tr["suggest"] = {}
        return tr["report"]

    def _need_tag(self, rep: TeamReport, x, own: bool) -> str:
        """FA 목록의 표시: 보강할 자리를 메울 남의 선수는 "필요", 보강할 자리의 우리 주전은 "붙잡기"."""
        spot = rep.spot_of(x)
        if own:
            return "붙잡기" if spot is not None and spot.need and x in spot.players else ""
        return "필요" if rep.wanted(x) else ""

    def _kind(self, x) -> str:
        return POS_SHORT.get(x.position, x.position) if hasattr(x, "position") else _star_pos(x.role)

    # 줄 목록: (종류, 높이, ...). 종류: head(글, 오른쪽 글) / text(글, 색, 글꼴) / gap / spot(Spot)
    # / card(줄들 [(글, 색, 글꼴)], 오른쪽 (글, 색) 또는 None, 바탕색, 누르면 할 일) / buttons([(글씨, 할 일, 켜짐)])

    def _text_rows(self, t: str, width: int, color=TEXT, font=None) -> list[tuple]:
        font = font or self.f_small
        return [("text", 21 if font is self.f_small else 18, part, color, font) for part in _wrap(t, font, width)]

    def _card(self, lines: list[tuple], right=None, bg=CARD, action=None) -> tuple:
        h = 12 + sum(20 if f is self.f_small else 17 for _, _, f in lines)
        return ("card", h, lines, right, bg, action)

    def _report_rows(self, rep: TeamReport, width: int) -> list[tuple]:
        rows: list[tuple] = [("head", 28, "프런트 추천", "")]
        for line in rep.strategy:
            rows += self._text_rows(line, width)
        rows.append(("gap", 8))
        rows.append(("head", 28, "자리별 전력", "리그 순위 · 평균과 차이 · WAR"))
        rows += self._text_rows("자리를 누르면 그 자리의 FA·트레이드 후보가 나와요", width, ACCENT, self.f_tiny)
        for sp in rep.spots:
            rows.append(("spot", 30, sp))
            who = " · ".join(f"{x.name} {x.overall:.0f}" for x in sp.players) or "그 자리 선수가 없어요"
            rows += self._text_rows(who, width, DIM, self.f_tiny)
            if sp.risks:
                rows += self._text_rows("위험: " + ", ".join(sp.risks), width, OUT_ON, self.f_tiny)
            if sp.prospects:
                rows += self._text_rows("유망주: " + ", ".join(f"{x.name} {x.age}세 {x.overall:.0f}→{x.potential}"
                                                            for x in sp.prospects), width, BALL_ON, self.f_tiny)
            rows.append(("gap", 4))
        rows.append(("gap", 6))
        top = max(1, round(rep.teams * GRADE_SHARE))
        rows += self._text_rows(
            f"기량은 타자 컨택·파워·선구안, 투수 구위·제구의 평균이에요. 주전은 그 자리에서 가장 나은 선수"
            f"(선발 5명, 불펜 4명)로 봐요. 리그 {top}위까지 강함, {rep.teams - top + 1}위부터 약함."
            " 보강 표시는 약하거나, 주전이 떠나는데 이어받을 유망주가 없는 자리 중 급한 곳이에요.", width, DIM, self.f_tiny)
        return rows

    def _fa_rows_of(self, f, rep: TeamReport, width: int) -> tuple:
        """스토브리그의 FA 한 명 카드: 이름·연봉·조건, 표시와 데려올 가능성. 누르면 조건이 바뀐다."""
        st, team = self.stove, self.player_team
        x, own = f.player, f.origin is team
        state = st["plan"].get(x, "맡김")
        bg = CARD if state == "맡김" else OUT_ON if state == "안 냄" else BTN
        look = self._fa_outlook(f)
        tag = self._need_tag(rep, x, own)
        first = f"{x.name} {self._kind(x)} {x.age + 1}세 {x.overall:.0f} · {'우리' if own else f.origin.short}"
        cost = f"계약금 보통 {money(f.bonus('보통'))} / 높음 {money(f.bonus('높음'))}"
        comp = f.compensation(team)
        if comp:
            cost += f" · 보상금 {money(comp)}"
        good = any(look.wins.values())
        lines = [(first, ACCENT if own else TEXT, self.f_small),
                 (cost, DIM, self.f_tiny),
                 ((tag + " · " if tag else "") + look.text(), BALL_ON if good else OUT_ON, self.f_tiny)]
        return self._card(lines, (f"{money(f.salary)}  {state}", TEXT), bg, ("fa", x))

    def _spot_rows(self, rep: TeamReport, key: str, width: int, stage: str) -> list[tuple]:
        """보강 후보 화면: 그 자리의 FA(스토브리그 때만)와 다른 구단 선수(트레이드 단계면 추천 조건까지)."""
        team = self.player_team
        spot = next(sp for sp in rep.spots if sp.key == key)
        rows: list[tuple] = [("buttons", 36, [("← 팀 분석으로", ("back",), False)])]
        rows.append(("head", 28, f"{spot.name} 보강 후보", f"지금 {spot.grade}" + (f" · {spot.rank}위" if spot.players else "")))
        who = " · ".join(f"{x.name} {x.overall:.0f}" for x in spot.players) or "없음"
        rows += self._text_rows(f"지금 주전: {who}", width, DIM, self.f_tiny)
        rows.append(("gap", 6))

        def fits(x) -> bool:
            return isinstance(x, Batter) if key == "DH" else rep.key_of(x) == key

        if stage == "stove":
            st = self.stove
            fas = [f for f in st["fas_all"] if fits(f.player) and (key != "DH" or f.player.overall > rep.bar(key))]
            rows.append(("head", 28, "FA", "오프시즌에 열려요 · 누르면 조건"))
            if not fas:
                rows += self._text_rows("이 자리에 나올 FA가 없어요", width, DIM, self.f_tiny)
            for f in fas[:SPOT_FA]:
                rows.append(self._fa_rows_of(f, rep, width))
            rows.append(("gap", 6))
            skip = {f.player for f in st["fas_all"]}
            targets = rep.trade_targets(key, self.season.teams, skip)
            rows.append(("head", 28, "트레이드 후보", "FA 시장 뒤에 제안해요"))
            pays = self.season.payrolls
            for t, x in targets:
                left = control_years(x)
                until = f"계약 {left}년" if x.pro_years >= 8 else f"FA까지 {left}년"
                rows.append(self._card(
                    [(f"{x.name} {self._kind(x)} {x.age}세 {x.overall:.0f} · {t.short}", TEXT, self.f_small),
                     (f"{until} · 오면 {rep.fit(x)}", DIM, self.f_tiny)],
                    (money(pays[t].pay.get(x, 0)) if t in pays else "", DIM)))
            rows += self._text_rows("연봉은 이번 시즌 값이에요. 추천 조건(줄 선수·현금)은 트레이드 단계에서 계산해요.",
                                    width, DIM, self.f_tiny)
        else:
            tr = self.trade
            desk = tr["desk"]
            rows += self._text_rows("FA 시장은 끝났어요. 트레이드로 보강해요.", width, DIM, self.f_tiny)
            rows.append(("head", 28, "트레이드 후보", "누르면 제안에 채워요"))
            targets = rep.trade_targets(key, desk.teams, desk.signed | desk.moved)
            if not targets:
                rows += self._text_rows("다른 구단에 이 자리 선수가 없어요", width, DIM, self.f_tiny)
            for t, x in targets:
                if (t, x) not in tr["suggest"]:
                    tr["suggest"][(t, x)] = desk.suggest(team, t, x)
                got = tr["suggest"][(t, x)]
                left = control_years(x)
                until = f"계약 {left}년" if x.pro_years >= 8 else f"FA까지 {left}년"
                lines = [(f"{x.name} {self._kind(x)} {x.age}세 {x.overall:.0f} · {t.short}", TEXT, self.f_small),
                         (f"{until} · 오면 {rep.fit(x)}", DIM, self.f_tiny)]
                action = None
                if got is None:
                    lines.append(("맞는 조건이 없어요 (우리에게 손해거나 상대가 안 받아요)", DIM, self.f_tiny))
                else:
                    offer, gain = got
                    y = offer.x
                    cash = ("" if not offer.cash else f" + 현금 {money(abs(offer.cash))} " +
                            ("줌" if offer.cash > 0 else "받음"))
                    lines.append((f"추천: {y.name} {self._kind(y)} {y.overall:.0f}{cash} (우리 평가 {signed(round(gain))})",
                                  BALL_ON, self.f_tiny))
                    action = ("fill", (t, x, y, offer.cash))
                rows.append(self._card(lines, (money(desk.pay(x)), DIM), CARD, action))
            rows += self._text_rows("추천 조건은 상대가 받을 최소 현금으로 우리 이득이 가장 큰 거래예요 (어림). "
                                    "누르면 트레이드 단계의 제안에 채워 두니, 확인하고 제안을 눌러요.", width, DIM, self.f_tiny)
        return rows

    def _fa_outlook(self, f):
        st = self.stove
        if f.player not in st["outlook"]:
            if st["views"] is None:
                st["views"] = {t: preview_view(t, self.season) for t in self.season.teams}
            st["outlook"][f.player] = fa_outlook(self.player_team, f, self.season.teams, st["views"])
        return st["outlook"][f.player]

    def _draw_rows(self, s: pygame.Surface, body: pygame.Rect, rows: list[tuple], holder: dict) -> None:
        """줄 목록을 body 안에 그린다. holder["scroll"](픽셀)만큼 올려 그리고, 누를 수 있는 곳은 holder["hits"]에."""
        x0, x1 = body.x + 14, body.right - 14
        total = sum(r[1] for r in rows)
        bottom = max(0, total - body.height + 8)
        holder["scroll"] = max(0, min(holder.get("scroll", 0), bottom))
        prev = s.get_clip()
        s.set_clip(body)
        y = body.y + 4 - holder["scroll"]
        hits = []
        grade_color = {"강함": BALL_ON, "보통": TEXT, "약함": OUT_ON, "없음": OUT_ON}
        for row in rows:
            kind, h = row[0], row[1]
            if y + h < body.y or y > body.bottom:
                y += h
                continue
            if kind == "head":
                s.blit(self.f_mid_b.render(row[2], True, ACCENT), (x0, y + 3))
                if row[3]:
                    t = self.f_tiny.render(row[3], True, DIM)
                    s.blit(t, (x1 - t.get_width(), y + 6))
                pygame.draw.line(s, CARD, (x0, y + h - 2), (x1, y + h - 2))
            elif kind == "text":
                s.blit(row[4].render(row[2], True, row[3]), (x0, y + 1))
            elif kind == "spot":
                sp = row[2]
                r = pygame.Rect(x0 - 6, y + 1, x1 - x0 + 12, h - 3)
                pygame.draw.rect(s, CARD, r, border_radius=8)
                s.blit(self.f_mid_b.render(sp.name, True, TEXT), (x0, y + 6))
                s.blit(self.f_mid_b.render(sp.grade, True, grade_color[sp.grade]), (x0 + 72, y + 6))
                info = f"{sp.rank}위 {sp.diff:+.1f}" if sp.players else ""
                s.blit(self.f_small.render(info, True, DIM), (x0 + 116, y + 6))
                arrow = self.f_small.render("›", True, DIM)
                s.blit(arrow, (x1 - arrow.get_width(), y + 5))
                wt = self.f_small.render(f"WAR {sp.war:.1f}", True, DIM)
                s.blit(wt, (x1 - 14 - wt.get_width(), y + 6))
                if sp.need:
                    self._pill(s, "보강", (x1 - 14 - wt.get_width() - 30, y + 15), BG, ACCENT, self.f_tiny)
                hits.append((r, ("spot", sp.key)))
            elif kind == "card":
                lines, right, bg, action = row[2:6]
                r = pygame.Rect(x0 - 6, y + 2, x1 - x0 + 12, h - 4)
                pygame.draw.rect(s, bg, r, border_radius=8)
                ly = y + 7
                for text, color, font in lines:
                    s.blit(font.render(text, True, color), (x0, ly))
                    ly += 20 if font is self.f_small else 17
                if right:
                    rt = self.f_small.render(right[0], True, right[1])
                    s.blit(rt, (x1 - rt.get_width(), y + 7))
                if action is not None:
                    hits.append((r, action))
            elif kind == "cols":
                texts, xs, color, bg = row[2:6]
                if bg is not None:
                    pygame.draw.rect(s, bg, (x0 - 6, y + 1, x1 - x0 + 12, h - 2), border_radius=6)
                for cx, txt in zip(xs, texts):
                    s.blit(self.f_small.render(txt, True, color), (x0 + cx, y + 2))
            elif kind == "buttons":
                items = row[2]
                bw = (x1 - x0 - 6 * (len(items) - 1)) // len(items)
                for k, (label, action, on) in enumerate(items):
                    r = pygame.Rect(x0 + k * (bw + 6), y + 2, bw, h - 6)
                    pygame.draw.rect(s, BTN if on else CARD, r, border_radius=10)
                    t = self.f_mid_b.render(label, True, TEXT if action is not None else FAINT)
                    s.blit(t, t.get_rect(center=r.center))
                    if action is not None:
                        hits.append((r, action))
            y += h
        s.set_clip(prev)
        holder["hits"] = [(r.clip(body), a) for r, a in hits if r.colliderect(body)]
        if holder["scroll"] < bottom:
            self._pill(s, "▼ 아래로 더 있어요", (body.centerx, body.bottom - 10), BG, DIM, self.f_tiny)

    def _scroll_event(self, ev: pygame.event.Event, holder: dict) -> bool:
        """본문 굴리기 (휠·끌기). 끌기로 처리한 입력이면 True."""
        if ev.type == pygame.MOUSEWHEEL:
            holder["scroll"] = holder.get("scroll", 0) - ev.y * 40
            return True
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            holder["drag"] = (ev.pos[1], holder.get("scroll", 0), False)
            return False
        drag = holder.get("drag")
        if ev.type == pygame.MOUSEMOTION and drag is not None:
            dy = ev.pos[1] - drag[0]
            if abs(dy) > DRAG_SLOP or drag[2]:
                holder["drag"] = (drag[0], drag[1], True)
                holder["scroll"] = drag[1] - dy
            return True
        if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and drag is not None:
            holder["drag"] = None
            return drag[2]  # 끌었으면 누름으로 치지 않는다
        return False

    def _draw_steps(self, s: pygame.Surface, x0: int, x1: int, y: int, now: str, can: set, rects: list,
                    steps: list | None = None) -> int:
        """위쪽 단계 표시: 분석 · 살림 · FA · 트레이드 · 코치진 · 드래프트. can에 든 단계만 누를 수 있다."""
        steps = steps or STEPS
        n = len(steps)
        bw = (x1 - x0 - 4 * (n - 1)) // n
        for k, (key, label) in enumerate(steps):
            r = pygame.Rect(x0 + k * (bw + 4), y, bw, 30)
            on = key == now
            pygame.draw.rect(s, BTN if on else CARD, r, border_radius=10)
            t = self.f_tiny.render(label, True, TEXT if on or key in can else FAINT)
            s.blit(t, t.get_rect(center=r.center))
            if key in can and not on:
                rects.append((r, ("step", key)))
        return y + 38

    # ---------- 스토브리그 (플레이어 구단: 팀 분석 → 구단 살림 → FA, 오프시즌 직전) ----------

    def _open_stove(self) -> None:
        team = self.player_team
        view = preview_view(team, self.season)
        fas = fa_preview(self.season.teams, self.season)
        mine = [f for f in fas if f.origin is team]
        self.stove = {
            "view": view, "cands": view.candidates()[:STOVE_CANDIDATES], "rects": [], "hits": [],
            "release": set(AUTO.trim_payroll(team, view)), "ticket": AUTO.choose_ticket(team, view),
            "expand": AUTO.decide_expansion(team, view) if view.can_expand else False,
            "step": "report", "spot": None, "scroll": 0, "drag": None, "back_scroll": 0,
            "fas_all": fas, "fa": (mine + [f for f in fas if f.origin is not team])[:STOVE_FA],
            "plan": {},  # FA 선수별 조건 (FA_STATES, 없으면 맡김)
            "foreign": {},  # 외국인 선수별 재계약 (True/False, 없으면 감독 판단)
            "views": None, "outlook": {},  # FA 데려올 가능성 어림 (처음 볼 때 계산해 둔다)
        }

    def _stove_payroll(self) -> int:
        st = self.stove
        view = st["view"]
        return view.payroll - sum(view.pay[x] - MIN_SALARY for x in st["release"])

    def _money_rows(self, width: int) -> list[tuple]:
        st, team = self.stove, self.player_team
        view, b = st["view"], st["view"].book
        rows: list[tuple] = []
        rows += self._text_rows(f"지난 시즌 수입 {money(b.income)} − 지출 {money(b.spending)} = {signed(b.profit)}",
                                width, DIM, self.f_tiny)
        rows += self._text_rows(f"관중석 {team.park.capacity:,}석 · 점유율 {view.occupancy:.0%} · 팬층 {team.fans:+.2f}",
                                width, DIM, self.f_tiny)
        lift = boost_note(team, self.season)
        if lift:
            rows += self._text_rows(lift, width, BALL_ON, self.f_tiny)
        pay = self._stove_payroll()
        gap = pay - view.budget
        rows += self._text_rows(f"다음 시즌 연봉 약 {money(pay)} / 쓸 수 있는 돈 {money(view.budget)} → "
                                + (f"적자 {money(gap)}" if gap > 0 else f"여유 {money(-gap)}"), width,
                                OUT_ON if gap > 0 else BALL_ON)
        rows.append(("buttons", 36, [("추천대로 되돌리기", ("auto_money",), False)]))
        rows.append(("head", 30, "입장권 가격", ""))
        rows.append(("buttons", 40, [(name, ("ticket", name), st["ticket"] == name) for name in TICKETS]))
        price, crowd, fans = TICKETS[st["ticket"]]
        rows += self._text_rows(f"객단가 ×{price:g}, 관중 ×{crowd:g}, 팬층 {fans:+.2f}/년", width, DIM, self.f_tiny)
        diff = ticket_income(view, st["ticket"])
        tip = AUTO.choose_ticket(team, view)
        rows += self._text_rows(
            f"지난 시즌 관중(점유율 {view.occupancy:.0%}, 매진 {view.full:.0%})이면 홈 입장 수입 {signed(diff) if diff else '그대로'}"
            f" · 프런트 추천: {tip}", width, BALL_ON if diff > 0 else OUT_ON if diff < 0 else DIM, self.f_tiny)
        rows += self._text_rows("매진이 잦으면 올려도 자리가 차고, 빈자리가 많으면 내려야 관중이 늘어요", width, DIM, self.f_tiny)
        rows.append(("head", 30, "구장 증축", ""))
        if view.can_expand:
            label = f"{view.expand_seats:,}석 증축 ({money(view.expand_cost)})" + (" ✓" if st["expand"] else "")
            rows.append(("buttons", 40, [(label, ("expand",), st["expand"])]))
            more = expand_income(view)
            years = f", 본전까지 약 {view.expand_cost / more:.0f}년" if more > 0 else ""
            rows += self._text_rows(f"한 시즌 공사하고 다음 오프시즌에 완공돼요. 지난 시즌 점유율이면 입장 수입이 한 해 약 "
                                    f"{money(more)} 늘어요{years}", width, DIM, self.f_tiny)
            left = view.funds - view.expand_cost
            note = "프런트 추천: " + ("증축" if AUTO.decide_expansion(team, view) else "보류")
            if left < 0:
                note += f" · 지으면 잔고가 −{money(-left)}(빚)이 돼요"
            rows += self._text_rows(note, width, OUT_ON if left < 0 else DIM, self.f_tiny)
        else:
            need = view.expand_cost + assist(team).floor  # 이 잔고부터 지을 수 있다
            why = ("공사 중이에요" if team.building else
                   f"관중석은 {MAX_CAPACITY:,}석까지예요" if team.park.capacity + view.expand_seats > MAX_CAPACITY
                   else f"잔고가 {signed(need)} 이상이어야 해요. 지금 {signed(view.funds)}, {money(need - view.funds)} 모자라요")
            rows += self._text_rows(f"지금은 못 해요 — {why}", width, DIM, self.f_tiny)
        rows += self._foreign_keep_rows(width)
        rows.append(("head", 30, "고액 선수 내보내기", "눌러서 고르기"))
        rows += self._text_rows("연봉은 협상하지 않아요. 돈을 줄이려면 선수를 내보내요", width, DIM, self.f_tiny)
        if view.must_cut:
            rows += self._text_rows(f"안전장치: {view.cut_reason} — 모자라면 몸값 대비 기량 순서로 더 내보내요",
                                    width, OUT_ON, self.f_tiny)
        if not st["cands"]:
            rows += self._text_rows("1.5억 이상 받는 선수가 없어요", width, DIM, self.f_tiny)
        for x in st["cands"]:
            rows.append(self._card([(f"{x.name} {self._kind(x)} {x.age}세 기량 {x.overall:.0f}", TEXT, self.f_small)],
                                   (money(view.pay[x]), TEXT), OUT_ON if x in st["release"] else CARD, ("cut", x)))
        rows += self._text_rows("내보낸 자리는 드래프트 신인(최저 연봉)으로 채워요", width, DIM, self.f_tiny)
        return rows

    def _foreign_keep_rows(self, width: int) -> list[tuple]:
        st, team = self.stove, self.player_team
        level = self.season.talent_level
        mine = [x for x in team.org_pitchers + team.org_batters if x.foreign]
        if not mine:
            return []
        rows: list[tuple] = [("head", 30, "외국인 재계약", "누르면: 맡김 → 재계약 → 안 함")]
        rows += self._text_rows(f"1년 계약이 모두 끝나요. 재계약하지 않은 자리는 오프시즌 뒤에 시장의 후보 중에서 골라요 "
                                f"(새 선수 연봉은 최대 {money(FOREIGN_NEW_PAY)}). 외국인 연봉은 총액 상한 밖이에요.",
                                width, DIM, self.f_tiny)
        for x in mine:
            advice = keep_foreign(team, x, level)
            now = st["foreign"].get(x)
            label = "맡김" if now is None else "재계약" if now else "안 함"
            keep = advice if now is None else now
            what = f"{x.hand_label} 선발" if not isinstance(x, Batter) else self._kind(x)
            old = " · 내년 나이 제한" if x.age + 1 >= FOREIGN_MAX_AGE else ""
            lines = [(f"{x.name} {what} {x.age}세 기량 {x.overall:.0f}", TEXT, self.f_small),
                     (f"감독 의견 {'재계약' if advice else '재계약 안 함'} · 올해 연봉 {money(self._pay_of(x))}{old}", DIM,
                      self.f_tiny)]
            rows.append(self._card(lines, (label, BALL_ON if keep else OUT_ON), BTN if now is not None else CARD,
                                   ("foreign", x)))
        rows += self._text_rows("감독 의견은 오프시즌에 성장·노화를 반영해 다시 정해요. 맡김이면 그때 의견을 따라요.",
                                width, DIM, self.f_tiny)
        return rows

    def _pay_of(self, x) -> int:
        pr = self.season.payrolls.get(self.player_team)
        return pr.pay.get(x, 0) if pr is not None else 0

    def _fa_step_rows(self, width: int) -> list[tuple]:
        st = self.stove
        rep = self._season_report()
        rows: list[tuple] = []
        rows += self._text_rows("누르면: 맡김(추천) → 없음 → 보통 → 높음 → 안 냄. 계약금은 잔고에서 바로 나가고, "
                                "다른 구단 선수는 보상금(지난해 연봉 ×1.5)도 내요", width, DIM, self.f_tiny)
        rows += self._text_rows("필요: 보강할 자리를 메울 선수 · 붙잡기: 그 자리 우리 주전 · 가능성은 다른 구단의 예상 "
                                "조건과 견준 어림이에요", width, BALL_ON, self.f_tiny)
        rows.append(("buttons", 36, [("추천대로 되돌리기", ("auto_fa",), False)]))
        rows += self._fa_total_rows(width)
        if not st["fa"]:
            rows += self._text_rows("이번 오프시즌에 계약이 끝나는 1군 FA가 없어요", width, DIM, self.f_tiny)
        for f in st["fa"]:
            rows.append(self._fa_rows_of(f, rep, width))
        rows += self._text_rows("이번 시즌 1군 기준 예상이에요. 실제 시장은 오프시즌에 열리고, 내보낸 고액 선수도 나와요.",
                                width, DIM, self.f_tiny)
        return rows

    def _fa_total_rows(self, width: int) -> list[tuple]:
        """직접 낸 조건이 모두 받아들여질 때 나갈 돈과 그 뒤 잔고 (맡긴 선수는 프런트가 잔고 안에서 정해 빼고 센다)."""
        st, team = self.stove, self.player_team
        by = {f.player: f for f in st["fas_all"]}
        mine = [(by[x], v) for x, v in st["plan"].items() if v in FA_LEVELS and x in by]
        if not mine:
            return []
        bonus = sum(f.bonus(v) for f, v in mine)
        comp = sum(f.compensation(team) for f, _ in mine)
        funds = st["view"].funds
        after = funds - bonus - comp
        rows = self._text_rows(f"직접 낸 조건 {len(mine)}명이 다 되면: 계약금 {money(bonus)} + 보상금 {money(comp)} = "
                               f"{money(bonus + comp)} · 잔고 {signed(funds)} → {signed(after)}", width, TEXT, self.f_tiny)
        if after < FUNDS_FLOOR:
            rows += self._text_rows(f"잔고가 바닥({signed(FUNDS_FLOOR)}) 아래로 내려가요. 그 조건은 낼 수 없거나, 내면 다음 해부터 "
                                    "연봉을 줄여 갚아야 해요.", width, OUT_ON, self.f_tiny)
        elif after < 0 <= funds:
            rows += self._text_rows("잔고가 적자로 바뀌어요. 바닥 아래면 연봉을 줄여 갚아야 해요",
                                    width, OUT_ON, self.f_tiny)
        return rows

    def _draw_stove(self, s: pygame.Surface) -> None:
        st, team = self.stove, self.player_team
        step = st["step"]
        s.fill(BG)
        title = {"report": "팀 분석", "money": "구단 살림", "fa": "FA 시장"}[step]
        s.blit(self.f_title.render(title, True, ACCENT), (16, 12))
        sub = self.f_tiny.render(f"{team.name} · 잔고 {signed(st['view'].funds)}", True, DIM)
        s.blit(sub, (W - 16 - sub.get_width(), 20))
        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        x0, x1 = area.x + 14, area.right - 14
        rects: list[tuple[pygame.Rect, tuple]] = []
        y = self._draw_steps(s, x0, x1, area.y + 10, step, {"report", "money", "fa"}, rects)
        width = x1 - x0
        if step == "report":
            rep = self._season_report()
            rows = self._spot_rows(rep, st["spot"], width, "stove") if st["spot"] else self._report_rows(rep, width)
        elif step == "money":
            rows = self._money_rows(width)
        else:
            rows = self._fa_step_rows(width)
        self._draw_rows(s, pygame.Rect(area.x, y, area.width, area.bottom - 6 - y), rows, st)
        st["rects"] = rects

        self.stove_btns = []
        r1 = pygame.Rect(16, BTN_Y, 130, BTN_H)
        r2 = pygame.Rect(r1.right + 8, BTN_Y, W - 32 - 138, BTN_H)
        back = "시상식" if step == "report" else "이전"
        nxt = {"report": "다음: 구단 살림", "money": "다음: FA", "fa": "결정하고 오프시즌"}[step]
        for r, label, color, what in ((r1, back, BTN_ALT, "back"), (r2, nxt, BTN, "next")):
            pygame.draw.rect(s, color, r, border_radius=14)
            t = self.f_big.render(label, True, TEXT)
            s.blit(t, t.get_rect(center=r.center))
            self.stove_btns.append((r, what))

    def _handle_stove(self, ev: pygame.event.Event) -> bool:
        st = self.stove
        if self._scroll_event(ev, st):
            return True
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                self._stove_back()
            elif ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._stove_next()
            return True
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        for r, what in getattr(self, "stove_btns", []):
            if r.collidepoint(ev.pos):
                if what == "back":
                    self._stove_back()
                else:
                    self._stove_next()
                return True
        for r, action in st["rects"] + st["hits"]:
            if r.collidepoint(ev.pos):
                self._stove_act(action)
                return True
        return True

    def _stove_act(self, action: tuple) -> None:
        st, team = self.stove, self.player_team
        kind = action[0]
        if kind == "step":
            st["step"], st["spot"], st["scroll"] = action[1], None, 0
        elif kind == "spot":
            st["spot"], st["back_scroll"], st["scroll"] = action[1], st["scroll"], 0
        elif kind == "back":
            st["spot"], st["scroll"] = None, st["back_scroll"]
        elif kind == "ticket":
            st["ticket"] = action[1]
        elif kind == "expand":
            st["expand"] = not st["expand"]
        elif kind == "cut":
            st["release"] ^= {action[1]}
        elif kind == "auto_money":
            view = st["view"]
            st["release"], st["ticket"] = set(AUTO.trim_payroll(team, view)), AUTO.choose_ticket(team, view)
            st["foreign"] = {}
            st["expand"] = AUTO.decide_expansion(team, view) if view.can_expand else False
        elif kind == "auto_fa":
            st["plan"] = {}
        elif kind == "foreign":
            x = action[1]
            now = st["foreign"].get(x)
            label = "맡김" if now is None else "재계약" if now else "안 함"
            nxt = FOREIGN_STATES[(FOREIGN_STATES.index(label) + 1) % len(FOREIGN_STATES)]
            if nxt == "맡김":
                st["foreign"].pop(x, None)
            else:
                st["foreign"][x] = nxt == "재계약"
        elif kind == "fa":
            x = action[1]
            now = st["plan"].get(x, "맡김")
            nxt = FA_STATES[(FA_STATES.index(now) + 1) % len(FA_STATES)]
            if nxt == "맡김":
                st["plan"].pop(x, None)
            else:
                st["plan"][x] = nxt
            if all(f.player is not x for f in st["fa"]):  # 보강 후보에서 조건을 낸 선수는 FA 단계 목록에도 넣는다
                st["fa"] += [f for f in st["fas_all"] if f.player is x]

    def _stove_back(self) -> None:
        st = self.stove
        order = [k for k, _ in STEPS]
        if st["spot"]:
            self._stove_act(("back",))
        elif st["step"] == "report":
            self.stove = None  # 시상식 화면으로 돌아간다
        else:
            st["step"], st["scroll"] = order[order.index(st["step"]) - 1], 0

    def _stove_next(self) -> None:
        st = self.stove
        if st["step"] == "fa":
            self._stove_done()
        else:
            order = [k for k, _ in STEPS]
            st["step"], st["spot"], st["scroll"] = order[order.index(st["step"]) + 1], None, 0

    def _stove_done(self) -> None:
        st = self.stove
        self._log({"e": "stove", "release": sorted(x.name for x in st["release"]), "ticket": st["ticket"],
                   "expand": st["expand"], "plan": [[self._owner(x), x.name, v] for x, v in st["plan"].items()],
                   "foreign": [[x.name, v] for x, v in st["foreign"].items()]})
        plan = {x: (None if v == "안 냄" else v) for x, v in st["plan"].items()}
        # 고른 선수는 집합이라 순서가 실행마다 다르다: 정리 대상 순서로 넘겨야 빈자리·드래프트 난수가 같은 결과를 낸다
        order = {x: i for i, x in enumerate(st["view"].candidates())}
        release = sorted(st["release"], key=lambda x: (order.get(x, len(order)), x.name))
        self.league.offices[self.player_team.short] = GuiOffice(release, st["ticket"], st["expand"], plan,
                                                                self.office_preset, dict(st["foreign"]))
        self.office_preset = []
        self.stove = None
        self.busy = ("offseason", "오프시즌을 진행하는 중...")

    # ---------- 트레이드 (플레이어 구단, FA 시장 뒤: 팀 분석 → 트레이드) ----------

    def _open_trade(self) -> None:
        desk = desk_of(self.off_state)
        team = self.player_team
        self.trade = {"desk": desk, "offers": desk.offers_for(team), "answered": {}, "partner": None,
                      "theirs": None, "ours": None, "cash": 0, "msg": "", "ok": False, "rects": [], "hits": [],
                      "tab": "report", "report": None, "suggest": {}, "spot": None, "scroll": 0, "drag": None,
                      "back_scroll": 0}  # 팀 분석부터 보고 트레이드로

    def _open_season_trade(self) -> None:
        """정규시즌 허브에서 트레이드 화면을 연다 (마감일 경기 전까지). 받은 제안은 열 때마다 그때 형편으로 다시 찾는다."""
        season, team = self.season, self.player_team
        desk = SeasonDesk(season, season.human)
        self.trade = {"desk": desk, "offers": desk.offers_for(team), "answered": {}, "partner": None,
                      "theirs": None, "ours": None, "cash": 0, "msg": "", "ok": False, "rects": [], "hits": [],
                      "tab": "trade", "report": None, "suggest": {}, "spot": None, "scroll": 0, "drag": None,
                      "back_scroll": 0, "season": True}

    def _fa_result_rows(self, width: int) -> list[tuple]:
        """방금 끝난 FA 시장에서 우리 구단과 얽힌 결과 (오프시즌 트레이드 화면 첫머리)."""
        if self.trade.get("season") or self.off_state is None:
            return []
        me = self.player_team
        moves = [m for m in self.off_state.report.fa_moves if me in (m.team, m.origin)]
        rows: list[tuple] = [("head", 28, "FA 시장 결과", f"잔고 {signed(me.funds)}")]
        if not moves:
            rows += self._text_rows("우리 구단과 얽힌 계약이 없어요", width, DIM, self.f_tiny)
        for m in moves:
            who = f"{m.player.name} {self._kind(m.player)} {m.player.overall:.0f}"
            if m.team is me:
                cost = f"계약금 {money(m.bonus)}" + (f" + 보상금 {money(m.compensation)}" if m.compensation else "")
                what = "재계약" if m.origin is me else f"영입 ({m.origin.short}에서)"
                rows += self._text_rows(f"{who}: {what} · {cost} · 연봉 {money(m.salary)} · {m.years}년",
                                        width, BALL_ON, self.f_tiny)
            elif m.team is None:
                rows += self._text_rows(f"{who}: 계약한 구단이 없어 리그를 떠났어요", width, DIM, self.f_tiny)
            else:
                got = f" · 보상금 {money(m.compensation)} 받음" if m.compensation else ""
                rows += self._text_rows(f"{who}: {m.team.short}로 떠났어요{got}", width, OUT_ON, self.f_tiny)
        rows.append(("gap", 8))
        return rows

    def _trade_rows(self, team) -> list:
        desk = self.trade["desk"]
        return sorted(desk.shop(team), key=lambda x: -x.overall)[:TRADE_ROWS]

    def _trade_name(self, x) -> str:
        kind = POS_SHORT.get(x.position, x.position) if hasattr(x, "position") else _star_pos(x.role)
        return f"{x.name} {kind} {x.overall:.0f}"

    def _trade_info(self, x) -> str:
        desk = self.trade["desk"]
        left = control_years(x)
        until = f"계약 {left}년" if x.pro_years >= 8 else f"FA까지 {left}년"
        return f"{x.name} {x.age}세 · 연봉 {money(desk.pay(x))} · {until}"

    def _draw_trade(self, s: pygame.Surface) -> None:
        tr, team = self.trade, self.player_team
        desk = tr["desk"]
        s.fill(BG)
        s.blit(self.f_title.render("팀 분석" if tr["tab"] == "report" else "트레이드", True, ACCENT), (16, 12))
        sub = self.f_tiny.render(f"{team.name} · 잔고 {signed(team.funds)}", True, DIM)
        s.blit(sub, (W - 16 - sub.get_width(), 20))
        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        x0, x1, y = area.x + 14, area.right - 14, area.y + 10
        rects: list = []

        def text(t: str, color=DIM, font=None) -> None:
            nonlocal y
            for part in _wrap(t, font or self.f_tiny, x1 - x0):
                s.blit((font or self.f_tiny).render(part, True, color), (x0, y))
                y += 19

        def button(r: pygame.Rect, label: str, what, on: bool = False, color=None) -> None:
            pygame.draw.rect(s, color or (BTN if on else CARD), r, border_radius=8)
            t = self.f_small.render(label, True, TEXT)
            s.blit(t, t.get_rect(center=r.center))
            rects.append((r, what))

        if tr.get("season"):
            y = self._draw_steps(s, x0, x1, y, tr["tab"], {"report", "trade"}, rects,
                                 [("report", "팀 분석"), ("trade", "시즌 중 트레이드")])
        else:
            y = self._draw_steps(s, x0, x1, y, tr["tab"], {"report", "trade"}, rects)
        if tr["tab"] == "report":
            rep = self._trade_report()  # 트레이드가 성사되면 다시 만든다
            width = x1 - x0
            rows = self._spot_rows(rep, tr["spot"], width, "trade") if tr["spot"] else (
                self._fa_result_rows(width) + self._report_rows(rep, width))
            self._draw_rows(s, pygame.Rect(area.x, y, area.width, area.bottom - 6 - y), rows, tr)
            tr["rects"] = rects
            self._draw_trade_button(s)
            return

        s.blit(self.f_mid_b.render("받은 제안", True, ACCENT), (x0, y))
        y += 24
        if not tr["offers"]:
            text("지금은 들어온 제안이 없어요")
        for i, o in enumerate(tr["offers"]):
            cash = ""
            if o.cash:
                cash = f" + 현금 {money(abs(o.cash))} " + ("받음" if o.cash > 0 else "줌")
            text(f"{o.a.short}: {self._trade_name(o.x)} 받고 {self._trade_name(o.y)} 줌{cash}", TEXT)
            done = tr["answered"].get(i)
            if done:
                text(done)
            else:
                bw = 70
                button(pygame.Rect(x1 - 2 * bw - 6, y, bw, 26), "받기", ("accept", i), color=BTN)
                button(pygame.Rect(x1 - bw, y, bw, 26), "거절", ("reject", i))
                gain = desk.gain(team, o)
                s.blit(self.f_tiny.render(f"우리 평가 {signed(round(gain))} (0보다 크면 이득)", True, DIM), (x0, y + 5))
                y += 30
        y += 4
        s.blit(self.f_mid_b.render(f"제안하기 ({desk.player_count[team]}/{PLAYER_TRADES}건)", True, ACCENT), (x0, y))
        y += 26
        others = [t for t in desk.teams if t is not team]
        cw = (x1 - x0 - 12) // 3
        for k, t in enumerate(others):
            r = pygame.Rect(x0 + (k % 3) * (cw + 6), y + (k // 3) * 30, cw, 26)
            button(r, t.short, ("partner", t), tr["partner"] is t)
        y += ((len(others) + 2) // 3) * 30 + 4
        partner = tr["partner"]
        if partner is None:
            text("상대 구단을 고르면 선수 목록이 나와요. 받을 선수와 줄 선수를 하나씩 고르고 현금을 정해 제안해요."
                 " 상대는 앞으로 몇 시즌의 기량·연봉과 자기 돈 사정으로 따져 이득이면 받아요."
                 " 초록색 선수는 팀 분석의 보강할 자리를 메울 수 있어요.")
        else:
            half = (x1 - x0 - 8) // 2
            for col, t in enumerate((partner, team)):  # 구단 돈 사정: 잔고와 국내 연봉 총액 (상한 80억)
                v = desk.views[t]
                cx = x0 + col * (half + 8)
                s.blit(self.f_tiny.render(f"받을 선수 ({t.short})" if t is partner else "줄 선수 (우리)", True, DIM), (cx, y))
                s.blit(self.f_tiny.render(f"잔고 {t.funds / 10000:+.0f}억 · 연봉 {v.payroll / 10000:.0f}/{SALARY_CAP // 10000}억", True, DIM),
                       (cx, y + 16))
            y += 36
            top = y
            for col, (owner, key) in enumerate(((partner, "theirs"), (team, "ours"))):
                y = top
                for x in self._trade_rows(owner):
                    r = pygame.Rect(x0 + col * (half + 8), y, half, 22)
                    on = tr[key] is x
                    pygame.draw.rect(s, BTN if on else CARD, r, border_radius=6)
                    want = key == "theirs" and self._trade_report().wanted(x)
                    nt = self.f_tiny.render(self._trade_name(x), True, BALL_ON if want and not on else TEXT)
                    s.blit(nt, (r.x + 6, r.y + 3))
                    extra = self.f_tiny.render(f"{x.age}세 {desk.pay(x) / 10000:.1f}억", True, DIM)
                    if r.x + 6 + nt.get_width() + 6 + extra.get_width() <= r.right - 5:
                        s.blit(extra, (r.right - 5 - extra.get_width(), r.y + 3))
                    rects.append((r, (key, x)))
                    y += 24
            y = top + TRADE_ROWS * 24 + 2
            for key, label in (("theirs", "받음"), ("ours", "줌")):
                if tr[key] is not None:
                    text(f"{label}: {self._trade_info(tr[key])}", TEXT)
            if tr["theirs"] is not None:
                rp = self._trade_report()
                x = tr["theirs"]
                spot = rp.spot_of(x)
                text(f"오면 {rp.fit(x)}" + (f" · {spot.name} 보강" if rp.wanted(x) else ""),
                     BALL_ON if rp.wanted(x) else DIM)
            cash = tr["cash"]
            label = "현금 없음" if not cash else f"현금 {money(abs(cash))} " + ("우리가 줌" if cash > 0 else "받음")
            button(pygame.Rect(x0, y, 44, 28), "−", ("cash", -TRADE_CASH_STEP))
            t = self.f_small.render(label, True, TEXT)
            s.blit(t, (x0 + 52, y + 5))
            button(pygame.Rect(x0 + 200, y, 44, 28), "+", ("cash", TRADE_CASH_STEP))
            ready = tr["theirs"] is not None and tr["ours"] is not None
            button(pygame.Rect(x1 - 90, y, 90, 28), "제안", ("propose", None), color=BTN if ready else BTN_ALT)
            y += 34
        if tr["msg"]:
            text(tr["msg"], BALL_ON if tr["ok"] else OUT_ON)
        tr["rects"] = rects
        self._draw_trade_button(s)

    def _draw_trade_button(self, s: pygame.Surface) -> None:
        self.trade_btns = []
        r = pygame.Rect(16, BTN_Y, W - 32, BTN_H)
        pygame.draw.rect(s, BTN, r, border_radius=14)
        report = self.trade["tab"] == "report"  # 팀 분석 탭에서는 트레이드 탭으로 넘어가는 버튼
        done = "허브로 돌아가기" if self.trade.get("season") else "트레이드 마치기"
        t = self.f_big.render("트레이드로" if report else done, True, TEXT)
        s.blit(t, t.get_rect(center=r.center))
        self.trade_btns.append((r, "tab" if report else "done"))

    def _handle_trade(self, ev: pygame.event.Event) -> bool:
        if self.trade["tab"] == "report" and self._scroll_event(ev, self.trade):
            return True
        if ev.type == pygame.KEYDOWN:
            if ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._trade_next()
            elif ev.key == pygame.K_ESCAPE and self.trade["spot"]:
                self.trade["spot"], self.trade["scroll"] = None, self.trade["back_scroll"]
            return True
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        for r, _ in getattr(self, "trade_btns", []):
            if r.collidepoint(ev.pos):
                self._trade_next()
                return True
        tr = self.trade
        for r, action in tr["rects"] + (tr["hits"] if tr["tab"] == "report" else []):
            if not r.collidepoint(ev.pos):
                continue
            kind, value = action[0], (action[1] if len(action) > 1 else None)
            if kind == "step":
                tr["tab"], tr["spot"], tr["scroll"] = value, None, 0
            elif kind == "spot":
                tr["spot"], tr["back_scroll"], tr["scroll"] = value, tr["scroll"], 0
            elif kind == "back":
                tr["spot"], tr["scroll"] = None, tr["back_scroll"]
            elif kind == "fill":
                partner, theirs, ours, cash = value
                tr.update(partner=partner, theirs=theirs, ours=ours, cash=cash, tab="trade", spot=None,
                          ok=True, msg="추천 조건을 채웠어요. 확인하고 제안을 눌러요")
            elif kind in ("accept", "reject"):
                self._trade_answer(value, kind == "accept")
            elif kind == "partner":
                tr["partner"], tr["theirs"], tr["msg"] = value, None, ""
            elif kind in ("theirs", "ours"):
                tr[kind] = value
            elif kind == "cash":
                tr["cash"] = max(-CASH_MAX, min(CASH_MAX, tr["cash"] + value))
            elif kind == "propose" and tr["theirs"] is not None and tr["ours"] is not None:
                self._trade_propose(tr["partner"], tr["theirs"], tr["ours"], tr["cash"])
            return True
        return True

    def _trade_next(self) -> None:
        """아래 버튼·Enter: 팀 분석 탭이면 트레이드 탭으로, 트레이드 탭이면 트레이드를 마친다."""
        if self.trade["tab"] == "report":
            self.trade["tab"] = "trade"
        else:
            self._trade_done()

    def _trade_answer(self, i: int, accept: bool) -> None:
        tr = self.trade
        if i in tr["answered"] or not 0 <= i < len(tr["offers"]):
            return
        if tr.get("season"):  # 시즌 중: 성사된 거래만 그대로 기록한다 (이어 하기에서 다시 넣는다)
            offer = tr["offers"][i]
            why = tr["desk"].check(offer, auto=True) if accept else ""
            tr["answered"][i] = "거절했어요" if not accept else ("안 됨: " + why) if why else "성사"
            if accept and not why:
                self._season_trade_log(offer, "받음")
                tr["answered"][i] = "성사: " + tr["desk"].report.trades[-1].text()
                tr["report"] = None
            return
        if accept:
            offer = tr["offers"][i]
            why = tr["desk"].check(offer, auto=True)
            tr["answered"][i] = ("안 됨: " + why) if why else "성사: " + tr["desk"].execute(offer, "받음").text()
            tr["report"] = None
        else:
            tr["answered"][i] = "거절했어요"
        self._log({"e": "accept" if accept else "reject", "i": i})

    def _season_trade_log(self, offer, kind: str) -> None:
        """시즌 중 트레이드를 진행 기록과 같은 길(_desk_apply)로 넣는다."""
        self._desk_apply({"e": "strade", "a": offer.a.short, "x": offer.x.pid, "b": offer.b.short, "y": offer.y.pid,
                          "cash": offer.cash, "kind": kind})

    def _trade_propose(self, partner, theirs, ours, cash: int) -> None:
        tr = self.trade
        if tr.get("season"):
            offer = TradeOffer(self.player_team, ours, partner, theirs, cash)
            desk = tr["desk"]
            why = "" if desk.player_count.get(self.player_team, 0) < PLAYER_TRADES else f"한 시즌에 {PLAYER_TRADES}건까지예요"
            why = why or desk.check(offer) or (desk.check(offer, auto=True) if cash < 0 else "")
            if not why and desk.needed_cash(offer):
                more = cash + desk.needed_cash(offer)
                hint = (f"현금을 {money(more)}까지 얹으면 받을 것 같아요" if more > 0 else
                        f"받는 현금을 {money(-more)}로 줄이면 받을 것 같아요")
                why = f"{partner.short}에서 거절했어요 — " + (hint if abs(more) <= CASH_MAX else "가치 차이가 너무 커요")
            if why:
                tr["ok"], tr["msg"] = False, "안 됨: " + why
                return
            self._season_trade_log(offer, "제안")
            tr["ok"], tr["msg"] = True, "성사: " + desk.report.trades[-1].text()
            tr["report"] = None
            tr["theirs"] = tr["ours"] = None
            tr["cash"] = 0
            return
        ok, msg = tr["desk"].propose(TradeOffer(self.player_team, ours, partner, theirs, cash))
        tr["ok"], tr["msg"] = ok, ("성사: " if ok else "안 됨: ") + msg
        if ok:
            tr["report"] = None
            tr["theirs"] = tr["ours"] = None
            tr["cash"] = 0
            self._log({"e": "propose", "partner": partner.short, "theirs": theirs.name, "ours": ours.name,
                       "cash": cash})

    def _trade_done(self) -> None:
        if self.trade.get("season"):
            self.trade = None  # 허브로 돌아간다
            return
        self._log({"e": "trade_done"})
        self.off_state.player_done = True
        self.trade = None
        self._start_worker()

    # ---------- 감독·스카우트·드래프트 (트레이드 뒤, 작업 스레드가 묻는 대로) ----------

    def _office(self) -> "GuiOffice | None":
        office = self.league.offices.get(self.player_team.short) if self.player_team is not None else None
        return office if isinstance(office, GuiOffice) else None

    def _start_worker(self) -> None:
        """오프시즌 뒷부분(컴퓨터 구단 트레이드·감독·스카우트·드래프트·재편)을 작업 스레드에서 돌린다.
        우리 구단 차례가 오면 GuiOffice가 물음을 걸어 두고 기다리고, update가 그 물음을 화면으로 연다."""
        state, out = self.off_state, {}
        self.worker_out = out

        def run() -> None:
            try:
                out["report"] = self.league.end_offseason(state)
            except BaseException as e:  # 화면 스레드에서 다시 던진다
                out["error"] = e

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def _poll_worker(self) -> None:
        if self.worker is None or self.staff is not None:
            return
        if not self.worker.is_alive():
            self.worker.join()
            self.worker = None
            if "error" in self.worker_out:
                raise self.worker_out["error"]
            self._offseason_over(self.worker_out["report"])
            return
        office = self._office()
        ask = office.pending if office is not None else None
        if ask is not None:
            kind, payload, auto = ask
            self.staff = {"kind": kind, "payload": payload, "auto": auto, "choice": auto, "scroll": 0, "drag": None,
                          "hits": [], "rects": []}

    def _draw_wait(self, s: pygame.Surface) -> None:
        s.fill(BG)
        self._pill(s, "오프시즌을 마무리하는 중...", (W // 2, H // 2), BG, ACCENT, self.f_big)

    def _year_label(self, year: int) -> str:
        return f"{FIRST_SEASON + year - 1}"

    def _career_text(self, c: dict, scout: bool) -> str:
        span = f"{c['team']} {self._year_label(c['from'])}~{self._year_label(c['to'])}"
        end = {FIRE: "해임", EXPIRE: "결별"}.get(c["end"], c["end"])
        if scout:
            return f"{span} · {end}" + (f" ({c['note']})" if c.get("note") else "")
        return f"{span} · " + (f"평균 {c['rank']}위 · " if c.get("rank") else "") + end

    def _careers(self, person, scout: bool) -> list[str]:
        if not person.career:
            return ["프로 구단 경력 없음"]
        return [self._career_text(c, scout) for c in person.career[-2:]]

    def _verdict_options(self, verdict: Verdict) -> list[tuple[str, str]]:
        if verdict.expired:  # 계약이 끝나는 해: 프런트 의견이 해임이면 결별 쪽이 그 판정(해임)을 그대로 낸다
            return [(KEEP if verdict.verdict == KEEP else RENEW, "재계약"),
                    (FIRE if verdict.verdict == FIRE else EXPIRE, "결별")]
        return [(KEEP, "유임"), (FIRE, "해임")]

    def _prospect_kind(self, d: dict) -> str:
        school = "대졸" if d["age"] >= COLLEGE_AGE else "고졸"
        if "stuff" in d:
            kind = ("좌완 " if d["throws"] == "L" else "우완 ") + _star_pos(d["role"])
        else:
            kind = POS_SHORT.get(d["position"], d["position"])
        return f"{kind} · {school} {d['age']}세"

    def _key_label(self, key: tuple[str, str]) -> str:
        return POS_SHORT.get(key[1], key[1]) if key[0] == "B" else _star_pos(key[1])

    def _staff_rows(self, width: int) -> list[tuple]:
        sf = self.staff
        kind, payload, choice = sf["kind"], sf["payload"], sf["choice"]
        tiny, small = self.f_tiny, self.f_small
        rows: list[tuple] = []
        if kind in ("boss", "scout"):
            team, verdict = payload
            person = team.head if kind == "boss" else team.scout
            role = "감독" if kind == "boss" else "스카우트"
            rows.append(("head", 28, f"{person.name} {role}", f"평판 {person.reputation}"))
            if kind == "boss":
                rows += self._text_rows(f"{person.style} · 선발 교체 {person.hook} · 대타 {person.pinch} · 작전 {person.play}",
                                        width)
                rows += self._text_rows(FORTE_NOTE[forte(person)], width, DIM, tiny)
            else:
                rows += self._text_rows(f"전문 분야 {person.focus}", width)
            since = f"{self._year_label(person.hired)}부터" if person.hired else "리그 시작부터"
            rows += self._text_rows(f"{since} · {self._year_label(person.contract_end)}년까지 계약"
                                    + (" (올해 끝나요)" if verdict.expired else ""), width, DIM, tiny)
            rows.append(("gap", 6))
            if kind == "boss":
                rows.append(("head", 28, "이 감독과 함께한 성적", "순위 (시즌 전 전력 순위)"))
                mine = [r for r in team.record_log if r["year"] >= max(1, person.hired)]
                for r in mine[-4:]:
                    rows += self._text_rows(f"{self._year_label(r['year'])}  {r['rank']}위 (전력 {r['expect']}위) · {r['wins']}승",
                                            width)
                if not mine:
                    rows += self._text_rows("아직 기록이 없어요", width, DIM, tiny)
            else:
                rows.append(("head", 28, "이 스카우트가 뽑은 선수", "지명 해 · 순번 · 지금 기량"))
                start = max(1, person.hired)
                picks = sorted((x for x in team.org_batters + team.org_pitchers if x.draft_year and x.draft_year >= start),
                               key=lambda x: (x.draft_year, x.draft_pick))
                for x in picks[-8:]:
                    rows += self._text_rows(f"{self._year_label(x.draft_year)} {x.draft_pick}순위  {x.name} {self._kind(x)}"
                                            f" {x.age}세 · {x.overall:.0f}", width, TEXT, tiny)
                if not picks:
                    rows += self._text_rows("아직 뽑은 선수가 없어요", width, DIM, tiny)
            rows.append(("gap", 6))
            rows.append(("head", 28, "프런트 의견", ""))
            rows += self._text_rows(verdict.verdict + (f" — {verdict.reason}" if verdict.reason else ""), width,
                                    OUT_ON if verdict.leaves else BALL_ON)
            rows.append(("gap", 4))
            rows.append(("buttons", 42, [(label, ("choice", v), choice == v) for v, label in self._verdict_options(verdict)]))
            rows += self._text_rows(f"해임·결별하면 바로 다음 화면에서 새 {role}를 골라요. 해임하면 평판이 8, "
                                    "결별하면 3 떨어져요. 육성·운영 능력과 스카우트 실력은 구단도 몰라요.", width, DIM, tiny)
        elif kind in ("hire_boss", "hire_scout"):
            team, pool = payload
            scout = kind == "hire_scout"
            rows += self._text_rows(("새 스카우트" if scout else "새 감독") + "를 골라요. 평판 순이에요. 평판은 실제 "
                                    + ("실력을" if scout else "육성·운영 능력을") + " 어느 정도만 반영해요.", width, DIM, tiny)
            if not scout:
                squad = team.batters + team.all_pitchers
                age = sum(x.age for x in squad) / len(squad)
                young = sum(1 for x in team.org_batters + team.org_pitchers if x.age <= 25 and x.potential >= x.overall + 5)
                rows += self._text_rows(f"우리 1군 평균 {age:.1f}세, 더 클 여지가 있는 25세 이하 {young}명. 키울 선수가 많으면 육성, "
                                        "지금 순위를 다투면 운영 쪽이 맞아요.", width, DIM, tiny)
                rows += self._text_rows("성향: " + " / ".join(f"{k}은 {v}" for k, v in STYLE_NOTE.items()), width, DIM, tiny)
            best = max(pool, key=lambda m: m.reputation).name
            for m in sorted(pool, key=lambda m: -m.reputation):
                lines = [(f"{m.name} · 평판 {m.reputation}", TEXT, small)]
                if scout:
                    lines.append((f"전문 분야 {m.focus}", DIM, tiny))
                else:
                    lines.append((FORTE_NOTE[forte(m)], ACCENT if forte(m) != "두루" else DIM, tiny))
                    lines.append((f"{m.style} · 선발 교체 {m.hook} · 대타 {m.pinch} · 작전 {m.play}", DIM, tiny))
                lines += [(c, DIM, tiny) for c in self._careers(m, scout)]
                rows.append(self._card(lines, ("추천", ACCENT) if m.name == best else None,
                                       BTN if m.name == choice else CARD, ("choice", m.name)))
        elif kind == "draft_mode":
            turn, cands = payload
            sc = turn.team.scout
            rows.append(("head", 28, "신인 드래프트", f"우리 첫 지명 전체 {turn.number}순위"))
            need = Counter(turn.open_keys)
            rows += self._text_rows(f"빈자리 {len(turn.open_keys)}곳: " + ", ".join(
                self._key_label(k) + (f" {n}" if n > 1 else "") for k, n in need.items()), width)
            if turn.needs:
                rows += self._text_rows("부족한 자리: " + ", ".join(self._key_label(k) for k in turn.needs), width, ACCENT)
            rows += self._text_rows(f"스카우트 {sc.name} (전문 {sc.focus}) · 순위가 낮은 팀부터 라운드마다 한 명씩, "
                                    "빈자리와 같은 포지션이나 부족한 자리(빈자리 하나 대신, 자리마다 인원 ±1까지)를 "
                                    "지명해요", width, DIM, tiny)
            rows.append(("gap", 6))
            rows.append(("buttons", 44, [("직접 지명", ("choice", "direct"), choice == "direct"),
                                         ("스카우트에게 맡기기", ("choice", "auto"), choice == "auto")]))
            rows += self._text_rows("직접 지명하면 우리 차례마다 스카우트 보고서 상위 10명 중에서 골라요. "
                                    "중간에 남은 지명을 맡길 수도 있어요. 맡기면 스카우트 평가 1위를 뽑되 "
                                    "부족한 자리 선수는 평가를 조금 높게 쳐요.", width, DIM, tiny)
            rows.append(("gap", 6))
            rows.append(("head", 28, "스카우트 보고서 상위", "평가 · 본 잠재력"))
            for c in sorted(cands, key=lambda c: -c.grade)[:5]:
                d = c.prospect.data
                rows += self._text_rows(f"{d['name']} {self._prospect_kind(d)} · {c.grade:.1f} · {c.seen_potential:.0f}",
                                        width, TEXT, tiny)
        elif kind == "foreign":
            team, fkind, cands, advice = payload
            what = "선발 투수" if fkind == "P" else "타자"
            rows.append(("head", 28, f"외국인 {what} 영입", f"남은 후보 {len(cands)}명"))
            rows += self._text_rows(f"순위가 낮은 팀부터 빈자리마다 한 명씩 데려와요. 기량은 스카우트 {team.scout.name}"
                                    f"(전문 {team.scout.focus})가 본 값이에요. 이름은 계약할 때 정해지고, 연봉은 기량에 따라 "
                                    f"최대 {money(FOREIGN_NEW_PAY)}예요.", width, DIM, tiny)
            if fkind == "B":
                rows += self._text_rows("타자는 그 포지션 우리 주전보다 얼마나 나아 보이는지로 추천해요.", width, DIM, tiny)
            rows += self._text_rows("본 기량은 틀릴 수 있어요. 기량이 비슷하면 유형·몸 상태·나이(35세부터 재계약 안 함)를 보고 골라요.",
                                    width, DIM, tiny)

            def score(c) -> float:
                return c.seen - (c.starter if fkind == "B" else 0)
            ranked = sorted(cands, key=lambda c: -score(c))[:FOREIGN_SHOWN]
            if advice not in ranked:
                ranked[-1] = advice
            for n, c in enumerate(ranked, 1):
                d = c.data
                if fkind == "P":
                    head = f"후보 {n} · {'좌완' if d['throws'] == 'L' else '우완'} 선발 · {d['age']}세"
                    sub = f"본 기량 {c.seen:.1f}"
                else:
                    bats = {"R": "우타", "L": "좌타", "S": "양타"}.get(d["bats"], d["bats"])
                    head = f"후보 {n} · {POS_SHORT.get(d['position'], d['position'])} {bats} · {d['age']}세"
                    sub = f"본 기량 {c.seen:.1f} · " + (f"우리 주전 {c.starter:.1f}" if c.starter else "우리 주전 없음")
                rows.append(self._card([(head, TEXT, small), (sub, DIM, tiny), (" · ".join(foreign_traits(c)), DIM, tiny)],
                                       ("추천", ACCENT) if c is advice else None,
                                       BTN if c.id == choice else CARD, ("choice", c.id)))
            sf["labels"] = {c.id: f"후보 {n}" for n, c in enumerate(ranked, 1)}
        else:  # pick
            turn, cands = payload
            need = Counter(turn.open_keys)
            rows.append(("head", 28, f"{turn.round}라운드 · 전체 {turn.number}순위", f"빈자리 {len(turn.open_keys)}곳"))
            rows += self._text_rows("남은 빈자리: " + ", ".join(
                self._key_label(k) + (f" {n}" if n > 1 else "") for k, n in need.items()), width, DIM, tiny)
            if turn.needs:
                rows += self._text_rows("부족한 자리: " + ", ".join(self._key_label(k) for k in turn.needs), width,
                                        ACCENT, tiny)
            rows.append(("buttons", 38, [("남은 지명 스카우트에게 맡기기", ("choice", "auto"), choice == "auto")]))
            best = AUTO.choose_pick(turn, cands)
            ranked = sorted(cands, key=lambda c: -c.grade)[:DRAFT_SHOWN]
            if best not in ranked:
                ranked[-1] = best
            for c in ranked:
                d = c.prospect.data
                lines = [(f"{d['name']} {self._prospect_kind(d)}", TEXT, small),
                         (f"평가 {c.grade:.1f} · 본 잠재력 {c.seen_potential:.0f}", DIM, tiny)]
                lines += [(part, DIM, tiny) for part in _wrap(c.prospect.line, tiny, width - 8)[:2]]
                tag = ("추천", ACCENT) if c is best else ("부족한 자리", DIM) if c.prospect.key in turn.needs else None
                rows.append(self._card(lines, tag,
                                       BTN if d["name"] == choice else CARD, ("choice", d["name"])))
            rows += self._text_rows("평가는 우리 스카우트가 본 잠재력 × 0.7 + 지금 기량 × 0.3이에요. 실제 잠재력은 몰라요.",
                                    width, DIM, tiny)
            picks = self.off_state.report.picks if self.off_state is not None else []
            if picks:
                rows.append(("gap", 6))
                rows.append(("head", 28, "앞선 지명", "최근 순서"))
                for pk in reversed(picks[-PICKS_SHOWN:]):
                    mine = pk.team is self.player_team
                    rows += self._text_rows(f"{pk.number}  {pk.team.short}  {pk.player.name} {self._kind(pk.player)}",
                                            width, ACCENT if mine else TEXT, tiny)
        return rows

    def _staff_button(self) -> str:
        sf = self.staff
        kind, choice = sf["kind"], sf["choice"]
        if kind in ("boss", "scout"):
            label = dict(self._verdict_options(sf["payload"][1]))[choice]
            return f"결정: {label}"
        if kind in ("hire_boss", "hire_scout"):
            return f"{choice} 데려오기"
        if kind == "draft_mode":
            return "직접 지명하기" if choice == "direct" else "스카우트에게 맡기기"
        if kind == "foreign":
            return f"{sf.get('labels', {}).get(choice, '추천 후보')} 데려오기"
        return "남은 지명 맡기기" if choice == "auto" else f"{choice} 지명"

    def _draw_staff(self, s: pygame.Surface) -> None:
        sf, team = self.staff, self.player_team
        kind = sf["kind"]
        s.fill(BG)
        title = {"boss": "감독 평가", "hire_boss": "새 감독", "scout": "스카우트 평가", "hire_scout": "새 스카우트",
                 "draft_mode": "신인 드래프트", "pick": "신인 드래프트", "foreign": "외국인 영입"}[kind]
        s.blit(self.f_title.render(title, True, ACCENT), (16, 12))
        sub = self.f_tiny.render(team.name, True, DIM)
        s.blit(sub, (W - 16 - sub.get_width(), 20))
        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        x0, x1 = area.x + 14, area.right - 14
        rects: list = []
        step = "draft" if kind in ("draft_mode", "pick") else "staff"
        y = self._draw_steps(s, x0, x1, area.y + 10, step, set(), rects)
        self._draw_rows(s, pygame.Rect(area.x, y, area.width, area.bottom - 6 - y), self._staff_rows(x1 - x0), sf)
        r = pygame.Rect(16, BTN_Y, W - 32, BTN_H)
        pygame.draw.rect(s, BTN, r, border_radius=14)
        t = self.f_big.render(self._staff_button(), True, TEXT)
        s.blit(t, t.get_rect(center=r.center))
        sf["rects"] = [(r, ("ok",))]

    def _handle_staff(self, ev: pygame.event.Event) -> bool:
        sf = self.staff
        if self._scroll_event(ev, sf):
            return True
        if ev.type == pygame.KEYDOWN:
            if ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._staff_answer()
            return ev.key != pygame.K_ESCAPE
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        for r, action in sf["rects"] + sf["hits"]:
            if r.collidepoint(ev.pos):
                if action[0] == "ok":
                    self._staff_answer()
                else:
                    sf["choice"] = action[1]
                return True
        return True

    def _staff_answer(self) -> None:
        """고른 답을 기록하고 작업 스레드에 넘긴다. 다음 물음은 update가 연다."""
        sf, self.staff = self.staff, None
        self._log({"e": "office", "k": sf["kind"], "v": sf["choice"]})
        self._office().answer(sf["choice"])

    def _draw_popup(self, s: pygame.Surface) -> None:
        title, lines = self.popup
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 170))
        s.blit(shade, (0, 0))
        width = W - 48
        body: list[str] = []
        for line in lines:
            body += _wrap(line, self.f_small, width - 32)
        h = 64 + 22 * len(body) + 36
        r = pygame.Rect(24, max(60, (H - h) // 2), width, h)
        pygame.draw.rect(s, PANEL, r, border_radius=14)
        pygame.draw.rect(s, ACCENT, r, 2, border_radius=14)
        s.blit(self.f_big.render(title, True, ACCENT), (r.x + 16, r.y + 16))
        y = r.y + 52
        for line in body:
            s.blit(self.f_small.render(line, True, TEXT), (r.x + 16, y))
            y += 22
        hint = self.f_tiny.render("눌러서 닫기", True, DIM)
        s.blit(hint, (r.right - 16 - hint.get_width(), r.bottom - 26))

    def _do_busy(self) -> None:
        """안내 화면을 한 번 그린 뒤 부른다: 오프시즌 진행, 또는 다음 시즌 정규시즌 진행."""
        what, self.busy, self.busy_shown = self.busy[0], None, False
        if what == "offseason" and self.player_team is not None:
            # FA 시장까지 진행하고 트레이드 화면을 연다. 마치면 나머지(감독·스카우트·드래프트)를 진행한다
            self.off_state = self.league.start_offseason(self.season)
            self._open_trade()
        elif what in ("offseason", "offseason_end"):
            if what == "offseason":
                self.offseason = self.league.finish_year(self.season)
            else:
                self.offseason, self.off_state = self.league.end_offseason(self.off_state), None
            self._offseason_over(self.offseason)
        elif what == "next":
            old = self.season
            self._begin(self.league.begin_year(old.games_per_team, old.farm_games))
        elif what.startswith("desk:"):
            self._desk_run(what[5:])
        elif what in ("season", "resume"):
            # 새 게임의 첫 시즌, 또는 저장한 해의 시즌을 처음부터 다시 돌린 뒤 기록대로 따라간다
            self.title = None
            self._begin(self.league.begin_year(self.save.games, self.save.farm_games))
            if what == "resume" and self.save.log:
                self._replay(self.save.log)
                self.popup = ("이어 하기", [f"{self.season.year} 시즌, 저장한 곳에서 이어요."])

    def _begin(self, season) -> None:
        """새 시즌: 플레이어 구단이 있으면 하루씩 진행하는 허브로, 없으면 정규시즌을 한 번에 치르고 시상식으로."""
        if self._has_player():
            self._open_desk(season)
        else:
            season.play_regular_season()
            self._open_season(season)

    def _offseason_over(self, report) -> None:
        """오프시즌을 다 마친 뒤: 다음 해 시작 상태로 저장하고 우리 구단 소식을 띄운다."""
        self.offseason, self.off_state = report, None
        if self.save is not None:  # 다음 해 시작 상태로 저장 (기록은 비운다)
            self.save.start_year(self.league, self.season.games_per_team, self.season.farm_games)
        self.hall_tab, self.hall_scroll = self.hall_tabs.index("리그"), 0
        team = self.player_team
        if team is None:
            return
        lines = [f"{x.name} 내보냄 (예상 연봉 {money(pay)})" for t, x, pay in report.money_cuts if t is team]
        office = self.league.offices.get(team.short)
        gone = {x for t, x in report.retired + report.released if t is team}
        cut = {x for t, x, _ in report.money_cuts}
        lines += [f"{josa(x.name, "은는")} 은퇴·방출로 이미 떠났어요" for x in getattr(office, "release", [])
                  if x in gone and x not in cut]
        lines += report.news_of(team)
        for role, changes in (("감독", report.manager_changes), ("스카우트", report.scout_changes)):
            for c in changes:
                if c.team is not team:
                    continue
                with_ = "과" if role == "감독" else "와"
                lines.append(f"{c.old.name} {role} 재계약" if c.new is None
                             else f"새 {role} {c.new.name} (평판 {c.new.reputation}) — {c.old.name} {role}{with_} 결별")
        rookies = [f"{p.player.name}({self._kind(p.player)})" for p in report.picks if p.team is team]
        if rookies:
            more = f" 외 {len(rookies) - 5}명" if len(rookies) > 5 else ""
            lines.append(f"신인 {len(rookies)}명 지명: " + ", ".join(rookies[:5]) + more)
        self.popup = (f"{team.name} 구단 소식", lines or ["별일 없었어요"])

    def _next_post_game(self) -> None:
        """앞 경기 결과를 시리즈에 넣고 다음 포스트시즌 경기를 꺼낸다. 다 끝났으면 None."""
        self.post_next = next(self.post_iter, None)

    def _back_to_hall(self) -> None:
        """포스트시즌 경기를 다 본 뒤: 결과를 넣고 포스트시즌 탭으로 돌아간다."""
        self._next_post_game()
        self._log({"e": "game", **({"cmds": self.game_cmds} if self.game_cmds else {})})
        self.hall, self.hall_tab, self.hall_scroll = True, self.hall_tabs.index("포스트시즌"), 10 ** 6

    # ---------- 정규시즌: 우리 경기를 하루씩 (플레이어 구단) ----------
    # 허브(오늘)에서 다음 경기를 화면으로 보거나 결과만 내고, 주·올스타·시즌 끝까지 건너뛴다.
    # 운영 방침·타순·투수진은 경기일 사이에만 바꾼다. 진행 기록에는 마친 경기일 수와 그날 넣은 지시를 남긴다.

    def _has_player(self) -> bool:
        return bool(self.league is not None and self.league.player and self.league.player.get("team"))

    def _open_desk(self, season) -> None:
        self.season = season
        mine = self.league.player["team"]
        self.player_team = next(t for t in season.teams if t.short == mine)
        self.hall, self.watching, self.popup = False, False, None
        self.desk = {"page": "hub", "scroll": 0, "hits": [], "rects": [], "sel": None, "mode": "closer",
                     "rec": "bat", "rec_cache": {}}
        self.day_iter = None  # 진행 중인 경기일 (Season.day_games 생성기)
        self.day_next = None  # 그날 치를 차례가 된 우리 경기 (더블헤더 2차전 같은)
        self.day_d, self.day_k = 0, -1  # 진행 중인 경기일과 그날 몇 번째 우리 경기인지
        self.day_cmds: dict[tuple[int, int], list[dict]] = {}  # (경기일, k) → 지시. 그날을 마치면 기록에 남긴다
        self.logged_to = season.day_idx  # 진행 기록에 남긴 마친 경기일 수
        self.post_iter = self.post_next = None  # 시상식 화면 상태 (정규시즌이 끝나면 _open_season이 연다)
        self.stove = self.trade = self.offseason = None

    def _close_desk(self) -> None:
        """정규시즌이 끝났다: 시상식 화면으로."""
        self.desk, self.watching, self.day_iter, self.day_next = None, False, None, None
        self._open_season(self.season)

    def _day_step(self):
        """경기일을 다음 우리 경기 앞까지 진행한다 (없으면 새 경기일을 연다). 우리 경기면 그 경기, 하루가 끝나면 None."""
        if self.day_iter is None:
            self.day_iter = self.season.day_games(self.player_team)
            self.day_d, self.day_k = self.season.day_idx, -1
        g = next(self.day_iter, None)
        if g is None:
            self.day_iter = None
            return None
        self.day_k += 1
        return g

    def _desk_logged(self) -> None:
        """마친 경기일까지를 진행 기록에 남긴다 (그날들의 지시와 함께)."""
        to = self.season.day_idx
        done = sorted(k for k in self.day_cmds if k[0] < to)
        cmds = [[d, k, self.day_cmds.pop((d, k))] for d, k in done]
        cmds = [c for c in cmds if c[2]]
        if to > self.logged_to or cmds:
            self._log({"e": "day", "to": to, **({"cmds": cmds} if cmds else {})})
            self.logged_to = to

    def _desk_run(self, what: str) -> None:
        """watch: 다음 우리 경기를 화면으로. sim: 다음 우리 경기까지 결과만. week·star·end: 일주일·올스타 휴식·시즌 끝까지."""
        season, me = self.season, self.player_team
        if self.day_next is not None:  # 그날 남은 우리 경기부터
            if what == "watch":
                self._watch(self.day_next)
                return
            self.day_next = None
            while self._day_step() is not None:
                pass
            if what == "sim":
                what = "done"
        start = season.dates[season.day_idx] if not season.is_over else None
        mark = self._skip_mark() if what in ("week", "star", "end") else None
        while what != "done" and not season.is_over:
            d = season.day_idx
            date = season.dates[d]
            if (what == "week" and (date - start).days >= 7) or (what == "star" and date > season.all_star_date):
                break
            ours = any(me in pair for pair in season.days[d])
            while (g := self._day_step()) is not None:
                if what == "watch":
                    self._desk_logged()
                    self._watch(g)
                    return
            if what in ("watch", "sim") and ours:
                if what == "watch":
                    self.popup = ("우천 취소", [f"{date_label(date)} 우리 경기는 비로 열리지 못했어요."])
                break
        self._desk_logged()
        summary = self._skip_summary(mark) if mark is not None and not self.replaying else None
        if season.is_over:
            self._close_desk()
        if summary is not None:
            self.popup = summary

    def _skip_mark(self) -> dict:
        """여러 날을 한 번에 넘기기 전 상태 (넘긴 뒤 요약과 견준다)."""
        season, me = self.season, self.player_team
        st = season.standings[me]
        return {"day": season.day_idx, "results": len(season.results), "rank": season.ranked().index(st) + 1,
                "moves": len(season.moves), "injuries": len(season.injuries), "trades": len(season.trade_log.trades),
                "star": season.all_star is not None and season.all_star.game is not None}

    def _skip_summary(self, mark: dict) -> tuple[str, list[str]]:
        """넘긴 기간에 우리 구단에 있었던 일: 성적·순위, 부상, 1군 이동, 트레이드, 올스타전."""
        season, me = self.season, self.player_team
        st = season.standings[me]
        mine = [r for r in season.results[mark["results"]:] if me in (r.away, r.home)]
        w = sum((r.away_runs > r.home_runs) == (r.away is me) and r.away_runs != r.home_runs for r in mine)
        t = sum(r.away_runs == r.home_runs for r in mine)
        rank = season.ranked().index(st) + 1
        first = date_label(season.dates[mark["day"]])
        last = date_label(season.dates[min(season.day_idx, len(season.dates)) - 1]) if season.day_idx else first
        lines = [f"{first} ~ {last}", f"{len(mine)}경기 {w}승 {len(mine) - w - t}패 {t}무 · {mark['rank']}위 → {rank}위"
                 f" (시즌 {st.w}승 {st.l}패 {st.t}무)"]
        hurt = [i for i in season.injuries[mark["injuries"]:] if i.team is me]
        for i in hurt[:4]:
            lines.append(f"부상: {i.player.name} {i.part} (약 {i.days}일)")
        if len(hurt) > 4:
            lines.append(f"부상 {len(hurt) - 4}명 더")
        moves = [m for m in season.moves[mark["moves"]:] if m.team is me and m.kind != "부상"]
        if moves:
            lines.append(f"1군 이동 {len(moves)}건: " + ", ".join(f"{m.up.name}↑" for m in moves[:4])
                         + (" ..." if len(moves) > 4 else ""))
        trades = season.trade_log.trades[mark["trades"]:]
        for tr in trades:
            if me in (tr.a, tr.b):
                got, gave = (tr.y, tr.x) if tr.a is me else (tr.x, tr.y)
                lines.append(f"트레이드: {gave.name} 주고 {got.name} 받음")
        if len(trades) and not any(me in (tr.a, tr.b) for tr in trades):
            lines.append(f"다른 구단 트레이드 {len(trades)}건 (기록 탭)")
        star = season.all_star
        if star is not None and star.game is not None and not mark["star"]:
            a, h = star.game.score
            lines.append(f"올스타전: {star.away} {a} : {h} {star.home}"
                         + (f" · MVP {star.mvp.player.name} ({star.mvp.team.short})" if star.mvp else ""))
            ours = [k.player.name for k in star.picks if k.team is me]
            lines.append("우리 올스타: " + (", ".join(ours) if ours else "없음"))
        if season.is_over:
            lines.append("정규시즌이 끝났어요. 시상식과 포스트시즌으로 넘어가요.")
        return ("그동안 있었던 일", lines)

    def _watch(self, g: Game) -> None:
        self.day_next = None
        self._set_game(g)
        self.watching = True
        self.drag = None
        self._manual_from_policy()

    def _manual_from_policy(self) -> None:
        """운영 방침이 "투수 교체 직접"이면 보는 우리 경기에서 처음부터 켠다 (지시로 남겨 이어 하기에서도 같다)."""
        me = self.player_team
        if me is not None and me.policy.get("relief") == "직접" and self._mine_in_game():
            self._order_act(("manual", True))

    def _desk_back(self) -> None:
        """화면으로 본 우리 경기가 끝났다: 그날의 남은 경기를 진행하고 허브로 (더블헤더면 2차전 앞에서 멈춘다)."""
        self.watching = False
        self.day_cmds[(self.day_d, self.day_k)] = list(self.game_cmds)
        self.day_next = self._day_step()
        self._desk_logged()
        self.desk["scroll"] = 0
        if self.season.is_over:
            self._close_desk()

    def _desk_replay(self, e: dict) -> None:
        """진행 기록의 경기일들을 다시 돌린다 (지시는 같은 차례 앞에서 다시 넣는다)."""
        season, me = self.season, self.player_team
        cmds = {(d, k): c for d, k, c in e.get("cmds", [])}
        while not season.is_over and season.day_idx < e["to"]:
            d = season.day_idx
            for k, g in enumerate(season.day_games(me)):
                g.play_through(me, cmds.get((d, k), []))
        self.logged_to = season.day_idx
        if season.is_over:
            self._close_desk()

    def _desk_apply(self, e: dict) -> None:
        """운영 방침·타순·투수진 바꾸기 (화면에서 누를 때와 이어 하기에서 다시 따라갈 때 같이 쓴다)."""
        me, kind = self.player_team, e["e"]
        if kind == "policy":
            if e["v"] is None:
                me.policy.pop(e["k"], None)
            else:
                me.policy[e["k"]] = e["v"]
            if e["k"] == "style":
                me.reorder_batters()  # 주전 기용 성향이 바뀌면 주전을 다시 고른다
        elif kind == "lineup":
            me.set_lineup_plan(e["plan"])
        elif kind == "rotation":
            me.set_rotation(e["order"])
        elif kind == "closer":
            me.set_closer(e["p"])
        elif kind == "win":
            me.win_pins = list(e["pins"])
        elif kind == "strade":  # 시즌 중 트레이드 (제안이 성사됐거나 받은 제안을 받았다)
            season = self.season
            teams = {t.short: t for t in season.teams}
            a, b = teams.get(e["a"]), teams.get(e["b"])
            x = next((z for z in a.org_batters + a.org_pitchers if z.pid == e["x"]), None) if a else None
            y = next((z for z in b.org_batters + b.org_pitchers if z.pid == e["y"]), None) if b else None
            if x is not None and y is not None:
                desk = SeasonDesk(season, season.human)
                offer = TradeOffer(a, x, b, y, e["cash"])
                if not desk.check(offer):
                    desk.execute(offer, e["kind"])
                    if e["kind"] == "제안":
                        season.player_trade_count[me] = season.player_trade_count.get(me, 0) + 1
        self._log(e)

    def _next_game_lines(self) -> list[tuple]:
        season, me = self.season, self.player_team
        g = self.day_next
        if g is not None:
            vs, home = (g.home, False) if g.away is me else (g.away, True)
            return [("오늘 남은 경기 · 지금 치를 차례" + (" (더블헤더)" if g.doubleheader else ""), ACCENT, self.f_tiny),
                    (f"{'vs' if home else '@'} {vs.name}", TEXT, self.f_mid_b),
                    (f"선발 {g.away.pitcher.name} : {g.home.pitcher.name}", DIM, self.f_tiny)]
        for d in range(season.day_idx, len(season.days)):
            pair = next((p for p in season.days[d] if me in p), None)
            if pair is None:
                continue
            away, home = pair
            vs = home if away is me else away
            where = "홈" if home is me else f"원정 · {home.park.name}"
            return [(f"다음 경기 · {date_label(season.dates[d])}", ACCENT, self.f_tiny),
                    (f"{'vs' if home is me else '@'} {vs.name}", TEXT, self.f_mid_b), (where, DIM, self.f_tiny)]
        return [("남은 경기 없음", DIM, self.f_small)]

    def _standing_rows(self) -> list[tuple]:
        season = self.season
        ranked = season.ranked()
        top = ranked[0]
        xs = (0, 24, 104, 140, 172, 204, 236, 286)
        rows: list[tuple] = [("cols", 22, ["", "팀", "경기", "승", "패", "무", "승률", "차"], xs, DIM, None)]
        for i, st in enumerate(ranked, 1):
            gb = season.games_behind(st, top)
            mine = st.team is self.player_team
            rows.append(("cols", 22, [str(i), st.team.short, str(st.games), str(st.w), str(st.l), str(st.t),
                                      f"{st.pct:.3f}"[1:] if st.pct < 1 else "1.000", f"{gb:g}" if gb else "-"],
                         xs, MINE if mine else ACCENT if i <= 5 else TEXT, MINE_BG if mine else None))
        return rows

    def _hub_rows(self, width: int) -> list[tuple]:
        season, me = self.season, self.player_team
        st = season.standings[me]
        rank = season.ranked().index(st) + 1
        rows: list[tuple] = [("head", 28, me.name, f"{rank}위 · {st.w}승 {st.l}패 {st.t}무")]
        rows.append(self._card(self._next_game_lines()))
        free = self.day_next is None and not season.is_over
        past_star = season.is_over or season.dates[season.day_idx] > season.all_star_date
        rows.append(("buttons", 44, [("다음 주", ("run", "week") if free else None, False),
                                     ("올스타까지", ("run", "star") if free and not past_star else None, False),
                                     ("한 번 더 누르면 진행" if self.desk.get("confirm_end") else "시즌 끝까지",
                                      ("run", "end") if free else None, bool(self.desk.get("confirm_end")))]))
        if season.day_idx <= season.deadline_idx:
            d = season.dates[season.deadline_idx]
            used = season.player_trade_count.get(me, 0)
            rows.append(("buttons", 40, [(f"트레이드 · {d.month}월 {d.day}일 마감 ({used}/{PLAYER_TRADES}건)",
                                          ("trade",) if free else None, False)]))
        recent = [r for r in season.results if me in (r.away, r.home)][-5:]
        if recent:
            rows.append(("gap", 6))
            rows.append(("head", 28, "최근 경기", st.streak if hasattr(st, "streak") else ""))
            for r in reversed(recent):
                ours, theirs = (r.away_runs, r.home_runs) if r.away is me else (r.home_runs, r.away_runs)
                mark = "승" if ours > theirs else "패" if ours < theirs else "무"
                color = BALL_ON if mark == "승" else OUT_ON if mark == "패" else DIM
                date = date_label(season.dates[r.day - 1]) if 0 < r.day <= len(season.dates) else ""
                rows.append(("cols", 22, [date, f"{r.away.short} {r.away_runs}:{r.home_runs} {r.home.short}", mark],
                             (0, 110, 300), color, None))
        hurt = [x for x in me.org_batters + me.org_pitchers if x.injury]
        if hurt:
            rows.append(("gap", 6))
            rows.append(("head", 28, "부상자 명단", f"{len(hurt)}명"))
            for x in sorted(hurt, key=lambda x: x.hurt_until):
                d = season.dates[x.hurt_until] if x.hurt_until < len(season.dates) else None
                back = f"{d.month}월 {d.day}일부터" if d else "시즌 아웃"
                rows.append(("cols", 22, [f"{x.name} {self._kind(x)}", x.injury, back], (0, 140, 240), DIM, None))
        rows.append(("gap", 6))
        rows.append(("head", 28, "순위", "1~5위 포스트시즌"))
        rows += self._standing_rows()
        return rows

    def _policy_rows(self, width: int) -> list[tuple]:
        me = self.player_team
        rows: list[tuple] = [("head", 28, "운영 방침", f"{me.head.name} 감독")]
        rows += self._text_rows("정하지 않은 항목은 감독 성향대로 해요. 판단의 정확도는 감독의 운영 능력에 달렸는데, "
                                "그 능력은 구단도 몰라요.", width, DIM, self.f_tiny)
        for key, label, options, note in POLICY_KEYS:
            cur = me.policy.get(key)
            base = me.manager if key == "style" else POLICY_BASE.get(key) or getattr(me.head, key)
            rows.append(("gap", 4))
            rows.append(("head", 28, label, f"감독 성향 {base}"))
            rows.append(("buttons", 40, [("감독", ("policy", key, None), cur is None)]
                         + [(o, ("policy", key, o), cur == o) for o in options]))
            rows += self._text_rows(note, width, DIM, self.f_tiny)
        return rows

    def _bat_line(self, b) -> str:
        line = self.season.batting.get(b)
        if line is None or not line.pa:
            return "기록 없음"
        avg = f"{line.avg:.3f}"[1:] if line.avg < 1 else "1.000"
        return f"타율 {avg} · OPS {line.ops:.3f} · {line.hr}홈런"

    def _bat_skill(self, b) -> str:
        return (f"기량 {b.overall:.0f} · 컨택 {b.contact} 파워 {b.power} 선구 {b.eye} · 주력 {b.speed} 수비 {b.fielding}"
                f" · {b.age}세")

    def _pit_skill(self, p) -> str:
        return f"기량 {p.overall:.0f} · 구위 {p.stuff} 제구 {p.control} 체력 {p.stamina} · {p.age}세"

    def _pit_line(self, p) -> str:
        line = self.season.pitching.get(p)
        if line is None or not line.outs:
            return "기록 없음"
        return f"ERA {line.era:.2f} · {line.innings}이닝"

    def _lineup_rows(self, width: int) -> list[tuple]:
        me, sel = self.player_team, self.desk["sel"]
        plan = me.lineup_plan
        fits = bool(plan) and [b.pid for b in me.starters] == [pid for pid, _ in plan]
        state = "내가 정함" if fits else "감독이 정함 (명단이 바뀜)" if plan else "감독이 정함"
        rows: list[tuple] = [("head", 28, "타순", state)]
        rows += self._text_rows("선수를 누른 뒤 다른 타순이나 벤치 선수를 누르면 바꿔요. 지친 주전은 그날 감독이 쉬게 해요.",
                                width, DIM, self.f_tiny)
        for i, (b, pos) in enumerate(zip(me.starters, me.slot_positions)):
            off = "" if b.position == pos or pos == "DH" else f" (본래 {POS_SHORT.get(b.position, b.position)}, 수비 −8)"
            rows.append(self._card([(f"{i + 1}. {POS_SHORT.get(pos, pos)}  {b.name}{off}", TEXT, self.f_small),
                                    (self._bat_skill(b), TEXT, self.f_tiny),
                                    (f"{b.number}번 · {self._bat_line(b)} · 체력 {b.energy:.0f}", DIM, self.f_tiny)],
                                   None, BTN if sel == ("s", i) else CARD, ("s", i)))
        rows.append(("gap", 4))
        rows.append(("head", 28, "벤치", f"{len(me.bench)}명"))
        for b in me.bench:
            rows.append(self._card([(f"{POS_SHORT.get(b.position, b.position)}  {b.name}", TEXT, self.f_small),
                                    (self._bat_skill(b), TEXT, self.f_tiny),
                                    (f"{b.number}번 · {self._bat_line(b)} · 체력 {b.energy:.0f}", DIM, self.f_tiny)],
                                   None, BTN if sel == ("b", b.pid) else CARD, ("b", b.pid)))
        rows.append(("buttons", 44, [("감독에게 맡기기", ("auto",) if plan else None, False)]))
        return rows

    def _pitch_rows(self, width: int) -> list[tuple]:
        me, sel, mode = self.player_team, self.desk["sel"], self.desk["mode"]
        rows: list[tuple] = [("head", 28, "선발 순서", "다음 등판부터")]
        rows += self._text_rows("두 투수를 차례로 누르면 순서를 바꿔요. 체력이 떨어진 선발은 감독이 한 번 거르게 해요.",
                                width, DIM, self.f_tiny)
        for i, p in enumerate(me.rotation_order):
            rows.append(self._card([(f"{i + 1}. {p.name}  {p.arm_label}", TEXT, self.f_small),
                                    (self._pit_skill(p), TEXT, self.f_tiny),
                                    (f"{self._pit_line(p)} · 체력 {p.energy:.0f}", DIM, self.f_tiny)],
                                   None, BTN if sel == ("r", i) else CARD, ("r", i)))
        rows.append(("gap", 4))
        win = me.win_group
        rows.append(("head", 28, "불펜", "마무리 · 승리조 · 추격조"))
        rows.append(("buttons", 40, [("마무리 정하기", ("mode", "closer"), mode == "closer"),
                                     ("승리조 고르기", ("mode", "win"), mode == "win")]))
        rows += self._text_rows("마무리: 누른 투수가 마무리를 맡아요. 승리조: 누른 투수(4명까지)를 먼저 넣어요.",
                                width, DIM, self.f_tiny)
        for p in me.bullpen:
            role = "마무리" if p.role == "CL" else "승리조" if p in win else "추격조"
            pin = " · 고정" if p.pid in me.win_pins else ""
            color = ACCENT if p.role == "CL" else TEXT
            rows.append(self._card([(f"{p.name}  {p.arm_label}", color, self.f_small),
                                    (self._pit_skill(p), TEXT, self.f_tiny),
                                    (f"{self._pit_line(p)} · 체력 {p.energy:.0f}", DIM, self.f_tiny)],
                                   (role + pin, ACCENT if p.role == "CL" else DIM), CARD, ("p", p.pid)))
        rows.append(("buttons", 44, [("승리조 감독에게", ("unpin",) if me.win_pins else None, False)]))
        return rows

    def _record_data(self, what: str):
        """기록 탭 자료 (저장소에서 읽어 해마다 한 번만). 저장 슬롯이 없으면 None."""
        if self.save is None or not self.save.exists:
            return None
        cache = self.desk["rec_cache"]
        key = (self.save.slot, self.season.year)
        if cache.get("key") != key:
            cache.clear()
            cache["key"] = key
        if what not in cache:
            store, slot = self.save.store, self.save.slot
            if what == "award":
                cache[what] = (store.award_counts(slot, "MVP"), store.award_counts(slot, "우승", 10),
                               store.award_years(slot, 30))
            elif what == "span":
                cache[what] = store.record_span(slot)
            else:
                cache[what] = store.career_leaders(slot, what, 5)
        return cache[what]

    def _record_rows(self, width: int) -> list[tuple]:
        """기록 탭: 1군 통산 순위(타자·투수)와 역대 수상. 해가 바뀔 때 저장한 지난 시즌까지."""
        dk, me = self.desk, self.player_team
        rows: list[tuple] = [("buttons", 40, [(label, ("rec", k), dk["rec"] == k)
                                              for k, label in (("bat", "통산 타자"), ("pit", "통산 투수"),
                                                               ("award", "역대 수상"), ("hall", "명예의 전당"))])]
        if dk["rec"] == "hall":  # 리그 상태에 있어서 저장 슬롯 없이도 보인다
            return rows + self._fame_rows(width)
        span = self._record_data("span")
        if span is None:
            msg = ("저장 슬롯 없이 하는 게임이라 기록이 없어요." if self.save is None else
                   "기록은 시즌을 마치고 오프시즌이 끝나면 쌓여요. 첫 시즌에는 아직 없어요.")
            return rows + self._text_rows(msg, width, DIM)
        first, last = span
        rows += self._text_rows(f"{first}~{last} ({last - first + 1}시즌) · 이번 시즌은 오프시즌 뒤에 더해져요",
                                width, DIM, self.f_tiny)
        if dk["rec"] == "award":
            return rows + self._award_rows(width)
        xs = [0, 18, 92, 170, 232]
        leaders = self._record_data(dk["rec"])
        for key, label, note in CAREER_ROWS[dk["rec"]]:
            rows.append(("gap", 4))
            rows.append(("head", 28, label, note))
            lst = leaders[key]
            if not lst:
                rows += self._text_rows("    기준을 채운 선수가 아직 없어요", width, DIM, self.f_tiny)
            for i, d in enumerate(lst, 1):
                v = d["value"]
                value = (f"{v:.3f}".lstrip("0") if key == "avg" else f"{v:.2f}" if key == "era"
                         else f"{v:.1f}" if key == "war" else f"{v:,}")
                active = d["status"] == "현역"
                mine = active and me is not None and d["team"] == me.short
                tail = f"{d['seasons']}시즌" + ("" if active else f" · {d['status']}")
                color = MINE if mine else ACCENT if i == 1 else TEXT if active else DIM
                rows.append(("cols", 24, [str(i), d["name"], d["team"] or "", value, tail], xs, color,
                             MINE_BG if mine else None))
        return rows

    def _fame_rows(self, width: int) -> list[tuple]:
        me = self.player_team
        hall = self.league.hall if self.league is not None else []
        rows: list[tuple] = [("gap", 4), ("head", 28, "명예의 전당", f"{len(hall)}명")]
        rows += self._text_rows("은퇴하거나 리그를 떠날 때 리그 WAR + MVP × 4 + 골든글러브가 40 이상이면 들어가요. "
                                "리그에서 쌓은 기록만 쳐요.", width, DIM, self.f_tiny)
        if not hall:
            rows += self._text_rows("    아직 헌액된 선수가 없어요", width, DIM, self.f_tiny)
        for h in reversed(hall):
            mine = me is not None and h["team"] == me.short
            pos = _star_pos(h["position"]) if h["kind"] == "P" else POS_SHORT.get(h["position"], h["position"])
            rows.append(self._card(
                [(f"{h['year']}  {h['name']} · {h['team']} {pos}", MINE if mine else TEXT, self.f_small),
                 (f"{h['seasons']}시즌 · 리그 WAR {h['war']:.1f} · MVP {h['mvp']} · 골든글러브 {h['gg']}", DIM,
                  self.f_tiny)], (f"{h['score']:.0f}점", ACCENT)))
        rows += [("gap", 6), ("head", 28, "영구결번", "구단별")]
        rows += self._text_rows("한 구단에서 8시즌 넘게 1군으로 뛰며 그 구단 WAR 25 이상, 또는 명예의 전당에 들며 그 구단에서 "
                                "5시즌 이상 뛴 선수의 번호예요. 다시 주지 않아요.", width, DIM, self.f_tiny)
        teams = [t for t in self.season.teams if t.retired_numbers]
        if not teams:
            rows += self._text_rows("    아직 영구결번이 없어요", width, DIM, self.f_tiny)
        for t in teams:
            mine = t is me
            text = ", ".join(f"{r['number']}번 {r['name']}" for r in sorted(t.retired_numbers, key=lambda r: r["number"]))
            rows += self._text_rows(f"{t.short}  {text}", width, MINE if mine else TEXT, self.f_tiny)
        return rows

    def _award_rows(self, width: int) -> list[tuple]:
        mvps, champs, years = self._record_data("award")
        me = self.player_team
        rows: list[tuple] = [("gap", 4), ("head", 28, "우승 횟수", "")]
        for i, d in enumerate(champs, 1):
            mine = me is not None and d["team"] == me.short
            rows.append(("cols", 24, [str(i), d["team"], f"{d['count']}번"], [0, 18, 110],
                         MINE if mine else TEXT, MINE_BG if mine else None))
        rows += [("gap", 4), ("head", 28, "MVP 최다", "")]
        for i, d in enumerate(mvps, 1):
            tail = "" if d["status"] == "현역" else d["status"]
            rows.append(("cols", 24, [str(i), d["name"], d["team"] or "", f"{d['count']}번", tail],
                         [0, 18, 92, 170, 232], TEXT if d["status"] == "현역" else DIM, None))
        rows += [("gap", 4), ("head", 28, "해마다", f"최근 {len(years)}시즌")]
        for y in years:
            champ = y.get("우승", {}).get("team", "-")
            mine = me is not None and champ == me.short
            rows += self._text_rows(f"{y['year']}  우승 {champ}", width, MINE if mine else ACCENT)
            for award in ("MVP", "신인왕"):
                a = y.get(award)
                if a:
                    rows += self._text_rows(f"    {award} {a['name']} ({a['team']}) {a['detail']}", width, DIM,
                                            self.f_tiny)
        return rows

    def _draw_desk(self, s: pygame.Surface) -> None:
        season, dk = self.season, self.desk
        s.fill(BG)
        s.blit(self.f_title.render(f"{season.year} 정규시즌", True, ACCENT), (16, 12))
        st = season.standings[self.player_team]
        chip = self.f_mid_b.render(f"{st.games}/{season.games_per_team}경기", True, BG)
        r = chip.get_rect().inflate(20, 8)
        r.topright = (W - 16, 12)
        pygame.draw.rect(s, BALL_ON, r, border_radius=r.height // 2)
        s.blit(chip, chip.get_rect(center=r.center))
        area = pygame.Rect(16, LINE_Y, W - 32, BTN_Y - 10 - LINE_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        x0, x1 = area.x + 14, area.right - 14
        rects: list = []
        n = len(DESK_PAGES)
        bw = (x1 - x0 - 4 * (n - 1)) // n
        free = self.day_next is None
        for k, (key, label) in enumerate(DESK_PAGES):
            tr = pygame.Rect(x0 + k * (bw + 4), area.y + 10, bw, 30)
            on = key == dk["page"]
            can = free or key in ("hub", "record")
            pygame.draw.rect(s, BTN if on else CARD, tr, border_radius=10)
            t = self.f_tiny.render(label, True, TEXT if on or can else FAINT)
            s.blit(t, t.get_rect(center=tr.center))
            if can and not on:
                rects.append((tr, ("page", key)))
        y = area.y + 48
        page = dk["page"]
        rows = {"hub": self._hub_rows, "policy": self._policy_rows, "lineup": self._lineup_rows,
                "pitch": self._pitch_rows, "record": self._record_rows}[page](x1 - x0)
        self._draw_rows(s, pygame.Rect(area.x, y, area.width, area.bottom - 6 - y), rows, dk)
        if page == "hub":
            btns = [("watch", "경기 보기", BTN), ("sim", "결과만", BTN_ALT)]
            widths = [220, W - 32 - 220 - 8]
        else:
            btns, widths = [("page", "오늘로", BTN)], [W - 32]
        x = 16
        for (what, label, color), w in zip(btns, widths):
            br = pygame.Rect(x, BTN_Y, w, BTN_H)
            pygame.draw.rect(s, color, br, border_radius=14)
            t = self.f_big.render(label, True, TEXT)
            s.blit(t, t.get_rect(center=br.center))
            rects.append((br, (what, "hub") if what == "page" else ("run", what)))
            x += w + 8
        dk["rects"] = rects

    def _handle_desk(self, ev: pygame.event.Event) -> bool:
        if self.busy is not None:
            return True
        if self.popup is not None:
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                return False
            if (ev.type == pygame.MOUSEBUTTONUP and ev.button == 1) or ev.type == pygame.KEYDOWN:
                self.popup = None
            return True
        dk = self.desk
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                return False
            if dk["page"] == "hub" and ev.key in (pygame.K_SPACE, pygame.K_RETURN):
                self._desk_act(("run", "watch"))
            elif dk["page"] == "hub" and ev.key == pygame.K_s:
                self._desk_act(("run", "sim"))
            return True
        if self._scroll_event(ev, dk):
            return True
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        for r, action in dk["rects"] + dk["hits"]:
            if r.collidepoint(ev.pos):
                self._desk_act(action)
                return True
        return True

    def _desk_act(self, a: tuple) -> None:
        dk, me = self.desk, self.player_team
        kind = a[0]
        confirmed, dk["confirm_end"] = dk.get("confirm_end"), False
        if kind == "page":
            dk.update(page=a[1], scroll=0, sel=None)
        elif kind == "run":
            if a[1] in ("watch", "sim"):
                self._desk_run(a[1])
            elif a[1] == "end" and not confirmed:
                dk["confirm_end"] = True  # 남은 시즌을 한 번에 넘기므로 한 번 더 눌러야 진행한다
            else:
                label = {"week": "일주일", "star": "올스타 휴식까지", "end": "정규시즌 끝까지"}[a[1]]
                self.busy = (f"desk:{a[1]}", f"{label} 진행하는 중...")
        elif kind == "rec":
            dk.update(rec=a[1], scroll=0)
        elif self.day_next is not None:
            return  # 경기일 가운데에는 바꾸지 않는다
        elif kind == "trade":
            self._open_season_trade()
        elif kind == "policy":
            self._desk_apply({"e": "policy", "k": a[1], "v": a[2]})
        elif kind == "auto":
            dk["sel"] = None
            self._desk_apply({"e": "lineup", "plan": None})
        elif kind in ("s", "b"):
            self._lineup_tap(a)
        elif kind == "r":
            sel = dk["sel"]
            if sel is not None and sel[0] == "r" and sel[1] != a[1]:
                order = [p.pid for p in me.rotation_order]
                order[sel[1]], order[a[1]] = order[a[1]], order[sel[1]]
                dk["sel"] = None
                self._desk_apply({"e": "rotation", "order": order})
            else:
                dk["sel"] = None if sel == a else a
        elif kind == "mode":
            dk["mode"] = a[1]
        elif kind == "p":
            p = next(x for x in me.bullpen if x.pid == a[1])
            if dk["mode"] == "closer":
                if p.role != "CL":
                    self._desk_apply({"e": "closer", "p": p.pid})
            elif p.role != "CL":
                pins = [i for i in me.win_pins if any(x.pid == i and x.role != "CL" for x in me.bullpen)]
                pins = [i for i in pins if i != p.pid] if p.pid in pins else (pins + [p.pid])[-WIN_GROUP_SIZE:]
                self._desk_apply({"e": "win", "pins": pins})
        elif kind == "unpin":
            self._desk_apply({"e": "win", "pins": []})

    def _lineup_tap(self, a: tuple) -> None:
        """타순 화면: 주전 두 명이면 타순을 맞바꾸고, 주전과 벤치면 벤치 선수가 그 자리(수비 위치)에 들어간다."""
        dk, me = self.desk, self.player_team
        sel = dk["sel"]
        starters, slots = list(me.starters), list(me.slot_positions)
        pair = {sel, a} if sel is not None else set()
        if sel is None or sel == a or (sel[0] == "b" and a[0] == "b"):
            dk["sel"] = None if sel == a else a
            return
        if sel[0] == "s" and a[0] == "s":
            i, j = sel[1], a[1]
            starters[i], starters[j] = starters[j], starters[i]
            slots[i], slots[j] = slots[j], slots[i]
        else:
            i = next(x[1] for x in pair if x[0] == "s")
            pid = next(x[1] for x in pair if x[0] == "b")
            starters[i] = next(b for b in me.bench if b.pid == pid)
        dk["sel"] = None
        self._desk_apply({"e": "lineup", "plan": [[b.pid, pos] for b, pos in zip(starters, slots)]})

    # ---------- 경기 중 작전 (플레이어 구단 경기) ----------

    def _mine_in_game(self) -> bool:
        g = getattr(self, "game", None)
        return (g is not None and self.season is not None and self.player_team is not None
                and self.player_team in (g.away, g.home) and not g.exhibition)

    def _advised(self) -> bool:
        """우리 구단이 투수 교체를 직접 하는데 감독이 바꿀 때라고 봐서 경기가 멈췄는지."""
        return self._mine_in_game() and bool(self.game.options(self.player_team).get("advice"))

    def _open_orders(self) -> None:
        if not self._mine_in_game() or self.game.is_over:
            return
        self.finish_anim()
        self.auto = False
        self.orders = {"page": "menu", "base": None, "scroll": 0, "hits": []}

    def _order_rows(self, width: int) -> list[tuple]:
        g, me, o = self.game, self.player_team, self.orders
        opt = g.options(me)
        tiny = self.f_tiny
        rows: list[tuple] = []
        if not opt:
            return self._text_rows("지금은 지시할 수 없어요.", width, DIM)
        if opt["side"] == "field":
            p = opt["pitcher"]
            pl = g.pitching_lines[p]
            if opt["advice"]:
                reason, new = opt["advice"]
                rows.append(("head", 28, "감독 의견", reason))
                rows += self._text_rows(f"{josa(p.name, "을를")} {josa(new.name, "으로")} 바꿀 때라고 봐요. 그대로 가면 이 이닝에는"
                                        " 이 투수로 다시 묻지 않아요.", width, TEXT, tiny)
                rows.append(("buttons", 40, [(f"{new.name} 등판", ("pitcher", new.pid), False),
                                             ("그대로 가기", ("close",), False)]))
                rows.append(("gap", 4))
            b0 = opt["batter"]
            rows.append(("head", 28, "수비 지시", f"타석 {b0.name}"))
            rows.append(("buttons", 40, [("고의4구", ("walk",), opt["walk"]),
                                         ("전진 수비", ("infield",) if opt["can_infield"] else None, opt["infield"]),
                                         ("투수 교체 직접", ("manual", not opt["manual"]), opt["manual"])]))
            rows += self._text_rows("고의4구는 공을 던지지 않고 다음 타자를 1루로 보내요. 전진 수비는 3루 주자가 있을 때(2사 전)"
                                    " 이번 타석만 내야를 당겨 땅볼에 홈을 막아요. 투수 교체 직접을 켜면 감독이 바꿀"
                                    " 때라고 볼 때 멈추고 추천을 보여 줘요 (이 경기만, 늘 하려면 운영 방침).", width, DIM, tiny)
            rows.append(("gap", 4))
            rows.append(("head", 28, "투수 교체", f"{p.name} {pl.innings}이닝 {pl.pitches}구 {pl.r}실점"))
            rows += self._text_rows("바꾼 투수는 적어도 한 타자는 상대해요. 그 뒤로는 "
                                    + ("다시 직접 정해요." if opt["manual"] else "감독이 다시 판단해요."), width, DIM, tiny)
            win = me.win_group
            for x in opt["pitchers"]:
                role = "마무리" if x.role == "CL" else "승리조" if x in win else "추격조"
                rest = "쉬었음" if x.rested else "지침"
                rows.append(self._card([(f"{x.name}  {x.arm_label}", TEXT, self.f_small),
                                        (f"{role} · {rest} · 체력 {x.energy:.0f} · {self._pit_line(x)}", DIM, tiny)],
                                       None, CARD, ("pitcher", x.pid)))
            if not opt["pitchers"]:
                rows += self._text_rows("남은 불펜 투수가 없어요.", width, DIM)
            return rows
        if o["page"] == "run":
            base = o["base"]
            runner = g.bases[base]
            rows.append(("buttons", 40, [("뒤로", ("page", "menu"), False)]))
            rows.append(("head", 28, "대주자", f"{base + 1}루 {runner.name} 대신 (주력 {runner.speed})"))
            for b in opt["pinch_hit"]:
                rows.append(self._card([(f"{POS_SHORT.get(b.position, b.position)}  {b.name}", TEXT, self.f_small),
                                        (f"주력 {b.speed} · {self._bat_line(b)}", DIM, tiny)],
                                       None, CARD, ("pinch_run", b.pid, base)))
            return rows
        order = opt["order"]
        rows.append(("head", 28, "작전", f"타석 {opt['batter'].name}"))
        rows.append(("buttons", 40, [("도루", ("steal",) if opt["steal"] else None, order == "steal"),
                                     ("번트", ("bunt",) if opt["bunt"] else None, order == "bunt"),
                                     ("스퀴즈", ("squeeze",) if opt["squeeze"] else None, order == "squeeze"),
                                     ("강공", ("swing",), order == "swing")]))
        note = f"도루는 {opt['steal'].name}이(가) 뛰어요. " if opt["steal"] else ""
        rows += self._text_rows(note + "작전은 다음 타석에만 써요.", width, DIM, tiny)
        if opt["pinch_run"] and opt["pinch_hit"]:
            rows.append(("head", 28, "대주자", ""))
            for base, r in sorted(opt["pinch_run"].items()):
                rows.append(self._card([(f"{base + 1}루 {r.name}", TEXT, self.f_small), (f"주력 {r.speed}", DIM, tiny)],
                                       ("바꾸기 ›", DIM), CARD, ("run", base)))
        b0 = opt["batter"]
        rows.append(("head", 28, "대타", f"{b0.name} 대신"))
        for b in opt["pinch_hit"]:
            rows.append(self._card([(f"{POS_SHORT.get(b.position, b.position)}  {b.name}  {b.bats}타", TEXT, self.f_small),
                                    (f"컨택 {b.contact} 파워 {b.power} 선구 {b.eye} · {self._bat_line(b)}", DIM, tiny)],
                                   None, CARD, ("pinch_hit", b.pid)))
        if not opt["pinch_hit"]:
            rows += self._text_rows("벤치에 남은 선수가 없어요.", width, DIM)
        return rows

    def _draw_orders(self, s: pygame.Surface) -> None:
        area = pygame.Rect(16, FIELD_Y, W - 32, BTN_Y - 10 - FIELD_Y)
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        pygame.draw.rect(s, ACCENT, area, 2, border_radius=12)
        side = self.game.options(self.player_team).get("side")
        title = "수비 지시" if side == "field" else "공격 지시"
        s.blit(self.f_big.render(title, True, ACCENT), (area.x + 14, area.y + 10))
        hint = self.f_tiny.render("작전 버튼을 다시 누르면 닫혀요", True, DIM)
        s.blit(hint, (area.right - 14 - hint.get_width(), area.y + 15))
        body = pygame.Rect(area.x, area.y + 40, area.width, area.height - 46)
        self._draw_rows(s, body, self._order_rows(body.width - 28), self.orders)

    def _handle_orders(self, ev: pygame.event.Event) -> bool:
        o = self.orders
        if ev.type == pygame.KEYDOWN:
            if ev.key in (pygame.K_ESCAPE, pygame.K_o):
                self.orders = None
            return True
        if self._scroll_event(ev, o):
            return True
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        if self.btn_order is not None and self.btn_order.collidepoint(ev.pos):
            self.orders = None
            return True
        for r, a in o["hits"]:
            if r.collidepoint(ev.pos):
                self._order_act(a)
                return True
        return True

    def _order_act(self, a: tuple) -> None:
        if a[0] == "page":
            self.orders.update(page=a[1], scroll=0)
            return
        if a[0] == "run":
            self.orders.update(page="run", base=a[1], scroll=0)
            return
        if a[0] == "close":
            self.orders = None
            return
        cmd: dict = {"c": a[0]}
        if a[0] == "manual":
            cmd["on"] = a[1]
        if a[0] in ("pitcher", "pinch_hit", "pinch_run"):
            cmd["p"] = a[1]
        if a[0] == "pinch_run":
            cmd["b"] = a[2]
        lines = self.game.command(self.player_team, cmd)
        if lines:
            self.game_cmds.append({"s": self.game.steps, **cmd})
            self._append(lines)
        self.orders = None

    # ---------- 입력 ----------

    def handle(self, ev: pygame.event.Event) -> bool:
        if ev.type == pygame.QUIT:
            return False
        if self.title is not None:
            return self._handle_title(ev)
        if self.picking:
            return self._handle_star(ev)
        if self.desk is not None and not self.watching and self.trade is not None:
            return self._handle_trade(ev)
        if self.desk is not None and not self.watching:
            return self._handle_desk(ev)
        if self.hall:
            return self._handle_hall(ev)
        if self.orders is not None:
            return self._handle_orders(ev)
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                return False
            if ev.key == pygame.K_SPACE:
                self._press_next()
            elif ev.key == pygame.K_a:
                self.auto = not self.auto
            elif ev.key == pygame.K_i:
                self.finish_inning()
            elif ev.key == pygame.K_e:
                self.finish_game()
            elif ev.key == pygame.K_o:
                self._open_orders()
            elif ev.key == pygame.K_r and self.star is None and self.season is None:
                self.new_game()
        elif ev.type == pygame.MOUSEWHEEL:
            if self._box_open() and self.box_tab < 2:
                self.box_scroll -= ev.y * 2
            else:
                self.scroll += ev.y * 3
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            box = self._box_open()
            region = getattr(self, "box_rect", self.feed_rect) if box else self.feed_rect
            table = box and self.box_tab < 2
            self.drag = (ev.pos[1], self.box_scroll if table else self.scroll, table) if region.collidepoint(ev.pos) else None
            self.dragged = False
        elif ev.type == pygame.MOUSEMOTION and self.drag is not None:
            dy = ev.pos[1] - self.drag[0]
            if abs(dy) > DRAG_SLOP:
                self.dragged = True
            if self.dragged:
                if self.drag[2]:
                    self.box_scroll = self.drag[1] - dy // 21
                else:
                    self.scroll = self.drag[1] + dy // 20
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            dragged, self.drag = self.dragged, None
            if dragged:
                return True
            if self._box_open():
                # 경기 뒤: 탭 전환과 새 경기 버튼만 받는다 (기록을 보다가 실수로 넘어가지 않게)
                for i, r in enumerate(self.tab_rects):
                    if r.collidepoint(ev.pos):
                        self.box_tab, self.box_scroll, self.scroll = i, 0, 0
                if self.btn_next.collidepoint(ev.pos):
                    self._after_game()
                return True
            if self.btn_order is not None and self.btn_order.collidepoint(ev.pos):
                self._open_orders()
            elif self.btn_auto.collidepoint(ev.pos):
                self.auto = not self.auto
            elif self.btn_inning.collidepoint(ev.pos):
                self.finish_inning()
            else:
                self._press_next()
        return True

    def _box_open(self) -> bool:
        return self.game.is_over and self.anim is None and not self._rain_hold()

    def _press_next(self) -> None:
        if self.anim is not None:
            self.finish_anim()  # 연출 건너뛰기
        elif self._rain_hold():
            self.rain_from = -RAIN_HOLD_MS  # 비 장면 건너뛰기
        elif self.game.is_over:
            self._after_game()
        else:
            self.step()

    def _after_game(self) -> None:
        """경기 뒤 다음 버튼: 보통은 새 경기, 올스타전이면 선발 결과 화면(결과·MVP)으로, 포스트시즌이면 시즌 끝 화면으로.
        서스펜디드로 멈춘 경기면 멈춘 자리부터 이어서 치른다 (화면에서는 바로 다음 날)."""
        if self.desk is not None:
            self._desk_back()  # 서스펜디드로 멈춘 경기도 시즌이 다음에 이어서 치른다
        elif self.game.suspended:
            self.game.resume()
            self.rain_from = None
            self.box_tab = self.box_scroll = self.scroll = 0
            self.step()  # 재개 안내와 첫 타석
        elif self.season is not None:
            self._back_to_hall()
        elif self.star is None:
            self.new_game()
        else:
            self.picking, self.star_scroll = True, 0

    def update(self, now: int) -> None:
        self.now = now
        if self.busy is not None and self.busy_shown:
            self._do_busy()
        self._poll_worker()
        if self.picking or self.hall or self.title is not None or (self.desk is not None and not self.watching):
            return
        if self.star is not None and self.game.is_over and self.star.mvp is None:
            self.star.finish()  # MVP는 경기가 끝나자마자 뽑아 둔다 (연출이 남아 있어도)
        if self.anim is not None and self._phase()["name"] == "done":
            self.finish_anim()
        if self.auto and self.orders is None and self.anim is None and not self.game.is_over and now - self.last_step >= AUTO_INTERVAL_MS:
            self.step()
        if self.game.is_over and self.anim is None:
            self.auto = False
            if self.game.called and self.rain_from is None:
                self.rain_from = now

    # ---------- 저장과 이어 하기 ----------

    def _log(self, event: dict) -> None:
        if self.save is not None and not self.replaying:
            self.save.add(event)

    def _owner(self, x) -> str:
        return next((t.short for t in self.season.teams if x in t.org_batters + t.org_pitchers), "")

    def _player(self, short: str, name: str):
        for t in self.season.teams:
            if short and t.short != short:
                continue
            for x in t.org_batters + t.org_pitchers:
                if x.name == name:
                    return x
        return None

    def _replay(self, log: list[dict]) -> None:
        """저장한 진행 기록을 다시 따라간다. 시뮬레이션은 시드로 정해져서 처음과 같은 결과가 나온다."""
        self.replaying = True
        self.office_preset = [e for e in log if e.get("e") == "office"]  # 감독·스카우트·드래프트 답은 작업 스레드가 쓴다
        try:
            for e in log:
                kind = e.get("e")
                if kind == "day" and self.desk is not None:
                    self._desk_replay(e)
                    continue
                if kind in DESK_EVENTS and self.desk is not None:
                    self._desk_apply(e)
                    continue
                if self.desk is not None:  # 하루씩 진행하기 전에 저장한 기록: 정규시즌을 끝까지 치른다
                    self.season.play_regular_season()
                    self._close_desk()
                if kind == "start":
                    self._hall_action("start")
                elif kind == "game" and self.post_next is not None:
                    self.post_next.play_through(self.player_team, e.get("cmds", []))
                    self._next_post_game()
                elif kind == "stove" and self.player_team is not None:
                    self._open_stove()
                    st, mine = self.stove, self.player_team.short
                    st["release"] = {x for x in (self._player(mine, n) for n in e["release"]) if x is not None}
                    st["ticket"], st["expand"] = e["ticket"], e["expand"]
                    st["plan"] = {x: v for x, v in ((self._player(o, n), v) for o, n, v in e["plan"]) if x is not None}
                    st["foreign"] = {x: v for x, v in ((self._player(mine, n), v) for n, v in e.get("foreign", []))
                                     if x is not None}
                    self._stove_done()
                    self._do_busy()  # FA 시장까지 진행하고 트레이드 화면을 연다
                elif kind in ("accept", "reject") and self.trade is not None:
                    self._trade_answer(e["i"], kind == "accept")
                elif kind == "trade_done" and self.trade is not None:
                    self._trade_done()  # 남은 오프시즌을 작업 스레드로 돌린다 (저장한 답을 먼저 쓴다)
                elif kind == "propose" and self.trade is not None:
                    partner = next((t for t in self.season.teams if t.short == e["partner"]), None)
                    theirs, ours = self._player(e["partner"], e["theirs"]), self._player(self.player_team.short, e["ours"])
                    if partner is not None and theirs is not None and ours is not None:
                        self._trade_propose(partner, theirs, ours, e["cash"])
            if self.post_iter is not None:
                self.hall_tab, self.hall_scroll = self.hall_tabs.index("포스트시즌"), 10 ** 6
        finally:
            self.replaying = False
            if self.trade is not None:
                self.trade["msg"] = ""

    def _first_slot(self, wanted) -> int:
        """명령줄 새 게임의 슬롯: 고른 번호, 없으면 첫 빈 슬롯, 다 차 있으면 1."""
        if wanted:
            return max(1, min(GUI_SLOTS, int(wanted)))
        return next((n for n in range(1, GUI_SLOTS + 1) if not self.store.exists(slot_name(n))), 1)

    def _start_new(self, setup: Setup | None) -> None:
        """새 게임: 고른 슬롯을 비우고 리그를 만들어 첫 해 시작 상태로 저장한 뒤 정규시즌을 진행한다
        (setup이 없으면 기본 리그)."""
        m = self.menu
        self.save = GuiSave(self.store, slot_name(self.title["slot"]))
        self.save.new()
        seed = m.get("seed")
        if seed is None:
            seed = random.randrange(2 ** 31)  # 이어 할 때 같은 시즌을 다시 돌리려면 시드가 있어야 한다
        self.league = League.new(self.data_path, m.get("teams"), seed=seed, setup=setup)
        self.save.start_year(self.league, m["games"], m.get("farm_games"))
        self.title = {"step": "wait", "rects": []}
        self.busy = ("season", "정규시즌을 진행하는 중...")

    def _continue(self, n: int) -> None:
        self.save = GuiSave(self.store, slot_name(n))
        self.league = self.save.read()
        if not self.save.games:  # 경기 수를 남기지 않은 슬롯이면 메뉴 값으로
            self.save.games, self.save.farm_games = self.menu["games"], self.menu.get("farm_games")
        self.title = {"step": "wait", "rects": []}
        self.busy = ("resume", "저장한 곳까지 다시 진행하는 중...")

    # ---------- 시작 화면·새 게임 ----------

    def _draw_title(self, s: pygame.Surface) -> None:
        t = self.title
        s.fill(BG)
        rects: list = []
        step = t["step"]

        def button(r: pygame.Rect, label: str, what, sub: str = "", color=CARD, chip=None) -> None:
            pygame.draw.rect(s, color, r, border_radius=10)
            x = r.x + 14
            if chip is not None:
                pygame.draw.rect(s, chip, (x, r.centery - 7, 14, 14), border_radius=3)
                x += 22
            if sub:
                s.blit(self.f_big.render(label, True, TEXT), (x, r.y + 10))
                for k, line in enumerate(_wrap(sub, self.f_tiny, r.right - 14 - x)[:3]):
                    s.blit(self.f_tiny.render(line, True, DIM), (x, r.y + 36 + k * 18))
            else:
                img = self.f_mid_b.render(label, True, TEXT)
                s.blit(img, (x, r.centery - img.get_height() // 2))
            rects.append((r, what))

        def heading(text: str, sub: str = "") -> int:
            s.blit(self.f_title.render(text, True, ACCENT), (16, 16))
            y = 52
            for line in _wrap(sub, self.f_tiny, W - 32):
                s.blit(self.f_tiny.render(line, True, DIM), (16, y))
                y += 18
            return y + 8

        if step in ("home", "wait"):
            img = self.f_title.render("낫아웃", True, ACCENT)
            s.blit(img, img.get_rect(center=(W // 2, 220)))
            sub = self.f_small.render("야구 구단 운영 시뮬레이션", True, DIM)
            s.blit(sub, sub.get_rect(center=(W // 2, 256)))
            if step == "home":
                y = 330
                for n in range(1, GUI_SLOTS + 1):
                    slot = GuiSave(self.store, slot_name(n))
                    r = pygame.Rect(16, y, W - 32, 76)
                    if slot.exists:
                        button(r, f"슬롯 {n} · 이어 하기", ("continue", n), slot.summary(), BTN)
                        er = pygame.Rect(r.right - 84, r.y + 10, 72, 26)
                        sure = t.get("erase") == n
                        pygame.draw.rect(s, OUT_ON if sure else BTN_ALT, er, border_radius=8)
                        img = self.f_tiny.render("정말 지우기" if sure else "지우기", True, TEXT)
                        s.blit(img, img.get_rect(center=er.center))
                        rects.insert(0, (er, ("erase", n)))  # 카드보다 먼저 받는다
                    else:
                        button(r, f"슬롯 {n} · 새 게임", ("new", n), "비어 있어요. 새 리그를 만들어요.")
                    y += 88
                note = self.f_tiny.render("지난 시즌의 선수 성적·수상·경기 기록은 슬롯마다 쌓여요", True, DIM)
                s.blit(note, note.get_rect(center=(W // 2, y + 10)))
        elif step == "difficulty":
            y = heading("새 게임 — 난이도", "플레이어 구단의 구장 관중석과 관중 규모가 정해져요. 연고지 도시와는 상관없어요.")
            from ui.console_setup import TIPS
            for d, lv in DIFFICULTIES.items():
                crowd = round(expected_crowd(lv.market, lv.capacity), -2)
                button(pygame.Rect(16, y, W - 32, 96), d, ("difficulty", d),
                       f"관중석 {lv.capacity:,}석 · 경기당 약 {crowd:,}명. {TIPS[d]}")
                y += 106
        elif step == "city":
            y = heading(f"연고지 도시 ({t['difficulty']})", "어느 도시를 골라도 관중은 난이도대로 와요. 권역에 따라 나머지 구단 배치가 달라져요.")
            cols = 3
            cw = (W - 32 - 8 * (cols - 1)) // cols
            for region in REGIONS:
                s.blit(self.f_tiny.render(region, True, DIM), (16, y))
                y += 18
                cities = [c for c in CITIES if c.region == region]
                for k, c in enumerate(cities):
                    r = pygame.Rect(16 + (k % cols) * (cw + 8), y + (k // cols) * 34, cw, 30)
                    button(r, c.name + (" 돔" if c.dome else ""), ("city", c.name))
                y += ((len(cities) + cols - 1) // cols) * 34 + 4
        elif step == "name":
            y = heading(f"구단 이름 ({t['city']} ○○)", f"{t['difficulty']} · 팀 컬러가 따라와요.")
            cw = (W - 32 - 8) // 2
            for k, (nick, color) in enumerate(NICKNAMES):
                r = pygame.Rect(16 + (k % 2) * (cw + 8), y + (k // 2) * 40, cw, 34)
                button(r, nick, ("name", nick), chip=_rgb(color))
            y += ((len(NICKNAMES) + 1) // 2) * 40 + 6
            button(pygame.Rect(16, y, W - 32, 40), "직접 쓰기 — 이름과 팀 컬러를 정해요", ("custom",), color=BTN)
        elif step == "custom":
            y = heading(f"구단 이름 직접 쓰기 ({t['city']} ○○)", f"{t['difficulty']} · 2~6글자, 글자와 숫자만. 팀 컬러를 골라요.")
            box = pygame.Rect(16, y, W - 32, 48)
            pygame.draw.rect(s, CARD, box, border_radius=10)
            pygame.draw.rect(s, ACCENT, box, 2, border_radius=10)
            typed, editing = t.get("typed", ""), t.get("editing", "")
            img = self.f_big.render(f"{t['city']} {typed}", True, TEXT)
            s.blit(img, (box.x + 14, box.centery - img.get_height() // 2))
            x = box.x + 14 + img.get_width()
            if editing:  # 입력기에서 아직 조합 중인 글자
                ed = self.f_big.render(editing, True, DIM)
                s.blit(ed, (x, box.centery - ed.get_height() // 2))
                pygame.draw.line(s, DIM, (x, box.bottom - 10), (x + ed.get_width(), box.bottom - 10))
                x += ed.get_width()
            if pygame.time.get_ticks() // 500 % 2 == 0:
                pygame.draw.line(s, TEXT, (x + 2, box.y + 12), (x + 2, box.bottom - 12), 2)
            pygame.key.set_text_input_rect(box)
            rects.append((box, ("typing",)))
            y = box.bottom + 8
            if t.get("why"):
                s.blit(self.f_tiny.render(t["why"], True, OUT_ON), (16, y))
            y += 26
            s.blit(self.f_tiny.render("팀 컬러", True, DIM), (16, y))
            y += 20
            cols = 4
            cw = (W - 32 - 8 * (cols - 1)) // cols
            for k, (label, color) in enumerate(TEAM_COLORS):
                r = pygame.Rect(16 + (k % cols) * (cw + 8), y + (k // cols) * 40, cw, 34)
                if t.get("color") == color:
                    pygame.draw.rect(s, ACCENT, r.inflate(6, 6), 3, border_radius=12)
                button(r, label, ("color", color), chip=_rgb(color))
            ok = check_nickname(typed) is None and t.get("color")
            button(pygame.Rect(W - 16 - 150, BTN_Y, 150, BTN_H), "이 이름으로 시작", ("custom_start",),
                   color=BTN if ok else BTN_ALT)
        if step in ("difficulty", "city", "name", "custom"):
            button(pygame.Rect(16, BTN_Y, 110, BTN_H), "뒤로", "back", color=BTN_ALT)
        t["rects"] = rects

    def _handle_title(self, ev: pygame.event.Event) -> bool:
        t = self.title
        if self.busy is not None or t["step"] == "wait":
            return True
        if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
            if t["step"] == "home":
                return False
            self._title_back()
            return True
        if t["step"] == "custom" and self._type_title(ev):
            return True
        if ev.type != pygame.MOUSEBUTTONUP or ev.button != 1:
            return True
        for r, what in t["rects"]:
            if not r.collidepoint(ev.pos):
                continue
            if what == "back":
                self._title_back()
            elif what[0] == "erase":
                if t.get("erase") == what[1]:
                    self.store.delete(slot_name(what[1]))
                    t["erase"] = None
                else:
                    t["erase"] = what[1]  # 한 번 더 누르면 지운다
            elif what[0] == "continue":
                self._continue(what[1])
            elif what[0] == "new":
                t["slot"], t["step"], t["erase"] = what[1], "difficulty", None
            elif what[0] == "difficulty":
                t["difficulty"], t["step"] = what[1], "city"
            elif what[0] == "city":
                t["city"], t["step"] = what[1], "name"
            elif what[0] == "name":
                self._start_new(Setup(t["difficulty"], t["city"], what[1]))
            elif what[0] == "custom":
                t["step"], t["typed"], t["editing"], t["why"] = "custom", "", "", ""
                t.setdefault("color", TEAM_COLORS[0][1])
                pygame.key.start_text_input()
            elif what[0] == "color":
                t["color"] = what[1]
            elif what[0] == "custom_start":
                self._start_custom()
            return True
        return True

    def _type_title(self, ev: pygame.event.Event) -> bool:
        """구단 이름 직접 쓰기의 글자 입력 (한글은 입력기가 조합해 TEXTINPUT으로 보낸다). 받은 이벤트면 True."""
        t = self.title
        if ev.type == pygame.TEXTEDITING:
            t["editing"] = ev.text
            return True
        if ev.type == pygame.TEXTINPUT:
            t["typed"] = (t.get("typed", "") + ev.text)[:12]
            t["editing"], t["why"] = "", ""
            return True
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_BACKSPACE and not t.get("editing"):
                t["typed"] = t.get("typed", "")[:-1]
                t["why"] = ""
                return True
            if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and not t.get("editing"):
                self._start_custom()
                return True
        return False

    def _start_custom(self) -> None:
        t = self.title
        name = t.get("typed", "").strip()
        why = check_nickname(name)
        if why:
            t["why"] = why
            return
        pygame.key.stop_text_input()
        self._start_new(Setup(t["difficulty"], t["city"], name, t.get("color")))

    def _title_back(self) -> None:
        t = self.title
        if t["step"] == "custom":
            pygame.key.stop_text_input()
        t["step"] = {"difficulty": "home", "city": "difficulty", "name": "city", "custom": "name"}.get(t["step"], "home")


class GuiOffice(FrontOffice):
    """스토브리그 화면에서 고른 돈 결정과 FA 조건을 오프시즌에 그대로 내고, 감독·스카우트·드래프트는 화면에 묻는다.

    감독·스카우트·드래프트 자리는 오프시즌 뒷부분을 돌리는 작업 스레드에서 불린다. 물음을 pending에 걸어 두고
    화면이 answer로 답할 때까지 기다린다. 이어 하기에서는 저장한 답(preset)을 순서대로 먼저 쓴다.
    답은 이름·판정 같은 글자라 저장 파일에 그대로 남는다."""

    def __init__(self, release: list, ticket: str, expand: bool, fa_plan: dict | None = None,
                 preset: list[dict] | None = None, foreign_plan: dict | None = None) -> None:
        self.release, self.ticket, self.expand = release, ticket, expand
        self.foreign_plan = foreign_plan or {}  # 외국인 선수별 재계약 (True/False). 없는 선수는 감독 판단
        self.fa_plan = fa_plan or {}  # 선수별 계약금 단계 (None = 조건 안 냄). 없는 선수는 프런트 추천
        self.preset = deque(preset or [])  # 저장한 답 [{"k": 종류, "v": 답}]
        self.pending: tuple | None = None  # (종류, 내용, 자동 답): 화면이 답하기를 기다리는 물음
        self.reply = None
        self.answered = threading.Event()
        self.draft_year = 0
        self.delegate = False  # 이번 드래프트의 남은 지명을 스카우트에게 맡겼는지

    def _ask(self, kind: str, payload, auto):
        while self.preset:
            e = self.preset.popleft()
            if e.get("k") == kind:
                return e["v"]
            self.preset.clear()  # 기록이 어긋나면 여기부터는 화면에 묻는다
        self.answered.clear()
        self.pending = (kind, payload, auto)
        self.answered.wait()
        return self.reply

    def answer(self, value) -> None:
        """화면 스레드에서 부른다."""
        self.reply, self.pending = value, None
        self.answered.set()

    def decide_manager(self, team, verdict):
        v = self._ask("boss", (team, verdict), verdict.verdict)
        return verdict if v == verdict.verdict else Verdict(v, verdict.reason, verdict.expired)

    def choose_manager(self, team, pool):
        auto = super().choose_manager(team, pool)
        name = self._ask("hire_boss", (team, pool), auto.name)
        return next((m for m in pool if m.name == name), auto)

    def decide_scout(self, team, verdict):
        v = self._ask("scout", (team, verdict), verdict.verdict)
        return verdict if v == verdict.verdict else Verdict(v, verdict.reason, verdict.expired)

    def choose_scout(self, team, pool):
        auto = super().choose_scout(team, pool)
        name = self._ask("hire_scout", (team, pool), auto.name)
        return next((x for x in pool if x.name == name), auto)

    def choose_pick(self, turn, candidates):
        best = super().choose_pick(turn, candidates)
        if turn.year != self.draft_year:  # 새 드래프트: 직접 지명할지 먼저 묻는다
            self.draft_year = turn.year
            self.delegate = self._ask("draft_mode", (turn, candidates), "direct") == "auto"
        if self.delegate:
            return best
        name = self._ask("pick", (turn, candidates), best.prospect.data["name"])
        if name == "auto":
            self.delegate = True
            return best
        return next((c for c in candidates if c.prospect.data["name"] == name), best)

    def keep_foreign(self, team, player, advice) -> bool:
        return self.foreign_plan.get(player, advice)

    def choose_foreign(self, team, kind, candidates, advice):
        got = self._ask("foreign", (team, kind, candidates, advice), advice.id)
        return next((c for c in candidates if c.id == got), advice)

    def offer_fa(self, team, look, market) -> str | None:
        x = look.fa.player
        if x in self.fa_plan:
            return self.fa_plan[x] if self.fa_plan[x] in FA_LEVELS else None
        return super().offer_fa(team, look, market)

    def trim_payroll(self, team, view) -> list:
        return [x for x in self.release if x in view.pay]

    def choose_ticket(self, team, view) -> str:
        return self.ticket

    def decide_expansion(self, team, view) -> bool:
        return self.expand


def _star_pos(pos: str) -> str:
    return {"SP": "선발", "RP": "중간", "CL": "마무리"}.get(pos, POS_SHORT.get(pos, pos))


def run_gui(data_path: Path, seed: int | None = None, star=None, season=None, league=None, rain: bool = False,
            menu: dict | None = None) -> None:
    """star: 올스타전(engine.allstar.AllStar)을 주면 선발 결과 화면부터 시작한다.
    season: 정규시즌을 마친 시즌을 주면 시상식 화면부터 시작해 포스트시즌으로 넘어간다.
    league: 그 시즌을 만든 리그. 주면 포스트시즌 뒤 오프시즌 → 다음 시즌으로 이어 간다."""
    pygame.init()
    pygame.display.set_caption("낫아웃")
    screen = pygame.display.set_mode((W, H))
    clock = pygame.time.Clock()
    view = GameView(data_path, seed, star, season, league, rain, menu)
    running = True
    while running:
        for ev in pygame.event.get():
            if not view.handle(ev):
                running = False
        view.update(pygame.time.get_ticks())
        view.draw(screen)
        pygame.display.flip()
        clock.tick(FPS)
    pygame.quit()
