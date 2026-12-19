"""지표 화면의 숫자: ZIP 추이, API 추이, ZIP·API 비교, 게시물 반응. 규칙은 docs/screen-design.md를 따른다.

DB는 읽기만 한다. 없는 값은 None으로 두어 0과 구분한다.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from instagram_analyzer.compare import get_changes, get_relations, list_snapshots
from instagram_analyzer.kst import kst_date, to_kst
from instagram_analyzer.ranking import MONTHS, Period, month_periods
from instagram_analyzer.relation_view import UNAVAILABLE, snapshot_labels
from instagram_analyzer.renames import follow_times

ALL = "전체"
PERIODS = (ALL, *MONTHS)
FOLLOWERS, FOLLOWING, MUTUAL, POSTS = "팔로워", "팔로잉", "맞팔", "게시물"
LIKES, COMMENTS = "좋아요", "댓글"
NO_PREVIOUS = "–"  # 앞 스냅샷이 없는 첫 줄
UNKNOWN = "알 수 없음"

ChartRows = list[dict[str, object]]  # 그래프용. 한 줄이 점이나 막대 하나


@dataclass(frozen=True)
class Counts:
    """팔로워·팔로잉·맞팔 수. None은 ZIP에 파일이 없어 알 수 없음."""

    followers: int | None
    following: int | None
    mutual: int | None


@dataclass(frozen=True)
class SnapshotPoint:
    """스냅샷 하나의 수와 직전 스냅샷에서 달라진 수."""

    day: date  # 기준일
    label: str  # 기준일. 같은 날 스냅샷이 여럿이면 번호가 붙는다
    counts: Counts
    previous: Counts | None  # 직전 스냅샷. 첫 스냅샷이면 None
    new_followers: int | None = None
    lost_followers: int | None = None


@dataclass(frozen=True)
class ApiPoint:
    """한국 날짜 하나의 마지막 성공 기록."""

    day: date
    followers: int | None
    following: int | None
    posts: int | None


@dataclass(frozen=True)
class Comparison:
    """최신 스냅샷과 그 기준일에 가장 가까운 API 기록."""

    zip_day: date
    api_day: date
    followers: tuple[int | None, int | None]  # (ZIP, API)
    following: tuple[int | None, int | None]

    @property
    def same_day(self) -> bool:
        return self.zip_day == self.api_day


@dataclass(frozen=True)
class Post:
    """게시물 하나와 가장 최근에 받은 수. 수를 주지 않았으면(좋아요 숨김 등) None."""

    media_id: str
    label: str  # 게시 날짜 + 번호
    likes: int | None
    comments: int | None
    in_last_sync: bool  # 마지막으로 성공한 받기에 나왔는지


def period_for(choice: str, today: date) -> Period | None:
    """고른 기간. 전체는 None. 개월 계산은 랭킹 화면과 같다."""
    return None if choice == ALL else month_periods(today, MONTHS[choice])[0]


def within[T: (SnapshotPoint, ApiPoint)](points: Iterable[T], period: Period | None) -> list[T]:
    return [p for p in points if period is None or period.start <= p.day <= period.end]


# ---- ① ZIP ----


def _size(names) -> int | None:
    return None if names is None else len(names)


def _counts(conn: sqlite3.Connection, import_id: int) -> Counts:
    """관계 화면의 위쪽 숫자와 같은 함수로 센다(relation_view._summary)."""
    return Counts(
        _size(follow_times(conn, import_id, "followers")),
        _size(follow_times(conn, import_id, "following")),
        _size(get_relations(conn, import_id).mutual),
    )


def load_snapshot_points(conn: sqlite3.Connection) -> list[SnapshotPoint]:
    """모든 스냅샷. 오래된 것부터.

    기간을 자르기 전에 변화를 계산하므로, 기간의 첫 줄도 기간 밖의 직전 스냅샷과 비교한 값이다.
    """
    snapshots = list_snapshots(conn)
    labels = snapshot_labels(snapshots)
    points: list[SnapshotPoint] = []
    for i, snapshot in enumerate(snapshots):
        new = lost = None
        if i:
            changes = get_changes(conn, snapshots[i - 1].id, snapshot.id)
            new, lost = _size(changes.new_followers), _size(changes.lost_followers)
        points.append(
            SnapshotPoint(
                date.fromisoformat(snapshot.date),
                labels[snapshot.id],
                _counts(conn, snapshot.id),
                points[-1].counts if points else None,
                new,
                lost,
            )
        )
    return points


def _people(count: int | None) -> str:
    return UNAVAILABLE if count is None else f"{count:,}"


def _difference(now: int | None, before: int | None) -> str:
    if now is None or before is None:
        return UNAVAILABLE
    return f"{now - before:+,}" if now != before else "0"


def snapshot_table(points: list[SnapshotPoint]) -> dict[str, list[str]]:
    """표의 열. 오래된 것부터."""
    fields = {FOLLOWERS: "followers", FOLLOWING: "following", MUTUAL: "mutual"}
    table = {"기준일": [p.label for p in points]}
    for label, name in fields.items():
        table[label] = [_people(getattr(p.counts, name)) for p in points]
    for label, name in fields.items():
        table[f"{label} 증감"] = [
            _difference(getattr(p.counts, name), getattr(p.previous, name))
            if p.previous
            else NO_PREVIOUS
            for p in points
        ]
    for label, name in (("새 팔로워", "new_followers"), ("사라진 팔로워", "lost_followers")):
        table[label] = [_people(getattr(p, name)) if p.previous else NO_PREVIOUS for p in points]
    return table


def _rows(day: date | datetime, values: dict[str, int | None]) -> ChartRows:
    """값을 모르는 점은 그리지 않는다."""
    return [
        {"날짜": day, "구분": name, "수": value}
        for name, value in values.items()
        if value is not None
    ]


def snapshot_rows(points: list[SnapshotPoint]) -> ChartRows:
    """같은 기준일에 스냅샷이 여럿이면 선이 세로로 꺾이지 않게 마지막 것만 그린다."""
    last = {p.day: p.counts for p in points}
    return [
        row
        for day, c in last.items()
        for row in _rows(
            day, {FOLLOWERS: c.followers, FOLLOWING: c.following, MUTUAL: c.mutual}
        )
    ]


# ---- ② API ----


def load_api_points(conn: sqlite3.Connection) -> list[ApiPoint]:
    """한국 날짜마다 마지막으로 성공한 기록. 오래된 것부터."""
    rows = conn.execute(
        """
        SELECT fetched_at, followers_count, follows_count, media_count
        FROM api_syncs JOIN account_metrics ON sync_id = api_syncs.id
        WHERE ok ORDER BY fetched_at, api_syncs.id
        """
    )
    days = {(day := kst_date(time)): ApiPoint(day, *counts) for time, *counts in rows}
    return list(days.values())


def follow_rows(points: list[ApiPoint]) -> ChartRows:
    return [
        row
        for p in points
        for row in _rows(p.day, {FOLLOWERS: p.followers, FOLLOWING: p.following})
    ]


def post_count_rows(points: list[ApiPoint]) -> ChartRows:
    return [row for p in points for row in _rows(p.day, {POSTS: p.posts})]


# ---- ③ ZIP과 API 비교 ----


def nearest(points: list[ApiPoint], day: date) -> ApiPoint | None:
    """날짜 차이가 가장 작은 기록. 앞뒤로 같은 만큼 떨어져 있으면 나중 것."""
    return min(points, key=lambda p: (abs(p.day - day), -p.day.toordinal()), default=None)


def compare_sources(
    snapshots: list[SnapshotPoint], api_points: list[ApiPoint]
) -> Comparison | None:
    """기간을 자르지 않은 목록을 받는다. 어느 한쪽이 없으면 None."""
    if not snapshots or not api_points:
        return None
    latest = snapshots[-1]
    api = nearest(api_points, latest.day)
    return Comparison(
        latest.day,
        api.day,
        (latest.counts.followers, api.followers),
        (latest.counts.following, api.following),
    )


def comparison_text(values: tuple[int | None, int | None]) -> tuple[str, str]:
    """("ZIP N명 / API M명", 차이)."""
    zip_text, api_text = (UNKNOWN if n is None else f"{n:,}명" for n in values)
    difference = UNKNOWN
    if None not in values:
        gap = values[0] - values[1]
        more = "ZIP이" if gap > 0 else "API가"
        difference = f"{more} {abs(gap):,}명 많음" if gap else "같음"
    return f"ZIP {zip_text} / API {api_text}", difference


# ---- ④ 게시물 반응 ----


def load_posts(conn: sqlite3.Connection) -> list[Post]:
    """게시물마다 가장 최근에 받은 수. 먼저 올린 것부터이고, 번호도 그 순서로 붙인다."""
    last_sync = conn.execute("SELECT max(id) FROM api_syncs WHERE ok").fetchone()[0]
    rows = conn.execute(
        """
        SELECT media_id, posted_at, like_count, comments_count, sync_id
        FROM posts JOIN post_metrics USING (media_id)
        WHERE (media_id, sync_id) IN
              (SELECT media_id, max(sync_id) FROM post_metrics GROUP BY media_id)
        ORDER BY posted_at IS NULL, posted_at, media_id
        """
    )
    return [
        Post(
            media_id,
            f"{kst_date(posted_at) or '날짜 모름'} #{number}",
            likes,
            comments,
            sync_id == last_sync,
        )
        for number, (media_id, posted_at, likes, comments, sync_id) in enumerate(rows, 1)
    ]


def post_history(conn: sqlite3.Connection, media_id: str) -> ChartRows:
    """게시물 하나의 받은 기록별 수. 같은 날 여러 번 받은 것도 모두 나온다."""
    return [
        row
        for time, likes, comments in conn.execute(
            """
            SELECT fetched_at, like_count, comments_count
            FROM post_metrics JOIN api_syncs ON api_syncs.id = sync_id
            WHERE media_id = ? AND ok ORDER BY fetched_at, sync_id
            """,
            (media_id,),
        )
        # 그래프가 시간대를 다시 바꾸지 않게 한국 시각만 남긴다
        for row in _rows(
            to_kst(time).replace(tzinfo=None), {LIKES: likes, COMMENTS: comments}
        )
    ]
