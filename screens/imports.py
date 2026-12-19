"""가져오기 화면. 저장·비교·후보 저장 흐름은 instagram_analyzer.import_flow에 있다.

세션 값
  import_outcome  마지막 가져오기 결과(ImportReport) 또는 오류 문장(str)
  upload_round    올리기 상자를 비우기 위해 바꾸는 번호
  pair            관계 화면에서 열 (이전 id, 이후 id)
"""

from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import Connection

import streamlit as st

from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import (
    ALREADY_IMPORTED,
    EXPECTED_ERRORS,
    FIRST_SNAPSHOT,
    ImportReport,
    change_lines,
    error_message,
    find_new_zips,
    history_table,
    import_from_folder,
    import_upload,
    section_table,
)
from instagram_analyzer.settings import data_dir, db_path


def run_import(action: Callable[[Connection], ImportReport]) -> None:
    """가져오기를 실행하고 결과를 세션에 남긴 뒤 화면을 새로 그린다."""
    state = st.session_state
    try:
        with (
            st.spinner("가져와서 직전 스냅샷과 비교하는 중..."),
            closing(connect(db_path())) as conn,
        ):
            report = action(conn)
    except EXPECTED_ERRORS as error:
        state["import_outcome"] = error_message(error)
    else:
        state["import_outcome"] = report
        if report.result.is_new:
            # 관계 화면이 이번 비교(없으면 기본값)로 열리게 한다.
            state["pair"] = report.pair
            if report.pair:
                state.setdefault("saved_pairs", set()).add(report.pair)
    # 올리기 상자를 비워 같은 파일을 다시 처리하지 않고 메모리도 돌려준다.
    state["upload_round"] = state.get("upload_round", 0) + 1
    st.rerun()


def show_outcome(outcome: ImportReport | str) -> None:
    if isinstance(outcome, str):
        st.error(outcome)
        return
    result = outcome.result
    if not result.is_new:
        st.info(f"{ALREADY_IMPORTED} (기준일 {result.snapshot_date})")
        return
    with st.container(border=True):
        st.success(f"새 스냅샷을 가져왔습니다 (기준일 {result.snapshot_date})")
        left, right = st.columns([3, 2])
        left.markdown("**섹션별 건수**")
        left.dataframe(section_table(result), hide_index=True, height="content")
        if outcome.changes is None:
            right.markdown("**직전 스냅샷과 비교**")
            right.info(FIRST_SNAPSHOT)
        else:
            right.markdown(
                f"**직전 스냅샷과 비교** ({outcome.previous.date} → {result.snapshot_date})"
            )
            right.markdown("\n".join(f"- {line}" for line in change_lines(outcome.changes)))
        if right.button("관계 화면에서 보기", type="primary", icon=":material/group:"):
            st.session_state["pair"] = outcome.pair
            st.switch_page("screens/relations.py")


def show_upload(folder: Path) -> None:
    st.subheader("ZIP 올리기", anchor=False)
    upload = st.file_uploader(
        "인스타그램에서 받은 ZIP(JSON 형식)을 끌어다 놓으세요",
        type="zip",
        key=f"upload_{st.session_state.get('upload_round', 0)}",
    )
    if upload is not None:
        run_import(
            lambda conn: import_upload(
                conn, folder, upload.name, upload.getbuffer(), datetime.now(UTC)
            )
        )


def show_folder(folder: Path, new_zips: list[Path]) -> None:
    st.subheader("폴더에서 찾기", anchor=False)
    st.caption("data/raw 폴더에 직접 넣어 둔 ZIP 가운데 아직 가져오지 않은 것입니다.")
    if not new_zips:
        st.write("새 ZIP이 없습니다.")
    for path in new_zips:
        name = path.relative_to(folder).as_posix()
        left, right = st.columns([5, 1], vertical_alignment="center")
        left.text(name)
        if right.button("가져오기", key=f"import_{name}", width="stretch"):
            run_import(
                lambda conn, path=path: import_from_folder(
                    conn, folder, path, datetime.now(UTC)
                )
            )


def main() -> None:
    st.title("가져오기", anchor=False)
    folder = data_dir()
    show_upload(folder)
    if outcome := st.session_state.get("import_outcome"):
        show_outcome(outcome)

    history = None
    if db_path().exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
        with closing(connect(db_path())) as conn:
            new_zips = find_new_zips(conn, folder)
            history = history_table(conn)
    else:
        new_zips = find_new_zips(None, folder)
    show_folder(folder, new_zips)

    st.subheader("가져오기 기록", anchor=False)
    if history and history["기준일"]:
        st.dataframe(history, hide_index=True)
    else:
        st.write("아직 가져온 ZIP이 없습니다.")


try:
    main()
except EXPECTED_ERRORS as error:
    st.error(error_message(error))
