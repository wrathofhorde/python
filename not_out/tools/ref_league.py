"""고도(Godot) 이식용 기준 출력: 여러 해 리그(시즌 → 오프시즌 되풀이)를 여러 조건으로 돌린 결과.

저장 파일을 쓰지 않는다 (`League.new(...)` 메모리 리그). 해마다 연혁 줄, 오프시즌 글, 시즌 리포트, 구단 선수단(to_dict)을 적고,
끝에 연혁·재정·드래프트 추적·스카우트·감독 글을 적는다. 화면 경로(begin_year → start_offseason → end_offseason)와
구단 분석 보고서(`engine/report.py`), 플레이어 프런트(결정을 바꿔 끼운 FrontOffice)도 본다.

    uv run tools/ref_league.py --out /path/to/league.json.gz   # .gz면 눌러서 쓴다
"""

import argparse
import gzip
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.awards import war_table  # noqa: E402
from engine.club import fa_preview, preview_view  # noqa: E402
from engine.front_office import EXPIRE, FIRE, KEEP, RENEW, FrontOffice, Verdict  # noqa: E402
from engine.league import League  # noqa: E402
from engine.report import fa_outlook, format_report, team_report  # noqa: E402
from engine.world import Setup  # noqa: E402

DATA = ROOT / "data" / "teams.json"

SCENARIOS = [
    {"name": "기본 리그 10팀 144경기", "years": 10, "games": 144, "seed": 5},
    {"name": "새 게임 쉬움 (서울, 목록 이름)", "years": 10, "games": 144, "seed": 11,
     "setup": ["쉬움", "서울", "타이탄즈", None]},
    {"name": "새 게임 어려움 (제주, 직접 쓴 이름·컬러)", "years": 10, "games": 144, "seed": 12,
     "setup": ["어려움", "제주", "돌하르방", "#123456"]},
    {"name": "새 게임 보통 + 화면 경로·구단 분석", "years": 6, "games": 144, "seed": 13,
     "setup": ["보통", "대전", "호크스", None], "screen": True},
    {"name": "플레이어 프런트 (결정을 바꿔 끼움)", "years": 8, "games": 144, "seed": 14,
     "setup": ["보통", "부산", "썬더스", None], "office": True},
    {"name": "8팀 60경기, 2군 30경기", "years": 8, "games": 60, "farm": 30, "teams": 8, "seed": 15},
    {"name": "기본 리그에서 한 구단을 맡음", "years": 6, "games": 144, "seed": 16, "office": True, "my": "웨일즈"},
]


class ScriptOffice(FrontOffice):
    """자동 판단과 다른 길을 일부러 고르는 프런트 (난수를 쓰지 않는다)."""

    def decide_manager(self, team, verdict):
        if len(team.record_log) % 3 == 0 and not verdict.leaves:
            return Verdict(EXPIRE if verdict.expired else FIRE, verdict.reason, verdict.expired)
        return verdict

    def choose_manager(self, team, pool):
        return min(pool, key=lambda m: m.reputation)

    def decide_scout(self, team, verdict):
        if verdict.leaves:
            return Verdict(RENEW if verdict.expired else KEEP, "믿고 간다", verdict.expired)
        return verdict

    def choose_scout(self, team, pool):
        return pool[-1]

    def choose_pick(self, turn, candidates):
        return max(candidates, key=lambda c: c.seen_potential)

    def trim_payroll(self, team, view):
        return view.candidates()[:1]

    def choose_ticket(self, team, view):
        return "인상" if len(team.record_log) % 2 else "할인"

    def decide_expansion(self, team, view):
        return True

    def offer_fa(self, team, look, market):
        return "높음" if look.fa.player.age <= 31 else None

    def keep_foreign(self, team, player, advice):
        return not advice

    def choose_foreign(self, team, kind, candidates, advice):
        return candidates[-1]

    def propose_trades(self, team, desk):
        self.said = []
        for b in desk.teams:
            if b is team:
                continue
            for y in desk.shop(b)[:3]:
                res = desk.suggest(team, b, y)
                if res is None:
                    continue
                done, text = desk.propose(res[0])
                self.said.append(text)
                if done:
                    return

    def answer_trade(self, team, offer, desk):
        return True


