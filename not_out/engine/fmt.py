"""터미널 출력용 정렬 도우미 (한글은 2칸 폭)."""


def width(text: str) -> int:
    return sum(2 if ord(c) > 0x1100 else 1 for c in text)


def ljust(text: str, w: int) -> str:
    return text + " " * max(0, w - width(text))


def rjust(text: str, w: int) -> str:
    return " " * max(0, w - width(text)) + text
