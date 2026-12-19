"""저장한 원본의 구조만 출력한다. 값은 출력하지 않는다.

사용법: python show_raw_fields.py [받은 시각 폴더 | 좋아요 붙여넣기 원본 파일]
- 폴더: Graph API 원본의 필드 이름과 개수. 주지 않으면 data/raw/api/에서 가장 최근 폴더
- 파일: data/raw/<날짜>/likes-….html 또는 .txt의 링크·줄·추출 인원 개수
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from instagram_analyzer.likes_paste import extract_html, extract_text  # noqa: E402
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


def paste_report(path: Path) -> list[str]:
    """붙여넣기 원본의 개수 정보. 아이디·이름·주소·파일 이름(게시물 ID)은 넣지 않는다."""
    readers = {".html": extract_html, ".txt": extract_text}
    reader = readers.get(path.suffix.lower())
    if reader is None:
        raise RawFieldsError("붙여넣기 원본은 .html이나 .txt 파일이어야 합니다.")
    try:
        result = reader(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        raise RawFieldsError("붙여넣기 원본을 읽을 수 없습니다.") from None
    lines = [f"좋아요 붙여넣기 원본 ({result.kind})"]
    if result.kind == "html":
        excluded = sorted(result.excluded_links.items())
        lines += [
            f"  <a> 수: {result.link_count:,}",
            f"  프로필 링크(절대 주소): {result.absolute_links:,}",
            f"  프로필 링크(상대 주소): {result.relative_links:,}",
            f"  제외한 주소: {sum(count for _, count in excluded):,}",
            *(f"    {kind}: {count:,}" for kind, count in excluded),
        ]
    likers = result.likers
    return [
        *lines,
        f"  서로 다른 아이디 수: {len({liker.username for liker in likers}):,}",
        f"  글자 줄 수: {result.line_count:,}",
        f"  버튼 글자 줄 수: {result.button_line_count:,}",
        f"  추출 결과 인원: {len(likers):,}",
        f"    표시 이름 있음: {sum(liker.display_name is not None for liker in likers):,}",
        f"    확인 필요: {sum(liker.needs_check for liker in likers):,}",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="저장한 원본의 구조와 개수 확인")
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        help="data/raw/api/<날짜>/<시각> 폴더 또는 likes-….html/.txt 파일",
    )
    args = parser.parse_args(argv)
    try:
        if args.source and not args.source.exists():
            raise RawFieldsError("지정한 폴더나 파일이 없습니다.")
        if args.source and args.source.is_file():
            print("\n".join(paste_report(args.source)))
            return 0
        folder = args.source or latest_folder(data_dir() / "raw" / "api")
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
