"""관계 화면에 보일 데이터를 준비한다. 계산은 compare·renames의 결과를 그대로 쓴다.

None(비교 불가)은 0명과 다르게 "비교 불가"로 보여준다.
"""

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from instagram_analyzer.compare import (
    Changes,
    Snapshot,
    Usernames,
    get_changes,
    get_relations,
)
from instagram_analyzer.kst import format_kst
from instagram_analyzer.renames import (
    SECTIONS,
    Link,
    Pair,
    Scan,
    follow_times,
    list_links,
    scan,
)

UNAVAILABLE = "비교 불가"
SINGLE_SNAPSHOT = "스냅샷이 하나뿐이라 비교하지 않음"
LOST_NOTE = "언팔로우·계정 삭제·비활성화·아이디 변경을 구분할 수 없습니다."
RENAMES = "renames"  # 아이디 변경 카드의 key
RELATION_TITLES = {
    "not_following_me": "① 내가 팔로우하지만 나를 팔로우하지 않는 계정",
    "not_followed_by_me": "② 나를 팔로우하지만 내가 팔로우하지 않는 계정",
}
CHANGE_TITLES = {
    "new_followers": "③ 새 팔로워",
    "new_following": "④ 새 팔로잉",
    "lost_followers": "⑤ 사라진 팔로워",
    "unfollowed": "⑥ 내가 언팔로우한 계정",
    RENAMES: "⑦ 아이디 변경",
}
SORTS = ("최근 팔로우순", "아이디순")
STATUS_LABELS = {"candidate": "후보", "confirmed": "확정", "rejected": "다른 사람"}


@dataclass(frozen=True)
class Row:
    """목록의 한 줄."""

    username: str
    event_time: str | None  # 저장된 값(UTC ISO 8601)


@dataclass(frozen=True)
class Card:
    key: str
    title: str
    count: str  # 화면에 보일 값. 예: "3명", "비교 불가"
    note: str = ""
    # 목록 화면에서 보일 계정. None이면 비교 불가(또는 비교하지 않음)
    rows: list[Row] | None = None
    available: bool = True  # False면 눌러도 보여줄 것이 없는 카드(스냅샷 하나)


@dataclass(frozen=True)
class Summary:
    """스냅샷 하나의 팔로워·팔로잉·맞팔 수. 저장된 아이디 수 기준이다."""

    followers: str
    following: str
    mutual: str
    basis: str  # 무엇을 센 수인지 밝히는 한 줄


@dataclass(frozen=True)
class RenameRow:
    """아이디 변경 쌍 하나."""

    link_id: int | None  # 아직 저장하지 않은 쌍이면 None(확정·거절할 수 없음)
    old: str
    new: str
    status: str
    evidence: tuple[str, ...]  # 예: "팔로워 2026-01-02 12:00:00"


@dataclass(frozen=True)
class RelationsView:
    summary: Summary
    relation_cards: list[Card]  # ①②
    change_cards: list[Card]  # ③~⑦
    renames: list[RenameRow] | None  # 선택한 두 스냅샷의 쌍. None이면 비교 불가


def profile_url(username: str) -> str:
    return f"https://www.instagram.com/{username}/"


def people(usernames: Usernames | None) -> str:
    return UNAVAILABLE if usernames is None else f"{len(usernames):,}명"


def rename_counts(changes: Changes) -> str:
    if changes.renamed is None or changes.rename_candidates is None:
        return UNAVAILABLE
    return (
        f"확정 {len(changes.renamed)}쌍 · 후보 {len(changes.rename_candidates)}쌍"
        f" · 모호함 {changes.ambiguous_renames}"
    )


def recent_note(changes: Changes) -> str:
    """언팔로우 카드의 보조 설명. 비교할 수 없으면 카드의 값이 이미 알려준다."""
    if changes.unfollowed is None:
        return ""
    return f"최근 언팔로우 목록에도 있음: {people(changes.unfollowed_in_recent)}"


# ---- 스냅샷 선택 ----


def choose_pair(
    snapshots: list[Snapshot], wanted: tuple[int | None, int | None] = (None, None)
) -> tuple[Snapshot | None, Snapshot | None]:
    """보여줄 (이전, 이후) 스냅샷을 정한다. snapshots는 오래된 것부터다.

    원하는 번호가 없거나 순서가 맞지 않으면 기본값을 쓴다.
    이후의 기본은 가장 최근, 이전의 기본은 이후의 바로 앞이다.
    """
    if not snapshots:
        return None, None
    if len(snapshots) == 1:
        return None, snapshots[0]
    positions = {snapshot.id: i for i, snapshot in enumerate(snapshots)}
    after = positions.get(wanted[1], 0) or len(snapshots) - 1
    before = positions.get(wanted[0], after)
    if before >= after:
        before = after - 1
    return snapshots[before], snapshots[after]


def snapshot_labels(snapshots: list[Snapshot]) -> dict[int, str]:
    """선택 상자에 보일 이름. 기준일이 같은 스냅샷이 여럿이면 번호를 붙인다."""
    days = Counter(snapshot.date for snapshot in snapshots)
    return {
        snapshot.id: snapshot.date
        + (f" (#{snapshot.id})" if days[snapshot.date] > 1 else "")
        for snapshot in snapshots
    }


# ---- 카드와 목록 ----


def _rows(
    conn: sqlite3.Connection, names: Usernames | None, import_id: int, section: str
) -> list[Row] | None:
    if names is None:
        return None
    times = follow_times(conn, import_id, section) or {}
    return [Row(name, times.get(name)) for name in sorted(names)]


