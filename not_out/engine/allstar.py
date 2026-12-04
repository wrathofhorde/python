"""올스타전: 전반기 성적으로 동군·서군 올스타를 뽑고, 한 경기를 치르고, MVP를 뽑는다.

플레이어는 관여하지 않는다. 선발은 팬 투표(포지션별 베스트 12)와 감독 추천으로 한다.
팬 투표는 성적에 인기(무작위)를 섞은 값으로 흉내 낸다. 경기 기록은 시즌 성적에 넣지 않고,
던진 투수의 피로와 뛴 타자의 시즌 체력 소모만 남는다.
"""

import datetime as dt
import random
from dataclasses import dataclass, field

from .ballpark import DEFAULT_PARK, Ballpark
from .game import EXHIBITION_INNINGS, POSITION_NAMES, Game
from .player import Batter, Pitcher
from .stats import BattingLine, PitchingLine
from .team import BATTER_DRAIN, CATCHER_DRAIN_MULT, Manager, Team

ALL_STAR_AFTER = (7, 14)  # 이 날짜 뒤 첫 토요일이 올스타전. 앞뒤 금~월은 올스타 휴식
SIDES = ("동군", "서군")  # 팀 목록 앞 절반이 동군, 뒤 절반이 서군
SIDE_COLORS = {"동군": "#1E5AA8", "서군": "#C8102E"}
BEST_BATTERS = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH")  # 팬 투표 타자 9자리
BEST_PITCHERS = ("SP", "RP", "CL")  # 팬 투표 투수 3자리: 선발, 중간, 마무리
SQUAD_BATTERS = 14  # 한 팀 타자 (베스트 9 + 감독 추천 5)
SQUAD_PITCHERS = 10  # 한 팀 투수 (베스트 3 + 감독 추천 7). 9이닝을 1이닝씩 던진다
POPULARITY = 0.6  # 팬 투표의 인기 몫: 성적 점수 표준편차의 이만큼 (감독 추천은 성적만 본다)
REGRESS_PA = 120  # 타격 점수: 리그 평균 OPS를 이만큼의 타석만큼 섞어 표본이 적은 선수를 누른다
REGRESS_IP = 20.0  # 투구 점수: 리그 평균 ERA를 이만큼의 이닝만큼 섞는다
ALL_STAR_DRAIN = 0.5  # 올스타전에 뛴 타자의 시즌 체력 소모 (보통 경기의 배율)
SIDE_ORDER = (2, 3, 1, 4, 0, 5, 6, 7, 8)  # 점수 순위 → 타순 (1위가 3번, 2위가 4번, 3위가 2번, ...)


def all_star_date(year: int) -> dt.date:
    """올스타전 날짜: 7월 14일 뒤 첫 토요일."""
    d = dt.date(year, *ALL_STAR_AFTER) + dt.timedelta(days=1)
    while d.weekday() != 5:
        d += dt.timedelta(days=1)
    return d


def all_star_break(year: int) -> tuple[dt.date, dt.date]:
    """올스타 휴식 첫날(금)과 마지막 날(월)."""
    d = all_star_date(year)
    return d - dt.timedelta(days=1), d + dt.timedelta(days=2)


@dataclass
class Pick:
    player: Batter | Pitcher
    team: Team  # 소속 구단
    side: str
    kind: str  # "베스트" (팬 투표) / "추천" (감독 추천)
    pos: str  # 뽑힌 자리: 타자는 수비 위치, 투수는 SP/RP/CL
    line: str  # 전반기 성적 요약
    score: float  # 성적 점수 (팬 투표에는 인기가 더 섞인다)
    short: str = ""  # 짧은 성적 (화면 한 줄용)


class AllStarSquad(Team):
    """올스타전에 나서는 한 팀. 회복·라인업 교대·선발 로테이션 없이 정해진 명단 그대로 나선다."""

    def start_game(self, rest: bool = True) -> None:
        self.order_idx = 0
        self.lineup = list(self.starters)
        self.bench_today = list(self.bench)
        self.pitcher = self.rotation[0]


