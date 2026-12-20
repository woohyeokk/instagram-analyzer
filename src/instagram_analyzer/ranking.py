"""사람별 교류를 세어 기간별 순위를 만든다. 규칙은 docs/ranking-design.md를 따른다.

오늘 날짜, 가중치, 제외 목록은 모두 인자로 받는다. DB는 읽기만 한다.
"""

import sqlite3
from calendar import monthrange
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from instagram_analyzer.compare import list_snapshots
from instagram_analyzer.kst import format_kst, kst_date
from instagram_analyzer.people import People, Person
from instagram_analyzer.relation_view import profile_url
from instagram_analyzer.renames import follow_times

RECEIVED = {"likes_received": "받은 좋아요", "comments_received": "받은 댓글", "tags_received": "태그"}
GIVEN = {"likes_given": "내가 한 좋아요", "comments_given": "내가 한 댓글"}
ITEMS = RECEIVED | GIVEN
DEFAULT_WEIGHTS = {
    "likes_received": 1,
    "comments_received": 2,
    "tags_received": 3,
    "likes_given": 1,
    "comments_given": 2,
}
_ACTIVITY = {"liked_post": "likes_given", "comment": "comments_given"}

MONTHS = {"1M": 1, "3M": 3, "6M": 6, "1Y": 12}
MUTUAL, ONLY_ME, ONLY_THEM, NO_RELATION = "맞팔", "나만 팔로우", "상대만 팔로우", "없음"
NEW = "NEW"
# 변화 열은 크기순으로 정렬되게 숫자로 둔다. NEW는 어떤 상승보다 큰 수로 나타낸다.
NEW_VALUE = 1_000_000

# (사람, 항목, 한국 날짜). 교류 한 번 = 하나
Event = tuple[Person, str, date | None]


@dataclass(frozen=True)
class Period:
    """양 끝 날짜를 모두 포함하는 한국 날짜 구간."""

    start: date
    end: date

    def __str__(self) -> str:
        return f"{self.start} ~ {self.end}"


@dataclass(frozen=True)
class Row:
    rank: int
    previous_rank: int | None  # 앞 구간에 점수가 없었거나 비교하지 않으면 None
    username: str
    old_usernames: tuple[str, ...]
    relation: str
    counts: dict[str, int]  # ITEMS의 key → 값
    score: int

    @property
    def change(self) -> int:
        """앞 구간보다 오른 순위 수. 내려갔으면 음수, 앞 구간에 없었으면 NEW_VALUE."""
        return NEW_VALUE if self.previous_rank is None else self.previous_rank - self.rank

    @property
    def both_ways(self) -> bool:
        return any(self.counts[key] for key in RECEIVED) and any(
            self.counts[key] for key in GIVEN
        )


@dataclass(frozen=True)
class Scope:
    """데이터가 어디까지 있는지. 화면의 안내에 쓴다."""

    pasted_posts: int
    posts: int
    unknown_comments: int  # 작성자를 알 수 없어 세지 못한 댓글
    last_snapshot: str | None  # 기준일
    last_sync: str | None  # 마지막으로 성공한 받기 (UTC)


@dataclass(frozen=True)
class Ranking:
    rows: list[Row]
    compared: bool  # 앞 구간과 비교했는지
    excluded_count: int  # 제외 목록의 사람 수
    # 점수가 있지만 팔로우 관계가 없어 뺀 사람 수. 관계를 알 수 없으면 None이고 rows도 비어 있다.
    unrelated_count: int | None
    scope: Scope


# ---- 기간 ----


def _months_before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def month_periods(today: date, months: int) -> tuple[Period, Period]:
    """기준일까지의 n개월과 바로 앞 n개월."""
    one_day = timedelta(days=1)
    start = _months_before(today, months) + one_day
    before = _months_before(today, months * 2) + one_day
    return Period(start, today), Period(before, start - one_day)


def custom_periods(start: date, end: date) -> tuple[Period, Period]:
    """직접 고른 구간과 바로 앞의 같은 일수."""
    before = start - (end - start) - timedelta(days=1)
    return Period(start, end), Period(before, start - timedelta(days=1))


# ---- 집계 ----


def _received_likes(conn: sqlite3.Connection, people: People) -> Iterator[Event]:
    rows = conn.execute(
        """
        SELECT username, media_id, posted_at FROM post_likers
        JOIN like_pastes ON like_pastes.id = paste_id
        JOIN posts USING (media_id)
        WHERE paste_id IN (SELECT max(id) FROM like_pastes GROUP BY media_id)
        """
    )
    likes = {(people.by_name(name), media_id): time for name, media_id, time in rows}
    for (person, _), time in likes.items():
        yield person, "likes_received", kst_date(time)


