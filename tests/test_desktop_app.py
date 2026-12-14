"""Tests for Windows desktop application launcher and local server lifecycle."""
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import desktop_app  # noqa: E402


class TestDesktopApp(unittest.TestCase):
    def test_check_cli_succeeds_and_finds_assets(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "desktop_app.py"), "--check"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Desktop check OK", proc.stdout)
        self.assertIn("index=True", proc.stdout)
        self.assertIn("icon=True", proc.stdout)

    def test_windows_exe_exists_is_valid_pe_and_passes_check(self):
        exe_path = ROOT / "SmartBusinessInsights.exe"
        self.assertTrue(exe_path.exists(), "SmartBusinessInsights.exe is missing")
        header = exe_path.read_bytes()[:2]
        self.assertEqual(header, b"MZ", "SmartBusinessInsights.exe is not a valid Windows PE executable")
        proc = subprocess.run(
            [str(exe_path), "--check"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=25,
        )
        self.assertEqual(proc.returncode, 0, f"EXE --check failed: {proc.stderr}")

    def test_find_free_port_skips_occupied_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            busy_port = blocker.getsockname()[1]
            chosen = desktop_app.find_free_port(preferred=busy_port, limit=10)
            self.assertNotEqual(chosen, busy_port)
            self.assertGreater(chosen, busy_port)

    def test_real_streamlit_server_starts_serves_http_and_shuts_down(self):
        port = desktop_app.find_free_port(preferred=8560)
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["SMART_INSIGHTS_DB"] = str(Path(tmp) / "desktop_test.db")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "streamlit",
                    "run",
                    str(ROOT / "index.py"),
                    "--server.port",
                    str(port),
                    "--server.address",
                    "127.0.0.1",
                    "--server.headless",
                    "true",
                    "--browser.gatherUsageStats",
                    "false",
                ],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            try:
                ready = desktop_app.wait_for_server(port, proc, timeout=35.0)
                self.assertTrue(ready, "Streamlit server did not become healthy within 35s")
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5.0) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8", errors="ignore")
                    self.assertIn("html", body.lower())
            finally:
                desktop_app.terminate_process(proc)
                if proc.stdout:
                    proc.stdout.close()
            self.assertIsNotNone(proc.poll(), "Server process stayed alive after terminate_process")


if __name__ == "__main__":
    unittest.main()
