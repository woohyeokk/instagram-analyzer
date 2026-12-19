"""관계 화면. 계산과 표 만들기는 instagram_analyzer.relation_view에 있다.

세션 값
  pair         보고 있는 (이전 id, 이후 id). 가져오기 화면에서도 정한다
  saved_pairs  이 세션에서 후보를 이미 저장한 (이전 id, 이후 id)
  card         목록을 보고 있는 카드
"""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import streamlit as st

from instagram_analyzer.account_menu import escape_markdown
from instagram_analyzer.account_session import db_path
from instagram_analyzer.compare import Snapshot, list_snapshots
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import EXPECTED_ERRORS, error_message
from instagram_analyzer.relation_view import (
    LOST_NOTE,
    RENAMES,
    SORTS,
    STATUS_LABELS,
    Card,
    RelationsView,
    RenameRow,
    all_renames,
    choose_pair,
    list_table,
    load_view,
    profile_url,
    snapshot_labels,
)
from instagram_analyzer.renames import LinkNotFoundError, decide, save_candidates

STATUS_COLORS = {"candidate": "orange", "confirmed": "green", "rejected": "gray"}
# 카드 버튼: 제목과 큰 숫자를 두 줄로, 카드 높이를 비슷하게 보이게 한다.
CARD_STYLE = """
<style>
[class*="st-key-card_"] button { min-height: 6.5rem; }
[class*="st-key-card_"] button p { white-space: normal; }
[class*="st-key-card_"] button p strong { font-size: 1.5rem; line-height: 1.5; }
[class*="st-key-card_renames"] button p strong,
[class*="st-key-card_"] button:disabled p strong { font-size: 1rem; }
</style>
"""


def choose_snapshots(
    snapshots: list[Snapshot],
) -> tuple[Snapshot | None, Snapshot]:
    """비교할 두 스냅샷을 고른다. 이전에는 이후보다 앞선 것만 나온다."""
    labels = snapshot_labels(snapshots)
    state = st.session_state
    if len(snapshots) == 1:
        st.caption(f"기준일 {labels[snapshots[0].id]} · 스냅샷이 하나뿐입니다.")
        return None, snapshots[0]

    # 상자에서 방금 고른 값이 있으면 그것을, 없으면 저장해 둔 쌍을 쓴다.
    saved = state.get("pair") or (None, None)
    before, after = choose_pair(
        snapshots,
        (state.get("before_id", saved[0]), state.get("after_id", saved[1])),
    )
    state["before_id"], state["after_id"] = state["pair"] = (before.id, after.id)

    ids = [snapshot.id for snapshot in snapshots]
    left, right, _ = st.columns([1, 1, 2])
    left.selectbox(
        "이전 스냅샷(기준일)",
        ids[: ids.index(after.id)],
        format_func=labels.get,
        key="before_id",
    )
    right.selectbox(
        "이후 스냅샷(기준일)", ids[1:], format_func=labels.get, key="after_id"
    )
    return before, after


def save_candidates_once(conn: sqlite3.Connection, pair: tuple[int, int]) -> None:
    """같은 두 스냅샷의 후보는 세션에서 한 번만 저장한다."""
    saved = st.session_state.setdefault("saved_pairs", set())
    if pair not in saved:
        save_candidates(conn, *pair, datetime.now(UTC))
        saved.add(pair)


# ---- 카드 ----


def open_card(key: str) -> None:
    st.session_state["card"] = key


def show_cards(cards: list[Card], columns: int) -> None:
    for column, card in zip(st.columns(columns), cards, strict=False):
        column.button(
            f"{card.title}  \n**{card.count}**",
            key=f"card_{card.key}",
            type="primary" if st.session_state.get("card") == card.key else "secondary",
            width="stretch",
            disabled=not card.available,
            on_click=open_card,
            args=(card.key,),
        )
        if card.note:
            column.caption(card.note)


def show_list(card: Card) -> None:
    st.subheader(card.title, anchor=False)
    if card.rows is None:
        st.info("비교 불가: 스냅샷에 필요한 파일이 없어 계산할 수 없습니다. 0명이라는 뜻이 아닙니다.")
        return
    if card.key == "lost_followers":
        st.info(LOST_NOTE)
    left, right = st.columns([2, 1], vertical_alignment="bottom")
    search = left.text_input("아이디 검색", key="search", placeholder="일부만 입력해도 됩니다")
    sort = right.segmented_control("정렬", SORTS, default=SORTS[0], required=True, key="sort")
    table = list_table(card.rows, search, sort)
    st.caption(f"{len(table['아이디']):,}명 표시 / 전체 {len(card.rows):,}명 · 시각은 한국 시간")
    st.dataframe(
        table,
        hide_index=True,
        height=min(38 + 35 * max(len(table["아이디"]), 1), 600),
        column_config={
            "프로필": st.column_config.LinkColumn("프로필", display_text="프로필 열기")
        },
    )


