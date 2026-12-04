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

    @property
    def mvp_points(self) -> float:
        """MVP 점수: 루타 + 홈런 + 득점 + 타점 + 출루 절반 + 도루 (도루 실패는 절반 감점)."""
        tb = self.h + self.d2 + 2 * self.d3 + 3 * self.hr
        return tb + self.hr + self.r + self.rbi + 0.5 * (self.bb + self.hbp) + self.sb - 0.5 * self.cs

    def mvp_text(self) -> str:
        return (f"{self.ab}타수 {self.h}안타" + (f" {self.hr}홈런" if self.hr else "")
                + (f" {self.rbi}타점" if self.rbi else "") + (f" {self.r}득점" if self.r else ""))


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
    def mvp_points(self) -> float:
        """MVP 점수: 이닝 + 삼진 절반 − 실점 2배 + 승 3 + 세이브 2."""
        return self.outs / 3 + 0.5 * self.k - 2 * self.r + 3 * self.wins + 2 * self.saves

    def mvp_text(self) -> str:
        tail = (f" {self.wins}승" if self.wins else "") + (f" {self.saves}세이브" if self.saves else "")
        return f"{self.innings}이닝 {self.k}삼진 {self.r}실점{tail}"

    @property
    def whip(self) -> float:
        return (self.h + self.bb) * 3 / self.outs if self.outs else 99.99
