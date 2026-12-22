import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from batch_minutes_to_md import main


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.input_dir = self.root / "in"
        self.output_dir = self.root / "out"
        self.input_dir.mkdir()
        self.args = ["--input-dir", str(self.input_dir), "--output-dir", str(self.output_dir), "--interval", "0"]

    @patch("batch_minutes_to_md.download")
    def test_saves_article_date_to_markdown_file(self, download):
        (self.input_dir / "urls.txt").write_text("https://example.com/one\n", encoding="utf-8")
        download.return_value = """<html><body><div><div><div><div></div><div><div><div><div><div>
          <header><h1>タイトル</h1><div><time>2026年12月22日</time></div></header>
          <article><p>本文</p></article>
        </div></div></div></div></div></div></div></div></body></html>""".encode("utf-8")
        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(self.args), 0)
        self.assertEqual((self.output_dir / "one.md").read_text(encoding="utf-8"), "2026年12月22日\n# タイトル\n本文\n")

    @patch("batch_minutes_to_md.download")
    def test_processes_files_and_lines_in_order_and_continues_after_failure(self, download):
        (self.input_dir / "urls2.txt").write_text("https://example.com/three\n", encoding="utf-8")
        (self.input_dir / "urls1.txt").write_text(
            "\ufeff# comment\nhttps://example.com/one\n\nhttps://example.com/broken\n", encoding="utf-8"
        )
        (self.input_dir / "ignored.csv").write_text("https://example.com/ignored", encoding="utf-8")
        download.side_effect = [b"<article>one</article>", ValueError("bad URL"), b"<article>three</article>"]
        with patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO) as stderr:
            result = main(self.args)
        self.assertEqual(result, 1)
        self.assertEqual(download.call_args_list, [call("https://example.com/one"), call("https://example.com/broken"), call("https://example.com/three")])
        self.assertEqual((self.output_dir / "one.md").read_text(encoding="utf-8"), "one\n")
        self.assertEqual((self.output_dir / "three.md").read_text(encoding="utf-8"), "three\n")
        self.assertIn("urls1.txt:4", stderr.getvalue())

    @patch("batch_minutes_to_md.time.sleep")
    @patch("batch_minutes_to_md.download_authenticated_page", return_value=b"<article>text</article>")
    @patch("batch_minutes_to_md.authenticated_session")
    def test_authenticated_mode_and_interval(self, session, download, sleep):
        (self.input_dir / "urls.txt").write_text("https://www.nikkei.com/a\nhttps://www.nikkei.com/b\n", encoding="utf-8")
        with patch("sys.stdout", new_callable=io.StringIO):
            result = main(self.args[:-2] + ["--login", "--headless", "--interval", "2"])
        self.assertEqual(result, 0)
        session.assert_called_once_with(False)
        session.return_value.__enter__.assert_called_once()
        session.return_value.__exit__.assert_called_once()
        page = session.return_value.__enter__.return_value
        self.assertEqual(download.call_args_list, [call(page, "https://www.nikkei.com/a"), call(page, "https://www.nikkei.com/b")])
        sleep.assert_called_once_with(2.0)

    @patch("batch_minutes_to_md.download_authenticated_page", side_effect=[ValueError("取得失敗"), b"<article>text</article>"])
    @patch("batch_minutes_to_md.authenticated_session")
    def test_failed_article_reuses_session_for_next_article(self, session, download):
        (self.input_dir / "urls.txt").write_text(
            "https://example.com/invalid\nhttps://www.nikkei.com/a\nhttps://www.nikkei.com/b\n", encoding="utf-8"
        )
        with patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(main(self.args + ["--login"]), 1)
        session.assert_called_once_with(True)
        session.return_value.__exit__.assert_called_once()
        self.assertEqual(download.call_count, 2)
        self.assertTrue((self.output_dir / "b.md").is_file())

    def test_missing_empty_and_unreadable_inputs_fail(self):
        with patch("sys.stderr", new_callable=io.StringIO), patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(["--input-dir", str(self.root / "missing")]), 1)
            self.assertEqual(main(self.args), 1)
            (self.input_dir / "empty.txt").write_text("# comment\n\n", encoding="utf-8")
            self.assertEqual(main(self.args), 1)
            (self.input_dir / "invalid.txt").write_bytes(b"\xff")
            self.assertEqual(main(self.args), 1)

    def test_rejects_invalid_interval(self):
        for value in ("-1", "nan", "inf", "invalid"):
            with self.subTest(value=value), patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
                main(self.args + ["--interval", value])


if __name__ == "__main__":
    unittest.main()