def _summary(conn: sqlite3.Connection, import_id: int, mutual: Usernames | None) -> Summary:
    raw = dict(
        conn.execute(
            "SELECT section, item_count FROM sections WHERE import_id = ?", (import_id,)
        ).fetchall()
    )
    stored: dict[str, str] = {}
    originals = []
    for section, label in SECTIONS.items():
        accounts = follow_times(conn, import_id, section)
        stored[section] = "파일 없음" if accounts is None else f"{len(accounts):,}명"
        original = "파일 없음" if section not in raw else f"{raw[section]:,}개"
        originals.append(f"{label} {original}")
    return Summary(
        stored["followers"],
        stored["following"],
        people(mutual),
        "저장된 아이디 수 기준(중복과 아이디 없는 항목은 제외). "
        f"원본 파일의 항목 수: {', '.join(originals)}",
    )


def _change_cards(
    conn: sqlite3.Connection, before_id: int, after_id: int, changes: Changes
) -> list[Card]:
    # 사라진 쪽의 팔로우 시각은 이전 스냅샷에만 있다.
    sources = {
        "new_followers": (after_id, "followers", ""),
        "new_following": (after_id, "following", ""),
        "lost_followers": (before_id, "followers", LOST_NOTE),
        "unfollowed": (before_id, "following", recent_note(changes)),
    }
    cards = []
    for key, (import_id, section, note) in sources.items():
        names = getattr(changes, key)
        rows = _rows(conn, names, import_id, section)
        cards.append(Card(key, CHANGE_TITLES[key], people(names), note, rows))
    return [*cards, Card(RENAMES, CHANGE_TITLES[RENAMES], rename_counts(changes))]


def _skipped_cards() -> list[Card]:
    return [
        Card(key, title, SINGLE_SNAPSHOT, available=False)
        for key, title in CHANGE_TITLES.items()
    ]


def load_view(
    conn: sqlite3.Connection, before_id: int | None, after_id: int
) -> RelationsView:
    """관계 화면에 필요한 것을 모두 읽는다. before_id가 None이면 변화는 비교하지 않는다."""
    relations = get_relations(conn, after_id)
    relation_cards = []
    for key, section in (
        ("not_following_me", "following"),
        ("not_followed_by_me", "followers"),
    ):
        names = getattr(relations, key)
        rows = _rows(conn, names, after_id, section)
        relation_cards.append(Card(key, RELATION_TITLES[key], people(names), rows=rows))
    summary = _summary(conn, after_id, relations.mutual)
    if before_id is None:
        return RelationsView(summary, relation_cards, _skipped_cards(), None)
    changes = get_changes(conn, before_id, after_id)
    return RelationsView(
        summary,
        relation_cards,
        _change_cards(conn, before_id, after_id, changes),
        _compared_renames(conn, scan(conn, before_id, after_id), changes),
    )


def list_table(rows: Iterable[Row], search: str, sort: str) -> dict[str, list[str]]:
    """검색(부분 일치)과 정렬을 적용한 표. 시각이 없는 계정은 최근순에서 맨 뒤다."""
    needle = search.strip().lstrip("@").casefold()
    found = sorted(
        (row for row in rows if needle in row.username.casefold()),
        key=lambda row: row.username,
    )
    if sort == SORTS[0]:
        found.sort(key=lambda row: row.event_time or "", reverse=True)
    return {
        "아이디": [row.username for row in found],
        "프로필": [profile_url(row.username) for row in found],
        "팔로우 시각": [format_kst(row.event_time) for row in found],
    }


# ---- 아이디 변경 ----


def _evidence(times: dict[str, set[str]]) -> tuple[str, ...]:
    """섹션별 같은 팔로우 시각(한국 시간). 초까지 같아야 후보라 초도 보여준다."""
    return tuple(
        f"{label} {format_kst(time, seconds=True)}"
        for section, label in SECTIONS.items()
        for time in sorted(times.get(section, ()))
    )


def _compared_renames(
    conn: sqlite3.Connection, found: Scan, changes: Changes
) -> list[RenameRow] | None:
    """두 스냅샷에서 찾은 쌍. 다른 비교에서 확정해 이번 결과에 반영된 쌍도 넣는다."""
    if not found.available:
        return None
    times: dict[Pair, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for section, section_scan in found.sections.items():
        for pair, time in section_scan.pairs.items() if section_scan else ():
            times[pair][section].add(time)
    links: dict[Pair, Link] = {(link.old, link.new): link for link in list_links(conn)}
    rows = []
    for pair in found.pairs | (changes.renamed or frozenset()):
        link = links.get(pair)
        rows.append(
            RenameRow(
                link.id if link else None,
                *pair,
                link.status if link else "candidate",
                _evidence(times[pair]) if pair in times else ("다른 비교에서 확정한 쌍",),
            )
        )
    return sorted(rows, key=lambda row: (row.link_id or 0, row.old, row.new))


def all_renames(conn: sqlite3.Connection) -> list[RenameRow]:
    """지금까지 저장된 모든 쌍. 어느 비교에서 찾았는지와 관계없이 보여준다."""
    times: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for link_id, section, time in conn.execute(
        "SELECT link_id, section, event_time FROM username_link_evidence"
    ):
        times[link_id][section].add(time)
    return [
        RenameRow(link.id, link.old, link.new, link.status, _evidence(times[link.id]))
        for link in list_links(conn)
    ]
