# 저장 (SQLite)

리그 상태와 기록은 `saves/not_out.db` 한 파일에 슬롯별로 저장한다 (`engine/store.py`). JSON 저장은 쓰지 않는다.

## 슬롯

슬롯은 세 개(`slot1`~`slot3`)이고 터미널과 GUI가 같이 쓴다.

| 쓰는 곳 | 슬롯 고르기 |
|---|---|
| 터미널 다년 리그 (`--league`) | `--slot 1~3`, 없으면 1 |
| GUI 시즌 모드 (`--gui --season`) | 시작 화면에서 고른다 |

- `--db 경로`로 다른 파일을 쓴다. 시험할 때는 스크래치 폴더의 파일을 준다.
- GUI 시작 화면은 슬롯 1~3을 보여 준다. 찬 슬롯은 누르면 이어 하고("구단 · 난이도 · 시즌"), "지우기"를 두 번 누르면 슬롯과 기록이 지워진다. 빈 슬롯은 누르면 새 게임(난이도 → 도시 → 구단 이름 고르기/직접 쓰기)이다. 명령줄로 새 게임 구성을 주면 `--slot 1~3`, 없으면 첫 빈 슬롯(다 찼으면 1)에 새로 만든다.
- GUI에서 하던 슬롯을 터미널에서 이어 가면 GUI 진행 기록(시즌 중간)은 쓰지 않고 그해 시작 상태에서 진행한다. 터미널은 해마다 저장할 때 진행 기록을 비우고 경기 수를 남겨서, 그 슬롯을 GUI에서 이어 할 수 있다 (맡은 구단이 없는 리그면 GUI는 정규시즌을 한 번에 치른다).
- 처음 열 때 예전 JSON 저장이 있으면 한 번 옮긴다: `saves/gui.json` → 슬롯 1(진행 기록 포함), `saves/league.json` → 슬롯 2. 원본 파일은 그대로 둔다. 옮긴 슬롯에는 그 전 시즌들의 선수 성적이 없다 (원래 저장하지 않던 값).

## 지금 상태

다음 시즌을 시작하는 데 필요한 값이다. `Store.load`는 `League.to_dict`와 똑같은 모양을 다시 만든다 (새 리그·3년 진행 뒤·새 게임 구성에서 저장 → 불러오기가 같은 것, 불러온 리그로 다음 시즌을 돌려도 순위가 같은 것을 확인).

| 표 | 칸 | JSON 칸(`data`) |
|---|---|---|
| `slots` | 이름, 종류(league/gui), 저장 형식, 리그 연차, 시드, 다음 선수 번호, 맡은 구단, GUI 경기 수 | |
| `teams` | 약칭, 순서, 이름, 연고지, 컬러, 잔고, 팬층, 입장권, 관중석 | 구장·장부·영구결번 외 나머지 (선수·감독·스카우트 빼고) |
| `players` | 선수 번호, 타자/투수, 이름, 포지션(투수는 보직), 던지는 손, 나이, 기량, 잠재력, 연차, 계약, 지명 해·순번, 구단, 명단(lineup·bench·rotation·bullpen·farm_batters·farm_pitchers)과 순서, 상태(현역·은퇴·떠남), 떠난 해 | 능력치 전부, 등번호, 리그 경력 (`Batter`·`Pitcher.to_dict`) |
| `staff` | 감독/스카우트, 이름, 구단(없으면 풀), 풀 순서, 평판, 상태 | 능력·성향·계약·경력 |
| `league_history` | 연도별 리그 요약 | 요약 한 줄 (`League.history`) |
| `hall` | 명예의 전당: 순서, 헌액 해, 선수 번호, 대표 구단 | 헌액 기록 (`League.hall`) |
| `gui_log` | GUI 진행 기록 (`ui/gui_save.py`): 정규시즌 경기일·지시·운영 바꾸기, 포스트시즌 경기, 오프시즌 답 | 기록 하나 |

- **선수 번호 (`pid`):** 리그가 선수마다 한 번 매기고 은퇴해도 다시 쓰지 않는다 (`League.next_pid`). 새 리그와 예전 저장은 불러올 때, 신인은 오프시즌이 끝날 때 매긴다. 기록은 이 번호로 선수를 잇는다. 난수를 쓰지 않아 같은 시드 결과는 그대로다.
- 명단에서 빠진 현역은 "떠남"(방출·미계약 FA)이 되고, 은퇴한 선수는 "은퇴"와 떠난 해가 붙는다. 기록은 남는다.

