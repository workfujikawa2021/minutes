import unittest

from minutes_to_md import extract_markdown


class FullArticleTests(unittest.TestCase):
    def test_authenticated_section(self):
        html = """<h1>記事タイトル</h1>
        <section class="article-section-module__abc__articleFullyReadable other">
          <div>記事の<strong>本文</strong></div><div><h2>見出し</h2></div><div>続き</div>
        </section><div><h2>おすすめ記事</h2></div>""".encode("utf-8")
        markdown, limited = extract_markdown(html)
        self.assertEqual(markdown, "# 記事タイトル\n記事の本文\n## 見出し\n続き\n")
        self.assertFalse(limited)