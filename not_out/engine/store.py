"""SQLite 저장소 (`saves/not_out.db`): 리그 상태와 기록을 슬롯별로 남긴다.

한 파일에 슬롯이 세 개("slot1"~"slot3") 있고, 터미널 리그(`--league --slot N`)와 GUI 시즌 모드(시작 화면)가
같은 슬롯을 함께 쓴다. 슬롯마다 두 가지를 저장한다.

- **지금 상태** (다음 시즌을 시작할 때 필요한 것): 구단, 선수, 감독·스카우트(소속과 풀), 연도별 리그 요약,
  맡은 구단. 찾고 거를 값(이름·나이·포지션·기량·소속 등)은 칸으로, 나머지 세부 값은 JSON 칸(`data`)에 둔다.
  `load`는 `League.to_dict`와 똑같은 모양을 다시 만든다.
- **기록** (해마다 쌓인다): 선수별 시즌 성적(1군·2군·포스트시즌, WAR), 순위, 포스트시즌 시리즈, 수상, 경기별
  점수와 박스스코어(최근 `BOX_SEASONS` 시즌만), 이동(FA·트레이드·지명·은퇴·방출·연봉 정리), 감독·스카우트 교체, 구단 재정.
  통산 기록은 뷰(`batting_career`, `pitching_career`)로 본다. 은퇴하거나 리그를 떠난 선수도 `players`에
  상태(`은퇴`·`떠남`)와 함께 남는다.

GUI 시즌 모드는 그해 시작 상태와 그 뒤의 진행 기록(`gui_log`)을 남기고, 이어 할 때 같은 시드로 다시 돌린다
(`ui/gui_save.py`).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .records import BAT_FIELDS, PIT_FIELDS

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "saves" / "not_out.db"
SCHEMA_VERSION = 1
PLAYER_LISTS = ("lineup", "rotation", "bullpen", "bench", "farm_batters", "farm_pitchers")
ACTIVE, RETIRED, LEFT = "현역", "은퇴", "떠남"


def _cols(names: list[str]) -> str:
    return ", ".join(f"{n} INTEGER DEFAULT 0" for n in names)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
    version INTEGER, year INTEGER, seed INTEGER, next_pid INTEGER, player TEXT,
    gui_games INTEGER, gui_farm_games INTEGER, created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS gui_log (
    slot_id INTEGER, seq INTEGER, event TEXT, PRIMARY KEY (slot_id, seq)
);
CREATE TABLE IF NOT EXISTS league_history (
    slot_id INTEGER, idx INTEGER, data TEXT, PRIMARY KEY (slot_id, idx)
);
CREATE TABLE IF NOT EXISTS hall (
    slot_id INTEGER, idx INTEGER, year INTEGER, pid INTEGER, team TEXT, data TEXT, PRIMARY KEY (slot_id, idx)
);
CREATE TABLE IF NOT EXISTS teams (
    slot_id INTEGER, short TEXT, ord INTEGER, name TEXT, city TEXT, color TEXT,
    funds INTEGER, fans REAL, ticket TEXT, capacity INTEGER, data TEXT, PRIMARY KEY (slot_id, short)
);
CREATE TABLE IF NOT EXISTS players (
    slot_id INTEGER, pid INTEGER, kind TEXT, name TEXT, position TEXT, throws TEXT, age INTEGER,
    overall REAL, potential INTEGER, pro_years INTEGER, contract INTEGER, draft_year INTEGER, draft_pick INTEGER,
    team TEXT, list TEXT, ord INTEGER, status TEXT, left_year INTEGER, data TEXT, PRIMARY KEY (slot_id, pid)
);
CREATE TABLE IF NOT EXISTS staff (
    slot_id INTEGER, kind TEXT, name TEXT, team TEXT, ord INTEGER, reputation INTEGER, status TEXT, data TEXT,
    PRIMARY KEY (slot_id, kind, name)
);
CREATE TABLE IF NOT EXISTS batting_seasons (
    slot_id INTEGER, year INTEGER, pid INTEGER, team TEXT, level TEXT, age INTEGER, overall REAL, war REAL,
    {_cols(BAT_FIELDS)}, PRIMARY KEY (slot_id, year, pid, team, level)
);
CREATE TABLE IF NOT EXISTS pitching_seasons (
    slot_id INTEGER, year INTEGER, pid INTEGER, team TEXT, level TEXT, age INTEGER, overall REAL, war REAL,
    {_cols(PIT_FIELDS)}, PRIMARY KEY (slot_id, year, pid, team, level)
);
CREATE TABLE IF NOT EXISTS standings (
    slot_id INTEGER, year INTEGER, team TEXT, rank INTEGER, w INTEGER, l INTEGER, t INTEGER, rs INTEGER, ra INTEGER,
    PRIMARY KEY (slot_id, year, team)
);
CREATE TABLE IF NOT EXISTS series (
    slot_id INTEGER, year INTEGER, ord INTEGER, name TEXT, high TEXT, low TEXT, high_rank INTEGER, low_rank INTEGER,
    winner TEXT, score TEXT, mvp_pid INTEGER, PRIMARY KEY (slot_id, year, ord)
);
CREATE TABLE IF NOT EXISTS awards (
    slot_id INTEGER, year INTEGER, award TEXT, rank INTEGER, pid INTEGER, team TEXT, value TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS games (
    slot_id INTEGER, year INTEGER, game_id INTEGER, kind TEXT, date TEXT, away TEXT, home TEXT,
    away_runs INTEGER, home_runs INTEGER, innings INTEGER, away_line TEXT, home_line TEXT,
    away_hits INTEGER, home_hits INTEGER, away_errors INTEGER, home_errors INTEGER, crowd INTEGER,
    win_pid INTEGER, loss_pid INTEGER, save_pid INTEGER, note TEXT, PRIMARY KEY (slot_id, year, game_id)
);
CREATE TABLE IF NOT EXISTS box_batting (
    slot_id INTEGER, year INTEGER, game_id INTEGER, ord INTEGER, pid INTEGER, team TEXT, {_cols(BAT_FIELDS)},
    PRIMARY KEY (slot_id, year, game_id, ord)
);
CREATE TABLE IF NOT EXISTS box_pitching (
    slot_id INTEGER, year INTEGER, game_id INTEGER, ord INTEGER, pid INTEGER, team TEXT, {_cols(PIT_FIELDS)},
    PRIMARY KEY (slot_id, year, game_id, ord)
);
CREATE TABLE IF NOT EXISTS moves (
    slot_id INTEGER, year INTEGER, seq INTEGER, kind TEXT, pid INTEGER, from_team TEXT, to_team TEXT, detail TEXT,
    PRIMARY KEY (slot_id, year, seq)
);
CREATE TABLE IF NOT EXISTS staff_changes (
    slot_id INTEGER, year INTEGER, seq INTEGER, kind TEXT, team TEXT, old TEXT, new TEXT, reason TEXT,
    PRIMARY KEY (slot_id, year, seq)
);
CREATE TABLE IF NOT EXISTS finances (
    slot_id INTEGER, year INTEGER, team TEXT, broadcast INTEGER, gate_home INTEGER, gate_away INTEGER,
    gate_post INTEGER, payroll INTEGER, operating INTEGER, profit INTEGER, funds INTEGER,
    PRIMARY KEY (slot_id, year, team)
);
CREATE INDEX IF NOT EXISTS awards_year ON awards (slot_id, year);
CREATE INDEX IF NOT EXISTS bat_pid ON batting_seasons (slot_id, pid);
CREATE INDEX IF NOT EXISTS pit_pid ON pitching_seasons (slot_id, pid);
CREATE INDEX IF NOT EXISTS box_bat_pid ON box_batting (slot_id, pid);
CREATE INDEX IF NOT EXISTS box_pit_pid ON box_pitching (slot_id, pid);
CREATE VIEW IF NOT EXISTS batting_career AS
    SELECT slot_id, pid, COUNT(DISTINCT year) AS seasons, MIN(year) AS first_year, MAX(year) AS last_year,
           {", ".join(f"SUM({n}) AS {n}" for n in BAT_FIELDS)}, ROUND(SUM(war), 2) AS war
    FROM batting_seasons WHERE level = '1군' GROUP BY slot_id, pid;
CREATE VIEW IF NOT EXISTS pitching_career AS
    SELECT slot_id, pid, COUNT(DISTINCT year) AS seasons, MIN(year) AS first_year, MAX(year) AS last_year,
           {", ".join(f"SUM({n}) AS {n}" for n in PIT_FIELDS)}, ROUND(SUM(war), 2) AS war
    FROM pitching_seasons WHERE level = '1군' GROUP BY slot_id, pid;
"""

