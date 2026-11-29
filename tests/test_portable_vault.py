"""Portable recovery must preserve existing data on every rejected import."""

import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core.password_manager import PasswordManager
from src.core.portable_vault import (VaultRecoveryError, decrypt_backup, encrypt_backup,
                                    generate_recovery_key, validate_entries)


class PortableVaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = PasswordManager(str(self.root / "source.db"))
        self.assertTrue(self.source.initialize_vault("source-master-password"))
        self.source.save_password("example.test", "  pässword  ")
        self.key = generate_recovery_key()
        self.backup = self.root / "backup.ghostyvault"
        self.source.export_backup(self.backup, self.key)

    def test_move_to_new_installation_with_new_master(self):
        target = PasswordManager(str(self.root / "new-pc.db"))
        source_before = Path(self.source.db_path).read_bytes()
        self.assertEqual(target.recover_backup(self.backup, self.key, "new-master-password"), 1)
        self.assertEqual(target.passwords, {"example.test": "  pässword  "})
        target.clear_memory()
        self.assertTrue(target.unlock("new-master-password"))
        self.assertFalse(target.unlock("source-master-password"))
        self.assertEqual(Path(self.source.db_path).read_bytes(), source_before)
        self.assertTrue(self.source.unlock("source-master-password"))

    def test_backup_contains_no_entries_or_key_and_uses_unique_randomness(self):
        first = self.backup.read_bytes()
        second = encrypt_backup(self.source.passwords, self.key)
        self.assertNotEqual(first, second)
        for forbidden in (b"example.test", "  pässword  ".encode(), self.key.encode()):
            self.assertNotIn(forbidden, first)
        envelope = json.loads(first)
        self.assertEqual(envelope["header"]["cipher"], "AES-256-GCM")
        self.assertEqual(envelope["header"]["kdf"]["name"], "Argon2id")

    def test_wrong_key_never_changes_existing_vault_or_memory(self):
        before = Path(self.source.db_path).read_bytes()
        passwords = dict(self.source.passwords)
        with self.assertRaises(VaultRecoveryError):
            self.source.recover_backup(self.backup, generate_recovery_key(), "new-master-password", replace=True)
        self.assertEqual(Path(self.source.db_path).read_bytes(), before)
        self.assertEqual(self.source.passwords, passwords)

    def test_unapproved_or_locked_replacement_rejected(self):
        before = Path(self.source.db_path).read_bytes()
        with self.assertRaises(VaultRecoveryError):
            self.source.recover_backup(self.backup, self.key, "new-master-password")
        self.source.clear_memory()
        with self.assertRaises(VaultRecoveryError):
            self.source.recover_backup(self.backup, self.key, "new-master-password", replace=True)
        self.assertEqual(Path(self.source.db_path).read_bytes(), before)

    def test_corrupted_ciphertext_and_authenticated_nonce_rejected(self):
        for field in ("ciphertext", "nonce", "salt"):
            data = json.loads(self.backup.read_bytes())
            owner = data if field == "ciphertext" else data["header"]
            owner[field] = ("B" if owner[field][0] != "B" else "C") + owner[field][1:]
            with self.assertRaises(VaultRecoveryError):
                decrypt_backup(json.dumps(data).encode(), self.key)

    def test_untrusted_kdf_parameters_rejected_before_derivation(self):
        data = json.loads(self.backup.read_bytes())
        data["header"]["kdf"]["memory_kib"] = 2 ** 40
        with patch("src.core.portable_vault.derive_key") as derive:
            with self.assertRaises(VaultRecoveryError):
                decrypt_backup(json.dumps(data).encode(), self.key)
            derive.assert_not_called()

    def test_duplicate_entries_and_unsupported_schema_rejected(self):
        with self.assertRaises(VaultRecoveryError):
            validate_entries([{"site": "same", "password": "1"}, {"site": "same", "password": "2"}])
        data = json.loads(self.backup.read_bytes())
        data["header"]["version"] = 99
        with self.assertRaises(VaultRecoveryError):
            decrypt_backup(json.dumps(data).encode(), self.key)

    def test_database_write_failure_rolls_back_original_data(self):
        with closing(sqlite3.connect(self.source.db_path)) as connection, connection:
            connection.execute("CREATE TRIGGER reject_import BEFORE INSERT ON passwords BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        before = Path(self.source.db_path).read_bytes()
        with self.assertRaises(sqlite3.DatabaseError):
            self.source.recover_backup(self.backup, self.key, "new-master-password", replace=True)
        self.assertEqual(Path(self.source.db_path).read_bytes(), before)
        self.assertTrue(self.source.unlock("source-master-password"))

    def test_failed_export_never_truncates_previous_backup(self):
        before = self.backup.read_bytes()
        with patch("src.core.password_manager.os.replace", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                self.source.export_backup(self.backup, self.key)
        self.assertEqual(self.backup.read_bytes(), before)
        self.assertEqual(list(self.root.glob(".vault-*")), [])

    def test_export_cannot_overwrite_local_database(self):
        with self.assertRaises(VaultRecoveryError):
            self.source.export_backup(self.source.db_path, self.key)

    def test_legacy_corrupt_entry_blocks_unlock_and_export(self):
        with closing(sqlite3.connect(self.source.db_path)) as connection, connection:
            connection.execute("UPDATE passwords SET encrypted_password = ?", (b"broken",))
        self.assertFalse(self.source.unlock("source-master-password"))
        self.assertIsNone(self.source.cipher)
        self.assertEqual(self.source.passwords, {})

    def test_recovery_logs_do_not_contain_secrets(self):
        with self.assertLogs("src.core.password_manager", level="INFO") as logs:
            self.source.recover_backup(self.backup, self.key, "new-master-password", replace=True)
        text = "\n".join(logs.output)
        for secret in (self.key, "new-master-password", "pässword", "example.test"):
            self.assertNotIn(secret, text)

    def test_external_change_during_import_is_preserved(self):
        from src.core.portable_vault import decrypt_backup as real_decrypt
        def change_local(raw, key, **kwargs):
            entries = real_decrypt(raw, key, **kwargs)
            self.source.save_password("new-external-entry", "preserve-me")
            return entries
        with patch("src.core.portable_vault.decrypt_backup", side_effect=change_local):
            with self.assertRaises(VaultRecoveryError):
                self.source.recover_backup(self.backup, self.key, "new-master-password", replace=True)
        self.assertTrue(self.source.unlock("source-master-password"))
        self.assertEqual(self.source.passwords["new-external-entry"], "preserve-me")

    def test_incomplete_local_vault_is_not_silently_reinitialised_or_replaced(self):
        with closing(sqlite3.connect(self.source.db_path)) as connection, connection:
            connection.execute("DELETE FROM metadata WHERE key='salt'")
        before = Path(self.source.db_path).read_bytes()
        self.assertFalse(self.source.initialize_vault("new-master-password"))
        with self.assertRaises(VaultRecoveryError):
            self.source.recover_backup(self.backup, self.key, "new-master-password", replace=True)
        self.assertEqual(Path(self.source.db_path).read_bytes(), before)
