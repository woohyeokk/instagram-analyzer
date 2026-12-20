"""랭킹 화면. 집계와 표 만들기는 instagram_analyzer.ranking에 있다."""

from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from instagram_analyzer import kst
from instagram_analyzer.account_session import data_dir, db_path
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import EXPECTED_ERRORS, error_message
from instagram_analyzer.ranking import (
    MONTHS,
    Period,
    Ranking,
    change_label,
    custom_periods,
    has_interactions,
    load_ranking,
    month_periods,
    ranking_table,
    scope_lines,
)
from instagram_analyzer.ranking_settings import (
    RankingSettings,
    RankingSettingsError,
    load_settings,
)
from instagram_analyzer.token_store import TokenError, load_token

ALL, CUSTOM = "전체", "직접 지정"
FIRST_DAY = date(2010, 10, 6)  # 인스타그램이 나온 날. 이보다 앞선 기록은 없다


def choose_period() -> tuple[Period | None, Period | None] | None:
    """(이번 구간, 비교 구간). 전체는 (None, None). 날짜를 덜 골랐으면 None."""
    today = kst.today()
    left, right = st.columns([2, 1], vertical_alignment="bottom")
    choices = [*MONTHS, ALL, CUSTOM]
    choice = left.segmented_control(
        "기간", choices, default=choices[0], required=True, key="ranking_period"
    )
    if choice == ALL:
        st.markdown("**전체 기간** · 순위 변화는 비교하지 않습니다.")
        return None, None
    if choice == CUSTOM:
        days = right.date_input(
            "시작일과 마지막 날",
            (month_periods(today, 1)[0].start, today),
            min_value=FIRST_DAY,
            max_value=today,
            format="YYYY-MM-DD",
            key="ranking_days",
        )
        if len(days) < 2:
            st.info("마지막 날을 고르세요.")
            return None
        period, previous = custom_periods(*days)
    else:
        period, previous = month_periods(today, MONTHS[choice])
    st.markdown(f"**이번 구간** {period} · **비교 구간** {previous}")
    return period, previous


def read_settings(folder: Path) -> RankingSettings:
    try:
        return load_settings(folder)
    except RankingSettingsError as error:
        st.warning(
            f"{error} 기본 가중치를 쓰고 제외 목록은 적용하지 않았습니다. "
            "설정 화면에서 다시 저장하세요."
        )
        return RankingSettings()


def my_usernames(folder: Path) -> list[str]:
    try:
        stored = load_token(folder)
    except TokenError:  # DB에도 내 아이디가 있으므로 토큰을 읽지 못해도 계속한다
        return []
    return [stored.username] if stored and stored.username else []


def show_guide() -> None:
    st.info("아직 교류 기록이 없습니다. 아래 순서로 데이터를 먼저 넣으세요.")
    st.markdown(
        "1. **ZIP 가져오기**: 내가 한 좋아요·댓글\n"
        "2. **Graph API 새로 받기**: 받은 댓글과 태그, 내 게시물\n"
        "3. **좋아요 붙여넣기**: 게시물별로 좋아요를 누른 사람"
    )
    st.page_link("screens/imports.py", label="가져오기 화면 열기", icon=":material/upload_file:")
    st.page_link("screens/likes.py", label="좋아요 붙여넣기 화면 열기", icon=":material/favorite:")


def show_table(ranking: Ranking) -> None:
    if ranking.unrelated_count is None:
        st.info("팔로우 관계를 확인할 수 있는 ZIP(팔로워·팔로잉 포함)을 먼저 가져오세요.")
        st.page_link(
            "screens/imports.py", label="가져오기 화면 열기", icon=":material/upload_file:"
        )
        return
    left_out = (
        f"제외 {ranking.excluded_count:,}명 · 팔로우 관계 없음 {ranking.unrelated_count:,}명"
    )
    if not ranking.rows:
        st.info("이 기간에는 점수가 있는 사람이 없습니다.")
        st.caption(left_out)
        return
    search = st.text_input(
        "아이디 검색", key="ranking_search", placeholder="일부만 입력해도 됩니다"
    )
    table = ranking_table(ranking, search)
    shown = len(table["순위"])
    st.caption(f"{shown:,}명 표시 / 전체 {len(ranking.rows):,}명 · {left_out}")
    frame = pd.DataFrame(table)
    st.dataframe(
        frame.style.format({"변화": change_label}) if ranking.compared else frame,
        hide_index=True,
        height=min(38 + 35 * max(shown, 1), 740),
        column_config={
            "아이디": st.column_config.LinkColumn(
                "아이디", display_text=r"https://www\.instagram\.com/(.*?)/"
            ),
            "이전 아이디": st.column_config.TextColumn(width=140),
        },
    )


def main() -> None:
    st.title("랭킹", anchor=False)
    if not db_path().exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
        show_guide()
        return
    with closing(connect(db_path())) as conn:
        if not has_interactions(conn):
            show_guide()
            return
        periods = choose_period()
        if periods is None:
            return
        settings = read_settings(data_dir())
        ranking = load_ranking(
            conn, *periods, settings.weights, settings.excluded, my_usernames(data_dir())
        )
    st.caption("  \n".join(scope_lines(ranking.scope)))
    show_table(ranking)


try:
    main()
except EXPECTED_ERRORS as error:
    st.error(error_message(error))
