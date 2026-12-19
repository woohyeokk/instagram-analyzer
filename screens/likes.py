"""좋아요 붙여넣기 화면. 해석은 likes_paste, 저장과 표는 likes_store에 있다.

세션 값
  likes_extraction  저장 전의 해석 결과(Extraction)
  likes_notice      다음에 그릴 때 한 번 보일 (종류, 문장)
  likes_round       저장한 뒤 입력칸을 모두 비우기 위해 바꾸는 번호
  likes_preview     새로 붙여넣으면 표의 체크를 처음으로 돌리기 위해 바꾸는 번호
"""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from instagram_analyzer.account_session import data_dir, db_path
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import EXPECTED_ERRORS, error_message
from instagram_analyzer.likes_paste import Extraction, extract
from instagram_analyzer.likes_store import (
    INCLUDE,
    KIND_LABELS,
    Post,
    completion_line,
    find_post,
    list_posts,
    paste_table,
    post_labels,
    preview_table,
    save_paste,
)
from instagram_analyzer.paste_box import paste_box
from instagram_analyzer.token_store import TokenError, load_token


def choose_post(posts: list[Post], number: int) -> Post | None:
    st.subheader("1. 게시물 고르기", anchor=False)
    url = st.text_input(
        "게시물 주소로 찾기 (선택)",
        key=f"likes_url_{number}",
        placeholder="https://www.instagram.com/p/…/",
    )
    found = find_post(posts, url)
    if url.strip() and found is None:
        st.warning("저장된 게시물 가운데 이 주소와 같은 것이 없습니다.")
    labels = post_labels(posts)
    # 세션 값을 바꿔 고르면, 바로 이어서 붙여넣을 때 브라우저의 예전 값이 선택을 지운다.
    # 그래서 주소로 찾은 게시물마다 새 상자를 만들고 그 게시물을 기본값으로 둔다.
    selected = st.selectbox(
        "게시물",
        list(labels),
        index=posts.index(found) if found else None,
        key=f"likes_post_{number}_{found.media_id if found else ''}",
        format_func=lambda media_id: labels.get(media_id, media_id),
        placeholder="좋아요 목록을 복사한 게시물을 고르세요",
    )
    return next((post for post in posts if post.media_id == selected), None)


def read_paste(html: str, text: str) -> None:
    """해석해서 세션에만 둔다. 저장은 저장 버튼을 눌렀을 때만 한다."""
    state = st.session_state
    state["likes_preview"] = state.get("likes_preview", 0) + 1
    state["likes_extraction"] = extract(html, text)


def show_input(number: int) -> None:
    st.subheader("2. 좋아요 목록 붙여넣기", anchor=False)
    st.caption(
        "PC 브라우저에서 내 게시물의 좋아요 목록을 끝까지 펼친 뒤 드래그해 Ctrl+C로 복사하세요. "
        "나눠 붙여넣은 목록은 합쳐지지 않습니다."
    )
    problem = st.container()
    try:
        pasted = paste_box(f"likes_box_{number}")
        with st.expander("글자로 붙여넣기 (위 칸이 안 될 때)"):
            text = st.text_area("좋아요 목록 글자", key=f"likes_text_{number}")
            read_text = st.button("글자에서 아이디 찾기", key="likes_read_text")
        if pasted:
            read_paste(pasted.html, pasted.text)
        elif read_text:
            read_paste("", text)
    except EXPECTED_ERRORS as error:
        # 전에 붙여넣은 결과가 이번 것으로 보이지 않게 비운다.
        st.session_state.pop("likes_extraction", None)
        problem.error(error_message(error))


def my_username(folder: Path) -> str | None:
    try:
        stored = load_token(folder)
    except TokenError:  # 내 계정 표시에만 쓰므로 읽지 못해도 계속한다
        return None
    return stored.username if stored else None


def save(folder: Path, post: Post, extraction: Extraction, included: set[str]) -> None:
    state = st.session_state
    try:
        with closing(connect(db_path())) as conn:
            result = save_paste(
                conn, folder, post.media_id, extraction, included, datetime.now(UTC)
            )
    except EXPECTED_ERRORS as error:
        st.error(error_message(error))
        return
    if result.is_new:
        state["likes_notice"] = ("success", f"좋아요 {result.liker_count:,}명을 저장했습니다.")
    else:
        state["likes_notice"] = (
            "info",
            f"이미 저장한 붙여넣기입니다 (저장된 인원 {result.liker_count:,}명).",
        )
    del state["likes_extraction"]
    state["likes_round"] = state.get("likes_round", 0) + 1
    st.rerun()


def show_preview(folder: Path, post: Post | None, extraction: Extraction) -> None:
    st.subheader("3. 확인하고 저장", anchor=False)
    summary = st.container()  # 완료율은 표의 체크에 따라 바뀌므로 표를 그린 뒤 채운다
    table = preview_table(extraction, my_username(folder))
    edited = st.data_editor(
        table,
        key=f"likes_table_{st.session_state['likes_preview']}",
        hide_index=True,
        disabled=[name for name in table if name != INCLUDE],
    )
    included = {
        name for name, checked in zip(table["아이디"], edited[INCLUDE], strict=True) if checked
    }
    summary.markdown(f"**{completion_line(len(included), post)}**")
    found = f"방식: {KIND_LABELS[extraction.kind]} · 찾은 사람 {len(extraction.likers):,}명"
    if extraction.kind == "html":
        found += f" · 링크 {extraction.link_count:,}개(프로필 {extraction.profile_links:,}개)"
    summary.caption(found)
    if unsure := sum(liker.needs_check for liker in extraction.likers):
        summary.warning(
            f"확인 필요 {unsure:,}명: 아이디가 아니라 앞사람의 표시 이름일 수 있습니다. "
            "아이디가 아니면 체크를 푸세요."
        )
    if post is None:
        st.info("저장하려면 위에서 게시물을 고르세요.")
    if st.button(
        "저장", key="likes_save", type="primary", icon=":material/save:", disabled=post is None
    ):
        save(folder, post, extraction, included)


def main() -> None:
    st.title("좋아요 붙여넣기", anchor=False)
    posts = []
    if db_path().exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
        with closing(connect(db_path())) as conn:
            posts = list_posts(conn)
            history = paste_table(conn)
    if not posts:
        st.info("저장된 게시물이 없습니다. 가져오기 화면에서 Graph API 새로 받기를 먼저 하세요.")
        st.page_link(
            "screens/imports.py", label="가져오기 화면 열기", icon=":material/upload_file:"
        )
        return

    if notice := st.session_state.pop("likes_notice", None):
        getattr(st, notice[0])(notice[1])
    number = st.session_state.get("likes_round", 0)
    post = choose_post(posts, number)
    show_input(number)
    if extraction := st.session_state.get("likes_extraction"):
        show_preview(data_dir(), post, extraction)

    st.subheader("붙여넣기 기록", anchor=False)
    if history["게시물"]:
        st.dataframe(history, hide_index=True)
    else:
        st.write("아직 저장한 붙여넣기가 없습니다.")


try:
    main()
except EXPECTED_ERRORS as error:
    st.error(error_message(error))
