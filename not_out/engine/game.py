"""경기 진행: 이닝·아웃·주자·점수 처리와 문자 중계 생성.

화면과 독립적으로 동작한다. UI는 `play_next()`를 한 번 부를 때마다
타석 하나가 진행되고, 새로 생긴 중계 문장 목록을 받는다.
"""

import random
from dataclasses import dataclass, field

from .at_bat import Outcome, resolve_at_bat
from .player import Batter
from .team import Team

REGULATION_INNINGS = 9
MAX_INNINGS = 12  # 연장 12회까지, 그래도 동점이면 무승부
DROPPED_THIRD_STRIKE_RATE = 0.015  # 삼진 중 낫아웃(스트라이크 낫아웃) 발생 비율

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


@dataclass
class TeamStats:
    runs: int = 0
    hits: int = 0
    at_bats: int = 0
    plate_appearances: int = 0
    strikeouts: int = 0
    walks: int = 0
    home_runs: int = 0
    errors: int = 0  # 낫아웃 출루를 실책성 플레이로 집계
    line: list[int] = field(default_factory=list)  # 이닝별 득점


class Game:
    def __init__(self, away: Team, home: Team, seed: int | None = None):
        self.away = away
        self.home = home
        self.rng = random.Random(seed)
        self.stats = [TeamStats(), TeamStats()]  # 0: 원정, 1: 홈
        self.inning = 1
        self.top = True
        self.outs = 0
        self.bases: list[Batter | None] = [None, None, None]
        self.is_over = False
        self.result_text = ""
        self.log: list[str] = []
        away.reset()
        home.reset()
        self._pending: list[str] = []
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

        batter = self.batting.next_batter()
        pitcher = self.fielding.pitcher
        st = self.stats[self.batting_idx]
        situation = f"[{self.inning_label()} {self.outs}사 {self.base_label()}]"

        outcome = resolve_at_bat(batter, pitcher, self.rng)
        st.plate_appearances += 1
        if outcome.is_at_bat:
            st.at_bats += 1
        if outcome.is_hit:
            st.hits += 1

        runs_before = st.runs
        text = self._apply(outcome, batter, st)
        scored = st.runs - runs_before
        if self._is_walk_off():
            # 결승점이 들어오는 순간 경기 종료: 홈런이 아닌 장타는 끝내기 안타로 기록
            if outcome == Outcome.HOME_RUN:
                text = "끝내기 홈런!"
            elif outcome.is_hit:
                text = "끝내기 안타!"
            else:
                text = f"{text} 끝내기!"
        if scored:
            a, h = self.score
            text += f" {scored}점 득점! ({self.away.short} {a} : {h} {self.home.short})"
        lines.append(f"{situation} {batter.name}: {text}")

        if self._is_walk_off():
            self._finish(walk_off=True)
        elif self.outs >= 3:
            self._end_half()
        lines.extend(self._pending)
        self._pending = []
        self.log.extend(lines)
        return lines

    def play_all(self) -> list[str]:
        while not self.is_over:
            self.play_next()
        return self.log

    # ---------- 타석 결과 처리 ----------

    def _score(self, st: TeamStats, home_run: bool = False) -> None:
        """득점 1점. 끝내기 결승점이 난 뒤에는 홈런이 아니면 더 인정하지 않는다."""
        if self._is_walk_off() and not home_run:
            return
        st.runs += 1
        st.line[-1] += 1

    def _speed_bonus(self, runner: Batter, scale: float) -> float:
        return (runner.speed - 50) / scale

    def _force_advance(self, batter: Batter, st: TeamStats) -> None:
        """볼넷·사구·낫아웃처럼 밀어내기 진루."""
        r1, r2, r3 = self.bases
        if r1:
            if r2:
                if r3:
                    self._score(st)
                self.bases[2] = r2
            self.bases[1] = r1
        self.bases[0] = batter

    def _apply(self, outcome: Outcome, batter: Batter, st: TeamStats) -> str:
        rng = self.rng
        r1, r2, r3 = self.bases
        comment = rng.choice(COMMENT[outcome])

        if outcome == Outcome.STRIKEOUT:
            st.strikeouts += 1
            can_run = self.bases[0] is None or self.outs == 2
            if can_run and rng.random() < DROPPED_THIRD_STRIKE_RATE:
                st.errors += 1
                self._force_advance(batter, st)
                return "삼진! 그런데 포수가 공을 놓쳤습니다 — 낫아웃, 1루 세이프!"
            self.outs += 1
            return comment

        if outcome in (Outcome.WALK, Outcome.HIT_BY_PITCH):
            st.walks += 1
            self._force_advance(batter, st)
            return comment

        if outcome == Outcome.HOME_RUN:
            st.home_runs += 1
            for r in (r1, r2, r3, batter):
                if r:
                    self._score(st, home_run=True)
            self.bases = [None, None, None]
            return comment

        if outcome == Outcome.TRIPLE:
            for r in (r1, r2, r3):
                if r:
                    self._score(st)
            self.bases = [None, None, batter]
            return comment

        if outcome == Outcome.DOUBLE:
            new: list[Batter | None] = [None, batter, None]
            for r in (r2, r3):
                if r:
                    self._score(st)
            if r1:
                if rng.random() < 0.35 + self._speed_bonus(r1, 200):
                    self._score(st)
                else:
                    new[2] = r1
            self.bases = new
            return comment

        if outcome == Outcome.SINGLE:
            new = [batter, None, None]
            if r3:
                self._score(st)
            if r2:
                if rng.random() < 0.55 + self._speed_bonus(r2, 200):
                    self._score(st)
                else:
                    new[2] = r2
            if r1:
                if new[2] is None and rng.random() < 0.25 + self._speed_bonus(r1, 300):
                    new[2] = r1
                else:
                    new[1] = r1
            self.bases = new
            return comment

        if outcome == Outcome.GROUND_OUT:
            if r1 and self.outs < 2 and rng.random() < 0.45:
                self.outs += 2
                self.bases[0] = None
                if self.outs < 3:
                    self._advance_unforced(st, r3_score_p=1.0, r2_adv_p=1.0)
                return "병살타! 더블 플레이로 투 아웃."
            self.outs += 1
            if self.outs < 3:
                self._advance_on_ground_out(st)
            return comment

        if outcome == Outcome.FLY_OUT:
            self.outs += 1
            if self.outs < 3 and r3 and rng.random() < 0.55 + self._speed_bonus(r3, 200):
                self._score(st)
                self.bases[2] = None
                comment += " 3루 주자 태그업, 희생플라이!"
            if self.outs < 3 and self.bases[1] and not self.bases[2] and rng.random() < 0.25:
                self.bases[2], self.bases[1] = self.bases[1], None
            return comment

        raise ValueError(outcome)

    def _advance_unforced(self, st: TeamStats, r3_score_p: float, r2_adv_p: float) -> None:
        _, r2, r3 = self.bases
        if r3 and self.rng.random() < r3_score_p:
            self._score(st)
            self.bases[2] = None
        if r2 and not self.bases[2] and self.rng.random() < r2_adv_p:
            self.bases[2], self.bases[1] = r2, None

    def _advance_on_ground_out(self, st: TeamStats) -> None:
        """타자 아웃 후 주자 진루. 밀려나는 주자는 반드시 진루."""
        r1, r2, r3 = self.bases
        new: list[Batter | None] = [None, None, None]
        if r3:
            if (r1 and r2) or self.rng.random() < 0.5:
                self._score(st)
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
        self.bases = [None, None, None]
        self.stats[self.batting_idx].line.append(0)
        a, h = self.score
        self._pending.append(
            f"── {self.inning_label()} {self.batting.name} 공격 "
            f"({self.away.short} {a} : {h} {self.home.short}) ──"
        )

    def _is_walk_off(self) -> bool:
        a, h = self.score
        return not self.top and self.inning >= REGULATION_INNINGS and h > a

    def _end_half(self) -> None:
        a, h = self.score
        if self.top:
            if self.inning >= REGULATION_INNINGS and h > a:
                self._finish()
                return
            self.top = False
        else:
            if self.inning >= REGULATION_INNINGS and a != h:
                self._finish()
                return
            if self.inning >= MAX_INNINGS:
                self._finish()
                return
            self.top = True
            self.inning += 1
        self._start_half()

    def _finish(self, walk_off: bool = False) -> None:
        self.is_over = True
        a, h = self.score
        if a > h:
            self.result_text = f"{self.away.name} 승리 {a}:{h}"
        elif h > a:
            self.result_text = f"{self.home.name} {'끝내기 ' if walk_off else ''}승리 {h}:{a}"
        else:
            self.result_text = f"무승부 {a}:{h}"
        self._pending.append(f"■ 경기 종료 — {self.result_text}")

    # ---------- 출력 도우미 ----------

    def line_score(self) -> str:
        n = max(len(self.stats[0].line), len(self.stats[1].line), REGULATION_INNINGS)
        head = _pad("팀", 5) + " ".join(f"{i + 1:>2}" for i in range(n)) + " |  R  H  E"
        rows = [head]
        for team, st in ((self.away, self.stats[0]), (self.home, self.stats[1])):
            cells = []
            for i in range(n):
                if i < len(st.line):
                    cells.append(f"{st.line[i]:>2}")
                else:
                    cells.append(" X" if team is self.home and self.is_over and i < n else "  ")
            rows.append(
                _pad(team.short, 5) + " ".join(cells) + f" | {st.runs:>2} {st.hits:>2} {st.errors:>2}"
            )
        return "\n".join(rows)


def _pad(text: str, width: int) -> str:
    """한글(2칸)을 고려한 왼쪽 정렬."""
    w = sum(2 if ord(c) > 0x1100 else 1 for c in text)
    return text + " " * max(0, width - w)