# ---- 아이디 변경 ----


def decide_pair(link_id: int, status: str) -> None:
    """버튼 콜백. 화면을 다시 그리기 전에 저장하므로 카드 숫자에 바로 반영된다."""
    try:
        with closing(connect(db_path())) as conn:
            decide(conn, link_id, status, datetime.now(UTC))
    except LinkNotFoundError:
        st.session_state["decide_error"] = "저장된 후보를 찾지 못했습니다."
    except EXPECTED_ERRORS as error:
        st.session_state["decide_error"] = error_message(error)


def profile_link(username: str) -> str:
    return f"[{escape_markdown(username)}]({profile_url(username)})"


def show_rename(row: RenameRow, place: str) -> None:
    with st.container(border=True):
        info, status, confirm, reject = st.columns(
            [5, 1, 2, 1.3], vertical_alignment="center"
        )
        info.markdown(f"{profile_link(row.old)} → {profile_link(row.new)}")
        info.caption("근거(같은 팔로우 시각): " + " · ".join(row.evidence))
        status.badge(STATUS_LABELS[row.status], color=STATUS_COLORS[row.status])
        for column, label, value in (
            (confirm, "같은 사람으로 확정", "confirmed"),
            (reject, "다른 사람", "rejected"),
        ):
            column.button(
                label,
                key=f"{place}_{value}_{row.link_id or (row.old, row.new)}",
                disabled=row.link_id is None or row.status == value,
                width="stretch",
                on_click=decide_pair,
                args=(row.link_id, value),
            )


def show_renames(conn: sqlite3.Connection, rows: list[RenameRow] | None) -> None:
    st.subheader("⑦ 아이디 변경 후보", anchor=False)
    st.warning(
        "팔로우 시각이 같다는 것만 근거이고 같은 사람이라는 보장은 없으니 "
        "두 프로필을 직접 열어 확인하세요."
    )
    if error := st.session_state.pop("decide_error", None):
        st.error(error)
    st.markdown("**선택한 두 스냅샷에서 찾은 쌍**")
    if rows is None:
        st.info("비교 불가: 두 스냅샷에 팔로워·팔로잉 파일이 함께 없어 후보를 찾을 수 없습니다.")
    elif not rows:
        st.write("찾은 쌍이 없습니다.")
    for row in rows or []:
        show_rename(row, "compared")
    saved = all_renames(conn)
    with st.expander(f"다른 비교에서 찾은 후보까지 전체 목록 ({len(saved)}쌍)"):
        for row in saved:
            show_rename(row, "all")


# ---- 화면 ----


def show_view(conn: sqlite3.Connection, view: RelationsView, has_before: bool) -> None:
    summary = view.summary
    for column, (label, value) in zip(
        st.columns(3),
        (
            ("팔로워", summary.followers),
            ("팔로잉", summary.following),
            ("맞팔", summary.mutual),
        ),
        strict=True,
    ):
        column.metric(label, value, border=True)
    st.caption(summary.basis)

    st.markdown("**한쪽만 팔로우하는 계정** (이후 스냅샷 기준)")
    show_cards(view.relation_cards, 2)
    st.markdown("**변화** (이전 → 이후)")
    show_cards(view.change_cards, 5)

    st.divider()
    selected = st.session_state.get("card")
    if selected == RENAMES and has_before:
        show_renames(conn, view.renames)
        return
    for card in view.relation_cards + view.change_cards:
        if card.key == selected and card.available:
            show_list(card)
            return
    st.caption("카드를 누르면 여기에 목록이 나옵니다.")


def main() -> None:
    st.title("관계", anchor=False)
    st.html(CARD_STYLE)
    path = db_path()
    # connect()는 없는 DB를 새로 만들므로 먼저 확인한다.
    if path.exists():
        with closing(connect(path)) as conn:
            if snapshots := list_snapshots(conn):
                before, after = choose_snapshots(snapshots)
                if before:
                    save_candidates_once(conn, (before.id, after.id))
                view = load_view(conn, before.id if before else None, after.id)
                show_view(conn, view, before is not None)
                return
    st.info("저장된 스냅샷이 없습니다. 인스타그램에서 받은 ZIP을 먼저 가져오세요.")
    st.page_link("screens/imports.py", label="가져오기 화면으로", icon=":material/upload_file:")


try:
    main()
except EXPECTED_ERRORS as error:
    st.error(error_message(error))