def _comments(conn: sqlite3.Connection, people: People) -> tuple[list[Event], int]:
    """(댓글, 작성자의 아이디를 알 수 없는 댓글 수)."""
    events, unknown = [], 0
    for from_id, username, time in conn.execute(
        "SELECT from_id, username, commented_at FROM comments"
    ):
        person = (
            people.by_igsid(from_id) if from_id else people.by_name(username) if username else None
        )
        if person is None or not people.usernames(person):
            unknown += 1
        else:
            events.append((person, "comments_received", kst_date(time)))
    return events, unknown


def _tags(conn: sqlite3.Connection, people: People) -> Iterator[Event]:
    for username, time in conn.execute(
        "SELECT owner_username, posted_at FROM tagged_media WHERE owner_username IS NOT NULL"
    ):
        yield people.by_name(username), "tags_received", kst_date(time)


def _my_activity(conn: sqlite3.Connection, people: People) -> Iterator[Event]:
    rows = conn.execute(
        """
        SELECT username, kind, event_time, url, text FROM my_activity
        JOIN accounts ON accounts.id = account_id WHERE kind IN ('liked_post', 'comment')
        """
    )
    # 집합이라, 아이디 변경 전후로 두 번 저장된 같은 활동은 하나가 된다.
    for person, kind, time, _, _ in {(people.by_name(name), *rest) for name, *rest in rows}:
        yield person, _ACTIVITY[kind], kst_date(time)


def _my_people(conn: sqlite3.Connection, people: People, mine: Iterable[str]) -> set[Person]:
    stored = conn.execute(
        "SELECT username FROM folder_account UNION SELECT username FROM account_metrics"
    )
    return {people.by_name(name) for name in (*mine, *(row[0] for row in stored))}


def _count(events: Iterable[Event], period: Period | None) -> dict[Person, dict[str, int]]:
    """사람 → 항목별 값. 기간이 없으면 날짜를 모르는 기록도 센다."""
    counts: dict[Person, dict[str, int]] = defaultdict(lambda: dict.fromkeys(ITEMS, 0))
    for person, item, day in events:
        if period is None or (day and period.start <= day <= period.end):
            counts[person][item] += 1
    return counts


def _scores(
    counts: dict[Person, dict[str, int]], weights: dict[str, int]
) -> dict[Person, int]:
    """점수가 있는 사람만 돌려준다."""
    scores = {
        person: sum(values[key] * weights[key] for key in ITEMS)
        for person, values in counts.items()
    }
    return {person: score for person, score in scores.items() if score > 0}


def _ranks(scores: dict[Person, int]) -> dict[Person, int]:
    """같은 점수는 같은 순위이고 그만큼 다음 순위를 건너뛴다(1, 1, 3)."""
    first: dict[int, int] = {}
    for position, score in enumerate(sorted(scores.values(), reverse=True), 1):
        first.setdefault(score, position)
    return {person: first[score] for person, score in scores.items()}


def _relations(conn: sqlite3.Connection, people: People) -> Callable[[Person], str] | None:
    """사람 → 최신 스냅샷의 관계를 돌려주는 함수. 스냅샷이나 두 목록 중 하나라도 없으면 None."""
    snapshots = list_snapshots(conn)
    sections = [
        follow_times(conn, snapshots[-1].id, name) if snapshots else None
        for name in ("followers", "following")
    ]
    if None in sections:
        return None
    followers, following = ({people.by_name(name) for name in names} for names in sections)
    labels = {
        (True, True): MUTUAL,
        (False, True): ONLY_ME,
        (True, False): ONLY_THEM,
        (False, False): NO_RELATION,
    }
    return lambda person: labels[person in followers, person in following]


def _scope(conn: sqlite3.Connection, unknown_comments: int) -> Scope:
    def value(sql: str):
        return conn.execute(sql).fetchone()[0]

    snapshots = list_snapshots(conn)
    return Scope(
        value("SELECT count(DISTINCT media_id) FROM like_pastes"),
        value("SELECT count(*) FROM posts"),
        unknown_comments,
        snapshots[-1].date if snapshots else None,
        value("SELECT max(fetched_at) FROM api_syncs WHERE ok"),
    )


