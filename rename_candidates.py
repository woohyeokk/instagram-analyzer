"""아이디 변경 후보를 찾아 보여주고, 확정하거나 거절한다. 규칙은 docs/rename-design.md.

사용법:
  python rename_candidates.py              최근 두 스냅샷에서 후보를 찾아 저장하고 목록 출력
  python rename_candidates.py --count      목록 없이 개수만 출력
  python rename_candidates.py confirm <번호>
  python rename_candidates.py reject <번호>

목록에는 아이디가 나온다. 자기 PC에서 자기 데이터를 확인하는 용도이고,
개발·테스트 중 실제 데이터로는 --count만 쓴다.
"""

import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from instagram_analyzer.compare import list_snapshots  # noqa: E402
from instagram_analyzer.db import SchemaVersionError, connect  # noqa: E402
from instagram_analyzer.renames import (  # noqa: E402
    SECTIONS,
    Link,
    LinkNotFoundError,
    Scan,
    count_links,
    decide,
    list_links,
    save_candidates,
)

DATA_DIR = ROOT / "data"
PROFILE = "https://www.instagram.com/{}/"
DECISIONS = {"confirm": ("confirmed", "확정"), "reject": ("rejected", "거절")}


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="아이디 변경 후보 확인")
    parser.add_argument("--count", action="store_true", help="목록 없이 개수만 출력")
    commands = parser.add_subparsers(dest="command")
    for name, (_, label) in DECISIONS.items():
        sub = commands.add_parser(name, help=f"후보를 {label}한다")
        sub.add_argument("number", type=int, help="목록의 번호")
    args = parser.parse_args(argv)
    if args.count and args.command:
        parser.error("--count는 confirm·reject와 함께 쓸 수 없습니다.")
    return args


def _print_summary(conn: sqlite3.Connection, found: Scan) -> None:
    counts = count_links(conn)
    ambiguous = "비교 불가" if found.ambiguous is None else f"{found.ambiguous}건"
    print(f"후보: {counts['candidate']}쌍")
    print(f"모호함(최근 비교): {ambiguous}")
    print(f"확정: {counts['confirmed']}쌍, 거절: {counts['rejected']}쌍")


def _print_link(link: Link) -> None:
    evidence = ", ".join(SECTIONS[section] for section in link.sections)
    print(f"#{link.id} {link.old} → {link.new} (근거: {evidence})")
    print(f"    이전: {PROFILE.format(link.old)}")
    print(f"    이후: {PROFILE.format(link.new)}")


def _find(conn: sqlite3.Connection, show_list: bool) -> int:
    snapshots = list_snapshots(conn)[-2:]
    if len(snapshots) < 2:
        print("오류: 스냅샷이 두 개 이상 있어야 후보를 찾을 수 있습니다.", file=sys.stderr)
        return 1
    before, after = snapshots
    found = save_candidates(conn, before.id, after.id, datetime.now(UTC))
    print(f"[아이디 변경 후보 {before.date} → {after.date}]")
    if not found.available:
        print("팔로워·팔로잉 파일이 없어 이번 비교에서는 후보를 찾지 못했습니다.")
    _print_summary(conn, found)
    if show_list:
        undecided = list_links(conn, "candidate")
        if undecided:
            print()
            for link in undecided:
                _print_link(link)
            print(
                "\n팔로우 시각이 같다는 것만으로 찾은 후보입니다. 프로필을 확인한 뒤"
                "\n같은 사람이면 confirm <번호>, 아니면 reject <번호>로 정하세요."
            )
    return 0


def _decide(conn: sqlite3.Connection, command: str, number: int) -> int:
    status, label = DECISIONS[command]
    try:
        link = decide(conn, number, status, datetime.now(UTC))
    except LinkNotFoundError:
        print(f"오류: {number}번 후보가 없습니다.", file=sys.stderr)
        return 1
    print(f"#{link.id} {link.old} → {link.new}: {label}함")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    db_path = DATA_DIR / "app.db"
    if not db_path.exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
        print(
            "오류: 저장된 스냅샷이 없습니다. import_export.py로 ZIP을 먼저 가져오세요.",
            file=sys.stderr,
        )
        return 1
    try:
        with closing(connect(db_path)) as conn:
            if args.command:
                return _decide(conn, args.command, args.number)
            return _find(conn, show_list=not args.count)
    except SchemaVersionError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        print(f"오류: DB를 읽지 못했습니다. ({error})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
