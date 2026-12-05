"""포스트시즌: KBO 방식 계단식 토너먼트.

정규시즌 5위까지 나간다. 와일드카드 결정전(4위 대 5위) → 준플레이오프(3위) → 플레이오프(2위)
→ 한국시리즈(1위). 아래 순위 팀이 이기면 위 순위 팀을 만나러 올라간다.
"""

import datetime as dt
import random
from collections.abc import Iterator
from dataclasses import dataclass, field

from .game import POSTSEASON_INNINGS, Game
from .player import Batter, Pitcher
from .stats import BattingLine, PitchingLine
from .team import Team

WEEKDAY_KO = "월화수목금토일"


@dataclass(frozen=True)
class Round:
    name: str
    seed: int  # 기다리는 위 순위 팀의 순위 (1부터)
    need: int  # 이기는 데 필요한 승수
    pattern: str  # 위 순위 팀 기준 홈(H)·원정(A) 순서
    low_need: int = 0  # 아래 순위 팀이 이기는 데 필요한 승수 (0이면 need와 같다)
    tie_to_high: bool = False  # 무승부를 위 순위 팀의 승리로 본다 (와일드카드 결정전)


# 위 순위 팀은 1·2차전과 마지막 경기를 홈에서 치른다
ROUNDS = [
    Round("와일드카드 결정전", 4, 1, "HH", low_need=2, tie_to_high=True),  # 4위가 1승(또는 1무)을 안고 시작
    Round("준플레이오프", 3, 3, "HHAAH"),
    Round("플레이오프", 2, 3, "HHAAH"),
    Round("한국시리즈", 1, 4, "HHAAAHH"),
]
EXTRA_GAMES = 3  # 무승부가 나와 승부가 안 나면 이만큼 더 치른다 (위 순위 팀 홈)
LEADER_PA = 10  # 포스트시즌 타율 순위에 드는 최소 타석
LEADER_OUTS = 18  # 방어율 순위에 드는 최소 아웃 (6이닝)


def date_label(d: dt.date) -> str:
    return f"{d.month}월 {d.day}일({WEEKDAY_KO[d.weekday()]})"


@dataclass
class SeriesGame:
    date: dt.date
    away: Team
    home: Team
    away_runs: int
    home_runs: int
    innings: int
    note: str  # 끝내기·연장 같은 표시

    def text(self) -> str:
        tail = f"  ({self.note})" if self.note else ""
        return (f"{date_label(self.date)} {self.away.short} {self.away_runs} : {self.home_runs} {self.home.short}{tail}")


@dataclass
class Series:
    name: str
    high: Team  # 위 순위 팀
    low: Team
    high_rank: int
    low_rank: int
    wins: list[int] = field(default_factory=lambda: [0, 0])  # [위 순위, 아래 순위]
    ties: int = 0
    games: list[SeriesGame] = field(default_factory=list)
    winner: Team | None = None
    batting: dict[Batter, BattingLine] = field(default_factory=dict)  # 이 시리즈 기록
    pitching: dict[Pitcher, PitchingLine] = field(default_factory=dict)
    club: dict = field(default_factory=dict)  # 선수 → 소속 구단
    mvp: Batter | Pitcher | None = None
    next_day: dt.date | None = None  # 지금 치르는(또는 막 치른) 경기 날짜
    boxes: list = field(default_factory=list)  # 경기별 박스스코어 (저장용)

    @property
    def game_no(self) -> int:
        """다음에 치를 경기가 몇 차전인지."""
        return len(self.games) + 1

    def status(self) -> str:
        """시리즈 진행 상황 ("서울 2승 1패" 처럼 위 순위 팀 기준)."""
        tie = f" {self.ties}무" if self.ties else ""
        return f"{self.high.short} {self.wins[0]}승 {self.wins[1]}패{tie}"

    def add(self, g: Game) -> None:
        """한 경기 기록을 시리즈 기록에 더한다."""
        from .records import box_of
        self.boxes.append(box_of(g, self.name, self.next_day, None))
        for b, line in g.batting_lines.items():
            self.batting.setdefault(b, BattingLine()).add(line)
        for p, line in g.pitching_lines.items():
            self.pitching.setdefault(p, PitchingLine()).add(line)
        for team in (g.away, g.home):
            for x in team.org_batters + team.org_pitchers:
                if x in g.batting_lines or x in g.pitching_lines:
                    self.club[x] = team

    def pick_mvp(self) -> None:
        """시리즈 MVP: 이긴 팀 선수 중 시리즈 기록 점수가 가장 높은 선수."""
        pool = [(x, l.mvp_points) for x, l in (*self.batting.items(), *self.pitching.items())
                if self.club.get(x) is self.winner]
        if pool:
            self.mvp = max(pool, key=lambda t: t[1])[0]

    def line_of(self, x: Batter | Pitcher) -> BattingLine | PitchingLine:
        return self.batting[x] if isinstance(x, Batter) else self.pitching[x]

    def score(self) -> str:
        w, l = (self.wins if self.winner is self.high else self.wins[::-1])
        tie = f" {self.ties}무" if self.ties else ""
        return f"{w}승 {l}패{tie}"


