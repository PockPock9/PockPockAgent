"""The OpenClaw install check: complete, damaged, or only missing files Windows could not write (long paths)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from projects.openclaw_bridge import install_check
from projects.openclaw_bridge.bridge import OpenClawBridge, OpenClawConfig


def make_package(root: Path, files: list[str], present: list[str]) -> Path:
    package = root / "openclaw"
    (package / "dist").mkdir(parents=True)
    (package / "package.json").write_text('{"name": "openclaw"}')
    (package / "dist" / "postinstall-inventory.json").write_text(json.dumps(files))
    for name in present:
        target = package / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x")
    return package


class CheckTests(unittest.TestCase):
    def test_complete_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = ["dist/a.js", "dist/b/c.js"]
            result = install_check.check_package(make_package(Path(tmp), files, files))
            self.assertEqual(result["state"], "ok")
            self.assertEqual(result["missing"], 0)

    def test_damaged_install_names_the_repair(self):
        # The owner's PC, 2026-11-29: 819 of 19,010 files missing; every step failed with "Cannot find module".
        with tempfile.TemporaryDirectory() as tmp:
            files = ["dist/a.js", "dist/config/sessions/session-transcript.worker.js"]
            result = install_check.check_package(make_package(Path(tmp), files, ["dist/a.js"]))
            self.assertEqual(result["state"], "damaged")
            self.assertEqual(result["missing"], 1)
            self.assertIn("session-transcript.worker.js", result["detail"])
            self.assertIn("npm install -g openclaw --force", result["detail"])

    def test_long_paths_alone_are_not_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = ["dist/a.js", "dist/" + "x" * 40 + ".js"]
            package = make_package(Path(tmp), files, ["dist/a.js"])
            with mock.patch.object(install_check, "WINDOWS_PATH_LIMIT", len(str(package / "dist/a.js")) + 5), \
                    mock.patch.object(install_check.sys, "platform", "win32"):
                result = install_check.check_package(package)
            self.assertEqual(result["state"], "ok")
            self.assertEqual(result["long_path_missing"], 1)
            self.assertIn("long paths", result["detail"])

    def test_unreadable_list_is_unknown_not_damaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = make_package(Path(tmp), ["dist/a.js"], ["dist/a.js"])
            (package / "dist" / "postinstall-inventory.json").write_text("{not json")
            self.assertEqual(install_check.check_package(package)["state"], "unknown")


class StatusTests(unittest.TestCase):
    def test_a_damaged_install_is_not_ready(self):
        bridge = OpenClawBridge(OpenClawConfig(), which=lambda name: name)
        damaged = {"state": "damaged", "detail": "OpenClaw's installation is damaged: 3 of its 10 files are missing.", "files": 10, "missing": 3}
        with mock.patch.object(OpenClawBridge, "available", return_value=(True, "")), \
                mock.patch.object(OpenClawBridge, "_probe", return_value={"ready": True, "plugin": True, "model": "m", "models": [], "detail": "Ready"}), \
                mock.patch.object(OpenClawBridge, "install_check", return_value=damaged):
            status = bridge.status(force=True)
            self.assertFalse(status["ready"])
            self.assertIn("damaged", status["detail"])
            self.assertEqual(status["install"]["missing"], 3)
            self.assertIn("damaged", bridge.install_damaged())


if __name__ == "__main__":
    unittest.main()
