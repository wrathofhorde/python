"""시즌: 일정 생성, 경기 진행, 순위·개인 기록 집계, 리포트 출력."""

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .fmt import ljust, rjust, width
from . import roster
from .farm import build_squad
from .game import Game
from .player import Batter, Pitcher
from .stats import BattingLine, PitchingLine
from .team import KEY_FIELDING, KEY_POSITIONS, MANAGER_STYLES, Team

QUALIFY_PA_PER_GAME = 3.1  # 규정타석: 팀 경기 수 × 3.1
QUALIFY_IP_PER_GAME = 1.0  # 규정이닝: 팀 경기 수 × 1.0
FARM_GAMES_PER_TEAM = 117  # 2군 팀당 경기 수 기본값 (실제 퓨처스리그는 2026년 팀당 121경기)
FARM_QUALIFY_PA_PER_GAME = 2.7  # 퓨처스리그 규정타석: 팀 경기 수 × 2.7
FARM_QUALIFY_IP_PER_GAME = 0.8  # 퓨처스리그 규정이닝: 팀 경기 수 × 0.8
# 우천 취소: 1군 경기마다 이 확률로 비가 와서 취소되고, 정규 일정이 끝난 뒤 예비일에 다시 치른다
RAIN_RATE = 0.025
RAIN_MONSOON = 0.09  # 장마철 (시즌 45~62% 지점)
RAIN_MONSOON_SPAN = (0.45, 0.62)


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
    n = len(teams)
    if n < 2:
        raise ValueError("팀이 2개 이상이어야 합니다.")
    if n % 2 or games_per_team % (n - 1):
        return _daily_schedule(teams, games_per_team)
    per_opponent = games_per_team // (n - 1)
    if per_opponent % 2 == 0:
        # 홈과 원정에서 같은 길이의 시리즈를 한 번씩
        cycles = [length for length in _series_lengths(per_opponent // 2) for _ in (0, 1)]
    else:
        cycles = _series_lengths(per_opponent)
    rounds = _round_robin(teams)
    days: list[list[tuple[Team, Team]]] = []
    for c, length in enumerate(cycles):
        for pairs in rounds:
            series = [(home, away) for away, home in pairs] if c % 2 else list(pairs)
            days.extend(list(series) for _ in range(length))
    return days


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
                 farm_games: int | None = None):
        self.teams = teams
        self.games_per_team = games_per_team
        self.rng = random.Random(seed)
        self.days = make_schedule(teams, games_per_team)
        self.regular_days = len(self.days)  # 정규 일정 일수 (뒤에 붙는 예비일 제외)
        self.rain_rng = random.Random(None if seed is None else f"rain-{seed}")
        self.rainouts: list[tuple[Team, Team]] = []  # 비로 취소돼 아직 다시 치르지 않은 경기
        self.rain_log: dict[int, list[tuple[Team, Team]]] = {}  # 날짜(0부터)별 취소된 경기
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
        self.results: list[GameResult] = []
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
        self.look_lines = [BattingLine(), BattingLine(), BattingLine()]  # 한 경기에서 같은 투수를 몇 번째 만났는지별
        self.start_lines: dict[Pitcher, PitchingLine] = defaultdict(PitchingLine)  # 선발로 나선 경기만
        self.depth_lines: dict[tuple[int, int], BattingLine] = defaultdict(BattingLine)  # 선발의 (구종 수, 대결 횟수)별 피타격

    @property
    def is_over(self) -> bool:
        return self.day_idx >= len(self.days)

    def play_day(self) -> list[Game]:
        """하루치 경기를 모두 진행하고 그 경기들을 돌려준다."""
        games = []
        for t in self.teams:
            t.farm_day()
            self.moves.extend(roster.manage(t, self.day_idx, self))
        self._play_farm_day()
        playing = {t for pair in self.days[self.day_idx] for t in pair}
        for t in self.teams:
            if t not in playing:
                t.rest_day()  # 경기가 없는 팀도 하루치 회복
        rain = self._rain_rate()
        for away, home in self.days[self.day_idx]:
            away.travel_to(home)
            home.travel_to(home)
            if self.rain_rng.random() < rain:
                self.rainouts.append((away, home))
                self.rain_log.setdefault(self.day_idx, []).append((away, home))
                self.events["우천 취소"] += 1
                away.rest_day()
                home.rest_day()
                continue
            g = Game(away, home, seed=self.rng.randrange(2**31))
            g.play_all()
            self._record(g)
            games.append(g)
        self.day_idx += 1
        if self.day_idx == len(self.days) and self.rainouts:
            self._add_makeup_days()
        if self.day_idx == self.regular_days // 2:
            self.energy_mid = {x: x.energy for x in self.player_team}
        return games

    def _rain_rate(self) -> float:
        """오늘 1군 경기가 비로 취소될 확률. 예비일에는 비가 와도 치른다(돔·일정 조정으로 본다)."""
        if self.day_idx >= self.regular_days:
            return 0.0
        at = self.day_idx / self.regular_days
        lo, hi = RAIN_MONSOON_SPAN
        return RAIN_MONSOON if lo <= at < hi else RAIN_RATE

    def _add_makeup_days(self) -> None:
        """취소된 경기를 예비일에 몰아 편성한다. 한 팀은 하루 한 경기."""
        while self.rainouts:
            day, busy = [], set()
            for pair in list(self.rainouts):
                if busy.isdisjoint(pair):
                    day.append(pair)
                    busy.update(pair)
                    self.rainouts.remove(pair)
            self.days.append(day)
            self.events["예비일"] += 1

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

    def play_all(self) -> None:
        while not self.is_over:
            self.play_day()

    def _record(self, g: Game) -> None:
        a, h = g.score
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
        self.errors[g.away] += g.stats[0].errors
        self.errors[g.home] += g.stats[1].errors
        for pos, n in g.errors_by_pos.items():
            self.errors_by_pos[pos] = self.errors_by_pos.get(pos, 0) + n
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
        return sorted((standings or self.standings).values(), key=lambda s: (s.pct, s.w, s.rs - s.ra), reverse=True)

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
        out = [f"{day}일차" + (" (예비일)" if day > self.regular_days else "")]
        for g in games:
            a, h = g.score
            note = []
            if g.inning > 9:
                note.append(f"연장 {g.inning}회")
            if "끝내기" in g.result_text:
                note.append("끝내기")
            if a == h:
                note.append("무승부")
            wp = f"  승 {g.winning_pitcher.name}" if g.winning_pitcher else ""
            tail = f"  ({', '.join(note)})" if note else ""
            out.append(f"  {rjust(g.away.short, w)} {a:>2} : {h:<2} {ljust(g.home.short, w)}{wp}{tail}")
        if day - 1 in self.rain_log:
            out.append("  우천 취소: " + ", ".join(f"{a.short}-{h.short}" for a, h in self.rain_log[day - 1]))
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
        """폭투·견제사·주루사·이중 도루·홈 스틸·시프트·비디오 판독·우천 취소."""
        e = self.events
        tg = max(1, team_games)
        return [
            f"  폭투 / 포일 / 보크 팀당 경기당 {e['폭투'] / tg:.2f} / {e['포일'] / tg:.2f} / {e['보크'] / tg:.3f}",
            f"  견제사 / 주루사    팀당 경기당 {e['견제사'] / tg:.3f} / {e['주루사'] / tg:.2f}",
            f"  이중 도루          {e['이중 도루']}회, 홈 스틸 {e['홈 스틸']}회 (성공 {e['홈 스틸 성공']})",
            f"  대수비 / 히트 앤드 런 팀당 경기당 {e['대수비'] / tg:.2f} / {e['히트 앤드 런'] / tg:.2f}회",
            f"  스퀴즈             {e['스퀴즈']}회 (성공 {e['스퀴즈 성공']})",
            f"  수비 시프트        팀당 경기당 {e['시프트'] / tg:.2f}타석 (안타→아웃 {e['시프트 아웃']}, 땅볼→안타 {e['시프트 안타']})",
            f"  비디오 판독        경기당 {e['판독'] / max(1, n):.2f}회, 번복 {e['번복'] / max(1, e['판독']):.0%}"
            f"  (판독하지 않아 그대로 간 오심 {e['오심']}회)",
            f"  우천 취소          {e['우천 취소']}경기 → 예비일 {e['예비일']}일에 다시 편성",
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
        kinds = {k: sum(1 for m in self.moves if m.kind == k) for k in ("휴식", "부진", "복귀", "수비")}
        w = max(width(t.name) for t in self.teams) + 2
        out = [
            f"  1군·2군 이동 {len(self.moves)}건: 휴식 말소 {kinds['휴식']}, 부진 말소 {kinds['부진']}, 휴식 후 복귀 {kinds['복귀']}, 수비 보강 {kinds['수비']}",
            "  " + ljust("팀", w) + "휴식  부진  복귀  수비  1군에 올라온 2군 선수",
        ]
        for t in self.teams:
            mine = [m for m in self.moves if m.team is t]
            c = {k: sum(1 for m in mine if m.kind == k) for k in kinds}
            called = sum(1 for x in t.org_batters + t.org_pitchers if x in self.farm_origin and self._played(x))
            out.append(f"  {ljust(t.name, w)}{c['휴식']:>4}  {c['부진']:>4}  {c['복귀']:>4}  {c['수비']:>4}  {called:>6}명")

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

    def format_report(self) -> str:
        n = len(self.teams)
        bar = "=" * 64
        return "\n".join([
            bar,
            f" 낫아웃 리그 시즌 결과 — {n}개 팀, 팀당 {self.games_per_team}경기",
            bar,
            "",
            "■ 선수단 구성 (KBO 1군 엔트리 기준)",
            self.format_roster(),
            "",
            "■ 최종 순위",
            self.format_standings(),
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
            "■ 수비 (실책)",
            self.format_fielding(),
            "",
            "■ 선수단 활용",
            self.format_usage(),
            "",
            "■ 구장 이동",
            self.format_travel(),
            "",
            "■ 1군·2군 이동",
            self.format_moves(),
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
