"""ShadowKeys session protection: inactivity auto-lock and safe clipboard clearing."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtWidgets import QApplication

logger = logging.getLogger(__name__)

AUTO_LOCK_MINUTES = 5
ACTIVITY_EVENTS = {QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel}


class ClipboardGuard:
    """Remembers *that* a secret was copied without keeping the secret itself.

    A scrypt fingerprint salted with a random per-session key lets Ghosty Tools clear the
    clipboard only while it still holds the copied secret, so text the user
    copied afterwards is never wiped.  The digest key never leaves memory.
    """

    def __init__(self):
        self._key = secrets.token_bytes(32)
        self._digest: bytes | None = None

    def _mac(self, text: str) -> bytes:
        # A memory-hard KDF (scrypt) rather than a fast hash: even the in-memory
        # fingerprint of a copied password must resist brute force.
        return hashlib.scrypt(text.encode("utf-8", "surrogatepass"), salt=self._key, n=2 ** 14, r=8, p=1,
                              maxmem=64 * 1024 * 1024, dklen=32)

    def remember(self, text: str) -> None:
        self._digest = self._mac(text) if text else None

    def forget(self) -> None:
        self._digest = None

    @property
    def armed(self) -> bool:
        return self._digest is not None

    def still_ours(self, current) -> bool:
        """True when the clipboard still holds the copied secret (or cannot be read)."""
        if self._digest is None:
            return False
        if current is None:
            return True  # Unreadable clipboard: clearing is the safe choice.
        return hmac.compare_digest(self._mac(str(current)), self._digest)


class VaultAutoLock(QObject):
    """Locks the vault after a period without keyboard or mouse input."""

    def __init__(self, window, minutes: int = AUTO_LOCK_MINUTES):
        super().__init__(window)
        self.window = window
        self.minutes = minutes
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._expired)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _unlocked(self) -> bool:
        manager = getattr(self.window, "password_manager", None)
        return manager is not None and manager.cipher is not None

    def set_minutes(self, minutes: int) -> None:
        self.minutes = max(0, int(minutes))
        self.touch()

    def touch(self) -> None:
        if self.minutes and self._unlocked():
            self.timer.start(self.minutes * 60 * 1000)
        else:
            self.timer.stop()

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event is not None and event.type() in ACTIVITY_EVENTS and self._unlocked():
            # Restart only when needed: avoids timer churn on every event.
            if not self.timer.isActive() or self.timer.remainingTime() < self.minutes * 60 * 1000 - 1000:
                self.timer.start(self.minutes * 60 * 1000)
        return False

    def _expired(self) -> None:
        if not self._unlocked():
            return
        try:
            self.window.lock_vault()
            self.window.log_signal.emit(f"Vault locked automatically after {self.minutes} minutes of inactivity.", "info")
        except Exception:
            logger.exception("Automatic vault lock failed")
