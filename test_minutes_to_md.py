import io
import unittest
from pathlib import Path
from unittest.mock import patch

from minutes_to_md import CHROME_PROFILE, article_urls_output_path, assert_login_origin, authenticated_session, download_authenticated, download_authenticated_page, extract_article_urls, extract_markdown, is_minutes_section_url, login_page_ready, main, output_path, validate_nikkei_url


class ExtractMarkdownTests(unittest.TestCase):
    def test_extracts_date_from_specified_header_not_other_times(self):
        html = """<html><body>
        <time>関係ない日付</time>
        <div><div><div><div>別の領域</div><div><div><div><div><div>
          <header><h1>記事タイトル</h1><div><time datetime="2026-12-22T09:30:00+09:00">2026年12月22日 9:30</time></div>
          <div><time>更新日時ではない</time></div></header>
          <article><p>本文</p><time>本文中の時刻</time></article>
        </div></div></div></div></div></div></div></div></body></html>""".encode("utf-8")
        self.assertEqual(
            extract_markdown(html),
            ("2026年12月22日 9:30\n# 記事タイトル\n本文\n本文中の時刻\n", False),
        )

    def test_uses_datetime_when_date_text_is_empty(self):
        html = b'''<html><body><div><div><div><div></div><div><div><div><div><div>
          <header><div><time datetime="2026-12-22"></time></div></header>
          <article><p>Text</p></article>
        </div></div></div></div></div></div></div></div></body></html>'''
        self.assertEqual(extract_markdown(html), ("2026-12-22\nText\n", False))

    def test_extracts_only_article_and_headings(self):
        html = """<html><body>
        <header><h1>記事<strong>タイトル</strong></h1></header>
        <article class="article-section-module__abc__snippet">
          <div>最初の<strong>文章</strong>です。</div>
          <div><h2>見出し</h2></div>
          <div>二つ目<br>三つ目<a href="/link">リンク</a></div>
          <div hidden>非表示</div><script>無視</script>
        </article><h2>おすすめ記事</h2></body></html>""".encode("utf-8")
        markdown, limited = extract_markdown(html)
        self.assertEqual(markdown, "# 記事タイトル\n最初の文章です。\n## 見出し\n二つ目\n三つ目リンク\n")
        self.assertTrue(limited)

    def test_paywall_is_reported(self):
        html = b'<h1>Title</h1><article><p>Text</p></article><div data-optimizely-selector="prime_paywall"></div>'
        self.assertEqual(extract_markdown(html), ("# Title\nText\n", True))

    def test_full_article_without_paywall(self):
        self.assertEqual(extract_markdown(b'<h1>Title</h1><article><p>Text</p></article>'), ("# Title\nText\n", False))

    def test_missing_article_is_an_error(self):
        with self.assertRaises(ValueError):
            extract_markdown(b"<h1>Title</h1>")

    def test_output_filename_ignores_query(self):
        self.assertEqual(output_path("https://example.com/article/ABC?x=1", Path("out")), Path("out/ABC.md"))


