#!/usr/bin/env python3
"""入力フォルダーのURLを順番に取得し、Markdownに保存する。"""

import argparse
import math
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError, URLError

from keyring.errors import KeyringError

from minutes_to_md import (
    authenticated_session, download, download_authenticated_page, extract_markdown,
    output_path, validate_nikkei_url,
)


BASE_DIR = Path(__file__).resolve().parent


def nonnegative_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("待機秒数は0以上の数値を指定してください。") from exc
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("待機秒数は0以上の数値を指定してください。")
    return seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="入力フォルダーのURLを順番に取得します。")
    parser.add_argument("--input-dir", type=Path, default=BASE_DIR / "in", help="URL一覧の入力先（既定: in）")
    parser.add_argument("--output-dir", type=Path, default=BASE_DIR / "out", help="Markdownの出力先（既定: out）")
    parser.add_argument("--login", action="store_true", help="保存済みの資格情報でログインして取得")
    parser.add_argument("--headless", action="store_true", help="ログイン時のブラウザーを非表示にする")
    parser.add_argument("--interval", type=nonnegative_seconds, default=1.0, help="URL間の待機秒数（既定: 1）")
    args = parser.parse_args(argv)

    if not args.input_dir.is_dir():
        print(f"エラー: 入力フォルダーが見つかりません: {args.input_dir}", file=sys.stderr)
        return 1
    files = sorted(path for path in args.input_dir.glob("*.txt") if path.is_file())
    if not files:
        print(f"エラー: 入力フォルダーにテキストファイルがありません: {args.input_dir}", file=sys.stderr)
        return 1

    with ExitStack() as stack:
        return process_files(args, files, stack)


def process_files(args: argparse.Namespace, files: list[Path], stack: ExitStack) -> int:
    succeeded = failed = attempted = 0
    page = None
    for file in files:
        try:
            lines = file.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError) as exc:
            print(f"エラー: {file} を読み込めません: {exc}", file=sys.stderr)
            failed += 1
            continue

        for line_number, line in enumerate(lines, 1):
            url = line.strip()
            if not url or url.startswith("#"):
                continue
            if attempted and args.interval:
                time.sleep(args.interval)
            attempted += 1
            print(f"取得中: {file.name}:{line_number} {url}", flush=True)
            try:
                if args.login:
                    validate_nikkei_url(url)
                    if page is None:
                        page = stack.enter_context(authenticated_session(not args.headless))
                    html = download_authenticated_page(page, url)
                else:
                    html = download(url)
                markdown, limited = extract_markdown(html)
                path = output_path(url, args.output_dir)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(markdown, encoding="utf-8")
            except (HTTPError, URLError, OSError, ValueError, RuntimeError, KeyringError) as exc:
                print(f"エラー: {file.name}:{line_number}: {exc}", file=sys.stderr)
                failed += 1
                continue

            succeeded += 1
            print(f"保存しました: {path}")
            if limited:
                print(f"注意: {url} は取得できた範囲のみ保存しました。", file=sys.stderr)

    print(f"完了: 成功 {succeeded} 件、失敗 {failed} 件")
    if not attempted:
        print("エラー: 取得するURLがありません。", file=sys.stderr)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())