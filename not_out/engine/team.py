"""팀: 라인업과 투수, 타순 관리."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from .player import Batter, Pitcher


@dataclass
class Team:
    name: str
    short: str
    lineup: list[Batter]
    pitcher: Pitcher
    order_idx: int = field(default=0, repr=False)

    def next_batter(self) -> Batter:
        batter = self.lineup[self.order_idx]
        self.order_idx = (self.order_idx + 1) % len(self.lineup)
        return batter

    def reset(self) -> None:
        self.order_idx = 0

    @classmethod
    def from_dict(cls, d: dict) -> "Team":
        return cls(
            name=d["name"],
            short=d["short"],
            lineup=[Batter(**b) for b in d["lineup"]],
            pitcher=Pitcher(**d["pitcher"]),
        )


def load_teams(path: str | Path) -> list[Team]:
    with open(path, encoding="utf-8") as f:
        return [Team.from_dict(t) for t in json.load(f)]
