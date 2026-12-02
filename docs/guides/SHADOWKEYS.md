# ShadowKeys Guide

ShadowKeys is the local password vault and authenticator in **Passwords → Password Vault**.

## Daily use

* **Copying passwords:** the clipboard is cleared after 30 seconds, but only if it still holds the password.
  If you copied something else in the meantime, it is left alone. Ghosty Tools keeps only a keyed fingerprint
  of the copied value, never the value itself.
* **Auto-lock:** the vault locks automatically after **5 minutes** without keyboard or mouse input. It also locks when
  you choose **Lock Vault** or quit, and the window hides sensitive fields when locked.

## Portable vault recovery (new PC or fresh install)

See the [detailed recovery guide](../VAULT_RECOVERY.md). In short:

1. Unlock the vault → **Generate Recovery Key**. Copy it and save it somewhere safe. It is shown once and never stored.
2. **Export Encrypted Backup** with that key.
3. On the new installation: **Import / Recover Existing Vault**. Choose the backup, enter the key and pick a new master
   password.

The key's format is checked before decryption. Decryption is authenticated (AES-256-GCM), so a wrong key or a
damaged backup fails without changing your current vault.

> **Warning:** Ghosty Tools has no master key and no recovery server. If you lose both your vault master password and
> your recovery material (the recovery key or the encrypted backup), your passwords are permanently lost.

Vault contents and recovery keys are never sent to any server.

## Security review

| Area | Implementation |
|---|---|
| Local vault encryption | Fernet (AES-128-CBC with HMAC-SHA256) from the `cryptography` library |
| Local key derivation | PBKDF2-HMAC-SHA256, 16-byte random salt. New and recovered vaults use **600,000 iterations** (recorded in the vault). |
| Portable backups | AES-256-GCM with authenticated header, Argon2id (64 MiB, 3 iterations, 4 lanes), new 128-bit salt and 96-bit nonce per export |
| Recovery keys | 256 random bits from `secrets`, never stored |
| Randomness | `secrets` / OS CSPRNG only |
| Integrity | Verification block on unlock; AEAD tag on backups; out-of-range KDF metadata is refused |
| Memory | Decrypted entries are cleared on lock. This is best effort, because Python cannot guarantee physical memory erasure. |

No custom cryptographic algorithms are used.

### Key derivation and older vaults

Vaults created before this change have no stored work factor and keep using the original 390,000 iterations, so they
continue to unlock. Recovering a vault from a portable backup re-encrypts it with the current 600,000-iteration
factor. An automatic in-place upgrade for existing vaults is not included yet (see Known limitations).

### Known limitations

* Existing vaults keep their original PBKDF2 factor until they are rebuilt with the export and recovery process.
* The auto-lock timeout is fixed at 5 minutes and cannot be changed in Settings yet.
