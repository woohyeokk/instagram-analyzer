"""지표 화면. 계산은 instagram_analyzer.metrics에 있다."""

from contextlib import closing
from sqlite3 import Connection

import altair as alt
import pandas as pd
import streamlit as st

from instagram_analyzer import kst
from instagram_analyzer.account_session import data_dir, db_path
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import EXPECTED_ERRORS, error_message
from instagram_analyzer.metrics import (
    ALL,
    COMMENTS,
    FOLLOWERS,
    FOLLOWING,
    LIKES,
    MUTUAL,
    PERIODS,
    POSTS,
    ApiPoint,
    ChartRows,
    SnapshotPoint,
    compare_sources,
    comparison_text,
    follow_rows,
    load_api_points,
    load_posts,
    load_snapshot_points,
    period_for,
    post_count_rows,
    post_history,
    snapshot_rows,
    snapshot_table,
    within,
)
from instagram_analyzer.ranking import Period
from instagram_analyzer.token_store import token_path

# 이름마다 색을 정해 두어 그래프가 달라도 같은 것은 같은 색이다. (밝은 테마, 어두운 테마)
COLORS = {
    FOLLOWERS: ("#257de0", "#338ced"),
    FOLLOWING: ("#f47230", "#e76624"),
    MUTUAL: ("#00b894", "#00a888"),
    POSTS: ("#6a4ce2", "#9887ef"),
    LIKES: ("#ee7fac", "#e24d8b"),
    COMMENTS: ("#008a17", "#0aac23"),
}
DAY = "%Y-%m-%d"
AXIS_WIDTH = 45  # 위아래 그래프의 왼쪽 끝을 맞춘다


def color(name: str) -> str:
    return COLORS[name][st.context.theme.type == "dark"]


def line_chart(rows: ChartRows, names: list[str], *, time_format: str = DAY, height: int = 280):
    """날짜별 선 그래프. 변화가 보이게 세로축은 0부터 시작하지 않는다."""
    frame = pd.DataFrame(rows).astype({"날짜": "datetime64[ns]"})
    days = sorted(frame["날짜"].unique())
    base = alt.Chart(frame).encode(
        x=alt.X(
            "날짜:T",
            title=None,
            axis=alt.Axis(
                values=[alt.DateTime(**_parts(day)) for day in days],
                format=time_format,
                labelOverlap=True,
                grid=False,
            ),
            scale=alt.Scale(padding=30),
        ),
        y=alt.Y(
            "수:Q",
            title=None,
            scale=alt.Scale(zero=False, padding=12),
            axis=alt.Axis(format=",d", tickMinStep=1, tickCount=5, minExtent=AXIS_WIDTH),
        ),
        color=alt.Color(
            "구분:N",
            title=None,
            scale=alt.Scale(domain=names, range=[color(name) for name in names]),
            legend=alt.Legend(orient="top") if len(names) > 1 else None,
        ),
        tooltip=[
            alt.Tooltip("날짜:T", format=time_format),
            "구분:N",
            alt.Tooltip("수:Q", format=",d"),
        ],
    )
    chart = base.mark_line(strokeWidth=2) + base.mark_point(size=70, filled=True, opacity=1)
    st.altair_chart(chart.properties(height=height))


def _parts(day) -> dict[str, int]:
    day = pd.Timestamp(day)
    return {
        "year": day.year,
        "month": day.month,
        "date": day.day,
        "hours": day.hour,
        "minutes": day.minute,
    }


