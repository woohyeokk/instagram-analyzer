"""이 브라우저 탭이 보고 있는 계정. 탭마다 따로 기억하도록 st.session_state에만 둔다.

세션 값
  account_id     보고 있는 계정
  account_menu   계정 목록이 펼쳐져 있는지(popover)
  account_go_to  계정을 바꾼 뒤 열 화면
  account_error  다음에 그릴 때 한 번 보일 오류
"""

from pathlib import Path

import streamlit as st

from instagram_analyzer.accounts import (
    MAIN,
    Account,
    account_folder,
    add_account,
    last_id,
    list_ids,
    load_account,
    remember,
)
from instagram_analyzer.settings import data_root, fixed_data_dir

MENU = "account_menu"
GO_TO = "account_go_to"
ERROR = "account_error"
SAVE_FAILED = "계정 설정을 저장하지 못했습니다. 디스크 공간과 폴더 권한을 확인하세요."
# 입력칸 이름에 붙는 번호. 0으로 되돌리면 브라우저에 남은 예전 계정의 입력이 다시 보이므로
# 계정을 바꿀 때 지우지 않고 하나씩 올린다.
ROUNDS = (
    *("upload_round", "token_round", "likes_round", "likes_preview", "ranking_round"),
    "backup_round",
)


def _enter(account_id: str) -> None:
    """앞 계정의 세션 값(비교 날짜, 미리보기, 결과 등)을 모두 지우고 계정을 바꾼다."""
    state = st.session_state
    rounds = {name: state.get(name, 0) + 1 for name in ROUNDS}
    for key in list(state):
        del state[key]
    for name, number in rounds.items():
        state[name] = number
    state["account_id"] = account_id


def current_id() -> str:
    """보고 있는 계정. 새로 연 탭은 마지막으로 고른 계정으로 시작한다."""
    if fixed_data_dir():
        return MAIN
    root, state = data_root(), st.session_state
    if "account_id" not in state:
        state["account_id"] = last_id(root)
    elif state["account_id"] not in list_ids(root):  # 보는 중에 폴더가 사라졌다
        _enter(last_id(root))
    return state["account_id"]


def data_dir() -> Path:
    return fixed_data_dir() or account_folder(data_root(), current_id())


def db_path() -> Path:
    return data_dir() / "app.db"


def folder_label() -> str:
    """안내 문장에 쓸 폴더 이름."""
    account_id = current_id()
    return "data" if account_id == MAIN else f"data/accounts/{account_id}"


def current_account() -> Account:
    return load_account(current_id(), data_dir())


def other_accounts() -> list[Account]:
    root, current = data_root(), current_id()
    return [
        load_account(account_id, account_folder(root, account_id))
        for account_id in list_ids(root)
        if account_id != current
    ]


# ---- 버튼 콜백 ----


def choose(account_id: str) -> None:
    _enter(account_id)
    st.session_state[MENU] = False
    try:
        remember(data_root(), account_id)
    except OSError:
        st.session_state[ERROR] = SAVE_FAILED


def add() -> None:
    try:
        account_id = add_account(data_root())
    except OSError:
        st.session_state[ERROR] = SAVE_FAILED
        return
    _enter(account_id)
    st.session_state[MENU] = False
    st.session_state[GO_TO] = "screens/imports.py"
