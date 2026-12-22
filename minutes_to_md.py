#!/usr/bin/env python3
"""Minutesの記事ページを、取得可能な範囲でMarkdownに保存する。"""

import argparse
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from keyring.errors import KeyringError
from playwright.sync_api import Error as PlaywrightError, sync_playwright


SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "aside", "footer"}
BLOCK_TAGS = {"p", "div", "section", "header", "blockquote", "li", "pre", "figure", "figcaption", "table", "tr"}
HEADING_TAGS = {f"h{i}" for i in range(1, 7)}
LOGIN_COMPLETE_URL = re.compile(r"^https://www\.nikkei\.com(?::443)?(?:[/?#]|$)")
LOGIN_TRANSITION_URL = re.compile(
    r"^https://(?:www\.nikkei\.com(?::443)?(?:[/?#]|$)"
    r"|id\.nikkei\.com(?::443)?/login/challenge(?:[/?#]|$))"
)
CHROME_PROFILE = Path(__file__).resolve().parent / ".minutes-chrome"
ARTICLE_SELECTOR = 'section[class*="article-section-module__"][class*="__articleFullyReadable"], article'
DATE_SELECTOR = (
    "html > body > div > div:first-of-type > div > div:nth-of-type(2) > "
    "div > div > div > div:first-of-type > header > div:first-of-type > time"
)


def is_hidden(tag: Tag) -> bool:
    style = re.sub(r"\s+", "", str(tag.get("style", ""))).lower()
    return (
        tag.name in SKIP_TAGS
        or tag.has_attr("hidden")
        or tag.get("aria-hidden") == "true"
        or "display:none" in style
        or "visibility:hidden" in style
    )


def extract_markdown(html: bytes) -> tuple[str, bool]:
    """記事本文と、その本文がログイン等で制限されている可能性を返す。"""
    soup = BeautifulSoup(html, "html.parser")
    article = soup.select_one(ARTICLE_SELECTOR)
    if not isinstance(article, Tag):
        raise ValueError("記事本文が見つかりません。URLやページの構造を確認してください。")
    date = soup.select_one(DATE_SELECTOR)

    lines: list[str] = []
    buffer: list[str] = []

    def flush(prefix: str = "") -> None:
        text = re.sub(r"[ \t\r\n\f]+", " ", "".join(buffer)).strip()
        buffer.clear()
        if text:
            lines.append(prefix + text)

    def visit(node: Tag | NavigableString) -> None:
        if node is date:
            return
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            buffer.append(str(node))
            return
        if is_hidden(node):
            return
        if node.name == "br":
            flush()
            return
        if node.name in HEADING_TAGS:
            flush()
            for child in node.children:
                if isinstance(child, (Tag, NavigableString)):
                    visit(child)
            flush("#" * int(node.name[1]) + " ")
            return
        is_block = node.name in BLOCK_TAGS
        if is_block:
            flush()
        for child in node.children:
            if isinstance(child, (Tag, NavigableString)):
                visit(child)
        if is_block:
            flush()

    if isinstance(date, Tag):
        date_text = " ".join(date.get_text(" ", strip=True).split())
        if not date_text:
            date_text = str(date.get("datetime", "")).strip()
        if date_text:
            lines.append(date_text)
    # Minutesでは見出しがarticleの外にあり、記事より前に配置されている。
    title = article.find_previous("h1")
    if isinstance(title, Tag):
        visit(title)
    visit(article)
    flush()
    if not lines:
        raise ValueError("記事のテキストを取得できませんでした。")

    classes = article.get("class", [])
    limited = any("__snippet" in item for item in classes) or bool(
        soup.select_one('[data-optimizely-selector="prime_paywall"]')
    )
    return "\n".join(lines) + "\n", limited


def download(url: str) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URLにはhttpまたはhttpsのURLを指定してください。")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; MinutesTextExporter/1.0)"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def is_minutes_section_url(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == "www.nikkei.com"
        and parsed.port in (None, 443)
        and parsed.path.startswith("/prime/minutes/sections/")
    )


