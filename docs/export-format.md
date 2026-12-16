# 인스타그램 내보내기 파일 구조 (실제 파일로 확인한 내용)

확인 기준: 2026-12-14에 요청한 "내 정보 다운로드" ZIP (JSON 형식, 항목: 팔로워 및 팔로잉, 좋아요, 댓글).
아래 예시의 아이디·이름·주소는 모두 가짜 값이다. 실제 값은 이 문서와 저장소에 남기지 않는다.

## ZIP 안의 파일

```
connections/followers_and_following/
  followers_1.json                  팔로워 (많으면 followers_2.json … 로 나뉠 수 있음)
  following.json                    팔로잉
  recently_unfollowed_profiles.json 최근 내가 언팔로우한 계정
  pending_follow_requests.json      내가 보낸 팔로우 요청 중 대기 중인 것
  recent_follow_requests.json       최근 보낸 팔로우 요청
  removed_suggestions.json          추천에서 지운 계정
  blocked_profiles.json             차단한 계정
your_instagram_activity/
  likes/liked_posts.json            내가 좋아요를 누른 게시물
  likes/liked_comments.json         내가 좋아요를 누른 댓글
  comments/post_comments_1.json     내가 쓴 댓글
```

요청한 항목, 계정 상태, 시점에 따라 파일이 없을 수 있다. 없는 파일은 오류 없이 건너뛴다.

## 공통 규칙

- **글자 깨짐**: 한글·이모지는 UTF-8 바이트를 latin-1 글자로 잘못 저장한 형태다. 예: 라벨 `"이름"`이 `"ì\u009d´ë¦\u0084"`로 들어 있다. 문자열마다 `s.encode("latin-1").decode("utf-8")`로 복원한다. 복원에 실패하면 원래 문자열을 그대로 쓴다.
- **시각**: `timestamp`는 Unix 초(UTC). 화면에는 한국 시간(UTC+9)으로 보여준다.
- **고유 ID 없음**: 어느 파일에도 계정의 숫자 고유 ID는 없다. 아이디(사용자 이름)만 있다.
- **항목이 하나일 때 형태가 다를 수 있음**: `liked_posts.json`, `post_comments_1.json`은 이번 파일에서 항목이 하나라 목록이 아닌 객체 하나로 들어 있었다. 목록과 객체를 둘 다 처리한다.
- 빈 문자열 값이 많다(특히 `URL` 라벨). 빈 값은 없는 값으로 다룬다.

## 팔로워 — `followers_1.json`

최상위가 **목록**이다. 아이디는 `value`에 있다. `title`은 빈 문자열.

```json
[
  {
    "title": "",
    "media_list_data": [],
    "string_list_data": [
      {"href": "https://www.instagram.com/example_user01", "value": "example_user01", "timestamp": 1765000000}
    ]
  }
]
```

## 팔로잉 — `following.json`

최상위가 `relationships_following` 키를 가진 **객체**다. 아이디는 `title`에 있고 `value`가 **없다**. 주소에 `/_u/`가 붙는다.

```json
{
  "relationships_following": [
    {
      "title": "example_user02",
      "string_list_data": [
        {"href": "https://www.instagram.com/_u/example_user02", "timestamp": 1765000000}
      ]
    }
  ]
}
```

→ 팔로워와 팔로잉의 아이디 위치가 다르다. 아이디는 `value` → `title` → `href` 끝부분 순서로 찾는다.

## 라벨 목록 형식 — 최근 언팔로우, 팔로우 요청, 추천 제거, 차단

`recently_unfollowed_profiles.json`, `pending_follow_requests.json`, `recent_follow_requests.json`, `removed_suggestions.json`, `blocked_profiles.json`

최상위가 **목록**이고, 각 항목의 `label_values`에 라벨과 값이 짝으로 들어 있다(라벨은 위 글자 깨짐 상태).

```json
[
  {
    "timestamp": 1765000000,
    "media": [],
    "label_values": [
      {"label": "URL", "value": ""},
      {"label": "이름", "value": "예시 이름"},
      {"label": "사용자 이름", "value": "example_user03"}
    ]
  }
]
```

아이디는 `사용자 이름` 라벨의 값. `URL`은 대부분 비어 있다.

## 내가 누른 좋아요 — `liked_posts.json`

항목 하나가 다음 모양이었다. 게시물 주소는 `URL` 라벨의 `href`, 게시물 주인 아이디는 `title`이 `소유자`인 항목 안쪽 `dict`의 `사용자 이름` 라벨에 있다. 나머지 `title` 값의 의미는 아직 확인하지 않았으므로 저장만 하고 해석하지 않는다.

```json
{
  "timestamp": 1765000000,
  "media": [],
  "label_values": [
    {"label": "URL", "value": "https://www.instagram.com/p/EXAMPLE/", "href": "https://www.instagram.com/p/EXAMPLE/"},
    {"dict": [], "title": "(확인 안 됨)"},
    {"title": "소유자", "dict": [
      {"title": "", "dict": [
        {"label": "URL", "value": ""},
        {"label": "이름", "value": "예시 이름"},
        {"label": "사용자 이름", "value": "example_user04"}
      ]}
    ]},
    {"dict": [], "title": "(확인 안 됨)"}
  ]
}
```

## 내가 쓴 댓글 — `post_comments_1.json`

```json
{
  "media_list_data": [{"uri": ""}],
  "string_map_data": {
    "Comment": {"value": "댓글 내용"},
    "Media Owner": {"value": "example_user05"},
    "Time": {"timestamp": 1765000000}
  }
}
```

게시물 주소는 들어 있지 않고(`uri`가 빈 값), 게시물 주인 아이디만 있다.

## 내가 좋아요를 누른 댓글 — `liked_comments.json`

```json
{
  "likes_comment_likes": [
    {"title": "example_user06", "string_list_data": [{"href": "https://www.instagram.com/...", "value": "(확인 안 됨)", "timestamp": 1765000000}]}
  ]
}
```

`title`은 댓글 주인 아이디로 보이지만 확인되지 않았다. `value`의 의미도 확인 전이다. 지금은 저장만 한다.