@dataclass
class AllStar:
    year: int
    date: dt.date
    picks: list[Pick]
    squads: dict[str, AllStarSquad]
    managers: dict[str, tuple[str, str]]  # 군 → (감독 이름, 구단 약칭)
    home: str  # 홈 팀(말 공격) 군
    seed: int
    game: Game | None = None
    mvp: Pick | None = None
    mvp_line: str = ""
    played: list = field(default_factory=list)  # 경기에 나선 선수
    host: Team | None = None  # 구장을 빌려주는 구단 (해마다 돌아간다)

    @property
    def venue(self) -> Ballpark:
        return self.host.park if self.host else DEFAULT_PARK

    @property
    def away(self) -> str:
        return SIDES[1] if self.home == SIDES[0] else SIDES[0]

    def side_picks(self, side: str) -> list[Pick]:
        return [k for k in self.picks if k.side == side]

    def new_game(self, record_plays: bool = False) -> Game:
        """올스타전 경기를 만든다 (진행은 부르는 쪽에서). 끝나면 finish를 부른다."""
        self.game = Game(self.squads[self.away], self.squads[self.home], seed=self.seed,
                         record_plays=record_plays, max_innings=EXHIBITION_INNINGS, exhibition=True,
                         park=self.venue)
        return self.game

    def play(self) -> Game:
        g = self.new_game()
        g.play_all()
        self.finish()
        return g

    def finish(self) -> None:
        """경기가 끝난 뒤: MVP를 뽑고, 뛴 타자의 시즌 체력을 깎는다 (투수 피로는 경기 엔진이 남긴다)."""
        g = self.game
        assert g is not None and g.is_over
        self.played = list(g.batting_lines)  # 선발로 나왔거나 교체로 들어온 타자
        for b in self.played:
            b.spend(BATTER_DRAIN * ALL_STAR_DRAIN * (CATCHER_DRAIN_MULT if b.position == "C" else 1.0))
        self.mvp, self.mvp_line = _pick_mvp(self, g)

    @property
    def result_text(self) -> str:
        if self.game is None or not self.game.is_over:
            return "아직 치르지 않음"
        a, h = self.game.score
        win = self.game.winner
        tail = f"{win.name} 승리" if win else "무승부"
        return f"{self.away} {a} : {h} {self.home} — {tail}"

    def format(self) -> str:
        """시즌 리포트용."""
        from .fmt import ljust
        out = [f"  {self.date.month}월 {self.date.day}일 {self.venue.name} · {self.result_text}"]
        if self.mvp:
            out.append(f"  MVP: {self.mvp.player.name} ({self.mvp.side}, {self.mvp.team.short}) {self.mvp_line}")
        for side in (self.away, self.home):
            name, club = self.managers[side]
            out.append(f"  [{side} 올스타] 감독 {name} ({club})")
            for kind in ("베스트", "추천"):
                rows = [k for k in self.side_picks(side) if k.kind == kind]
                label = "팬 투표" if kind == "베스트" else "감독 추천"
                out.append(f"    {label}: " + ", ".join(
                    f"{_pos_ko(k.pos)} {k.player.name}({k.team.short})" for k in rows))
        if self.game is not None and self.game.is_over:
            out.append("  " + self.game.line_score().replace("\n", "\n  "))
        return "\n".join(out)


def _pos_ko(pos: str) -> str:
    return {"SP": "선발", "RP": "중간", "CL": "마무리", "DH": "지명"}.get(pos, POSITION_NAMES.get(pos, pos)[:2])


