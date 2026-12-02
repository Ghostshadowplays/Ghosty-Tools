"""ShadowKeys security review: KDF versioning, clipboard guard and auto-lock."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.core.password_manager import KDF_ITERATIONS, LEGACY_KDF_ITERATIONS, PasswordManager
from src.core.portable_vault import decrypt_backup, encrypt_backup, generate_recovery_key, VaultRecoveryError


class FastKdf:
    """PBKDF2 is intentionally slow; tests record the requested work factor instead."""

    def __init__(self):
        self.calls = []

    def __call__(self, manager, password, salt, iterations=LEGACY_KDF_ITERATIONS):
        import base64
        import hashlib
        self.calls.append(iterations)
        return base64.urlsafe_b64encode(hashlib.pbkdf2_hmac("sha256", password.encode(), salt + str(iterations).encode(), 1))


class VaultKdfTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "vault.db"
        self.kdf = FastKdf()
        patcher = patch.object(PasswordManager, "_derive_key", lambda manager, *args: self.kdf(manager, *args))
        patcher.start()
        self.addCleanup(patcher.stop)

    def metadata(self, key):
        with closing(sqlite3.connect(self.path)) as connection:
            row = connection.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def test_new_vault_records_current_work_factor(self):
        manager = PasswordManager(str(self.path))
        self.assertTrue(manager.initialize_vault("correct horse battery"))
        self.assertEqual(int(self.metadata("kdf_iterations")), KDF_ITERATIONS)
        self.assertEqual(self.kdf.calls[-1], KDF_ITERATIONS)
        manager.clear_memory()
        self.assertTrue(manager.unlock("correct horse battery"))
        self.assertEqual(self.kdf.calls[-1], KDF_ITERATIONS)
        self.assertFalse(manager.kdf_parameters()["legacy"])

    def test_legacy_vault_without_metadata_still_unlocks(self):
        manager = PasswordManager(str(self.path))
        manager.initialize_vault("correct horse battery")
        manager.save_password("example.org", "secret-value")
        # Recreate a vault exactly as older releases wrote it.
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DELETE FROM metadata WHERE key='kdf_iterations'")
            connection.execute("DELETE FROM passwords")
            connection.execute("DELETE FROM metadata")
        legacy = PasswordManager(str(self.path))
        salt = os.urandom(16)
        from cryptography.fernet import Fernet
        cipher = Fernet(self.kdf(legacy, "old password", salt, LEGACY_KDF_ITERATIONS))
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executemany("INSERT INTO metadata VALUES (?, ?)", [("salt", salt), ("verify", cipher.encrypt(b"VERIFY_KEY_OK"))])
            connection.execute("INSERT INTO passwords VALUES (?, ?, ?)", ("site", cipher.encrypt(b"pw"), cipher.encrypt(b"")))
        self.assertTrue(legacy.unlock("old password"))
        self.assertEqual(self.kdf.calls[-1], LEGACY_KDF_ITERATIONS)
        self.assertEqual(legacy.passwords, {"site": "pw"})
        self.assertTrue(legacy.kdf_parameters()["legacy"])

    def test_out_of_range_work_factor_is_refused(self):
        manager = PasswordManager(str(self.path))
        manager.initialize_vault("correct horse battery")
        manager.clear_memory()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE metadata SET value=? WHERE key='kdf_iterations'", (b"10",))
        self.assertFalse(manager.unlock("correct horse battery"))
        self.assertIsNone(manager.cipher)


class PortableRecoveryReviewTests(unittest.TestCase):
    def test_salt_and_nonce_are_unique_per_backup(self):
        key = generate_recovery_key()
        import json
        first = json.loads(encrypt_backup({"a": "b"}, key))["header"]
        second = json.loads(encrypt_backup({"a": "b"}, key))["header"]
        self.assertNotEqual(first["salt"], second["salt"])
        self.assertNotEqual(first["nonce"], second["nonce"])

    def test_wrong_well_formed_key_fails_authentication(self):
        backup = encrypt_backup({"a": "b"}, generate_recovery_key())
        with self.assertRaisesRegex(VaultRecoveryError, "Incorrect recovery key"):
            decrypt_backup(backup, generate_recovery_key())


class ClipboardGuardTests(unittest.TestCase):
    def test_only_clears_when_clipboard_still_holds_secret(self):
        from src.gui.vault_security import ClipboardGuard
        guard = ClipboardGuard()
        self.assertFalse(guard.still_ours("anything"))
        guard.remember("s3cret")
        self.assertTrue(guard.armed)
        self.assertTrue(guard.still_ours("s3cret"))
        self.assertFalse(guard.still_ours("user copied this later"))
        self.assertTrue(guard.still_ours(None))
        self.assertNotIn(b"s3cret", repr(guard.__dict__).encode())
        guard.forget()
        self.assertFalse(guard.armed)


class AutoLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_expiry_locks_only_unlocked_vault(self):
        from PyQt6.QtCore import QObject
        from src.gui.vault_security import VaultAutoLock
        window = QObject()
        window.password_manager = MagicMock(cipher=object())
        window.lock_vault = MagicMock()
        window.log_signal = MagicMock()
        lock = VaultAutoLock(window, minutes=1)
        lock.touch()
        self.assertTrue(lock.timer.isActive())
        lock._expired()
        window.lock_vault.assert_called_once()
        window.password_manager.cipher = None
        lock._expired()
        window.lock_vault.assert_called_once()
        lock.touch()
        self.assertFalse(lock.timer.isActive())
        self.app.removeEventFilter(lock)


if __name__ == "__main__":
    unittest.main()
