"""팀: 1군 28명(주전 9, 벤치 5, 선발 5, 불펜 9)과 2군, 그날의 라인업·타순 관리."""

import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .ballpark import Ballpark, park_for
from .player import Batter, Pitcher

ROSTER_SIZE = 28  # KBO 1군 등록 인원
GAME_DAY_SIZE = 26  # 경기당 출장 가능 인원
REST_AT = 12  # 타자 피로가 이만큼 쌓이면 휴식 (포수는 경기당 2씩 쌓임). 시즌 체력이 낮으면 더 자주 쉰다
MAX_RESTS_PER_DAY = 2

# ---- 시즌 체력 ----
BATTER_DRAIN = 0.25  # 타자가 한 경기 뛰면 줄어드는 시즌 체력 (나이·내구력 배율 적용)
CATCHER_DRAIN_MULT = 1.6
BATTER_REST_RECOVERY = 1.5  # 타자가 하루 쉬면 회복하는 양
OFF_DAY_FATIGUE = 2  # 경기 없는 날 줄어드는 타자의 연속 출장 피로
PITCHER_DAILY_RECOVERY = 0.12  # 투수가 하루에 회복하는 양
SKIP_AT = 60  # 선발의 시즌 체력이 이 아래면 로테이션을 한 번 거른다
SKIP_DAYS = 5  # 거를 때 쉬는 일수
SKIP_DAILY_RECOVERY = 0.8  # 거르고 쉬는 동안 하루에 추가로 회복하는 양
FARM_DAILY_RECOVERY = 1.2  # 2군에서 하루에 회복하는 시즌 체력

# ---- 이동 ----
# 어제와 다른 구장에서 경기하는 날(시리즈 첫 경기)은 밤사이 이동하느라 덜 쉰다
TRAVEL_RECOVERY = 0.6  # 이동일의 회복량 배율 (투수의 경기 피로·시즌 체력, 쉬는 타자의 시즌 체력)
TRAVEL_DRAIN = 1.3  # 이동일에 출장한 타자의 시즌 체력 소모 배율

# ---- 센터라인 수비와 감독 성향 ----
# 2루수·유격수·중견수는 수비 비중이 커서, 주전을 고를 때 수비력이 기준에 못 미치면 타격 기량에서 깎아 본다.
# 타격이 충분히 좋으면 수비력을 따지지 않고 기용한다. 얼마나 깎고 어디서부터 봐주는지는 감독 성향에 달렸다
KEY_POSITIONS = ("2B", "SS", "CF")
KEY_FIELDING = 50  # 기준 수비력
# 센터라인 밖 자리도 수비력을 본다: (기준 수비력, 센터라인에 견준 비중). 기준은 그 자리 선수의 보통 수비력
# (`engine/newplayer.py`의 FIELDING_BASE), 비중은 그 자리로 가는 타구와 수비 부담으로 정했다
SIDE_FIELDING = {"C": (52, 0.7), "3B": (51, 0.6), "RF": (50, 0.5), "LF": (47, 0.4), "1B": (47, 0.3)}

# ---- 타순: 감독이 주전 9명을 고른 뒤 타격으로 줄을 세운다 (수비 위치는 선수를 따라간다) ----
# 4번 장타(파워 2 + 컨택) → 3번 기량 → 1번 출루와 발(컨택 + 선구안 + 주력 × LEADOFF_SPEED) → 2번 기량 → 5번 장타 → 나머지 기량 순
LEADOFF_SPEED = 0.5


@dataclass(frozen=True)
class ManagerStyle:
    short_weight: float  # 기준보다 수비력이 1 모자랄 때마다 타격 능력치 평균을 이만큼 낮춰 본다
    bat_exempt: float  # 타격 능력치 평균(컨택·파워·선구안)이 이 이상이면 수비력 부족을 따지지 않는다
    plus_weight: float  # 기준보다 수비력이 1 높을 때마다 타격 능력치 평균을 이만큼 높여 본다


MANAGER_STYLES = {
    "공격형": ManagerStyle(short_weight=0.2, bat_exempt=49, plus_weight=0.0),  # 수비가 조금 모자라도 잘 치는 선수
    "균형형": ManagerStyle(short_weight=0.5, bat_exempt=52, plus_weight=0.0),
    "수비형": ManagerStyle(short_weight=0.9, bat_exempt=56, plus_weight=0.3),  # 수비가 좋은 선수를 먼저
}
DEFAULT_MANAGER = "균형형"


