"""선수 기록. 경기마다 쌓고, 시즌에서 합산한다."""

from dataclasses import dataclass, fields


class _Addable:
    def add(self, other: "_Addable") -> None:
        for f in fields(self):  # type: ignore[arg-type]
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))


@dataclass
class BattingLine(_Addable):
    games: int = 0
    pa: int = 0
    ab: int = 0
    h: int = 0
    d2: int = 0  # 2루타
    d3: int = 0  # 3루타
    hr: int = 0
    bb: int = 0
    hbp: int = 0
    k: int = 0
    r: int = 0  # 득점
    rbi: int = 0  # 타점
    e: int = 0  # 수비 실책
    sb: int = 0  # 도루
    cs: int = 0  # 도루 실패
    sh: int = 0  # 희생번트 (타수에 넣지 않는다)

    @property
    def avg(self) -> float:
        return self.h / self.ab if self.ab else 0.0

    @property
    def obp(self) -> float:
        on = self.h + self.bb + self.hbp
        denom = self.pa - self.sh  # 희생번트는 출루율 분모에서 뺀다 (희생플라이는 넣는다)
        return on / denom if denom else 0.0

    @property
    def slg(self) -> float:
        tb = self.h + self.d2 + 2 * self.d3 + 3 * self.hr
        return tb / self.ab if self.ab else 0.0

    @property
    def ops(self) -> float:
        return self.obp + self.slg


@dataclass
class PitchingLine(_Addable):
    games: int = 0
    gs: int = 0  # 선발 등판
    cg: int = 0  # 완투
    wins: int = 0
    losses: int = 0
    saves: int = 0
    holds: int = 0
    pitches: int = 0
    outs: int = 0  # 잡은 아웃 수 (이닝 = outs / 3)
    h: int = 0
    r: int = 0  # 실점. 내보낸 주자가 들어오면 그 투수 책임
    er: int = 0  # 자책점: 실책으로 나간 주자, 실책이 없었으면 끝났을 이닝의 실점은 뺀다
    bb: int = 0
    k: int = 0
    hr: int = 0
    gb: int = 0  # 땅볼 타구 (아웃·실책)
    fb: int = 0  # 뜬공 타구

    @property
    def ground_rate(self) -> float:
        return self.gb / (self.gb + self.fb) if self.gb + self.fb else 0.0

    @property
    def innings(self) -> str:
        return f"{self.outs // 3}.{self.outs % 3}"

    @property
    def era(self) -> float:
        return self.er * 27 / self.outs if self.outs else 99.99

    @property
    def whip(self) -> float:
        return (self.h + self.bb) * 3 / self.outs if self.outs else 99.99