def has_interactions(conn: sqlite3.Connection) -> bool:
    """기간이나 사람과 관계없이 집계할 기록이 하나라도 있는지."""
    return bool(
        conn.execute(
            """
            SELECT EXISTS (SELECT 1 FROM post_likers) OR EXISTS (SELECT 1 FROM comments)
                OR EXISTS (SELECT 1 FROM tagged_media)
                OR EXISTS (SELECT 1 FROM my_activity WHERE kind IN ('liked_post', 'comment'))
            """
        ).fetchone()[0]
    )


def load_ranking(
    conn: sqlite3.Connection,
    period: Period | None,
    previous: Period | None,
    weights: dict[str, int],
    excluded: Iterable[str] = (),
    my_usernames: Iterable[str] = (),
) -> Ranking:
    """period의 순위를 previous와 비교한다. period가 None이면 전체, previous가 None이면 비교 없음.

    최신 스냅샷에 팔로우 관계가 있는 사람만 넣는다. 비교 구간도 같은 스냅샷으로 거른다.
    """
    people = People(conn)
    comments, unknown_comments = _comments(conn, people)
    mine = _my_people(conn, people, my_usernames)
    skipped = {people.by_name(name) for name in excluded} - mine
    scope = _scope(conn, unknown_comments)
    relation = _relations(conn, people)
    if relation is None:
        return Ranking([], previous is not None, len(skipped), None, scope)
    events = [
        *_received_likes(conn, people),
        *comments,
        *_tags(conn, people),
        *_my_activity(conn, people),
    ]
    events = [event for event in events if event[0] not in mine and event[0] not in skipped]
    unrelated = [event for event in events if relation(event[0]) == NO_RELATION]
    events = [event for event in events if relation(event[0]) != NO_RELATION]
    unrelated_people = _scores(_count(unrelated, period), weights).keys()
    if previous:
        unrelated_people |= _scores(_count(unrelated, previous), weights).keys()

    counts = _count(events, period)
    scores = _scores(counts, weights)
    previous_ranks = _ranks(_scores(_count(events, previous), weights)) if previous else {}
    rows = []
    for person, rank in _ranks(scores).items():
        username, *old = people.usernames(person)
        rows.append(
            Row(
                rank,
                previous_ranks.get(person),
                username,
                tuple(old),
                relation(person),
                counts[person],
                scores[person],
            )
        )
    rows.sort(key=lambda row: (row.rank, row.username))
    return Ranking(rows, previous is not None, len(skipped), len(unrelated_people), scope)


# ---- 화면에 보일 문장과 표 ----


def change_label(change: int) -> str:
    if change == NEW_VALUE:
        return NEW
    return "–" if change == 0 else f"{'▲' if change > 0 else '▼'}{abs(change)}"


def scope_lines(scope: Scope) -> list[str]:
    lines = [
        f"받은 좋아요는 붙여넣은 게시물 {scope.pasted_posts:,}개 / "
        f"전체 게시물 {scope.posts:,}개만 반영",
        "받은 좋아요와 태그는 게시물을 올린 날짜로 기간을 나눔",
        f"마지막 ZIP 기준일: {scope.last_snapshot or '없음'}",
        f"마지막 Graph API 받은 시각: {format_kst(scope.last_sync) or '없음'}"
        + (" (한국 시간)" if scope.last_sync else ""),
    ]
    if scope.unknown_comments:
        lines.append(f"작성자를 알 수 없는 댓글 {scope.unknown_comments:,}개는 세지 않음")
    return lines


def ranking_table(ranking: Ranking, search: str = "") -> dict[str, list]:
    """표의 열. 숫자 열은 정렬할 수 있게 숫자로 두고(변화는 change_label로 표시), 검색은 이전 아이디도 찾는다."""
    needle = search.strip().removeprefix("@").lower()
    rows = [
        row
        for row in ranking.rows
        if any(needle in name for name in (row.username, *row.old_usernames))
    ]
    table: dict[str, list] = {"순위": [row.rank for row in rows]}
    if ranking.compared:
        table["변화"] = [row.change for row in rows]
    table["아이디"] = [profile_url(row.username) for row in rows]
    table["관계"] = [row.relation for row in rows]
    for key, label in ITEMS.items():
        table[label] = [row.counts[key] for row in rows]
    table["종합 점수"] = [row.score for row in rows]
    table["양방향"] = ["✓" if row.both_ways else "" for row in rows]
    if any(row.old_usernames for row in ranking.rows):
        table["이전 아이디"] = [", ".join(row.old_usernames) for row in rows]
    return table
