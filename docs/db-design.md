# 데이터베이스 설계 (3단계)

내보내기 ZIP에서 읽은 내용을 날짜별로 쌓아 두는 SQLite 데이터베이스.
이번 단계는 **내보내기 ZIP 저장까지만** 다룬다. 비교(4단계), 아이디 변경(5단계), Graph API·붙여넣기(7단계 이후)용 테이블은 그때 추가한다.

## 원칙

1. **원본 보존**: ZIP은 `data/raw/<날짜>/`에 그대로 두고, DB에는 경로와 해시만 적는다. 분석 결과(새 팔로워 등)는 저장하지 않고 스냅샷에서 계산한다.
2. **스냅샷 누적**: ZIP 하나를 넣을 때마다 그 시점의 목록을 통째로 저장한다. 이전 스냅샷은 지우거나 덮어쓰지 않는다.
3. **"파일 없음"과 "0개" 구분**: ZIP에 있던 항목(섹션)만 기록한다. 기록이 없는 섹션은 "파일 없음"이고, 비교할 때 그 섹션은 건너뛴다.
4. **중복 방지**: 같은 ZIP(같은 SHA-256)을 다시 넣으면 저장하지 않고 "이미 가져옴"으로 알린다.
5. **한 번에 저장**: ZIP 하나의 저장은 하나의 트랜잭션. 중간에 실패하면 아무것도 남기지 않는다.
6. **실제 값은 로컬에만**: DB 파일은 `data/app.db`(커밋 제외). 문서·테스트·출력에는 실제 아이디를 쓰지 않는다.

## 테이블

```text
imports            가져온 ZIP 한 개 = 한 행
  id               INTEGER PK
  sha256           TEXT UNIQUE NOT NULL   ZIP 파일 해시
  file_path        TEXT NOT NULL          data/ 기준 상대 경로
  snapshot_date    TEXT NOT NULL          기준일 YYYY-MM-DD (아래 규칙)
  imported_at      TEXT NOT NULL          가져온 시각, UTC ISO 8601

sections           ZIP에 실제로 있던 섹션
  import_id        → imports.id
  section          TEXT    followers, following, recently_unfollowed, pending_follow_requests,
                           recent_follow_requests, removed_suggestions, blocked,
                           liked_posts, liked_comments, comments
  item_count       INTEGER
  PK (import_id, section)

accounts           아이디 한 개 = 한 행 (이번 단계는 아이디 기준)
  id               INTEGER PK
  username         TEXT UNIQUE NOT NULL
  first_seen_date  TEXT    처음 나온 스냅샷 기준일

relation_items     팔로우 관계 계열 섹션의 항목
  import_id        → imports.id
  section          TEXT    followers ~ blocked (위 7개)
  account_id       → accounts.id
  event_time       TEXT    원본 timestamp (UTC ISO 8601, 없으면 NULL)
  url              TEXT
  PK (import_id, section, account_id)

my_activity        내가 한 교류 (누적 기록)
  id               INTEGER PK
  kind             TEXT    liked_post, liked_comment, comment
  account_id       → accounts.id (게시물·댓글 주인, 없으면 NULL)
  event_time       TEXT
  url              TEXT
  text             TEXT    내가 쓴 댓글 내용
  first_import_id  → imports.id  처음 발견한 ZIP
  UNIQUE (kind, account_id, event_time, url, text)
```

- 관계 계열은 **스냅샷마다 전체**를 저장한다(그 시점의 목록이 의미).
- 내 활동은 **누적 기록**이라 스냅샷마다 반복 저장하지 않고, 처음 본 것만 추가한다. SQLite UNIQUE는 NULL을 서로 다르게 보므로, 중복 판단은 NULL을 빈 문자열로 바꾼 값으로 한다.
- 섹션 이름은 `export_reader.ExportData`의 필드 이름과 같게 한다.
- 아이디가 없는(None) 항목은 저장하지 않고 개수만 알린다.

## 기준일(snapshot_date) 규칙

1. ZIP 파일 이름의 날짜(`instagram-<아이디>-YYYY-MM-DD-<임의 문자>.zip`)
2. 없으면 상위 폴더 이름(`data/raw/YYYY-MM-DD/`)
3. 둘 다 없으면 가져온 날짜(한국 시간)

같은 기준일에 ZIP이 둘 이상이어도 허용한다. 비교는 `imports.id` 순서를 함께 쓴다.

## 스키마 관리

- `PRAGMA user_version`으로 스키마 버전을 관리한다(현재 버전 6). 버전 1은 이 문서, 버전 2(아이디 변경 후보 테이블)는 `docs/rename-design.md`, 버전 3(Graph API 계정·게시물 테이블)과 버전 4(댓글·댓글 작성자 아이디·태그된 게시물 테이블, `api_syncs` 열 추가)는 `docs/api-design.md`, 버전 5(붙여넣은 좋아요 목록 테이블 `like_pastes`, `post_likers`)는 `docs/likes-design.md`, 버전 6(`folder_account`)은 아래 참고. 예전 버전 DB는 열 때 자동으로 올린다.
- `PRAGMA foreign_keys = ON`.
- 시각은 모두 UTC ISO 8601 문자열로 저장하고, 화면에 보일 때만 한국 시간으로 바꾼다.

## 버전 6: 이 폴더의 계정 (계정 전환)

계정마다 데이터 폴더와 DB를 따로 두므로(`docs/screen-design.md`), DB 하나에는 계정 하나의 기록만 들어가야 한다.

```text
folder_account     이 데이터 폴더의 계정. 많아야 한 행
  id               INTEGER PK, 항상 1
  username         TEXT NOT NULL   처음 가져온 ZIP 파일 이름의 아이디(소문자)
```

1. 이름에 아이디가 있는 ZIP을 처음 저장할 때, 같은 트랜잭션에서 적는다. 저장에 실패하면 적지 않는다.
2. 그 뒤 다른 아이디의 ZIP은 `OtherAccountError`로 거부한다. 확인은 `importer.import_zip` 한 곳에서 하므로 화면, `data/raw`에서 찾기, `import_export.py`가 모두 거친다. 대소문자는 구분하지 않는다.
3. 이름에서 아이디를 읽지 못하면 저장하고 경고만 보여준다.
4. 버전 5까지의 DB는 올릴 때 `imports.file_path`를 가져온 순서로 보고, 이름에 아이디가 있는 첫 ZIP으로 채운다. 하나도 없으면 비워 둔다.

한계: 내 계정의 아이디를 바꾸면 새 ZIP의 이름이 달라져 다른 계정으로 보고 거부한다.

## 이번 단계에서 만들 것

- `src/instagram_analyzer/db.py`: 연결, 스키마 생성
- `src/instagram_analyzer/importer.py`: ZIP 경로를 받아 위 규칙대로 저장하고 결과(새로 저장 / 이미 가져옴, 섹션별 개수)를 돌려줌
- `import_export.py`: ZIP 경로를 주면 가져온 뒤 **개수만** 출력하는 명령
- 테스트: 가짜 ZIP으로 저장, 같은 ZIP 두 번 넣기, 섹션 빠진 ZIP, 내 활동 중복 방지, 기준일 규칙, 실패 시 아무것도 안 남는지