def select(season, date: dt.date, rng: random.Random) -> AllStar:
    """전반기 성적으로 올스타를 뽑고 두 팀을 짠다. season: engine.season.Season."""
    teams = season.teams
    half = (len(teams) + 1) // 2
    side_of = {t: SIDES[0] if i < half else SIDES[1] for i, t in enumerate(teams)}
    bat_lg, pit_lg = BattingLine(), PitchingLine()
    for line in season.batting.values():
        bat_lg.add(line)
    for line in season.pitching.values():
        pit_lg.add(line)
    lg_ops = bat_lg.ops or 0.700
    lg_era = pit_lg.era or 4.2

    def bat_score(b: Batter) -> float:
        l = season.batting[b]
        ops = (l.ops * l.pa + lg_ops * REGRESS_PA) / (l.pa + REGRESS_PA)
        return (ops - lg_ops) * 1000 + 3 * l.hr + 2 * l.sb

    def pit_score(p: Pitcher) -> float:
        l = season.pitching[p]
        ip = l.outs / 3
        era = (l.er * 9 + lg_era * REGRESS_IP) / (ip + REGRESS_IP)
        return ((lg_era - era) * (ip + REGRESS_IP) / 9 + 0.03 * l.k + 0.6 * l.saves + 0.3 * l.holds) * 10

    picks: list[Pick] = []
    for side in SIDES:
        clubs = [t for t in teams if side_of[t] == side]
        batters = [(b, t) for t in clubs for b in t.batters if season.batting[b].pa]
        pitchers = [(p, t) for t in clubs for p in t.all_pitchers if season.pitching[p].outs]
        bs = {b: bat_score(b) for b, _ in batters}
        ps = {p: pit_score(p) for p, _ in pitchers}
        spread = _spread(list(bs.values()) + list(ps.values()))
        vote = {x: s + rng.gauss(0, POPULARITY * spread) for x, s in (bs | ps).items()}
        club = {x: t for x, t in batters + pitchers}
        chosen: list[Pick] = []
        taken: set = set()

        def add(x, kind: str, pos: str) -> None:
            taken.add(x)
            chosen.append(Pick(x, club[x], side, kind, pos, _line(season, x),
                               round(bs.get(x, ps.get(x, 0.0)), 1), _short(season, x)))

        # 팬 투표: 자리마다 득표 1위
        for pos in BEST_BATTERS:
            cands = [b for b, _ in batters if b not in taken and b.position == pos] \
                or [b for b, _ in batters if b not in taken and pos == "DH"]
            if cands:
                add(max(cands, key=vote.__getitem__), "베스트", pos)
        for pos in BEST_PITCHERS:
            cands = [p for p, _ in pitchers if p not in taken and p.role == pos] \
                or [p for p, _ in pitchers if p not in taken and (pos != "SP") != p.is_starter]
            if cands:
                add(max(cands, key=vote.__getitem__), "베스트", pos)
        # 감독 추천: 뽑힌 선수가 없는 구단에서 먼저 한 명, 교체 포수 한 명, 나머지는 성적순
        for t in clubs:
            if any(k.team is t for k in chosen):
                continue
            b = max((b for b, c in batters if c is t and b not in taken), key=bs.__getitem__, default=None)
            p = max((p for p, c in pitchers if c is t and p not in taken), key=ps.__getitem__, default=None)
            br = _rank(bs, b) if b else 1.0
            pr = _rank(ps, p) if p else 1.0
            x = b if br <= pr else p
            if x is not None:
                add(x, "추천", x.position if isinstance(x, Batter) else x.role)
        n_bat = lambda: sum(isinstance(k.player, Batter) for k in chosen)
        n_pit = lambda: len(chosen) - n_bat()
        if not any(k.player.position == "C" for k in chosen if k.kind == "추천" and isinstance(k.player, Batter)):
            c = max((b for b, _ in batters if b not in taken and b.position == "C"), key=bs.__getitem__, default=None)
            if c is not None:
                add(c, "추천", "C")
        for b in sorted((b for b, _ in batters if b not in taken), key=lambda b: -bs[b]):
            if n_bat() >= SQUAD_BATTERS:
                break
            add(b, "추천", b.position)
        for p in sorted((p for p, _ in pitchers if p not in taken), key=lambda p: -ps[p]):
            if n_pit() >= SQUAD_PITCHERS:
                break
            add(p, "추천", p.role)
        picks += chosen

    ranked = [s.team for s in season.ranked()]
    managers: dict[str, tuple[str, str]] = {}
    squads: dict[str, AllStarSquad] = {}
    for side in SIDES:
        boss = next(t for t in ranked if side_of[t] == side)  # 그 군에서 지금 순위가 가장 높은 구단의 감독
        managers[side] = (boss.head.name, boss.short)
        squads[side] = _squad(side, [k for k in picks if k.side == side], boss.head)
    home = SIDES[date.year % 2]
    host = teams[season.year % len(teams)] if teams else None  # 개최 구장: 구단 순서대로 돌아간다
    return AllStar(season.year, date, picks, squads, managers, home, rng.randrange(2**31), host=host)


