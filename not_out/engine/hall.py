"""등번호, 리그 경력, 명예의 전당, 영구결번.

- 등번호: 구단 안에서 겹치지 않는다. 시즌을 시작할 때 매긴다 (`assign_numbers`). 이미 번호가 있고 그 구단에서
  비어 있으면 그대로 쓰고 (연차가 많은 선수부터), 아니면 선수와 구단 이름으로 정한 따로 쓰는 난수로 빈 번호를
  고른다. 영구결번은 다시 주지 않는다. 경기 결과에는 아무 영향이 없다.
- 리그 경력(`career`): 시즌이 끝날 때마다 1군 WAR, MVP·골든글러브 수, 구단별 1군 시즌 수·WAR·등번호를 쌓는다.
  리그에서 쌓은 것만 센다 (처음 팀 데이터의 고참은 리그 전 경력이 없다).
- 명예의 전당: 선수가 은퇴하거나(또는 FA 시장에서 데려가는 구단이 없어 리그를 떠나면) 그해에 바로 따진다.
  점수 = 리그 WAR + MVP × HOF_MVP + 골든글러브 × HOF_GLOVE가 HOF_SCORE 이상이면 헌액한다.
- 영구결번: 은퇴한(리그를 떠난) 선수가 한 구단에서 RETIRE_YEARS시즌 넘게 1군으로 뛰며 그 구단 WAR이
  RETIRE_WAR 이상이거나, 명예의 전당에 들어가면서 그 구단에서 HOF_RETIRE_YEARS시즌 이상 뛰었으면, 그 구단이
  그 선수가 마지막으로 단 번호를 영구결번한다.
"""

import random
from typing import TYPE_CHECKING

from .player import Batter, Pitcher

if TYPE_CHECKING:
    from .team import Team

HOF_SCORE = 40.0
HOF_MVP = 4.0
HOF_GLOVE = 1.0
RETIRE_YEARS = 8
RETIRE_WAR = 25.0
HOF_RETIRE_YEARS = 5
# 등번호를 새로 고를 때의 범위와 비중: 투수는 11~69, 타자는 1~10·20~59를 많이 단다
PITCHER_RANGES = [(range(11, 70), 6), (range(1, 11), 1), (range(70, 100), 1)]
BATTER_RANGES = [(range(1, 11), 3), (range(20, 60), 4), (range(11, 20), 1), (range(60, 100), 1)]


def assign_numbers(team: "Team") -> None:
    """구단 소속 선수에게 겹치지 않는 등번호를 매긴다 (경기 난수와 상관없음)."""
    taken = {r["number"] for r in team.retired_numbers}
    players = sorted(team.org_batters + team.org_pitchers, key=lambda x: (-x.pro_years, x.pid))
    later = []
    for x in players:
        if x.number and x.number not in taken:
            taken.add(x.number)
        else:
            later.append(x)
    for x in later:
        rng = random.Random(f"number-{team.short}-{x.pid}-{x.name}")
        ranges = PITCHER_RANGES if isinstance(x, Pitcher) else BATTER_RANGES
        free = [[n for n in r if n not in taken] for r, _ in ranges]
        weights = [w if f else 0 for f, (_, w) in zip(free, ranges)]
        if not any(weights):
            x.number = 0
            continue
        pick = rng.choices(free, weights=weights, k=1)[0]
        x.number = rng.choice(pick)
        taken.add(x.number)


def add_season(x: Batter | Pitcher, team: "Team", war: float, mvp: bool, glove: bool) -> None:
    """1군에서 뛴 한 시즌을 경력에 더한다."""
    c = x.career
    c["war"] = round(c.get("war", 0.0) + war, 2)
    if mvp:
        c["mvp"] = c.get("mvp", 0) + 1
    if glove:
        c["gg"] = c.get("gg", 0) + 1
    years, total, _ = c.setdefault("teams", {}).get(team.short, [0, 0.0, 0])
    c["teams"][team.short] = [years + 1, round(total + war, 2), x.number]


def hof_score(x: Batter | Pitcher) -> float:
    c = x.career
    return round(c.get("war", 0.0) + HOF_MVP * c.get("mvp", 0) + HOF_GLOVE * c.get("gg", 0), 1)


def main_team(x: Batter | Pitcher) -> str:
    """1군 시즌이 가장 많은 구단 (같으면 WAR이 큰 구단)."""
    teams = x.career.get("teams", {})
    return max(teams, key=lambda s: (teams[s][0], teams[s][1]), default="")


def farewell(x: Batter | Pitcher, year: int, teams: list["Team"]) -> tuple[dict | None, list[tuple["Team", int]]]:
    """리그를 떠나는 선수: 명예의 전당 헌액(없으면 None)과 영구결번 [(구단, 번호)]."""
    hall = None
    if hof_score(x) >= HOF_SCORE:
        c = x.career
        hall = {"pid": x.pid, "name": x.name, "year": year, "team": main_team(x), "score": hof_score(x),
                "war": c.get("war", 0.0), "mvp": c.get("mvp", 0), "gg": c.get("gg", 0),
                "seasons": sum(v[0] for v in c.get("teams", {}).values()), "age": x.age,
                "kind": "P" if isinstance(x, Pitcher) else "B",
                "position": x.role if isinstance(x, Pitcher) else x.position}
    retired = []
    by_short = {t.short: t for t in teams}
    for short, (years, war, number) in x.career.get("teams", {}).items():
        team = by_short.get(short)
        if team is None or not number or any(r["number"] == number for r in team.retired_numbers):
            continue
        if (years >= RETIRE_YEARS and war >= RETIRE_WAR) or (hall is not None and years >= HOF_RETIRE_YEARS):
            team.retired_numbers.append({"number": number, "name": x.name, "pid": x.pid, "year": year})
            retired.append((team, number))
    return hall, retired
