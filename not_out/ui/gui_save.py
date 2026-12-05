"""GUI 시즌 모드의 저장: `saves/not_out.db`의 슬롯 1~3 (`engine/store.py`, 터미널 `--league`와 같이 쓴다).

시즌 중간 상태(경기·순위·기록)를 통째로 저장하지 않는다. 그해 시즌을 시작하기 전의 리그 상태와
그 뒤에 플레이어가 한 일의 기록(`gui_log`)만 남기고, 이어 할 때 같은 시드로 시즌을 다시 돌려 기록대로 따라간다.
시뮬레이션은 시드로 정해져서 다시 돌려도 결과가 같다. 지난 시즌들의 기록(선수 성적·수상·경기·이동)은
해가 바뀔 때 슬롯에 쌓인다.

기록 (순서대로):
- {"e": "day", "to": n, "cmds": [[경기일, k, 지시들]]}: 정규시즌을 n번째 경기일 앞까지 마침 (맡은 구단이 있을 때 하루씩).
  지시는 그날 k번째 우리 경기에서 넣은 것 ({"s": 몇 번째 차례 앞, "c": 종류, "p": 선수 번호, "b": 베이스}, `Game.command`)
- {"e": "policy", "k", "v"} / {"e": "lineup", "plan"} / {"e": "rotation", "order"} / {"e": "closer", "p"} / {"e": "win", "pins"}:
  경기일 사이에 바꾼 운영 방침·타순·선발 순서·마무리·승리조
- {"e": "start"}: 포스트시즌 시작
- {"e": "game", "cmds"}: 포스트시즌 한 경기를 마침 (화면으로 봤든 결과만 냈든, 지시가 없으면 결과는 같다)
- {"e": "stove", ...}: 스토브리그 결정 (연봉 정리·입장권·증축·FA 조건). 이어 할 때 FA 시장까지 다시 진행한다
- {"e": "accept"|"reject", "i": n}: 컴퓨터 구단이 낸 트레이드 제안 n번에 답함
- {"e": "propose", "partner", "theirs", "ours", "cash"}: 성사된 트레이드 제안
- {"e": "trade_done"}: 트레이드를 마침. 이어 할 때 오프시즌 뒷부분을 다시 돌린다
- {"e": "office", "k", "v"}: 감독·스카우트·드래프트 물음(k: boss·hire_boss·scout·hire_scout·draft_mode·pick)에 한 답
오프시즌을 마치면 다음 해 시작 상태와 그해 기록을 저장하고 진행 기록을 비운다.

터미널에서 같은 슬롯을 진행하면(`--league --slot 1`) 해마다 진행 기록을 비우고 그해 시작 상태로 저장한다.
"""

from __future__ import annotations

from engine.league import League
from engine.store import SLOTS, Store, slot_name

GUI_SLOTS = SLOTS
__all__ = ["GUI_SLOTS", "GuiSave", "slot_name"]


class GuiSave:
    def __init__(self, store: Store, slot: str) -> None:
        self.store, self.slot = store, slot
        self.games = 0
        self.farm_games: int | None = None
        self.log: list[dict] = []
        self.active = False  # 이번 실행에서 이 슬롯에 쓰고 있는지 (새 게임을 시작했거나 이어 하는 중)

    @property
    def exists(self) -> bool:
        return self.store.exists(self.slot)

    def start_year(self, league: League, games: int, farm_games: int | None) -> None:
        """새 해의 시즌을 시작하기 전 상태와 지난해 기록을 저장한다 (진행 기록은 비운다)."""
        self.store.save(self.slot, league, "gui")
        self.store.set_gui(self.slot, games, farm_games)
        self.games, self.farm_games, self.log, self.active = games, farm_games, [], True

    def add(self, event: dict) -> None:
        if not self.active:
            return
        self.log.append(event)
        self.store.add_event(self.slot, event)

    def read(self) -> League:
        """그해 시작 상태의 리그를 돌려준다. 진행 기록은 self.log에."""
        league = self.store.load(self.slot)
        self.games, self.farm_games, self.log = self.store.gui(self.slot)
        self.active = True
        return league

    def new(self) -> None:
        """새 게임을 시작하기 전에 슬롯과 그 기록을 비운다."""
        self.store.delete(self.slot)

    def summary(self) -> str:
        """시작 화면에 보일 한 줄: 구단 · 몇 년째 시즌."""
        from engine.season import FIRST_SEASON
        info = next((s for s in self.store.slots() if s["name"] == self.slot), None)
        if info is None:
            return ""
        player = info["player"] or {}
        name = self.store.team_name(self.slot, player["team"]) if player.get("team") else "구단 없음"
        level = f" · {player['difficulty']}" if "difficulty" in player else ""
        year = info["year"] or 1
        return f"{name}{level} · {FIRST_SEASON + year - 1} 시즌 ({year}년째)"
