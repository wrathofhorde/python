"""터미널에서 새 게임을 고른다: 난이도 → 연고지 도시 → 구단 이름.

명령줄에서 이미 준 값(`--difficulty`, `--city`, `--name`)은 묻지 않는다. 도시와 이름은 번호나 이름으로 받는다.
"""

from typing import Callable

from engine.world import CITIES, CITY, DIFFICULTIES, DIFFICULTY_KEYS, NICKNAMES, REGIONS, Setup, expected_crowd

TIPS = {
    "쉬움": "관중석이 넉넉해 입장 수입 걱정이 적어요. 처음이라면 이걸로 시작하세요.",
    "보통": "관중석이 리그 중간쯤이에요. 큰 도시를 고르면 꽤 여유가 있어요.",
    "어려움": "관중석이 작아 매진이 나도 입장 수입이 적어요. 성적과 육성으로 버텨야 해요.",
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
    name = _given(name, nicks, "구단 이름", say)
    if difficulty is None:
        say("\n■ 새 게임: 난이도 (플레이어 구단의 관중석)")
        for i, d in enumerate(diffs, 1):
            say(f"    {i}) {d}  관중석 {DIFFICULTIES[d]:,}석 — {TIPS[d]}")
    difficulty = _pick(difficulty, diffs, ask, say, "  난이도를 고르세요 [번호] ")
    seats = DIFFICULTIES[difficulty]

    if city is None:
        say(f"\n■ 연고지 도시 ({difficulty}: 관중석 {seats:,}석) — 시장이 클수록 관중이 많이 와요")
        i = 1
        for region in REGIONS:
            row = []
            for c in CITIES:
                if c.region == region:
                    stars = "★" * max(1, round(c.market * 5))
                    row.append(f"{i:>2}) {c.name} {stars:<5} 예상 {expected_crowd(c, seats):,}명")
                    i += 1
            say(f"  [{region}]")
            for r in row:
                say(f"    {r}")
        say("  (예상 관중은 평균적인 날 기준. 같은 권역에 구단이 많으면 나머지 구단 배치가 달라져요)")
    city = _pick(city, names, ask, say, "  어느 도시를 연고지로 할까요? [번호나 이름] ")

    if name is None:
        say(f"\n■ 구단 이름 ({city} ○○)")
        for i in range(0, len(nicks), 5):
            say("    " + "  ".join(f"{j + 1:>2}) {nicks[j]}" for j in range(i, min(i + 5, len(nicks)))))
    name = _pick(name, nicks, ask, say, "  구단 이름을 고르세요 [번호나 이름] ")
    say(f"\n  {city} {name} ({difficulty}, {CITY[city].region}) — 나머지 9개 구단을 전국에 배치합니다.")
    return Setup(difficulty, city, name)
