import sqlite3
from contextlib import closing

import pytest

import compare_snapshots
import rename_candidates
from instagram_analyzer.compare import get_changes
from instagram_analyzer.db import SCHEMA_VERSION, connect
from instagram_analyzer.renames import (
    Link,
    LinkNotFoundError,
    count_links,
    decide,
    list_links,
    save_candidates,
    scan,
)
from tests.conftest import NOW, drop_v3
from tests.fixtures.export_zip import FOLLOW, TIME, follower, following, labeled

A, B, C, D, E = (f"example_user{n:02}" for n in range(1, 6))
T1, T2, T3 = TIME, TIME + 60, TIME + 120


def export(followers=None, followings=None):
    """섹션 값은 {아이디: 팔로우 시각}. None인 섹션은 ZIP에 파일을 넣지 않는다."""
    files = {}
    if followers is not None:
        files[FOLLOW + "followers_1.json"] = [
            follower(name, time) for name, time in followers.items()
        ]
    if followings is not None:
        files[FOLLOW + "following.json"] = {
            "relationships_following": [
                following(name, time) for name, time in followings.items()
            ]
        }
    return files


@pytest.fixture
def snap(load):
    return lambda day, *args: load(export(*args), day=day).import_id


def evidence_rows(conn):
    return conn.execute(
        "SELECT link_id, section, before_import_id, after_import_id "
        "FROM username_link_evidence ORDER BY link_id, section"
    ).fetchall()


def test_same_follow_time_makes_one_candidate(conn, snap):
    # A가 사라지고 C가 새로 생겼는데 팔로우 시각이 같다. B는 그대로다
    before = snap("2026-12-01", {A: T1, B: T2}, {})
    after = snap("2026-12-08", {B: T2, C: T1}, {})
    found = save_candidates(conn, before, after, NOW)
    assert found.pairs == {(A, C)}
    assert found.ambiguous == 0
    assert list_links(conn) == [Link(1, A, C, "candidate", ("followers",))]
    assert conn.execute(
        "SELECT found_at, decided_at FROM username_links"
    ).fetchone() == ("2026-12-20T03:00:00+00:00", None)


def test_different_follow_time_is_not_a_candidate(conn, snap):
    before = snap("2026-12-01", {A: T1}, {})
    after = snap("2026-12-08", {C: T2}, {})
    assert save_candidates(conn, before, after, NOW).pairs == set()
    assert list_links(conn) == []


def test_several_accounts_at_same_time_are_ambiguous(conn, snap):
    # T1에 사라진 계정 하나, 새 계정 둘: 어느 쪽과 짝인지 알 수 없다
    # T2에 사라진 계정 둘, 새 계정 하나도 마찬가지다
    before = snap("2026-12-01", {A: T1, D: T2, E: T2}, {})
    after = snap("2026-12-08", {B: T1, C: T1, "example_user06": T2}, {})
    found = save_candidates(conn, before, after, NOW)
    assert found.pairs == set()
    assert found.ambiguous == 2
    assert list_links(conn) == []


def test_ambiguous_time_does_not_hide_other_pairs(conn, snap):
    before = snap("2026-12-01", {A: T1, B: T1, D: T3}, {})
    after = snap("2026-12-08", {C: T1, E: T3}, {})
    found = scan(conn, before, after)
    assert found.pairs == {(D, E)}
    assert found.ambiguous == 1


def test_same_pair_in_both_sections_has_two_evidence(conn, snap):
    before = snap("2026-12-01", {A: T1, B: T2}, {A: T3, B: T2})
    after = snap("2026-12-08", {C: T1, B: T2}, {C: T3, B: T2})
    found = save_candidates(conn, before, after, NOW)
    assert found.pairs == {(A, C)}
    assert list_links(conn) == [Link(1, A, C, "candidate", ("followers", "following"))]
    assert evidence_rows(conn) == [
        (1, "followers", before, after),
        (1, "following", before, after),
    ]


