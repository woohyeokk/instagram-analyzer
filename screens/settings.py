"""설정 화면. Graph API 토큰을 저장·확인·삭제한다. 토큰 값은 일부도 보여주지 않는다.

세션 값
  settings_notice  다음에 그릴 때 한 번 보일 (종류, 문장)
  token_round      저장한 뒤 입력칸을 비우기 위해 바꾸는 번호
"""

from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from instagram_analyzer.account_session import data_dir, folder_label
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.import_flow import error_message
from instagram_analyzer.kst import format_kst
from instagram_analyzer.token_store import (
    TokenError,
    connect_token,
    delete_token,
    load_token,
    token_path,
)

ERRORS = (GraphApiError, TokenError, OSError)


def account_label(username: str | None, account_id: str) -> str:
    return f"@{username} (ID {account_id})" if username else f"ID {account_id}"


def show_status(folder: Path) -> None:
    st.subheader("연결 상태", anchor=False)
    try:
        stored = load_token(folder)
    except ERRORS as error:
        st.error(error_message(error))
    else:
        if stored is None:
            st.info("저장된 토큰이 없습니다.")
            return
        with st.container(border=True):
            st.markdown("**토큰**: 저장됨")
            st.markdown(f"**저장 시각**: {format_kst(stored.saved_at)} (한국 시간)")
            st.markdown("**연결된 계정**")
            st.text(account_label(stored.username, stored.account_id))
    if st.button("토큰 삭제", key="delete_token", icon=":material/delete:"):
        try:
            delete_token(folder)
        except OSError as error:
            st.error(error_message(error))
        else:
            st.session_state["settings_notice"] = ("success", "토큰을 삭제했습니다.")
            st.rerun()
    st.caption(
        "이 PC의 토큰 파일만 지웁니다. 토큰 자체를 취소하려면 Meta 대시보드에서 해야 합니다."
    )


def show_form(folder: Path) -> None:
    state = st.session_state
    st.subheader("토큰 저장", anchor=False)
    st.caption(
        "Meta 대시보드에서 만든 시스템 사용자 액세스 토큰을 붙여넣으세요. "
        f"연결이 확인된 때만 이 PC의 {folder_label()}/secrets 폴더에 저장합니다."
    )
    with st.form("token_form"):
        token = st.text_input(
            "액세스 토큰", type="password", key=f"token_{state.get('token_round', 0)}"
        )
        submitted = st.form_submit_button(
            "저장하고 연결 확인", key="save_token", type="primary"
        )
    if not submitted:
        return
    try:
        with st.spinner("연결을 확인하는 중..."):
            connect_token(folder, token, datetime.now(UTC))
    except ERRORS as error:
        st.error(f"저장하지 않았습니다. {error_message(error)}")
        if token_path(folder).exists():
            st.caption("전에 저장한 토큰은 그대로 있습니다.")
        return
    state["settings_notice"] = ("success", "연결을 확인하고 저장했습니다.")
    state["token_round"] = state.get("token_round", 0) + 1
    st.rerun()


st.title("설정", anchor=False)
st.caption("Instagram Graph API 연결")
if notice := st.session_state.pop("settings_notice", None):
    getattr(st, notice[0])(notice[1])
show_status(data_dir())
show_form(data_dir())