def _spread(xs: list[float]) -> float:
    if len(xs) < 2:
        return 1.0
    m = sum(xs) / len(xs)
    return max(1.0, (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5)


def _rank(scores: dict, x) -> float:
    """x의 점수가 그 집단에서 위에서 몇 % 자리인지 (0이 1위)."""
    return sum(s > scores[x] for s in scores.values()) / max(1, len(scores))


def _line(season, x: Batter | Pitcher) -> str:
    if isinstance(x, Batter):
        l = season.batting[x]
        return f"타율 {l.avg:.3f} {l.hr}홈런 {l.rbi}타점 OPS {l.ops:.3f}"
    l = season.pitching[x]
    tail = f" {l.saves}세" if l.saves else f" {l.holds}홀" if l.holds else ""
    return f"{l.innings}이닝 ERA {l.era:.2f} {l.wins}승 {l.losses}패{tail} {l.k}삼진"


def _short(season, x: Batter | Pitcher) -> str:
    if isinstance(x, Batter):
        l = season.batting[x]
        return f"{l.avg:.3f} {l.hr}홈런 OPS {l.ops:.3f}".replace("0.", ".")
    l = season.pitching[x]
    tail = f" {l.saves}세" if l.saves else f" {l.holds}홀" if l.holds else f" {l.wins}승"
    return f"ERA {l.era:.2f}{tail} {l.k}K"


def _squad(side: str, picks: list[Pick], head: Manager) -> AllStarSquad:
    best = [k for k in picks if k.kind == "베스트" and isinstance(k.player, Batter)]
    best.sort(key=lambda k: -k.score)
    order: list[Pick | None] = [None] * len(best)
    for rank, k in enumerate(best):
        order[SIDE_ORDER[rank] if rank < len(SIDE_ORDER) and SIDE_ORDER[rank] < len(best) else rank] = k
    lineup = [k for k in order if k is not None]
    bench = [k.player for k in picks if k.kind == "추천" and isinstance(k.player, Batter)]
    pitchers = [k for k in picks if isinstance(k.player, Pitcher)]
    sp = next((k for k in pitchers if k.kind == "베스트" and k.pos == "SP"), pitchers[0])
    rest = [k for k in pitchers if k is not sp]
    # 선발 다음에 추천 선발 → 중간 → 마무리 순서로 1이닝씩
    rest.sort(key=lambda k: (k.player.role == "CL", k.player.role != "SP", -k.score))
    return AllStarSquad(
        name=f"{side} 올스타", short=side, color=SIDE_COLORS[side],
        lineup=[k.player for k in lineup], rotation=[sp.player], bullpen=[k.player for k in rest],
        bench=bench, slots=[k.pos for k in lineup], head=head,
    )


def _pick_mvp(star: AllStar, g: Game) -> tuple[Pick | None, str]:
    """경기 기록 점수가 가장 높은 선수. 이긴 팀이 있으면 그 팀에서 고른다."""
    win = g.winner
    side = win.short if win else None
    best, best_score, best_line = None, float("-inf"), ""
    for k in star.picks:
        if side is not None and k.side != side:
            continue
        x = k.player
        if isinstance(x, Batter) and x in g.batting_lines:
            l = g.batting_lines[x]
            tb = l.h + l.d2 + 2 * l.d3 + 3 * l.hr
            score = tb + l.hr + l.r + l.rbi + 0.5 * (l.bb + l.hbp) + l.sb - 0.5 * l.cs
            text = f"{l.ab}타수 {l.h}안타" + (f" {l.hr}홈런" if l.hr else "") + (f" {l.rbi}타점" if l.rbi else "") \
                + (f" {l.r}득점" if l.r else "")
        elif isinstance(x, Pitcher) and x in g.pitching_lines:
            l = g.pitching_lines[x]
            score = l.outs / 3 + 0.5 * l.k - 2 * l.r
            text = f"{l.innings}이닝 {l.k}삼진 {l.r}실점"
        else:
            continue
        if score > best_score:
            best, best_score, best_line = k, score, text
    return best, best_line
