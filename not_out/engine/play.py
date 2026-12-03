"""타석 하나의 기록 (화면 연출용).

경기 결과는 `Game`이 정하고, 여기서는 그 결과와 맞는 투구 순서(볼·스트라이크·파울)와
타구가 날아간 곳을 만든다. 연출용 난수는 경기 난수와 따로 쓰므로 같은 시드의 경기 결과는 바뀌지 않는다.
"""

import random
from dataclasses import dataclass, field

# 투구 하나의 결과
BALL, CALLED, SWINGING, FOUL, IN_PLAY, HIT_BY_PITCH = "B", "C", "W", "F", "X", "H"

# 타석 결과 종류
KINDS = ("single", "double", "triple", "home_run", "strikeout", "walk", "hit_by_pitch",
         "ground_out", "fly_out", "double_play", "error", "dropped_third", "bunt")

OUTFIELD = ("LF", "CF", "RF")


@dataclass
class Play:
    kind: str  # KINDS 중 하나
    label: str  # 그라운드에 띄울 짧은 결과 (예: 좌익수 플라이 아웃, 2루타)
    batter: object
    pitcher: object
    pitches: int  # 이 타석에서 던진 공 개수
    seed: float  # 연출용 난수 씨앗
    pos: str = ""  # 아웃·실책 때 공을 처리한 수비 위치 (C, 1B, ..., RF)
    looking: bool = False  # 루킹 삼진
    side: str = "R"  # 타자가 선 타석
    runs: int = 0  # 이 타석에 들어온 점수
    # 타석 시작 때 상황 (화면이 결과를 미리 보여 주지 않도록)
    inning: int = 1
    top: bool = True
    outs: int = 0
    bases: list = field(default_factory=list)  # 1·2·3루 주자 (없으면 None)
    stats: list = field(default_factory=list)  # 두 팀 TeamStats 사본
    pitcher_line: object = None  # 투수 PitchingLine 사본
    batter_line: object = None  # 타자 BattingLine 사본
    # 타석이 끝난 뒤 (이닝이 바뀌기 전) 주자. 사라진 주자 중 scored에 없는 주자는 아웃
    after: list = field(default_factory=list)
    scored: list = field(default_factory=list)  # 이 타석에 홈을 밟은 주자 (타자 포함)
    out_at: list = field(default_factory=list)  # 한 베이스 더 가다 잡힌 주자: (주자, 아웃된 베이스 1~4). 4는 홈
    hit_run: bool = False  # 히트 앤드 런: 1루 주자가 투구와 함께 뛰었다

    @property
    def batted(self) -> bool:
        """공이 그라운드로 날아갔는지 (홈런 포함)."""
        return self.kind not in ("strikeout", "walk", "hit_by_pitch", "dropped_third")

    @property
    def grounder(self) -> bool:
        return self.kind in ("ground_out", "double_play", "bunt") or (self.kind == "error" and "땅볼" in self.label)

    def sequence(self) -> list[str]:
        """결과와 맞는 투구 순서. 마지막 공이 타석을 끝낸다."""
        return pitch_sequence(self.kind, self.pitches, random.Random(self.seed), self.looking)

    def spot(self) -> tuple[float, float]:
        """안타·홈런이 떨어진 곳: (각도, 거리). 각도는 -45(3루 선)~45(1루 선)도,
        거리는 그 방향 외야 담장까지를 1로 본 비율. 아웃·실책은 pos로 위치를 정한다."""
        rng = random.Random(self.seed + 0.5)
        pull = -12 if self.side == "R" else 12  # 당겨 친 타구가 조금 더 많다
        angle = max(-42.0, min(42.0, rng.gauss(pull * 0.5, 22)))
        if self.kind == "home_run":
            return angle, rng.uniform(1.08, 1.22)
        if self.kind == "triple":
            return (rng.choice((-1, 1)) * rng.uniform(15, 38)), rng.uniform(0.9, 0.97)
        if self.kind == "double":
            return angle, rng.uniform(0.82, 0.95)
        if self.kind == "single" and rng.random() < 0.18:
            return angle, rng.uniform(0.3, 0.42)  # 내야 안타
        return angle, rng.uniform(0.5, 0.68)


@dataclass
class Move:
    """타석 전(투구 사이)에 주자가 움직인 일: 도루, 견제사, 폭투·포일·보크 (화면 연출용)."""
    label: str  # 그라운드에 띄울 짧은 결과 (예: 2루 도루 성공)
    before: list  # 1·2·3루 주자
    after: list
    inning: int
    top: bool
    outs: int  # 일어나기 전 아웃 수
    pitcher: object
    batter: object  # 타석에 들어설 타자
    stats: list  # 일어나기 전 두 팀 TeamStats 사본
    scored: list = field(default_factory=list)
    outs_after: int = 0
    pitcher_line: object = None  # 일어나기 전 투수 PitchingLine 사본
    batter_line: object = None  # 일어나기 전 타자 BattingLine 사본


def _shuffle_counts(rng: random.Random, balls: int, strikes: int, fouls_after: int) -> list[str]:
    """볼 balls개와 스트라이크 strikes개를 섞고, 2스트라이크 뒤에 파울 fouls_after개를 끼운다."""
    seq = ["B"] * balls + ["S"] * strikes
    rng.shuffle(seq)
    if fouls_after:
        # 두 번째 스트라이크 뒤에만 파울이 카운트를 늘리지 않고 이어질 수 있다
        idx = [i for i, p in enumerate(seq) if p == "S"]
        start = idx[1] + 1 if len(idx) >= 2 else len(seq)
        for _ in range(fouls_after):
            seq.insert(rng.randint(start, len(seq)), "F2")
    out = []
    for p in seq:
        if p == "B":
            out.append(BALL)
        elif p == "F2":
            out.append(FOUL)
        else:
            out.append(rng.choices((CALLED, SWINGING, FOUL), weights=(4, 3, 3))[0])
    return out


def pitch_sequence(kind: str, n: int, rng: random.Random, looking: bool = False) -> list[str]:
    n = max(1, n)
    m = n - 1  # 마지막 공 앞의 공
    if kind in ("strikeout", "dropped_third"):
        m = max(2, m)
        balls = rng.randint(0, min(3, m - 2))
        seq = _shuffle_counts(rng, balls, 2, m - 2 - balls)
        return seq + [CALLED if looking else SWINGING]
    if kind == "walk":
        m = max(3, m)
        strikes = min(2, m - 3)
        seq = _shuffle_counts(rng, 3, strikes, m - 3 - strikes)
        return seq + [BALL]
    balls = rng.randint(max(0, m - 2 - 2), min(3, m)) if m else 0
    strikes = min(2, m - balls)
    seq = _shuffle_counts(rng, balls, strikes, m - balls - strikes)
    return seq + [HIT_BY_PITCH if kind == "hit_by_pitch" else IN_PLAY]


def count_after(seq: list[str]) -> list[tuple[int, int]]:
    """공 하나하나를 던진 뒤의 (볼, 스트라이크)."""
    b = s = 0
    out = []
    for p in seq:
        if p == BALL:
            b = min(4, b + 1)
        elif p in (CALLED, SWINGING):
            s = min(3, s + 1)
        elif p == FOUL and s < 2:
            s += 1
        out.append((b, s))
    return out
