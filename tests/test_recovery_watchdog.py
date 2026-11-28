"""Independent watchdog startup using only temporary recovery storage.

No network adapter, DNS, service or firewall configuration is modified.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import psutil

from src.core.recovery.store import RecoveryStore, identifier
from src.core.recovery.watchdog import ConnectivityWatchdog


class WatchdogTests(unittest.TestCase):
    def test_deadlines_and_disarm_are_authenticated(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(Path(directory), key=b"w" * 32, identity="fixture", secure=False)
            transaction = identifier()
            def launch(*args, **kwargs):
                name = "watchdog-" + transaction + ".json"
                ticket = store.read_signed(name)
                ticket["ready"] = True
                store.write_signed(name, ticket)
                from types import SimpleNamespace
                return SimpleNamespace(poll=lambda: None)
            guard = ConnectivityWatchdog(store, launch)
            guard.arm(transaction, 10)
            self.assertFalse(guard.expired(transaction))
            guard.applied(transaction)
            self.assertEqual(store.read_signed("watchdog-" + transaction + ".json")["phase"], "Applied")
            guard.disarm(transaction)
            self.assertEqual(store.read_signed("watchdog-" + transaction + ".json")["phase"], "Disarmed")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI, DACL and process integration")
    def test_helper_survives_parent_exit_and_reads_protected_local_ticket(self):
        parent_script = r'''
import json
import os
from pathlib import Path
import subprocess
import psutil
from src.core.recovery.store import RecoveryStore
from src.core.recovery.watchdog import ConnectivityWatchdog
root = Path(os.environ['APPDATA'])
store = RecoveryStore(root / 'GhostyTools/Security/Recovery')
def launch(*args, **kwargs):
    # APPDATA isolates data in this fixture and also hides user-installed SDK
    # packages. Restore only the test's precomputed dependency search paths.
    kwargs['env']['PYTHONPATH'] = os.environ['PYTHONPATH']
    process = subprocess.Popen(*args, **kwargs)
    identity = psutil.Process(process.pid)
    (root / 'child.json').write_text(json.dumps({'pid': process.pid, 'started': identity.create_time()}))
    return process
guard = ConnectivityWatchdog(store, launch)
guard.arm(os.environ['GHOSTY_TEST_TRANSACTION'], 60)
(root / 'ready').write_text('ready')
os._exit(0)
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transaction = identifier()
            environment = {**os.environ, "APPDATA": directory, "GHOSTY_TEST_TRANSACTION": transaction,
                           "PYTHONPATH": os.pathsep.join(str(Path(path).resolve()) for path in sys.path if path)}
            child = None
            store = None
            try:
                parent = subprocess.run([sys.executable, "-c", parent_script],
                    cwd=Path(__file__).resolve().parents[1], env=environment,
                    capture_output=True, text=True, timeout=40)
                self.assertEqual(parent.returncode, 0, parent.stdout + parent.stderr)
                self.assertTrue((root / "ready").exists(), "Parent did not receive watchdog readiness")
                identity = json.loads((root / "child.json").read_text())
                child = psutil.Process(identity["pid"])
                self.assertEqual(child.create_time(), identity["started"])
                self.assertTrue(child.is_running(), "Watchdog exited with its parent")
                with patch.dict(os.environ, {"APPDATA": directory}):
                    store = RecoveryStore(root / "GhostyTools/Security/Recovery", open_existing=True)
                store.verify_security()
                guard = ConnectivityWatchdog(store)
                guard.disarm(transaction)
                self.assertEqual(child.wait(timeout=15), 0)
            finally:
                if child is not None and child.is_running():
                    if store is not None:
                        ConnectivityWatchdog(store).disarm(transaction)
                    try:
                        child.wait(timeout=15)
                    except psutil.TimeoutExpired:
                        child.terminate()
                        child.wait(timeout=10)
