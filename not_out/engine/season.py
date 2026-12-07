"""시즌: 일정 생성, 경기 진행, 순위·개인 기록 집계, 리포트 출력."""

import datetime as dt
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .fmt import ljust, rjust, width
from . import roster
from .allstar import AllStar, all_star_break, all_star_date
from . import allstar, attendance, injury, trade
from .injury import Injury
from .attendance import Gate
from .farm import build_squad
from .finance import format_ledgers
from .game import POSTSEASON_INNINGS, Game, range_skill
from .postseason import Postseason, date_label, postseason_games
from .player import Batter, Pitcher
from .salary import Payroll, league_level, money, payroll
from .records import box_of
from .stats import BattingLine, PitchingLine
from .team import KEY_FIELDING, KEY_POSITIONS, MANAGER_STYLES, Team

QUALIFY_PA_PER_GAME = 3.1  # 규정타석: 팀 경기 수 × 3.1
QUALIFY_IP_PER_GAME = 1.0  # 규정이닝: 팀 경기 수 × 1.0
FARM_GAMES_PER_TEAM = 117  # 2군 팀당 경기 수 기본값 (실제 퓨처스리그는 2026년 팀당 121경기)
FARM_QUALIFY_PA_PER_GAME = 2.7  # 퓨처스리그 규정타석: 팀 경기 수 × 2.7
FARM_QUALIFY_IP_PER_GAME = 0.8  # 퓨처스리그 규정이닝: 팀 경기 수 × 0.8
FIRST_SEASON = 2027  # 1년째 시즌의 연도. 시즌은 그해 3월 마지막 토요일에 개막한다
# 우천 취소: 구장마다 하루 한 번, 그달의 확률로 비가 와서 그 구장의 경기가 모두 취소된다
RAIN_BY_MONTH = {3: 0.03, 4: 0.04, 5: 0.04, 6: 0.06, 7: 0.11, 8: 0.07, 9: 0.05, 10: 0.03, 11: 0.03}
# 경기 전에는 괜찮다가 경기 중에 비가 쏟아지는 비율 (그달 취소 확률에 곱한다). 돔 구장은 비를 맞지 않는다
RAIN_IN_GAME = 0.3
RAIN_LAST_HALF = 17  # 비가 멈추게 하는 마지막 시점: 9회초를 마친 뒤


def opening_day(year: int) -> dt.date:
    """3월 마지막 토요일."""
    d = dt.date(year, 3, 31)
    while d.weekday() != 5:
        d -= dt.timedelta(days=1)
    return d


def next_game_date(d: dt.date) -> dt.date:
    """d가 월요일(휴무)이면 화요일로."""
    return d + dt.timedelta(days=1) if d.weekday() == 0 else d


def farm_games_for(n_teams: int, games_per_team: int, target: int = FARM_GAMES_PER_TEAM) -> int:
    """2군 팀당 경기 수: 목표치를 넘지 않으면서 상대별 경기 수가 같아지는 값."""
    g = min(target, games_per_team)
    if n_teams % 2 == 0 and g >= n_teams - 1:
        return g - g % (n_teams - 1)
    return g - (n_teams * g) % 2


