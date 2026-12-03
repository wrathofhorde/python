"""포스트시즌: KBO 방식 계단식 토너먼트.

정규시즌 5위까지 나간다. 와일드카드 결정전(4위 대 5위) → 준플레이오프(3위) → 플레이오프(2위)
→ 한국시리즈(1위). 아래 순위 팀이 이기면 위 순위 팀을 만나러 올라간다.
"""

import datetime as dt
import random
from dataclasses import dataclass, field

from .game import POSTSEASON_INNINGS, Game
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
        out.append(f"  ★ {self.champion.name} 우승")
        return "\n".join(out)


def _rest(teams: list[Team], days: int) -> None:
    for _ in range(days):
        for t in teams:
            t.rest_day()


def play_postseason(order: list[Team], start: dt.date, rng: random.Random) -> Postseason:
    """order: 최종 순위대로 정렬한 팀. start: 첫 경기 날짜."""
    post = Postseason()
    n = min(5, len(order))
    if n < 2:
        return post
    rounds = [r for r in ROUNDS if r.seed < n]  # 팀이 5개보다 적으면 아래 단계부터 뺀다
    day = start
    climber, climber_rank = order[n - 1], n  # 아래에서 올라오는 팀
    for r in rounds:
        high = order[r.seed - 1]
        s = Series(r.name, high, climber, r.seed, climber_rank)
        day = _play_series(s, r, day, rng)
        post.series.append(s)
        if s.winner is high:
            climber, climber_rank = high, r.seed
        day += dt.timedelta(days=2)  # 다음 시리즈 전 하루 쉰다
        _rest(order, 1)
    post.champion = post.series[-1].winner
    post.end = post.series[-1].games[-1].date
    return post


def _play_series(s: Series, r: Round, day: dt.date, rng: random.Random) -> dt.date:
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
        g = Game(away, home, seed=rng.randrange(2**31), max_innings=POSTSEASON_INNINGS)
        g.play_all()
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
            return day
        i += 1
        day += dt.timedelta(days=1)
