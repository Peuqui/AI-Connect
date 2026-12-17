"""The version has one source, the VERSION file, and is shown in the logs and by --version.

    venv/bin/python -m unittest discover -s tests
"""

import json
import logging
import subprocess
import sys
import unittest
from pathlib import Path

# Before the project modules are imported: they fix their paths under the home directory at import
import throwaway_home  # noqa: F401

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import config_loader  # noqa: E402
import log_setup  # noqa: E402


class VersionTest(unittest.TestCase):
    def test_version_comes_from_the_version_file(self) -> None:
        self.assertEqual(config_loader.version(), (PROJECT / "VERSION").read_text(encoding="utf-8").strip())
        self.assertRegex(config_loader.version(), r"^\d+\.\d+\.\d+$")

    def test_plugin_manifest_carries_the_same_version(self) -> None:
        manifest = PROJECT / "integrations" / "claude-code" / "plugin" / ".claude-plugin" / "plugin.json"
        self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], config_loader.version())

    def test_logging_starts_with_the_version(self) -> None:
        config_loader.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        config_loader.CONFIG_PATH.write_text("logging:\n  max_megabytes: 1\n  backup_count: 1\n", encoding="utf-8")
        log_setup.LOG_DIR = config_loader.CONFIG_PATH.parent
        root = logging.getLogger()
        old_handlers, old_level = root.handlers[:], root.level
        root.handlers.clear()
        try:
            log_setup.setup_logging("version-test.log")
            for handler in root.handlers:
                handler.flush()
            text = (log_setup.LOG_DIR / "version-test.log").read_text(encoding="utf-8")
        finally:
            for handler in root.handlers:
                handler.close()
            root.handlers[:] = old_handlers
            root.setLevel(old_level)
        self.assertIn(f"AI-Connect {config_loader.version()}", text)

    def test_command_lines_report_the_version(self) -> None:
        for command in (["installer.py"], ["-m", "observer_client.cli"]):
            result = subprocess.run(
                [sys.executable, *command, "--version"], cwd=PROJECT, capture_output=True, text=True, check=True
            )
            self.assertEqual(result.stdout.strip(), f"AI-Connect {config_loader.version()}")


if __name__ == "__main__":
    unittest.main()
