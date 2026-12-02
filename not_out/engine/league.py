"""여러 해에 걸친 리그: 시즌 → 오프시즌을 되풀이하고, 선수단을 파일로 저장한다."""

import json
import random
from pathlib import Path

from .offseason import OffseasonReport, run_offseason
from .season import Season
from .stats import BattingLine, PitchingLine
from .team import Team

SAVE_VERSION = 1


class League:
    def __init__(self, teams: list[dict], year: int = 1, seed: int | None = None,
                 history: list[dict] | None = None) -> None:
        self.teams = teams  # 팀별 선수단 (Team.to_dict 형태). 시즌마다 여기서 Team을 새로 만든다
        self.year = year  # 다음에 치를 시즌
        self.seed = seed
        self.history = history or []
        self.last_report = ""  # 마지막으로 치른 시즌의 리포트 (keep_report일 때)

    # ---------- 저장 ----------

    @classmethod
    def new(cls, pool_path: str | Path, count: int | None = None, seed: int | None = None) -> "League":
        with open(pool_path, encoding="utf-8") as f:
            pool = json.load(f)
        return cls(pool[:count] if count else pool, seed=seed)

    @classmethod
    def load(cls, path: str | Path) -> "League":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d["teams"], d["year"], d.get("seed"), d.get("history"))

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        d = {"version": SAVE_VERSION, "year": self.year, "seed": self.seed, "history": self.history, "teams": self.teams}
        Path(path).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------- 진행 ----------

    def _rng(self, tag: str) -> random.Random:
        """같은 시드면 해마다 같은 결과가 나오도록, 해와 용도별로 난수를 따로 만든다."""
        return random.Random(None if self.seed is None else f"{self.seed}:{self.year}:{tag}")

    def play_year(self, games: int, farm_games: int | None = None,
                  keep_report: bool = False) -> tuple[Season, OffseasonReport]:
        """한 시즌을 치르고 오프시즌까지 마친다."""
        teams = [Team.from_dict(t) for t in self.teams]
        row = self._level(teams)
        season = Season(teams, games, seed=self._rng("season").randrange(2**31), farm_games=farm_games)
        season.play_all()
        # 오프시즌이 선수단을 바꾸기 전에 시즌 리포트를 만들어 둔다
        self.last_report = season.format_report() if keep_report else ""
        report = run_offseason(teams, season, self._rng("offseason"), self.year)
        row.update(self._result(season, report))
        self.history.append(row)
        self.teams = [t.to_dict() for t in teams]
        self.year += 1
        return season, report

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
        return {
            "champion": top.team.name, "record": f"{top.w}-{top.l}-{top.t}",
            "rpg": round(sum(s.rs for s in season.standings.values()) / team_games, 2),
            "avg": round(bat.avg, 3), "ops": round(bat.ops, 3), "hr": round(bat.hr / team_games, 2),
            "era": round(pit.era, 2), "errors": round(sum(season.errors.values()) / team_games, 2),
            "retired": len(report.retired), "released": len(report.released), "rookies": len(report.rookies),
        }

    def format_history(self) -> str:
        out = ["■ 리그 연혁",
               " 연도  우승             전적       득점  타율   OPS   홈런   ERA  실책 | 1군타자 1군투수 2군타자 2군투수 1군나이 | 은퇴 방출 신인"]
        from .fmt import ljust
        for h in self.history:
            out.append(
                f" {h['year']:>3}   {ljust(h['champion'], 16)} {h['record']:<9} {h['rpg']:>5.2f}  {h['avg']:.3f} {h['ops']:.3f} "
                f"{h['hr']:>5.2f} {h['era']:>5.2f} {h['errors']:>5.2f} | {h['bat']:>6.1f} {h['pit']:>7.1f} {h['farm_bat']:>7.1f} "
                f"{h['farm_pit']:>7.1f} {h['age']:>7.1f} | {h['retired']:>4} {h['released']:>4} {h['rookies']:>4}")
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
