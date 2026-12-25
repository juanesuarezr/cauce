"""Where things live. Program files and company data are always separate directories."""

import os
import secrets
import sys
from pathlib import Path

from platformdirs import user_data_path

# PyInstaller unpacks bundled resources under sys._MEIPASS; in a clone they sit at the repository root.
RESOURCES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
DATA = Path(os.environ.get("CAUCE_DATA_DIR") or user_data_path("Cauce", appauthor=False))


def ensure_data_dirs() -> None:
    for name in ("", "files", "backups", "tmp", "config"):
        path = DATA / name
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            path.chmod(0o700)


def secret_key() -> str:
    if key := os.environ.get("CAUCE_SECRET_KEY"):
        return key
    path = DATA / "config" / "secret.key"
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(secrets.token_urlsafe(64))
    return path.read_text().strip()
