"""가장 최근 두 스냅샷을 비교해 인원수만 출력한다. 아이디는 출력하지 않는다.

스냅샷이 하나뿐이면 그 스냅샷의 팔로우 관계만 출력한다.
사용법: python compare_snapshots.py
"""

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from instagram_analyzer.compare import (  # noqa: E402
    Usernames,
    get_changes,
    get_relations,
    list_snapshots,
)
from instagram_analyzer.db import SchemaVersionError, connect  # noqa: E402

DATA_DIR = ROOT / "data"


def _count(usernames: Usernames | None) -> str:
    return "비교 불가" if usernames is None else f"{len(usernames)}명"


def _print_relations(conn: sqlite3.Connection, import_id: int) -> None:
    relations = get_relations(conn, import_id)
    print(
        "내가 팔로우하지만 나를 팔로우하지 않는 계정: "
        f"{_count(relations.not_following_me)}"
    )
    print(
        "나를 팔로우하지만 내가 팔로우하지 않는 계정: "
        f"{_count(relations.not_followed_by_me)}"
    )
    print(f"맞팔: {_count(relations.mutual)}")


def _print_changes(conn: sqlite3.Connection, before_id: int, after_id: int) -> None:
    changes = get_changes(conn, before_id, after_id)
    print(f"새 팔로워: {_count(changes.new_followers)}")
    print(f"새 팔로잉: {_count(changes.new_following)}")
    print(f"사라진 팔로워: {_count(changes.lost_followers)}")
    note = ""
    if changes.unfollowed is not None:
        note = f" (최근 언팔로우 목록에도 있음: {_count(changes.unfollowed_in_recent)})"
    print(f"내가 언팔로우한 계정: {_count(changes.unfollowed)}{note}")
    if changes.renamed is None or changes.rename_candidates is None:
        print("아이디 변경: 비교 불가")
    else:
        print(
            f"아이디 변경 확정 {len(changes.renamed)}쌍, "
            f"후보 {len(changes.rename_candidates)}쌍"
            f"(모호함 {changes.ambiguous_renames})"
        )


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="최근 두 스냅샷 비교").parse_args(argv)

    db_path = DATA_DIR / "app.db"
    try:
        # connect()는 없는 DB를 새로 만들므로 먼저 확인한다.
        if not db_path.exists():
            snapshots = []
        else:
            with closing(connect(db_path)) as conn:
                snapshots = list_snapshots(conn)[-2:]
                if snapshots:
                    latest = snapshots[-1]
                    print(f"[스냅샷 {latest.date}]")
                    _print_relations(conn, latest.id)
                if len(snapshots) == 2:
                    before = snapshots[0]
                    print(f"\n[변화 {before.date} → {latest.date}]")
                    _print_changes(conn, before.id, latest.id)
    except SchemaVersionError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        print(f"오류: DB를 읽지 못했습니다. ({error})", file=sys.stderr)
        return 1

    if not snapshots:
        print(
            "오류: 저장된 스냅샷이 없습니다. import_export.py로 ZIP을 먼저 가져오세요.",
            file=sys.stderr,
        )
        return 1
    if len(snapshots) == 1:
        print("\n스냅샷이 하나뿐이라 변화는 비교하지 않았습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
