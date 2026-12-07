"""감독 평가와 교체.

구단은 시즌이 끝날 때마다 감독을 평가한다. 몇 년째 하위권이거나, 선수단 전력에 비해 성적이 크게 떨어지거나,
계약이 끝났는데 재계약할 만한 성적이 아니면 감독 풀에서 평판이 가장 좋은 사람을 데려온다.
새 감독이 오면 팀의 성향(공격형·균형형·수비형)과 선수 육성 속도가 바뀐다.
"""

import random
from dataclasses import dataclass

from .front_office import AUTO, FIRE, RENEW, FrontOffice, Verdict, overruled
from .newplayer import make_name
from .team import HOOK_STYLES, MANAGER_STYLES, PINCH_STYLES, PLAY_STYLES, Manager, Team

CONTRACT_YEARS = 3  # 감독 계약 기간

# ---- 감독 풀 ----
POOL_SIZE = 8
NEW_MANAGERS_PER_YEAR = 2
REPUTATION_NOISE = 8.0  # 새 감독의 평판 = 육성·운영 능력의 평균 + 이만큼의 오차
FIRED_REPUTATION = 8  # 해임되면 평판이 이만큼 떨어진다
EXPIRED_REPUTATION = 3  # 재계약에 실패했을 때
# 해마다 성적에 따라 평판이 바뀐다: 전력 순위보다 한 계단 잘할 때마다 +1.5, 우승하면 +4
REPUTATION_PER_RANK = 1.5
CHAMPION_REPUTATION = 4

# ---- 육성 ----
DEVELOP_EFFECT = 0.006  # 육성 능력 1당 선수 성장 폭 변화. 80이면 +18%, 20이면 -18%

# ---- 교체 조건 ----
LOG_YEARS = 6  # 팀 성적 기록을 보관하는 햇수
BOTTOM_RANKS = 3  # 하위권: 아래에서 이 순위 안
BOTTOM_YEARS = 3  # 이만큼 연속으로 하위권이면 해임
GAP_YEARS, GAP_MEAN = 2, 3.0  # 최근 2년 평균으로 전력 순위보다 이만큼 낮으면 해임
GAP_ONE_YEAR = 6  # 한 해에 전력 순위보다 이만큼 낮으면 바로 해임
RENEW_GAP = 0.5  # 계약 기간 평균으로 전력 순위보다 이 이상 처지지 않았으면 재계약


@dataclass
class ManagerChange:
    team: Team
    old: Manager
    new: Manager | None  # None이면 재계약
    reason: str

    def text(self) -> str:
        o = self.old
        if self.new is None:
            return f"{self.team.short}: {o.name} 감독 재계약 ({CONTRACT_YEARS}년) — {self.reason}"
        n = self.new
        return (f"{self.team.short}: {o.name}({o.style}, 육성 {o.develop}, 운영 {o.tactics}) 감독 결별 — {self.reason}"
                f" → {n.name}(평판 {n.reputation}, {n.style}, 육성 {n.develop}, 운영 {n.tactics}) {CONTRACT_YEARS}년 계약")


FORTE_GAP = 8  # 육성과 운영 능력이 이만큼 넘게 벌어지면 그쪽이 강점으로 알려진다


def forte(m: Manager) -> str:
    """알려진 강점: "육성" / "운영" / "두루". 능력이 얼마나 높은지는 구단도 모르고(평판으로만 짐작한다),
    둘 중 어느 쪽이 나은 사람인지만 알려져 있다. 새 감독을 고를 때 평판 말고 볼 것."""
    gap = m.develop - m.tactics
    return "육성" if gap > FORTE_GAP else "운영" if gap < -FORTE_GAP else "두루"


FORTE_NOTE = {
    "육성": "육성에 강하다는 평 (젊은 선수가 빨리 큼)",
    "운영": "경기 운영에 강하다는 평 (교체 판단·체력 관리)",
    "두루": "육성과 경기 운영이 비슷하다는 평",
}
STYLE_NOTE = {
    "공격형": "수비가 조금 모자라도 잘 치는 선수를 주전으로",
    "균형형": "타격과 수비를 고루 봄",
    "수비형": "센터라인에 수비 좋은 선수를 먼저",
}


def develop_factor(team: Team) -> float:
    """이 팀 감독 아래에서 선수 성장 폭에 곱해지는 값."""
    return 1 + (team.head.develop - 50) * DEVELOP_EFFECT


def new_manager(rng: random.Random, used: set[str]) -> Manager:
    develop = max(20, min(90, round(rng.gauss(50, 14))))
    tactics = max(20, min(90, round(rng.gauss(50, 14))))
    # 평판은 실제 능력(육성과 운영의 평균)을 어느 정도만 반영한다
    reputation = max(15, min(95, round((develop + tactics) / 2 + rng.gauss(0, REPUTATION_NOISE))))
    return Manager(make_name(rng, used), rng.choice(list(MANAGER_STYLES)), develop, reputation=reputation,
                   tactics=tactics, hook=rng.choice(HOOK_STYLES), pinch=rng.choice(PINCH_STYLES),
                   play=rng.choice(PLAY_STYLES))