def test_rerun_keeps_one_row_and_decisions(conn, snap):
    before = snap("2026-12-01", {A: T1, D: T2}, {})
    after = snap("2026-12-08", {C: T1, E: T2}, {})
    save_candidates(conn, before, after, NOW)
    decide(conn, 1, "confirmed", NOW)
    decide(conn, 2, "rejected", NOW)
    links = list_links(conn)
    evidence = evidence_rows(conn)

    save_candidates(conn, before, after, NOW)
    assert list_links(conn) == links
    assert evidence_rows(conn) == evidence
    assert [link.status for link in links] == ["confirmed", "rejected"]

    # 다른 두 스냅샷에서 같은 쌍이 다시 나오면 근거만 늘고 상태는 그대로다
    later = snap("2026-12-15", {C: T1, E: T2, B: T3}, {})
    save_candidates(conn, before, later, NOW)
    assert list_links(conn) == links
    assert len(evidence_rows(conn)) == 4
    assert count_links(conn) == {"candidate": 0, "confirmed": 1, "rejected": 1}


def test_confirmed_pair_is_removed_from_changes(conn, snap):
    before = snap("2026-12-01", {A: T1, B: T2}, {A: T1, D: T3})
    after = snap("2026-12-08", {B: T2, C: T1}, {C: T1, E: T3})
    save_candidates(conn, before, after, NOW)
    assert [(link.old, link.new) for link in list_links(conn)] == [(A, C), (D, E)]

    # 결정 전: 원래 결과 그대로, 후보로만 표시한다
    changes = get_changes(conn, before, after)
    assert changes.new_followers == {C} and changes.lost_followers == {A}
    assert changes.new_following == {C, E} and changes.unfollowed == {A, D}
    assert changes.renamed == set()
    assert changes.rename_candidates == {(A, C), (D, E)}

    # 확정한 쌍은 팔로워와 팔로잉 양쪽에서 빠지고, 거절한 쌍은 그대로 남는다
    decide(conn, 1, "confirmed", NOW)
    decide(conn, 2, "rejected", NOW)
    changes = get_changes(conn, before, after)
    assert changes.new_followers == set() and changes.lost_followers == set()
    assert changes.new_following == {E} and changes.unfollowed == {D}
    assert changes.renamed == {(A, C)}
    assert changes.rename_candidates == set()
    assert changes.ambiguous_renames == 0


def test_unsaved_pair_is_still_a_candidate(conn, snap):
    """get_changes는 저장하지 않는다. 저장 전에도 후보로 보여준다."""
    before = snap("2026-12-01", {A: T1}, {})
    after = snap("2026-12-08", {C: T1}, {})
    changes = get_changes(conn, before, after)
    assert changes.rename_candidates == {(A, C)}
    assert changes.lost_followers == {A}
    assert list_links(conn) == []


def test_missing_section_is_unavailable(conn, snap, load):
    before = snap("2026-12-01", {A: T1}, {A: T1})
    no_followers = snap("2026-12-08", None, {C: T1})
    found = scan(conn, before, no_followers)
    assert found.sections["followers"] is None
    assert found.pairs == {(A, C)}  # 팔로잉은 비교할 수 있다

    # 팔로워·팔로잉 파일이 둘 다 없는 ZIP
    unfollowed_only = {FOLLOW + "recently_unfollowed_profiles.json": [labeled(B)]}
    nothing = load(unfollowed_only, day="2026-12-15").import_id
    found = save_candidates(conn, before, nothing, NOW)
    assert not found.available
    assert found.ambiguous is None
    changes = get_changes(conn, before, nothing)
    assert changes.renamed is None
    assert changes.rename_candidates is None
    assert changes.ambiguous_renames is None


def test_decide_unknown_number_is_an_error(conn):
    with pytest.raises(LinkNotFoundError, match="7"):
        decide(conn, 7, "confirmed", NOW)
    with pytest.raises(ValueError):
        decide(conn, 7, "candidate", NOW)


TABLES = ("imports", "sections", "accounts", "relation_items", "my_activity")