# 연도별로 지우고 다시 쓰는 기록 표 (같은 해를 다시 저장해도 겹치지 않게)
BOX_SEASONS = 10  # 경기별 박스스코어는 최근 이만큼의 시즌만 남긴다 (경기 점수·시즌 성적은 모두 남긴다)
RECORD_TABLES = ("batting_seasons", "pitching_seasons", "standings", "series", "awards", "games", "box_batting",
                 "box_pitching")
OFFSEASON_TABLES = ("moves", "staff_changes", "finances")


# 통산 순위로 볼 기록: 키 → (더할 칸, 값, 낮을수록 위인지). 비율 기록은 CAREER_MIN(타수·아웃)을 채워야 순위에 든다
CAREER_STATS = {
    "bat": {"hr": (("hr",), lambda d: d["hr"], False), "h": (("h",), lambda d: d["h"], False),
            "rbi": (("rbi",), lambda d: d["rbi"], False), "sb": (("sb",), lambda d: d["sb"], False),
            "war": (("war",), lambda d: round(d["war"], 1), False),
            "avg": (("h", "ab"), lambda d: d["h"] / d["ab"], False)},
    "pit": {"wins": (("wins",), lambda d: d["wins"], False), "saves": (("saves",), lambda d: d["saves"], False),
            "k": (("k",), lambda d: d["k"], False), "holds": (("holds",), lambda d: d["holds"], False),
            "war": (("war",), lambda d: round(d["war"], 1), False),
            "era": (("er", "outs"), lambda d: d["er"] * 27 / d["outs"], True)},
}
CAREER_MIN = {"avg": 3000, "era": 3000}  # 타율 3,000타수, 평균자책 1,000이닝


