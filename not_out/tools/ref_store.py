"""고도(Godot) 이식용 기준 출력: 저장(SQLite)과 기록.

스크래치 폴더의 저장 파일에 리그를 해마다 저장하며 돌리고(터미널 `--league`와 같은 순서), 표의 모든 줄과
불러온 상태(`load_dict`), 기록 보기(통산 순위·역대 수상), 화면 진행 기록(`gui_log`)을 적는다. `saves/`는 건드리지 않는다.
박스스코어 표는 줄이 많아 줄 수와 지문(SHA-256), 앞쪽 줄만 적는다.

    uv run tools/ref_store.py --out /path/to/store.json.gz --db /path/to/store_py.db

`--db`에는 파이썬이 만든 작은 저장 파일(4팀 2년)을 남긴다. 고도 쪽이 그대로 열어 이어 가는지 보는 데 쓴다.
"""

import argparse
import gzip
import hashlib
import json
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.league import League  # noqa: E402
from engine.store import open_store  # noqa: E402
from engine.world import Setup  # noqa: E402
from ui.gui_save import GuiSave  # noqa: E402

DATA = ROOT / "data" / "teams.json"

SCENARIOS = [
    {"name": "새 게임 어려움 4년 (중간에 닫고 다시 열기)", "years": 4, "games": 144, "seed": 51, "slot": "slot1",
     "setup": ["어려움", "제주", "돌하르방", "#123456"], "reopen": [2]},
    {"name": "기본 리그 8팀 13년 (박스스코어 10시즌만 남기기)", "years": 13, "games": 30, "farm": 12, "teams": 8, "seed": 52,
     "slot": "slot2", "reopen": [5, 11]},
    {"name": "화면 저장 (GuiSave): 진행 기록 넣고 다시 읽기", "years": 2, "games": 40, "farm": 20, "teams": 6, "seed": 53,
     "slot": "slot3", "setup": ["보통", "부산", "썬더스", None], "gui": True},
]
SMALL = {"name": "파이썬이 만든 작은 저장 파일", "years": 2, "games": 20, "farm": 10, "teams": 4, "seed": 54, "slot": "slot1"}

# 표와 줄 순서. 줄이 많은 표는 지문만
TABLES = {
    "meta": "key", "slots": "id", "gui_log": "slot_id, seq", "league_history": "slot_id, idx", "hall": "slot_id, idx",
    "teams": "slot_id, ord", "players": "slot_id, pid", "staff": "slot_id, kind, name",
    "batting_seasons": "slot_id, year, pid, team, level", "pitching_seasons": "slot_id, year, pid, team, level",
    "standings": "slot_id, year, rank", "series": "slot_id, year, ord", "awards": "rowid",
    "games": "slot_id, year, game_id", "box_batting": "slot_id, year, game_id, ord",
    "box_pitching": "slot_id, year, game_id, ord", "moves": "slot_id, year, seq", "staff_changes": "slot_id, year, seq",
    "finances": "slot_id, year, team", "batting_career": "slot_id, pid", "pitching_career": "slot_id, pid",
}
DIGEST = {"box_batting", "box_pitching", "batting_seasons", "pitching_seasons", "games", "players"}
HEAD = 150
AWARDS = ["우승", "MVP", "신인왕", "한국시리즈 MVP", "홈런", "골든글러브 포수"]


