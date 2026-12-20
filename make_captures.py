"""블로그용 화면 캡처를 가짜 데이터로 만든다. 실제 data/는 열지 않는다.

Graph API는 가짜 응답으로 바꿔 띄우므로(tests/fixtures/run_fake_app.py) 접속하지 않는다.

사용법: python make_captures.py [--step 6|7|8|9|10|11|extra] [--data-dir <빈 폴더>]
준비: python -m playwright install chromium
"""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from playwright.sync_api import Locator, Page, expect, sync_playwright  # noqa: E402

from instagram_analyzer import graph_api  # noqa: E402
from instagram_analyzer.db import connect  # noqa: E402
from instagram_analyzer.import_flow import import_upload  # noqa: E402
from instagram_analyzer.metrics import load_snapshot_points, snapshot_table  # noqa: E402
from instagram_analyzer.ranking import (  # noqa: E402
    MONTHS,
    change_label,
    load_ranking,
    month_periods,
    ranking_table,
    scope_lines,
)
from instagram_analyzer.ranking_settings import load_settings  # noqa: E402
from instagram_analyzer.settings import (  # noqa: E402
    DATA_DIR_ENV,
    DATA_ROOT_ENV,
    DEFAULT_DATA_DIR,
)
from tests.fixtures.export_zip import write_zip  # noqa: E402
from tests.fixtures.graph_api import FAKE_TOKEN, USERNAME, FakeGraph  # noqa: E402
from tests.fixtures.likes import sample_html  # noqa: E402
from tests.fixtures.metrics import TODAY as METRICS_TODAY  # noqa: E402
from tests.fixtures.metrics import make_metrics_data  # noqa: E402
from tests.fixtures.ranking import TODAY, make_ranking_data  # noqa: E402
from tests.fixtures.two_accounts import (  # noqa: E402
    FIRST,
    SECOND,
    make_accounts,
    rename_graph,
)
from tests.fixtures.two_snapshots import (  # noqa: E402
    AFTER_NAME,
    BEFORE_NAME,
    RENAMED_BOTH,
    after_files,
    before_files,
)

CAPTURES = ROOT / "captures"
WIDTH = 1400