@dataclass
class Manager:
    """감독. 성향은 센터라인 주전 평가를, 육성 능력은 선수 성장 속도를, 운영 능력은 경기 중 판단을 바꾼다."""

    name: str = "감독"
    style: str = DEFAULT_MANAGER  # 공격형 / 균형형 / 수비형
    develop: int = 50  # 육성 능력 1~100, 50이 평균
    tactics: int = 50  # 운영 능력 1~100, 50이 평균: 경기 중 판단의 정확도와 체력 관리
    hook: str = "보통"  # 운영 성향 — 선발 교체: 길게 / 보통 / 일찍
    pinch: str = "보통"  # 운영 성향 — 대타·대주자: 적극 / 보통 / 신중
    play: str = "보통"  # 운영 성향 — 작전(도루·번트): 적극 / 보통 / 신중
    reputation: int = 50  # 평판: 구단이 영입할 때 보는 값. 성적에 따라 오르내린다
    hired: int = 0  # 이 구단에서 처음 맡은 시즌 (0이면 리그 시작부터)
    contract_end: int = 3  # 계약이 끝나는 시즌
    career: list[dict] = field(default_factory=list)  # 떠난 구단 [{team, from, to, rank 평균 순위, end 떠난 사유}]


# ---- 운영 능력 ----
TACTICS_SHARP = 80  # 운영 능력이 이 이상이면 판단에 오차가 없다
TACTICS_BLIND = 20  # 이 이하면 좌우 맞춤·세 바퀴째 같은 판단을 전혀 하지 않는다
CARE_EFFECT = 0.014  # 운영 능력 1당 쉬는 선수의 회복량 변화. 80이면 +42%, 20이면 -42%
EVAL_NOISE = 8.0  # 운영 능력이 낮은 감독이 자기 선수의 기량을 잘못 보는 정도 (능력치 합계 단위, sloppiness 1일 때)
HOOK_STYLES = ("길게", "보통", "일찍")
PINCH_STYLES = ("적극", "보통", "신중")
PLAY_STYLES = ("적극", "보통", "신중")


# ---- 스카우트 ----
SCOUT_FOCUSES = ("균형", "투수", "타자")


@dataclass
class Scout:
    """신인 드래프트에서 선수를 평가하는 사람. 실력이 좋을수록 실제 잠재력에 가깝게 본다."""

    name: str = "스카우트"
    skill: int = 50  # 실력 1~100, 50이 평균
    focus: str = "균형"  # 전문 분야: 균형 / 투수 / 타자. 전문 분야는 더 정확히, 그 밖은 조금 덜 정확히 본다
    reputation: int = 50  # 평판: 구단이 영입할 때 보는 값. 실력을 어느 정도만 반영한다
    hired: int = 0  # 지금 구단에서 처음 맡은 드래프트의 해 (0이면 리그 시작부터)
    contract_end: int = 4  # 계약이 끝나는 해
    career: list[dict] = field(default_factory=list)  # 떠난 구단 [{team, from, to, end 떠난 사유, note 평가}]


# ---- 불펜 분류 ----
WIN_GROUP_SIZE = 4  # 승리조 인원 (마무리 제외). 나머지 중간계투는 추격조

OUTFIELD = ("LF", "CF", "RF")