def bar_chart(frame: pd.DataFrame, name: str, *, show_labels: bool) -> None:
    """게시물별 막대 그래프. 0부터 시작한다."""
    chart = (
        alt.Chart(frame, title=alt.TitleParams(name, anchor="start", fontSize=14))
        .mark_bar(color=color(name), cornerRadiusEnd=4, size=min(24, 700 // len(frame)))
        .encode(
            x=alt.X(
                "게시물:N",
                sort=None,
                title=None,
                axis=alt.Axis(
                    labels=show_labels, ticks=show_labels, labelAngle=-45, labelOverlap=True
                ),
            ),
            y=alt.Y(
                f"{name}:Q",
                title=None,
                axis=alt.Axis(format=",d", tickMinStep=1, tickCount=4, minExtent=AXIS_WIDTH),
            ),
            tooltip=["게시물:N", alt.Tooltip(f"{name}:Q", format=",d")],
        )
        .properties(height=270 if show_labels else 190)
    )
    st.altair_chart(chart)


def choose_period() -> Period | None:
    choice = st.segmented_control(
        "기간", PERIODS, default=ALL, required=True, key="metrics_period"
    )
    period = period_for(choice, kst.today())
    st.markdown(f"**{period or '전체 기간'}** · 한국 시간 날짜 기준")
    return period


# ---- ① ZIP ----


def show_snapshots(points: list[SnapshotPoint], period: Period | None) -> None:
    st.subheader("① 팔로워·팔로잉 추이 (ZIP)", anchor=False)
    if not points:
        st.info("가져온 ZIP이 없습니다. 인스타그램에서 받은 ZIP을 먼저 가져오세요.")
        st.page_link(
            "screens/imports.py", label="가져오기 화면으로", icon=":material/upload_file:"
        )
        return
    shown = within(points, period)
    if not shown:
        st.info("이 기간에는 ZIP 스냅샷이 없습니다.")
        return
    if rows := snapshot_rows(shown):
        line_chart(rows, [FOLLOWERS, FOLLOWING, MUTUAL])
    if len(points) == 1:
        st.info("변화는 ZIP이 두 개 이상일 때부터 보입니다.")
    st.dataframe(
        table := snapshot_table(shown),
        hide_index=True,
        height=min(38 + 35 * len(shown), 420),
        column_config={
            name: st.column_config.TextColumn(alignment="right")
            for name in table
            if name != "기준일"
        },
    )
    st.caption(
        "증감·새 팔로워·사라진 팔로워는 직전 스냅샷과 비교한 수입니다. 확정한 아이디 변경은 "
        "새 팔로워와 사라진 팔로워에서 뺍니다. 그래프의 세로축은 0부터 시작하지 않습니다."
    )


# ---- ② API ----


def show_api(points: list[ApiPoint], period: Period | None) -> None:
    st.subheader("② API 숫자", anchor=False)
    if not points:
        st.info("성공한 Graph API 기록이 없습니다. 가져오기 화면에서 새로 받으세요.")
        return
    shown = within(points, period)
    if not shown:
        st.info("이 기간에는 성공한 Graph API 기록이 없습니다.")
        return
    left, right = st.columns([3, 2])
    with left:
        st.markdown("**팔로워·팔로잉**")
        if rows := follow_rows(shown):
            line_chart(rows, [FOLLOWERS, FOLLOWING])
    with right:
        st.markdown("**게시물 수**")
        if rows := post_count_rows(shown):
            line_chart(rows, [POSTS])
    st.caption(
        f"성공한 기록이 있는 날 {len(shown):,}일. 같은 날 여러 번 받았으면 마지막 성공 기록만 "
        "쓰고 실패한 기록은 뺍니다. 그래프의 세로축은 0부터 시작하지 않습니다."
    )


# ---- ③ ZIP과 API 비교 ----


def show_comparison(snapshots: list[SnapshotPoint], api_points: list[ApiPoint]) -> None:
    st.subheader("③ ZIP과 API 비교", anchor=False)
    found = compare_sources(snapshots, api_points)
    if found is None:
        st.info("ZIP 스냅샷과 성공한 Graph API 기록이 하나씩은 있어야 비교할 수 있습니다.")
        return
    st.markdown(f"**ZIP 기준일** {found.zip_day} · **API 받은 날** {found.api_day}")
    for column, name, values in zip(
        st.columns(2), (FOLLOWERS, FOLLOWING), (found.followers, found.following), strict=True
    ):
        text, difference = comparison_text(values)
        with column.container(border=True):
            st.markdown(f"{name}  \n**{text}**  \n차이: {difference}")
    if not found.same_day:
        st.warning("두 기록의 날짜가 달라 비교가 정확하지 않을 수 있습니다.")
    st.caption(
        "기간 선택과 관계없이 최신 ZIP과, 그 기준일에 가장 가까운 API 기록을 비교합니다. "
        "ZIP 팔로잉이 API보다 많으면 비활성화·정지 등으로 열리지 않는 계정이 ZIP에 남아 있을 수 "
        "있습니다. 원인은 단정할 수 없고 어느 계정인지는 알 수 없습니다."
    )


# ---- ④ 게시물 반응 ----


def show_posts(conn: Connection) -> None:
    st.subheader("④ 게시물 반응", anchor=False)
    posts = load_posts(conn)
    if not posts:
        st.info("받은 게시물이 없습니다. 가져오기 화면에서 Graph API로 새로 받으세요.")
        return
    frame = pd.DataFrame(
        {
            "게시물": [post.label for post in posts],
            LIKES: pd.array([post.likes for post in posts], dtype="Int64"),
            COMMENTS: pd.array([post.comments for post in posts], dtype="Int64"),
        }
    )
    bar_chart(frame, LIKES, show_labels=False)
    bar_chart(frame, COMMENTS, show_labels=True)
    notes = [
        f"게시물 {len(posts):,}개를 올린 날짜순으로, 마지막으로 받은 수로 그립니다. "
        "기간 선택은 적용하지 않습니다."
    ]
    if hidden := sum(post.likes is None for post in posts):
        notes.append(f"좋아요 수를 받지 못한 게시물 {hidden:,}개는 좋아요 막대가 없습니다.")
    if gone := sum(not post.in_last_sync for post in posts):
        notes.append(f"마지막 받기에 나오지 않은 게시물 {gone:,}개는 그전에 받은 수입니다.")
    st.caption("  \n".join(notes))

    labels = {post.media_id: post.label for post in posts}
    chosen = st.selectbox(
        "게시물별 추이 (게시 날짜 #번호)",
        list(reversed(labels)),
        format_func=labels.get,
        key="metrics_post",
    )
    rows = post_history(conn, chosen)
    for column, name in zip(st.columns(2), (LIKES, COMMENTS), strict=True):
        with column:
            st.markdown(f"**{name}**")
            if own := [row for row in rows if row["구분"] == name]:
                line_chart(own, [name], time_format="%Y-%m-%d %H:%M", height=230)
            else:
                st.caption("받은 수가 없습니다.")
    st.caption(
        "받은 기록마다 점 하나입니다(한국 시간). 같은 날 여러 번 받은 것도 모두 보입니다. "
        "그래프의 세로축은 0부터 시작하지 않습니다."
    )


def main() -> None:
    st.title("지표", anchor=False)
    has_token = token_path(data_dir()).exists()
    period = choose_period()
    if not db_path().exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
        show_snapshots([], period)
        return
    with closing(connect(db_path())) as conn:
        snapshots = load_snapshot_points(conn)
        show_snapshots(snapshots, period)
        if has_token:  # 토큰이 없는 계정은 ZIP만 보여준다
            api_points = load_api_points(conn)
            show_api(api_points, period)
            show_comparison(snapshots, api_points)
            with st.container(key="metrics_posts"):
                show_posts(conn)


try:
    main()
except EXPECTED_ERRORS as error:
    st.error(error_message(error))