@dataclass
class Postseason:
    series: list[Series] = field(default_factory=list)
    champion: Team | None = None
    end: dt.date | None = None

    def format(self) -> str:
        if not self.series:
            return "  포스트시즌 없음 (팀이 모자람)"
        out = []
        for s in self.series:
            result = f"{s.winner.name} 우승" if s is self.series[-1] else f"{s.winner.name} 진출"
            out.append(f"  [{s.name}] {s.high_rank}위 {s.high.name} 대 {s.low_rank}위 {s.low.name} — {result} ({s.score()})")
            out += [f"     {g.text()}" for g in s.games]
            if s.mvp is not None:
                out.append(f"     MVP {s.mvp.name} ({s.club[s.mvp].short}) {s.line_of(s.mvp).mvp_text()}")
        out.append(f"  ★ {self.champion.name} 우승")
        out += self.format_leaders()
        return "\n".join(out)

    def totals(self) -> tuple[dict, dict, dict]:
        """포스트시즌 전체 (타자 기록, 투수 기록, 소속 구단)."""
        bat: dict[Batter, BattingLine] = {}
        pit: dict[Pitcher, PitchingLine] = {}
        club: dict = {}
        for s in self.series:
            for x, l in s.batting.items():
                bat.setdefault(x, BattingLine()).add(l)
            for x, l in s.pitching.items():
                pit.setdefault(x, PitchingLine()).add(l)
            club.update(s.club)
        return bat, pit, club

    def format_leaders(self) -> list[str]:
        """포스트시즌 기록 1~3위."""
        bat, pit, club = self.totals()

        def top(pool, key, text, n=3, reverse=True):
            rows = sorted(pool, key=key, reverse=reverse)[:n]
            return ", ".join(f"{x.name}({club[x].short}) {text(x)}" for x in rows) or "없음"

        hitters = [x for x, l in bat.items() if l.pa >= LEADER_PA]
        arms = [x for x, l in pit.items() if l.outs >= LEADER_OUTS]
        b, p = bat, pit
        return [
            "  [포스트시즌 기록]",
            f"     타율 ({LEADER_PA}타석 이상): " + top(hitters, lambda x: b[x].avg,
                                                  lambda x: f"{b[x].avg:.3f} ({b[x].ab}타수 {b[x].h}안타)"),
            "     홈런: " + top([x for x in bat if bat[x].hr], lambda x: (b[x].hr, b[x].rbi), lambda x: f"{b[x].hr}개"),
            "     타점: " + top([x for x in bat if bat[x].rbi], lambda x: (b[x].rbi, b[x].hr), lambda x: f"{b[x].rbi}점"),
            f"     방어율 ({LEADER_OUTS // 3}이닝 이상): " + top(
                arms, lambda x: p[x].era, lambda x: f"{p[x].era:.2f} ({p[x].innings}이닝)", reverse=False),
            "     승리: " + top([x for x in pit if pit[x].wins], lambda x: (p[x].wins, -p[x].era),
                               lambda x: f"{p[x].wins}승"),
            "     세이브: " + top([x for x in pit if pit[x].saves], lambda x: p[x].saves, lambda x: f"{p[x].saves}개"),
        ]


