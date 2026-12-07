"""1군·2군 이동을 판단하는 감독 AI.

매일 경기 전에 팀마다 한 번 불린다. 판단 순서는
0) 다친 선수를 부상자 명단에 (하루 이동 한도와 상관없이)  1) 휴식·부상을 마친 선수의 복귀
2) 시즌 체력이 떨어진 선수의 휴식 말소  3) 부진한 선수의 말소  4) 센터라인(2루수·유격수·중견수) 수비 보강.
말소된 선수는 REENTRY_DAYS일 동안 다시 등록할 수 없다 (KBO 규정). 다친 선수는 다 나을 때까지.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .player import Batter, Pitcher
from .team import KEY_POSITIONS, SKIP_AT, Team

if TYPE_CHECKING:
    from .season import Season

REENTRY_DAYS = 10  # 말소 후 재등록까지 필요한 일수
MAX_MOVES_PER_DAY = 2  # 팀당 하루 이동 한도

# ---- 휴식 말소: 시즌 체력이 이 아래로 떨어지면 2군에서 쉬게 한다 ----
SP_REST_AT = SKIP_AT
RP_REST_AT = 50
BATTER_REST_AT = 58
RETURN_AT = 78  # 휴식 중인 선수는 시즌 체력이 여기까지 회복되면 복귀
CALLUP_MIN_ENERGY = 70  # 2군에서 올릴 선수의 최소 시즌 체력
# 올릴 선수는 기량에 2군 성적을 더해 고른다. 표본이 쌓일수록 성적을 더 믿는다
FARM_OPS_WEIGHT = 60  # 2군 평균보다 OPS가 .100 높으면 기량 합계 +6으로 본다
FARM_ERA_WEIGHT = 2.5  # 2군 평균보다 ERA가 1.00 낮으면 기량 합계 +2.5
FARM_PA_HALF, FARM_OUTS_HALF = 60, 90  # 이만큼 뛰었을 때 성적을 절반만 반영
FARM_BONUS_CAP = 12

# ---- 부진 말소: 1군 등록 이후 성적 기준 ----
SP_SLUMP_STARTS, SP_SLUMP_ERA = 5, 6.5
RP_SLUMP_OUTS, RP_SLUMP_ERA = 36, 7.0
REGULAR_SLUMP_PA, REGULAR_SLUMP_OPS = 120, 0.600
BENCH_SLUMP_PA, BENCH_SLUMP_OPS = 50, 0.520
# 기량이 대체 선수보다 좋을수록 더 오래 기다려 준다 (작은 표본의 부진은 운일 수 있다).
# 능력치 평균이 PATIENCE_STEP만큼 앞설 때마다 필요한 표본이 기본만큼씩 늘어난다
PATIENCE_STEP = 4.0
MAX_PATIENCE = 3.0  # 아무리 좋은 선수라도 기본 표본의 이 배수까지만 기다린다

# ---- 수비 보강: 센터라인 주전의 수비력이 기준에 못 미칠 때 ----
DEFENSE_MARGIN = 3.0  # 2군 선수의 평가(수비 감점 포함, 능력치 합계)가 주전보다 이만큼은 높아야 올린다


@dataclass
class Move:
    day: int  # 0부터 세는 일차
    team: Team
    kind: str  # "부상" / "휴식" / "부진" / "복귀" / "수비"
    down: Batter | Pitcher
    up: Batter | Pitcher
    note: str = ""
    up_note: str = ""  # 올라온 선수의 그때까지 2군 성적

    def text(self) -> str:
        why = f" ({self.note})" if self.note else ""
        if self.kind == "복귀":
            return f"{self.up.name} 복귀 ↔ {self.down.name} 말소"
        farm = f" ({self.up_note})" if self.up_note else ""
        return f"{self.down.name} 말소[{self.kind}{why}] ↔ {self.up.name} 등록{farm}"


def manage(team: Team, day: int, season: "Season", injured_only: bool = False) -> list[Move]:
    """injured_only: 부상자 말소만 한다 (정규시즌이 끝난 뒤 포스트시즌 앞)."""
    moves: list[Move] = []

    def full() -> bool:
        return sum(m.kind != "부상" for m in moves) >= MAX_MOVES_PER_DAY

    def ready(x: Batter | Pitcher) -> bool:
        return not x.resting and day >= x.out_until and x.energy >= CALLUP_MIN_ENERGY

    league: list = []  # 2군 리그 평균 (필요할 때 한 번만 계산)

    def farm_bonus(x: Batter | Pitcher) -> float:
        if not league:
            league.extend(season.farm_league_line())
        if isinstance(x, Pitcher):
            line = season.farm_pitching[x]
            if not line.outs:
                return 0.0
            raw = (league[1].era - line.era) * FARM_ERA_WEIGHT
            trust = line.outs / (line.outs + FARM_OUTS_HALF)
        else:
            line = season.farm_batting[x]
            if not line.pa:
                return 0.0
            raw = (line.ops - league[0].ops) * FARM_OPS_WEIGHT
            trust = line.pa / (line.pa + FARM_PA_HALF)
        return max(-FARM_BONUS_CAP, min(FARM_BONUS_CAP, raw)) * trust

    def farm_note(x: Batter | Pitcher) -> str:
        if isinstance(x, Pitcher):
            line = season.farm_pitching[x]
            return f"2군 {line.innings}이닝 ERA {line.era:.2f}" if line.outs else ""
        line = season.farm_batting[x]
        return f"2군 {line.pa}타석 OPS {line.ops:.3f}" if line.pa else ""

    def best(cands: list):
        return max(cands, key=lambda x: x.value + farm_bonus(x)) if cands else None

    def pitcher_candidate(starter: bool) -> Pitcher | None:
        return best([p for p in team.farm_pitchers if p.is_starter == starter and ready(p)])

    def batter_candidate(down: Batter) -> Batter | None:
        """내려가는 선수와 같은 포지션을 먼저 찾고, 없으면 같은 포지션 그룹에서 고른다."""
        cands = [b for b in team.farm_batters if b.group == down.group and ready(b)]
        same = [b for b in cands if b.position == down.position]
        if same:  # 센터라인이면 수비 감점을 반영해 고른다
            return max(same, key=lambda b: team.lineup_value(b, b.position) + farm_bonus(b))
        return best(cands)

    def execute(down, up, kind: str, note: str = "") -> None:
        if isinstance(down, Pitcher):
            team.swap_pitcher(down, up)
        else:
            team.swap_batter(down, up)
        down.out_until = max(day + REENTRY_DAYS, down.hurt_until if kind == "부상" else 0)
        down.resting = kind in ("휴식", "부상")
        up.resting = False
        season.start_stint(up)
        moves.append(Move(day, team, kind, down, up, note, farm_note(up)))

    def patience(x, up) -> float:
        """대체 선수 대비 기량 우위에 따른 표본 배수."""
        n = 3 if isinstance(x, Batter) else 2
        gap = (x.value - up.value) / n
        return min(MAX_PATIENCE, 1 + max(0.0, gap) / PATIENCE_STEP)

    # 0) 다친 선수는 부상자 명단에 올리고(2군으로 말소) 2군에서 대신 올린다. 준비된 선수가 없으면 다치지 않은 같은 갈래 누구든
    for x in [p for p in team.all_pitchers if p.injury] + [b for b in team.batters if b.injury]:
        if isinstance(x, Pitcher):
            up = pitcher_candidate(x.is_starter) or pitcher_candidate(not x.is_starter) or best(
                [p for p in team.farm_pitchers if not p.injury])
        else:
            # 같은 갈래(포수·내야·외야)에 성한 선수가 없으면 1군 구성을 지키려고 그대로 둔다
            up = batter_candidate(x) or best([b for b in team.farm_batters if b.group == x.group and not b.injury])
        if up is not None:
            execute(x, up, "부상", x.injury)
    if injured_only:
        return moves

    # 1) 휴식·부상을 마친 선수 복귀: 같은 역할에서 기량이 가장 낮은 선수와 교대
    for x in list(team.farm_pitchers) + list(team.farm_batters):
        if full():
            break
        if x.injury and day >= x.hurt_until and x.resting:
            x.injury = ""  # 다 나았다 (체력이 차면 복귀를 노린다)
        if x.injury or not (x.resting and day >= x.out_until and x.energy >= RETURN_AT):
            continue
        if isinstance(x, Pitcher):
            pool = team.rotation if x.is_starter else [p for p in team.bullpen if p.role != "CL"]
        else:
            pool = [b for b in team.batters if b.group == x.group]
        down = min(pool, key=lambda p: p.value)
        if down.value > x.value:
            x.resting = False  # 그사이 자리를 잃었다: 2군에 남아 경쟁
            continue
        execute(down, x, "복귀")

    # 2) 시즌 체력이 떨어진 선수는 2군에서 쉬게 한다
    tired: list[tuple[Batter | Pitcher, float]] = (
        [(p, SP_REST_AT) for p in team.rotation]
        + [(p, RP_REST_AT) for p in team.bullpen]
        + [(b, BATTER_REST_AT) for b in team.batters]
    )
    for x, limit in tired:
        if full():
            break
        if x.energy >= limit:
            continue
        up = pitcher_candidate(x.is_starter) if isinstance(x, Pitcher) else batter_candidate(x)
        if up:
            execute(x, up, "휴식", f"체력 {x.energy:.0f}")

    # 3) 부진한 선수 말소
    for p in list(team.rotation) + list(team.bullpen):
        if full():
            break
        st = season.stint_pit[p]
        if p.is_starter:
            sample, need, bad = st.gs, SP_SLUMP_STARTS, st.era >= SP_SLUMP_ERA
        else:
            sample, need, bad = st.outs, RP_SLUMP_OUTS, st.era >= RP_SLUMP_ERA
        if not (bad and sample >= need):
            continue
        up = pitcher_candidate(p.is_starter)
        if up and sample >= need * patience(p, up):
            execute(p, up, "부진", f"ERA {st.era:.2f}")
    for b in list(team.batters):
        if full():
            break
        st = season.stint_bat[b]
        if b in team.starters:
            need, bad = REGULAR_SLUMP_PA, st.ops < REGULAR_SLUMP_OPS
        else:
            need, bad = BENCH_SLUMP_PA, st.ops < BENCH_SLUMP_OPS
        if not (bad and st.pa >= need):
            continue
        up = batter_candidate(b)
        if up and st.pa >= need * patience(b, up):
            execute(b, up, "부진", f"OPS {st.ops:.3f}")

    # 4) 수비 보강: 센터라인 주전이 수비 감점을 받고 있거나 2군 선수가 수비 가점을 받을 때,
    #    감독의 평가로 2군의 그 포지션 선수가 더 나으면 올린다.
    #    내려가는 선수는 같은 포지션 그룹의 벤치에서 기량이 가장 낮은 선수 (없으면 그 주전)
    for starter, pos in zip(list(team.starters), team.slot_positions):
        if full():
            break
        if pos not in KEY_POSITIONS or starter.position != pos:
            continue
        cands = [b for b in team.farm_batters if b.position == pos and ready(b)]
        if not cands:
            continue
        up = max(cands, key=lambda b: team.lineup_value(b, pos) + farm_bonus(b))
        if team.lineup_value(starter, pos) >= starter.value and team.lineup_value(up, pos) <= up.value:
            continue  # 수비력이 평가에 영향을 주지 않는 비교는 부진·휴식 판단에 맡긴다
        if team.lineup_value(up, pos) + farm_bonus(up) < team.lineup_value(starter, pos) + DEFENSE_MARGIN:
            continue
        bench = [b for b in team.bench if b.group == starter.group]
        down = min(bench, key=lambda b: b.value) if bench else starter
        execute(down, up, "수비", f"{pos} {starter.name} 수비력 {starter.fielding}")
    return moves
