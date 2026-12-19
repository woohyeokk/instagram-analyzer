"""Graph API 원본에 어떤 필드가 몇 개 항목에 있는지만 출력한다. 값은 출력하지 않는다.

사용법: python show_raw_fields.py [받은 시각 폴더]
폴더를 주지 않으면 data/raw/api/에서 가장 최근에 받은 폴더를 읽는다.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from instagram_analyzer.settings import data_dir  # noqa: E402

EMBEDDED = "comments 안의 replies"
KINDS = {  # 종류 → 받은 폴더 안의 파일
    "account": "account.json",
    "media": "media-*.json",
    "comments": "comments/*.json",
    "replies": "replies/*.json",
    "tags": "tags-*.json",
}


class RawFieldsError(Exception):
    """원본을 읽을 수 없을 때 발생한다. 메시지에 파일 내용이나 게시물 ID를 넣지 않는다."""


def latest_folder(api_dir: Path) -> Path:
    """가장 최근에 받은 <날짜>/<시각> 폴더. 같은 초의 -2, -10은 숫자로 비교한다."""

    def order(folder: Path) -> tuple[str, str, int]:
        time, _, number = folder.name.partition("-")
        return folder.parent.name, time, int(number) if number.isdecimal() else 1

    folders = [path for path in api_dir.glob("*/*") if path.is_dir()]
    if not folders:
        raise RawFieldsError("Graph API에서 받은 원본이 없습니다.")
    return max(folders, key=order)


def field_names(item: dict[str, Any], prefix: str = "") -> set[str]:
    """항목에 값이 있는 필드 이름. 안쪽 필드는 from.id처럼 점으로 잇는다."""
    names: set[str] = set()
    for key, value in item.items():
        if value is None:
            continue
        name = f"{prefix}{key}"
        names.add(name)
        for inner in value if isinstance(value, list) else [value]:
            if isinstance(inner, dict):
                names |= field_names(inner, f"{name}.")
    return names


def read_items(folder: Path) -> dict[str, tuple[int, list[dict[str, Any]]]]:
    """종류별 (파일 수, 항목 목록). 댓글에 들어 있는 답글은 따로 센다."""
    result: dict[str, tuple[int, list[dict[str, Any]]]] = {}
    for kind, pattern in KINDS.items():
        paths = sorted(folder.glob(pattern))
        try:
            pages = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
            items = pages if kind == "account" else [i for page in pages for i in page["data"]]
            if kind == "comments":
                embedded = [r for i in items for r in (i.get("replies") or {"data": []})["data"]]
                items = [i | {"replies": True} if i.get("replies") else i for i in items]
            if not all(isinstance(item, dict) for item in items):
                raise TypeError
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise RawFieldsError(f"{kind} 파일을 읽을 수 없습니다.") from None
        result[kind] = (len(paths), items)
        if kind == "comments":
            result[EMBEDDED] = (len(paths), embedded)
    return result


def report(folder: Path) -> list[str]:
    lines = []
    for kind, (files, items) in read_items(folder).items():
        if not files:
            lines.append(f"[{kind}] 파일 없음")
            continue
        lines.append(f"[{kind}] 파일 {files:,}개, 항목 {len(items):,}개")
        counts = Counter(name for item in items for name in field_names(item))
        lines += [f"  {name}: {count:,}" for name, count in sorted(counts.items())]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Graph API 원본의 필드 이름과 개수 확인")
    parser.add_argument("folder", type=Path, nargs="?", help="data/raw/api/<날짜>/<시각> 폴더")
    args = parser.parse_args(argv)
    try:
        folder = args.folder or latest_folder(data_dir() / "raw" / "api")
        if not (folder / "account.json").is_file():
            raise RawFieldsError("account.json이 없습니다. <날짜>/<시각> 폴더를 지정하세요.")
        lines = report(folder)
    except RawFieldsError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1
    folder = folder.resolve()
    print(f"받은 시각 폴더: {folder.parent.name}/{folder.name}")
    print("숫자는 그 필드에 값이 있는 항목 수입니다(빈 값 null은 세지 않음).")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