def test_version_1_db_is_upgraded(data_dir, load, conn):
    load(export({A: T1, B: T2}, {B: T2}), day="2026-12-01")
    # 4단계까지의 DB(버전 1)를 흉내 낸다
    drop_v3(conn)
    conn.execute("DROP TABLE username_link_evidence")
    conn.execute("DROP TABLE username_links")
    conn.execute("PRAGMA user_version = 1")
    before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in TABLES}
    conn.close()

    with closing(connect(data_dir / "app.db")) as upgraded:
        assert upgraded.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        after = {t: upgraded.execute(f"SELECT * FROM {t}").fetchall() for t in TABLES}
        assert after == before
        assert list_links(upgraded) == []
    # 한 번 더 열어도 그대로다
    with closing(connect(data_dir / "app.db")) as again:
        assert again.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_failed_upgrade_leaves_version_1(data_dir, conn):
    # 새 테이블 이름이 이미 있으면 올리기가 실패한다. 이때 버전과 데이터는 그대로다
    conn.execute("DROP TABLE username_link_evidence")
    conn.execute("PRAGMA user_version = 1")
    conn.close()
    with pytest.raises(sqlite3.OperationalError):
        connect(data_dir / "app.db")
    with closing(sqlite3.connect(data_dir / "app.db")) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        assert not raw.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'username_link_evidence'"
        ).fetchone()


# --- 명령 ---


@pytest.fixture
def run(monkeypatch, capsys, data_dir):
    monkeypatch.setattr(rename_candidates, "DATA_DIR", data_dir)
    monkeypatch.setattr(compare_snapshots, "DATA_DIR", data_dir)

    def run(module, *args):
        code = module.main(list(args))
        return code, capsys.readouterr()

    return run


@pytest.fixture
def two_snapshots(snap):
    snap("2026-12-01", {A: T1, B: T2, D: T3}, {A: T1})
    snap("2026-12-08", {C: T1, B: T2, E: T3}, {C: T1})


def test_command_lists_candidates(run, two_snapshots):
    code, output = run(rename_candidates)
    assert code == 0
    lines = output.out.splitlines()
    assert lines[:4] == [
        "[아이디 변경 후보 2026-12-01 → 2026-12-08]",
        "후보: 2쌍",
        "모호함(최근 비교): 0건",
        "확정: 0쌍, 거절: 0쌍",
    ]
    assert lines[5:11] == [
        f"#1 {A} → {C} (근거: 팔로워, 팔로잉)",
        f"    이전: https://www.instagram.com/{A}/",
        f"    이후: https://www.instagram.com/{C}/",
        f"#2 {D} → {E} (근거: 팔로워)",
        f"    이전: https://www.instagram.com/{D}/",
        f"    이후: https://www.instagram.com/{E}/",
    ]


def test_command_count_prints_no_usernames(run, two_snapshots):
    code, output = run(rename_candidates, "--count")
    assert code == 0
    assert output.out.splitlines() == [
        "[아이디 변경 후보 2026-12-01 → 2026-12-08]",
        "후보: 2쌍",
        "모호함(최근 비교): 0건",
        "확정: 0쌍, 거절: 0쌍",
    ]
    assert "example" not in output.out


def test_command_confirm_and_reject(run, two_snapshots):
    run(rename_candidates, "--count")
    code, output = run(rename_candidates, "confirm", "1")
    assert code == 0
    assert output.out.strip() == f"#1 {A} → {C}: 확정함"
    code, output = run(rename_candidates, "reject", "2")
    assert code == 0
    assert output.out.strip() == f"#2 {D} → {E}: 거절함"

    code, output = run(rename_candidates)
    assert "확정: 1쌍, 거절: 1쌍" in output.out
    assert "#" not in output.out  # 결정하지 않은 후보가 없다

    code, output = run(compare_snapshots)
    assert code == 0
    assert "아이디 변경 확정 1쌍, 후보 0쌍(모호함 0)" in output.out.splitlines()
    assert "새 팔로워: 1명" in output.out  # E만 남는다
    assert "example" not in output.out


def test_command_unknown_number(run, two_snapshots):
    code, output = run(rename_candidates, "confirm", "9")
    assert code == 1
    assert "9번 후보가 없습니다" in output.err


def test_command_without_db(run, data_dir):
    code, output = run(rename_candidates, "--count")
    assert code == 1
    assert "저장된 스냅샷이 없습니다" in output.err
    assert not (data_dir / "app.db").exists()  # 빈 DB를 만들지 않는다


def test_command_needs_two_snapshots(run, snap):
    snap("2026-12-01", {A: T1}, {})
    code, output = run(rename_candidates, "--count")
    assert code == 1
    assert "두 개 이상" in output.err
