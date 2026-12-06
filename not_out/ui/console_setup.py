"""터미널에서 새 게임을 고른다: 난이도 → 연고지 도시 → 구단 이름 (목록에서 고르거나 직접 써 넣고 팀 컬러를 고른다).

명령줄에서 이미 준 값(`--difficulty`, `--city`, `--name`)은 묻지 않는다. 도시와 이름은 번호나 이름으로 받는다.
`--name`에 목록에 없는 이름을 주면 직접 쓴 이름으로 보고 팀 컬러는 첫 번째 색으로 정한다.
"""

from typing import Callable

from engine.world import (CITIES, CITY, DIFFICULTIES, DIFFICULTY_KEYS, NICKNAMES, REGIONS, TEAM_COLORS, Setup,
                          check_nickname, expected_crowd)

TIPS = {
    "쉬움": "큰 구장에 관중이 많이 와서 입장 수입 걱정이 적어요. 처음이라면 이걸로 시작하세요.",
    "보통": "구장과 관중이 리그 중간쯤이에요.",
    "어려움": "작은 구장에 관중도 적어 입장 수입이 적어요. 선수단은 연봉을 맞춘 젊은 유망주라 처음엔 약하지만 몇 년 뒤 커요.",
}


def _pick(text: str | None, options: list[str], ask: Callable[[str], str], say: Callable[[str], None],
          prompt: str) -> str:
    """번호(1부터) 또는 이름으로 고른다. text가 있으면 묻지 않고 그 값을 쓴다."""
    while True:
        got = (text if text is not None else ask(prompt)).strip()
        text = None
        if got.isdigit() and 1 <= int(got) <= len(options):
            return options[int(got) - 1]
        if got in options:
            return got
        say(f"  1~{len(options)} 번호나 이름으로 고르세요.")


def _given(text: str | None, options: list[str], what: str, say: Callable[[str], None]) -> str | None:
    if text is None or text in options or (text.isdigit() and 1 <= int(text) <= len(options)):
        return text
    say(f"  {what} '{text}'을(를) 찾을 수 없어요. 목록에서 고르세요.")
    return None


def choose_setup(difficulty: str | None = None, city: str | None = None, name: str | None = None,
                 ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> Setup:
    diffs = list(DIFFICULTIES)
    nicks = [n for n, _ in NICKNAMES]
    names = [c.name for c in CITIES]
    if difficulty is not None:
        difficulty = DIFFICULTY_KEYS.get(difficulty.lower(), difficulty)
    # 명령줄 값이 틀렸으면 알리고 목록을 보여 주며 다시 묻는다
    difficulty = _given(difficulty, diffs, "난이도", say)
    city = _given(city, names, "도시", say)
    custom = name is not None and name not in nicks and not name.isdigit() and check_nickname(name) is None
    if not custom:
        name = _given(name, nicks, "구단 이름", say)
    if difficulty is None:
        say("\n■ 새 게임: 난이도 (플레이어 구단의 구장과 관중)")
        for i, d in enumerate(diffs, 1):
            lv = DIFFICULTIES[d]
            say(f"    {i}) {d}  관중석 {lv.capacity:,}석, 경기당 관중 약 {round(expected_crowd(lv.market, lv.capacity), -2):,}명"
                f" — {TIPS[d]}")
    difficulty = _pick(difficulty, diffs, ask, say, "  난이도를 고르세요 [번호] ")
    lv = DIFFICULTIES[difficulty]

    if city is None:
        say(f"\n■ 연고지 도시 — 어느 도시를 골라도 관중은 난이도대로 와요"
            f" ({difficulty}: 관중석 {lv.capacity:,}석, 경기당 약 {round(expected_crowd(lv.market, lv.capacity), -2):,}명)")
        i = 1
        for region in REGIONS:
            row = []
            for c in CITIES:
                if c.region == region:
                    row.append(f"{i:>2}) {c.name}")
                    i += 1
            say(f"  [{region}]  " + "  ".join(row))
        say("  (고른 도시의 권역에 따라 나머지 9개 구단의 배치가 달라져요)")
    city = _pick(city, names, ask, say, "  어느 도시를 연고지로 할까요? [번호나 이름] ")

    color = None
    if custom:
        color = TEAM_COLORS[0][1]
    else:
        typed = len(nicks) + 1  # 마지막 번호: 직접 쓰기
        if name is None:
            say(f"\n■ 구단 이름 ({city} ○○)")
            for i in range(0, len(nicks), 5):
                say("    " + "  ".join(f"{j + 1:>2}) {nicks[j]}" for j in range(i, min(i + 5, len(nicks)))))
            say(f"    {typed:>2}) 직접 쓰기")
        name = _pick(name, nicks + ["직접 쓰기"], ask, say, "  구단 이름을 고르세요 [번호나 이름] ")
        if name == "직접 쓰기":
            name, color = _type_name(city, nicks, ask, say)
    say(f"\n  {city} {name} ({difficulty}, {CITY[city].region}) — 나머지 9개 구단을 전국에 배치합니다.")
    return Setup(difficulty, city, name, color)


def _type_name(city: str, nicks: list[str], ask: Callable[[str], str], say: Callable[[str], None]) -> tuple[str, str]:
    """구단 이름을 직접 받고 팀 컬러를 고른다."""
    while True:
        name = ask(f"  구단 이름을 써 주세요 ({city} ○○, 2~6글자) ").strip()
        why = check_nickname(name)
        if why is None:
            break
        say(f"  {why}.")
    say("  팀 컬러: " + "  ".join(f"{i}) {n}" for i, (n, _) in enumerate(TEAM_COLORS, 1)))
    got = _pick(None, [n for n, _ in TEAM_COLORS], ask, say, "  팀 컬러를 고르세요 [번호나 이름] ")
    return name, dict(TEAM_COLORS)[got]
