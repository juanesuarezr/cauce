# ruff: noqa: S603, S607 - fixed commands, no outside input
"""Puts the built app in one file per system and writes its SHA-256."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dist = root / "dist"
version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
arch = {"AMD64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())

if sys.platform == "darwin":
    out = dist / f"Cauce-{version}-macos-{arch}.zip"
    out.unlink(missing_ok=True)
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--keepParent", str(dist / "Cauce.app"), str(out)], check=True)
    shutil.rmtree(dist / "cauce", ignore_errors=True)  # same content as the .app
elif sys.platform == "win32":
    iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    subprocess.run([iscc, f"/DVersion={version}", str(root / "packaging/windows.iss")], check=True)
    out = dist / f"Cauce-{version}-windows-{arch}.exe"
else:
    deb = root / "build" / "deb"
    shutil.rmtree(deb, ignore_errors=True)
    shutil.copytree(dist / "cauce", deb / "opt/cauce", symlinks=True)
    for target, source in (
        ("usr/share/applications/cauce.desktop", "cauce.desktop"),
        ("usr/share/icons/hicolor/256x256/apps/cauce.png", "icono.png"),
    ):
        (deb / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / "packaging" / source, deb / target)
    (deb / "usr/bin").mkdir(parents=True)
    os.symlink("/opt/cauce/cauce", deb / "usr/bin/cauce")
    (deb / "DEBIAN").mkdir()
    debarch = {"x64": "amd64"}.get(arch, arch)
    (deb / "DEBIAN/control").write_text(
        f"Package: cauce\nVersion: {version}\nArchitecture: {debarch}\nMaintainer: Cauce <noreply@example.invalid>\n"
        "Section: office\nPriority: optional\nDepends: libx11-6, libxft2, xdg-utils\n"
        "Description: Operación y contabilidad local para firmas de servicios técnicos\n"
    )
    out = dist / f"Cauce-{version}-linux-{arch}.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(deb), str(out)], check=True)

digest = hashlib.sha256(out.read_bytes()).hexdigest()
out.with_name(out.name + ".sha256").write_text(f"{digest}  {out.name}\n")
print(out, f"{out.stat().st_size / 1e6:.0f} MB")
