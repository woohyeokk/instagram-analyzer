"""설정 화면. Graph API 토큰(값은 일부도 보여주지 않는다), 랭킹의 가중치·제외 목록, 백업.

세션 값
  settings_notice  다음에 그릴 때 한 번 보일 (종류, 문장)
  token_round      저장한 뒤 입력칸을 비우기 위해 바꾸는 번호
  ranking_notice   랭킹 부분에 한 번 보일 (종류, 문장)
  ranking_round    저장한 값을 랭킹 입력칸에 다시 채우기 위해 바꾸는 번호
  backup_notice    백업 부분에 한 번 보일 (종류, 문장)
  backup_round     백업 폴더 입력칸을 비우기 위해 바꾸는 번호
"""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from instagram_analyzer import kst
from instagram_analyzer.account_session import data_dir, folder_label
from instagram_analyzer.backup import (
    BackupError,
    backup_source,
    backup_table,
    create_backup,
    last_backup_text,
    list_backups,
    load_folder,
    location_label,
    reset_folder,
    save_folder,
    size_text,
)
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.import_flow import error_message
from instagram_analyzer.kst import format_kst
from instagram_analyzer.ranking import DEFAULT_WEIGHTS, ITEMS
from instagram_analyzer.ranking_settings import (
    MAX_WEIGHT,
    RankingSettings,
    RankingSettingsError,
    clean_username,
    load_settings,
    save_settings,
)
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


# ---- 랭킹 ----


def save_ranking(folder: Path, settings: RankingSettings, message: str) -> None:
    state = st.session_state
    try:
        save_settings(folder, settings)
    except OSError as error:
        st.error(error_message(error))
        return
    state["ranking_notice"] = ("success", message)
    state["ranking_round"] = state.get("ranking_round", 0) + 1
    st.rerun()


def show_weights(folder: Path, settings: RankingSettings, number: int) -> None:
    st.markdown("**가중치** · 종합 점수 = 항목별 값 × 가중치의 합")
    with st.form(f"weights_form_{number}"):
        weights = {
            key: column.number_input(
                label,
                min_value=0,
                max_value=MAX_WEIGHT,
                value=settings.weights[key],
                key=f"weight_{key}_{number}",
            )
            for column, (key, label) in zip(st.columns(len(ITEMS)), ITEMS.items(), strict=True)
        }
        left, right, _ = st.columns([1, 1, 3])
        saved = left.form_submit_button(
            "가중치 저장", key="save_weights", type="primary", width="stretch"
        )
        reset = right.form_submit_button("기본값으로", key="reset_weights", width="stretch")
    if saved:
        save_ranking(folder, replace(settings, weights=weights), "가중치를 저장했습니다.")
    if reset:
        default = replace(settings, weights=dict(DEFAULT_WEIGHTS))
        save_ranking(folder, default, "가중치를 기본값으로 되돌렸습니다.")


def show_excluded(folder: Path, settings: RankingSettings, number: int) -> None:
    names = settings.excluded
    st.markdown(f"**제외 목록** · {len(names):,}개")
    st.caption(
        "랭킹에서 뺄 아이디입니다. 지금 보고 있는 내 계정은 넣지 않아도 빠집니다."
    )
    with st.form(f"exclude_form_{number}", border=False):
        left, right = st.columns([3, 1], vertical_alignment="bottom")
        text = left.text_input("제외할 아이디", key=f"exclude_{number}")
        added = right.form_submit_button("제외 목록에 넣기", key="add_excluded", width="stretch")
    if added:
        try:
            name = clean_username(text)
        except RankingSettingsError as error:
            st.error(str(error))
        else:
            if name in names:
                st.info("이미 제외 목록에 있습니다.")
            else:
                added_names = replace(settings, excluded=[*names, name])
                save_ranking(folder, added_names, "제외 목록에 넣었습니다.")
    for name in names:
        left, right = st.columns([3, 1], vertical_alignment="center")
        left.text(name)
        if right.button("빼기", key=f"include_{name}", width="stretch"):
            rest = replace(settings, excluded=[other for other in names if other != name])
            save_ranking(folder, rest, "제외 목록에서 뺐습니다.")


