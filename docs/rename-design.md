# 아이디 변경 후보 설계 (5단계)

내보내기 파일에는 계정 고유 번호가 없고 아이디만 있다. 그래서 누군가 아이디를 바꾸면 비교 결과에 **"사라진 계정 1명 + 새 계정 1명"**으로 나타난다. 이번 단계에서는 이런 쌍을 **후보**로 찾아 보여주고, 사용자가 확인해서 **확정**한 것만 같은 사람으로 다룬다. 자동으로 같은 사람이라고 단정하지 않는다.

## 후보를 찾는 규칙

두 스냅샷(이전 → 이후)의 같은 섹션(`followers` 또는 `following`)에서:

1. 사라진 계정 = 이전에만 있는 아이디, 새 계정 = 이후에만 있는 아이디
2. 사라진 계정과 새 계정의 **팔로우 시각(`event_time`)이 정확히 같으면** 후보 쌍으로 묶는다.
   - 근거(가정): 아이디만 바꾸면 팔로우 관계는 그대로라서 팔로우한 시각도 그대로일 것이다. **실제 사례로 아직 확인하지 않은 가정**이므로, 문서·화면·글에서 "후보"라고만 부른다.
3. 같은 시각에 사라진 계정이나 새 계정이 **여러 개**면(한 번에 여러 명을 팔로우한 경우 등) 어느 쪽과 짝인지 알 수 없다. 이 경우는 쌍을 만들지 않고 **"모호함"**으로 따로 센다.
4. `event_time`이 없는 항목은 후보를 만들지 않는다.
5. 같은 두 아이디가 `followers`와 `following` 양쪽에서 모두 후보가 되면 근거로 둘 다 기록한다(더 믿을 만한 후보).

후보를 계산할 수 없는 경우(한쪽 스냅샷에 섹션이 없음)는 4단계처럼 "비교 불가"다.

## 저장 — 스키마 버전 2

```text
username_links     아이디 변경 후보와 사용자 결정
  id               INTEGER PK
  old_account_id   → accounts.id   (이전 아이디)
  new_account_id   → accounts.id   (이후 아이디)
  status           TEXT  candidate | confirmed | rejected
  found_at         TEXT  처음 후보로 찾은 시각 (UTC ISO 8601)
  decided_at       TEXT  확정·거절한 시각 (없으면 NULL)
  UNIQUE (old_account_id, new_account_id)

username_link_evidence   후보가 된 근거 (여러 개일 수 있음)
  link_id          → username_links.id
  section          TEXT  followers | following
  before_import_id → imports.id
  after_import_id  → imports.id
  event_time       TEXT
  PK (link_id, section, before_import_id, after_import_id)
```

- 스키마 버전 1인 DB는 열 때 자동으로 버전 2로 올린다(새 테이블 생성만, 기존 데이터는 그대로).
- 후보 찾기를 여러 번 실행해도 같은 쌍은 한 번만 저장한다. 이미 `confirmed`/`rejected`인 쌍은 상태를 바꾸지 않는다.
- 댓글 작성자의 아이디 변경은 여기에 넣지 않는다. IGSID로 확정되므로 `commenter_usernames`에서 `renames.igsid_renames()`로 따로 구한다(`docs/api-design.md`).
- `accounts` 행은 합치지 않는다. 같은 사람 여부는 `username_links`의 `confirmed`로만 판단한다. 나중에 Graph API의 고유 ID(IGSID)로 확정할 수 있게 하기 위해서다.

## 비교 결과에 반영

`compare.get_changes`의 결과에 다음을 더한다.

- `renamed`: 확정된 아이디 변경 쌍 (이전 아이디, 이후 아이디)
- `rename_candidates`: 아직 결정하지 않은 후보 쌍
- `ambiguous_renames`: 모호해서 쌍을 만들지 않은 수

그리고 **확정된 쌍은 새 팔로워·사라진 팔로워(또는 새 팔로잉·내가 언팔로우한 계정)에서 뺀다.** 후보와 거절된 쌍은 빼지 않는다(확인 전에는 원래 결과를 유지).

## 명령

`rename_candidates.py`

- 인자 없이: 최근 두 스냅샷에서 후보를 찾아 저장하고, 결정하지 않은 후보 **목록**을 번호와 함께 보여준다(이전 아이디 → 이후 아이디, 근거 섹션). 사용자가 직접 프로필을 확인할 수 있게 두 프로필 주소도 보여준다.
- `--count`: 목록 없이 후보 수, 모호함 수, 확정·거절 수만 출력한다.
- `confirm <번호>` / `reject <번호>`: 후보를 확정하거나 거절한다.

이 명령은 사용자가 자기 PC에서 자기 데이터를 확인하는 도구라 아이디를 출력한다. 단, **개발·테스트 중에 실제 데이터로 실행할 때는 `--count`만 쓴다.** 목록 출력은 가짜 데이터로만 확인한다.

`compare_snapshots.py`의 변화 출력에 "아이디 변경 확정 N쌍, 후보 N쌍(모호함 N)" 줄을 더한다(인원수만).

## 테스트 (가짜 데이터)

- 팔로우 시각이 같은 사라진 계정·새 계정 → 후보 1쌍
- 같은 시각이 여럿 → 모호함, 쌍 없음
- 팔로워·팔로잉 양쪽에서 같은 쌍 → 후보 1개, 근거 2개
- 다시 실행해도 중복 저장 없음, 확정·거절 상태 유지
- 확정하면 새 팔로워·사라진 팔로워에서 빠지고 `renamed`에 나옴. 후보·거절은 그대로
- 섹션이 빠진 스냅샷 → 비교 불가
- 스키마 버전 1 DB를 열면 버전 2로 올라가고 기존 데이터가 그대로

## 이번 단계에서 하지 않는 것

- 내가 한 교류(`my_activity`)의 아이디 변경 중복 처리 → 10단계에서 집계할 때 확정 쌍을 이용해 합친다(`docs/ranking-design.md`)
- 화면에서 확정·거절하기 → 6단계(관계 화면)
