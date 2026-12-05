"""스카우트 평가와 교체.

구단은 스카우트의 실제 실력을 모른다. 그 스카우트가 지명한 선수들이 몇 년 뒤 어떻게 됐는지를 보고 판단하고,
내보낼 때는 스카우트 풀에서 평판이 가장 좋은 사람을 데려온다. 평판은 실력을 어느 정도만 반영한다.
"""

import random
from dataclasses import dataclass

from .front_office import AUTO, EXPIRE, FIRE, KEEP, RENEW, FrontOffice, Verdict, overruled
from .newplayer import make_name
from .team import SCOUT_FOCUSES, Scout, Team

# ---- 스카우트 풀 ----
POOL_SIZE = 8  # 구단에 속하지 않은 스카우트 수
NEW_SCOUTS_PER_YEAR = 2  # 해마다 풀에 새로 들어오는 스카우트 (오래 남은 사람부터 밀려난다)
REPUTATION_NOISE = 8.0  # 평판 = 실력 + 이만큼의 오차
FIRED_REPUTATION = 8  # 해임되면 평판이 이만큼 떨어진다

# ---- 평가: 그 스카우트가 지명한 지 2~4년 된 선수들을 본다 ----
# 구단은 지명 당시 스카우트가 써낸 잠재력과 지금 그 선수의 기량을 비교한다.
# 보고서와 실제의 차이가 리그 평균(같은 해 지명 선수들)에서 얼마나 벗어나는지가 평가 오차다
REVIEW_MIN_AGE, REVIEW_MAX_AGE = 2, 4  # 지명 후 지난 시즌 수
LOG_YEARS = 6  # 지명 기록을 보관하는 햇수
MIN_TENURE = 3  # 부임 후 이만큼의 드래프트는 맡긴다
MIN_CLASSES = 2  # 평가할 드래프트가 이만큼은 쌓여야 한다
TOP_ROUNDS = 2  # 상위 지명으로 보는 라운드
TOP_FAIL_MARGIN = 2.0  # 같은 해 같은 라운드 지명 선수 평균보다 기량이 이만큼 낮으면 실패한 지명
CONTRACT_YEARS = 4  # 스카우트 계약 기간. 지명 선수의 결과가 2~4년 뒤에 보여서 감독(3년)보다 길다
RENEW_ERROR = 1.08  # 계약이 끝날 때 평가 오차가 리그 평균의 이 배수 이하면 재계약
EXPIRED_REPUTATION = 3  # 재계약에 실패했을 때 떨어지는 평판
# ---- 교체 조건 ----
BAD_ERROR = 1.25  # 평가 오차가 리그 평균의 이 배수 이상이면 해임
TOP_FAIL_MIN, TOP_FAIL_RATE = 6, 0.75  # 상위 지명이 이만큼 쌓였고 이 비율 이상 실패하면 해임
POOR_SCORE = -2.5  # 지명 선수들의 기량이 같은 라운드 평균보다 이만큼 낮으면 해임
SLUMP_RANK = 3  # 팀이 하위 이 순위 안이면 기준을 낮춘다
SLUMP_ERROR = 1.12


@dataclass
class ScoutReview:
    classes: int = 0  # 평가한 드래프트 수
    picks: int = 0
    error: float = 1.0  # 평가 오차 ÷ 리그 평균 오차 (1.0이 평균, 클수록 보고서가 빗나감)
    score: float = 0.0  # 지명 선수의 기량 − 같은 해 같은 라운드 지명 선수 평균
    top_picks: int = 0
    top_fails: int = 0


@dataclass
class ScoutChange:
    team: Team
    old: Scout
    new: Scout | None  # None이면 재계약
    reason: str

    def text(self) -> str:
        if self.new is None:
            return f"{self.team.short}: {self.old.name} 스카우트 재계약 ({CONTRACT_YEARS}년) — {self.reason}"
        return (f"{self.team.short}: {self.old.name}(실력 {self.old.skill}, {self.old.focus}) 스카우트 결별 — {self.reason}"
                f" → {self.new.name}(평판 {self.new.reputation}, 실력 {self.new.skill}, {self.new.focus}) {CONTRACT_YEARS}년 계약")


