# Graph API 연결 설계 (7단계)

Instagram Graph API(공식)에서 내 계정 정보와 게시물을 받아 날짜별로 쌓는다. 댓글·태그는 8단계, 인사이트는 11단계에서 더한다.

## 연결 방식

- **Instagram API 통합 로그인(Unified login)**, 주소는 `https://graph.facebook.com/v27.0`. 버전은 `graph_api.API_VERSION` 하나로 관리한다.
- 토큰은 **만료되지 않는 시스템 사용자 액세스 토큰**이다. 이번 단계에서 쓰는 권한은 `instagram_basic`이다.
- HTTP는 표준 라이브러리 `urllib`만 쓴다. 타임아웃은 요청마다 30초이고 자동 재시도는 하지 않는다.

## 토큰 보관

`data/secrets/graph_api.json`에만 저장한다(`data/`는 커밋 제외, 데이터 폴더 환경 변수를 따름).

| 키 | 내용 |
| --- | --- |
| `token` | 액세스 토큰 |
| `saved_at` | 저장 시각 (UTC ISO 8601) |
| `account_id` | 연결 확인으로 얻은 IG 계정 ID |
| `username` | 연결 확인 때의 아이디 (설정 화면 표시용) |

암호화하지 않은 글자 그대로 저장하므로 이 폴더를 다른 곳에 복사하거나 공유하지 않는다.

토큰이 밖으로 나가지 않게 하는 규칙:

1. 연결이 확인된 때만 저장한다. 실패하면 저장하지 않고 전에 저장한 토큰도 건드리지 않는다.
2. 응답은 `graph_api`를 벗어나기 전에 `redact()`로 토큰을 지운다. 페이징 `next` 주소의 `access_token` 값은 `REMOVED`가 된다.
3. 오류 문장에는 오류 코드와 우리가 쓴 한국어만 넣는다. 서버가 보낸 문장은 토큰을 되돌려 보낼 수 있어 쓰지 않는다. 원래 예외도 이어 붙이지 않는다(`from None`).
4. 다음 페이지는 `next` 주소를 그대로 열지 않고 커서만 꺼내 요청한다. 리다이렉트도 따라가지 않는다. 토큰은 `graph.facebook.com`으로만 간다.
5. 화면에는 토큰을 일부도 보여주지 않고, 저장한 뒤 입력칸을 비운다.
6. 테스트는 가짜 응답만 쓴다. 실제 접속은 `tests/conftest.py`에서 막는다.

## 엔드포인트

| 용도 | 요청 | 필드 |
| --- | --- | --- |
| 연결 확인 | `GET /me/assigned_instagram_accounts` | `id, username` |
| 계정 정보 | `GET /{IG 계정 ID}` | `id, username, followers_count, follows_count, media_count` |
| 내 게시물 | `GET /{IG 계정 ID}/media` | `id, timestamp, permalink, media_type, caption, like_count, comments_count` |

- 할당된 계정이 정확히 하나일 때만 연결한다. 0개나 2개 이상이면 저장하지 않고 안내한다.
- 게시물은 `limit=100`으로 요청하고, 응답에 `paging.next`가 없을 때까지 받는다. 같은 커서가 다시 나오면 오류로 멈춘다.
- 공식 문서에 따르면 게시물은 최근 10,000개까지만 받을 수 있고 스토리는 들어 있지 않다.
- `like_count`는 좋아요 수를 숨긴 게시물에서 빠질 수 있다. 응답에 없는 수치는 0이 아니라 NULL로 저장한다.

| 오류 코드 | 안내 |
| --- | --- |
| 102, 190 | 토큰이 올바르지 않거나 취소·만료됨 |
| 10, 200~299 | 권한 부족 |
| 4, 17, 32, 341, 613 | 요청 한도 |
| 1, 2 | 일시적인 문제 |
| 그 밖 | 요청 거절 + 오류 코드 |

### 확인한 문서와 확인하지 못한 것

2026-12-19에 developers.facebook.com의 Unified login 시작하기·인증, IG User, IG User Media, IG Media, Graph API 결과·오류 처리·변경 기록 문서를 확인했다.

