import os
import sqlite3
import json
import logging
import base64
import secrets
from contextlib import closing
from pathlib import Path
import tempfile
import threading
import uuid
from typing import Any
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.backends import default_backend

logger = logging.getLogger(__name__)

# PBKDF2-HMAC-SHA256 work factors. Existing vaults keep the factor they were
# created with (recorded in metadata, or the legacy default when absent) so no
# vault ever becomes unreadable; new and recovered vaults use the current
# OWASP-recommended factor.
LEGACY_KDF_ITERATIONS = 390000
KDF_ITERATIONS = 600000
KDF_ITERATION_BOUNDS = (100000, 10000000)


class PasswordManager:
    def __init__(self, db_path):
        self.db_path = db_path
        self.key = None
        self.cipher = None
        self.passwords: dict[str, str] = {}
        self.usernames: dict[str, str] = {}
        self.authenticators: dict[str, dict[str, Any]] = {}
        self._state_lock = threading.RLock()
        self._lock_epoch = 0
        self._init_db()

    def _init_db(self):
        """Initialize SQLite database tables."""
        try:
            # Ensure directory exists
            db_dir = os.path.dirname(self.db_path)
            if db_dir and not os.path.exists(db_dir):
                os.makedirs(db_dir, exist_ok=True)
            
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value BLOB
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS passwords (
                    site TEXT PRIMARY KEY,
                    encrypted_password BLOB,
                    encrypted_username BLOB
                )
            ''')
            if "encrypted_username" not in {row[1] for row in cursor.execute("PRAGMA table_info(passwords)")}:
                cursor.execute("ALTER TABLE passwords ADD COLUMN encrypted_username BLOB")
            cursor.execute("CREATE TABLE IF NOT EXISTS authenticators (id TEXT PRIMARY KEY, encrypted_entry BLOB NOT NULL)")
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")

    def exists(self):
        """Checks if a vault already exists in the database (has a salt)."""
        try:
            if not os.path.exists(self.db_path):
                return False
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM metadata WHERE key = 'salt'")
            row = cursor.fetchone()
            conn.close()
            return row is not None
        except Exception:
            return False

    def initialize_vault(self, master_password):
        """Creates a new vault with master password and salt."""
        if self.exists():
            return False
        try:
            with closing(sqlite3.connect(self.db_path)) as current:
                if (current.execute("SELECT 1 FROM passwords LIMIT 1").fetchone()
                        or current.execute("SELECT 1 FROM metadata LIMIT 1").fetchone()
                        or current.execute("SELECT 1 FROM authenticators LIMIT 1").fetchone()):
                    logger.error("Unrecognised local vault data was preserved; initialization cancelled")
                    return False
        except sqlite3.Error:
            logger.error("Local vault could not be inspected; initialization cancelled")
            return False
        salt = secrets.token_bytes(16)
        self.key = self._derive_key(master_password, salt, KDF_ITERATIONS)
        self.cipher = Fernet(self.key)
        
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('salt', ?)", (salt,))
            cursor.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('kdf_iterations', ?)",
                           (str(KDF_ITERATIONS).encode("ascii"),))
            # Store a verification block to check password later
            verify_block = self.cipher.encrypt(b"VERIFY_KEY_OK")
            cursor.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('verify', ?)", (verify_block,))
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            logger.error(f"Failed to initialize vault: {e}")
            self.clear_memory()
            return False

    def unlock(self, master_password):
        """Verifies master password and prepares for decryption."""
        self.clear_memory()
        try:
            if not os.path.exists(self.db_path):
                return False
                
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM metadata WHERE key = 'salt'")
            salt_row = cursor.fetchone()
            if not salt_row:
                conn.close()
                return False
            
            salt = salt_row[0]
            cursor.execute("SELECT value FROM metadata WHERE key = 'verify'")
            verify_row = cursor.fetchone()
            cursor.execute("SELECT value FROM metadata WHERE key = 'kdf_iterations'")
            iterations_row = cursor.fetchone()
            conn.close()
            
            if not verify_row:
                return False
            iterations = self._stored_iterations(iterations_row)
            if iterations is None:
                logger.error("Vault key-derivation metadata is invalid; unlock refused")
                return False
            
            self.key = self._derive_key(master_password, salt, iterations)
            self.cipher = Fernet(self.key)
            
            # This will raise InvalidToken if password is wrong
            if self.cipher.decrypt(verify_row[0]) != b"VERIFY_KEY_OK":
                raise InvalidToken
            
            # If we reached here, password is correct. Load all entries.
            if not self._load_all():
                raise InvalidToken
            return True
        except (InvalidToken, Exception) as e:
            if not isinstance(e, InvalidToken):
                logger.error(f"Error unlocking vault: {e}")
            self.clear_memory()
            return False

    def _load_all(self):
        """Loads and decrypts all passwords from the database."""
        try:
            from src.core.authenticator import validate_entry
            with self._state_lock:
                if self.cipher is None:
                    return False
                with closing(sqlite3.connect(self.db_path)) as connection:
                    rows = connection.execute("SELECT site, encrypted_password, encrypted_username FROM passwords").fetchall()
                    authenticators = connection.execute("SELECT id, encrypted_entry FROM authenticators").fetchall()
                loaded = {}
                usernames = {}
                for site, enc_pw, enc_user in rows:
                    loaded[site] = self.cipher.decrypt(enc_pw).decode()
                    usernames[site] = self.cipher.decrypt(enc_user).decode() if enc_user is not None else ""
                auth = {identity: validate_entry(json.loads(self.cipher.decrypt(encrypted))) for identity, encrypted in authenticators}
                self.passwords, self.usernames, self.authenticators = loaded, usernames, auth
            return True
        except Exception:
            logger.error("Failed to decrypt or validate all vault entries")
            return False

    def save_password(self, site, password, username=None):
        """Encrypts and saves a single password entry."""
        if not self.cipher: return False
        username = self.usernames.get(site, "") if username is None else username
        if not self.is_safe_input(site) or not self.is_safe_input(password) or not self.is_safe_input(username):
            return False
            
        try:
            enc_pw = self.cipher.encrypt(password.encode())
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            enc_user = self.cipher.encrypt(username.encode())
            cursor.execute("INSERT OR REPLACE INTO passwords (site, encrypted_password, encrypted_username) VALUES (?, ?, ?)", (site, enc_pw, enc_user))
            conn.commit()
            conn.close()
            self.passwords[site] = password
            self.usernames[site] = username
            return True
        except Exception as e:
            logger.error(f"Failed to save password: {e}")
            return False

    def delete_password(self, site):
        """Deletes a password entry."""
        if self.cipher is None:
            return False
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM passwords WHERE site = ?", (site,))
            conn.commit()
            conn.close()
            if site in self.passwords:
                del self.passwords[site]
            self.usernames.pop(site, None)
            return True
        except Exception as e:
            logger.error(f"Failed to delete password: {e}")
            return False

    @staticmethod
    def _stored_iterations(row):
        """Work factor recorded for this vault; legacy vaults have none."""
        if row is None:
            return LEGACY_KDF_ITERATIONS
        try:
            value = int(bytes(row[0]).decode("ascii"))
        except (TypeError, ValueError, UnicodeDecodeError):
            return None
        low, high = KDF_ITERATION_BOUNDS
        return value if low <= value <= high else None

    def kdf_parameters(self):
        """Public description of the local vault's key derivation, for the security review."""
        iterations = LEGACY_KDF_ITERATIONS
        try:
            with closing(sqlite3.connect(self.db_path)) as connection:
                iterations = self._stored_iterations(connection.execute(
                    "SELECT value FROM metadata WHERE key='kdf_iterations'").fetchone())
        except sqlite3.Error:
            pass
        return {"algorithm": "PBKDF2-HMAC-SHA256", "iterations": iterations, "salt_bytes": 16,
                "cipher": "Fernet (AES-128-CBC + HMAC-SHA256)", "current_recommendation": KDF_ITERATIONS,
                "legacy": iterations is not None and iterations < KDF_ITERATIONS}

    def _derive_key(self, password, salt, iterations=LEGACY_KDF_ITERATIONS):
        """Derives a 32-byte key using PBKDF2."""
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=iterations,
            backend=default_backend()
        )
        return base64.urlsafe_b64encode(kdf.derive(password.encode()))

    def is_safe_input(self, user_input):
        if not isinstance(user_input, str) or len(user_input) > 4096:
            return False
        return all(ord(c) >= 32 for c in user_input)

    def get_all_sites(self):
        return sorted(self.passwords) if self.cipher is not None else []

    def save_authenticator(self, entry, entry_id=None):
        from src.core.authenticator import AuthenticatorError, validate_entry
        entry = validate_entry(entry)
        with self._state_lock:
            if self.cipher is None:
                raise AuthenticatorError("Unlock the vault first.")
            if entry_id is not None and entry_id not in self.authenticators:
                raise AuthenticatorError("Authenticator entry was not found.")
            identity = entry_id or uuid.uuid4().hex
            encrypted = self.cipher.encrypt(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute("INSERT OR REPLACE INTO authenticators (id, encrypted_entry) VALUES (?, ?)", (identity, encrypted))
            self.authenticators[identity] = entry
        logger.info("Encrypted authenticator entry saved")
        return identity

    def delete_authenticator(self, entry_id):
        from src.core.authenticator import AuthenticatorError
        with self._state_lock:
            if self.cipher is None:
                raise AuthenticatorError("Unlock the vault first.")
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute("DELETE FROM authenticators WHERE id=?", (entry_id,))
            self.authenticators.pop(entry_id, None)
        logger.info("Authenticator entry deleted")

    def authenticator_code(self, entry_id, at_time=None):
        from src.core.authenticator import AuthenticatorError, current_code
        with self._state_lock:
            if self.cipher is None:
                raise AuthenticatorError("Unlock the vault first.")
            if entry_id not in self.authenticators:
                raise AuthenticatorError("Authenticator entry was not found.")
            return current_code(self.authenticators[entry_id], at_time)

    @staticmethod
    def generate_recovery_key():
        from src.core.portable_vault import generate_recovery_key
        result = generate_recovery_key()
        logger.info("Vault recovery key generated; key was not persisted")
        return result

    def export_backup(self, destination, recovery_key):
        from src.core.portable_vault import encrypt_backup, VaultRecoveryError
        if self.cipher is None:
            raise VaultRecoveryError("Unlock the vault before exporting.")
        if not self._load_all():
            raise VaultRecoveryError("Vault entries could not all be decrypted. Export cancelled.")
        path = Path(destination).resolve()
        if path in {Path(str(self.db_path) + suffix).resolve() for suffix in ("", "-wal", "-shm", "-journal")}:
            raise VaultRecoveryError("Choose a backup file separate from the local vault database.")
        encrypted = encrypt_backup(self.passwords, recovery_key, usernames=self.usernames, authenticators=self.authenticators)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".vault-", delete=False) as output:
                temporary = Path(output.name)
                output.write(encrypted)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            logger.info("Encrypted portable vault backup exported")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def recover_backup(self, source, recovery_key, new_master_password, *, replace=False):
        from src.core.portable_vault import decrypt_backup, MAX_BACKUP_BYTES, VaultRecoveryError
        logger.info("Portable vault recovery attempted")
        try:
            epoch = self._lock_epoch
            with closing(sqlite3.connect(self.db_path)) as current:
                revision = self._revision(current)
            if any(revision) and not any(key == "salt" for key, _ in revision[0]):
                raise VaultRecoveryError("Unrecognised local vault data was preserved. Save a separate copy of the local database before creating a new vault.")
            if not isinstance(new_master_password, str) or len(new_master_password) < 12:
                raise VaultRecoveryError("Use a new local master password with at least 12 characters.")
            with open(source, "rb") as backup:
                contents = decrypt_backup(backup.read(MAX_BACKUP_BYTES + 1), recovery_key, include_contents=True)
                entries, usernames, authenticators = contents["passwords"], contents["usernames"], contents["authenticators"]
            # Authenticate and validate every entry before opening a write transaction.
            if self.exists() and (not replace or self.cipher is None):
                raise VaultRecoveryError("Unlock your existing vault and explicitly approve replacement first.")
            salt = secrets.token_bytes(16)
            new_key = self._derive_key(new_master_password, salt, KDF_ITERATIONS)
            cipher = Fernet(new_key)
            encrypted = [(site, cipher.encrypt(password.encode("utf-8")), cipher.encrypt(usernames[site].encode("utf-8")))
                         for site, password in entries.items()]
            encrypted_auth = [(identity, cipher.encrypt(json.dumps(entry, ensure_ascii=False).encode("utf-8")))
                              for identity, entry in authenticators.items()]
            with self._state_lock:
                if epoch != self._lock_epoch:
                    raise VaultRecoveryError("The vault was locked during recovery. Import cancelled; original data retained.")
                with closing(sqlite3.connect(self.db_path)) as connection, connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if self._revision(connection) != revision:
                        raise VaultRecoveryError("The local vault changed during recovery. Review it and try again.")
                    exists = connection.execute("SELECT 1 FROM metadata WHERE key='salt'").fetchone()
                    if exists and (not replace or self.cipher is None):
                        raise VaultRecoveryError("An existing vault requires explicit replacement approval.")
                    if exists:
                        verify = connection.execute("SELECT value FROM metadata WHERE key='verify'").fetchone()
                        if verify is None or self.cipher.decrypt(verify[0]) != b"VERIFY_KEY_OK":
                            raise VaultRecoveryError("The local vault no longer matches the unlocked vault. Unlock it again.")
                    connection.execute("DELETE FROM passwords")
                    connection.execute("DELETE FROM authenticators")
                    connection.execute("DELETE FROM metadata")
                    connection.executemany("INSERT INTO passwords (site, encrypted_password, encrypted_username) VALUES (?, ?, ?)", encrypted)
                    connection.executemany("INSERT INTO authenticators (id, encrypted_entry) VALUES (?, ?)", encrypted_auth)
                    connection.executemany("INSERT INTO metadata VALUES (?, ?)",
                                           [("salt", salt), ("verify", cipher.encrypt(b"VERIFY_KEY_OK")),
                                            ("kdf_iterations", str(KDF_ITERATIONS).encode("ascii"))])
                    rows = connection.execute("SELECT site, encrypted_password, encrypted_username FROM passwords").fetchall()
                    auth_rows = connection.execute("SELECT id, encrypted_entry FROM authenticators").fetchall()
                    if ({site: cipher.decrypt(value).decode("utf-8") for site, value, _ in rows} != entries or
                            {site: cipher.decrypt(value).decode("utf-8") for site, _, value in rows} != usernames or
                            {identity: json.loads(cipher.decrypt(value)) for identity, value in auth_rows} != authenticators):
                        raise VaultRecoveryError("Imported entry verification failed; original vault retained.")
                self.clear_memory()
                self.key, self.cipher, self.passwords = new_key, cipher, entries
                self.usernames, self.authenticators = usernames, authenticators
            logger.info("Portable vault recovery completed and entries verified")
            return len(entries)
        except Exception:
            # Never log exception values: malformed input may contain secret data.
            logger.warning("Portable vault recovery failed; destination transaction was not committed")
            raise

    def clear_memory(self):
        """Best effort to clear sensitive data from memory."""
        with self._state_lock:
            self._lock_epoch += 1
            for values in (self.passwords, self.usernames):
                for identity in list(values):
                    values[identity] = ""
                values.clear()
            for entry in self.authenticators.values():
                entry.clear()
            self.authenticators.clear()
            self.key = None
            self.cipher = None

    @staticmethod
    def _revision(connection):
        return (connection.execute("SELECT key, value FROM metadata ORDER BY key").fetchall(),
                connection.execute("SELECT site, encrypted_password, encrypted_username FROM passwords ORDER BY site").fetchall(),
                connection.execute("SELECT id, encrypted_entry FROM authenticators ORDER BY id").fetchall())

    def migrate_from_json(self, json_path, salt_path, master_password):
        """Attempts to migrate data from old JSON/salt files."""
        if not os.path.exists(json_path) or not os.path.exists(salt_path):
            return False
            
        try:
            # 1. Ensure the current SQLite vault is ready to accept passwords
            if not self.cipher:
                if not self.exists():
                    if not self.initialize_vault(master_password):
                        return False
                else:
                    if not self.unlock(master_password):
                        return False

            # 2. Open and decrypt the old legacy vault
            with open(salt_path, "rb") as f:
                old_salt = f.read()
            
            # Derive the OLD key using the same logic
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=old_salt,
                iterations=390000,
                backend=default_backend()
            )
            old_key = base64.urlsafe_b64encode(kdf.derive(master_password.encode()))
            old_cipher = Fernet(old_key)
            
            with open(json_path, "r") as f:
                data = json.load(f)
            
            # Verify the old password works for the JSON vault if it has __verify__
            if "__verify__" in data:
                try:
                    old_cipher.decrypt(data["__verify__"].encode())
                except InvalidToken:
                    logger.error("Migration failed: Master password incorrect for legacy vault.")
                    return False
            
            # 3. Migrate entries to the current SQLite vault
            count = 0
            for site, enc_pw_str in data.items():
                if site in ("__verify__", "__version__"): continue
                try:
                    raw_pw = old_cipher.decrypt(enc_pw_str.encode()).decode()
                    if self.save_password(site, raw_pw):
                        count += 1
                except Exception:
                    continue
            
            logger.info(f"Successfully migrated {count} passwords from old JSON vault.")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False