## 기록

해가 바뀔 때(오프시즌을 마치고 저장할 때) 그해 기록을 쓴다. 같은 해를 다시 저장하면 그해 기록을 지우고 다시 쓴다. 연도는 시즌 연도(2027 등)다.

| 표 | 내용 |
|---|---|
| `batting_seasons`, `pitching_seasons` | 선수·구단·구분(1군·2군·포스트시즌)별 시즌 성적, 그때 나이·기량, 1군 WAR |
| `batting_career`, `pitching_career` (뷰) | 1군 통산: 시즌 수, 첫해·마지막 해, 기록 합계, WAR 합계 |
| `standings` | 최종 순위 (타이브레이커 반영), 승·패·무·득점·실점 |
| `series` | 포스트시즌 시리즈: 대진, 승자, 결과, MVP |
| `awards` | 타자·투수 부문 1위, MVP·신인왕, 골든글러브(자리별), 우승 구단, 시리즈 MVP |
| `games` | 경기마다 구분(정규시즌·준플레이오프 등), 날짜, 팀, 점수, 이닝, 이닝별 점수, 안타·실책, 관중, 승·패·세이브 투수, 끝내기·강우 콜드 |
| `box_batting`, `box_pitching` | 경기별 선수 기록 (나온 순서) |
| `moves` | 은퇴, 방출, 연봉 정리, FA(계약금 단계·보상금·연봉 또는 미계약), 트레이드(현금, 시즌 중 트레이드는 날짜와 함께), 지명(라운드·순번·평가) |
| `staff_changes` | 감독·스카우트 재계약·교체와 사유 |
| `finances` | 구단 장부(중계권·입장 수입·연봉·운영비·손익)와 오프시즌 뒤 잔고 |

- 시즌 기록은 오프시즌이 나이·신인 자격을 바꾸기 전에 모으고(`season_records`, `League.start_offseason`), 이동 기록은 오프시즌이 끝나 신인에게 번호를 매긴 뒤 모은다 (`offseason_records`). 저장소가 쓰면 비운다 (`League.pending`).
- 경기 기록은 시즌이 경기를 마칠 때마다 박스스코어를 떠 둔다 (`box_of`, `Season.boxes`, `Series.boxes`). 박스스코어는 어떤 판단에도 쓰지 않는 기록이라 최근 10시즌(`BOX_SEASONS`)만 남기고, 저장할 때 그보다 오래된 시즌의 `box_batting`·`box_pitching`을 지운다. 경기 점수(`games`)와 시즌 성적·수상은 모두 남긴다. 2군 경기와 올스타전·타이브레이커는 경기별로 남기지 않는다 (2군은 시즌 성적만).
- 크기: 10구단 144경기에 박스스코어까지 한 해 약 2MB이고, 박스스코어를 뺀 기록은 한 해 약 0.4MB다. 박스스코어를 최근 10시즌만 남기면 슬롯 세 개를 500년씩 진행해 약 618MB(슬롯 하나 약 206MB)이고, 가장 큰 것은 경기 점수(`games`, 약 180MB)다. 500년 동안 한 해 진행 시간(약 5초)은 늘지 않았다. 정규시즌 박스스코어의 안타 합이 1군 시즌 성적의 안타 합과 같은 것을 확인했다.

GUI 정규시즌 허브의 "기록" 탭이 1군 통산 순위와 역대 수상을 이 표에서 읽는다 (`Store.career_leaders`, `award_counts`, `award_years`, `record_span`). `batting_career`·`pitching_career` 뷰는 모든 슬롯을 묶어 더해서 큰 저장에서는 느리다 (500년 슬롯 세 개에서 부문 하나에 약 1.4초). 화면은 뷰 대신 그 슬롯의 시즌 성적을 한 번에 더한다.

```sql
-- 통산 홈런 순위
SELECT p.name, c.seasons, c.hr, c.war FROM batting_career c JOIN players p USING (slot_id, pid)
WHERE c.slot_id = (SELECT id FROM slots WHERE name = 'slot1') ORDER BY c.hr DESC LIMIT 10;
-- 해마다 MVP
SELECT a.year, p.name, a.team, a.value FROM awards a JOIN players p USING (slot_id, pid) WHERE a.award = 'MVP';
```

`Store`, `open_store`, `DB_PATH`, `SCHEMA` — `engine/store.py`, `season_records`, `offseason_records`, `box_of` — `engine/records.py`, `GuiSave`, `GUI_SLOTS` — `ui/gui_save.py`