def extract_article_urls(html: bytes, listing_url: str) -> list[str]:
    """Minutesのセクション一覧に表示されている記事URLを重複なく返す。"""
    if not is_minutes_section_url(listing_url):
        raise ValueError("Minutesのセクション一覧URLを指定してください。")

    soup = BeautifulSoup(html, "html.parser")
    containers = soup.select('div[class*="__bodyDefaultHeader"]')
    if not containers:
        raise ValueError("一覧コンテナーが見つかりません。ページ構造を確認してください。")

    article_urls: list[str] = []
    seen: set[str] = set()
    for container in containers:
        for anchor in container.select('a[href*="/prime/minutes/article/"]'):
            href = anchor.get("href")
            if not isinstance(href, str):
                continue
            parsed = urlparse(urljoin(listing_url, href))
            if (
                parsed.scheme != "https"
                or parsed.hostname != "www.nikkei.com"
                or parsed.port not in (None, 443)
                or parsed.username
                or parsed.password
                or not re.fullmatch(r"/prime/minutes/article/[A-Za-z0-9]+", parsed.path)
            ):
                continue
            article_url = f"https://www.nikkei.com{parsed.path}"
            if article_url not in seen:
                seen.add(article_url)
                article_urls.append(article_url)
    if not article_urls:
        raise ValueError("一覧から記事URLを取得できませんでした。")
    return article_urls


def article_urls_output_path(listing_url: str, output_dir: Path) -> Path:
    parsed = urlparse(listing_url)
    section = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    offset = parse_qs(parsed.query).get("offset", ["all"])[0]
    if not re.fullmatch(r"\d+", offset):
        offset = "all"
    return output_dir / f"{section}_offset-{offset}_urls.txt"


def validate_nikkei_url(url: str) -> None:
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname != "www.nikkei.com"
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError("ログイン時のURLにはhttps://www.nikkei.com/の記事を指定してください。")