def new_scout(rng: random.Random, used: set[str]) -> Scout:
    skill = max(20, min(90, round(rng.gauss(50, 15))))
    reputation = max(15, min(95, round(skill + rng.gauss(0, REPUTATION_NOISE))))
    return Scout(make_name(rng, used), skill, rng.choice(SCOUT_FOCUSES + ("균형",)), reputation)


def fill_pool(pool: list[Scout], rng: random.Random, used: set[str], fresh: int = 0) -> None:
    """풀에 새 스카우트를 넣고 정원을 맞춘다."""
    for _ in range(fresh):
        pool.append(new_scout(rng, used))
    while len(pool) < POOL_SIZE:
        pool.append(new_scout(rng, used))
    del pool[:max(0, len(pool) - POOL_SIZE)]


def review(team: Team, teams: list[Team], year: int) -> ScoutReview:
    """team의 지금 스카우트가 지명한 선수들을 같은 해 다른 구단의 지명 선수들과 비교한다."""
    out = ScoutReview()
    since = max(1, team.scout.hired)
    mine_dev: list[float] = []
    league_dev: list[float] = []
    scores: list[float] = []
    for cls in range(year - REVIEW_MAX_AGE, year - REVIEW_MIN_AGE + 1):
        key = str(cls)
        if cls < since or key not in team.draft_log:
            continue
        # 그해 모든 구단의 지명 기록: (구단, 라운드, 보고서의 잠재력 − 지금 기량, 지금 기량)
        rows = []
        for t in teams:
            now = {x.draft_pick: x.overall for x in t.org_batters + t.org_pitchers if x.draft_year == cls}
            for rec in t.draft_log.get(key, []):
                level = now.get(rec["pick"], rec["last"])
                if level is not None:
                    rows.append((t, rec["round"], rec["seen"] - level, level))
        if not rows:
            continue
        out.classes += 1
        gap_mean = sum(r[2] for r in rows) / len(rows)
        by_round: dict[int, list[float]] = {}
        for _, rnd, _, level in rows:
            by_round.setdefault(rnd, []).append(level)
        for t, rnd, gap, level in rows:
            dev = abs(gap - gap_mean)
            league_dev.append(dev)
            if t is not team:
                continue
            mine_dev.append(dev)
            diff = level - sum(by_round[rnd]) / len(by_round[rnd])
            scores.append(diff)
            if rnd <= TOP_ROUNDS:
                out.top_picks += 1
                out.top_fails += diff < -TOP_FAIL_MARGIN
    out.picks = len(mine_dev)
    if mine_dev and league_dev:
        out.error = (sum(mine_dev) / len(mine_dev)) / max(0.1, sum(league_dev) / len(league_dev))
        out.score = sum(scores) / len(scores)
    return out


def fire_reason(team: Team, r: ScoutReview, year: int, rank_from_bottom: int) -> str:
    """해임 사유. 빈 문자열이면 유임."""
    tenure = year - max(1, team.scout.hired) + 1
    if tenure < MIN_TENURE or r.classes < MIN_CLASSES:
        return ""
    if r.error >= BAD_ERROR:
        return f"보고서가 크게 빗나감 (평가 오차가 리그 평균의 {r.error:.2f}배, 지명 {r.picks}명)"
    if r.top_picks >= TOP_FAIL_MIN and r.top_fails / r.top_picks >= TOP_FAIL_RATE:
        return f"상위 지명 {r.top_picks}명 중 {r.top_fails}명 실패"
    if r.score <= POOR_SCORE:
        return f"지명 선수들의 기량이 같은 라운드 평균보다 {-r.score:.1f} 낮음"
    if rank_from_bottom <= SLUMP_RANK and r.error >= SLUMP_ERROR:
        return f"팀 성적 부진(하위 {rank_from_bottom}위)에 평가 오차도 리그 평균의 {r.error:.2f}배"
    return ""


