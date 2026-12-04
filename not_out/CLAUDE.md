# 낫아웃 작업 안내 (Claude Code용)

야구 시뮬레이션. 엔진은 `engine/`, 화면은 `ui/pygame_view.py`, 실행은 `main.py`(`uv run main.py --help`).
규칙과 수치는 `docs/` 주제별 문서에, 지금까지의 흐름·검증 방법·알고 있는 문제·다음 할 일은 `docs/history.md`에 있다. 새 작업을 시작하기 전에 `docs/history.md`부터 읽는다.

## 대화

- 한국어 해요체로 답한다.
- 커밋·푸시는 사용자가 요청할 때만 한다.

## 코드

- 화면 코드는 `engine/`에 넣지 않는다. 엔진은 화면이 읽을 공개 속성만 남긴다 (`Game.last_play`, `Game.last_moves`, `postseason_games` 등).
- 같은 시드의 결과가 바뀌면 안 되는 수정(화면, 구조 정리)은 고치기 전후 출력을 비교한다. `git archive HEAD`를 스크래치 폴더에 풀어 같은 명령을 돌리고 `diff`한다. 예: `uv run main.py --season --seed 5 --quiet`.
- 밸런스는 여러 해 평균만 목표 범위(득점 4.4~5.0, 타율 .255~.265, ERA 4.0~4.4) 안이면 된다. 해마다 오르내리는 건 일부러 다시 맞추지 않는다.
- 저장은 지금은 메모리 + JSON(`saves/league.json`). SQLite는 게임으로 만들 때.
- pygame 화면은 모바일로 옮길 때의 설계 기준이다.

## 실행할 때 주의

- `uv run main.py --league`는 돌리지 않는다. `saves/league.json`을 덮어쓴다. 다년 리그를 시험할 때는 `League.new(...)`로 메모리에서 만들거나 저장 경로를 스크래치 폴더로 돌린다.
- 사용자가 볼 GUI 창은 백그라운드로 띄운다 (`uv run main.py --gui --season`처럼). 터미널 패널에 넣는 명령은 ASCII만 쓴다.
- 스크린샷은 `SDL_VIDEODRIVER=dummy`로 `GameView`를 만들고 `draw()` 뒤 PNG로 저장한다. 스크립트와 그림은 스크래치 폴더에 두고 저장소에 넣지 않는다 ([작업 기록](docs/history.md#gui-화면)).

## 커밋

- 메시지 형식: `add not_out: ...`(기능), `fix not_out: ...`(수정), `docs not_out: ...`(문서). 한국어로 무엇을 넣었는지 적는다.
- 메시지 끝에 `Co-Authored-By:` 줄을 붙인다.
- 기능·수정 커밋 뒤에는 `docs/history.md`의 "단계별로 넣은 것" 표에 그 커밋 번호 줄을 더하는 docs 커밋을 따로 한다.
- 규칙을 바꾸면 해당 `docs/` 문서와 `README.md`도 같은 커밋에서 고친다.
