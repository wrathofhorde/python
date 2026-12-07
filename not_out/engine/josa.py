"""이름 뒤에 붙는 조사 고르기 (받침에 따라 은/는, 을/를, 으로/로)."""


def _final(word: str) -> int:
    """마지막 글자의 받침 번호 (없으면 0, 한글이 아니면 0)."""
    code = ord(word[-1]) - 0xAC00 if word else -1
    return code % 28 if 0 <= code < 11172 else 0


def josa(word: str, pair: str) -> str:
    """word에 조사를 붙여 돌려준다. pair: "은는", "을를", "이가", "과와", "으로"."""
    f = _final(word)
    if pair == "으로":
        return word + ("으로" if f and f != 8 else "로")  # ㄹ 받침은 '로'
    return word + (pair[0] if f else pair[1])