def show_ranking_settings(folder: Path) -> None:
    st.subheader("랭킹", anchor=False)
    if notice := st.session_state.pop("ranking_notice", None):
        getattr(st, notice[0])(notice[1])
    try:
        settings = load_settings(folder)
    except RankingSettingsError as error:
        st.warning(f"{error} 여기서 저장하면 기본값에서 시작해 새로 만듭니다.")
        settings = RankingSettings()
    except OSError as error:
        st.error(error_message(error))
        return
    number = st.session_state.get("ranking_round", 0)
    show_weights(folder, settings, number)
    show_excluded(folder, settings, number)


# ---- 백업 ----


def backup_error(error: Exception) -> str:
    return str(error) if isinstance(error, BackupError) else error_message(error)


def show_backup_button(root: Path, folder: Path | None) -> None:
    if not st.button(
        "백업 만들기", key="create_backup", type="primary", icon=":material/archive:"
    ):
        return
    try:
        with st.spinner("백업을 만들고 확인하는 중..."):
            result = create_backup(root, folder, kst.now())
    except (BackupError, sqlite3.Error, OSError) as error:
        st.error(f"백업하지 못했습니다. {backup_error(error)}")
        return
    made = (
        f"`{location_label(folder)}\\{result.name}`"
        f" · 파일 {result.file_count:,}개 · {size_text(result.size)}"
    )
    st.session_state["backup_notice"] = (
        ("error", f"백업을 만들었지만 확인에 실패했습니다: {result.problem}  \n{made}")
        if result.problem
        else ("success", f"백업을 만들었습니다. 확인 완료  \n{made}")
    )
    st.rerun()


def show_backup_list(root: Path, folder: Path | None) -> None:
    try:
        backups = list_backups(root, folder)
    except OSError as error:
        st.error(error_message(error))
        return
    st.markdown(f"**{last_backup_text(backups, kst.today())}** · 백업 {len(backups):,}개")
    if backups:
        st.dataframe(
            backup_table(backups), hide_index=True, height=min(38 + 35 * len(backups), 250)
        )


def show_backup_folder(root: Path, folder: Path | None) -> None:
    state = st.session_state
    st.markdown(f"**백업 폴더**: `{location_label(folder)}`" + " (기본)" * (folder is None))
    if folder is None:
        st.caption(
            "기본 위치는 같은 PC 안이라 PC가 고장 나면 백업도 함께 잃습니다. "
            "백업 파일을 외장 드라이브나 클라우드 폴더로 복사해 두세요."
        )
    with st.form("backup_folder_form"):
        text = st.text_input(
            "백업 폴더 바꾸기",
            key=f"backup_folder_{state.get('backup_round', 0)}",
            placeholder="예: E:\\instagram-backup",
        )
        left, right, _ = st.columns([1, 1, 3])
        saved = left.form_submit_button("폴더 저장", key="save_backup_folder", width="stretch")
        reset = right.form_submit_button(
            "기본 위치로", key="reset_backup_folder", width="stretch"
        )
    if not saved and not reset:
        return
    try:
        if saved:
            save_folder(root, text)
        else:
            reset_folder(root)
    except (BackupError, OSError) as error:
        st.error(backup_error(error))
        return
    state["backup_notice"] = ("success", "백업 폴더를 바꿨습니다. 전에 만든 백업은 옮기지 않습니다.")
    state["backup_round"] = state.get("backup_round", 0) + 1
    st.rerun()


def show_backup() -> None:
    st.subheader("백업", anchor=False)
    st.caption(
        "모든 계정의 데이터를 ZIP 파일 하나로 만듭니다. 토큰은 넣지 않습니다. "
        "버튼을 눌렀을 때만 만듭니다."
    )
    if notice := st.session_state.pop("backup_notice", None):
        getattr(st, notice[0])(notice[1])
    root, folder = backup_source(), None
    try:
        folder = load_folder(root)
    except (BackupError, OSError) as error:
        st.warning(f"{backup_error(error)} 지금은 기본 위치를 씁니다. 폴더를 다시 저장하세요.")
    show_backup_button(root, folder)
    show_backup_list(root, folder)
    show_backup_folder(root, folder)


st.title("설정", anchor=False)
st.caption("Instagram Graph API 연결")
if notice := st.session_state.pop("settings_notice", None):
    getattr(st, notice[0])(notice[1])
show_status(data_dir())
show_form(data_dir())
if token_path(data_dir()).exists():  # 랭킹 화면과 같은 규칙: 토큰이 있는 계정만
    with st.container(key="ranking_settings"):
        show_ranking_settings(data_dir())
with st.container(key="backup_settings"):
    show_backup()
