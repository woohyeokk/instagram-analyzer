"""아이디 변경 후보를 찾고 저장한다. 규칙은 docs/rename-design.md를 따른다.

내보내기에는 계정 고유 번호가 없어서, 아이디를 바꾼 계정은 "사라진 계정 + 새 계정"으로 보인다.
두 스냅샷 사이에서 사라진 계정과 새 계정의 팔로우 시각이 정확히 같으면 후보로 묶는다.
이것은 확인하지 않은 가정에 기댄 추측이라, 사용자가 확정한 쌍만 같은 사람으로 다룬다.
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from instagram_analyzer.db import transaction

# 후보를 찾는 섹션 → 화면에 보일 이름
SECTIONS = {"followers": "팔로워", "following": "팔로잉"}
STATUSES = ("candidate", "confirmed", "rejected")

Pair = tuple[str, str]  # (이전 아이디, 이후 아이디)


class LinkNotFoundError(Exception):
    """요청한 번호의 후보가 DB에 없을 때 발생한다."""


@dataclass(frozen=True)
class SectionScan:
    """섹션 하나에서 찾은 결과."""

    pairs: dict[Pair, str]  # 후보 쌍 → 같은 팔로우 시각
    ambiguous: int  # 같은 시각에 사라진·새 계정이 여럿이라 쌍을 만들지 않은 시각 수


@dataclass(frozen=True)
class Scan:
    """두 스냅샷 비교 결과. 섹션 값이 None이면 그 섹션은 비교 불가."""

    sections: dict[str, SectionScan | None]

    @property
    def available(self) -> bool:
        return any(scan is not None for scan in self.sections.values())

    @property
    def pairs(self) -> frozenset[Pair]:
        """모든 섹션의 후보 쌍. 양쪽 섹션에서 같은 쌍이 나와도 한 번만 센다."""
        return frozenset(
            pair for scan in self.sections.values() if scan for pair in scan.pairs
        )

    @property
    def ambiguous(self) -> int | None:
        if not self.available:
            return None
        return sum(scan.ambiguous for scan in self.sections.values() if scan)


@dataclass(frozen=True)
class Link:
    """저장된 후보 하나. id가 명령에서 쓰는 번호다."""

    id: int
    old: str
    new: str
    status: str
    sections: tuple[str, ...]  # 근거가 된 섹션 (SECTIONS 순서)


def follow_times(
    conn: sqlite3.Connection, import_id: int, section: str
) -> dict[str, str | None] | None:
    """섹션의 아이디 → 팔로우 시각. 스냅샷에 섹션이 없으면 None."""
    key = (import_id, section)
    if not conn.execute(
        "SELECT 1 FROM sections WHERE import_id = ? AND section = ?", key
    ).fetchone():
        return None
    rows = conn.execute(
        """
        SELECT username, event_time FROM relation_items
        JOIN accounts ON accounts.id = account_id
        WHERE import_id = ? AND section = ?
        """,
        key,
    )
    return dict(rows.fetchall())


def _scan_section(
    before: dict[str, str | None], after: dict[str, str | None]
) -> SectionScan:
    gone: dict[str, list[str]] = defaultdict(list)
    for name in before.keys() - after.keys():
        if before[name] is not None:  # 시각이 없으면 후보를 만들지 않는다
            gone[before[name]].append(name)
    came: dict[str, list[str]] = defaultdict(list)
    for name in after.keys() - before.keys():
        if after[name] is not None:
            came[after[name]].append(name)

    pairs: dict[Pair, str] = {}
    ambiguous = 0
    for time in gone.keys() & came.keys():
        if len(gone[time]) == 1 and len(came[time]) == 1:
            pairs[(gone[time][0], came[time][0])] = time
        else:
            ambiguous += 1
    return SectionScan(pairs, ambiguous)


def scan(conn: sqlite3.Connection, before_id: int, after_id: int) -> Scan:
    """두 스냅샷에서 후보를 찾는다. DB에 저장하지 않는다."""
    sections: dict[str, SectionScan | None] = {}
    for section in SECTIONS:
        before = follow_times(conn, before_id, section)
        after = follow_times(conn, after_id, section)
        sections[section] = (
            None if before is None or after is None else _scan_section(before, after)
        )
    return Scan(sections)


def _account_id(conn: sqlite3.Connection, username: str) -> int:
    return conn.execute(
        "SELECT id FROM accounts WHERE username = ?", (username,)
    ).fetchone()[0]


def save_candidates(
    conn: sqlite3.Connection, before_id: int, after_id: int, now: datetime
) -> Scan:
    """후보를 찾아 저장한다. 이미 있는 쌍은 근거만 더하고 상태는 바꾸지 않는다."""
    result = scan(conn, before_id, after_id)
    found_at = now.astimezone(UTC).isoformat(timespec="seconds")
    with transaction(conn):
        for section, section_scan in result.sections.items():
            if section_scan is None:
                continue
            for (old, new), time in sorted(section_scan.pairs.items()):
                old_id, new_id = _account_id(conn, old), _account_id(conn, new)
                conn.execute(
                    """
                    INSERT INTO username_links (old_account_id, new_account_id, found_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT DO NOTHING
                    """,
                    (old_id, new_id, found_at),
                )
                (link_id,) = conn.execute(
                    """
                    SELECT id FROM username_links
                    WHERE old_account_id = ? AND new_account_id = ?
                    """,
                    (old_id, new_id),
                ).fetchone()
                conn.execute(
                    """
                    INSERT INTO username_link_evidence
                        (link_id, section, before_import_id, after_import_id, event_time)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT DO NOTHING
                    """,
                    (link_id, section, before_id, after_id, time),
                )
    return result


def list_links(conn: sqlite3.Connection, status: str | None = None) -> list[Link]:
    """저장된 후보를 번호 순서로 돌려준다. status를 주면 그 상태만."""
    rows = conn.execute(
        """
        SELECT link.id, old.username, new.username, link.status,
               (SELECT group_concat(DISTINCT section) FROM username_link_evidence
                WHERE link_id = link.id)
        FROM username_links AS link
        JOIN accounts AS old ON old.id = link.old_account_id
        JOIN accounts AS new ON new.id = link.new_account_id
        WHERE ? IS NULL OR link.status = ?
        ORDER BY link.id
        """,
        (status, status),
    )
    links = []
    for link_id, old, new, link_status, sections in rows:
        found = set((sections or "").split(","))
        ordered = tuple(section for section in SECTIONS if section in found)
        links.append(Link(link_id, old, new, link_status, ordered))
    return links


def count_links(conn: sqlite3.Connection) -> dict[str, int]:
    """상태별 저장된 후보 수. 없는 상태는 0."""
    counts = dict.fromkeys(STATUSES, 0)
    rows = conn.execute("SELECT status, count(*) FROM username_links GROUP BY status")
    counts.update(rows.fetchall())
    return counts


def decide(conn: sqlite3.Connection, link_id: int, status: str, now: datetime) -> Link:
    """후보를 확정(confirmed)하거나 거절(rejected)한다. 이미 정한 것도 바꿀 수 있다."""
    if status not in ("confirmed", "rejected"):
        raise ValueError(f"알 수 없는 결정입니다: {status}")
    decided_at = now.astimezone(UTC).isoformat(timespec="seconds")
    with transaction(conn):
        updated = conn.execute(
            "UPDATE username_links SET status = ?, decided_at = ? WHERE id = ?",
            (status, decided_at, link_id),
        ).rowcount
    if not updated:
        raise LinkNotFoundError(f"후보가 없습니다: {link_id}")
    return next(link for link in list_links(conn) if link.id == link_id)


def statuses(conn: sqlite3.Connection) -> dict[Pair, str]:
    """저장된 모든 쌍의 상태."""
    return {(link.old, link.new): link.status for link in list_links(conn)}


def igsid_renames(conn: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    """댓글 작성자의 아이디 변경: (IGSID, 이전 아이디, 새 아이디, 새 아이디를 처음 본 시각).

    IGSID가 같으면 같은 사람이므로 후보가 아니라 확정이다. 팔로우 시각으로 찾은
    후보(username_links)와는 합치지 않는다.
    """
    return conn.execute(
        """
        SELECT from_id, old_username, username, fetched_at
        FROM (
            SELECT from_id, username, first_sync_id,
                   lag(username) OVER (
                       PARTITION BY from_id ORDER BY first_sync_id, rowid
                   ) AS old_username
            FROM commenter_usernames
        ) JOIN api_syncs ON api_syncs.id = first_sync_id
        WHERE old_username IS NOT NULL
        ORDER BY first_sync_id, from_id
        """
    ).fetchall()
