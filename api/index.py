"""Vercel entry for the public trial. The program itself is the same one people install."""

import os
import sys
from pathlib import Path

hosts = [
    os.environ[k] for k in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL") if os.environ.get(k)
]
os.environ.update(
    CAUCE_DEMO="1",
    CAUCE_MODE="server",
    CAUCE_DATA_DIR="/tmp/cauce",  # noqa: S108 - the only writable place; nothing there is kept
    CAUCE_IDLE_MINUTES="4320",
    CAUCE_ALLOWED_HOSTS=",".join(hosts),
    DJANGO_SETTINGS_MODULE="cauce.settings",
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "server"))

from cauce.wsgi import application as app  # noqa: E402, F401
