"""Encrypted file recovery and overwriting use disposable local fixture files."""

from pathlib import Path
from contextlib import contextmanager
import os
import tempfile
import unittest
from unittest.mock import patch

from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.files import FileRemovalHandler
from src.core.recovery.models import Capability, Operation, RecoveryError, _mutation_scope
from src.core.recovery.store import RecoveryStore


class FileRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.store = RecoveryStore(self.root / "recovery", key=b"f" * 32, identity="fixture", secure=False)
        self.handler = FileRemovalHandler(self.store, [self.cache])
        self.engine = SecurityRecoveryEngine(self.store, {"file.remove.v1": self.handler}, is_admin=lambda: True, approve=lambda _: True)
        self.configuration = patch("src.core.recovery.files.get_config_dir", return_value=str(self.root / "configuration"))
        self.configuration.start()
        self.addCleanup(self.configuration.stop)

    def operation(self, path=None, kind="cache", method="delete", passes=1):
        return Operation("file.remove.v1", {"path": str(path or self.cache), "kind": kind},
                         {"removed": True, "method": method, "passes": passes}, "Fixture file operation")

    def test_cleanup_round_trip_restores_original_content_mode_and_time(self):
        original = self.cache / "nested" / "cache.bin"
        original.parent.mkdir()
        data = b"private fixture content" * 20
        original.write_bytes(data)
        before = self.handler.compare_state(self.handler.capture(self.operation().target))
        result = self.engine.run("Clean cache", [self.operation()])
        self.assertTrue(result.success, result.message)
        self.assertFalse(original.exists())
        restored = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertTrue(restored.success, restored.details)
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual(self.handler.compare_state(self.handler.capture(self.operation().target)), before)
        for path in self.store.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(data, path.read_bytes())

    def test_cleanup_preserves_new_files_and_reports_a_conflict(self):
        path = self.cache / "cache.bin"
        path.write_bytes(b"old")
        prepared = self.engine.prepare("Clean cache", [self.operation()])
        path.write_bytes(b"new external contents")
        with self.assertRaises(RecoveryError):
            self.engine.execute(prepared["transaction_id"], prepared["plan_digest"], confirmed=True)
        self.assertEqual(path.read_bytes(), b"new external contents")

    def test_missing_large_file_backup_is_classified_partial_before_execution(self):
        (self.cache / "small").write_bytes(b"restore me")
        (self.cache / "large").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        preview = self.engine.prepare("Clean cache", [self.operation()])
        self.assertEqual(preview["operations"][0]["capability"], Capability.PARTIAL.value)
        self.assertNotIn("encrypted_content", preview["operations"][0]["original"]["files"][0])

    def test_overwrite_has_no_backup_and_does_not_append_instead_of_overwriting(self):
        selected = self.root / "selected.bin"
        original = b"selected private fixture" * 200
        selected.write_bytes(original)
        operation = self.operation(selected, "shred", "overwrite", 2)
        snapshot = self.handler.capture(operation.target)
        self.assertIsNone(snapshot["files"][0]["encrypted_content"])
        self.assertEqual(self.handler.classify(operation.target, operation.desired)[1], Capability.NONE)
        @contextmanager
        def keep_file(path, overwrite):
            with path.open("r+b", buffering=0) as stream:
                yield stream, lambda: None

        with patch("src.core.recovery.files.removal_handle", keep_file), _mutation_scope():
            self.handler.apply_prepared(operation.target, operation.desired, snapshot)
        self.assertEqual(selected.stat().st_size, len(original))
        self.assertNotEqual(selected.read_bytes(), original)

    def test_protected_paths_and_directory_traversal_are_rejected(self):
        for target in ({"path": str(self.store.root / "integrity.key"), "kind": "file"},
                       {"path": str(self.root), "kind": "cache"}, {"path": ".", "kind": "cache"}):
            with self.assertRaises(RecoveryError):
                self.handler.validate(target, self.operation().desired)
        with self.assertRaises(RecoveryError):
            self.handler._entry_path(self.cache, "cache", {"path": "../outside"})

    def test_content_cannot_be_decrypted_with_another_store_key(self):
        token = self.store.seal_content(b"secret fixture")
        other = RecoveryStore(self.root / "other", key=b"g" * 32, identity="fixture", secure=False)
        with self.assertRaises(RecoveryError):
            other.open_content(token)

    def test_overwriting_a_hard_link_is_blocked(self):
        path = self.root / "file"
        path.write_bytes(b"keep")
        alias = self.root / "alias"
        os.link(path, alias)
        operation = self.operation(path, "shred", "overwrite")
        state = self.handler.capture(operation.target)
        with _mutation_scope(), self.assertRaises(RecoveryError):
            self.handler.apply_prepared(operation.target, operation.desired, state)
        with self.assertRaises(RecoveryError):
            self.engine.prepare("Unsupported linked overwrite", [operation])
        self.assertEqual(alias.read_bytes(), b"keep")

    def test_native_overwrite_removes_only_the_disposable_selected_file(self):
        path = self.root / "overwrite-fixture"
        path.write_bytes(b"disposable fixture" * 100)
        neighbour = self.root / "keep-fixture"
        neighbour.write_bytes(b"keep")
        result = self.engine.run("Fixture overwrite", [self.operation(path, "shred", "overwrite")])
        self.assertTrue(result.success, result.message)
        self.assertFalse(path.exists())
        self.assertEqual(neighbour.read_bytes(), b"keep")
        restored = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertFalse(restored.success)
        self.assertFalse(path.exists())

    def test_parent_and_child_cleanup_scopes_cannot_overlap(self):
        child = self.cache / "nested"
        child.mkdir()
        (child / "file").write_bytes(b"keep")
        preview = self.engine.prepare("First cleanup", [self.operation()])
        with self.assertRaises(RecoveryError):
            self.engine.prepare("Overlapping cleanup", [self.operation(child)])
        self.engine.cancel(preview["transaction_id"])
        with self.assertRaises(RecoveryError):
            self.engine.prepare("Duplicate cleanup", [self.operation(child), self.operation()])

    def test_assessments_and_journals_omit_content_blobs(self):
        (self.cache / "file").write_bytes(b"fixture")
        result = self.engine.run("Cleanup", [self.operation()])
        assessment = self.engine.verify_current(result.transaction_id)
        self.assertNotIn("encrypted_content", str(assessment))
        record = self.engine.details(result.transaction_id)["transaction"]
        self.assertNotIn("encrypted_content", str(record))

    @unittest.skipUnless(os.name == "nt", "NTFS named streams")
    def test_named_streams_are_classified_partial_and_cannot_be_shredded(self):
        path = self.root / "with_stream"
        path.write_bytes(b"main")
        try:
            Path(str(path) + ":fixture").write_bytes(b"extra")
        except OSError as error:
            self.skipTest(f"Filesystem does not support named streams: {error}")
        operation = self.operation(path, "file")
        preview = self.engine.prepare("Delete stream fixture", [operation])
        self.assertEqual(preview["operations"][0]["capability"], Capability.PARTIAL.value)
        state = self.handler.capture(operation.target)
        self.assertEqual(state["files"][0]["streams"][0]["size"], 5)
        with _mutation_scope(), self.assertRaises(RecoveryError):
            self.handler.apply_prepared(self.operation(path, "shred", "overwrite").target,
                self.operation(path, "shred", "overwrite").desired, state)
        self.assertEqual(path.read_bytes(), b"main")
