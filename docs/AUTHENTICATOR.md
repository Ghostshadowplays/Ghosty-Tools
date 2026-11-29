# Authenticator

Open **Passwords → Authenticator** and unlock using the existing Password Vault master password. A new vault uses the same master-password setup as Password Vault; no separate account, password or service registration is needed for this module.

Choose **Add Manual Entry** for a service's Base32 secret, or **Import QR Image** to select a local QR image from its TOTP setup screen. Review the service, account/email and optional notes before saving. Existing entries can be edited, deleted or searched by service, account or notes.

Codes use the standard RFC 6238 TOTP implementation from PyOTP: six digits, a 30-second interval, and SHA1, SHA256 or SHA512 according to the provisioning settings. The countdown and codes follow the device clock, with no network time lookup. **Copy Code** copies the current code and schedules clipboard clearing when that code expires.

Standard `otpauth://totp` provisioning works with services that also support Microsoft Authenticator, Google Authenticator, Authy, 2FAS and other standard TOTP apps. HOTP, push approval, proprietary migration/export QR codes, eight-digit codes and non-30-second configurations are rejected rather than generating incorrect codes. QR decoding uses ZXing locally; it does not open URLs or upload the image.

All authenticator fields—including service, account/email, secret, notes and algorithm settings—are encrypted in the existing local vault database. Only a random entry identifier is stored outside the encrypted entry. The master password unlocks both passwords and authenticators. No codes or entry contents are written to application logs.

**Lock Vault** or **Ctrl+Shift+L** clears passwords, usernames, authenticator entry caches, displayed codes, editor fields and the sensitive clipboard contents. Hiding Ghosty Tools, including sending it to the tray, also locks the shared vault. The module checks lock state before showing or copying codes. Python object clearing is best effort; it is not a guarantee of physical memory erasure.

Encrypted portable vault backups include authenticator entries and usernames. Keep both the encrypted backup and its separate recovery key, and retain the service's own recovery codes. See [Portable Vault Recovery](VAULT_RECOVERY.md). Existing local password-only vaults migrate automatically without changing the master password or deleting saved passwords.

Source installations need the updated requirements, including `pyotp` and `zxing-cpp`. Packaged applications need a new build to include the new module and dependencies.
