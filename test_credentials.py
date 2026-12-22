import unittest
from unittest.mock import patch

import credentials


class CredentialsTests(unittest.TestCase):
    @patch("credentials.WinVaultKeyring")
    def test_password_is_saved_and_verified(self, vault_class):
        vault = vault_class.return_value
        vault.get_password.return_value = "test-password"
        credentials.save_password("user", "test-password")
        vault.set_password.assert_called_once_with(credentials.SERVICE_NAME, "user", "test-password")
        vault.get_password.assert_called_once_with(credentials.SERVICE_NAME, "user")

    @patch("credentials.WinVaultKeyring")
    def test_verification_failure_raises(self, vault_class):
        vault_class.return_value.get_password.return_value = None
        with self.assertRaises(RuntimeError):
            credentials.save_password("user", "test-password")

    def test_empty_password_is_rejected(self):
        with self.assertRaises(ValueError):
            credentials.save_password("user", "")


if __name__ == "__main__":
    unittest.main()