def _round_robin(teams: list[Team]) -> list[list[tuple[Team, Team]]]:
    """원형 방식 라운드 로빈 한 바퀴: 라운드마다 (원정, 홈) 대진."""
    slots: list[Team | None] = list(teams) + ([None] if len(teams) % 2 else [])
    m = len(slots)
    rounds = []
    for r in range(m - 1):
        pairs = []
        for i in range(m // 2):
            a, b = slots[i], slots[m - 1 - i]
            if a and b:
                pairs.append((a, b) if (r + i) % 2 == 0 else (b, a))
        rounds.append(pairs)
        slots = [slots[0], slots[-1], *slots[1:-1]]
    return rounds


def _series_lengths(games: int) -> list[int]:
    """한 상대와의 경기 수를 3연전·2연전으로 나눈다. 예: 8 → [3, 3, 2]"""
    if games <= 2:
        return [games] if games else []
    threes, rest = divmod(games, 3)
    if rest == 0:
        return [3] * threes
    if rest == 2:
        return [3] * threes + [2]
    return [3] * (threes - 1) + [2, 2]


def make_schedule(teams: list[Team], games_per_team: int) -> list[list[tuple[Team, Team]]]:
    """날짜별 (원정, 홈) 대진. 같은 상대와 2~3연전을 한 구장에서 치르는 시리즈 방식.

    팀 수가 짝수이고 games_per_team이 (팀 수 - 1)의 배수면 모든 상대와 같은 횟수로,
    홈·원정 절반씩 만난다. KBO 설정(10팀, 144경기)이면 상대별 16차전 = 홈 3·3·2연전 + 원정 3·3·2연전.
    그 외 설정은 시리즈 없이 매일 상대가 바뀌는 일정으로 대신한다.
    """
    plan = _series_plan(teams, games_per_team)
    if plan is None:
        return _daily_schedule(teams, games_per_team)
    return [list(pairs) for length, pairs in plan for _ in range(length)]


def _series_plan(teams: list[Team], games_per_team: int) -> list[tuple[int, list[tuple[Team, Team]]]] | None:
    """(시리즈 길이, 그 시리즈의 대진) 목록. 시리즈로 나눌 수 없는 설정이면 None."""
    n = len(teams)
    if n < 2:
        raise ValueError("팀이 2개 이상이어야 합니다.")
    if n % 2 or games_per_team % (n - 1):
        return None
    per_opponent = games_per_team // (n - 1)
    if per_opponent % 2 == 0:
        # 홈과 원정에서 같은 길이의 시리즈를 한 번씩
        cycles = [length for length in _series_lengths(per_opponent // 2) for _ in (0, 1)]
    else:
        cycles = _series_lengths(per_opponent)
    rounds = _round_robin(teams)
    plan = []
    for c, length in enumerate(cycles):
        for pairs in rounds:
            plan.append((length, [(home, away) for away, home in pairs] if c % 2 else list(pairs)))
    return plan


def make_calendar(teams: list[Team], games_per_team: int, year: int) -> tuple[list[dt.date], list[list[tuple[Team, Team]]]]:
    """날짜가 붙은 정규시즌 일정: (경기일 목록, 날짜별 대진).

    3월 마지막 토요일에 2연전으로 개막하고, 월요일은 쉰다. 3연전은 화~목·금~일, 2연전은 화·수, 목·금, 토·일.
    시리즈는 월요일을 넘기지 않는다. 2연전은 개막 한 번과 시즌 막바지에 몰아 둔다 (KBO처럼).
    7월 중순 토요일에 올스타전이 있고, 그 앞뒤 금~월은 올스타 휴식이다 (engine/allstar.py).
    """
    plan = _series_plan(teams, games_per_team)
    if plan is None:
        plan = [(1, day) for day in _daily_schedule(teams, games_per_team)]
    else:
        twos = [r for r in plan if r[0] == 2]
        rest = [r for r in plan if r[0] != 2]
        # 개막 2연전은 바로 뒤 3연전과 상대가 겹치지 않는 대진으로 고른다 (같은 구장·같은 상대 5연전을 피한다)
        first = next((i for i, r in enumerate(twos) if not rest or {frozenset(p) for p in r[1]}.isdisjoint(
            {frozenset(p) for p in rest[0][1]})), 0) if twos else 0
        plan = twos[first:first + 1] + rest + twos[:first] + twos[first + 1:]
    day = opening_day(year)
    break_start, break_end = all_star_break(year)
    rested = False
    dates: list[dt.date] = []
    days: list[list[tuple[Team, Team]]] = []
    for length, pairs in plan:
        day = next_game_date(day)
        if dates and length == 2 and day.weekday() == 4:
            day += dt.timedelta(days=1)  # 2연전은 화·수, 목·금, 토·일. 금요일에 시작하면 일요일이 비므로 토요일부터
        if dates and day.weekday() + length - 1 > 6:  # 월요일을 넘기면 다음 화요일부터
            day += dt.timedelta(days=(8 - day.weekday()) % 7)
        if not rested and day + dt.timedelta(days=length - 1) >= break_start:
            if day <= break_end:  # 휴식 기간에 걸리는 시리즈는 휴식 다음 화요일부터
                day = break_end + dt.timedelta(days=1)
            rested = True
        for _ in range(length):
            dates.append(day)
            days.append(list(pairs))
            day += dt.timedelta(days=1)
    return dates, days


def _daily_schedule(teams: list[Team], games_per_team: int) -> list[list[tuple[Team, Team]]]:
    """시리즈 없이 매일 상대가 바뀌는 일정. 연전으로 나눌 수 없는 설정에서만 쓴다."""
    n = len(teams)
    if n < 2:
        raise ValueError("팀이 2개 이상이어야 합니다.")
    if n * games_per_team % 2:
        raise ValueError(f"팀 수({n}) × 팀당 경기 수({games_per_team})가 짝수여야 일정을 짤 수 있습니다.")

    slots: list[Team | None] = list(teams) + ([None] if n % 2 else [])
    m = len(slots)
    rounds: list[list[tuple[Team, Team]]] = []
    for r in range(m - 1):
        pairs = []
        for i in range(m // 2):
            a, b = slots[i], slots[m - 1 - i]
            if a and b:
                pairs.append((a, b) if (r + i) % 2 == 0 else (b, a))
        rounds.append(pairs)
        slots = [slots[0], slots[-1], *slots[1:-1]]  # 첫 칸 고정, 나머지 회전

    played = {t: 0 for t in teams}
    days: list[list[tuple[Team, Team]]] = []
    cycle = 0
    while min(played.values()) < games_per_team and cycle < games_per_team * 2 + 2:
        for pairs in rounds:
            day = []
            for away, home in pairs:
                if cycle % 2:  # 두 번째 바퀴는 홈·원정 뒤집기
                    away, home = home, away
                if played[away] < games_per_team and played[home] < games_per_team:
                    day.append((away, home))
                    played[away] += 1
                    played[home] += 1
            if day:
                days.append(day)
        cycle += 1
    short = [t.name for t, g in played.items() if g < games_per_team]
    if short:
        raise ValueError(f"일정을 맞추지 못한 팀: {', '.join(short)}")
    return days


@dataclass
class Standing:
    team: Team
    w: int = 0
    l: int = 0
    t: int = 0
    rs: int = 0  # 득점
    ra: int = 0  # 실점
    results: list[str] = field(default_factory=list)  # "승" / "패" / "무"

    @property
    def games(self) -> int:
        return self.w + self.l + self.t

    @property
    def pct(self) -> float:
        """KBO식 승률: 무승부 제외."""
        return self.w / (self.w + self.l) if self.w + self.l else 0.0

    @property
    def streak(self) -> str:
        if not self.results:
            return "-"
        last = self.results[-1]
        n = 0
        for r in reversed(self.results):
            if r != last:
                break
            n += 1
        return f"{n}{last}"


@dataclass
class GameResult:
    day: int
    away: Team
    home: Team
    away_runs: int
    home_runs: int
    innings: int
    walk_off: bool
    winning_pitcher: Pitcher | None
    losing_pitcher: Pitcher | None


class Season:
    def __init__(self, teams: list[Team], games_per_team: int, seed: int | None = None,
                 farm_games: int | None = None, year: int = FIRST_SEASON, auto_all_star: bool = True):
        """auto_all_star: 올스타 휴식에 올스타전을 자동으로 치른다. False면 선수만 뽑아 두고 경기는 부르는 쪽(GUI)이 치른다."""
        self.teams = teams
        self.auto_all_star = auto_all_star
        self.all_star_date = all_star_date(year)
        self.all_star: AllStar | None = None
        self.all_star_rng = random.Random(None if seed is None else f"allstar-{seed}")  # 시즌 난수를 건드리지 않게
        self.games_per_team = games_per_team
        self.rng = random.Random(seed)
        self.year = year
        self.dates, self.days = make_calendar(teams, games_per_team, year)
        self.regular_days = len(self.days)  # 정규 일정 경기일 수 (뒤에 붙는 잔여 경기일 제외)
        self.rain_rng = random.Random(None if seed is None else f"rain-{seed}")
        self.leftovers: list[tuple[Team, Team]] = []  # 비로 취소돼 잔여 경기로 넘긴 경기
        self.rain_log: dict[int, list[tuple[Team, Team]]] = {}  # 경기일(0부터)별 취소된 경기
        self.makeups: dict[int, list[tuple[Team, Team]]] = {}  # 경기일별 더블헤더 1차전으로 붙인 경기
        self.park_lines: dict[Team, list[int]] = {t: [0, 0, 0, 0, 0] for t in teams}  # 홈 구장별 [경기, 득점, 홈런, 2루타, 3루타]
        self.called_log: dict[int, list[Game]] = {}  # 경기일별 비로 멈춘 경기 (강우 콜드·노게임)
        self.crowd_rng = random.Random(None if seed is None else f"crowd-{seed}")  # 관중 (경기 결과와 따로)
        self.injury_rng = random.Random(None if seed is None else f"injury-{seed}")  # 부상 (경기 난수와 따로)
        self.injuries: list[Injury] = []  # 정규시즌 부상 (다친 순서)
        # 시즌 중 트레이드 (`engine/trade.py`의 SeasonDesk): 마감일 경기일(그날 경기 전까지 할 수 있다)
        deadline = dt.date(self.dates[0].year, *trade.DEADLINE)
        self.deadline_idx = max((i for i, d in enumerate(self.dates) if d <= deadline), default=-1)
        self.human: set[str] = set()  # 플레이어가 맡은 구단 약칭 (컴퓨터 구단끼리 트레이드에서 뺀다)
        self.trade_log = trade.SeasonLog()
        self.traded: set = set()  # 이번 시즌에 트레이드된 선수
        self.auto_trade_count: dict[Team, int] = {}
        self.player_trade_count: dict[Team, int] = {t: 0 for t in teams}
        self.gates: dict[Team, Gate] = {t: Gate() for t in teams}  # 구단별 홈 관중
        self.crowd_of: dict[Game, int] = {}  # 경기별 관중 (서스펜디드 경기는 처음 시작한 날 관중)
        self.crowd_days: list[list[int]] = []  # 경기일별 관중 목록
        self.tickets = {t: t.ticket for t in teams}  # 이 시즌 입장권 가격 (오프시즌에 바뀌어도 장부는 이 값으로)
        self.capacity = {t: t.park.capacity for t in teams}  # 이 시즌 관중석 (증축이 끝나도 장부는 이 값으로)
        self.talent_level = league_level(teams)  # 리그 1군 평균 기량 (연봉 기준)
        spots: dict[str, list[float]] = {}  # 수비 범위의 자리별 기준: 시즌 시작 때 1군 주전의 평균
        for t in teams:
            for b, pos in zip(t.starters, t.slot_positions):
                if pos != "DH":
                    spots.setdefault(pos, []).append(range_skill(b, pos))
        self.range_base = {pos: sum(v) / len(v) for pos, v in spots.items()}
        for t in teams:
            t.range_base = self.range_base
        self.payrolls: dict[Team, Payroll] = {t: payroll(t, self.talent_level) for t in teams}  # 구단별 연봉 (표시만)
        self.suspend_log: dict[int, list[str]] = {}  # 경기일별 서스펜디드로 멈춘 경기 ("호크스 2:1 웨일즈 4회말")
        # 이어서 치를 서스펜디드 경기 (원정, 홈)별. 두 팀이 같은 구장에서 다음에 만날 때 먼저 이어서 치른다
        self.suspended: dict[tuple[Team, Team], list[Game]] = {}
        self.resumed_log: dict[int, list[Game]] = {}  # 경기일별 이어서 치른 서스펜디드 경기
        self.h2h: Counter[tuple[Team, Team]] = Counter()  # (이긴 팀, 진 팀) 승수
        self.final_order: list[Team] = []  # 타이브레이커까지 끝난 최종 순위
        self.tiebreaks: list[str] = []
        self.postseason: Postseason | None = None
        self.events: Counter[str] = Counter()  # 폭투·견제사·주루사·판독·우천 취소 같은 횟수
        # 2군 리그: 1군과 같은 구단끼리, 1군 일정 기간에 고르게 나눠 치른다 (경기 없는 날이 섞인다)
        self.farm_games = farm_games_for(len(teams), games_per_team,
                                         FARM_GAMES_PER_TEAM if farm_games is None else farm_games)
        self.farm_days = make_schedule(teams, self.farm_games) if self.farm_games > 0 else []
        self.farm_day_idx = 0
        self.farm_rng = random.Random(self.rng.randrange(2**31))  # 2군 경기가 1군 난수를 건드리지 않게
        self.farm_standings = {t: Standing(t) for t in teams}
        self.farm_batting: dict[Batter, BattingLine] = {}
        self.farm_pitching: dict[Pitcher, PitchingLine] = {}
        self.farm_last_start: dict[Pitcher, int] = {}
        self.farm_results: list[list[tuple[Team, int, Team, int]]] = []  # 날짜별 (원정, 점수, 홈, 점수)
        self.farm_cancelled = 0
        self.day_idx = 0
        self.day_played: list[Game] = []  # 마지막으로 진행한 경기일에 기록한 경기
        self.results: list[GameResult] = []
        self.boxes: list[dict] = []  # 경기별 박스스코어 (`engine/records.py`의 box_of, 저장용)
        self.standings = {t: Standing(t) for t in teams}
        self.batting: dict[Batter, BattingLine] = {}
        self.pitching: dict[Pitcher, PitchingLine] = {}
        self.player_team: dict[Batter | Pitcher, Team] = {}
        # 전반기(0)·후반기(1) 기록: 시즌 체력의 영향을 보기 위해 따로 쌓는다
        self.batting_half: list[dict[Batter, BattingLine]] = [{}, {}]
        self.pitching_half: list[dict[Pitcher, PitchingLine]] = [{}, {}]
        self.energy_mid: dict[Batter | Pitcher, float] = {}
        # 1군 등록 이후 성적 (부진 말소 판단용)과 이동 기록
        self.stint_bat: dict[Batter, BattingLine] = {}
        self.stint_pit: dict[Pitcher, PitchingLine] = {}
        self.moves: list[roster.Move] = []
        # 이동 직후 경기 성적: [이동한 팀 승, 패, 무] — 상대는 이동하지 않은 경기만
        self.travel_record = [0, 0, 0]
        self.travel_runs = [0, 0, 0]  # 그 경기들에서 [이동한 팀 득점, 상대 득점, 경기 수]
        self.farm_origin = {x for t in teams for x in t.farm_batters + t.farm_pitchers}  # 2군에서 시작한 선수
        for t in teams:
            t.reset_season()
            for b in t.org_batters:
                self.batting[b] = BattingLine()
                self.farm_batting[b] = BattingLine()
                self.stint_bat[b] = BattingLine()
                self.batting_half[0][b], self.batting_half[1][b] = BattingLine(), BattingLine()
                self.player_team[b] = t
            for p in t.org_pitchers:
                self.pitching[p] = PitchingLine()
                self.farm_pitching[p] = PitchingLine()
                self.stint_pit[p] = PitchingLine()
                self.pitching_half[0][p], self.pitching_half[1][p] = PitchingLine(), PitchingLine()
                self.player_team[p] = t
        # 투수 운용 확인용 누적치
        self.relief_apps = 0
        self.starter_outs = 0
        self.starter_pitches = 0
        self.complete_games = 0
        self.pinch_hits = 0
        self.pinch_runs = 0
        self.bunts = 0
        self.one_points = 0
        self.one_point_line = BattingLine()  # 원포인트 투수가 노린 타자의 결과
        self.arm_lines: dict[tuple[str, str], BattingLine] = defaultdict(BattingLine)  # (폼, 같은 손/반대 손)별 피타격
        # 불펜 분류별 기록: 등판 당시 소속 조 기준
        self.group_lines = {k: PitchingLine() for k in ("마무리", "승리조", "추격조")}
        self.split_lines = {"same": BattingLine(), "opp": BattingLine()}  # 좌우 상성별 리그 타격
        self.errors = {t: 0 for t in teams}  # 팀 실책
        self.errors_by_pos: dict[str, int] = {}  # 실책이 나온 수비 위치
        self.range_lines: dict[Batter, list[float]] = {}  # 수비 범위: 선수별 [호수비, 놓친 타구, 막은 실점]
        self.range_by_pos: dict[str, float] = {}  # 수비 위치별 막은 실점
        self.starts_at: Counter[tuple[Batter, str]] = Counter()  # (타자, 수비 위치)별 선발 출장 (DH 포함). 골든글러브용
        self.look_lines = [BattingLine(), BattingLine(), BattingLine()]  # 한 경기에서 같은 투수를 몇 번째 만났는지별
        self.start_lines: dict[Pitcher, PitchingLine] = defaultdict(PitchingLine)  # 선발로 나선 경기만
        self.depth_lines: dict[tuple[int, int], BattingLine] = defaultdict(BattingLine)  # 선발의 (구종 수, 대결 횟수)별 피타격

    @property
    def is_over(self) -> bool:
        return self.day_idx >= len(self.days)

    def play_day(self) -> list[Game]:
        """경기일 하루치 경기를 모두 진행하고 그 경기들을 돌려준다. 앞 경기일과의 사이(월요일·올스타 휴식)는 쉰다."""
        for _ in self.day_games():
            pass
        return self.day_played

    def day_games(self, watch: Team | None = None):
        """경기일 하루를 진행하는 생성기. watch 팀의 경기는 치르기 전에 내준다 (화면 연출 기록을 켠 채로).
        받은 쪽은 그 경기를 화면으로 진행하거나 지시를 넣을 수 있고, 다음을 부르면 남은 부분을 마저 치른 뒤
        하루를 이어 간다. 다 끝나면 그날 기록한 경기가 self.day_played에 남는다.
        경기마다 난수 시드가 따로라서, 내준 경기를 언제 진행하든 다른 경기 결과는 같다."""
        games = []
        if self.day_idx:
            prev = self.dates[self.day_idx - 1]
            for k in range(1, (self.dates[self.day_idx] - prev).days):
                for t in self.teams:
                    t.off_day()
                if prev + dt.timedelta(days=k) == self.all_star_date:
                    self._all_star_day()
        if self.day_idx == self.deadline_idx:  # 트레이드 마감일: 컴퓨터 구단끼리 거래한다
            trade.SeasonDesk(self, self.human).auto_trades()
        for t in self.teams:
            t.farm_day()
            self.moves.extend(roster.manage(t, self.day_idx, self))
        self._play_farm_day()
        today = self.days[self.day_idx]
        playing = {t for pair in today for t in pair}
        for t in self.teams:
            if t not in playing:
                t.rest_day()  # 경기가 없는 팀도 하루치 회복
        rate = RAIN_BY_MONTH.get(self.dates[self.day_idx].month, 0.03)
        # 구장별로 한 번 (돔 구장은 취소되지 않는다)
        rained = {home for _, home in today if not home.park.dome and self.rain_rng.random() < rate}
        seen: Counter[tuple[Team, Team]] = Counter()
        for away, home in today:
            seen[away, home] += 1
            second = seen[away, home] == 2  # 더블헤더 2차전
            away.travel_to(home)
            home.travel_to(home)
            if home in rained:
                self.rain_log.setdefault(self.day_idx, []).append((away, home))
                self.events["우천 취소"] += 1
                if not second:
                    away.rest_day()
                    home.rest_day()
                self._postpone(away, home, double=today.count((away, home)) > 1)
                continue
            waiting = self.suspended.get((away, home))
            if waiting:  # 멈췄던 경기를 이어서 치른다 (오늘의 이 자리를 쓴다)
                g = waiting.pop(0)
                rain = self._rain_in_game(home, rate)
                g.resume(rain_after=None if rain is None else g.halves_done + rain, doubleheader=second)
                self.resumed_log.setdefault(self.day_idx, []).append(g)
            else:
                g = Game(away, home, seed=self.rng.randrange(2**31), doubleheader=second,
                         rain_after=self._rain_in_game(home, rate))
                self._count_crowd(g, makeup=not second and (away, home) in self.makeups.get(self.day_idx, []))
            if watch is not None and watch in (away, home):
                g.record_plays = True
                yield g
            g.play_all()
            if g.suspended:  # 5회 전에 비로 멈췄다: 다음에 만날 때 그 자리부터 이어서 치른다
                a, h = g.score
                self.suspend_log.setdefault(self.day_idx, []).append(
                    f"{away.short} {a}:{h} {home.short} {g.suspended_at[-1]}")
                self.events["서스펜디드"] += 1
                self.suspended.setdefault((away, home), []).append(g)
                self._postpone(away, home, double=today.count((away, home)) > 1)
                continue
            if g.no_game:  # 5회 전에 비로 멈췄다: 기록 없이 취소된 경기처럼 다시 잡는다
                self.called_log.setdefault(self.day_idx, []).append(g)
                self.events["노게임"] += 1
                self._postpone(away, home, double=today.count((away, home)) > 1)
                continue
            if g.called:
                self.called_log.setdefault(self.day_idx, []).append(g)
                self.events["강우 콜드"] += 1
            self._record(g)
            self._injure(g)
            games.append(g)
        self.day_idx += 1
        if self.day_idx == len(self.days) and self.leftovers:
            self._add_leftover_days()
        if self.day_idx == self.regular_days // 2:
            self.energy_mid = {x: x.energy for x in self.player_team}
        self.day_played = games

    def _injure(self, g: Game) -> None:
        """경기에 나간 선수의 부상. 다친 선수는 다음 날 감독이 부상자 명단에 올린다 (`engine/roster.py`)."""
        for inj in injury.roll(g, self.day_idx, self.injury_rng):
            x = inj.player
            if x.injury:  # 더블헤더 두 경기에서 모두 다쳤다: 처음 부상만 친다
                continue
            x.injury, x.hurt_until = inj.part, inj.back
            self.injuries.append(inj)
            self.events["부상"] += 1

    def _count_crowd(self, g: Game, makeup: bool) -> None:
        """경기 전에 관중을 센다 (그때까지의 순위로). 비로 멈춘 경기도 관중은 들어왔다."""
        home = g.home
        day = self.dates[self.day_idx]
        n = attendance.crowd(self, g.away, home, day, makeup, opener=not self.gates[home].games, rng=self.crowd_rng)
        self.gates[home].add(n, home.park.capacity, day.weekday())
        self.crowd_of[g] = n
        while len(self.crowd_days) <= self.day_idx:
            self.crowd_days.append([])
        self.crowd_days[self.day_idx].append(n)

    def _rain_in_game(self, home: Team, rate: float) -> int | None:
        """경기 중 비: 몇 번째 반 이닝을 마친 뒤 멈추는지. 비가 오지 않으면 None."""
        if home.park.dome or self.rain_rng.random() >= rate * RAIN_IN_GAME:
            return None
        return self.rain_rng.randint(1, RAIN_LAST_HALF)

    def select_all_stars(self) -> AllStar:
        """올스타를 뽑는다 (한 시즌에 한 번). 그때까지의 성적으로 뽑는다."""
        if self.all_star is None:
            self.all_star = allstar.select(self, self.all_star_date, self.all_star_rng)
        return self.all_star

    def play_until_all_star(self) -> AllStar:
        """올스타전 전날까지 진행하고 올스타를 뽑는다 (GUI용)."""
        while not self.is_over and self.dates[self.day_idx] < self.all_star_date:
            self.play_day()
        return self.select_all_stars()

    def _all_star_day(self) -> None:
        star = self.select_all_stars()
        if self.auto_all_star and star.game is None:
            star.play()

    def _postpone(self, away: Team, home: Team, double: bool) -> None:
        """비로 취소된 경기: 다음날 같은 대진이 있으면 더블헤더로 붙이고, 아니면(다음날도 취소된 더블헤더 포함) 잔여 경기로."""
        i = self.day_idx + 1
        nxt = self.days[i] if i < len(self.days) else []
        next_day = i < len(self.days) and (self.dates[i] - self.dates[self.day_idx]).days == 1
        if not double and next_day and nxt.count((away, home)) == 1:
            nxt.insert(nxt.index((away, home)), (away, home))
            self.makeups.setdefault(i, []).append((away, home))
            self.events["더블헤더"] += 1
        else:
            self.leftovers.append((away, home))
            self.events["잔여 경기"] += 1

    def _add_leftover_days(self) -> None:
        """잔여 경기를 마지막 경기일 다음부터 편성한다. 한 팀은 하루 한 경기, 월요일은 쉰다."""
        day = self.dates[-1] + dt.timedelta(days=1)
        while self.leftovers:
            day = next_game_date(day)
            today, busy = [], set()
            for pair in list(self.leftovers):
                if busy.isdisjoint(pair):
                    today.append(pair)
                    busy.update(pair)
                    self.leftovers.remove(pair)
            self.dates.append(day)
            self.days.append(today)
            day += dt.timedelta(days=1)

    def play_postseason(self) -> Postseason:
        """정규시즌이 끝난 뒤: 1위·5위 동률이면 타이브레이커, 그다음 포스트시즌."""
        if self.postseason is None:
            for g in self.postseason_games():
                g.play_all()
        return self.postseason

    def postseason_games(self, record_plays: bool = False):
        """포스트시즌 경기를 하나씩 내준다 (화면에서 한 경기씩 볼 때). 받은 쪽이 경기를 치른다.
        시작하자마자 self.postseason이 생기고, 경기가 끝날 때마다 결과가 쌓인다."""
        if self.postseason is not None:
            return
        for t in self.teams:  # 정규시즌 마지막 날 다친 선수를 빼고 시작한다
            self.moves.extend(roster.manage(t, self.day_idx, self, injured_only=True))
        self._tiebreakers()
        rng = random.Random(self.rng.randrange(2**31))
        start = self._tiebreak_day() + dt.timedelta(days=2) if self.tiebreaks else self.dates[-1] + dt.timedelta(days=2)
        self.postseason = Postseason()
        yield from postseason_games(self.postseason, self.final_order, start, rng, record_plays)

    def _tiebreakers(self) -> None:
        """KBO처럼 1위와 5위(포스트시즌 마지막 자리)에서 승률이 같으면 단판 타이브레이커로 가린다.
        상대 전적이 앞선 팀의 홈에서 치르고, 기록은 정규시즌에 넣지 않는다. 비기면 상대 전적이 앞선 팀이 이긴다."""
        order = [s.team for s in self.ranked()]
        st = self.standings
        for i in (0, 4):
            if i + 1 >= len(order) or st[order[i]].pct != st[order[i + 1]].pct:
                continue
            home, away = order[i], order[i + 1]
            day = self._tiebreak_day()
            for t in (away, home):
                t.rest_day()
            away.travel_to(home)
            home.travel_to(home)
            g = Game(away, home, seed=self.rng.randrange(2**31), max_innings=POSTSEASON_INNINGS)
            g.play_all()
            a, h = g.score
            if g.winner is away:
                order[i], order[i + 1] = away, home
            what = "1위" if i == 0 else f"{i + 1}위"
            self.tiebreaks.append(f"{date_label(day)} {what} 타이브레이커: {away.short} {a} : {h} {home.short}"
                                  f" → {(g.winner or home).name} {what}")
        self.final_order = order

    def _tiebreak_day(self) -> dt.date:
        """타이브레이커 날짜: 정규 일정 다음 날 (월요일이면 화요일)."""
        return next_game_date(self.dates[-1] + dt.timedelta(days=1))

    def play_regular_season(self) -> None:
        """정규시즌을 끝까지 (포스트시즌은 빼고)."""
        while not self.is_over:
            self.play_day()

    def play_all(self) -> None:
        self.play_regular_season()
        self.play_postseason()

    def _play_farm_day(self) -> None:
        """오늘 몫의 2군 경기. 2군 일정을 1군 일정 기간에 고르게 편다."""
        today: list[tuple[Team, int, Team, int]] = []
        due = min(len(self.farm_days), (self.day_idx + 1) * len(self.farm_days) // self.regular_days)
        while self.farm_day_idx < due:
            apps = {p: l.games for p, l in self.farm_pitching.items()}
            for away, home in self.farm_days[self.farm_day_idx]:
                a_sq = build_squad(away, self.farm_rng, self.farm_last_start, apps)
                h_sq = build_squad(home, self.farm_rng, self.farm_last_start, apps)
                if a_sq is None or h_sq is None:
                    self.farm_cancelled += 1  # 선수가 모자라면 취소
                    continue
                g = Game(a_sq, h_sq, seed=self.farm_rng.randrange(2**31))
                g.play_all()
                a, h = g.score
                today.append((away, a, home, h))
                for club, sq, rs, ra in ((away, a_sq, a, h), (home, h_sq, h, a)):
                    self.farm_last_start[sq.rotation[0]] = self.day_idx
                    st = self.farm_standings[club]
                    st.rs += rs
                    st.ra += ra
                    res = "승" if rs > ra else "패" if rs < ra else "무"
                    st.results.append(res)
                    if res == "승":
                        st.w += 1
                    elif res == "패":
                        st.l += 1
                    else:
                        st.t += 1
                for b, line in g.batting_lines.items():
                    self.farm_batting[b].add(line)
                for p, line in g.pitching_lines.items():
                    self.farm_pitching[p].add(line)
            self.farm_day_idx += 1
        self.farm_results.append(today)

    def farm_league_line(self) -> tuple[BattingLine, PitchingLine]:
        bat, pit = BattingLine(), PitchingLine()
        for l in self.farm_batting.values():
            bat.add(l)
        for l in self.farm_pitching.values():
            pit.add(l)
        return bat, pit

    def _record(self, g: Game) -> None:
        a, h = g.score
        self.boxes.append(box_of(g, "정규시즌", self.dates[min(self.day_idx, len(self.dates) - 1)], self.crowd_of.get(g)))
        walk_off = "끝내기" in g.result_text
        self.results.append(
            GameResult(self.day_idx + 1, g.away, g.home, a, h, g.inning, walk_off, g.winning_pitcher, g.losing_pitcher)
        )
        if g.away.traveled_today != g.home.traveled_today:
            mine, theirs = (a, h) if g.away.traveled_today else (h, a)
            self.travel_record[0 if mine > theirs else 1 if mine < theirs else 2] += 1
            self.travel_runs[0] += mine
            self.travel_runs[1] += theirs
            self.travel_runs[2] += 1
        if a != h:
            self.h2h[(g.away, g.home) if a > h else (g.home, g.away)] += 1
        for team, rs, ra in ((g.away, a, h), (g.home, h, a)):
            s = self.standings[team]
            s.rs += rs
            s.ra += ra
            if rs > ra:
                s.w += 1
                s.results.append("승")
            elif rs < ra:
                s.l += 1
                s.results.append("패")
            else:
                s.t += 1
                s.results.append("무")
        self.pinch_hits += g.pinch_hits
        self.pinch_runs += g.pinch_runs
        self.bunts += g.bunts
        self.one_points += sum(g.one_points)
        self.one_point_line.add(g.one_point_line)
        self.events.update(g.events)
        for k, line in g.arm_lines.items():
            self.arm_lines[k].add(line)
        for k, line in g.split_lines.items():
            self.split_lines[k].add(line)
        for mine, line in zip(self.look_lines, g.look_lines):
            mine.add(line)
        for k, line in g.depth_lines.items():
            self.depth_lines[k].add(line)
        for used in g.pitchers_used:
            self.start_lines[used[0]].add(g.pitching_lines[used[0]])
        park = self.park_lines.setdefault(g.home, [0, 0, 0, 0, 0])
        park[0] += 1
        park[1] += a + h
        park[2] += sum(line.hr for line in g.pitching_lines.values())
        park[3] += sum(line.d2 for line in g.batting_lines.values())
        park[4] += sum(line.d3 for line in g.batting_lines.values())
        self.errors[g.away] += g.stats[0].errors
        self.errors[g.home] += g.stats[1].errors
        for pos, n in g.errors_by_pos.items():
            self.errors_by_pos[pos] = self.errors_by_pos.get(pos, 0) + n
        for b, (saved, missed, runs) in g.range_lines.items():
            line = self.range_lines.setdefault(b, [0, 0, 0.0])
            line[0] += saved
            line[1] += missed
            line[2] += runs
        for pos, runs in g.range_by_pos.items():
            self.range_by_pos[pos] = self.range_by_pos.get(pos, 0.0) + runs
        for side in g.lineage:
            for chain in side:
                self.starts_at[chain[0]] += 1  # 타순 자리의 첫 선수와 그날 수비 위치
        half = 0 if self.day_idx < self.regular_days // 2 else 1
        for b, line in g.batting_lines.items():
            self.batting[b].add(line)
            self.batting_half[half][b].add(line)
            self.stint_bat[b].add(line)
        for p, line in g.pitching_lines.items():
            self.pitching[p].add(line)
            self.pitching_half[half][p].add(line)
            self.stint_pit[p].add(line)
            if line.gs:
                self.starter_outs += line.outs
                self.starter_pitches += line.pitches
                self.complete_games += line.cg
            else:
                self.relief_apps += 1
                t = self.player_team[p]
                kind = "마무리" if p.role == "CL" else "승리조" if p in t.win_group else "추격조"
                self.group_lines[kind].add(line)

    def start_stint(self, player: Batter | Pitcher) -> None:
        """1군에 새로 등록된 선수의 '등록 이후 성적'을 0에서 다시 센다."""
        if isinstance(player, Pitcher):
            self.stint_pit[player] = PitchingLine()
        else:
            self.stint_bat[player] = BattingLine()

    # ---------- 조회 ----------

    def ranked(self, standings: dict[Team, Standing] | None = None) -> list[Standing]:
        """순위. 1군은 KBO 방식: 승률 → 동률 팀끼리 상대 전적 → 다득점. 타이브레이커를 치렀으면 그 결과."""
        if standings is not None:  # 2군
            return sorted(standings.values(), key=lambda s: (s.pct, s.w, s.rs - s.ra), reverse=True)
        if self.final_order:
            return [self.standings[t] for t in self.final_order]
        by_pct: dict[float, list[Standing]] = defaultdict(list)
        for s in self.standings.values():
            by_pct[s.pct].append(s)
        out = []
        for pct in sorted(by_pct, reverse=True):
            group = by_pct[pct]
            mates = [s.team for s in group]
            out += sorted(group, key=lambda s: (sum(self.h2h[s.team, o] for o in mates), s.rs), reverse=True)
        return out

    def games_behind(self, s: Standing, leader: Standing) -> float:
        return ((leader.w - s.w) + (s.l - leader.l)) / 2

    def team_games(self, team: Team) -> int:
        return self.standings[team].games

    def qualified_batters(self) -> list[Batter]:
        return [
            b for b, line in self.batting.items()
            if line.pa >= QUALIFY_PA_PER_GAME * self.team_games(self.player_team[b])
        ]

    def qualified_pitchers(self) -> list[Pitcher]:
        return [
            p for p, line in self.pitching.items()
            if line.outs >= 3 * QUALIFY_IP_PER_GAME * self.team_games(self.player_team[p])
        ]

    # ---------- 리포트 ----------

    def format_day(self, day: int, games: list[Game]) -> str:
        w = max(width(t.short) for t in self.teams)
        out = [f"{date_label(self.dates[day - 1])}" + (" — 잔여 경기" if day > self.regular_days else "")]
        dh = self.makeups.get(day - 1, [])
        seen: Counter[tuple[Team, Team]] = Counter()
        for g in games:
            a, h = g.score
            note = []
            if (g.away, g.home) in dh:
                seen[g.away, g.home] += 1
                note.append(f"더블헤더 {seen[g.away, g.home]}차전")
            if g.inning > 9:
                note.append(f"연장 {g.inning}회")
            if "끝내기" in g.result_text:
                note.append("끝내기")
            if g.resumed:
                note.append(f"서스펜디드 재개, {'·'.join(g.suspended_at)} 종료 후 멈춤")
            if g.called:
                note.append(f"{g.called} {g.inning_label()}")
            if a == h:
                note.append("무승부")
            wp = f"  승 {g.winning_pitcher.name}" if g.winning_pitcher else ""
            tail = f"  ({', '.join(note)})" if note else ""
            out.append(f"  {rjust(g.away.short, w)} {a:>2} : {h:<2} {ljust(g.home.short, w)}{wp}{tail}")
        if day - 1 in self.rain_log:
            out.append("  우천 취소: " + ", ".join(f"{a.short}-{h.short}" for a, h in self.rain_log[day - 1]))
        if day - 1 in self.suspend_log:
            out.append("  서스펜디드(우천, 나중에 이어서): " + ", ".join(self.suspend_log[day - 1]))
        no_games = [g for g in self.called_log.get(day - 1, []) if g.no_game]
        if no_games:
            out.append("  노게임(우천): " + ", ".join(
                f"{g.away.short} {g.score[0]}:{g.score[1]} {g.home.short} {g.inning_label()}" for g in no_games))
        if day - 1 < len(self.farm_results) and self.farm_results[day - 1]:
            out.append("  [2군] " + ", ".join(f"{a.short} {x}:{y} {h.short}" for a, x, h, y in self.farm_results[day - 1]))
        for m in self.moves:
            if m.day == day - 1:
                out.append(f"    ↕ {m.team.short}: {m.text()}")
        return "\n".join(out)

    def format_standings(self, standings: dict[Team, Standing] | None = None) -> str:
        w = max(width(t.name) for t in self.teams) + 2
        rows = [ljust("순위 팀", w + 5) + "경기  승  패  무   승률  게임차  득점 실점 득실  연속"]
        ranked = self.ranked(standings)
        leader = ranked[0]
        for i, s in enumerate(ranked, 1):
            gb = self.games_behind(s, leader)
            gb_txt = "-" if gb == 0 else f"{gb:.1f}"
            rows.append(
                f"{i:>3}  {ljust(s.team.name, w)}{s.games:>4} {s.w:>3} {s.l:>3} {s.t:>3}  {s.pct:.3f}"
                f"  {gb_txt:>5}  {s.rs:>4} {s.ra:>4} {s.rs - s.ra:>+4}  {rjust(s.streak, 4)}"
            )
        return "\n".join(rows)

    def format_team_stats(self) -> str:
        w = max(width(t.name) for t in self.teams) + 2
        rows = [ljust("팀", w) + " 타율   출루   장타   홈런  경기당득점  팀ERA  선발ERA  불펜ERA  세이브  실책"]
        for s in self.ranked():
            t = s.team
            bat = BattingLine()
            for b in t.org_batters:
                bat.add(self.batting[b])
            sp, rp = PitchingLine(), PitchingLine()
            for p in t.org_pitchers:
                (sp if p.is_starter else rp).add(self.pitching[p])
            pit = PitchingLine()
            pit.add(sp)
            pit.add(rp)
            rows.append(
                f"{ljust(t.name, w)} {bat.avg:.3f}  {bat.obp:.3f}  {bat.slg:.3f}  {bat.hr:>4}"
                f"  {s.rs / max(1, s.games):>9.2f}  {pit.era:>5.2f}  {sp.era:>7.2f}  {rp.era:>7.2f}  {rp.saves:>6}  {self.errors[t]:>4}"
            )
        return "\n".join(rows)

    def format_league(self) -> str:
        bat = BattingLine()
        for line in self.batting.values():
            bat.add(line)
        pit = PitchingLine()
        for pline in self.pitching.values():
            pit.add(pline)
        team_games = sum(s.games for s in self.standings.values())
        extra = sum(1 for r in self.results if r.innings > 9)
        ties = sum(1 for r in self.results if r.away_runs == r.home_runs)
        walk_offs = sum(1 for r in self.results if r.walk_off)
        n = len(self.results)
        return "\n".join([
            f"  경기 수            {n}  (연장 {extra}, 끝내기 {walk_offs}, 무승부 {ties})",
            f"  팀당 경기당 득점   {sum(s.rs for s in self.standings.values()) / team_games:.2f}   (KBO 참고치 약 4.5~5.0)",
            f"  리그 타율/출루/장타 {bat.avg:.3f} / {bat.obp:.3f} / {bat.slg:.3f}   (약 .265 / .340 / .390)",
            f"  삼진율 / 볼넷율    {bat.k / bat.pa:.1%} / {bat.bb / bat.pa:.1%}   (약 19% / 9.5%)",
            f"  팀당 경기당 홈런   {bat.hr / team_games:.2f}   (약 0.7~1.0)",
            f"  팀당 경기당 실책   {sum(self.errors.values()) / team_games:.2f}   (약 0.7~0.8)",
            f"  리그 ERA           {pit.era:.2f}   (실점 중 비자책 {1 - pit.er / max(1, pit.r):.1%})",
            f"  선발 평균          {self.starter_outs / 3 / team_games:.1f}이닝, {self.starter_pitches / team_games:.0f}구",
            f"  경기당 불펜 투입   팀당 {self.relief_apps / team_games:.1f}명",
            f"  완투               {self.complete_games}회 (선발 등판 {team_games}회 중)",
            self._group_row("마무리"),
            self._group_row("승리조"),
            self._group_row("추격조"),
            f"  로테이션 거르기    {sum(t.skips for t in self.teams)}회, 대체 선발 {sum(t.spot_starts for t in self.teams)}회",
            f"  대타 기용          팀당 경기당 {self.pinch_hits / team_games:.2f}회",
            f"  대주자 기용        팀당 경기당 {self.pinch_runs / team_games:.2f}회",
            f"  원포인트 교체      팀당 경기당 {self.one_points / team_games:.2f}회"
            f"  (노린 타자 {self.one_point_line.pa}타석 OPS {self.one_point_line.ops:.3f})",
            f"  도루               팀당 경기당 {bat.sb / team_games:.2f}개, 실패 {bat.cs / team_games:.2f}개"
            f"  (성공률 {bat.sb / max(1, bat.sb + bat.cs):.1%})   (KBO 약 0.7~1.1개, 70~75%)",
            f"  번트               팀당 경기당 {self.bunts / team_games:.2f}회, 희생번트 성공 {bat.sh / team_games:.2f}개"
            f"  (성공률 {bat.sh / max(1, self.bunts):.1%})",
            *self._event_rows(team_games, n),
        ])

    def _event_rows(self, team_games: int, n: int) -> list[str]:
        """폭투·견제사·주루사·이중 도루·홈 스틸·시프트·전진 수비·고의4구·비디오 판독·우천 취소."""
        e = self.events
        tg = max(1, team_games)
        return [
            f"  폭투 / 포일 / 보크 팀당 경기당 {e['폭투'] / tg:.2f} / {e['포일'] / tg:.2f} / {e['보크'] / tg:.3f}",
            f"  견제사 / 주루사    팀당 경기당 {e['견제사'] / tg:.3f} / {e['주루사'] / tg:.2f}",
            f"  이중 도루          {e['이중 도루']}회, 홈 스틸 {e['홈 스틸']}회 (성공 {e['홈 스틸 성공']})",
            f"  대수비 / 히트 앤드 런 팀당 경기당 {e['대수비'] / tg:.2f} / {e['히트 앤드 런'] / tg:.2f}회",
            f"  스퀴즈             {e['스퀴즈']}회 (성공 {e['스퀴즈 성공']})",
            f"  수비 시프트        팀당 경기당 {e['시프트'] / tg:.2f}타석 (안타→아웃 {e['시프트 아웃']}, 땅볼→안타 {e['시프트 안타']})",
            f"  전진 수비          팀당 경기당 {e['전진 수비'] / tg:.2f}타석 (땅볼→안타 {e['전진 수비 안타']}),"
            f" 고의4구 팀당 경기당 {e['고의4구'] / tg:.2f}회",
            f"  비디오 판독        경기당 {e['판독'] / max(1, n):.2f}회, 번복 {e['번복'] / max(1, e['판독']):.0%}"
            f"  (판독하지 않아 그대로 간 오심 {e['오심']}회)",
            f"  우천 취소          {e['우천 취소']}경기, 서스펜디드 {e['서스펜디드']}경기, 노게임 {e['노게임']}경기"
            f" → 다음날 더블헤더 {e['더블헤더']}경기,"
            f" 잔여 경기 {e['잔여 경기']}경기 (잔여 경기일 {len(self.days) - self.regular_days}일)",
            f"  강우 콜드          {e['강우 콜드']}경기 (돔 구장: "
            f"{', '.join(t.park.name for t in self.teams if t.park.dome) or '없음'})",
            f"  일정               {date_label(self.dates[0])} 개막 ~ {date_label(self.dates[-1])} 정규시즌 끝"
            f" (정규 일정 마지막 날 {date_label(self.dates[self.regular_days - 1])})",
        ]

    def _group_row(self, kind: str) -> str:
        l = self.group_lines[kind]
        team_games = max(1, sum(s.games for s in self.standings.values()))
        return (f"  {ljust(kind, 19)}팀당 경기당 {l.games / team_games:.2f}회, {l.innings}이닝  ERA {l.era:.2f}"
                f"  {l.wins}승 {l.losses}패 {l.saves}세 {l.holds}홀드")

    def format_hands(self) -> str:
        """좌우 구성과 상성, 구종 수."""
        batters = [b for t in self.teams for b in t.org_batters]
        pitchers = [p for t in self.teams for p in t.org_pitchers]
        n = len(batters) + len(pitchers)
        lefties = sum(1 for p in pitchers if p.throws == "L")
        kinds = {k: sum(1 for b in batters if b.hand_label == k) for k in ("우투우타", "우투좌타", "좌투좌타", "좌투우타", "우투양타")}
        switch = [b for b in batters if b.bats == "S"]
        same, opp = self.split_lines["same"], self.split_lines["opp"]
        out = [
            f"  투수 {len(pitchers)}명: 우완 {len(pitchers) - lefties}, 좌완 {lefties} ({lefties / len(pitchers):.0%})",
            f"  타자 {len(batters)}명: " + ", ".join(f"{k} {v}" for k, v in kinds.items() if v)
            + f"  — 스위치 히터는 리그 전체 {n}명의 {len(switch) / n:.1%}",
            f"  투수와 같은 손 타석  {same.pa:>6}타석  타율 {same.avg:.3f}  OPS {same.ops:.3f}  삼진율 {same.k / max(1, same.pa):.1%}",
            f"  투수와 반대 손 타석  {opp.pa:>6}타석  타율 {opp.avg:.3f}  OPS {opp.ops:.3f}  삼진율 {opp.k / max(1, opp.pa):.1%}",
            "  [스위치 히터]",
        ]
        for b in switch:
            l1, l2 = self.batting[b], self.farm_batting[b]
            out.append(f"    {ljust(b.name, 8)}{ljust(self.player_team[b].short, 10)}{b.age}세 {ljust(b.position, 3)}"
                       f" 1군 {l1.pa:>3}타석 OPS {l1.ops:.3f}   2군 {l2.pa:>3}타석 OPS {l2.ops:.3f}")
        out.append("  [투구 폼]  인원 / 같은 손 타자 피OPS / 반대 손 타자 피OPS (차이) / 1군 성적")
        for arm in ("오버핸드", "스리쿼터", "사이드암", "언더핸드"):
            pool = [p for p in pitchers if p.arm == arm]
            r_n, l_n = sum(1 for p in pool if p.throws == "R"), sum(1 for p in pool if p.throws == "L")
            s_l, o_l = self.arm_lines[arm, "same"], self.arm_lines[arm, "opp"]
            tot = PitchingLine()
            for p in pool:
                if p in self.pitching:
                    tot.add(self.pitching[p])
            n = max(1, tot.outs)
            out.append(f"    {ljust(arm, 10)}우 {r_n:>3} 좌 {l_n:>3}   {s_l.ops:.3f} ({s_l.pa:>5}타석) / {o_l.ops:.3f} ({o_l.pa:>5}타석)"
                       f" ({o_l.ops - s_l.ops:+.3f})   {tot.innings:>7}이닝 ERA {tot.era:.2f}"
                       f" 9이닝당 삼진 {tot.k * 27 / n:.2f} 땅볼 비율 {tot.ground_rate:.1%}")
        out.append("  [구종 수]")
        for title, pool in (("선발", [p for p in pitchers if p.is_starter]), ("불펜", [p for p in pitchers if not p.is_starter])):
            counts: dict[int, int] = {}
            for p in pool:
                counts[len(p.repertoire)] = counts.get(len(p.repertoire), 0) + 1
            out.append(f"    {title} {len(pool)}명: " + ", ".join(f"{k}종 {v}명" for k, v in sorted(counts.items())))
        types: dict[str, int] = {}
        for p in pitchers:
            for name in p.repertoire:
                types[name] = types.get(name, 0) + 1
        out.append("    구종별 보유: " + ", ".join(f"{k} {v}" for k, v in sorted(types.items(), key=lambda kv: -kv[1])))
        out.append("  [같은 투수를 한 경기에서 몇 번째 만났는지]")
        for title, l in zip(("첫 대결", "두 번째", "세 번째 이상"), self.look_lines):
            out.append(f"    {ljust(title, 14)}{l.pa:>6}타석  타율 {l.avg:.3f}  OPS {l.ops:.3f}  삼진율 {l.k / max(1, l.pa):.1%}")
        out.append("  [선발투수의 구종 수별 피OPS — 같은 타자를 다시 만날수록 얼마나 맞는지]")
        by_count: dict[int, PitchingLine] = {}
        for p, l in self.start_lines.items():
            if p.is_starter:
                by_count.setdefault(len(p.repertoire), PitchingLine()).add(l)
        for k, l in sorted(by_count.items()):
            first, second, third = (self.depth_lines[k, i] for i in range(3))
            out.append(f"    {k}종  첫 대결 {first.ops:.3f} → 두 번째 {second.ops:.3f} → 세 번째 이상 {third.ops:.3f}"
                       f" ({third.ops - first.ops:+.3f})   {l.gs:>4}경기 등판당 {l.outs / 3 / max(1, l.gs):.2f}이닝 ERA {l.era:.2f}")
        out.append("  [구종별 보유 투수의 1군 성적 합산]")
        by_type: dict[str, PitchingLine] = {}
        for p, l in self.pitching.items():
            for name in p.repertoire:
                by_type.setdefault(name, PitchingLine()).add(l)
        for name in sorted(by_type, key=lambda k: -types.get(k, 0)):
            l = by_type[name]
            n = max(1, l.outs)
            out.append(f"    {ljust(name, 10)}{l.innings:>7}이닝  ERA {l.era:.2f}  9이닝당 삼진 {l.k * 27 / n:.2f}"
                       f"  볼넷 {l.bb * 27 / n:.2f}  홈런 {l.hr * 27 / n:.2f}  땅볼 비율 {l.ground_rate:.1%}")
        return "\n".join(out)

    def format_fielding(self) -> str:
        """실책: 팀별 합계는 팀 기록에, 여기는 선수별."""
        bl = self.batting
        played = [b for b in bl if bl[b].games >= 30]
        out = [f"  1군 실책 {sum(self.errors.values())}개 (팀당 경기당 {sum(self.errors.values()) / max(1, sum(s.games for s in self.standings.values())):.2f}개)"]

        def row(i: int, b: Batter) -> str:
            return (f"    {i:>2}. {ljust(b.name, 8)}{ljust(self.player_team[b].short, 10)}{ljust(b.position, 3)}"
                    f" 수비력 {b.fielding:>2}  {bl[b].games:>3}경기  실책 {bl[b].e:>2}")

        out.append("  [실책이 많은 선수]")
        out += [row(i, b) for i, b in enumerate(sorted(played, key=lambda b: (-bl[b].e, b.fielding))[:10], 1)]
        regulars = [b for b in played if bl[b].games >= 100 and b.position != "DH"]
        out.append("  [실책이 적은 선수 — 100경기 이상, 지명타자 제외]")
        out += [row(i, b) for i, b in enumerate(sorted(regulars, key=lambda b: (bl[b].e, -b.fielding))[:5], 1)]
        order = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"]
        out.append("  [수비 위치별 실책]")
        out.append("    " + "  ".join(f"{k} {self.errors_by_pos.get(k, 0)}" for k in order))
        rl = self.range_lines
        saved, missed = sum(v[0] for v in rl.values()), sum(v[1] for v in rl.values())
        games = max(1, sum(s.games for s in self.standings.values()))
        out.append(f"  [수비 범위] 호수비 {saved:.0f}개 (팀당 경기당 {saved / games:.2f}), 놓친 타구 {missed:.0f}개"
                   f" ({missed / games:.2f}) — 막은 실점은 호수비 +, 놓친 타구 −")

        def rrow(i: int, b: Batter) -> str:
            s, m, r = rl[b]
            return (f"    {i:>2}. {ljust(b.name, 8)}{ljust(self.player_team[b].short, 10)}{ljust(b.position, 3)}"
                    f" 수비력 {b.fielding:>2} 주력 {b.speed:>2}  {bl[b].games:>3}경기  호수비 {s:>2.0f}  놓침 {m:>2.0f}  {r:+5.1f}점")
        ranged = [b for b in played if b in rl]
        out.append("    막은 실점이 많은 선수")
        out += [rrow(i, b) for i, b in enumerate(sorted(ranged, key=lambda b: -rl[b][2])[:5], 1)]
        out.append("    막은 실점이 적은 선수")
        out += [rrow(i, b) for i, b in enumerate(sorted(ranged, key=lambda b: rl[b][2])[:5], 1)]
        out.append("    수비 위치별 막은 실점: " + "  ".join(f"{k} {self.range_by_pos.get(k, 0.0):+.0f}" for k in order))
        key = [(t, b, pos) for t in self.teams for b, pos in zip(t.starters, t.slot_positions) if pos in KEY_POSITIONS]
        short = [x for x in key if x[1].fielding < KEY_FIELDING]
        out.append(f"  [센터라인(2루수·유격수·중견수) 주전 {len(key)}명 — 시즌 종료 시점]")
        out.append(f"    수비력 평균 {sum(b.fielding for _, b, _ in key) / max(1, len(key)):.1f}, 기준({KEY_FIELDING}) 미달 {len(short)}명"
                   f" (그중 감독이 타격을 보고 수비력을 따지지 않는 선수 {sum(1 for t, b, _ in short if t.key_exempt(b))}명)")
        for t, b, pos in sorted(short, key=lambda x: x[1].fielding):
            out.append(f"    {ljust(b.name, 8)}{ljust(t.short, 10)}{ljust(t.manager, 8)}{ljust(pos, 3)} 수비력 {b.fielding:>2}"
                       f"  타격 평균 {b.value / 3:.1f}  {bl[b].games:>3}경기  실책 {bl[b].e:>2}  OPS {bl[b].ops:.3f}")
        out.append("  [감독 성향별 — 센터라인 주전 평균과 팀 성적]")
        for name, st in MANAGER_STYLES.items():
            teams = [t for t in self.teams if t.manager == name]
            if not teams:
                continue
            mine = [b for t, b, _ in key if t in teams]
            g = max(1, sum(self.standings[t].games for t in teams))
            out.append(f"    {ljust(name, 8)}{len(teams)}팀  타격 평균 {sum(b.value for b in mine) / 3 / len(mine):.1f}"
                       f"  수비력 {sum(b.fielding for b in mine) / len(mine):.1f}"
                       f"  경기당 실책 {sum(self.errors[t] for t in teams) / g:.2f}"
                       f"  득점 {sum(self.standings[t].rs for t in teams) / g:.2f}  실점 {sum(self.standings[t].ra for t in teams) / g:.2f}"
                       f"  승률 {sum(self.standings[t].w for t in teams) / max(1, sum(self.standings[t].w + self.standings[t].l for t in teams)):.3f}"
                       f"  ({', '.join(t.short for t in teams)})")
        away = sum(1 for t in self.teams for b, pos in zip(t.starters, t.slot_positions) if pos != "DH" and b.position != pos)
        out.append(f"  주 포지션이 아닌 자리를 맡은 주전 {away}명 (시즌 종료 시점, 수비력 -8 적용)")
        return "\n".join(out)

    def format_trades(self) -> str:
        trades = self.trade_log.trades
        if self.deadline_idx < 0:
            return "  마감일 전에 경기가 없어 트레이드가 열리지 않았어요"
        head = f"  마감 {date_label(self.dates[self.deadline_idx])}, {len(trades)}건"
        lines = [head]
        for tr in trades:
            lines.append(f"    {date_label(self.dates[tr.day])} [{tr.kind}] {tr.text()}")
        return "\n".join(lines)

    def format_travel(self) -> str:
        w, l, t = self.travel_record
        n = max(1, self.travel_runs[2])
        days = [x.travel_days for x in self.teams]
        return "\n".join([
            f"  팀당 이동 {sum(days) / len(days):.0f}회 (최소 {min(days)}, 최대 {max(days)}) — 어제와 다른 구장에서 경기한 날",
            f"  한쪽만 이동한 경기 {w + l + t}경기: 이동한 팀 {w}승 {l}패 {t}무 (승률 {w / max(1, w + l):.3f}),"
            f" 경기당 {self.travel_runs[0] / n:.2f}득점 {self.travel_runs[1] / n:.2f}실점",
        ])

    def format_roster(self) -> str:
        t = self.teams[0]
        groups = {"C": 0, "IF": 0, "OF": 0}
        for b in t.batters:
            groups[b.group] += 1
        closers = sum(1 for p in t.bullpen if p.role == "CL")
        farm_p = len(t.farm_pitchers)
        return "\n".join([
            f"  구단 소속 {t.org_size}명 = 1군 {t.roster_size}명 + 2군 {len(t.farm_batters) + farm_p}명"
            f" (2군: 투수 {farm_p}, 타자 {len(t.farm_batters)})",
            f"  1군 등록 {t.roster_size}명, 경기당 출장 {len(t.game_day_roster())}명 (최근 등판한 선발 {len(t.inactive_today())}명 제외)",
            f"  투수 {len(t.all_pitchers)}명: 선발 {len(t.rotation)}, 중간계투 {len(t.bullpen) - closers}, 마무리 {closers}",
            f"  타자 {len(t.batters)}명: 포수 {groups['C']}, 내야수 {groups['IF']} (지명타자 포함), 외야수 {groups['OF']}"
            f" — 주전 {len(t.starters)}, 벤치 {len(t.bench)}",
        ])

    def format_usage(self) -> str:
        """벤치·5선발까지 실제로 쓰였는지 확인용: 팀별 출장 인원."""
        w = max(width(t.name) for t in self.teams) + 2
        rows = [ljust("팀", w) + "출장 타자  벤치 타석  출장 투수  선발 등판 분포    거르기  대체선발"]
        for t in self.teams:
            used_b = sum(1 for b in t.org_batters if self.batting[b].games)
            bench_pa = sum(self.batting[b].pa for b in t.bench)
            used_p = sum(1 for p in t.org_pitchers if self.pitching[p].games)
            gs = "-".join(str(self.pitching[p].gs) for p in t.rotation)
            rows.append(
                f"{ljust(t.name, w)}{used_b:>7}명  {bench_pa:>8}  {used_p:>7}명  {ljust(gs, 16)}"
                f"  {t.skips:>4}회  {t.spot_starts:>5}회"
            )
        return "\n".join(rows)

    def format_moves(self) -> str:
        kinds = {k: sum(1 for m in self.moves if m.kind == k) for k in ("부상", "휴식", "부진", "복귀", "수비")}
        w = max(width(t.name) for t in self.teams) + 2
        out = [
            f"  1군·2군 이동 {len(self.moves)}건: 부상 말소 {kinds['부상']}, 휴식 말소 {kinds['휴식']}, 부진 말소 {kinds['부진']},"
            f" 휴식·부상 후 복귀 {kinds['복귀']}, 수비 보강 {kinds['수비']}",
            "  " + ljust("팀", w) + "부상  휴식  부진  복귀  수비  1군에 올라온 2군 선수",
        ]
        for t in self.teams:
            mine = [m for m in self.moves if m.team is t]
            c = {k: sum(1 for m in mine if m.kind == k) for k in kinds}
            called = sum(1 for x in t.org_batters + t.org_pitchers if x in self.farm_origin and self._played(x))
            out.append(f"  {ljust(t.name, w)}{c['부상']:>4}  {c['휴식']:>4}  {c['부진']:>4}  {c['복귀']:>4}  {c['수비']:>4}"
                       f"  {called:>6}명")

        up_b = sorted((b for b in self.batting if b in self.farm_origin and self.batting[b].pa),
                      key=lambda b: -self.batting[b].pa)[:5]
        out.append("  [2군에서 올라와 가장 많이 뛴 타자]")
        for i, b in enumerate(up_b, 1):
            l = self.batting[b]
            out.append(f"    {i}. {ljust(b.name, 8)}{ljust(self.player_team[b].short, 10)}{b.age}세"
                       f"  {l.games:>3}경기 {l.pa:>3}타석  타율 {l.avg:.3f}  OPS {l.ops:.3f}  홈런 {l.hr}")
        up_p = sorted((p for p in self.pitching if p in self.farm_origin and self.pitching[p].outs),
                      key=lambda p: -self.pitching[p].outs)[:5]
        out.append("  [2군에서 올라와 가장 많이 던진 투수]")
        for i, p in enumerate(up_p, 1):
            l = self.pitching[p]
            out.append(f"    {i}. {ljust(p.name, 8)}{ljust(self.player_team[p].short, 10)}{p.age}세"
                       f"  {l.games:>3}경기({l.gs}선발) {l.innings:>5}이닝  ERA {l.era:.2f}  {l.wins}승 {l.losses}패")
        slumps = [m for m in self.moves if m.kind == "부진"][:8]
        if slumps:
            out.append("  [부진으로 말소된 선수 — 시즌 초반 8건]")
            out += [f"    {m.day + 1:>3}일차 {ljust(m.team.short, 10)}{m.text()}" for m in slumps]
        return "\n".join(out)

    def format_injuries(self) -> str:
        inj = self.injuries
        if not inj:
            return "  부상 없음"
        last = len(self.days)

        def lost(i: Injury) -> int:  # 정규시즌 안에서 빠진 경기일 수
            return max(0, min(i.back, last) - i.day - 1)

        def kind(i: Injury) -> str:
            x = i.player
            return "타자" if isinstance(x, Batter) else "선발" if x.is_starter else "불펜"

        by = Counter(kind(i) for i in inj)
        out = [f"  {len(inj)}건 (타자 {by['타자']}, 선발 {by['선발']}, 불펜 {by['불펜']}), 평균 예상 결장 "
               f"{sum(i.days for i in inj) / len(inj):.0f}일, 시즌 아웃 {sum(i.days >= 120 for i in inj)}건"]
        parts = Counter(i.part for i in inj)
        out.append("  부위: " + ", ".join(f"{p} {n}" for p, n in parts.most_common()))
        w = max(width(t.name) for t in self.teams) + 2
        out.append("  " + ljust("팀", w) + "부상  빠진 경기일(선수 합)  가장 긴 부상")
        for t in self.teams:
            mine = [i for i in inj if i.team is t]
            worst = max(mine, key=lambda i: i.days, default=None)
            note = f"{worst.player.name} {worst.part} {worst.days}일" if worst else ""
            out.append(f"  {ljust(t.name, w)}{len(mine):>4}  {sum(lost(i) for i in mine):>18}  {note}")
        return "\n".join(out)

    def format_farm(self) -> str:
        if not self.farm_days:
            return "  2군 경기 없음"
        fb, fp = self.farm_batting, self.farm_pitching
        bat, pit = self.farm_league_line()
        n = sum(len(d) for d in self.farm_results)
        team_games = max(1, 2 * n)
        cancelled = f", 선수 부족으로 취소 {self.farm_cancelled}" if self.farm_cancelled else ""
        out = [
            f"  팀당 {self.farm_games}경기 일정, {n}경기 진행{cancelled} (실제 퓨처스리그: 2026년 팀당 121경기)",
            f"  경기당 득점 {sum(s.rs for s in self.farm_standings.values()) / team_games:.2f}"
            f"   타율/출루/장타 {bat.avg:.3f} / {bat.obp:.3f} / {bat.slg:.3f}   ERA {pit.era:.2f}",
            "",
            self.format_standings(self.farm_standings),
        ]
        games = {t: s.games for t, s in self.farm_standings.items()}
        qb = [b for b, l in fb.items() if l.pa and l.pa >= FARM_QUALIFY_PA_PER_GAME * games[self.player_team[b]]]
        qp = [p for p, l in fp.items() if l.outs and l.outs >= 3 * FARM_QUALIFY_IP_PER_GAME * games[self.player_team[p]]]

        def up(x) -> str:
            n1 = self.pitching[x].games if isinstance(x, Pitcher) else self.batting[x].games
            return f"  ← 1군 {n1}경기" if n1 else ""

        out += self._leader_block("2군 타율 (규정타석)", qb, lambda b: fb[b].avg,
                                  lambda b: f"{fb[b].avg:.3f}  ({fb[b].pa}타석 OPS {fb[b].ops:.3f}){up(b)}")
        out += self._leader_block("2군 홈런", list(fb), lambda b: (fb[b].hr, fb[b].slg),
                                  lambda b: f"{fb[b].hr}개  ({fb[b].pa}타석){up(b)}")
        out += self._leader_block("2군 평균자책 (규정이닝)", qp, lambda p: fp[p].era,
                                  lambda p: f"{fp[p].era:.2f}  ({fp[p].innings}이닝 {fp[p].wins}승{fp[p].losses}패){up(p)}",
                                  reverse=False)
        out += self._leader_block("2군 다승", list(fp), lambda p: (fp[p].wins, -fp[p].era),
                                  lambda p: f"{fp[p].wins}승 {fp[p].losses}패  (ERA {fp[p].era:.2f}){up(p)}")
        return "\n".join(out)

    def _played(self, x: Batter | Pitcher) -> bool:
        return bool(self.pitching[x].games if isinstance(x, Pitcher) else self.batting[x].games)

    # ---------- 시즌 체력 리포트 ----------

    def _half_ops(self, batters) -> tuple[float, float]:
        out = []
        for half in (0, 1):
            line = BattingLine()
            for b in batters:
                line.add(self.batting_half[half][b])
            out.append(line.ops)
        return out[0], out[1]

    def _half_era(self, pitchers) -> tuple[float, float]:
        out = []
        for half in (0, 1):
            line = PitchingLine()
            for p in pitchers:
                line.add(self.pitching_half[half][p])
            out.append(line.era)
        return out[0], out[1]

    def format_stamina(self) -> str:
        groups = [("25세 이하", 0, 25), ("26~29세", 26, 29), ("30~33세", 30, 33), ("34세 이상", 34, 99)]
        regulars = [b for t in self.teams for b in t.starters]
        starters = [p for t in self.teams for p in t.rotation]
        relievers = [p for t in self.teams for p in t.bullpen]

        def mean(xs) -> float:
            xs = list(xs)
            return sum(xs) / len(xs) if xs else 0.0

        out = ["  [나이대별 — 시즌 체력은 100에서 시작, 85 아래부터 능력치 저하]"]
        out.append("    " + ljust("주전 타자", 12) + "인원  중간 체력  최종 체력   OPS 전반 → 후반")
        for label, lo, hi in groups:
            g = [b for b in regulars if lo <= b.age <= hi]
            if g:
                o1, o2 = self._half_ops(g)
                out.append(
                    f"    {ljust(label, 12)}{len(g):>3}명  {mean(self.energy_mid.get(b, b.energy) for b in g):>8.1f}"
                    f"  {mean(b.energy for b in g):>8.1f}   {o1:.3f} → {o2:.3f} ({o2 - o1:+.3f})"
                )
        for title, pool in (("선발 투수", starters), ("불펜 투수", relievers)):
            out.append("    " + ljust(title, 12) + "인원  중간 체력  최종 체력   ERA 전반 → 후반")
            for label, lo, hi in groups:
                g = [p for p in pool if lo <= p.age <= hi]
                if g:
                    e1, e2 = self._half_era(g)
                    out.append(
                        f"    {ljust(label, 12)}{len(g):>3}명  {mean(self.energy_mid.get(p, p.energy) for p in g):>8.1f}"
                        f"  {mean(p.energy for p in g):>8.1f}   {e1:.2f} → {e2:.2f} ({e2 - e1:+.2f})"
                    )

        def bat_row(i: int, b: Batter) -> str:
            o1, o2 = self._half_ops([b])
            return (
                f"    {i}. {ljust(b.name, 8)}{ljust(self.player_team[b].short, 10)}{b.age}세 내구 {b.durability:>2}"
                f"  체력 {b.energy:>5.1f}  {self.batting[b].games:>3}경기  OPS {o1:.3f} → {o2:.3f} ({o2 - o1:+.3f})"
            )

        def pit_row(i: int, p: Pitcher) -> str:
            e1, e2 = self._half_era([p])
            return (
                f"    {i}. {ljust(p.name, 8)}{ljust(self.player_team[p].short, 10)}{p.age}세 내구 {p.durability:>2}"
                f"  체력 {p.energy:>5.1f}  {self.pitching[p].gs:>2}선발 {self.pitching[p].innings:>5}이닝"
                f"  ERA {e1:.2f} → {e2:.2f} ({e2 - e1:+.2f})"
            )

        by_energy = sorted(regulars, key=lambda b: b.energy)
        out.append("  [후반기에 체력이 많이 떨어진 주전 타자]")
        out += [bat_row(i, b) for i, b in enumerate(by_energy[:5], 1)]
        out.append("  [끝까지 체력을 유지한 주전 타자 — 30세 이상]")
        veterans = sorted((b for b in regulars if b.age >= 30), key=lambda b: -b.energy)
        out += [bat_row(i, b) for i, b in enumerate(veterans[:5], 1)]
        # 시즌 내내 로테이션을 돈 선발만 비교한다 (막 올라온 선수 제외)
        sp_sorted = sorted((p for p in starters if self.pitching[p].gs >= 15), key=lambda p: p.energy)
        out.append("  [후반기에 체력이 많이 떨어진 선발]")
        out += [pit_row(i, p) for i, p in enumerate(sp_sorted[:5], 1)]
        out.append("  [끝까지 체력을 유지한 선발]")
        out += [pit_row(i, p) for i, p in enumerate(reversed(sp_sorted[-5:]), 1)]
        return "\n".join(out)

    def _leader_block(self, title: str, players, key, fmt, reverse=True, top=5) -> list[str]:
        ranked = sorted(players, key=key, reverse=reverse)[:top]
        out = [f"  [{title}]"]
        for i, p in enumerate(ranked, 1):
            team = self.player_team[p].short
            out.append(f"    {i}. {ljust(p.name, 8)}{ljust(team, 10)}{p.age}세  {fmt(p)}")
        return out

    def format_leaders(self) -> str:
        bl, pl = self.batting, self.pitching
        qb, qp = self.qualified_batters(), self.qualified_pitchers()
        all_b, all_p = list(bl), list(pl)
        out: list[str] = []
        out += self._leader_block("타율 (규정타석)", qb, lambda b: bl[b].avg,
                                  lambda b: f"{bl[b].avg:.3f}  ({bl[b].ab}타수 {bl[b].h}안타)")
        out += self._leader_block("홈런", all_b, lambda b: (bl[b].hr, bl[b].slg), lambda b: f"{bl[b].hr}개")
        out += self._leader_block("타점", all_b, lambda b: (bl[b].rbi, bl[b].hr), lambda b: f"{bl[b].rbi}점")
        out += self._leader_block("도루", all_b, lambda b: (bl[b].sb, -bl[b].cs),
                                  lambda b: f"{bl[b].sb}개  (실패 {bl[b].cs}, 주력 {b.speed} {b.legs}, {b.style})")
        out += self._leader_block("OPS (규정타석)", qb, lambda b: bl[b].ops,
                                  lambda b: f"{bl[b].ops:.3f}  ({bl[b].obp:.3f}/{bl[b].slg:.3f})")
        out += self._leader_block("평균자책 (규정이닝)", qp, lambda p: pl[p].era,
                                  lambda p: f"{pl[p].era:.2f}  ({pl[p].innings}이닝 {pl[p].wins}승{pl[p].losses}패)",
                                  reverse=False)
        out += self._leader_block("다승", all_p, lambda p: (pl[p].wins, -pl[p].era),
                                  lambda p: f"{pl[p].wins}승 {pl[p].losses}패  (ERA {pl[p].era:.2f})")
        out += self._leader_block("탈삼진", all_p, lambda p: pl[p].k,
                                  lambda p: f"{pl[p].k}개  ({pl[p].innings}이닝)")
        out += self._leader_block("세이브", all_p, lambda p: (pl[p].saves, -pl[p].era),
                                  lambda p: f"{pl[p].saves}개  ({pl[p].games}경기 ERA {pl[p].era:.2f})")
        out += self._leader_block("홀드", all_p, lambda p: (pl[p].holds, -pl[p].era),
                                  lambda p: f"{pl[p].holds}개  ({pl[p].games}경기 ERA {pl[p].era:.2f})")
        return "\n".join(out)

    def format_parks(self) -> str:
        """구장별 경기당 득점·홈런·2루타·3루타. 팩터는 담장 거리·높이·좌중간 깊이로 정한 홈런 배율 (리그 평균 1.00)."""
        w = max(width(t.park.name) for t in self.teams) + 2
        rows = [ljust("구장", w) + "      팀      팩터  경기  경기당 득점  홈런  2루타  3루타"]
        for t in sorted(self.teams, key=lambda t: -t.park.hr_factor):
            g, r, hr, d2, d3 = (self.park_lines.get(t, []) + [0] * 5)[:5]
            gg = max(1, g)
            roof = "돔" if t.park.dome else "  "
            rows.append(f"{ljust(t.park.name, w)}{roof} {ljust(t.short, 8)} {t.park.hr_factor:>5.2f} {g:>5}"
                        f"  {r / gg:>10.2f} {hr / gg:>5.2f} {d2 / gg:>6.2f} {d3 / gg:>6.2f}")
        rows.append("  담장 (좌·중·우 m, 높이 m): " + ", ".join(
            f"{t.short} {t.park.left:g}·{t.park.center:g}·{t.park.right:g}/{t.park.wall:g}" for t in self.teams))
        rows.append("  좌중간·우중간 (m) / 파울 지역 (배): " + ", ".join(
            f"{t.short} {t.park.alley_distance:.0f}/{t.park.foul:g}" for t in self.teams))
        return "\n".join(rows)

    def crowd_total(self) -> tuple[int, int]:
        """(홈 경기 수, 총관중) — 리그 전체 정규시즌."""
        return sum(g.games for g in self.gates.values()), sum(g.total for g in self.gates.values())

    def format_crowds(self) -> str:
        """구단별 홈 관중 (경기당 많은 순)과 요일별 평균."""
        w = max(width(t.name) for t in self.teams) + 2
        rows = [ljust("구단", w) + " 관중석   홈경기     총관중   경기당  점유율  매진     최다"]
        for t in sorted(self.teams, key=lambda t: -self.gates[t].avg):
            g, cap = self.gates[t], t.park.capacity
            rows.append(f"{ljust(t.name, w)}{cap:>7,} {g.games:>8} {g.total:>10,} {g.avg:>8,.0f}"
                        f" {g.avg / cap:>7.0%} {g.full:>5} {g.best:>8,}")
        n, total = self.crowd_total()
        rows.append(f"  리그 전체: {n}경기 {total:,}명, 경기당 {total / max(1, n):,.0f}명")
        days: dict[int, list[int]] = {}
        for g in self.gates.values():
            for d, (c, m) in g.by_day.items():
                row = days.setdefault(d, [0, 0])
                row[0] += c
                row[1] += m
        names = "월화수목금토일"
        rows.append("  요일별 경기당: " + ", ".join(f"{names[d]} {m / c:,.0f}" for d, (c, m) in sorted(days.items())))
        return "\n".join(rows)

    def format_payrolls(self) -> str:
        """구단별 연봉 총액 (많은 순)과 최고 연봉 선수."""
        w = max(width(t.name) for t in self.teams) + 2
        rows = [ljust("구단", w) + "   총액  1군 몫  외국인  선수  최고 연봉"]
        for t in sorted(self.teams, key=lambda t: -self.payrolls[t].total):
            pr = self.payrolls[t]
            (x, v), = pr.top()
            rows.append(f"{ljust(t.name, w)}{money(pr.total):>7}{money(pr.first_total):>8}{money(pr.foreign):>8}{len(pr.pay):>6}"
                        f"  {x.name} {money(v)}")
        totals = [pr.total for pr in self.payrolls.values()]
        pays = sorted(v for pr in self.payrolls.values() for x, v in pr.pay.items() if x in pr.first)
        rows.append(f"  구단 평균 {money(round(sum(totals) / len(totals)))}, 1군 평균 연봉 {money(round(sum(pays) / len(pays)))},"
                    f" 1군 중간값 {money(pays[len(pays) // 2])} (외국인 연봉은 총액 상한에 넣지 않는다)")
        return "\n".join(rows)

    def format_report(self) -> str:
        n = len(self.teams)
        bar = "=" * 64
        return "\n".join([
            bar,
            f" 낫아웃 리그 {self.year} 시즌 결과 — {n}개 팀, 팀당 {self.games_per_team}경기",
            bar,
            "",
            "■ 선수단 구성 (KBO 1군 엔트리 기준)",
            self.format_roster(),
            "",
            "■ 최종 순위",
            self.format_standings(),
            *self.tiebreaks,
            "",
            "■ 올스타전",
            self.all_star.format() if self.all_star else "  치르지 않음",
            "",
            f"■ {self.year} 포스트시즌",
            self.postseason.format() if self.postseason else "  아직 치르지 않음",
            "",
            "■ 팀 기록",
            self.format_team_stats(),
            "",
            "■ 리그 전체 (밸런스 확인용)",
            self.format_league(),
            "",
            "■ 좌우·구종",
            self.format_hands(),
            "",
            "■ 수비 (실책·수비 범위)",
            self.format_fielding(),
            "",
            "■ 선수단 활용",
            self.format_usage(),
            "",
            "■ 구장 (홈 경기 기준)",
            self.format_parks(),
            "",
            "■ 관중 (정규시즌 홈 경기)",
            self.format_crowds(),
            "",
            "■ 연봉 (시즌 시작 명단, 공식으로 정한 값 · 아직 결과에 영향 없음)",
            self.format_payrolls(),
            "",
            "■ 구단 장부 (정규시즌, 아직 결과에 영향 없음)",
            format_ledgers(self),
            "",
            "■ 구장 이동",
            self.format_travel(),
            "",
            "■ 1군·2군 이동",
            self.format_moves(),
            "",
            "■ 부상 (정규시즌)",
            self.format_injuries(),
            "",
            "■ 시즌 중 트레이드",
            self.format_trades(),
            "",
            "■ 2군 리그",
            self.format_farm(),
            "",
            "■ 시즌 체력 (전반기 vs 후반기)",
            self.format_stamina(),
            "",
            "■ 개인 기록 TOP 5",
            self.format_leaders(),
        ])