def fill_pool(pool: list[Manager], rng: random.Random, used: set[str], fresh: int = 0) -> None:
    for _ in range(fresh):
        pool.append(new_manager(rng, used))
    while len(pool) < POOL_SIZE:
        pool.append(new_manager(rng, used))
    del pool[:max(0, len(pool) - POOL_SIZE)]


def log_season(team: Team, year: int, rank: int, expect: int, wins: int) -> None:
    """그해 순위와 시즌 전 전력 순위를 남긴다."""
    team.record_log.append({"year": year, "rank": rank, "expect": expect, "wins": wins})
    del team.record_log[:max(0, len(team.record_log) - LOG_YEARS)]


def judge(team: Team, year: int, n_teams: int) -> tuple[str, str]:
    """(판정, 사유). 판정은 "유임" / "재계약" / "해임" / "만료"."""
    head = team.head
    mine = [r for r in team.record_log if r["year"] >= max(1, head.hired)]
    if not mine:
        return "유임", ""
    last = mine[-1]
    gaps = [r["rank"] - r["expect"] for r in mine]  # 양수면 전력보다 못한 성적
    expired = year >= head.contract_end
    if last["rank"] == 1:
        return ("재계약", "우승") if expired else ("유임", "")
    bottom = n_teams - BOTTOM_RANKS + 1
    if len(mine) >= BOTTOM_YEARS and all(r["rank"] >= bottom for r in mine[-BOTTOM_YEARS:]):
        return "해임", f"{BOTTOM_YEARS}년 연속 하위권 ({', '.join(str(r['rank']) + '위' for r in mine[-BOTTOM_YEARS:])})"
    if gaps[-1] >= GAP_ONE_YEAR:
        return "해임", f"전력 {last['expect']}위인데 {last['rank']}위"
    if len(mine) >= GAP_YEARS and sum(gaps[-GAP_YEARS:]) / GAP_YEARS >= GAP_MEAN:
        recent = mine[-GAP_YEARS:]
        return "해임", ("전력에 비해 성적 부진 ("
                      + ", ".join(f"전력 {r['expect']}위→{r['rank']}위" for r in recent) + ")")
    if not expired:
        return "유임", ""
    term = mine[-CONTRACT_YEARS:]
    mean_rank = sum(r["rank"] for r in term) / len(term)
    mean_gap = sum(r["rank"] - r["expect"] for r in term) / len(term)
    if mean_rank <= n_teams / 2:
        return "재계약", f"계약 기간 평균 {mean_rank:.1f}위"
    if mean_gap <= RENEW_GAP:
        return "재계약", f"전력만큼의 성적 (평균 {mean_rank:.1f}위)"
    return "만료", f"계약 만료, 재계약 불발 (평균 {mean_rank:.1f}위, 전력보다 {mean_gap:.1f}계단 아래)"


def manage_managers(order: list[Team], pool: list[Manager], rng: random.Random, used: set[str],
                    year: int, offices: dict[str, FrontOffice] | None = None) -> list[ManagerChange]:
    """시즌 뒤 구단마다 감독을 평가한다. order: 그해 순위가 낮은 팀부터 (먼저 새 감독을 고른다).
    offices: 구단 약칭별 결정 주체. 없는 구단은 자동으로 정한다."""
    offices = offices or {}
    fill_pool(pool, rng, used)
    n = len(order)
    changes: list[ManagerChange] = []
    released: list[Manager] = []
    for team in order:
        head = team.head
        last = team.record_log[-1]
        bonus = (last["expect"] - last["rank"]) * REPUTATION_PER_RANK + (CHAMPION_REPUTATION if last["rank"] == 1 else 0)
        head.reputation = max(15, min(95, round(head.reputation + bonus)))
        office = offices.get(team.short, AUTO)
        judged = Verdict(*judge(team, year, n), expired=year >= head.contract_end)
        decided = overruled(judged, office.decide_manager(team, judged))
        verdict, reason = decided.verdict, decided.reason
        if verdict == RENEW:
            head.contract_end = year + CONTRACT_YEARS
            changes.append(ManagerChange(team, head, None, reason))
        if not decided.leaves or not pool:
            continue
        new = office.choose_manager(team, list(pool))
        pool.remove(new)
        new.hired, new.contract_end = year + 1, year + CONTRACT_YEARS
        team.head = new
        team.manager = new.style
        head.reputation = max(15, head.reputation - (FIRED_REPUTATION if verdict == FIRE else EXPIRED_REPUTATION))
        mine = [r["rank"] for r in team.record_log if r["year"] >= max(1, head.hired)]
        head.career.append({"team": team.short, "from": max(1, head.hired), "to": year, "end": verdict,
                            "rank": round(sum(mine) / len(mine), 1) if mine else None})
        released.append(head)  # 같은 오프시즌에 바로 다른 구단으로 가지는 않는다
        changes.append(ManagerChange(team, head, new, reason))
    pool.extend(released)
    fill_pool(pool, rng, used, NEW_MANAGERS_PER_YEAR)
    return changes
