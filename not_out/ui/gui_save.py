"""GUI 시즌 모드의 저장 (`saves/gui.json`, 한 슬롯).

시즌 중간 상태(경기·순위·기록)를 통째로 저장하지 않는다. 그해 시즌을 시작하기 전의 리그(`League.to_dict`)와
그 뒤에 플레이어가 한 일의 기록만 남기고, 이어 할 때 같은 시드로 시즌을 다시 돌려 기록대로 따라간다.
시뮬레이션은 시드로 정해져서 다시 돌려도 결과가 같다.

기록 (순서대로):
- {"e": "start"}: 포스트시즌 시작
- {"e": "game"}: 포스트시즌 한 경기를 마침 (화면으로 봤든 결과만 냈든 결과는 같다)
- {"e": "stove", ...}: 스토브리그 결정 (연봉 정리·입장권·증축·FA 조건). 이어 할 때 FA 시장까지 다시 진행한다
- {"e": "accept"|"reject", "i": n}: 컴퓨터 구단이 낸 트레이드 제안 n번에 답함
- {"e": "propose", "partner", "theirs", "ours", "cash"}: 성사된 트레이드 제안
- {"e": "trade_done"}: 트레이드를 마침. 이어 할 때 오프시즌 뒷부분을 다시 돌린다
- {"e": "office", "k", "v"}: 감독·스카우트·드래프트 물음(k: boss·hire_boss·scout·hire_scout·draft_mode·pick)에 한 답
오프시즌을 마치면 다음 해 시작 상태로 새로 저장하고 기록을 비운다.

파일은 `League.load`로도 읽힌다 (기록은 "gui" 키에 있어 무시된다): `--league --file saves/gui.json`.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.league import League

GUI_SAVE = Path(__file__).resolve().parent.parent / "saves" / "gui.json"


class GuiSave:
    def __init__(self, path: Path = GUI_SAVE) -> None:
        self.path = Path(path)
        self.league: dict | None = None  # 그해 시즌을 시작하기 전의 리그
        self.games = 0
        self.farm_games: int | None = None
        self.log: list[dict] = []

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def start_year(self, league: League, games: int, farm_games: int | None) -> None:
        """새 해의 시즌을 시작하기 전 상태로 저장한다 (기록은 비운다)."""
        self.league = json.loads(json.dumps(league.to_dict()))  # 지금 모습을 떠 둔다
        self.games, self.farm_games, self.log = games, farm_games, []
        self.write()

    def add(self, event: dict) -> None:
        if self.league is None:
            return
        self.log.append(event)
        self.write()

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d = dict(self.league)
        d["gui"] = {"games": self.games, "farm_games": self.farm_games, "log": self.log}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)  # 쓰다가 꺼져도 앞 저장이 남게

    def read(self) -> League:
        """파일을 읽어 그해 시작 상태의 리그를 돌려준다. 진행 기록은 self.log에."""
        d = json.loads(self.path.read_text(encoding="utf-8"))
        g = d.pop("gui", {})
        self.league = d
        self.games, self.farm_games, self.log = g.get("games", 0), g.get("farm_games"), list(g.get("log", []))
        return League.from_dict(d)

    def summary(self) -> str:
        """시작 화면에 보일 한 줄: 구단 · 몇 년째 시즌."""
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        from engine.season import FIRST_SEASON
        player = d.get("player") or {}
        name = next((t["name"] for t in d.get("teams", []) if t.get("short") == player.get("team")), "구단 없음")
        level = f" · {player['difficulty']}" if "difficulty" in player else ""
        return f"{name}{level} · {FIRST_SEASON + d.get('year', 1) - 1} 시즌 ({d.get('year', 1)}년째)"