def assert_login_origin(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "id.nikkei.com" or parsed.port not in (None, 443):
        raise ValueError("ログイン画面の接続先を確認できませんでした。")


def login_page_ready(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.port in (None, 443) and (
        (parsed.hostname == "id.nikkei.com" and parsed.path == "/login/id")
        or (parsed.hostname == "www.nikkei.com" and parsed.path not in ("/login", "/login/"))
    )


@contextmanager
def authenticated_session(show_browser: bool = True):
    """ログイン済みブラウザーを開き、終了時に閉じる。"""
    from credentials import get_id, get_password

    user_id = get_id()
    password = get_password(user_id)
    if not password:
        raise ValueError("保存されたパスワードがありません。credentials.pyで登録してください。")

    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(CHROME_PROFILE), channel="chrome", headless=not show_browser
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto("https://www.nikkei.com/login", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_url(login_page_ready, timeout=60000)
                if urlparse(page.url).hostname == "id.nikkei.com":
                    page.get_by_role("textbox", name="メールアドレス").wait_for(timeout=30000)
                    assert_login_origin(page.url)
                    page.get_by_role("textbox", name="メールアドレス").fill(user_id)
                    page.get_by_role("button", name="次に進む").click()
                    page.get_by_role("textbox", name="パスワード").wait_for(timeout=30000)
                    assert_login_origin(page.url)
                    page.get_by_role("textbox", name="パスワード").fill(password)
                    page.get_by_role("button", name="次に進む").click()
                    try:
                        page.wait_for_url(LOGIN_TRANSITION_URL, timeout=60000)
                        if urlparse(page.url).hostname == "id.nikkei.com":
                            assert_login_origin(page.url)
                            if not show_browser:
                                raise RuntimeError(
                                    "追加認証が必要です。--headlessを外して実行し、"
                                    "ブラウザーに表示される手順を完了してください。"
                                )
                            print("追加認証が必要です。ブラウザーの画面に従って認証を完了してください。", flush=True)
                            page.wait_for_url(LOGIN_COMPLETE_URL, timeout=300000)
                    except PlaywrightError as exc:
                        raise RuntimeError(
                            "ログイン完了を確認できませんでした。ブラウザーの表示や追加認証を確認してください。"
                        ) from exc
                yield page
            finally:
                context.close()
    except PlaywrightError as exc:
        # PlaywrightのエラーにはURLや画面情報が含まれるため、そのまま表示しない。
        raise RuntimeError(
            "ログインまたは記事取得に失敗しました。資格情報、追加認証、ネットワーク、"
            "Google Chromeのインストール状況を確認してください。"
        ) from exc


def download_authenticated_page(page, url: str) -> bytes:
    """ログイン済みページを再利用し、指定記事を取得する。"""
    validate_nikkei_url(url)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        validate_nikkei_url(page.url)
        if response is None or not response.ok:
            raise ValueError("記事ページを取得できませんでした。")
        page.locator(ARTICLE_SELECTOR).first.wait_for(timeout=30000)
        return page.content().encode("utf-8")
    except PlaywrightError as exc:
        raise RuntimeError("記事取得に失敗しました。ネットワークやブラウザーの状態を確認してください。") from exc


def download_authenticated(url: str, show_browser: bool = True) -> bytes:
    """保存済みの資格情報でログインし、ブラウザーから記事を取得する。"""
    validate_nikkei_url(url)
    with authenticated_session(show_browser) as page:
        return download_authenticated_page(page, url)


def output_path(url: str, output_dir: Path) -> Path:
    name = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1] or "article"
    name = re.sub(r'[^A-Za-z0-9_-]', "_", name).strip("_") or "article"
    return output_dir / f"{name}.md"


def print_password_on_error() -> None:
    """ログイン付き実行の失敗時に、保存済みパスワードを表示する。"""
    from credentials import get_id, get_password

    try:
        password = get_password(get_id())
    except (KeyringError, OSError, ValueError, RuntimeError):
        print("保存済みパスワードを取得できませんでした。", file=sys.stderr)
        return
    if password is None:
        print("保存済みパスワードがありません。", file=sys.stderr)
    else:
        print("注意: パスワードが画面やログに平文で表示されます。", file=sys.stderr)
        print(f"保存済みパスワード: {password}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="記事のテキストと見出しをMarkdownに保存します。")
    parser.add_argument("url", help="取得する記事のURL")
    parser.add_argument("output_dir", type=Path, help="Markdownファイルの出力先ディレクトリ")
    parser.add_argument("--login", action="store_true", help="保存済みの資格情報でログインして取得")
    browser_options = parser.add_mutually_exclusive_group()
    browser_options.add_argument("--show-browser", dest="show_browser", action="store_true", help="ログイン時にブラウザーを表示（既定）")
    browser_options.add_argument("--headless", dest="show_browser", action="store_false", help="ブラウザーを非表示にする（追加認証には非対応）")
    parser.set_defaults(show_browser=True)
    args = parser.parse_args()

    try:
        if is_minutes_section_url(args.url):
            urls = extract_article_urls(download(args.url), args.url)
            path = article_urls_output_path(args.url, args.output_dir)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(urls) + "\n", encoding="utf-8")
            print(f"記事URLを{len(urls)}件保存しました: {path}")
            print("一覧だけを出力しました。記事の一括保存は行いません。")
            return 0
        html = download_authenticated(args.url, args.show_browser) if args.login else download(args.url)
        markdown, limited = extract_markdown(html)
        path = output_path(args.url, args.output_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
    except (HTTPError, URLError, OSError, ValueError, RuntimeError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        if args.login:
            print_password_on_error()
        return 1
    except KeyringError:
        print("エラー: Windows資格情報マネージャーからパスワードを取得できませんでした。", file=sys.stderr)
        if args.login:
            print_password_on_error()
        return 1

    print(f"保存しました: {path}")
    if limited:
        print("注意: 記事はログイン等により制限されている可能性があり、取得できた範囲のみ保存しました。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())