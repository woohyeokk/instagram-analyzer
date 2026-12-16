"""내보내기 ZIP의 항목별 개수와 맞팔 수만 출력한다. 아이디는 출력하지 않는다.

사용법: python check_export.py <ZIP 경로>
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from instagram_analyzer.export_reader import ExportReadError, read_export  # noqa: E402

LABELS = {
    "followers": "팔로워",
    "following": "팔로잉",
    "recently_unfollowed": "최근 언팔로우",
    "pending_follow_requests": "대기 중인 팔로우 요청",
    "recent_follow_requests": "최근 팔로우 요청",
    "removed_suggestions": "추천 제거",
    "blocked": "차단",
    "liked_posts": "좋아요 누른 게시물",
    "liked_comments": "좋아요 누른 댓글",
    "comments": "내가 쓴 댓글",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="내보내기 ZIP의 항목별 개수 확인")
    parser.add_argument("zip_path", type=Path, help="내보내기 ZIP 경로")
    args = parser.parse_args()

    try:
        data = read_export(args.zip_path)
    except ExportReadError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1

    for name, label in LABELS.items():
        if name not in data.found:
            print(f"{label}: 파일 없음")
            continue
        items = getattr(data, name)
        missing = sum(item.username is None for item in items)
        note = f" (아이디 없음 {missing})" if missing else ""
        print(f"{label}: {len(items)}{note}")

    if {"followers", "following"} <= data.found:
        print(f"맞팔: {len(data.mutual_usernames)}")
    else:
        print("맞팔: 계산 불가 (팔로워 또는 팔로잉 파일 없음)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