def reports(league: League, teams, views, war, before: bool) -> list[str]:
    return [format_report(team_report(t, teams, views[t] if views else None, war, before=before)) for t in teams]


def run(sc: dict) -> dict:
    setup = Setup(*sc["setup"]) if sc.get("setup") else None
    league = League.new(DATA, sc.get("teams"), seed=sc["seed"], setup=setup)
    office = None
    if sc.get("office"):
        office = ScriptOffice()
        league.offices[sc.get("my") or league.player["team"]] = office
    out: dict = {"setup": sc, "format_setup": league.format_setup(), "start": json.loads(json.dumps(league.to_dict(), ensure_ascii=False)), "years": []}
    for _ in range(sc["years"]):
        row: dict = {}
        if sc.get("screen"):
            season = league.begin_year(sc["games"], sc.get("farm", 117))
            season.play_all()
            season.play_postseason()
            teams = season.teams
            me = next(t for t in teams if t.short == league.player["team"])
            views = {t: preview_view(t, season) for t in teams}
            row["before"] = reports(league, teams, views, war_table(season), True)
            row["no_view"] = format_report(team_report(me, teams))
            fas = fa_preview(teams, season)
            row["fa_preview"] = [[f.player.name, f.origin.short, f.salary, f.value, f.paid] for f in fas]
            looks = [fa_outlook(me, f, teams, views) for f in fas]
            row["outlook"] = [[look.text(), look.wins, look.rivals, look.play] for look in looks]
            rep = team_report(me, teams, views[me], war_table(season))
            row["targets"] = [[s.key, rep.bar(s.key), [[t.short, x.name] for t, x in rep.trade_targets(s.key, teams)]]
                              for s in rep.spots]
            row["fit"] = [[rep.fit(f.player), rep.wanted(f.player)] for f in fas]
            state = league.start_offseason(season, keep_report=True)
            row["after"] = reports(league, state.teams, state.views, None, False)
            off = league.end_offseason(state)
        else:
            season, off = league.play_year(sc["games"], sc.get("farm", 117), keep_report=True)
        row["history"] = league.history[-1]
        row["offseason"] = off.format()
        row["report"] = league.last_report
        row["teams"] = league.teams
        row["scouts"], row["managers"] = league.scouts, league.managers
        row["next_pid"], row["pay_level"], row["hall"] = league.next_pid, league.pay_level, len(league.hall)
        if office is not None:
            row["said"] = getattr(office, "said", [])
        out["years"].append(json.loads(json.dumps(row, ensure_ascii=False)))
    out["end"] = json.loads(json.dumps(league.to_dict(), ensure_ascii=False))
    out["texts"] = {"history": league.format_history(), "finances": league.format_finances(),
                    "draft": league.format_draft_review(), "scout": league.format_scout_review(),
                    "manager": league.format_manager_review()}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", type=int, help="이 번호(0부터)의 조건만")
    ap.add_argument("--jobs", type=int, default=4, help="한꺼번에 돌릴 조건 수 (8까지)")
    args = ap.parse_args()
    scs = SCENARIOS if args.only is None else [SCENARIOS[args.only]]
    with ProcessPoolExecutor(max_workers=max(1, min(args.jobs, 8, len(scs)))) as pool:
        data = {"scenarios": list(pool.map(run, scs))}
    text = json.dumps(data, ensure_ascii=False)
    if args.out.endswith(".gz"):
        with gzip.open(args.out, "wt", encoding="utf-8", compresslevel=9) as f:
            f.write(text)
    else:
        Path(args.out).write_text(text, encoding="utf-8")
    print(f"{args.out}: 조건 {len(scs)}개, {len(text):,}자")


if __name__ == "__main__":
    main()
