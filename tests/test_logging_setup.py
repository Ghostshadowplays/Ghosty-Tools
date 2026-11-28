"""Verify app logging even when imports have already configured the root logger."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class LoggingSetupTests(unittest.TestCase):
    def test_existing_root_configuration_does_not_leave_app_log_empty(self):
        script = """
import logging
import os
from pathlib import Path
from unittest.mock import patch
logging.basicConfig(level=logging.WARNING)
import main
with patch.object(main, 'get_logs_dir', return_value=os.environ['GHOSTY_TEST_LOG_DIRECTORY']):
    filename = main.setup_logging()
    logging.getLogger('fixture').info('Saved log regression entry')
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert 'Saved log regression entry' in Path(filename).read_text(encoding='utf-8')
logging.shutdown()
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                                    env={**os.environ, "GHOSTY_TEST_LOG_DIRECTORY": directory},
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
