"""Versioned, installation-independent encrypted password backups.

Recovery keys are supplied by the user for every export/import and are never
persisted. Only the authenticated ciphertext and public KDF metadata leave RAM.
"""

import base64
import binascii
import json
import secrets
import uuid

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
    return Argon2id(salt=salt, length=32, iterations=int(KDF["iterations"]),
                    lanes=int(KDF["lanes"]), memory_cost=int(KDF["memory_kib"])).derive(key_bytes(recovery_key))


def validate_entries(entries, *, with_usernames=False):
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise VaultRecoveryError("Unsupported vault entry collection.")
    result = {}
    usernames = {}
    for entry in entries:
        fields = {"site", "password", "username"} if with_usernames else {"site", "password"}
        if not isinstance(entry, dict) or set(entry) != fields:
            raise VaultRecoveryError("Invalid vault entry.")
        site, password = entry["site"], entry["password"]
        if (not isinstance(site, str) or not site or len(site) > 4096 or
                not isinstance(password, str) or len(password) > 4096 or site in result):
            raise VaultRecoveryError("Invalid or duplicate vault entry.")
        # Reject unpaired Unicode surrogates before touching the destination.
        site.encode("utf-8")
        password.encode("utf-8")
        result[site] = password
        username = entry.get("username", "")
        if not isinstance(username, str) or len(username) > 4096:
            raise VaultRecoveryError("Invalid vault username.")
        username.encode("utf-8")
        usernames[site] = username
    return {"passwords": result, "usernames": usernames} if with_usernames else result


def validate_authenticators(entries):
    from src.core.authenticator import AuthenticatorError, validate_entry
    if not isinstance(entries, dict) or len(entries) > MAX_ENTRIES:
        raise VaultRecoveryError("Invalid authenticator collection.")
    result = {}
    try:
        for identity, entry in entries.items():
            if not isinstance(identity, str) or len(identity) != 32 or uuid.UUID(identity).hex != identity:
                raise VaultRecoveryError("Invalid authenticator identifier.")
            result[identity] = validate_entry(entry)
    except (ValueError, TypeError, AuthenticatorError):
        raise VaultRecoveryError("Invalid authenticator entry in backup.") from None
    return result


def encrypt_backup(passwords, recovery_key, *, usernames=None, authenticators=None):
    version = 2 if usernames is not None or authenticators is not None else 1
    entries = [{"site": site, "password": password,
                **({"username": (usernames or {}).get(site, "")} if version == 2 else {})} for site, password in passwords.items()]
    validate_entries(entries, with_usernames=version == 2)
    auth = validate_authenticators(authenticators or {}) if version == 2 else {}
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = {"format": "GhostyTools.PortableVault", "version": version, "cipher": "AES-256-GCM",
              "kdf": dict(KDF), "salt": base64.b64encode(salt).decode("ascii"),
              "nonce": base64.b64encode(nonce).decode("ascii")}
    payload = canonical({"version": version, "entries": entries, **({"authenticators": auth} if version == 2 else {})})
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


def decrypt_backup(raw, recovery_key, *, include_contents=False):
    try:
        if not isinstance(raw, bytes) or len(raw) > MAX_BACKUP_BYTES:
            raise VaultRecoveryError("Unsupported backup size.")
        envelope = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(envelope, dict) or set(envelope) != {"header", "ciphertext"}:
            raise VaultRecoveryError("Invalid encrypted backup.")
        header = envelope["header"]
        if (not isinstance(header, dict) or set(header) != {"format", "version", "cipher", "kdf", "salt", "nonce"}
                or header["format"] != "GhostyTools.PortableVault" or type(header["version"]) is not int
                or header["version"] not in {1, 2} or header["cipher"] != "AES-256-GCM"
                or header["kdf"] != KDF or canonical(header["kdf"]) != canonical(KDF)):
            raise VaultRecoveryError("Unsupported encryption metadata. No changes were made.")
        salt = base64.b64decode(header["salt"], validate=True)
        nonce = base64.b64decode(header["nonce"], validate=True)
        ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
        if len(salt) != 16 or len(nonce) != 12 or len(ciphertext) < 16:
            raise VaultRecoveryError("Invalid encryption metadata.")
        plaintext = AESGCM(derive_key(recovery_key, salt)).decrypt(nonce, ciphertext, canonical(header))
        payload = json.loads(plaintext, object_pairs_hook=_unique_object)
        version = header["version"]
        fields = {"version", "entries", "authenticators"} if version == 2 else {"version", "entries"}
        if (not isinstance(payload, dict) or set(payload) != fields
                or type(payload["version"]) is not int or payload["version"] != version):
            raise VaultRecoveryError("Unsupported vault data.")
        if version == 2:
            contents = validate_entries(payload["entries"], with_usernames=True)
            contents["authenticators"] = validate_authenticators(payload["authenticators"])
        else:
            passwords = validate_entries(payload["entries"])
            contents = {"passwords": passwords, "usernames": {site: "" for site in passwords}, "authenticators": {}}
        return contents if include_contents else contents["passwords"]
    except VaultRecoveryError:
        raise
    except InvalidTag:
        raise VaultRecoveryError("Incorrect recovery key or damaged backup. Your current vault was not changed.") from None
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise VaultRecoveryError("Invalid or damaged backup. Your current vault was not changed.") from None
