"""Fixed service/cache pairs; service state and files share one recovery record."""

from contextlib import contextmanager
import os
from pathlib import Path

from .files import FileRemovalHandler
from .models import Capability, ConflictError, Handler, RecoveryError, Risk, require_transaction


class ServiceCacheCleanupHandler(Handler):
    resource_group = "filesystem.removal"
    risk = Risk.HIGH
    capability = Capability.PARTIAL
    PAIRS = {"windows_update": ("wuauserv", "SoftwareDistribution/Download"),
             "print_spooler": ("Spooler", "System32/spool/PRINTERS")}
    DELETE = {"removed": True, "method": "delete", "passes": 1}

    def __init__(self, backend, store):
        self.backend = backend
        self.files = FileRemovalHandler(store)

    def _pair(self, target):
        if set(target) != {"id"} or target["id"] not in self.PAIRS:
            raise RecoveryError("Unsupported service/cache pair")
        service, relative = self.PAIRS[target["id"]]
        windows = Path(os.environ.get("WINDIR", "C:/Windows"))
        return service, {"path": str((windows / relative).absolute()), "kind": "cache"}

    def validate(self, target, desired):
        _, files = self._pair(target)
        if desired != {"removed": True}:
            raise RecoveryError("Unsupported service cache cleanup")
        self.files.validate(files, self.DELETE)

    def resource_identity(self, target):
        return self.files.resource_identity(self._pair(target)[1])

    def related_resources(self, target):
        return [("service.config.v1", {"name": self._pair(target)[0].casefold()})]

    def capture(self, target):
        service, files = self._pair(target)
        return {"service": self.backend.service_read(service), "cache": self.files.capture(files)}

    def compare_state(self, state):
        return {"service": state["service"], "cache": self.files.compare_state(state["cache"])}

    def preview_state(self, state):
        return {"service": state["service"], "cache": self.files.preview_state(state["cache"]),
                "recovery_notice": "The original service configuration is preserved. Interrupted downloads or print jobs "
                                   "may need to be submitted again; restoring cached files cannot restore a live session."}

    def journal_state(self, state):
        return {"service": state["service"], "cache": self.files.journal_state(state["cache"])}

    def apply(self, target, desired):
        raise RecoveryError("Cache cleanup requires the immutable approved file manifest")

    def _restore_running(self, service, original):
        current = self.backend.service_read(service)
        if {key: value for key, value in current.items() if key != "running"} != {
                key: value for key, value in original.items() if key != "running"}:
            raise ConflictError("Service configuration changed externally; automatic service restoration was stopped")
        if current["running"] != original["running"]:
            self.backend.service_write(service, {"running": original["running"]})
        if self.backend.service_read(service) != original:
            raise RecoveryError("The original service state could not be verified")

    @contextmanager
    def _stopped(self, service, original):
        current = self.backend.service_read(service)
        if {**current, "running": original["running"]} != original:
            raise ConflictError("Service configuration changed externally")
        try:
            if current["running"]:
                # Stop-Service has no Force flag: dependents are not silently stopped.
                self.backend.service_write(service, {"running": False})
            if self.backend.service_read(service)["running"]:
                raise RecoveryError("The service is still running; cache removal was not started")
            yield
        finally:
            self._restore_running(service, original)

    def apply_prepared(self, target, desired, original):
        require_transaction()
        if not original["cache"]["files"]:
            return
        service, files = self._pair(target)
        with self._stopped(service, original["service"]):
            self.files.apply_prepared(files, self.DELETE, original["cache"])

    def restore(self, target, original):
        require_transaction()
        service, files = self._pair(target)
        with self._stopped(service, original["service"]):
            self.files.restore(files, original["cache"])

    def verify_prepared(self, current, desired, original):
        return current["cache"]["removed"] is True and current["service"] == original["service"]

    def owns_partial(self, current, original, proposed):
        return ({**current["service"], "running": original["service"]["running"]} == original["service"] and
                self.files.owns_partial(current["cache"], original["cache"], self.DELETE))
