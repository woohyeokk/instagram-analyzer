"""내보내기 ZIP을 DB에 저장하고 개수만 출력한다. 아이디는 출력하지 않는다.

사용법: python import_export.py <ZIP 경로>
ZIP이 data/accounts/<계정>/ 안에 있으면 그 계정의 DB에, 아니면 data/app.db에 저장한다.
"""

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from check_export import LABELS  # noqa: E402
from instagram_analyzer.accounts import folder_for_zip  # noqa: E402
from instagram_analyzer.db import SchemaVersionError, connect  # noqa: E402
from instagram_analyzer.export_reader import ExportReadError  # noqa: E402
from instagram_analyzer.importer import (  # noqa: E402
    NO_ACCOUNT_IN_NAME,
    OtherAccountError,
    ZipLocationError,
    import_zip,
)

DATA_DIR = ROOT / "data"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="내보내기 ZIP을 DB에 저장")
    parser.add_argument("zip_path", type=Path, help="내보내기 ZIP 경로")
    args = parser.parse_args(argv)

    try:
        folder = folder_for_zip(DATA_DIR, args.zip_path)
        with closing(connect(folder / "app.db")) as conn:
            result = import_zip(conn, args.zip_path, folder)
    except (
        ExportReadError,
        ZipLocationError,
        OtherAccountError,
        SchemaVersionError,
    ) as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        print(f"오류: DB에 저장하지 못했습니다. ({error})", file=sys.stderr)
        return 1

    status = "새로 저장함" if result.is_new else "이미 가져옴"
    print(f"{status} (기준일 {result.snapshot_date})")
    if result.unknown_account:
        print(f"경고: {NO_ACCOUNT_IN_NAME}", file=sys.stderr)
    for name, label in LABELS.items():
        if name not in result.counts:
            print(f"{label}: 파일 없음")
            continue
        notes = [
            f"{reason} {skipped[name]}"
            for reason, skipped in (
                ("아이디 없음", result.missing_usernames),
                ("중복", result.duplicates),
            )
            if name in skipped
        ]
        note = f" ({', '.join(notes)})" if notes else ""
        print(f"{label}: {result.counts[name]}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