def _rest(teams: list[Team], days: int) -> None:
    for _ in range(days):
        for t in teams:
            t.rest_day()


def play_postseason(order: list[Team], start: dt.date, rng: random.Random) -> Postseason:
    """order: 최종 순위대로 정렬한 팀. start: 첫 경기 날짜."""
    post = Postseason()
    for g in postseason_games(post, order, start, rng):
        g.play_all()
    return post


def postseason_games(post: Postseason, order: list[Team], start: dt.date, rng: random.Random,
                     record_plays: bool = False) -> Iterator[Game]:
    """포스트시즌 경기를 하나씩 내준다. 받은 쪽이 경기를 끝까지 치르고 다음 경기를 받으면 결과가 post에 쌓인다.
    화면에서 한 경기씩 보여 줄 때 쓴다 (record_plays=True). 지금 치르는 시리즈는 post.series[-1]."""
    n = min(5, len(order))
    if n < 2:
        return
    rounds = [r for r in ROUNDS if r.seed < n]  # 팀이 5개보다 적으면 아래 단계부터 뺀다
    day = start
    climber, climber_rank = order[n - 1], n  # 아래에서 올라오는 팀
    for r in rounds:
        high = order[r.seed - 1]
        s = Series(r.name, high, climber, r.seed, climber_rank)
        post.series.append(s)
        day = yield from _play_series(s, r, day, rng, record_plays)
        if s.winner is high:
            climber, climber_rank = high, r.seed
        day += dt.timedelta(days=2)  # 다음 시리즈 전 하루 쉰다
        _rest(order, 1)
    post.champion = post.series[-1].winner
    post.end = post.series[-1].games[-1].date


def _play_series(s: Series, r: Round, day: dt.date, rng: random.Random,
                 record_plays: bool = False) -> Iterator[Game]:
    low_need = r.low_need or r.need
    last_home = None
    i = 0
    while True:
        at_high = r.pattern[i] == "H" if i < len(r.pattern) else True
        home, away = (s.high, s.low) if at_high else (s.low, s.high)
        if last_home is not None and home is not last_home:
            day += dt.timedelta(days=1)  # 구장이 바뀌면 이동일
            _rest([s.high, s.low], 1)
        last_home = home
        away.travel_to(home)
        home.travel_to(home)
        g = Game(away, home, seed=rng.randrange(2**31), max_innings=POSTSEASON_INNINGS, record_plays=record_plays)
        s.next_day = day
        yield g
        if not g.is_over:
            g.play_all()
        s.add(g)
        a, h = g.score
        note = []
        if g.inning > 9:
            note.append(f"연장 {g.inning}회")
        if "끝내기" in g.result_text:
            note.append("끝내기")
        if a == h:
            note.append("무승부")
        s.games.append(SeriesGame(day, away, home, a, h, g.inning, ", ".join(note)))
        win = g.winner
        if win is None:
            s.ties += 1
        else:
            s.wins[0 if win is s.high else 1] += 1
        if s.wins[0] + (s.ties if r.tie_to_high else 0) >= r.need:
            s.winner = s.high
        elif s.wins[1] >= low_need:
            s.winner = s.low
        elif i + 1 >= len(r.pattern) + EXTRA_GAMES:
            s.winner = s.high  # 끝까지 승부가 안 나면 위 순위 팀
        if s.winner is not None:
            s.pick_mvp()
            return day
        i += 1
        day += dt.timedelta(days=1)
