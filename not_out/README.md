# 낫아웃 (NOT OUT)

세로형 야구 시뮬레이션 게임의 Python 데모. 목적은 경기 로직과 밸런스를 검증하는 것이고, 모바일 버전은 나중에 별도 엔진(Godot/Flutter 등)으로 옮길 예정.

## 실행

```bash
uv run main.py               # 터미널 문자 중계로 한 경기
uv run main.py --seed 7      # 같은 시드면 같은 경기 재현
uv run main.py --sim 1000    # N경기 일괄 시뮬레이션 → 밸런스 통계
uv run main.py --gui         # 390×844 세로형 pygame 화면
```

GUI 조작: 탭/스페이스 = 다음 타석, A = 자동 진행, E = 끝까지, R = 새 경기, ESC = 종료

## 구조

| 경로 | 역할 |
|---|---|
| `engine/` | 화면과 무관한 순수 로직. **모바일로 옮길 대상** |
| `engine/player.py` | 타자(컨택·파워·선구안·주력), 투수(구위·제구·체력). 1~100, 50이 평균 |
| `engine/at_bat.py` | 타석 결과 확률. 리그 평균 비율 × 능력치 차이 보정 |
| `engine/game.py` | 이닝·아웃·주자·득점, 병살·희생플라이·낫아웃, 끝내기, 연장(12회), 문자 중계 |
| `engine/team.py` | 라인업·타순, JSON 로드 |
| `ui/pygame_view.py` | 세로형 화면 (스코어보드, 다이아몬드, 중계 피드) |
| `data/teams.json` | 샘플 팀 2개 (가상 선수) |

UI는 `Game.play_next()`를 부를 때마다 타석 하나가 진행되고, 새 중계 문장 목록을 받는다.

## 밸런스 조정 포인트

- `engine/at_bat.py`의 `BASE_RATES`: 리그 전체 타석 결과 비율
- `SENSITIVITY`: 능력치 차이가 결과에 미치는 영향 크기
- `engine/game.py`의 `DROPPED_THIRD_STRIKE_RATE`: 낫아웃 발생률
- 주자 추가 진루 확률은 `_apply()` 안의 수치들