def log_pick(team: Team, year: int, pick: int, rnd: int, seen: float) -> None:
    """드래프트 지명 기록: 나중에 스카우트를 평가할 때 쓴다."""
    team.draft_log.setdefault(str(year), []).append({"pick": pick, "round": rnd, "seen": round(seen, 1), "last": None})


def log_departure(team: Team, x) -> None:
    """지명 선수가 구단을 떠날 때의 기량을 남긴다."""
    for rec in team.draft_log.get(str(x.draft_year), []):
        if rec["pick"] == x.draft_pick:
            rec["last"] = round(x.overall, 1)


def trim_log(team: Team, year: int) -> None:
    for key in [k for k in team.draft_log if int(k) <= year - LOG_YEARS]:
        del team.draft_log[key]


def judge(team: Team, r: ScoutReview, year: int, rank_from_bottom: int) -> Verdict:
    """스카우트 평가 결과: 해임 사유가 있으면 해임, 계약이 끝났으면 재계약 또는 만료, 그 밖에는 유임."""
    expired = year >= team.scout.contract_end
    reason = fire_reason(team, r, year, rank_from_bottom)
    if reason:
        return Verdict(FIRE, reason, expired)
    if not expired:
        return Verdict(KEEP, "", expired)
    if r.classes and r.error > RENEW_ERROR:  # 계약 만료: 보고서가 평균 수준이면 재계약
        return Verdict(EXPIRE, f"계약 만료, 재계약 불발 (평가 오차가 리그 평균의 {r.error:.2f}배)", expired)
    note = f"평가 오차가 리그 평균의 {r.error:.2f}배" if r.classes else "평가할 지명 선수가 아직 없음"
    return Verdict(RENEW, note, expired)


def manage_scouts(teams: list[Team], order: list[Team], pool: list[Scout], rng: random.Random,
                  used: set[str], year: int, offices: dict[str, FrontOffice] | None = None) -> list[ScoutChange]:
    """드래프트 전에 구단마다 스카우트를 평가하고, 조건에 걸리면 풀에서 새 스카우트를 데려온다 (자동은 평판 1위).

    order: 그해 순위가 낮은 팀부터. 성적이 나쁜 팀이 먼저 고른다.
    offices: 구단 약칭별 결정 주체. 없는 구단은 자동으로 정한다.
    """
    offices = offices or {}
    fill_pool(pool, rng, used)
    changes: list[ScoutChange] = []
    released: list[Scout] = []
    for i, team in enumerate(order):
        old = team.scout
        office = offices.get(team.short, AUTO)
        judged = judge(team, review(team, teams, year), year, i + 1)
        decided = overruled(judged, office.decide_scout(team, judged))
        if decided.verdict == RENEW:
            old.contract_end = year + CONTRACT_YEARS
            changes.append(ScoutChange(team, old, None, decided.reason))
        if not decided.leaves or not pool:
            continue
        new = office.choose_scout(team, list(pool))
        pool.remove(new)
        new.hired, new.contract_end = year, year + CONTRACT_YEARS
        team.scout = new
        old.reputation = max(15, old.reputation - (FIRED_REPUTATION if decided.verdict == FIRE else EXPIRED_REPUTATION))
        old.career.append({"team": team.short, "from": max(1, old.hired), "to": year, "end": decided.verdict,
                           "note": decided.reason})
        released.append(old)  # 같은 오프시즌에 바로 다른 구단으로 가지는 않는다
        changes.append(ScoutChange(team, old, new, decided.reason))
    pool.extend(released)
    fill_pool(pool, rng, used, NEW_SCOUTS_PER_YEAR)
    return changes
