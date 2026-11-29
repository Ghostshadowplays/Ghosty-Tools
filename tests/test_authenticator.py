"""RFC TOTP vectors, encrypted storage, offline QR input and recovery."""

import base64
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core.authenticator import (AuthenticatorError, current_code, import_qr_image,
                                    parse_totp_uri, seconds_remaining, validate_entry)
from src.core.password_manager import PasswordManager
from src.core.portable_vault import VaultRecoveryError, decrypt_backup, encrypt_backup


SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
ENTRY = {"service": "Fixture Service", "account": "fixture@example.test", "secret": SECRET,
         "notes": "Private fixture notes", "algorithm": "SHA1", "digits": 6, "period": 30}


class TOTPTests(unittest.TestCase):
    def test_rfc_6238_sha1_vectors_with_standard_six_digit_truncation(self):
        for timestamp, expected in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                                    (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(current_code(ENTRY, timestamp), expected)

    def test_rfc_sha256_and_sha512_vectors(self):
        for algorithm, raw, expected in (("SHA256", b"12345678901234567890123456789012", "119246"),
                                        ("SHA512", b"1234567890123456789012345678901234567890123456789012345678901234", "693936")):
            entry = {**ENTRY, "algorithm": algorithm, "secret": base64.b32encode(raw).decode()}
            self.assertEqual(current_code(entry, 59), expected)

    def test_countdown_and_period_rollover(self):
        self.assertEqual(seconds_remaining(59.9), 1)
        self.assertEqual(seconds_remaining(60), 30)
        self.assertEqual(current_code(ENTRY, 30), current_code(ENTRY, 59.9))
        self.assertNotEqual(current_code(ENTRY, 59), current_code(ENTRY, 60))

    def test_standard_qr_provisioning_uri(self):
        uri = "otpauth://totp/Fixture%20Service:fixture%40example.test?secret=" + SECRET + "&issuer=Fixture%20Service"
        entry = parse_totp_uri(uri)
        self.assertEqual(entry["service"], ENTRY["service"])
        self.assertEqual(entry["account"], ENTRY["account"])
        self.assertEqual(current_code(entry, 59), "287082")

    def test_unsupported_uris_and_ambiguous_parameters_do_not_echo_the_secret(self):
        for uri in ("https://example.test/" + SECRET,
                    "otpauth://hotp/Test?secret=" + SECRET + "&counter=0",
                    "otpauth://totp/Test?secret=" + SECRET + "&digits=8",
                    "otpauth://totp/Test?secret=" + SECRET + "&period=60",
                    "otpauth://totp/Test?secret=" + SECRET + "&secret=" + SECRET):
            with self.subTest(uri_kind=uri.split(":")[0]), self.assertRaises(AuthenticatorError) as raised:
                parse_totp_uri(uri)
            self.assertNotIn(SECRET, str(raised.exception))

    def test_invalid_manual_secret_rejected_without_reflecting_input(self):
        with self.assertRaises(AuthenticatorError) as raised:
            validate_entry({**ENTRY, "secret": "private-invalid-secret"})
        self.assertNotIn("private-invalid-secret", str(raised.exception))

    def test_qr_image_is_decoded_offline(self):
        import zxingcpp
        from PIL import Image
        uri = "otpauth://totp/Fixture:account?secret=" + SECRET + "&issuer=Fixture"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.png"
            barcode = zxingcpp.create_barcode(uri, zxingcpp.BarcodeFormat.QRCode)
            image = zxingcpp.write_barcode_to_image(barcode, scale=5)
            Image.fromarray(image).save(path)
            entry = import_qr_image(path)
            self.assertEqual(entry["secret"], SECRET)
            self.assertEqual(entry["account"], "account")


class AuthenticatorVaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "vault.db"
        self.manager = PasswordManager(str(self.path))
        self.assertTrue(self.manager.initialize_vault("fixture-master-password"))

    def test_all_authenticator_fields_and_username_are_encrypted_on_disk(self):
        identity = self.manager.save_authenticator(ENTRY)
        self.manager.save_password("fixture.test", "password-value", "private-user@example.test")
        data = self.path.read_bytes()
        for value in (ENTRY["secret"], ENTRY["service"], ENTRY["account"], ENTRY["notes"], "private-user@example.test", "password-value"):
            self.assertNotIn(value.encode(), data)
        self.manager.clear_memory()
        self.assertTrue(self.manager.unlock("fixture-master-password"))
        self.assertEqual(self.manager.authenticator_code(identity, 59), "287082")
        self.assertEqual(self.manager.usernames["fixture.test"], "private-user@example.test")

    def test_lock_clears_caches_and_blocks_all_authenticator_access(self):
        identity = self.manager.save_authenticator(ENTRY)
        self.manager.save_password("fixture", "password-value", "private-user")
        previous = self.manager.authenticators[identity]
        self.manager.clear_memory()
        self.assertEqual(self.manager.authenticators, {})
        self.assertEqual(self.manager.usernames, {})
        self.assertEqual(self.manager.passwords, {})
        self.assertEqual(previous, {})
        for operation in (lambda: self.manager.authenticator_code(identity), lambda: self.manager.save_authenticator(ENTRY),
                          lambda: self.manager.delete_authenticator(identity)):
            with self.assertRaises(AuthenticatorError):
                operation()

    def test_edit_and_delete_round_trip(self):
        identity = self.manager.save_authenticator(ENTRY)
        self.manager.save_authenticator({**ENTRY, "service": "Edited", "notes": "Updated"}, identity)
        self.manager.clear_memory()
        self.assertTrue(self.manager.unlock("fixture-master-password"))
        self.assertEqual(self.manager.authenticators[identity]["service"], "Edited")
        self.manager.delete_authenticator(identity)
        self.assertEqual(self.manager.authenticators, {})
        self.manager.clear_memory()
        self.assertTrue(self.manager.unlock("fixture-master-password"))
        self.assertEqual(self.manager.authenticators, {})

    def test_portable_backup_preserves_authenticators_and_usernames(self):
        identity = self.manager.save_authenticator(ENTRY)
        self.manager.save_password("fixture", "password-value", "private-user")
        recovery_key = self.manager.generate_recovery_key()
        backup = Path(self.temp.name) / "portable.ghostyvault"
        self.manager.export_backup(backup, recovery_key)
        for value in (SECRET, ENTRY["service"], "private-user"):
            self.assertNotIn(value.encode(), backup.read_bytes())
        target = PasswordManager(str(Path(self.temp.name) / "new-pc.db"))
        target.recover_backup(backup, recovery_key, "new-master-password")
        self.assertEqual(target.authenticator_code(identity, 59), "287082")
        self.assertEqual(target.usernames["fixture"], "private-user")
        target.clear_memory()
        self.assertTrue(target.unlock("new-master-password"))
        self.assertEqual(target.authenticators[identity]["notes"], ENTRY["notes"])

    def test_version_one_backups_remain_supported(self):
        key = self.manager.generate_recovery_key()
        encrypted = encrypt_backup({"legacy": "old-password"}, key)
        self.assertEqual(json.loads(encrypted)["header"]["version"], 1)
        contents = decrypt_backup(encrypted, key, include_contents=True)
        self.assertEqual(contents, {"passwords": {"legacy": "old-password"}, "usernames": {"legacy": ""}, "authenticators": {}})

    def test_lock_during_recovery_cannot_unlock_or_replace_the_vault(self):
        self.manager.save_authenticator(ENTRY)
        key = self.manager.generate_recovery_key()
        backup = Path(self.temp.name) / "backup.ghostyvault"
        self.manager.export_backup(backup, key)
        before = self.path.read_bytes()
        def lock_during_decryption(*args, **kwargs):
            contents = decrypt_backup(*args, **kwargs)
            self.manager.clear_memory()
            return contents
        with patch("src.core.portable_vault.decrypt_backup", side_effect=lock_during_decryption):
            with self.assertRaises(VaultRecoveryError):
                self.manager.recover_backup(backup, key, "new-master-password", replace=True)
        self.assertIsNone(self.manager.cipher)
        self.assertEqual(self.path.read_bytes(), before)

    def test_old_local_database_migrates_without_requiring_new_master_password(self):
        self.manager.save_password("legacy", "old-password")
        self.manager.clear_memory()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("ALTER TABLE passwords DROP COLUMN encrypted_username")
            connection.execute("DROP TABLE authenticators")
        old = PasswordManager(str(self.path))
        self.assertTrue(old.unlock("fixture-master-password"))
        self.assertEqual(old.passwords["legacy"], "old-password")
        self.assertEqual(old.usernames["legacy"], "")

    def test_corrupted_authenticator_record_prevents_partial_unlock(self):
        self.manager.save_authenticator(ENTRY)
        self.manager.clear_memory()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("UPDATE authenticators SET encrypted_entry=?", (b"corrupted",))
        self.assertFalse(self.manager.unlock("fixture-master-password"))
        self.assertIsNone(self.manager.cipher)
        self.assertEqual(self.manager.authenticators, {})

    def test_authenticator_insert_failure_preserves_destination_vault(self):
        identity = self.manager.save_authenticator(ENTRY)
        self.manager.save_password("fixture", "original-password", "original-user")
        key = self.manager.generate_recovery_key()
        backup = Path(self.temp.name) / "backup.ghostyvault"
        self.manager.export_backup(backup, key)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TRIGGER reject_auth_import BEFORE INSERT ON authenticators BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        before = self.path.read_bytes()
        with self.assertRaises(sqlite3.DatabaseError):
            self.manager.recover_backup(backup, key, "new-master-password", replace=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(self.manager.unlock("fixture-master-password"))
        self.assertEqual(self.manager.authenticator_code(identity, 59), "287082")
        self.assertEqual(self.manager.usernames["fixture"], "original-user")

    def test_secret_values_never_appear_in_application_logs(self):
        with self.assertLogs("src.core.password_manager", level="INFO") as logs:
            identity = self.manager.save_authenticator(ENTRY)
            self.manager.authenticator_code(identity, 59)
            self.manager.delete_authenticator(identity)
        for value in (SECRET, ENTRY["service"], ENTRY["account"], ENTRY["notes"], "287082"):
            self.assertNotIn(value, "\n".join(logs.output))
