import sqlite3

import pytest

from instagram_analyzer.compare import list_snapshots
from instagram_analyzer.export_reader import ExportReadError
from instagram_analyzer.import_flow import (
    change_lines,
    error_message,
    find_new_zips,
    history_table,
    import_from_folder,
    import_upload,
    section_table,
)
from instagram_analyzer.renames import count_links
from tests.conftest import NOW
from tests.fixtures.export_zip import FOLLOW, follower, write_zip
from tests.fixtures.two_snapshots import (
    AFTER_DAY,
    AFTER_NAME,
    BEFORE_DAY,
    BEFORE_NAME,
    after_files,
    before_files,
    user,
)


@pytest.fixture
def zip_bytes(tmp_path):
    return lambda files: write_zip(tmp_path / "source.zip", files).read_bytes()


@pytest.fixture
def upload(conn, data_dir, zip_bytes):
    def run(name, files):
        content = files if isinstance(files, bytes) else zip_bytes(files)
        return import_upload(conn, data_dir, name, content, NOW)

    return run


def stored(data_dir):
    raw = data_dir / "raw"
    return sorted(p.relative_to(raw).as_posix() for p in raw.rglob("*") if p.is_file())


def followers(*numbers):
    return {FOLLOW + "followers_1.json": [follower(user(n)) for n in numbers]}


def test_upload_then_compare_with_previous(conn, data_dir, upload):
    first = upload(BEFORE_NAME, before_files())
    assert (first.previous, first.changes, first.pair) == (None, None, None)

    second = upload(AFTER_NAME, after_files())
    assert second.pair == (first.result.import_id, second.result.import_id)
    assert change_lines(second.changes) == [
        "새 팔로워: 8명",
        "새 팔로잉: 4명",
        "사라진 팔로워: 7명",
        "내가 언팔로우한 계정: 3명 (최근 언팔로우 목록에도 있음: 1명)",
        "아이디 변경: 확정 0쌍 · 후보 2쌍 · 모호함 1",
    ]
    assert count_links(conn)["candidate"] == 2
    assert stored(data_dir) == [f"{BEFORE_DAY}/{BEFORE_NAME}", f"{AFTER_DAY}/{AFTER_NAME}"]


def test_same_content_twice_is_not_saved(conn, data_dir, upload):
    upload(BEFORE_NAME, before_files())
    again = upload("other-name.zip", before_files())
    assert not again.result.is_new
    assert len(list_snapshots(conn)) == 1
    assert stored(data_dir) == [f"{BEFORE_DAY}/{BEFORE_NAME}"]


def test_same_name_different_content_gets_number(conn, data_dir, upload):
    for numbers in ((1,), (1, 2), (1, 2, 3)):
        assert upload(BEFORE_NAME, followers(*numbers)).result.snapshot_date == BEFORE_DAY
    stem = BEFORE_NAME.removesuffix(".zip")
    assert stored(data_dir) == [
        f"{BEFORE_DAY}/{stem}-2.zip",
        f"{BEFORE_DAY}/{stem}-3.zip",
        f"{BEFORE_DAY}/{stem}.zip",
    ]
    assert len(list_snapshots(conn)) == 3


def test_upload_reuses_identical_file_already_in_folder(data_dir, upload, zip_bytes):
    path = data_dir / "raw" / BEFORE_DAY / BEFORE_NAME
    path.parent.mkdir(parents=True)
    path.write_bytes(zip_bytes(before_files()))
    assert upload(BEFORE_NAME, before_files()).result.is_new
    assert stored(data_dir) == [f"{BEFORE_DAY}/{BEFORE_NAME}"]


def test_name_without_date_uses_today_in_korea(data_dir, upload):
    # NOW는 한국 시간으로도 2026-12-20이다. 이름에 섞인 폴더는 버린다
    assert upload("..\\..\\my export.zip", followers(1)).result.snapshot_date == "2026-12-20"
    assert stored(data_dir) == ["2026-12-20/my export.zip"]


