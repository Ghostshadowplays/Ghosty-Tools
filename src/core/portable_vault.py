"""Versioned, installation-independent encrypted password backups.

Recovery keys are supplied by the user for every export/import and are never
persisted. Only the authenticated ciphertext and public KDF metadata leave RAM.
"""

import base64
import binascii
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class VaultRecoveryError(ValueError):
    pass


MAX_BACKUP_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 10000
KDF = {"name": "Argon2id", "memory_kib": 65536, "iterations": 3, "lanes": 4}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def generate_recovery_key():
    token = base64.b32encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    return "GT1-" + "-".join(token[i:i + 4] for i in range(0, len(token), 4))


def key_bytes(value):
    if not isinstance(value, str) or len(value) > 160:
        raise VaultRecoveryError("Invalid recovery key format.")
    token = "".join(value.split()).upper()
    if not token.startswith("GT1-"):
        raise VaultRecoveryError("Invalid recovery key format.")
    token = token[4:].replace("-", "")
    try:
        if len(token) != 52:
            raise ValueError
        raw = base64.b32decode(token + "====")
        if base64.b32encode(raw).decode("ascii").rstrip("=") != token:
            raise ValueError
        return raw
    except (ValueError, binascii.Error):
        raise VaultRecoveryError("Invalid recovery key format.") from None


def derive_key(recovery_key, salt):
    # Lazy import lets legacy vaults remain usable on older installations.
    try:
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    except ImportError:
        raise VaultRecoveryError("Portable recovery requires the current cryptography dependency. Update Ghosty Tools.") from None
    return Argon2id(salt=salt, length=32, iterations=KDF["iterations"],
                    lanes=KDF["lanes"], memory_cost=KDF["memory_kib"]).derive(key_bytes(recovery_key))


def validate_entries(entries):
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise VaultRecoveryError("Unsupported vault entry collection.")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"site", "password"}:
            raise VaultRecoveryError("Invalid vault entry.")
        site, password = entry["site"], entry["password"]
        if (not isinstance(site, str) or not site or len(site) > 4096 or
                not isinstance(password, str) or len(password) > 4096 or site in result):
            raise VaultRecoveryError("Invalid or duplicate vault entry.")
        # Reject unpaired Unicode surrogates before touching the destination.
        site.encode("utf-8")
        password.encode("utf-8")
        result[site] = password
    return result


def encrypt_backup(passwords, recovery_key):
    entries = [{"site": site, "password": password} for site, password in passwords.items()]
    validate_entries(entries)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = {"format": "GhostyTools.PortableVault", "version": 1, "cipher": "AES-256-GCM",
              "kdf": dict(KDF), "salt": base64.b64encode(salt).decode("ascii"),
              "nonce": base64.b64encode(nonce).decode("ascii")}
    payload = canonical({"version": 1, "entries": entries})
    ciphertext = AESGCM(derive_key(recovery_key, salt)).encrypt(nonce, payload, canonical(header))
    result = canonical({"header": header, "ciphertext": base64.b64encode(ciphertext).decode("ascii")})
    if len(result) > MAX_BACKUP_BYTES:
        raise VaultRecoveryError("Vault exceeds the supported backup size.")
    return result


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise VaultRecoveryError("Duplicate backup property.")
        obj[key] = value
    return obj


def decrypt_backup(raw, recovery_key):
    try:
        if not isinstance(raw, bytes) or len(raw) > MAX_BACKUP_BYTES:
            raise VaultRecoveryError("Unsupported backup size.")
        envelope = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(envelope, dict) or set(envelope) != {"header", "ciphertext"}:
            raise VaultRecoveryError("Invalid encrypted backup.")
        header = envelope["header"]
        if (not isinstance(header, dict) or set(header) != {"format", "version", "cipher", "kdf", "salt", "nonce"}
                or header["format"] != "GhostyTools.PortableVault" or type(header["version"]) is not int
                or header["version"] != 1 or header["cipher"] != "AES-256-GCM"
                or header["kdf"] != KDF or canonical(header["kdf"]) != canonical(KDF)):
            raise VaultRecoveryError("Unsupported encryption metadata. No changes were made.")
        salt = base64.b64decode(header["salt"], validate=True)
        nonce = base64.b64decode(header["nonce"], validate=True)
        ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
        if len(salt) != 16 or len(nonce) != 12 or len(ciphertext) < 16:
            raise VaultRecoveryError("Invalid encryption metadata.")
        plaintext = AESGCM(derive_key(recovery_key, salt)).decrypt(nonce, ciphertext, canonical(header))
        payload = json.loads(plaintext, object_pairs_hook=_unique_object)
        if (not isinstance(payload, dict) or set(payload) != {"version", "entries"}
                or type(payload["version"]) is not int or payload["version"] != 1):
            raise VaultRecoveryError("Unsupported vault data.")
        return validate_entries(payload["entries"])
    except VaultRecoveryError:
        raise
    except InvalidTag:
        raise VaultRecoveryError("Incorrect recovery key or damaged backup. Your current vault was not changed.") from None
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise VaultRecoveryError("Invalid or damaged backup. Your current vault was not changed.") from None
