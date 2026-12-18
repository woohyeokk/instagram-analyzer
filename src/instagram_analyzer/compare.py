"""DB에 저장된 스냅샷(imports)으로 팔로우 관계와 변화를 계산한다.

결과는 아이디의 집합이다. 계산에 필요한 섹션이 스냅샷에 없으면(ZIP에 파일이 없었으면)
빈 집합이 아니라 None을 돌려준다. None은 "비교 불가"이고 0명과 다르다.
"""

import sqlite3
from dataclasses import dataclass, field

from instagram_analyzer import renames
from instagram_analyzer.renames import Pair

Usernames = frozenset[str]
Pairs = frozenset[Pair]


class SnapshotNotFoundError(Exception):
    """요청한 번호의 스냅샷이 DB에 없을 때 발생한다."""


@dataclass(frozen=True)
class Snapshot:
    id: int  # imports.id
    date: str  # 기준일 YYYY-MM-DD


@dataclass(frozen=True)
class Relations:
    """스냅샷 하나의 팔로우 관계. None은 비교 불가."""

    not_following_me: Usernames | None  # 내가 팔로우하지만 나를 팔로우하지 않음
    not_followed_by_me: Usernames | None  # 나를 팔로우하지만 내가 팔로우하지 않음
    mutual: Usernames | None  # 맞팔


@dataclass(frozen=True)
class Changes:
    """두 스냅샷 사이의 변화. None은 비교 불가.

    두 시점의 목록만 비교하므로, 그 사이에 나갔다가 다시 들어온 계정은 나오지 않는다.
    """

    new_followers: Usernames | None
    new_following: Usernames | None
    # 언팔로우·계정 삭제·비활성화·아이디 변경을 구분할 수 없다.
    lost_followers: Usernames | None
    # 이전 팔로잉에 있고 이후 팔로잉에 없는 계정
    unfollowed: Usernames | None
    # unfollowed 중 이후 스냅샷의 recently_unfollowed에도 있는 계정(표시용).
    # unfollowed를 계산할 수 없거나 recently_unfollowed가 없으면 None
    unfollowed_in_recent: Usernames | None
    # 아이디 변경(docs/rename-design.md). 팔로워·팔로잉 둘 다 비교 불가일 때만 None.
    # 확정된 쌍(이전 아이디, 이후 아이디). 위 네 결과에서 이미 뺐다
    renamed: Pairs | None = field(default=frozenset())
    # 확정·거절하지 않은 후보 쌍. 위 결과에서 빼지 않는다
    rename_candidates: Pairs | None = field(default=frozenset())
    # 같은 시각에 사라진·새 계정이 여럿이라 쌍을 만들지 않은 시각 수
    ambiguous_renames: int | None = 0


def list_snapshots(conn: sqlite3.Connection) -> list[Snapshot]:
    """스냅샷을 오래된 것부터 돌려준다. 기준일이 같으면 가져온 순서를 따른다."""
    rows = conn.execute(
        "SELECT id, snapshot_date FROM imports ORDER BY snapshot_date, id"
    )
    return [Snapshot(*row) for row in rows]


def _require_snapshot(conn: sqlite3.Connection, import_id: int) -> None:
    if not conn.execute("SELECT 1 FROM imports WHERE id = ?", (import_id,)).fetchone():
        raise SnapshotNotFoundError(f"스냅샷이 없습니다: {import_id}")


def _usernames(
    conn: sqlite3.Connection, import_id: int, section: str
) -> Usernames | None:
    """섹션의 아이디 집합. 스냅샷에 섹션이 없으면 None."""
    key = (import_id, section)
    if not conn.execute(
        "SELECT 1 FROM sections WHERE import_id = ? AND section = ?", key
    ).fetchone():
        return None
    rows = conn.execute(
        """
        SELECT username FROM relation_items
        JOIN accounts ON accounts.id = account_id
        WHERE import_id = ? AND section = ?
        """,
        key,
    )
    return frozenset(username for (username,) in rows)


def _minus(left: Usernames | None, right: Usernames | None) -> Usernames | None:
    return None if left is None or right is None else left - right


def _both(left: Usernames | None, right: Usernames | None) -> Usernames | None:
    return None if left is None or right is None else left & right


def get_relations(conn: sqlite3.Connection, import_id: int) -> Relations:
    """스냅샷 하나의 맞팔과 한쪽만 팔로우하는 계정을 계산한다."""
    _require_snapshot(conn, import_id)
    followers = _usernames(conn, import_id, "followers")
    following = _usernames(conn, import_id, "following")
    return Relations(
        not_following_me=_minus(following, followers),
        not_followed_by_me=_minus(followers, following),
        mutual=_both(followers, following),
    )


def get_changes(conn: sqlite3.Connection, before_id: int, after_id: int) -> Changes:
    """이전 스냅샷에서 이후 스냅샷으로 오면서 달라진 계정을 계산한다."""
    _require_snapshot(conn, before_id)
    _require_snapshot(conn, after_id)
    old_followers = _usernames(conn, before_id, "followers")
    new_followers = _usernames(conn, after_id, "followers")
    old_following = _usernames(conn, before_id, "following")
    new_following = _usernames(conn, after_id, "following")
    found = renames.scan(conn, before_id, after_id)
    saved = renames.statuses(conn)
    confirmed = [pair for pair, status in saved.items() if status == "confirmed"]

    # 확정된 쌍은 사라진 쪽과 새 쪽에서 함께 뺀다. 확정은 같은 사람이라는 사용자 판단이므로
    # 이번 비교의 팔로우 시각이 다르거나 후보로 찾은 섹션이 아니어도 뺀다.
    renamed: set[Pair] = set()
    gained_followers, lost_followers = _without_renamed(
        _minus(new_followers, old_followers),
        _minus(old_followers, new_followers),
        confirmed,
        renamed,
    )
    gained_following, unfollowed = _without_renamed(
        _minus(new_following, old_following),
        _minus(old_following, new_following),
        confirmed,
        renamed,
    )
    available = found.available
    return Changes(
        new_followers=gained_followers,
        new_following=gained_following,
        lost_followers=lost_followers,
        unfollowed=unfollowed,
        unfollowed_in_recent=_both(
            unfollowed, _usernames(conn, after_id, "recently_unfollowed")
        ),
        renamed=frozenset(renamed) if available else None,
        rename_candidates=(
            frozenset(
                pair
                for pair in found.pairs
                if saved.get(pair, "candidate") == "candidate"
            )
            if available
            else None
        ),
        ambiguous_renames=found.ambiguous,
    )


def _without_renamed(
    gained: Usernames | None,
    lost: Usernames | None,
    confirmed: list[Pair],
    renamed: set[Pair],
) -> tuple[Usernames | None, Usernames | None]:
    """확정된 쌍 중 이전 아이디가 lost에, 이후 아이디가 gained에 있는 것을 뺀다."""
    if gained is None or lost is None:
        return gained, lost
    remaining_gained, remaining_lost = set(gained), set(lost)
    for old, new in confirmed:
        if old in remaining_lost and new in remaining_gained:
            remaining_lost.remove(old)
            remaining_gained.remove(new)
            renamed.add((old, new))
    return frozenset(remaining_gained), frozenset(remaining_lost)