def test_snapshot_between_existing_ones(conn, upload):
    first = upload("instagram-example_me-2026-01-01-a.zip", followers(1))
    last = upload("instagram-example_me-2026-03-01-c.zip", followers(1, 2, 3))
    middle = upload("instagram-example_me-2026-02-01-b.zip", followers(1, 2))
    assert middle.pair == (first.result.import_id, middle.result.import_id)
    assert middle.changes.new_followers == {user(2)}
    assert [s.id for s in list_snapshots(conn)][-1] == last.result.import_id
    oldest = upload("instagram-example_me-2025-12-01-z.zip", followers(4))
    assert oldest.result.is_new and oldest.pair is None


@pytest.mark.parametrize("kind", ["not_zip", "no_known_file", "broken", "encrypted"])
def test_failed_upload_leaves_nothing(conn, data_dir, upload, zip_bytes, kind):
    content = {
        "not_zip": b"not a zip",
        "no_known_file": zip_bytes({"other.json": []}),
    }.get(kind) or bytearray(zip_bytes(before_files()))
    if kind == "broken":
        content[60:90] = b"\xff" * 30
    if kind == "encrypted":
        # 로컬 헤더와 중앙 디렉터리에 "암호 걸림" 표시를 켠다
        for magic, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            start = content.find(magic)
            while start >= 0:
                content[start + offset] |= 1
                start = content.find(magic, start + 4)
    with pytest.raises(ExportReadError) as caught:
        upload(BEFORE_NAME, bytes(content))
    assert "example_" not in error_message(caught.value)
    assert list((data_dir / "raw").iterdir()) == []
    assert list_snapshots(conn) == []


def test_failed_upload_keeps_existing_files(data_dir, upload):
    folder = data_dir / "raw" / BEFORE_DAY
    folder.mkdir(parents=True)
    (folder / BEFORE_NAME).write_bytes(b"old")
    with pytest.raises(ExportReadError):
        upload(BEFORE_NAME, b"new broken file")
    assert stored(data_dir) == [f"{BEFORE_DAY}/{BEFORE_NAME}"]
    assert (folder / BEFORE_NAME).read_bytes() == b"old"


def test_failure_of_identical_existing_file_keeps_it(data_dir, upload):
    folder = data_dir / "raw" / BEFORE_DAY
    folder.mkdir(parents=True)
    (folder / BEFORE_NAME).write_bytes(b"broken")
    with pytest.raises(ExportReadError):
        upload(BEFORE_NAME, b"broken")
    assert stored(data_dir) == [f"{BEFORE_DAY}/{BEFORE_NAME}"]


def test_find_and_import_from_folder(conn, data_dir, make_zip):
    assert find_new_zips(None, data_dir) == []
    old, new = make_zip(before_files(), BEFORE_DAY), make_zip(after_files(), AFTER_DAY)
    assert find_new_zips(None, data_dir) == find_new_zips(conn, data_dir) == [old, new]
    assert import_from_folder(conn, data_dir, old, NOW).previous is None
    assert find_new_zips(conn, data_dir) == [new]
    assert import_from_folder(conn, data_dir, new, NOW).previous.date == BEFORE_DAY
    assert find_new_zips(conn, data_dir) == []


def test_tables_separate_missing_file_from_zero(conn, upload):
    files = followers(1, 1) | {FOLLOW + "following.json": {"relationships_following": []}}
    files[FOLLOW + "followers_1.json"].append({"string_list_data": [{"timestamp": 1}]})
    report = upload(BEFORE_NAME, files)
    table = section_table(report.result)
    assert [column[0] for column in table.values()] == ["팔로워", "3", "1", "1"]
    assert [column[1] for column in table.values()] == ["팔로잉", "0", "0", "0"]
    assert [column[2] for column in table.values()] == ["최근 언팔로우", "파일 없음", "", ""]

    history = history_table(conn)
    assert history["기준일"] == [BEFORE_DAY]
    assert history["가져온 시각"] == ["2026-12-20 12:00"]
    assert history["파일"] == [f"raw/{BEFORE_DAY}/{BEFORE_NAME}"]
    assert (history["팔로잉"], history["차단"]) == (["0"], ["파일 없음"])


def test_error_message_hides_paths():
    for error in (OSError(2, "no", "instagram-example_me.zip"), sqlite3.Error("example_me")):
        assert "example_me" not in error_message(error)
