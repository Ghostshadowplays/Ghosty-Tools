"""Service state is simulated; file operations use disposable fixture caches."""

from copy import deepcopy
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from src.core.recovery.cache_cleanup import ServiceCacheCleanupHandler
from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.files import FileRemovalHandler
from src.core.recovery.models import Capability, Operation, RecoveryError
from src.core.recovery.store import RecoveryStore
from src.core.recovery.windows import ServiceHandler


class ServiceFixture:
    def __init__(self):
        self.state = {"name": "wuauserv", "startup": "Manual", "delayed": False, "running": True}
        self.calls = []
        self.fail_start = False

    def service_read(self, name):
        return deepcopy(self.state)

    def service_write(self, name, desired):
        self.calls.append(desired.copy())
        if self.fail_start and desired.get("running"):
            raise RecoveryError("Fixture start failure")
        self.state.update(desired)


class ServiceCacheCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "windows/SoftwareDistribution/Download"
        self.cache.mkdir(parents=True)
        self.file = self.cache / "fixture"
        self.file.write_bytes(b"download fixture")
        environment = patch.dict(os.environ, {"WINDIR": str(self.root / "windows")})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = RecoveryStore(self.root / "recovery", key=b"f" * 32, identity="fixture", secure=False)
        self.backend = ServiceFixture()
        self.handler = ServiceCacheCleanupHandler(self.backend, self.store)
        self.handler.files.allowed_cache_roots = [self.cache]
        self.engine = SecurityRecoveryEngine(self.store, {"cache.service.v1": self.handler,
            "service.config.v1": ServiceHandler(self.backend), "file.remove.v1": self.handler.files},
            is_admin=lambda: True, approve=lambda _: True)
        self.operation = Operation("cache.service.v1", {"id": "windows_update"}, {"removed": True})

    def test_running_service_is_restored_and_cleanup_limits_are_visible(self):
        before = self.backend.state.copy()
        result = self.engine.run("Fixture cleanup", [self.operation])
        self.assertTrue(result.success, result.message)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.backend.calls, [{"running": False}, {"running": True}])
        self.assertEqual(self.backend.state, before)
        snapshot = self.engine.details(result.transaction_id)["snapshot"]
        self.assertEqual(snapshot["operations"][0]["capability"], Capability.PARTIAL.value)
        rollback = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertEqual(rollback.status, "Partial Recovery")  # Live downloads cannot be resumed by restoring files.
        self.assertEqual(self.file.read_bytes(), b"download fixture")
        self.assertEqual(self.backend.state, before)

    def test_originally_stopped_service_is_never_started(self):
        self.backend.state["running"] = False
        result = self.engine.run("Fixture cleanup", [self.operation])
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.backend.calls, [])
        self.assertFalse(self.backend.state["running"])

    def test_empty_cache_does_not_interrupt_the_service(self):
        self.file.unlink()
        result = self.engine.run("Empty fixture cache", [self.operation])
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.backend.calls, [])

    def test_failed_file_removal_still_restores_service_and_is_not_reported_successful(self):
        with patch.object(FileRemovalHandler, "apply_prepared", side_effect=RecoveryError("Fixture file lock")):
            result = self.engine.run("Fixture cleanup", [self.operation])
        self.assertFalse(result.success)
        self.assertTrue(self.backend.state["running"])
        self.assertTrue(self.file.exists())
        self.assertIn("Fixture file lock", result.message)

    def test_failed_service_restart_preserves_unresolved_recovery_record(self):
        self.backend.fail_start = True
        result = self.engine.run("Fixture cleanup", [self.operation])
        self.assertFalse(result.success)
        self.assertEqual(result.status, "Partial Recovery")
        self.assertTrue(self.file.exists())  # Automatic recovery restored the content.
        self.assertTrue(self.engine.interrupted())

    def test_service_and_cache_resources_are_locked_together(self):
        self.engine.prepare("Fixture cleanup", [self.operation])
        for operation in (Operation("service.config.v1", {"name": "WUAUSERV"}, {"running": True}),
                          Operation("file.remove.v1", {"path": str(self.cache), "kind": "cache"}, self.handler.DELETE)):
            with self.assertRaises(RecoveryError):
                self.engine.prepare("Overlapping modification", [operation])

    def test_arbitrary_service_or_directory_cannot_be_supplied(self):
        for target in ({"id": "RpcSs"}, {"id": "windows_update", "path": str(self.root)}):
            with self.assertRaises(RecoveryError):
                self.handler.validate(target, {"removed": True})
