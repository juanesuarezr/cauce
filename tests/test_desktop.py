"""The launcher as a real process: one instance, safe updates and an orderly exit."""

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = [sys.executable, str(ROOT / "apps/desktop/cauce_desktop.py"), "--sin-ventana"]


@pytest.fixture
def home(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "DJANGO_SETTINGS_MODULE")}
    return env | {"CAUCE_DATA_DIR": str(tmp_path / "datos"), "PYTHONUNBUFFERED": "1"}


def step(home, *args):
    out = subprocess.run(
        [sys.executable, str(ROOT / "tests/desktop_steps.py"), *args],
        env=home,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-1500:]
    return out.stdout.strip()


def test_an_update_keeps_a_copy_and_a_failed_one_puts_everything_back(home, tmp_path):
    assert step(home, "seed") == "gastos 2 nueva False copias 0"
    full = step(home, "full-disk", str(tmp_path / "v2"))
    assert "No hay espacio" in full and full.endswith("gastos 2 nueva False copias 0")
    broken = step(home, "broken", str(tmp_path / "v3"))
    assert "Recuperamos tus datos" in broken and broken.endswith("gastos 2 nueva False copias 1")
    assert step(home, "upgrade", str(tmp_path / "v4")) == "gastos 2 nueva True copias 2"
    # Going back to the older program explains itself and touches nothing.
    old = step(home, "open")
    assert "una versión más nueva" in old and old.endswith("gastos 2 nueva True copias 2")


def test_one_instance_loopback_only_and_clean_exit(home):
    first = subprocess.Popen(LAUNCHER, env=home, stdout=subprocess.PIPE, text=True)
    try:
        url = first.stdout.readline().strip()
        assert url.startswith("http://127.0.0.1:") and "#inicio=" in url
        origin = url.split("/#")[0]
        with urllib.request.urlopen(origin + "/api/v1/ready") as r:  # noqa: S310
            assert r.status == 200
        for host, expected in (("127.0.0.1", 200), ("malicioso.example", 400)):
            req = urllib.request.Request(origin + "/api/v1/session", headers={"Host": host})  # noqa: S310
            try:
                status = urllib.request.urlopen(req).status  # noqa: S310
            except urllib.error.HTTPError as exc:
                status = exc.code
            assert status == expected
        second = subprocess.run(LAUNCHER, env=home, capture_output=True, text=True, timeout=30)
        assert second.returncode == 0 and second.stdout == ""
        again = first.stdout.readline().strip()  # the running one answers with a fresh one-time address
        assert again.split("#")[0] == url.split("#")[0] and again != url
    finally:
        first.send_signal(signal.SIGTERM)
        started = time.monotonic()
        assert first.wait(20) == 0
        assert time.monotonic() - started < 20