def _overall(d: dict) -> float:
    if "stuff" in d:
        return round((d["stuff"] + d["control"]) / 2, 1)
    return round((d["contact"] + d["power"] + d["eye"]) / 3, 1)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---------- 슬롯 ----------

    def slot_id(self, name: str) -> int | None:
        row = self.db.execute("SELECT id FROM slots WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def exists(self, name: str) -> bool:
        return self.slot_id(name) is not None

    def slots(self, kind: str | None = None) -> list[dict]:
        q = "SELECT name, kind, year, seed, player, updated FROM slots"
        rows = self.db.execute(q + (" WHERE kind = ?" if kind else "") + " ORDER BY name", (kind,) if kind else ())
        return [{"name": n, "kind": k, "year": y, "seed": s, "player": json.loads(p) if p else None, "updated": u}
                for n, k, y, s, p, u in rows]

    def team_name(self, name: str, short: str) -> str:
        sid = self.slot_id(name)
        row = self.db.execute("SELECT name FROM teams WHERE slot_id = ? AND short = ?", (sid, short)).fetchone()
        return row[0] if row else short

    def delete(self, name: str) -> None:
        """슬롯과 그 기록을 모두 지운다."""
        sid = self.slot_id(name)
        if sid is None:
            return
        with self.db:
            for table in ("gui_log", "league_history", "hall", "teams", "players", "staff", *RECORD_TABLES, *OFFSEASON_TABLES):
                self.db.execute(f"DELETE FROM {table} WHERE slot_id = ?", (sid,))
            self.db.execute("DELETE FROM slots WHERE id = ?", (sid,))

    def _ensure(self, name: str, kind: str) -> int:
        sid = self.slot_id(name)
        if sid is None:
            cur = self.db.execute("INSERT INTO slots (name, kind, created, updated) VALUES (?, ?, ?, ?)",
                                  (name, kind, _now(), _now()))
            sid = cur.lastrowid
        return sid

    # ---------- 기록 보기 ----------

    def career_leaders(self, name: str, kind: str, n: int = 5) -> dict[str, list[dict]]:
        """1군 통산 순위 (해가 바뀔 때 저장된 지난 시즌까지). kind는 "bat"/"pit", 돌려주는 키는 `CAREER_STATS`.
        비율 기록(타율·평균자책)은 `CAREER_MIN`(타수·아웃)을 채운 선수만. 선수마다 pid, name, status,
        team(현역이면 지금 구단, 아니면 마지막 1군 구단), seasons, first_year, last_year, value, base(타수·아웃)."""
        sid = self.slot_id(name)
        if sid is None:
            return {k: [] for k in CAREER_STATS[kind]}
        table, base = ("batting_seasons", "ab") if kind == "bat" else ("pitching_seasons", "outs")
        cols = sorted({base, *(c for k in CAREER_STATS[kind] for c in CAREER_STATS[kind][k][0])})
        # 뷰(batting_career)는 모든 슬롯을 묶어 느려서, 이 슬롯만 한 번에 더한다
        rows = self.db.execute(
            f"""SELECT s.pid, p.name, p.status, p.team, COUNT(DISTINCT s.year), MIN(s.year), MAX(s.year),
                       {", ".join(f"SUM(s.{c})" for c in cols)}
                FROM {table} s JOIN players p ON p.slot_id = s.slot_id AND p.pid = s.pid
                WHERE s.slot_id = ? AND s.level = '1군' GROUP BY s.pid""", (sid,)).fetchall()
        people = [dict(zip(("pid", "name", "status", "team", "seasons", "first_year", "last_year", *cols), r))
                  for r in rows]
        out: dict[str, list[dict]] = {}
        for stat, (need, value, asc) in CAREER_STATS[kind].items():
            least = CAREER_MIN.get(stat, 0)
            pool = [d for d in people if d[base] > 0 and d[base] >= least]
            top = sorted(pool, key=lambda d: ((value(d) if asc else -value(d)), -d[base]))[:n]
            out[stat] = [{**{k: d[k] for k in ("pid", "name", "status", "team", "seasons", "first_year",
                                                  "last_year")}, "value": value(d), "base": d[base]} for d in top]
        for d in (d for lst in out.values() for d in lst):
            if d["status"] != ACTIVE:  # 떠난 선수는 마지막 1군 구단
                row = self.db.execute(f"SELECT team FROM {table} WHERE slot_id = ? AND pid = ? AND level = '1군' "
                                      "ORDER BY year DESC LIMIT 1", (sid, d["pid"])).fetchone()
                d["team"] = row[0] if row else d["team"]
        return out

    def award_years(self, name: str, limit: int = 30) -> list[dict]:
        """최근 해부터 우승 구단과 MVP·신인왕·한국시리즈 MVP. 상은 {name, team, value, detail}."""
        sid = self.slot_id(name)
        if sid is None:
            return []
        years = [y for y, in self.db.execute(
            "SELECT DISTINCT year FROM awards WHERE slot_id = ? ORDER BY year DESC LIMIT ?", (sid, limit))]
        out = []
        for y in years:
            d: dict = {"year": y}
            for award, team, pname, value, detail in self.db.execute(
                    """SELECT a.award, a.team, p.name, a.value, a.detail FROM awards a
                       LEFT JOIN players p ON p.slot_id = a.slot_id AND p.pid = a.pid
                       WHERE a.slot_id = ? AND a.year = ? AND a.rank = 1
                         AND a.award IN ('우승', 'MVP', '신인왕', '한국시리즈 MVP')""", (sid, y)):
                d[award] = {"name": pname, "team": team, "value": value, "detail": detail}
            out.append(d)
        return out

    def award_counts(self, name: str, award: str, n: int = 5) -> list[dict]:
        """상을 가장 많이 받은 선수 (우승이면 구단). 칸: name, team, status, count."""
        sid = self.slot_id(name)
        if sid is None:
            return []
        if award == "우승":
            q = """SELECT NULL, team, NULL, COUNT(*) AS c FROM awards WHERE slot_id = ? AND award = ?
                   GROUP BY team ORDER BY c DESC, MAX(year) DESC LIMIT ?"""
        else:
            q = """SELECT p.name, (SELECT a2.team FROM awards a2 WHERE a2.slot_id = a.slot_id AND a2.pid = a.pid
                                    AND a2.award = a.award ORDER BY a2.year DESC LIMIT 1),
                          p.status, COUNT(*) AS c
                   FROM awards a JOIN players p USING (slot_id, pid) WHERE a.slot_id = ? AND a.award = ?
                     AND a.rank = 1 GROUP BY a.pid ORDER BY c DESC, MAX(a.year) DESC LIMIT ?"""
        keys = ("name", "team", "status", "count")
        return [dict(zip(keys, r)) for r in self.db.execute(q, (sid, award, n))]

    def record_span(self, name: str) -> tuple[int, int] | None:
        """기록이 쌓인 첫 시즌과 마지막 시즌 (없으면 None)."""
        sid = self.slot_id(name)
        if sid is None:
            return None
        lo, hi = self.db.execute("SELECT MIN(year), MAX(year) FROM standings WHERE slot_id = ?", (sid,)).fetchone()
        return None if lo is None else (lo, hi)

    # ---------- 지금 상태 ----------

    def save(self, name: str, league, kind: str = "league") -> None:
        """리그의 지금 상태와 쌓인 기록(league.pending)을 한 번에 저장한다. 기록은 쓰고 나서 비운다."""
        d = league.to_dict()
        with self.db:
            sid = self._ensure(name, kind)
            if league.pending:
                self._write_records(sid, league.pending)
            self.db.execute("UPDATE slots SET kind = ?, version = ?, year = ?, seed = ?, next_pid = ?, player = ?,"
                            " updated = ? WHERE id = ?",
                            (kind, d["version"], d["year"], d["seed"], d["next_pid"],
                             json.dumps(d["player"], ensure_ascii=False) if d.get("player") else None, _now(), sid))
            self.db.execute("DELETE FROM league_history WHERE slot_id = ?", (sid,))
            self.db.executemany("INSERT INTO league_history VALUES (?, ?, ?)",
                                [(sid, i, json.dumps(h, ensure_ascii=False)) for i, h in enumerate(d["history"])])
            self.db.execute("DELETE FROM hall WHERE slot_id = ?", (sid,))
            self.db.executemany("INSERT INTO hall VALUES (?, ?, ?, ?, ?, ?)",
                                [(sid, i, h["year"], h["pid"], h["team"], json.dumps(h, ensure_ascii=False))
                                 for i, h in enumerate(d.get("hall", []))])
            self._save_teams(sid, d["teams"])
            self._save_staff(sid, d)
            off = league.pending.get("offseason")
            if off:
                for pid, data, status in off["retired"] + off["left"]:
                    self._upsert_player(sid, data, None, None, 0, status, off["year"])
        league.pending = {}

    def _save_teams(self, sid: int, teams: list[dict]) -> None:
        self.db.execute("DELETE FROM teams WHERE slot_id = ?", (sid,))
        # 지금 명단에 없는 현역은 리그를 떠난 것으로 둔다 (은퇴는 기록이 따로 표시한다)
        self.db.execute("UPDATE players SET status = ?, team = NULL, list = NULL WHERE slot_id = ? AND status = ?",
                        (LEFT, sid, ACTIVE))
        for i, t in enumerate(teams):
            rest = {k: v for k, v in t.items() if k not in ("head", "scout", "lineup", "rotation", "bullpen", "bench",
                                                             "farm")}
            park = t.get("park") or {}
            self.db.execute("INSERT INTO teams VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (sid, t["short"], i, t["name"], t.get("city", ""), t.get("color", ""), t.get("funds", 0),
                             t.get("fans", 0.0), t.get("ticket", "보통"), park.get("capacity"),
                             json.dumps(rest, ensure_ascii=False)))
            farm = t.get("farm", {})
            lists = {"lineup": t["lineup"], "rotation": t["rotation"], "bullpen": t["bullpen"],
                     "bench": t.get("bench", []), "farm_batters": farm.get("batters", []),
                     "farm_pitchers": farm.get("pitchers", [])}
            for key in PLAYER_LISTS:
                for k, x in enumerate(lists[key]):
                    self._upsert_player(sid, x, t["short"], key, k, ACTIVE, None)

    def _upsert_player(self, sid: int, x: dict, team: str | None, lst: str | None, ord_: int, status: str,
                       left_year: int | None) -> None:
        pitcher = "stuff" in x
        self.db.execute(
            "INSERT INTO players VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (slot_id, pid) DO UPDATE SET kind = excluded.kind, name = excluded.name,"
            " position = excluded.position, throws = excluded.throws, age = excluded.age, overall = excluded.overall,"
            " potential = excluded.potential, pro_years = excluded.pro_years, contract = excluded.contract,"
            " draft_year = excluded.draft_year, draft_pick = excluded.draft_pick, team = excluded.team,"
            " list = excluded.list, ord = excluded.ord, status = excluded.status, left_year = excluded.left_year,"
            " data = excluded.data",
            (sid, x["pid"], "P" if pitcher else "B", x["name"], x.get("role") if pitcher else x.get("position"),
             x.get("throws"), x.get("age"), _overall(x), x.get("potential"), x.get("pro_years"), x.get("contract"),
             x.get("draft_year"), x.get("draft_pick"), team, lst, ord_, status, left_year,
             json.dumps(x, ensure_ascii=False)))

    def _save_staff(self, sid: int, d: dict) -> None:
        self.db.execute("UPDATE staff SET status = ?, team = NULL WHERE slot_id = ? AND status = ?",
                        (LEFT, sid, ACTIVE))
        rows = []
        for t in d["teams"]:
            rows.append(("manager", t["head"], t["short"], 0))
            rows.append(("scout", t["scout"], t["short"], 0))
        rows += [("manager", m, None, i) for i, m in enumerate(d["managers"])]
        rows += [("scout", s, None, i) for i, s in enumerate(d["scouts"])]
        for kind, x, team, i in rows:
            self.db.execute(
                "INSERT INTO staff VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (slot_id, kind, name) DO UPDATE SET"
                " team = excluded.team, ord = excluded.ord, reputation = excluded.reputation, status = excluded.status,"
                " data = excluded.data",
                (sid, kind, x["name"], team, i, x.get("reputation"), ACTIVE, json.dumps(x, ensure_ascii=False)))

    def load(self, name: str):
        """슬롯의 지금 상태로 League를 만든다 (`League.to_dict`와 같은 모양에서)."""
        from .league import League
        return League.from_dict(self.load_dict(name))

    def load_dict(self, name: str) -> dict:
        sid = self.slot_id(name)
        if sid is None:
            raise KeyError(f"저장 슬롯이 없습니다: {name}")
        version, year, seed, next_pid, player = self.db.execute(
            "SELECT version, year, seed, next_pid, player FROM slots WHERE id = ?", (sid,)).fetchone()
        history = [json.loads(r[0]) for r in self.db.execute(
            "SELECT data FROM league_history WHERE slot_id = ? ORDER BY idx", (sid,))]
        hall = [json.loads(r[0]) for r in self.db.execute("SELECT data FROM hall WHERE slot_id = ? ORDER BY idx", (sid,))]
        staff: dict[tuple, dict] = {}
        pools: dict[str, list] = {"manager": [], "scout": []}
        for kind, team, data in self.db.execute(
                "SELECT kind, team, data FROM staff WHERE slot_id = ? AND status = ? ORDER BY ord", (sid, ACTIVE)):
            if team is None:
                pools[kind].append(json.loads(data))
            else:
                staff[(kind, team)] = json.loads(data)
        players: dict[tuple, list] = {}
        for team, lst, data in self.db.execute(
                "SELECT team, list, data FROM players WHERE slot_id = ? AND status = ? ORDER BY team, list, ord",
                (sid, ACTIVE)):
            players.setdefault((team, lst), []).append(json.loads(data))
        teams = []
        for short, data in self.db.execute("SELECT short, data FROM teams WHERE slot_id = ? ORDER BY ord", (sid,)):
            t = json.loads(data)

            def of(key: str) -> list:
                return players.get((short, key), [])  # noqa: B023

            t.update(head=staff[("manager", short)], scout=staff[("scout", short)], lineup=of("lineup"),
                     rotation=of("rotation"), bullpen=of("bullpen"), bench=of("bench"),
                     farm={"batters": of("farm_batters"), "pitchers": of("farm_pitchers")})
            teams.append(t)
        d = {"version": version, "year": year, "seed": seed, "history": history, "scouts": pools["scout"],
             "managers": pools["manager"], "teams": teams, "next_pid": next_pid}
        if hall:
            d["hall"] = hall
        if player:
            d["player"] = json.loads(player)
        return d

    # ---------- 기록 ----------

    def _write_records(self, sid: int, pending: dict) -> None:
        season = pending.get("season")
        if season:
            y = season["year"]
            for table in RECORD_TABLES:
                self.db.execute(f"DELETE FROM {table} WHERE slot_id = ? AND year = ?", (sid, y))
            bat = [(sid, y, pid, team, level, age, ovr, war, *line)
                   for pid, team, level, kind, age, ovr, line, war in season["stats"] if kind == "B"]
            pit = [(sid, y, pid, team, level, age, ovr, war, *line)
                   for pid, team, level, kind, age, ovr, line, war in season["stats"] if kind == "P"]
            self.db.executemany(f"INSERT OR REPLACE INTO batting_seasons VALUES ({_q(8 + len(BAT_FIELDS))})", bat)
            self.db.executemany(f"INSERT OR REPLACE INTO pitching_seasons VALUES ({_q(8 + len(PIT_FIELDS))})", pit)
            self.db.executemany("INSERT INTO standings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, s["team"], s["rank"], s["w"], s["l"], s["t"], s["rs"], s["ra"])
                                 for s in season["standings"]])
            self.db.executemany("INSERT INTO series VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, i, s["name"], s["high"], s["low"], s["high_rank"], s["low_rank"],
                                  s["winner"], s["score"], s["mvp"]) for i, s in enumerate(season["series"])])
            self.db.executemany("INSERT INTO awards VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, *a) for a in season["awards"]])
            games, bbox, pbox = [], [], []
            for gid, g in enumerate(season["games"], 1):
                games.append((sid, y, gid, g["kind"], g["date"], g["away"], g["home"], g["away_runs"], g["home_runs"],
                              g["innings"], json.dumps(g["away_line"]), json.dumps(g["home_line"]), g["away_hits"],
                              g["home_hits"], g["away_errors"], g["home_errors"], g["crowd"], g["win"], g["loss"],
                              g["save"], g["note"]))
                bbox += [(sid, y, gid, i, pid, team, *line) for pid, team, i, line in g["bat"]]
                pbox += [(sid, y, gid, i, pid, team, *line) for pid, team, i, line in g["pit"]]
            self.db.executemany(f"INSERT INTO games VALUES ({_q(21)})", games)
            self.db.executemany(f"INSERT INTO box_batting VALUES ({_q(6 + len(BAT_FIELDS))})", bbox)
            self.db.executemany(f"INSERT INTO box_pitching VALUES ({_q(6 + len(PIT_FIELDS))})", pbox)
            for table in ("box_batting", "box_pitching"):  # 오래된 박스스코어는 지운다 (아무 판단에도 쓰지 않는 기록)
                self.db.execute(f"DELETE FROM {table} WHERE slot_id = ? AND year <= ?", (sid, y - BOX_SEASONS))
        off = pending.get("offseason")
        if off:
            y = off["year"]
            for table in OFFSEASON_TABLES:
                self.db.execute(f"DELETE FROM {table} WHERE slot_id = ? AND year = ?", (sid, y))
            self.db.executemany("INSERT INTO moves VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, i, *m) for i, m in enumerate(off["moves"])])
            self.db.executemany("INSERT INTO staff_changes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, i, *c) for i, c in enumerate(off["staff"])])
            self.db.executemany("INSERT INTO finances VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                [(sid, y, f["team"], f["broadcast"], f["gate_home"], f["gate_away"], f["gate_post"],
                                  f["payroll"], f["operating"], f["profit"], f["funds"]) for f in off["finance"]])

    # ---------- GUI 진행 기록 ----------

    def set_gui(self, name: str, games: int, farm_games: int | None) -> None:
        sid = self.slot_id(name)
        with self.db:
            self.db.execute("UPDATE slots SET gui_games = ?, gui_farm_games = ? WHERE id = ?", (games, farm_games, sid))
            self.db.execute("DELETE FROM gui_log WHERE slot_id = ?", (sid,))

    def gui(self, name: str) -> tuple[int, int | None, list[dict]]:
        sid = self.slot_id(name)
        games, farm = self.db.execute("SELECT gui_games, gui_farm_games FROM slots WHERE id = ?", (sid,)).fetchone()
        log = [json.loads(r[0]) for r in self.db.execute(
            "SELECT event FROM gui_log WHERE slot_id = ? ORDER BY seq", (sid,))]
        return games or 0, farm, log

    def add_event(self, name: str, event: dict) -> None:
        sid = self.slot_id(name)
        with self.db:
            n = self.db.execute("SELECT COUNT(*) FROM gui_log WHERE slot_id = ?", (sid,)).fetchone()[0]
            self.db.execute("INSERT INTO gui_log VALUES (?, ?, ?)", (sid, n, json.dumps(event, ensure_ascii=False)))

    # ---------- 예전 JSON 저장 옮기기 ----------

    def migrate_json(self, path: str | Path, name: str, kind: str) -> bool:
        """예전 JSON 저장 파일을 슬롯으로 옮긴다 (원본은 그대로 둔다). 이미 슬롯이 있으면 하지 않는다."""
        path = Path(path)
        if not path.exists() or self.exists(name):
            return False
        from .league import League
        d = json.loads(path.read_text(encoding="utf-8"))
        g = d.pop("gui", None)
        self.save(name, League.from_dict(d), kind)
        if g is not None:
            self.set_gui(name, g.get("games", 0), g.get("farm_games"))
            for e in g.get("log", []):
                self.add_event(name, e)
        return True


SLOTS = 3  # 저장 슬롯 수 (터미널과 GUI가 같이 쓴다)


def slot_name(n: int) -> str:
    return f"slot{n}"


def parse_slot(text: str | int | None, default: int = 1) -> str:
    """명령줄의 슬롯 값(1~3, 없으면 default)을 슬롯 이름으로."""
    if text is None or text == "":
        return slot_name(default)
    n = int(str(text).removeprefix("slot"))
    if not 1 <= n <= SLOTS:
        raise ValueError(f"슬롯은 1~{SLOTS}: {text}")
    return slot_name(n)


def _q(n: int) -> str:
    return ", ".join("?" * n)


def open_store(path: str | Path = DB_PATH) -> Store:
    """저장소를 연다. 처음 열 때 예전 JSON 저장(saves/league.json, saves/gui.json)이 있으면 슬롯으로 옮긴다."""
    store = Store(path)
    if store.db.execute("SELECT value FROM meta WHERE key = 'migrated'").fetchone() is None:
        saves = Path(path).parent
        store.migrate_json(saves / "gui.json", slot_name(1), "gui")
        store.migrate_json(saves / "league.json", slot_name(2), "league")
        with store.db:
            store.db.execute("INSERT OR REPLACE INTO meta VALUES ('migrated', ?)", (_now(),))
    return store
