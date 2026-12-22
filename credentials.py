"""Windows資格情報マネージャーに日経のパスワードを保管する。"""

import getpass
import sys
from pathlib import Path

from dotenv import dotenv_values
from keyring.backends.Windows import WinVaultKeyring
from keyring.errors import KeyringError


SERVICE_NAME = "minutes.nikkei.com"
ENV_PATH = Path(__file__).resolve().with_name(".env")


def get_id() -> str:
    user_id = dotenv_values(ENV_PATH).get("NIKKEI_ID")
    if not user_id:
        raise ValueError(".envにNIKKEI_IDを設定してください。")
    return user_id


def save_password(user_id: str, password: str) -> None:
    if not user_id or not password:
        raise ValueError("IDとパスワードは空にできません。")
    vault = WinVaultKeyring()
    vault.set_password(SERVICE_NAME, user_id, password)
    if vault.get_password(SERVICE_NAME, user_id) != password:
        raise RuntimeError("資格情報を保存後に確認できませんでした。")


def get_password(user_id: str) -> str | None:
    return WinVaultKeyring().get_password(SERVICE_NAME, user_id)


def main() -> int:
    try:
        user_id = get_id()
        password = getpass.getpass("パスワード: ")
        save_password(user_id, password)
    except (ValueError, KeyringError, OSError, RuntimeError) as exc:
        print(f"資格情報を保存できませんでした: {exc}", file=sys.stderr)
        return 1
    print("Windows資格情報マネージャーにパスワードを保存しました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())