def dump(store) -> dict:
    out = {}
    for table, order in TABLES.items():
        rows = [list(r) for r in store.db.execute(f"SELECT * FROM {table} ORDER BY {order}")]
        if table == "slots":  # 만든 때·고친 때는 뺀다
            rows = [r[:10] for r in rows]
        if table == "meta":
            rows = [r for r in rows if r[0] != "migrated"]
        if table in DIGEST:
            h = hashlib.sha256()
            for r in rows:
                h.update(json.dumps(r, ensure_ascii=False).encode("utf-8"))
                h.update(b"\n")
            step = max(1, len(rows) // HEAD)
            out[table] = {"n": len(rows), "sha": h.hexdigest(), "step": step, "rows": rows[::step]}
        else:
            out[table] = {"n": len(rows), "rows": rows}
    return out


def views(store, slot: str) -> dict:
    return {
        "load": store.load_dict(slot),
        "bat": store.career_leaders(slot, "bat"), "pit": store.career_leaders(slot, "pit", 3),
        "years": store.award_years(slot), "counts": {a: store.award_counts(slot, a) for a in AWARDS},
        "span": store.record_span(slot),
        "slots": [{k: v for k, v in s.items() if k != "updated"} for s in store.slots()],
        "gui": list(store.gui(slot)), "summary": GuiSave(store, slot).summary(),
        "missing": [store.exists("slot9"), store.career_leaders("slot9", "bat"), store.award_years("slot9"),
                    store.record_span("slot9"), GuiSave(store, "slot9").summary()],
    }


def play(sc: dict, path: Path, checkpoints: bool = True) -> dict:
    """터미널 `--league`와 같은 순서: 새 리그 저장 → 해마다 진행·저장."""
    slot = sc["slot"]
    setup = Setup(*sc["setup"]) if sc.get("setup") else None
    farm = sc.get("farm", 117)
    store = open_store(path)
    store.delete(slot)
    league = League.new(DATA, sc.get("teams"), seed=sc["seed"], setup=setup)
    out: dict = {"setup": sc, "steps": []}
    if sc.get("gui"):
        save = GuiSave(store, slot)
        save.new()
        save.start_year(league, sc["games"], farm)
        out["steps"].append({"at": "새 게임", "dump": dump(store), "views": views(store, slot)})
        for y in range(sc["years"]):
            # 진행 기록을 몇 개 남기고, 닫았다 다시 열어 읽는다
            events = [{"e": "day", "to": 3 + y, "cmds": [[2, 0, [{"s": 5, "c": "bunt", "p": 12, "b": None}]]]},
                      {"e": "policy", "k": "도루", "v": "적극"}, {"e": "lineup", "plan": [[11, "C"], [12, "1B"]]},
                      {"e": "start"}, {"e": "game", "cmds": []}]
            for e in events:
                save.add(e)
            store.close()
            store = open_store(path)
            save = GuiSave(store, slot)
            league = save.read()
            out["steps"].append({"at": f"{y + 1}년째 이어 하기", "games": save.games, "farm": save.farm_games,
                                 "log": list(save.log), "summary": save.summary(),
                                 "load": json.loads(json.dumps(league.to_dict(), ensure_ascii=False))})
            league.play_year(save.games, save.farm_games)
            save.start_year(league, save.games, save.farm_games)
            out["steps"].append({"at": f"{y + 1}년째 뒤", "dump": dump(store) if checkpoints else None,
                                 "views": views(store, slot)})
        store.close()
        return json.loads(json.dumps(out, ensure_ascii=False))
    store.save(slot, league)
    store.set_gui(slot, sc["games"], farm)
    out["steps"].append({"at": "새 리그", "dump": dump(store), "views": views(store, slot)})
    for y in range(1, sc["years"] + 1):
        league.play_year(sc["games"], farm)
        store.save(slot, league)
        store.set_gui(slot, sc["games"], farm)
        step: dict = {"at": f"{y}년째 뒤"}
        if y in sc.get("reopen", []):  # 닫고 다시 열어 저장된 상태에서 이어 간다
            store.close()
            store = open_store(path)
            league = store.load(slot)
            step["reopened"] = True
        if checkpoints and (y in sc.get("reopen", []) or y == sc["years"] or y == 1):
            step["dump"] = dump(store)
            step["views"] = views(store, slot)
        out["steps"].append(step)
    store.close()
    return json.loads(json.dumps(out, ensure_ascii=False))


def run(sc: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        return play(sc, Path(tmp) / "ref.db")


def small(db: Path) -> dict:
    """작은 저장 파일을 남기고, 그 복사본에서 한 해 더 진행한 결과를 적는다."""
    db.unlink(missing_ok=True)
    out = play(SMALL, db, checkpoints=False)
    store = open_store(db)
    out["dump"] = dump(store)
    out["views"] = views(store, SMALL["slot"])
    store.close()
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.db"
        shutil.copy(db, copy)
        store = open_store(copy)
        league = store.load(SMALL["slot"])
        league.play_year(SMALL["games"], SMALL["farm"])
        store.save(SMALL["slot"], league)
        store.set_gui(SMALL["slot"], SMALL["games"], SMALL["farm"])
        out["next"] = {"dump": dump(store), "views": views(store, SMALL["slot"])}
        store.close()
    return json.loads(json.dumps(out, ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--db", required=True, help="파이썬이 만든 작은 저장 파일을 둘 자리")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    with ProcessPoolExecutor(max_workers=max(1, min(args.jobs, 8))) as pool:
        scenarios = list(pool.map(run, SCENARIOS))
    data = {"scenarios": scenarios, "small": small(Path(args.db))}
    text = json.dumps(data, ensure_ascii=False)
    with gzip.open(args.out, "wt", encoding="utf-8", compresslevel=9) as f:
        f.write(text)
    print(f"{args.out}: 조건 {len(scenarios)}개 + 작은 저장 파일 {Path(args.db).stat().st_size:,}바이트, {len(text):,}자")


if __name__ == "__main__":
    main()
