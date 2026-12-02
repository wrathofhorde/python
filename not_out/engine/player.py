"""선수 능력치. 모든 능력치는 1~100, 50이 리그 평균."""

from dataclasses import dataclass


@dataclass
class Batter:
    name: str
    position: str
    contact: int = 50  # 컨택: 안타 확률, 삼진 회피
    power: int = 50  # 파워: 장타·홈런
    eye: int = 50  # 선구안: 볼넷
    speed: int = 50  # 주력: 3루타, 추가 진루


@dataclass
class Pitcher:
    name: str
    stuff: int = 50  # 구위: 삼진, 피안타 억제
    control: int = 50  # 제구: 볼넷 억제
    stamina: int = 50  # 체력: 이후 투수 교체 로직용