def check_data_dir(folder: Path) -> Path:
    """저장소의 data/(안쪽 포함)이거나 비어 있지 않은 폴더면 실행을 거부한다."""
    folder = folder.resolve()
    if folder.is_relative_to(DEFAULT_DATA_DIR.resolve()):
        raise SystemExit("오류: 저장소의 data/ 폴더로는 캡처하지 않습니다.")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise SystemExit("오류: 캡처용 데이터 폴더는 비어 있어야 합니다.")
    return folder


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def running_app(data_dir: Path, env_name: str = DATA_DIR_ENV, **extra_env: str):
    """가짜 데이터 폴더로 앱을 띄우고 주소를 돌려준다. 끝나면 띄운 것만 종료한다."""
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if k not in (DATA_DIR_ENV, DATA_ROOT_ENV)}
    process = subprocess.Popen(
        [
            *(sys.executable, "tests/fixtures/run_fake_app.py"),
            *("--server.port", str(port), "--server.headless", "true"),
        ],
        cwd=ROOT,
        env=env | {env_name: str(data_dir)} | extra_env,
        stdout=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            if process.poll() is not None:
                raise SystemExit("오류: 앱이 시작하지 못했습니다.")
            try:
                with urlopen(f"{url}/_stcore/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except (URLError, TimeoutError):
                pass
            time.sleep(0.5)
        else:
            raise SystemExit("오류: 앱이 응답하지 않습니다.")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=15)


def capture(page: Page, name: str, width: int = WIDTH) -> None:
    """화면 전체가 들어오게 창 높이를 맞춰 찍는다."""
    expect(page.get_by_test_id("stStatusWidget")).to_have_count(0, timeout=20_000)
    expect(page.get_by_test_id("stException")).to_have_count(0)
    page.mouse.move(0, 0)
    if width != WIDTH:
        page.set_viewport_size({"width": width, "height": 1000})
        page.wait_for_timeout(500)
    height = page.get_by_test_id("stMainBlockContainer").bounding_box()["height"]
    page.set_viewport_size({"width": width, "height": max(700, int(height) + 10)})
    page.wait_for_timeout(800)  # 창 크기가 바뀐 뒤 표가 다시 그려질 시간
    page.screenshot(path=CAPTURES / name)
    print(f"저장: captures/{name}")


def capture_part(page: Page, part: Locator, name: str) -> None:
    """화면의 한 부분만 찍는다."""
    expect(page.get_by_test_id("stStatusWidget")).to_have_count(0, timeout=20_000)
    page.mouse.move(0, 0)
    page.set_viewport_size({"width": WIDTH, "height": 2600})  # 그 부분이 한 화면에 들어오게
    page.wait_for_timeout(800)
    box = part.bounding_box()
    margin = 12  # 위쪽 칸의 테두리가 들어오지 않을 만큼
    page.screenshot(
        path=CAPTURES / name,
        clip={
            "x": box["x"] - margin,
            "y": box["y"] - margin,
            "width": box["width"] + margin * 2,
            "height": box["height"] + margin * 2,
        },
    )
    print(f"저장: captures/{name}")


def card(page: Page, key: str):
    return page.locator(f".st-key-card_{key} button")


def print_cards(page: Page, title: str) -> None:
    print(f"[{title}]")
    for button in page.locator("[class*='st-key-card_'] button").all():
        print("  " + " | ".join(button.inner_text().split("\n")))


def import_after(page: Page, url: str, after_zip: Path):
    """두 번째 ZIP을 화면에서 올리고 "관계 화면에서 보기" 버튼을 돌려준다."""
    page.goto(f"{url}/imports")
    page.locator("input[type=file]").set_input_files(after_zip)
    open_button = page.get_by_role("button", name="관계 화면에서 보기")
    expect(open_button).to_be_visible(timeout=30_000)
    return open_button


def take_step_6(page: Page, url: str, after_zip: Path) -> None:
    open_button = import_after(page, url, after_zip)
    print("[가져오기 요약]")
    print("  " + page.get_by_test_id("stAlert").first.inner_text())
    for line in page.get_by_test_id("stMain").locator("li").all_inner_texts():
        print(f"  {line}")
    capture(page, "06-import.png")

    open_button.click()
    expect(card(page, "renames")).to_contain_text("후보 2쌍", timeout=20_000)
    capture(page, "06-relations.png")

    card(page, "new_followers").click()
    search = page.get_by_label("아이디 검색")
    search.fill("user2")
    search.press("Enter")
    expect(page.get_by_text("4명 표시 / 전체 8명")).to_be_visible()
    capture(page, "06-list.png")

    card(page, "renames").click()
    pair = page.locator(".st-key-compared_confirmed_1 button")
    expect(pair).to_be_enabled()
    expect(page.get_by_role("link", name=RENAMED_BOTH[0]).first).to_be_visible()
    print_cards(page, "확정 전")
    capture(page, "06-renames-before.png")

    pair.click()
    expect(card(page, "renames")).to_contain_text("확정 1쌍")
    expect(pair).to_be_disabled()
    print_cards(page, "확정 후")
    capture(page, "06-renames-after.png")


def save_token(page: Page, url: str) -> None:
    page.goto(f"{url}/settings")
    page.get_by_label("액세스 토큰", exact=True).fill(FAKE_TOKEN)
    page.get_by_role("button", name="저장하고 연결 확인").click()
    expect(page.get_by_text(f"@{USERNAME}")).to_be_visible(timeout=20_000)


def sync_and_print(page: Page, url: str) -> None:
    page.goto(f"{url}/imports")
    page.get_by_role("button", name="Graph API 새로 받기").click()
    expect(page.get_by_text("수집 완료율")).to_be_visible(timeout=20_000)
    print("[Graph API 새로 받기]")
    print("  " + page.get_by_test_id("stAlert").last.inner_text())
    for line in page.get_by_test_id("stMain").locator("li").all_inner_texts():
        print(f"  {line}")
    print("  " + page.get_by_text("수집 완료율").inner_text())


def take_step_7(page: Page, url: str, after_zip: Path) -> None:
    import_after(page, url, after_zip)
    save_token(page, url)
    page.reload()  # 저장 직후 알림 없이, 저장된 상태만 보이게 한다
    expect(page.get_by_text(f"@{USERNAME}")).to_be_visible(timeout=20_000)
    print("[설정]")
    print("  " + page.get_by_test_id("stMain").inner_text().replace("\n", "\n  "))
    capture(page, "07-settings.png")

    sync_and_print(page, url)
    capture(page, "07-api-sync.png")


def take_step_8(page: Page, url: str, after_zip: Path) -> None:
    import_after(page, url, after_zip)
    save_token(page, url)
    sync_and_print(page, url)
    capture(page, "08-api-sync.png")


def paste_html(page: Page, html: str) -> None:
    """붙여넣기 칸을 누르고, 가짜 HTML이 든 paste 이벤트를 보낸다(실제 클립보드는 쓰지 않음)."""
    box = page.get_by_role("textbox", name="좋아요 목록 붙여넣기 칸")
    box.click()
    box.evaluate(
        """(element, html) => {
            const clipboardData = new DataTransfer();
            clipboardData.setData("text/html", html);
            element.dispatchEvent(new ClipboardEvent(
                "paste", { clipboardData, bubbles: true, cancelable: true }));
        }""",
        html,
    )


def take_step_9(page: Page, url: str, after_zip: Path) -> None:
    save_token(page, url)
    sync_and_print(page, url)
    page.goto(f"{url}/likes")
    address = page.get_by_label("게시물 주소로 찾기 (선택)")
    address.fill("https://www.instagram.com/p/example02/")
    address.press("Enter")
    paste_html(page, sample_html())
    rate = page.get_by_text("수집 완료율")
    expect(rate).to_be_visible(timeout=20_000)
    print("[미리보기]")
    print("  " + rate.inner_text())
    print("  " + page.get_by_text("찾은 사람").inner_text())
    capture(page, "09-likes-preview.png")

    page.get_by_role("button", name="저장", exact=False).click()
    saved = page.get_by_text("명을 저장했습니다")
    expect(saved).to_be_visible(timeout=20_000)
    print("[저장 후]")
    print("  " + saved.inner_text())
    # 표는 canvas로 그려지지만 화면 낭독기용 표에 같은 글자가 있다.
    expect(page.get_by_test_id("stDataFrame")).to_have_count(1)  # 미리보기 표가 사라진 뒤
    history = page.get_by_test_id("stDataFrame").locator("tr")
    expect(history.nth(1)).to_contain_text("HTML", timeout=20_000)
    for row in history.all():
        print("  " + " | ".join(row.locator("th, td").all_text_contents()))
    capture(page, "09-likes-saved.png")


def print_rankings(data_dir: Path) -> None:
    """화면과 같은 함수로 계산한 상위 5명 표와 안내 문장."""
    settings = load_settings(data_dir)
    with closing(connect(data_dir / "app.db")) as conn:
        for label in ("1M", "3M"):
            periods = month_periods(TODAY, MONTHS[label])
            ranking = load_ranking(conn, *periods, settings.weights, settings.excluded)
            table = ranking_table(ranking)
            table["변화"] = [change_label(change) for change in table["변화"]]
            table["아이디"] = [url.split("/")[-2] for url in table["아이디"]]
            print(
                f"[{label}] {periods[0]} (비교 {periods[1]}) · {len(ranking.rows)}명"
                f" · 팔로우 관계 없음 {ranking.unrelated_count}명"
            )
            print("  " + " | ".join(table))
            for row in list(zip(*table.values(), strict=True))[:5]:
                print("  " + " | ".join(map(str, row)))
    print("[데이터 범위 안내]")
    for line in scope_lines(ranking.scope):
        print("  " + line)


def take_step_10(page: Page, url: str, data_dir: Path) -> None:
    page.goto(f"{url}/settings")
    page.get_by_label("제외할 아이디").fill("example_user08")
    page.get_by_role("button", name="제외 목록에 넣기").click()
    expect(page.get_by_role("button", name="빼기", exact=True)).to_be_visible(timeout=20_000)
    page.reload()  # 저장 직후 알림 없이, 저장된 상태만 보이게 한다
    section = page.locator(".st-key-ranking_settings")
    expect(section.get_by_text("example_user08")).to_be_visible(timeout=20_000)
    capture_part(page, section, "10-ranking-settings.png")

    page.goto(f"{url}/ranking")
    expect(page.get_by_text("명 표시 / 전체")).to_be_visible(timeout=20_000)
    print("[랭킹 화면] " + page.get_by_text("명 표시 / 전체").inner_text())
    expect(page.get_by_text("2026-11-20 ~ 2026-12-19")).to_be_visible()
    capture(page, "10-ranking.png", width=1500)  # 마지막 열(이전 아이디)까지 보이게
    print_rankings(data_dir)


def take_step_11(page: Page, url: str, data_dir: Path) -> None:
    page.goto(f"{url}/metrics")
    posts = page.locator(".st-key-metrics_posts")
    charts = page.get_by_test_id("stVegaLiteChart")
    expect(charts).to_have_count(7, timeout=20_000)
    print("[지표 화면]")
    print("  " + page.get_by_test_id("stMain").inner_text().replace("\n", "\n  "))
    with closing(connect(data_dir / "app.db")) as conn:  # 표는 canvas라 화면과 같은 함수로 출력한다
        table = snapshot_table(load_snapshot_points(conn))
    print("[① 표]")
    for row in (tuple(table), *zip(*table.values(), strict=True)):
        print("  " + " | ".join(row))
    box = page.get_by_role("combobox", name="게시물별 추이")
    box.click()
    box.press_sequentially("#7")  # 받은 기록이 여럿인 게시물
    option = page.get_by_role("option")
    expect(option).to_have_count(1)
    option.click()
    expect(posts.get_by_text("2026-10-17 21:00").first).to_be_visible(timeout=20_000)
    capture_part(page, posts, "11-metrics-posts.png")
    # ①②③만 남긴다. ④는 위에서 따로 찍었다
    posts.evaluate("element => { element.style.display = 'none'; }")
    capture(page, "11-metrics.png")

    page.goto(f"{url}/settings")
    page.get_by_role("button", name="백업 만들기").click()
    section = page.locator(".st-key-backup_settings")
    expect(section.get_by_text("확인 완료")).to_be_visible(timeout=20_000)
    print("[백업]")
    print("  " + section.inner_text().replace("\n", "\n  "))
    capture_part(page, section, "11-backup.png")


def sidebar_text(page: Page) -> str:
    return page.get_by_test_id("stSidebarUserContent").inner_text().replace("\n", " | ")


def take_extra(page: Page, url: str, after_zip: Path) -> None:
    """계정 전환과 정리한 ⋮ 메뉴. 가짜 계정 두 개(tests/fixtures/two_accounts.py)를 쓴다."""
    page.goto(url)
    followers = page.get_by_test_id("stMetricValue").first
    expect(followers).to_have_text("20명", timeout=20_000)
    menu_button = page.locator(".st-key-account_menu [data-testid=stPopoverButton]")
    expect(menu_button).to_contain_text(FIRST)
    print("[첫 계정] 사이드바: " + sidebar_text(page))
    menu_button.click()
    other = page.locator("[class*=st-key-choose_] button")
    expect(other).to_contain_text(SECOND)
    print("[계정 목록] " + page.get_by_test_id("stPopoverBody").inner_text().replace("\n", " | "))
    capture(page, "extra-account-menu.png")

    other.click()
    expect(followers).to_have_text("3명", timeout=20_000)
    expect(menu_button).to_contain_text(SECOND)
    expect(page.get_by_test_id("stPopoverBody")).to_have_count(0)  # 고르면 목록이 닫힌다
    print("[바꾼 계정] 사이드바: " + sidebar_text(page))

    page.get_by_test_id("stMainMenuButton").click()
    menu = page.get_by_test_id("stMainMenuPopover")
    expect(menu).to_be_visible()
    items = menu.locator("[data-testid^=stMainMenuItem-]").all()
    print("[⋮ 메뉴] " + " | ".join(i.inner_text() for i in items if i.is_visible()))
    expect(page.get_by_test_id("stAppDeployButton")).to_have_count(0)
    capture(page, "extra-toolbar-menu.png")


STEPS = {
    "6": take_step_6,
    "7": take_step_7,
    "8": take_step_8,
    "9": take_step_9,
    "10": take_step_10,
    "11": take_step_11,
    "extra": take_extra,
}


def take(step: str, url: str, source: Path) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": WIDTH, "height": 1000}, locale="ko-KR", color_scheme="light"
        )
        STEPS[step](page, url, source)
        browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="가짜 데이터로 화면 캡처 만들기")
    parser.add_argument("--data-dir", type=Path, help="가짜 데이터를 만들 빈 폴더")
    parser.add_argument(
        "--step", choices=STEPS, default="11", help="캡처할 개발 단계"
    )
    args = parser.parse_args(argv)
    # 출력 인코딩(cp949 등)에 없는 글자 때문에 캡처가 멈추지 않게 한다.
    sys.stdout.reconfigure(errors="replace")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        data_dir = check_data_dir(args.data_dir or Path(temp) / "data")
        CAPTURES.mkdir(exist_ok=True)
        if args.step == "extra":
            graph = FakeGraph()
            rename_graph(graph, FIRST)
            graph_api._send = graph.send
            make_accounts(data_dir, Path(temp))
            with running_app(data_dir, DATA_ROOT_ENV) as url:
                take(args.step, url, Path(temp))
            return 0
        if args.step == "10":
            graph = FakeGraph()
            graph_api._send = graph.send
            make_ranking_data(data_dir, Path(temp), graph)
            # 블로그 글 날짜와 맞게 기준일을 고정한다. 가짜 데이터의 날짜도 여기에 맞췄다.
            with running_app(data_dir, FAKE_TODAY=TODAY.isoformat()) as url:
                take(args.step, url, data_dir)
            return 0
        if args.step == "11":
            graph = FakeGraph()
            graph_api._send = graph.send
            make_metrics_data(data_dir, Path(temp), graph)
            with running_app(data_dir, FAKE_TODAY=METRICS_TODAY.isoformat()) as url:
                take(args.step, url, data_dir)
            return 0
        before_zip = write_zip(Path(temp) / BEFORE_NAME, before_files())
        after_zip = write_zip(Path(temp) / AFTER_NAME, after_files())
        with closing(connect(data_dir / "app.db")) as conn:
            import_upload(
                conn, data_dir, BEFORE_NAME, before_zip.read_bytes(), datetime.now(UTC)
            )
        with running_app(data_dir) as url:
            take(args.step, url, after_zip)
    return 0


if __name__ == "__main__":
    sys.exit(main())