- v27.0, 위 엔드포인트와 필드, 페이징 모양(`next`가 없으면 마지막)은 문서에서 확인했다.
- `limit`은 게시물 문서에 나오지 않는다. 100을 받아 준다는 것은 가정이다.
- `caption`은 게시물 문서에 "Facebook Login 방식에서만"이라고 적혀 있다. 통합 로그인에서 오지 않으면 NULL로 저장된다.
- 게시물 문서는 `instagram_basic` 외에 `pages_read_engagement` 또는 `pages_show_list`도 적고 있다. 통합 로그인에서는 필요 없다고 가정했다. 필요하다면 새로 받기에서 권한 오류가 난다.
- 오류 코드 1, 2, 32, 613의 뜻은 확인한 문서에 없어 일반적으로 알려진 뜻을 따랐다.

## 원본 보관

```text
data/raw/api/<YYYY-MM-DD>/<HHMMSS>/     받은 시각(한국 시간)
  account.json                          계정 정보 응답
  media-001.json, media-002.json ...    게시물 응답, 페이지마다 하나
```

- 응답 JSON에서 토큰만 지운 것이다. 줄바꿈과 글자 표기(`\uXXXX` → 한글)는 달라질 수 있지만 값은 같다.
- 모두 받은 뒤에 저장하므로 폴더가 있으면 항상 완전한 한 번의 결과다. 받기나 DB 저장에 실패하면 폴더를 남기지 않는다.
- 같은 초에 두 번 받으면 폴더 이름에 `-2`, `-3`을 붙인다.

## 저장 — 스키마 버전 3

```text
api_syncs          받은 기록. 실패도 한 행
  id               INTEGER PK
  fetched_at       TEXT     받기를 시작한 시각 (UTC ISO 8601)
  ig_user_id       TEXT     IG 계정 ID
  ok               INTEGER  1 성공, 0 실패
  post_count       INTEGER  받은 게시물 수 (실패하면 NULL)
  raw_path         TEXT     data/ 기준 원본 폴더 (실패하면 NULL)
  error            TEXT     실패 이유 (화면 안내와 같은 문장)

account_metrics    계정 수치. 성공한 받기마다 한 행
  sync_id          PK → api_syncs.id
  username         TEXT
  followers_count, follows_count, media_count   INTEGER (응답에 없으면 NULL)

posts              게시물 한 개 = 한 행
  media_id         TEXT PK
  ig_user_id       TEXT
  posted_at        TEXT     올린 시각 (UTC ISO 8601)
  permalink, media_type, caption   TEXT  마지막으로 받은 값
  first_sync_id, last_sync_id      → api_syncs.id

post_metrics       게시물 수치. 받을 때마다 게시물별 한 행
  sync_id          → api_syncs.id
  media_id         → posts.media_id
  like_count, comments_count       INTEGER (응답에 없으면 NULL)
  PK (sync_id, media_id)
```

- 버전 2 DB는 열 때 자동으로 올린다(새 테이블 추가만, 기존 데이터는 그대로).
- 같은 날 여러 번 받아도 된다. 게시물 행은 하나로 유지되고 수치는 받을 때마다 쌓인다.
- 지운 게시물의 행은 남는다. `last_sync_id`가 최근 성공한 받기보다 앞이면 그 뒤로 응답에 나오지 않은 게시물이다.
- 성공한 받기는 한 트랜잭션으로 저장한다.

## 화면

- **설정**: 토큰 저장(연결 확인), 상태(저장 여부·시각·연결된 계정), 토큰 삭제. 삭제는 이 PC의 파일만 지운다.
- **가져오기**: "Graph API 새로 받기" 버튼. 토큰이 없으면 설정 화면으로 안내한다. 받은 기록은 ZIP 기록과 열이 달라 별도 표로 보여준다.
- **수집 완료율** = 최근 ZIP 스냅샷에 저장된 팔로워 아이디 수 ÷ API 팔로워 수. 두 값을 받은 시점이 다르면 차이가 날 수 있다.

## 캡처

`python make_captures.py --step 7`. 앱을 `tests/fixtures/run_fake_app.py`로 띄워 Graph API를 가짜 응답으로 바꾼다.