class LoginUrlTests(unittest.TestCase):
    def test_login_page_ready(self):
        self.assertTrue(login_page_ready("https://id.nikkei.com/login/id"))
        self.assertTrue(login_page_ready("https://www.nikkei.com/"))
        self.assertFalse(login_page_ready("https://www.nikkei.com/login"))
        self.assertFalse(login_page_ready("https://www.nikkei.com/login/"))
        self.assertFalse(login_page_ready("https://id.nikkei.com.evil.example/login/id"))

    def test_accepts_valid_url(self):
        validate_nikkei_url("https://www.nikkei.com/prime/minutes/article/ABC")
        assert_login_origin("https://id.nikkei.com/login/password")

    def test_rejects_untrusted_article_urls(self):
        for url in ("http://www.nikkei.com/", "https://www.nikkei.com.evil.example/",
                    "https://www.nikkei.com@evil.example/", "https://www.nikkei.com:8443/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_nikkei_url(url)

    def test_rejects_untrusted_login_origin(self):
        for url in ("http://id.nikkei.com/login", "https://id.nikkei.com.evil.example/login",
                    "https://id.nikkei.com:8443/login"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                assert_login_origin(url)


class ArticleListTests(unittest.TestCase):
    listing_url = "https://www.nikkei.com/prime/minutes/sections/C4000002?offset=610"

    def test_extracts_unique_article_urls_only_from_listing_container(self):
        html = """<div class="index-module__abc__bodyDefaultHeader">
        <div><a href="/prime/minutes/article/ARTICLE001">記事1</a></div>
        <div><a href="https://www.nikkei.com/prime/minutes/article/ARTICLE002?ref=list">記事2</a></div>
        <div><a href="/prime/minutes/article/ARTICLE001">記事1重複</a></div>
        <div><a href="https://example.com/prime/minutes/article/ARTICLE003">外部URL</a></div>
        <div><a href="/prime/minutes/article/ARTICLE004/extra">不正形式</a></div>
        </div><div><a href="/prime/minutes/article/RECOMMENDED">おすすめ記事</a></div>""".encode("utf-8")
        self.assertEqual(
            extract_article_urls(html, self.listing_url),
            [
                "https://www.nikkei.com/prime/minutes/article/ARTICLE001",
                "https://www.nikkei.com/prime/minutes/article/ARTICLE002",
            ],
        )

    def test_section_url_detection(self):
        self.assertTrue(is_minutes_section_url(self.listing_url))
        self.assertFalse(is_minutes_section_url("https://www.nikkei.com/prime/minutes/article/ABC"))
        self.assertFalse(is_minutes_section_url("https://example.com/prime/minutes/sections/C4000002"))

    def test_url_file_name_includes_section_and_offset(self):
        self.assertEqual(
            article_urls_output_path(self.listing_url, Path("out")),
            Path("out/C4000002_offset-610_urls.txt"),
        )


class AuthenticatedDownloadTests(unittest.TestCase):
    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.sync_playwright")
    def test_multiple_articles_share_one_login_and_close_session(self, playwright_factory, get_id, get_password):
        playwright = playwright_factory.return_value.__enter__.return_value
        context = playwright.chromium.launch_persistent_context.return_value
        context.pages = []
        page = context.new_page.return_value
        page.goto.return_value.ok = True
        page.content.return_value = "<article>本文</article>"

        def navigate(url, **kwargs):
            page.url = url
            return page.goto.return_value

        page.goto.side_effect = navigate
        transitions = iter(["https://id.nikkei.com/login/id", "https://www.nikkei.com/"])
        page.wait_for_url.side_effect = lambda *args, **kwargs: setattr(page, "url", next(transitions))
        with authenticated_session() as active_page:
            for url in ("https://www.nikkei.com/article/a", "https://www.nikkei.com/article/b"):
                self.assertEqual(download_authenticated_page(active_page, url), b"<article>\xe6\x9c\xac\xe6\x96\x87</article>")
            with self.assertRaises(ValueError):
                download_authenticated_page(active_page, "https://example.com/")
            context.close.assert_not_called()
        context.close.assert_called_once()
        playwright.chromium.launch_persistent_context.assert_called_once()
        get_id.assert_called_once()
        get_password.assert_called_once()
        self.assertEqual([call.args[0] for call in page.goto.call_args_list], [
            "https://www.nikkei.com/login", "https://www.nikkei.com/article/a", "https://www.nikkei.com/article/b"
        ])

    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.sync_playwright")
    def test_login_and_fetch_article(self, playwright_factory, _get_id, _get_password):
        playwright = playwright_factory.return_value.__enter__.return_value
        browser = playwright.chromium.launch_persistent_context.return_value
        browser.pages = []
        page = browser.new_page.return_value
        page.goto.return_value.ok = True
        page.url = "https://id.nikkei.com/login/id"
        page.content.return_value = "<article>本文</article>"
        # URL changes to the article after navigation.
        def navigate(url, **kwargs):
            if url != "https://www.nikkei.com/login":
                page.url = url
            return page.goto.return_value
        page.goto.side_effect = navigate
        transitions = iter(["https://id.nikkei.com/login/id", "https://www.nikkei.com/"])
        page.wait_for_url.side_effect = lambda *args, **kwargs: setattr(page, "url", next(transitions))

        result = download_authenticated("https://www.nikkei.com/prime/minutes/article/ABC")

        self.assertEqual(result.decode("utf-8"), "<article>本文</article>")
        page.get_by_role.assert_any_call("textbox", name="パスワード")
        browser.close.assert_called_once()

    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.sync_playwright")
    def test_challenge_waits_for_manual_completion(self, playwright_factory, _get_id, _get_password):
        playwright = playwright_factory.return_value.__enter__.return_value
        browser = playwright.chromium.launch_persistent_context.return_value
        browser.pages = []
        page = browser.new_page.return_value
        page.url = "https://id.nikkei.com/login/id"
        page.content.return_value = "<article>本文</article>"
        page.goto.return_value.ok = True

        def navigate(url, **kwargs):
            if url != "https://www.nikkei.com/login":
                page.url = url
            return page.goto.return_value

        transitions = iter(["https://id.nikkei.com/login/id", "https://id.nikkei.com/login/challenge", "https://www.nikkei.com/"])
        page.goto.side_effect = navigate
        page.wait_for_url.side_effect = lambda *args, **kwargs: setattr(page, "url", next(transitions))
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = download_authenticated("https://www.nikkei.com/prime/minutes/article/ABC")
        self.assertIn("追加認証", stdout.getvalue())
        self.assertEqual(result.decode("utf-8"), "<article>本文</article>")
        self.assertEqual(page.wait_for_url.call_count, 3)
        playwright.chromium.launch_persistent_context.assert_called_once_with(str(CHROME_PROFILE), channel="chrome", headless=False)

    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.sync_playwright")
    def test_headless_challenge_reports_manual_authentication_required(self, playwright_factory, _get_id, _get_password):
        context = playwright_factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
        context.pages = []
        page = context.new_page.return_value
        page.url = "https://id.nikkei.com/login/id"
        transitions = iter(["https://id.nikkei.com/login/id", "https://id.nikkei.com/login/challenge"])
        page.wait_for_url.side_effect = lambda *args, **kwargs: setattr(page, "url", next(transitions))
        with self.assertRaisesRegex(RuntimeError, "追加認証が必要"):
            download_authenticated("https://www.nikkei.com/prime/minutes/article/ABC", show_browser=False)

    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.sync_playwright")
    def test_existing_session_skips_login_form(self, playwright_factory, _get_id, _get_password):
        context = playwright_factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
        context.pages = []
        page = context.new_page.return_value
        page.url = "https://www.nikkei.com/"
        page.goto.return_value.ok = True
        page.content.return_value = "<article>本文</article>"
        def navigate(url, **kwargs):
            page.url = "https://www.nikkei.com/" if url.endswith("/login") else url
            return page.goto.return_value
        page.goto.side_effect = navigate
        result = download_authenticated("https://www.nikkei.com/prime/minutes/article/ABC")
        self.assertEqual(result.decode("utf-8"), "<article>本文</article>")
        page.get_by_role.assert_not_called()
        context.close.assert_called_once()


class PasswordErrorOutputTests(unittest.TestCase):
    @patch("credentials.get_password", return_value="dummy-password")
    @patch("credentials.get_id", return_value="dummy-id")
    @patch("minutes_to_md.download_authenticated", side_effect=RuntimeError("失敗"))
    @patch("sys.argv", ["minutes_to_md.py", "https://www.nikkei.com/article", "out", "--login"])
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_login_failure_prints_password(self, stderr, _download, _get_id, _get_password):
        self.assertEqual(main(), 1)
        self.assertIn("保存済みパスワード: dummy-password", stderr.getvalue())

    @patch("credentials.get_password")
    @patch("minutes_to_md.download", side_effect=ValueError("失敗"))
    @patch("sys.argv", ["minutes_to_md.py", "https://example.com/article", "out"])
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_anonymous_failure_does_not_read_password(self, stderr, _download, get_password):
        self.assertEqual(main(), 1)
        get_password.assert_not_called()
        self.assertNotIn("保存済みパスワード", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()