"""여러 해에 걸친 리그: 시즌 → 오프시즌을 되풀이한다. 저장은 `engine/store.py`(SQLite)가 맡는다."""

import json
import random
from dataclasses import asdict
from pathlib import Path

from .finance import signed
from .fmt import rjust
from .front_office import FrontOffice
from .hall import assign_numbers
from .offseason import (
    OffseasonReport,
    OffseasonState,
    finish_offseason,
    start_offseason,
)
from .records import offseason_records, season_records
from .club import SALARY_CAP
from .salary import money, payroll
from .season import FIRST_SEASON, Season
from .stats import BattingLine, PitchingLine
from .team import Manager, Scout, Team
from .trade import trade_window
from .world import Setup, build_league, format_setup, refresh_parks

SAVE_VERSION = 2  # 2: 선수 번호(pid)


def _players_of(team: dict) -> list[dict]:
    farm = team.get("farm", {})
    return (team["lineup"] + team["rotation"] + team["bullpen"] + team.get("bench", [])
            + farm.get("batters", []) + farm.get("pitchers", []))


class League:
    def __init__(self, teams: list[dict], year: int = 1, seed: int | None = None,
                 history: list[dict] | None = None, scouts: list[dict] | None = None,
                 managers: list[dict] | None = None, player: dict | None = None, next_pid: int = 1,
                 hall: list[dict] | None = None) -> None:
        self.teams = teams  # 팀별 선수단 (Team.to_dict 형태). 시즌마다 여기서 Team을 새로 만든다
        self.year = year  # 다음에 치를 시즌
        self.seed = seed
        self.history = history or []
        self.scouts = scouts or []  # 구단에 속하지 않은 스카우트 풀
        self.managers = managers or []  # 구단에 속하지 않은 감독 풀
        self.hall = hall or []  # 명예의 전당 (헌액한 순서, `engine/hall.py`)
        # 새 게임에서 플레이어가 맡은 구단 {"team": 약칭, "difficulty": 난이도, "city": 도시}. 기본 리그는 None
        self.player = player
        refresh_parks(teams)  # 예전 저장 파일의 구장에 외야 모양·파울 지역을 채운다
        if player:  # 난이도를 구단에 적기 전에 만든 저장이면 여기서 적는다 (난이도별 도움 규칙)
            for t in teams:
                if t.get("short") == player.get("team"):
                    t.setdefault("difficulty", player.get("difficulty"))
        self.pay_level: float | None = None  # 지난 오프시즌이 연봉 총액 상한을 따진 리그 수준 (1년째는 없음)
        self.last_report = ""  # 마지막으로 치른 시즌의 리포트 (keep_report일 때)
        # 구단 약칭별 오프시즌 결정 주체. 여기 없는 구단은 컴퓨터가 자동으로 정한다. 저장하지 않는다
        self.offices: dict[str, FrontOffice] = {}
        # 선수 번호: 한 번 매긴 번호는 은퇴한 뒤에도 다시 쓰지 않는다
        used = [x.get("pid", 0) for t in teams for x in _players_of(t)]
        self.next_pid = max([next_pid, *[n + 1 for n in used]])
        for t in teams:
            for x in _players_of(t):
                if not x.get("pid"):
                    x["pid"] = self._new_pid()
        # 저장할 기록 (`engine/records.py`): 시즌 기록은 오프시즌 전에, 이동 기록은 오프시즌 뒤에 채운다.
        # 저장소가 쓰고 나면 비운다
        self.pending: dict = {}

    def _new_pid(self) -> int:
        self.next_pid += 1
        return self.next_pid - 1

    # ---------- 저장 ----------

    @classmethod
    def new(cls, pool_path: str | Path, count: int | None = None, seed: int | None = None,
            setup: Setup | None = None) -> "League":
        """setup이 없으면 기본 리그(풀 앞에서부터 count개 구단), 있으면 새 게임 구성 (`engine/world.py`)."""
        with open(pool_path, encoding="utf-8") as f:
            pool = json.load(f)
        if setup is None:
            return cls(pool[:count] if count else pool, seed=seed)
        teams = build_league(pool, setup, seed, count or len(pool))
        return cls(teams, seed=seed, player={"team": setup.nickname, "difficulty": setup.difficulty,
                                             "city": setup.city})

    @classmethod
    def from_dict(cls, d: dict) -> "League":
        """저장 형태(to_dict)에서. 모르는 키(GUI 진행 기록 등)는 읽지 않는다."""
        league = cls(d["teams"], d["year"], d.get("seed"), d.get("history"), d.get("scouts"), d.get("managers"),
                     d.get("player"), d.get("next_pid", 1), d.get("hall"))
        league.pay_level = d.get("pay_level")
        return league

    def to_dict(self) -> dict:
        d = {"version": SAVE_VERSION, "year": self.year, "seed": self.seed, "history": self.history,
             "scouts": self.scouts, "managers": self.managers, "teams": self.teams, "next_pid": self.next_pid}
        if self.hall:
            d["hall"] = self.hall
        if self.pay_level:
            d["pay_level"] = self.pay_level
        if self.player:
            d["player"] = self.player
        return d

    # ---------- 진행 ----------

    @property
    def calendar_year(self) -> int:
        """다음에 치를 시즌의 연도 (1년째가 FIRST_SEASON)."""
        return FIRST_SEASON + self.year - 1

    def _rng(self, tag: str) -> random.Random:
        """같은 시드면 해마다 같은 결과가 나오도록, 해와 용도별로 난수를 따로 만든다."""
        return random.Random(None if self.seed is None else f"{self.seed}:{self.year}:{tag}")

    def play_year(self, games: int, farm_games: int | None = None,
                  keep_report: bool = False) -> tuple[Season, OffseasonReport]:
        """한 시즌을 치르고 오프시즌까지 마친다."""
        season = self.begin_year(games, farm_games)
        season.play_all()
        return season, self.finish_year(season, keep_report)

    def begin_year(self, games: int, farm_games: int | None = None) -> Season:
        """이번 해 시즌을 만든다 (아직 한 경기도 치르지 않음). 치른 뒤 finish_year로 마무리한다.
        화면에서 시즌을 나눠 보여 줄 때 쓴다: 정규시즌 → 포스트시즌(한 경기씩) → finish_year."""
        teams = [Team.from_dict(t) for t in self.teams]
        for t in teams:
            assign_numbers(t)  # 새로 온 선수에게 등번호 (경기 결과와 상관없음)
        self._row = self._level(teams)
        # 시즌 전 전력 순위: 1군 타자·투수의 평균 기량. 감독 평가의 기준이 된다
        power = {t: sum(b.overall for b in t.batters) / len(t.batters)
                 + sum(p.overall for p in t.all_pitchers) / len(t.all_pitchers) for t in teams}
        self._expect = {t: i for i, t in enumerate(sorted(teams, key=lambda t: -power[t]), 1)}
        season = Season(teams, games, seed=self._rng("season").randrange(2**31), farm_games=farm_games,
                        year=self.calendar_year)
        if self.pay_level:
            # 리그 수준이 내려가 새 연봉 총액이 상한을 넘은 구단은 오프시즌이 상한을 따진 수준으로 매긴다
            for t in teams:
                pr = season.payrolls[t]
                if pr.total - pr.foreign > SALARY_CAP:
                    old = payroll(t, self.pay_level)
                    if old.total < pr.total:
                        season.payrolls[t] = old
        # 플레이어가 맡은 구단은 컴퓨터 구단끼리의 시즌 중 트레이드에 끼지 않는다
        season.human = set(self.offices) | ({self.player["team"]} if self.player else set())
        return season

    def finish_year(self, season: Season, keep_report: bool = False) -> OffseasonReport:
        """begin_year로 만든 시즌을 마무리한다: 남은 포스트시즌을 치르고 오프시즌을 진행해 다음 해로 넘어간다."""
        return self.end_offseason(self.start_offseason(season, keep_report))

    def start_offseason(self, season: Season, keep_report: bool = False) -> OffseasonState:
        """오프시즌 앞부분 (결산·성장·은퇴·스토브리그·FA 시장까지). 화면은 여기서 트레이드를 받고 end_offseason을 부른다."""
        season.play_postseason()  # 이미 치렀으면 그대로
        # 오프시즌이 선수단을 바꾸기 전에 시즌 리포트를 만들어 둔다
        self.last_report = season.format_report() if keep_report else ""
        self.pending = {"season": season_records(season)}  # 나이·신인 자격이 바뀌기 전에
        for t in season.teams:
            t.clear_plan()  # 플레이어가 시즌 동안 정한 타순·승리조는 시즌과 함께 끝난다
        pool = [Scout(**d) for d in self.scouts]
        bosses = [Manager(**d) for d in self.managers]
        self.pay_level = season.talent_level  # 다음 시즌 연봉이 상한을 넘으면 이 수준으로 다시 매긴다
        return start_offseason(season.teams, season, self._rng("offseason"), self.year, pool, bosses, self._expect,
                               self.offices)

    def end_offseason(self, state: OffseasonState) -> OffseasonReport:
        """트레이드(화면에서 플레이어 몫을 마쳤으면 컴퓨터 구단끼리만)와 오프시즌 뒷부분, 다음 해로 넘기기."""
        trade_window(state)
        report = finish_offseason(state)
        self.hall += report.hall
        for t in state.teams:  # 새로 온 선수(신인)에게 번호를 매긴다
            for x in t.org_batters + t.org_pitchers:
                if not x.pid:
                    x.pid = self._new_pid()
        self.pending["offseason"] = {**offseason_records(report, state.teams, state.season), "year": state.season.year}
        self.scouts = [asdict(sc) for sc in state.scout_pool]
        self.managers = [asdict(m) for m in state.manager_pool]
        row = self._row
        row.update(self._result(state.season, report))
        self.history.append(row)
        self.teams = [t.to_dict() for t in state.teams]
        self.year += 1
        return report

    def _level(self, teams: list[Team]) -> dict:
        """시즌 전 리그 수준: 해가 지나도 오르내리지 않는지 볼 값들."""
        def mean(xs: list[float]) -> float:
            return round(sum(xs) / max(1, len(xs)), 2)

        first_b = [b for t in teams for b in t.batters]
        first_p = [p for t in teams for p in t.all_pitchers]
        org = [x for t in teams for x in t.org_batters + t.org_pitchers]
        return {
            "year": self.year,
            "bat": mean([b.overall for b in first_b]),
            "pit": mean([p.overall for p in first_p]),
            "farm_bat": mean([b.overall for t in teams for b in t.farm_batters]),
            "farm_pit": mean([p.overall for t in teams for p in t.farm_pitchers]),
            "age": mean([x.age for x in first_b + first_p]),
            "org_age": mean([x.age for x in org]),
        }

    @staticmethod
    def _result(season: Season, report: OffseasonReport) -> dict:
        bat, pit = BattingLine(), PitchingLine()
        for line in season.batting.values():
            bat.add(line)
        for line in season.pitching.values():
            pit.add(line)
        team_games = max(1, sum(s.games for s in season.standings.values()))
        top = season.ranked()[0]
        champ = season.play_postseason().champion or top.team
        cs = season.standings[champ]
        return {
            "season": season.year,
            "champion": champ.name, "record": f"{cs.w}-{cs.l}-{cs.t}",
            "first": top.team.name, "first_record": f"{top.w}-{top.l}-{top.t}",
            "rpg": round(sum(s.rs for s in season.standings.values()) / team_games, 2),
            "avg": round(bat.avg, 3), "ops": round(bat.ops, 3), "hr": round(bat.hr / team_games, 2),
            "era": round(pit.era, 2), "errors": round(sum(season.errors.values()) / team_games, 2),
            "retired": len(report.retired), "released": len(report.released), "rookies": len(report.rookies),
            "wins": {s.team.short: s.w for s in season.standings.values()},
            "crowd": season.crowd_total()[1],
            "crowd_avg": round(season.crowd_total()[1] / max(1, season.crowd_total()[0])),
            "crowds": {t.short: round(g.avg) for t, g in season.gates.items()},
            "payroll": round(sum(pr.total for pr in season.payrolls.values()) / len(season.payrolls)),  # 구단 평균 (만원)
            "payrolls": {t.short: pr.total for t, pr in season.payrolls.items()},
            "profits": {t.short: b.profit for t, b in report.books.items()},  # 구단별 수지 (만원)
            "funds": {t.short: t.funds for t in season.teams},  # 시즌 뒤 구단 잔고 (FA 계약금·보상금까지 낸 뒤)
            "fa": {"n": len(report.fa_moves), "moved": sum(1 for m in report.fa_moves if m.moved),
                   "unsigned": sum(1 for m in report.fa_moves if m.team is None),
                   "bonus": sum(m.bonus for m in report.fa_moves),
                   "compensation": sum(m.compensation for m in report.fa_moves)},
            "trades": {"n": len(report.trades), "cash": sum(abs(tr.cash) for tr in report.trades),
                       "list": [tr.text() for tr in report.trades]},
            "draft": {t.short: League._draft_row([k for k in report.picks if k.team is t]) for t in report.order},
            "scout_changes": [c.text() for c in report.scout_changes if c.new],
            "scout_renewals": sum(1 for c in report.scout_changes if not c.new),
            "manager_changes": [c.text() for c in report.manager_changes if c.new],
            "manager_renewals": sum(1 for c in report.manager_changes if not c.new),
            "scouts": {t.short: [t.scout.name, t.scout.skill] for t in report.order},
        }

    @staticmethod
    def _draft_row(picks: list) -> dict:
        """한 구단의 그해 지명 요약."""
        n = max(1, len(picks))
        return {
            "n": len(picks),
            "first": picks[0].number if picks else 0,
            "potential": round(sum(k.player.potential for k in picks) / n, 2),
            "error": round(sum(abs(k.seen_potential - k.player.potential) for k in picks) / n, 2),
        }

    def format_setup(self) -> str:
        """새 게임 리그 구성 (기본 리그면 빈 문자열)."""
        return format_setup(self.teams, self.player) if self.player and "difficulty" in self.player else ""

    def format_finances(self) -> str:
        """구단별 해마다의 수지와 지금 잔고 (장부를 넣은 뒤의 해만)."""
        rows = [h for h in self.history if "profits" in h]
        if not rows:
            return ""
        shorts = list(rows[-1]["funds"])
        if self.player:  # 플레이어 구단을 맨 앞에
            shorts.sort(key=lambda s: s != self.player["team"])
        out = ["■ 구단 수지 (해마다)", " 연도 " + "".join(rjust(s, 9) for s in shorts)]
        for h in rows:
            out.append(f" {h['season']:>4} " + "".join(f"{signed(h['profits'].get(s, 0)):>9}" for s in shorts))
        out.append("  잔고 " + "".join(f"{signed(rows[-1]['funds'].get(s, 0)):>9}" for s in shorts))
        return "\n".join(out)

    def format_history(self) -> str:
        out = ["■ 리그 연혁",
               " 연도  한국시리즈 우승  정규 전적  득점  타율   OPS   홈런   ERA  실책 | 1군타자 1군투수 2군타자 2군투수 1군나이 | 은퇴 방출 신인 | 관중(경기당) | 연봉(구단 평균) | FA 이적/전체 계약금 | 트레이드"]
        from .fmt import ljust
        for h in self.history:
            out.append(
                f" {h.get('season', h['year']):>4}  {ljust(h['champion'], 16)} {h['record']:<9} {h['rpg']:>5.2f}  {h['avg']:.3f} {h['ops']:.3f} "
                f"{h['hr']:>5.2f} {h['era']:>5.2f} {h['errors']:>5.2f} | {h['bat']:>6.1f} {h['pit']:>7.1f} {h['farm_bat']:>7.1f} "
                f"{h['farm_pit']:>7.1f} {h['age']:>7.1f} | {h['retired']:>4} {h['released']:>4} {h['rookies']:>4}"
                + (f" | {h['crowd_avg']:>10,}" if "crowd_avg" in h else " |          -")
                + (f" | {money(h['payroll']):>12}" if "payroll" in h else " |            -")
                + (f" | {h['fa']['moved']:>4}/{h['fa']['n']:<4} {money(h['fa']['bonus']):>7}" if "fa" in h else "")
                + (f" | {h['trades']['n']:>4}" if "trades" in h else ""))
        return "\n".join(out)

    def format_draft_review(self) -> str:
        """지난 드래프트의 지명 선수들이 지금 어디에 있는지."""
        def overall(p: dict) -> float:
            return (p["stuff"] + p["control"]) / 2 if "stuff" in p else (p["contact"] + p["power"] + p["eye"]) / 3

        def kind(p: dict) -> str:
            return p.get("position") or p["role"]

        n = len(self.teams)
        classes: dict[int, list[tuple[dict, str, bool]]] = {}
        for t in self.teams:
            first = t["lineup"] + t["bench"] + t["rotation"] + t["bullpen"]
            for p in first + t["farm"]["batters"] + t["farm"]["pitchers"]:
                if p.get("draft_year"):
                    classes.setdefault(p["draft_year"], []).append((p, t["short"], any(p is q for q in first)))
        if not classes:
            return ""
        out = ["■ 드래프트 추적 (지금 구단에 남아 있는 지명 선수)",
               " 지명연도  남은 선수  1군  1라운드 남은/1군  그해 최고 선수"]
        for year in sorted(classes):
            rows = classes[year]
            r1 = [r for r in rows if r[0]["draft_pick"] <= n]
            best, team, _ = max(rows, key=lambda r: overall(r[0]))
            rnd = (best["draft_pick"] - 1) // n + 1
            out.append(f"   {year:>3}년   {len(rows):>6}명 {sum(r[2] for r in rows):>4}  {len(r1):>6}/{sum(r[2] for r in r1):<3}"
                       f"        {best['name']} ({team} {kind(best)}, {best['age']}세, {rnd}라운드 {best['draft_pick']}순위,"
                       f" 기량 {overall(best):.0f})")
        return "\n".join(out)

    def format_scout_review(self) -> str:
        """구단별 스카우트 성과: 지금까지의 드래프트에서 얼마나 정확히 봤고 어떤 선수를 뽑았는지."""
        rows = [h for h in self.history if h.get("draft")]
        if not rows:
            return ""
        from .fmt import ljust
        out = [f"■ 스카우트 성과 (드래프트 {len(rows)}회)",
               "  " + ljust("팀", 10) + ljust("지금 스카우트", 14) + "실력  평판  전문  부임  평균 지명순서  잠재력 오차  지명 선수 평균 잠재력  평균 승수"]
        table = []
        for t in self.teams:
            sc = t.get("scout") or {"name": "스카우트", "skill": 50, "focus": "균형"}
            mine = [h["draft"][t["short"]] for h in rows if t["short"] in h["draft"]]
            n = max(1, sum(d["n"] for d in mine))
            table.append((
                sc["skill"], t["short"], sc["name"], sc["focus"], sc.get("reputation", 50), sc.get("hired", 0),
                sum(d["first"] for d in mine) / max(1, len(mine)),
                sum(d["error"] * d["n"] for d in mine) / n,
                sum(d["potential"] * d["n"] for d in mine) / n,
                sum(h["wins"][t["short"]] for h in rows) / len(rows),
            ))
        for skill, short, name, focus, rep, hired, first, error, potential, wins in sorted(table, reverse=True):
            since = f"{hired}년" if hired else "처음"
            out.append(f"  {ljust(short, 10)}{ljust(name, 14)}{skill:>4}  {rep:>4}  {ljust(focus, 4)}  {ljust(since, 5)}"
                       f"{first:>10.1f}  {error:>10.2f}  {potential:>18.1f}  {wins:>8.1f}")
        moves = [(h["year"], c) for h in rows for c in h.get("scout_changes", [])]
        if moves:
            out.append(f"  [스카우트 교체 {len(moves)}건, 재계약 {sum(h.get('scout_renewals', 0) for h in rows)}건]"
                       " (오차·잠재력·승수는 구단 기준이라 전임 스카우트의 지명도 포함)")
            out += [f"    {year:>2}년 {c}" for year, c in moves]
        free = sorted(self.scouts, key=lambda d: -d.get("reputation", 50))
        if free:
            out.append("  [스카우트 풀] " + ", ".join(f"{d['name']}(평판 {d['reputation']}, 실력 {d['skill']}, {d['focus']})" for d in free))
        return "\n".join(out)

    def format_manager_review(self) -> str:
        """구단별 감독과 최근 성적, 감독 교체 내역, 감독 풀."""
        rows = [h for h in self.history if "manager_changes" in h]
        if not rows:
            return ""
        from .fmt import ljust
        out = [f"■ 감독 ({len(rows)}시즌)",
               "  " + ljust("팀", 10) + ljust("지금 감독", 10) + ljust("성향", 8) + "육성  운영  " + ljust("선발 교체", 10)
               + ljust("대타", 6) + ljust("작전", 6) + "평판  부임   계약   최근 순위 (전력 순위)"]
        for t in self.teams:
            m = t["head"]
            since = f"{m['hired']}년" if m["hired"] else "처음"
            recent = "  ".join(f"{r['rank']}({r['expect']})" for r in t.get("record_log", [])[-5:])
            out.append(f"  {ljust(t['short'], 10)}{ljust(m['name'], 10)}{ljust(m['style'], 8)}{m['develop']:>4}  {m.get('tactics', 50):>4}"
                       f"  {ljust(m.get('hook', '보통'), 10)}{ljust(m.get('pinch', '보통'), 6)}{ljust(m.get('play', '보통'), 6)}{m['reputation']:>4}"
                       f"  {ljust(since, 6)} {m['contract_end']:>2}년까지  {recent}")
        moves = [(h["year"], c) for h in rows for c in h["manager_changes"]]
        out.append(f"  [감독 교체 {len(moves)}건, 재계약 {sum(h.get('manager_renewals', 0) for h in rows)}건]")
        out += [f"    {year:>2}년 {c}" for year, c in moves]
        free = sorted(self.managers, key=lambda d: -d["reputation"])
        if free:
            out.append("  [감독 풀] " + ", ".join(
                f"{d['name']}(평판 {d['reputation']}, {d['style']}, 육성 {d['develop']}, 운영 {d.get('tactics', 50)})" for d in free))
        return "\n".join(out)