@dataclass(eq=False)
class Team:
    name: str  # 예: 서울 호크스
    short: str  # 예: 호크스 (스코어 표기용)
    color: str  # 내부용 팀 컬러 (UI 강조색)
    lineup: list[Batter]  # 오늘 타순 (경기 중 대타로 바뀔 수 있음)
    rotation: list[Pitcher]
    bullpen: list[Pitcher]
    bench: list[Batter] = field(default_factory=list)
    farm_batters: list[Batter] = field(default_factory=list)  # 2군
    farm_pitchers: list[Pitcher] = field(default_factory=list)
    manager: str = DEFAULT_MANAGER  # 감독 성향: 공격형 / 균형형 / 수비형
    slots: list[str] | None = None  # 타순별 수비 위치. 없으면 lineup 선수들의 주 포지션
    head: Manager | None = None  # 감독. 없으면 manager 성향의 이름 없는 감독
    scout: Scout = field(default_factory=Scout)
    city: str = ""  # 연고지 도시. 비어 있으면 구단 이름의 첫 단어 (기본 리그)
    ballpark: Ballpark | None = None  # 홈 구장. 없으면 도시의 기본 리그 구장 (새 게임은 구단마다 정해 둔다)
    funds: int = 0  # 구단 잔고 (만원): 지난 시즌까지의 수지 합 (증축비는 바로 빠진다)
    fans: float = 0.0  # 팬층 변화: 시장 크기에 더하는 값. 성적·입장권 가격에 따라 해마다 오르내린다
    ticket: str = "보통"  # 입장권 가격: 할인 / 보통 / 인상 (`engine/finance.py`)
    building: int = 0  # 짓고 있는 관중석 (다음 오프시즌에 완공)
    market: float | None = None  # 관중이 보는 시장 크기. 없으면 연고지 도시의 값 (새 게임 플레이어 구단은 난이도로 정한다)
    difficulty: str | None = None  # 새 게임 플레이어 구단의 난이도. 난이도별 도움 규칙(`engine/club.py`의 ASSISTS)을 볼 때
    boost: int = 0  # 포스트시즌 진출 뒤 관중이 늘어나는 남은 시즌 수 (난이도 도움)
    _misjudged: dict = field(default_factory=dict, init=False, repr=False)
    # 수비 범위의 자리별 기준 (그 시즌 리그 1군 주전 평균). 시즌이 정하고 저장하지 않는다 (`engine/game.py`)
    range_base: dict = field(default_factory=dict, init=False, repr=False)
    record_log: list[dict] = field(default_factory=list)  # 최근 시즌 성적 [{year, rank, expect 전력 순위, wins}]
    # 드래프트 지명 기록 (해 → [{pick, round, seen 스카우트가 본 잠재력, last 떠날 때의 기량}])
    draft_log: dict[str, list[dict]] = field(default_factory=dict)
    retired_numbers: list[dict] = field(default_factory=list)  # 영구결번 [{number, name, pid, year}] (`engine/hall.py`)
    starters: list[Batter] = field(init=False)  # 타순별 주전 9명
    slot_positions: list[str] = field(init=False)  # 타순별 수비 위치 (경기 중에는 고정, 주전을 다시 정할 때 타순과 함께 바뀐다)
    bench_today: list[Batter] = field(init=False)  # 오늘 아직 안 나온 벤치
    pitcher: Pitcher = field(init=False)  # 지금 마운드에 있는 투수
    order_idx: int = field(default=0, repr=False)
    rotation_order: list[Pitcher] = field(init=False, repr=False)  # 다음 등판 순서
    skips: int = field(default=0, repr=False)  # 로테이션을 거른 횟수
    spot_starts: int = field(default=0, repr=False)  # 대체 선발이 나선 횟수
    location: "Team | None" = field(default=None, repr=False)  # 지금 머무는 구장의 홈 팀 (None이면 자기 홈)
    traveled_today: bool = field(default=False, repr=False)  # 오늘 경기를 위해 이동했는지
    travel_days: int = field(default=0, repr=False)
    # 접전이 아닐 때 불펜을 고르는 기준 (값이 큰 투수부터). None이면 시즌 체력이 많이 남은 순서
    reliever_key: "Callable[[Pitcher], object] | None" = field(default=None, repr=False)
    # 플레이어가 정한 운영 방침: hook·pinch·play·style 중 정한 것만. 없는 값은 감독 성향을 따른다
    policy: dict = field(default_factory=dict)
    # 플레이어가 정한 타순 [(pid, 수비 위치)] 9명. 시즌 동안만 쓰고, 한 명이라도 1군에 없으면 감독이 정한다
    lineup_plan: list | None = field(default=None, init=False, repr=False)
    win_pins: list = field(default_factory=list, init=False, repr=False)  # 플레이어가 고른 승리조 (pid)
    _auto_slots: list | None = field(default=None, init=False, repr=False)  # 타순 계획 전의 자리별 수비 위치

    def __post_init__(self) -> None:
        self.pitcher = self.rotation[0]
        self.starters = list(self.lineup)
        if self.head is None:
            self.head = Manager(style=self.manager)
        self.manager = self.head.style
        self.slot_positions = list(self.slots) if self.slots else [b.position for b in self.starters]
        self.bench_today = list(self.bench)
        self.rotation_order = list(self.rotation)
        self._initial = (
            list(self.starters), list(self.bench), list(self.rotation), list(self.bullpen),
            list(self.farm_batters), list(self.farm_pitchers),
            {p: p.role for p in self.org_pitchers},
        )

    def reset_season(self) -> None:
        """시즌 시작 상태로: 1군·2군 명단과 체력·피로 초기화."""
        self.clear_plan()
        starters, bench, rotation, bullpen, farm_b, farm_p, roles = self._initial
        self.starters, self.bench = list(starters), list(bench)
        self.rotation, self.bullpen = list(rotation), list(bullpen)
        self.farm_batters, self.farm_pitchers = list(farm_b), list(farm_p)
        self.lineup = list(self.starters)
        self.bench_today = list(self.bench)
        self.rotation_order = list(self.rotation)
        self.skips = self.spot_starts = self.travel_days = 0
        self.location, self.traveled_today = None, False
        for b in self.org_batters:
            b.energy, b.fatigue, b.out_until, b.resting = 100.0, 0, 0, False
            b.injury, b.hurt_until = "", 0
        for p in self.org_pitchers:
            p.role = roles[p]
            p.energy, p.tired, p.skip_days, p.spot, p.out_until, p.resting = 100.0, 0.0, 0, False, 0, False
            p.injury, p.hurt_until = "", 0
        self.reorder_batters()
        self.lineup = list(self.starters)
        self.bench_today = list(self.bench)

    @property
    def park(self) -> Ballpark:
        """홈 구장. 새 게임 구단은 만들 때 정한 구장, 기본 리그는 구단 이름의 도시로 정한다."""
        return self.ballpark if self.ballpark is not None else park_for(self.name)

    @property
    def home_city(self) -> str:
        return self.city or (self.name.split()[0] if self.name else "")

    # ---------- 명단 ----------

    @property
    def all_pitchers(self) -> list[Pitcher]:
        """1군 투수."""
        return self.rotation + self.bullpen

    @property
    def batters(self) -> list[Batter]:
        """1군 타자."""
        return self.starters + self.bench

    @property
    def org_batters(self) -> list[Batter]:
        """구단 소속 타자 전원 (1군 + 2군)."""
        return self.batters + self.farm_batters

    @property
    def org_pitchers(self) -> list[Pitcher]:
        return self.all_pitchers + self.farm_pitchers

    @property
    def roster_size(self) -> int:
        return len(self.batters) + len(self.all_pitchers)

    @property
    def org_size(self) -> int:
        return len(self.org_batters) + len(self.org_pitchers)

    @property
    def win_group(self) -> list[Pitcher]:
        """승리조: 마무리를 뺀 불펜 중 기량이 좋은 투수들. 이기고 있거나 동점인 후반에 나선다.
        플레이어가 고른 투수(win_pins)가 있으면 그 투수들이 먼저 들어간다."""
        relievers = sorted((p for p in self.bullpen if p.role != "CL"), key=lambda p: -self.judged_pitcher(p))
        if self.win_pins:
            pinned = [p for p in relievers if p.pid in self.win_pins]
            relievers = pinned + [p for p in relievers if p not in pinned]
        return relievers[:WIN_GROUP_SIZE]

    @property
    def chase_group(self) -> list[Pitcher]:
        """추격조: 지고 있거나 점수 차가 클 때 나서는 나머지 중간계투."""
        win = self.win_group
        return [p for p in self.bullpen if p.role != "CL" and p not in win]

    def inactive_today(self) -> list[Pitcher]:
        """출장 명단에서 빠지는 선수: 최근에 던진 선발부터 제외해 26명을 맞춘다."""
        n = max(0, self.roster_size - GAME_DAY_SIZE)
        return [p for p in reversed(self.rotation_order) if p is not self.pitcher][:n]

    def game_day_roster(self) -> list[Batter | Pitcher]:
        out = set(self.inactive_today())
        return [x for x in self.batters + self.all_pitchers if x not in out]

    # ---------- 1군·2군 이동 ----------

    def slot_group(self, idx: int) -> str:
        pos = self.slot_positions[idx]
        return "C" if pos == "C" else "OF" if pos in OUTFIELD else "IF"

    def swap_batter(self, down: Batter, up: Batter) -> None:
        """down을 2군으로 내리고 up을 1군에 올린다. 같은 포지션 그룹끼리만."""
        assert down.group == up.group
        if down in self.starters:
            self.starters[self.starters.index(down)] = up
        else:
            self.bench[self.bench.index(down)] = up
        self.farm_batters.remove(up)
        self.farm_batters.append(down)
        up.fatigue = 0
        self.reorder_batters()

    @property
    def sloppiness(self) -> float:
        """판단 오차의 크기: 운영 능력 80 이상이면 0, 50이면 0.5, 20이면 1."""
        return max(0.0, TACTICS_SHARP - self.head.tactics) / (TACTICS_SHARP - TACTICS_BLIND)

    @property
    def awareness(self) -> float:
        """좌우 맞춤·세 바퀴째처럼 한 수 더 보는 판단을 얼마나 반영하는지: 20 이하면 0, 80 이상이면 1."""
        return max(0.0, min(1.0, (self.head.tactics - TACTICS_BLIND) / (TACTICS_SHARP - TACTICS_BLIND)))

    def misjudge(self, x: Batter | Pitcher) -> float:
        """감독이 이 선수의 기량을 잘못 보는 정도. 같은 감독은 같은 선수를 한 해 동안 같은 쪽으로 잘못 본다."""
        if not self.sloppiness:
            return 0.0
        key = (self.head.name, x.name, x.age)
        if key not in self._misjudged:
            unit = random.Random(f"{key}").gauss(0, 1)
            self._misjudged[key] = unit * (1.0 if isinstance(x, Batter) else 2 / 3)
        return self._misjudged[key] * EVAL_NOISE * self.sloppiness

    def judged_value(self, b: Batter, pos: str) -> float:
        """주전을 고를 때 감독이 실제로 보는 값: 성향에 따른 평가 + 감독의 평가 오차."""
        return self.lineup_value(b, pos) + self.misjudge(b)

    def judged_pitcher(self, p: Pitcher) -> float:
        return p.value + self.misjudge(p)

    @property
    def care(self) -> float:
        """체력 관리: 쉬는 선수의 회복량에 곱해지는 값."""
        return 1 + (self.head.tactics - 50) * CARE_EFFECT

    @property
    def style(self) -> ManagerStyle:
        return MANAGER_STYLES[self.policy.get("style", self.manager)]

    def tactic(self, key: str) -> str:
        """운영 성향 (hook 선발 교체 / pinch 대타·대주자 / play 작전): 플레이어가 정했으면 그 값, 아니면 감독 성향."""
        return self.policy.get(key) or getattr(self.head, key)

    # ---------- 플레이어의 라인업·투수진 계획 ----------

    def set_lineup_plan(self, plan: list | None) -> None:
        """타순 계획 [(pid, 수비 위치)] 9명을 정한다 (None이면 감독에게 맡긴다). 곧바로 주전을 다시 정한다."""
        if plan is not None and self._auto_slots is None:
            self._auto_slots = list(self.slot_positions)
        if plan is None and self._auto_slots is not None:
            self.slot_positions, self._auto_slots = self._auto_slots, None
        self.lineup_plan = [tuple(x) for x in plan] if plan is not None else None
        self.reorder_batters()

    def clear_plan(self) -> None:
        """시즌 동안만 쓰는 계획(타순·승리조)을 지운다."""
        if self._auto_slots is not None:
            self.slot_positions, self._auto_slots = self._auto_slots, None
        self.lineup_plan, self.win_pins = None, []

    def _plan_fits(self) -> bool:
        """타순 계획을 지금 1군 명단으로 그대로 쓸 수 있으면 주전을 계획대로 세운다."""
        plan = self.lineup_plan
        if not plan:
            return False
        players = {b.pid: b for b in self.starters + self.bench}
        pids = [pid for pid, _ in plan]
        if len(set(pids)) != len(pids) or any(pid not in players for pid in pids):
            return False
        if sorted(pos for _, pos in plan) != sorted(self._auto_slots or self.slot_positions):
            return False
        everyone = self.starters + self.bench
        self.starters = [players[pid] for pid in pids]
        self.slot_positions = [pos for _, pos in plan]
        self.bench = [b for b in everyone if b not in self.starters]
        return True

    def set_rotation(self, pids: list[int]) -> None:
        """다음 등판 순서를 정한다 (선발진 pid 순서). 빠진 선발은 뒤에 원래 순서대로."""
        by = {p.pid: p for p in self.rotation_order}
        first = [by[i] for i in pids if i in by]
        self.rotation_order = first + [p for p in self.rotation_order if p not in first]

    def set_closer(self, pid: int) -> None:
        """불펜의 이 투수에게 마무리를 맡긴다."""
        new = next((p for p in self.bullpen if p.pid == pid), None)
        if new is None:
            return
        for p in self.bullpen:
            if p.role == "CL":
                p.role = "RP"
        new.role = "CL"

    def key_exempt(self, b: Batter) -> bool:
        """이 감독이 타격만 보고 센터라인 주전을 맡길 만한 선수인지."""
        return b.value / 3 >= self.style.bat_exempt

    def lineup_value(self, b: Batter, pos: str) -> float:
        """pos 자리의 주전을 고를 때 감독이 보는 기량 (능력치 합계 단위).
        센터라인은 수비력 기준 50·비중 1, 그 밖의 자리는 SIDE_FIELDING의 기준·비중으로 깎고 더한다. 지명타자는 타격만."""
        if pos in KEY_POSITIONS:
            base, weight = KEY_FIELDING, 1.0
        elif pos in SIDE_FIELDING:
            base, weight = SIDE_FIELDING[pos]
        else:
            return b.value
        st = self.style
        v = b.value + 3 * weight * st.plus_weight * max(0, b.fielding - base)
        if not self.key_exempt(b):
            v -= 3 * weight * st.short_weight * max(0, base - b.fielding)
        return v

    def reorder_batters(self) -> None:
        """자리마다 그 포지션이 주 포지션인 선수 중 기량이 가장 좋은 선수를 주전으로 세운다.
        수비력이 기준에 못 미치는 만큼 기량을 낮춰 본다 (lineup_value: 센터라인은 크게, 그 밖의 자리는 비중만큼).

        맞는 선수가 없는 자리와 지명타자 자리는 같은 포지션 그룹의 남은 선수 중 가장 좋은 선수가 맡는다.
        """
        if self._plan_fits():
            return
        players = self.starters + self.bench
        starters: list[Batter | None] = [None] * len(self.starters)
        for group in ("C", "IF", "OF"):
            slots = [i for i in range(len(starters)) if self.slot_group(i) == group]
            left = sorted((b for b in players if b.group == group), key=lambda b: -b.value)
            for i in slots:
                pos = self.slot_positions[i]
                fits = [b for b in left if b.position == pos != "DH"]
                fit = max(fits, key=lambda b: self.judged_value(b, pos)) if fits else None  # 같으면 기량 순
                if fit:
                    starters[i] = fit
                    left.remove(fit)
            for i in slots:
                if starters[i] is None:
                    starters[i] = left.pop(0)
        self.bench = [b for b in players if b not in starters]
        self._batting_order(starters)  # type: ignore[arg-type]

    def _batting_order(self, chosen: list[Batter]) -> None:
        """주전 9명(자리별 수비 위치와 함께)을 타순대로 다시 세운다. 감독의 평가 오차가 섞인다."""
        pairs = list(zip(chosen, self.slot_positions))
        seen = self.misjudge  # 능력치 합계 단위의 평가 오차 (judged_value와 같다)
        rules = {
            4: lambda b: 2 * b.power + b.contact + seen(b),
            3: lambda b: b.value + seen(b),
            1: lambda b: b.contact + b.eye + LEADOFF_SPEED * b.speed + seen(b),
            2: lambda b: b.value + seen(b),
            5: lambda b: 2 * b.power + b.contact + seen(b),
        }
        order: dict[int, tuple[Batter, str]] = {}
        for spot, key in rules.items():
            best = max(pairs, key=lambda bp: (key(bp[0]), -bp[0].pid))
            order[spot] = best
            pairs.remove(best)
        pairs.sort(key=lambda bp: (-(bp[0].value + seen(bp[0])), bp[0].pid))
        lineup = [order[i] for i in range(1, 6)] + pairs
        self.starters = [b for b, _ in lineup]
        self.slot_positions = [pos for _, pos in lineup]

    def swap_pitcher(self, down: Pitcher, up: Pitcher) -> None:
        """down을 2군으로 내리고 up을 1군에 올린다. 선발은 선발끼리, 불펜은 불펜끼리."""
        if down in self.rotation:
            self.rotation[self.rotation.index(down)] = up
            self.rotation_order[self.rotation_order.index(down)] = up
        else:
            self.bullpen[self.bullpen.index(down)] = up
            if down.role == "CL":
                down.role = "RP"
        self.farm_pitchers.remove(up)
        self.farm_pitchers.append(down)
        down.tired, down.skip_days, down.spot = 0.0, 0, False
        up.tired = 0.0
        if not any(p.role == "CL" for p in self.bullpen):
            max(self.bullpen, key=lambda p: p.value).role = "CL"  # 마무리가 내려가면 가장 좋은 불펜이 맡는다

    def farm_day(self) -> None:
        """2군 선수들의 하루: 1군보다 부담이 적어 시즌 체력을 빨리 회복한다. 경기 소모는 engine/farm.py."""
        for x in self.farm_batters + self.farm_pitchers:
            x.recover(FARM_DAILY_RECOVERY)
        for p in self.farm_pitchers:
            p.tired = max(0.0, p.tired - p.recovery)  # 2군 경기 등판 피로

    # ---------- 경기 준비 ----------

    def next_batter(self) -> Batter:
        batter = self.lineup[self.order_idx]
        self.order_idx = (self.order_idx + 1) % len(self.lineup)
        return batter

    def travel_to(self, venue: "Team") -> None:
        """오늘 경기 구장으로. 어제와 다른 구장이면 이동일이 된다."""
        here = self.location or self
        self.traveled_today = here is not venue
        if self.traveled_today:
            self.travel_days += 1
        self.location = venue

    def rest_day(self, scale: float = 1.0) -> None:
        """하루가 지나 투수 전원의 피로와 시즌 체력이 회복된다. scale: 이동일이면 덜 회복."""
        for p in self.all_pitchers:
            p.tired = max(0.0, p.tired - p.recovery * scale)
            p.recover(PITCHER_DAILY_RECOVERY * scale)
            if p.skip_days > 0:
                p.skip_days -= 1
                p.recover(SKIP_DAILY_RECOVERY * scale * self.care)

    def off_day(self) -> None:
        """경기 없는 날(월요일·올스타 휴식): 투수는 하루치, 1군 타자는 벤치에서 쉰 만큼 회복하고 연속 출장 피로가 2 줄어든다."""
        self.rest_day()
        for b in self.batters:
            b.fatigue = max(0, b.fatigue - OFF_DAY_FATIGUE)
            b.recover(BATTER_REST_RECOVERY * self.care)

    def start_game(self, rest: bool = True) -> None:
        """새 경기: 하루치 회복, 타순을 1번으로, 다음 선발 투수 등판. rest=False: 더블헤더 둘째 경기(회복 없음)."""
        if rest:
            self.rest_day(TRAVEL_RECOVERY if self.traveled_today else 1.0)
        self.order_idx = 0
        self._set_lineup()
        self.pitcher = self._next_starter()

    def resume_game(self, lineup: list[Batter], bench_today: list[Batter], pitcher: Pitcher, order_idx: int,
                    rest: bool = True) -> None:
        """서스펜디드 경기를 이어서 치른다: 하루치 회복만 하고 라인업·마운드·타순은 멈췄던 그대로 둔다.
        그사이 2군으로 내려간 벤치 선수는 쓰지 않는다. 1군을 떠난 라인업·마운드 선수는 Game._refit이 바꾼다."""
        if rest:
            self.rest_day(TRAVEL_RECOVERY if self.traveled_today else 1.0)
        self.lineup = list(lineup)
        self.bench_today = [b for b in bench_today if b in self.bench]
        self.pitcher = pitcher
        self.order_idx = order_idx

    def _next_starter(self) -> Pitcher:
        """등판 순서대로 준비된 선발을 고른다.

        시즌 체력이 바닥난 선발은 한 턴 거르고 쉰다. 그러면 뒤 순번이 당겨지고,
        준비된 선발이 아무도 없으면 불펜에서 대체 선발이 나선다.
        """
        for p in self.rotation_order:
            if p.skip_days > 0:
                continue
            if p.energy < SKIP_AT:
                p.skip_days = SKIP_DAYS
                self.skips += 1
                continue
            if p.tired / p.max_pitches > 0.1:
                continue
            self.rotation_order.remove(p)
            self.rotation_order.append(p)
            return p
        relievers = [p for p in self.bullpen if p.role != "CL"]
        spot = max([p for p in relievers if p.rested] or relievers, key=lambda p: p.stamina)
        spot.spot = True
        self.spot_starts += 1
        return spot

    def _set_lineup(self) -> None:
        """오늘 라인업: 피로가 쌓인 주전은 같은 포지션 그룹의 벤치 선수와 교대."""
        bench = list(self.bench)
        lineup: list[Batter] = []
        rests = 0
        recovery = BATTER_REST_RECOVERY * (TRAVEL_RECOVERY if self.traveled_today else 1.0)
        drain = BATTER_DRAIN * (TRAVEL_DRAIN if self.traveled_today else 1.0)
        for idx, starter in enumerate(self.starters):
            pos = self.slot_positions[idx]
            sub = None
            rest_at = REST_AT * max(0.4, starter.energy / 100)  # 시즌 체력이 낮으면 더 자주 쉰다
            if starter.fatigue >= rest_at and rests < MAX_RESTS_PER_DAY:
                fits = [b for b in bench if pos == "DH" or b.group == starter.group]
                sub = next((b for b in fits if b.position == pos), fits[0] if fits else None)
            if sub:
                bench.remove(sub)
                self.bench.remove(sub)  # 다음엔 다른 벤치 선수 차례가 되도록 맨 뒤로
                self.bench.append(sub)
                rests += 1
                starter.fatigue = 0
                starter.recover(recovery * self.care)
            player = sub or starter
            catching = pos == "C"
            player.fatigue += 2 if catching else 1
            player.spend(drain * (CATCHER_DRAIN_MULT if catching else 1.0))
            lineup.append(player)
        for b in bench:
            b.fatigue = 0
            b.recover(recovery * self.care)
        self.lineup = lineup
        self.bench_today = bench

    @classmethod
    def from_dict(cls, d: dict) -> "Team":
        farm = d.get("farm", {})
        return cls(
            name=d["name"],
            short=d["short"],
            color=d.get("color", "#888888"),
            manager=d.get("manager", DEFAULT_MANAGER),
            slots=d.get("slots"),
            head=Manager(**d["head"]) if d.get("head") else None,
            policy=dict(d.get("policy", {})),
            record_log=[dict(r) for r in d.get("record_log", [])],
            scout=Scout(**d["scout"]) if d.get("scout") else Scout(),
            city=d.get("city", ""),
            market=d.get("market"),
            difficulty=d.get("difficulty"),
            boost=d.get("boost", 0),
            funds=d.get("funds", 0),
            fans=d.get("fans", 0.0),
            ticket=d.get("ticket", "보통"),
            building=d.get("building", 0),
            ballpark=_park_from(d["park"]) if d.get("park") else None,
            draft_log={k: [dict(r) for r in v] for k, v in d.get("draft_log", {}).items()},
            retired_numbers=[dict(r) for r in d.get("retired_numbers", [])],
            lineup=[Batter(**b) for b in d["lineup"]],  # JSON의 lineup은 주전 9명
            rotation=[Pitcher(**p) for p in d["rotation"]],
            bullpen=[Pitcher(**p) for p in d["bullpen"]],
            bench=[Batter(**b) for b in d.get("bench", [])],
            farm_batters=[Batter(**b) for b in farm.get("batters", [])],
            farm_pitchers=[Pitcher(**p) for p in farm.get("pitchers", [])],
        )


    def to_dict(self) -> dict:
        """지금 명단을 from_dict가 읽는 형태로 (다음 시즌으로 넘기거나 저장할 때)."""
        return {
            "name": self.name, "short": self.short, "color": self.color, "manager": self.manager,
            "slots": list(self.slot_positions),
            "head": asdict(self.head),
            "record_log": [dict(r) for r in self.record_log],
            "scout": asdict(self.scout),
            "draft_log": {k: [dict(r) for r in v] for k, v in self.draft_log.items()},
            **({"city": self.city} if self.city else {}),
            **({"market": self.market} if self.market is not None else {}),
            **({"difficulty": self.difficulty} if self.difficulty else {}),
            **({"boost": self.boost} if self.boost else {}),
            **({"funds": self.funds} if self.funds else {}),
            **({"fans": self.fans} if self.fans else {}),
            **({"ticket": self.ticket} if self.ticket != "보통" else {}),
            **({"building": self.building} if self.building else {}),
            **({"policy": dict(self.policy)} if self.policy else {}),
            **({"retired_numbers": [dict(r) for r in self.retired_numbers]} if self.retired_numbers else {}),
            **({"park": asdict(self.ballpark)} if self.ballpark is not None else {}),
            "rotation": [p.to_dict() for p in self.rotation],
            "lineup": [b.to_dict() for b in self.starters],
            "bullpen": [p.to_dict() for p in self.bullpen],
            "bench": [b.to_dict() for b in self.bench],
            "farm": {"batters": [b.to_dict() for b in self.farm_batters],
                     "pitchers": [p.to_dict() for p in self.farm_pitchers]},
        }


def _park_from(d: dict) -> Ballpark:
    norm = d.get("norm")
    return Ballpark(**{**d, "norm": tuple(norm) if norm else None})


def load_teams(path: str | Path, count: int | None = None) -> list[Team]:
    with open(path, encoding="utf-8") as f:
        pool = json.load(f)
    if count is not None:
        if count > len(pool):
            raise ValueError(f"팀 풀에 {len(pool)}개 팀뿐입니다 (요청 {count}개). tools/make_teams.py에 팀을 추가하세요.")
        pool = pool[:count]
    return [Team.from_dict(t) for t in pool]
