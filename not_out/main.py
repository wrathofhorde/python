"""낫아웃 데모 실행.

    uv run main.py --season      # 시즌 진행 (팀 수·경기 수는 config.py)
    uv run main.py --season --teams 8 --games 14 --seed 3
    uv run main.py --league --years 10 --new   # 여러 해 연속 진행 (시즌 → 오프시즌), saves/not_out.db의 슬롯 1에 저장 (--slot 2·3)
    uv run main.py --league                    # 저장된 리그를 이어서 한 해 더
    uv run main.py --league --team 호크스        # 한 구단을 맡아 오프시즌 결정(감독·스카우트·드래프트)을 직접 내린다
    uv run main.py --league --new --difficulty hard   # 새 게임: 난이도 → 연고지(31개 도시) → 구단 이름을 고르고 시작
    uv run main.py --season --difficulty normal --city 7 --name 11 --seed 3   # 새 게임 구성으로 한 시즌 (번호나 이름)
    uv run main.py               # 터미널 문자 중계로 한 경기
    uv run main.py --seed 7      # 같은 시드면 같은 경기 재현
    uv run main.py --sim 1000    # 1000경기 돌려서 밸런스 통계
    uv run main.py --gui         # 세로형 pygame 화면
    uv run main.py --gui --allstar   # 전반기를 진행한 뒤 올스타전 (선발 결과 → 경기 → MVP)
    uv run main.py --gui --rain      # 보통 경기마다 야외 구장이면 경기 중 비 (강우 콜드·서스펜디드 연출)
    uv run main.py --gui --season    # 시작 화면(이어 하기 / 새 게임) → 정규시즌(우리 경기를 하루씩, 작전) → 시상식·포스트시즌 한 경기씩 → 오프시즌 → 다음 시즌 (saves/not_out.db의 GUI 슬롯 1~3에 저장)
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

import config
from engine import Game, Season, load_teams
from engine.awards import format_awards, format_honors
from engine.league import League
from engine.salary import money
from engine.store import DB_PATH, open_store, parse_slot
from engine.team import Team
from engine.world import Setup, build_league, format_setup

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "teams.json"


def make_setup(args: argparse.Namespace) -> Setup | None:
    """--difficulty·--city·--name 중 하나라도 있으면 새 게임 구성을 고른다 (빠진 것은 터미널에서 묻는다)."""
    if args.difficulty is None and args.city is None and args.name is None:
        return None
    from ui.console_setup import choose_setup

    return choose_setup(args.difficulty, args.city, args.name)


def season_teams(teams: int, seed: int | None, setup: Setup | None) -> list[Team]:
    if setup is None:
        return load_teams(DATA, teams)
    pool = json.loads(DATA.read_text(encoding="utf-8"))
    built = build_league(pool, setup, seed, teams)
    print(format_setup(built, {"team": setup.nickname, "difficulty": setup.difficulty, "city": setup.city}))
    return [Team.from_dict(d) for d in built]


def run_season(teams: int, games: int, seed: int | None, quiet: bool, save: bool, setup: Setup | None = None) -> None:
    season = Season(season_teams(teams, seed, setup), games, seed=seed, farm_games=config.FARM_GAMES_PER_TEAM)
    print(f"참가 팀: {', '.join(t.name for t in season.teams)}")
    print(f"일정: {season.year}년 {season.dates[0].month}월 {season.dates[0].day}일 개막, 경기일 {len(season.days)}일, 총 {sum(len(d) for d in season.days)}경기"
          f" (2군 팀당 {season.farm_games}경기)\n")
    while not season.is_over:
        day = season.day_idx + 1
        games_today = season.play_day()
        if not quiet:
            print(season.format_day(day, games_today))
    if not quiet:
        print(f"\n■ {season.year} 시상 (부문별 1위)")
        print(format_awards(season))
        print("  [MVP·신인왕·골든글러브]")
        print(format_honors(season))
    post = season.play_postseason()
    if not quiet:
        print(f"\n■ {season.year} 포스트시즌")
        print(post.format())
    report = season.format_report()
    print()
    print(report)
    if save:
        out_dir = ROOT / "results"
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"season_{datetime.now():%Y%m%d_%H%M%S}.txt"
        path.write_text(report + "\n", encoding="utf-8")
        print(f"\n리포트 저장: {path}")


def run_league(years: int, teams: int, games: int, seed: int | None, new: bool, save: bool,
               my_team: str | None = None, setup: Setup | None = None, slot: str = "slot1",
               auto: bool = False, db: Path = DB_PATH) -> None:
    """여러 해 연속 진행. 해마다 시즌을 치르고 오프시즌(성장·은퇴·신인)을 거쳐 저장한다.
    my_team: 플레이어가 맡을 구단(약칭이나 이름). 그 구단의 오프시즌 결정은 터미널에서 묻는다.
    setup: 새 게임 구성. 있으면 기본 리그 대신 이 구성으로 새 리그를 만든다.
    auto: 새 게임의 플레이어 구단도 컴퓨터가 결정한다 (여러 해를 한꺼번에 돌려 볼 때)."""
    store = open_store(db)
    where = f"{db} · 슬롯 {slot}"
    if setup is not None and not new and store.exists(slot):
        raise SystemExit("새 게임 구성(--difficulty·--city·--name)은 --new와 함께 쓰세요 (저장된 리그를 덮어씁니다).")
    if new or not store.exists(slot):
        store.delete(slot)  # 예전 기록까지 지우고 새로
        league = League.new(DATA, teams, seed=seed, setup=setup)
        store.save(slot, league)
        store.set_gui(slot, games, config.FARM_GAMES_PER_TEAM)
        print(f"새 리그를 시작합니다 ({len(league.teams)}개 팀).")
        if league.player:
            print(league.format_setup())
    else:
        league = store.load(slot)
        print(f"저장된 리그를 이어갑니다: {league.year}년째 시즌부터 ({where})")
    if my_team is None and league.player and not auto:
        my_team = league.player["team"]
    if my_team:
        from ui.console_office import ConsoleOffice

        short = next((t["short"] for t in league.teams if my_team in (t["short"], t["name"])), None)
        if short is None:
            raise SystemExit(f"구단을 찾을 수 없습니다: {my_team} (가능: {', '.join(t['short'] for t in league.teams)})")
        league.offices[short] = ConsoleOffice()
        if not league.player or league.player.get("team") != short:  # 맡은 구단을 저장 파일에 남긴다
            league.player = {**(league.player or {}), "team": short}
        print(f"{short} 구단을 맡습니다. 오프시즌마다 감독·스카우트 평가와 드래프트 지명을 묻습니다.")
    for _ in range(years):
        year = league.year
        _, off = league.play_year(games, config.FARM_GAMES_PER_TEAM, keep_report=save)
        h = league.history[-1]
        print(f"\n■ {h['season']} 시즌({year}년째) — 우승 {h['champion']} (정규 1위 {h['first']} {h['first_record']}), 경기당 {h['rpg']}점, 타율 {h['avg']:.3f}, ERA {h['era']:.2f}")
        print(off.format())
        if league.player:  # 맡은 구단 소식을 따로 한 번 더
            me = next((t for t in off.books if t.short == league.player["team"]), None)
            if me is not None:
                print(f"\n■ 우리 구단 소식 — {me.name}")
                for t, x, pay in off.money_cuts:
                    if t is me:
                        print(f"  {x.name} 내보냄 (예상 연봉 {money(pay)})")
                for text in off.news_of(me):
                    print(f"  {text}")
        if save:
            out_dir = ROOT / "results"
            out_dir.mkdir(exist_ok=True)
            path = out_dir / f"league_{datetime.now():%Y%m%d_%H%M%S}_y{year:02d}.txt"
            path.write_text(league.last_report + "\n\n" + off.format() + "\n", encoding="utf-8")
        store.save(slot, league)  # 지금 상태와 그해 기록
        store.set_gui(slot, games, config.FARM_GAMES_PER_TEAM)  # GUI에서 이어 할 때 쓸 경기 수 (진행 기록은 비운다)
    print()
    print(league.format_history())
    for review in (league.format_finances(), league.format_draft_review(), league.format_scout_review(),
                   league.format_manager_review()):
        if review:
            print()
            print(review)
    print(f"\n리그 저장: {where} (다음은 {league.year}년째 시즌)")


def run_text(seed: int | None) -> None:
    away, home = load_teams(DATA, 2)
    game = Game(away, home, seed=seed)
    for line in game.play_all():
        print(line)
    print()
    print(game.line_score())
    print()
    print(game.pitching_summary())


def run_sim(n: int, seed: int | None) -> None:
    away, home = load_teams(DATA, 2)
    tot = {"runs": 0, "hits": 0, "ab": 0, "pa": 0, "k": 0, "bb": 0, "hr": 0, "drop3": 0, "err": 0}
    wins = {"away": 0, "home": 0, "tie": 0}
    extra = 0
    for i in range(n):
        if i % config.GAMES_PER_TEAM == 0:  # 한 시즌 분량마다 체력 초기화
            away.reset_season()
            home.reset_season()
        g = Game(away, home, seed=None if seed is None else seed + i)
        g.play_all()
        a, h = g.score
        wins["away" if a > h else "home" if h > a else "tie"] += 1
        if g.inning > 9:
            extra += 1
        for st in g.stats:
            tot["runs"] += st.runs
            tot["hits"] += st.hits
            tot["ab"] += st.at_bats
            tot["pa"] += st.plate_appearances
            tot["k"] += st.strikeouts
            tot["bb"] += st.walks
            tot["hr"] += st.home_runs
            tot["drop3"] += st.dropped
            tot["err"] += st.errors

    team_games = n * 2
    print(f"{n}경기 시뮬레이션 결과 (두 팀이 쉬는 날·1군 교체 없이 계속 맞붙어요. 리그 밸런스는 --season으로 봐요)")
    print(f"  팀당 평균 득점   {tot['runs'] / team_games:.2f}   (시즌 목표 4.4~5.0보다 낮게 나와요)")
    print(f"  리그 타율        {tot['hits'] / tot['ab']:.3f}   (시즌 목표 .255~.265보다 낮게 나와요)")
    print(f"  삼진율 (K/PA)    {tot['k'] / tot['pa']:.1%}   (약 18~22%)")
    print(f"  볼넷율 (BB/PA)   {tot['bb'] / tot['pa']:.1%}   (약 9~10%)")
    print(f"  팀당 경기당 홈런 {tot['hr'] / team_games:.2f}   (약 0.7~1.0)")
    print(f"  팀당 경기당 실책 {tot['err'] / team_games:.2f}   (약 0.7~0.8)")
    print(f"  낫아웃 출루      {tot['drop3']}회")
    print(f"  연장 경기        {extra / n:.1%}")
    print(f"  승패  {away.short} {wins['away']} / {home.short} {wins['home']} / 무 {wins['tie']}")


def main() -> None:
    p = argparse.ArgumentParser(description="낫아웃 — 야구 시뮬레이션 데모")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--sim", type=int, metavar="N", help="N경기 일괄 시뮬레이션")
    p.add_argument("--gui", action="store_true", help="세로형 pygame 화면으로 실행")
    p.add_argument("--allstar", action="store_true", help="--gui에서 전반기를 진행하고 올스타전을 본다")
    p.add_argument("--season", action="store_true", help="시즌 진행 (--gui와 함께 쓰면 시즌 끝 시상식·포스트시즌 화면)")
    p.add_argument("--teams", type=int, default=config.NUM_TEAMS, help=f"시즌 팀 수 (기본 {config.NUM_TEAMS})")
    p.add_argument("--games", type=int, default=config.GAMES_PER_TEAM, help=f"팀당 경기 수 (기본 {config.GAMES_PER_TEAM})")
    p.add_argument("--rain", action="store_true", help="--gui 보통 경기에서 야외 구장이면 경기 중에 비가 온다")
    p.add_argument("--quiet", action="store_true", help="시즌 일자별 결과 생략")
    p.add_argument("--save", action="store_true", help="시즌 리포트를 results/에 저장")
    p.add_argument("--league", action="store_true", help="여러 해 연속 진행 (시즌 → 오프시즌), saves/not_out.db에 저장")
    p.add_argument("--years", type=int, default=1, help="--league에서 진행할 햇수 (기본 1)")
    p.add_argument("--new", action="store_true", help="--league에서 저장된 리그를 버리고 새로 시작")
    p.add_argument("--team", help="--league에서 맡을 구단 (약칭이나 이름). 오프시즌 결정을 직접 내린다")
    p.add_argument("--difficulty", help="새 게임 난이도: easy / normal / hard (쉬움·보통·어려움). 플레이어 구단의 관중석이 정해진다")
    p.add_argument("--city", help="새 게임 연고지: 31개 도시 중 번호나 이름 (없으면 터미널에서 묻는다)")
    p.add_argument("--name", help="새 게임 구단 이름: 목록의 번호나 이름, 목록에 없으면 직접 쓴 이름 (2~6글자, 없으면 터미널에서 묻는다)")
    p.add_argument("--auto", action="store_true", help="--league에서 새 게임의 플레이어 구단 결정도 컴퓨터가 내린다")
    p.add_argument("--slot", default=None, help="저장 슬롯 1~3 (터미널과 GUI가 같이 쓴다). --league 기본 1, --gui --season은 없으면 시작 화면에서 고른다")
    p.add_argument("--db", type=Path, default=DB_PATH, help="저장 파일 (SQLite, 기본 saves/not_out.db)")
    args = p.parse_args()
    setup = make_setup(args) if (args.league or args.season) else None

    if args.slot is not None:
        try:
            parse_slot(args.slot)
        except ValueError as e:
            raise SystemExit(str(e)) from None
    if args.league:
        run_league(args.years, args.teams, args.games, args.seed, args.new, args.save, args.team, setup,
                   parse_slot(args.slot), args.auto, args.db)
    elif args.season and not args.gui:
        run_season(args.teams, args.games, args.seed, args.quiet, args.save, setup)
    elif args.sim:
        run_sim(args.sim, args.seed)
    elif args.gui:
        from ui.pygame_view import run_gui

        star = season = league = menu = None
        if args.season:  # 시작 화면(이어 하기 / 새 게임). 명령줄로 새 게임 구성을 주면 바로 새 게임
            menu = {"teams": args.teams, "games": args.games, "farm_games": config.FARM_GAMES_PER_TEAM,
                    "seed": args.seed, "setup": setup, "db": args.db, "slot": args.slot}
        elif args.allstar:  # 전반기를 진행하고 올스타를 뽑는다. 경기는 화면에서 치른다
            season = Season(load_teams(DATA, args.teams), args.games, seed=args.seed,
                            farm_games=config.FARM_GAMES_PER_TEAM, auto_all_star=False)
            print("전반기를 진행하는 중...")
            star = season.play_until_all_star()
        run_gui(DATA, args.seed, star, season, league, args.rain, menu)
    else:
        run_text(args.seed)


if __name__ == "__main__":
    main()
