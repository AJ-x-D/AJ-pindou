#!/usr/bin/env python3
"""Run the vendored pindou core without requiring a global ``pindou`` command.

The first invocation creates a private virtual environment in the current
user's cache directory and installs the wheel that ships with this Skill.  It
never changes the system Python, PATH, or the Skill's install directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import venv
from pathlib import Path
from typing import Any


SKILL_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOT = SKILL_ROOT / "runtime"
MANIFEST_PATH = RUNTIME_ROOT / "manifest.json"
MINIMUM_PYTHON = (3, 11)


def _read_manifest() -> dict[str, Any]:
    try:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        core = manifest["core"]
        if manifest["schema_version"] != 1 or not all(isinstance(core[key], str) and core[key] for key in ("version", "wheel", "sha256")):
            raise ValueError("missing required core fields")
        return manifest
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid bundled runtime manifest: {exc}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _runtime_home(version: str) -> Path:
    configured = os.environ.get("PINDOU_SKILL_RUNTIME_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "AJ-pindou" / "runtime" / version


def _venv_python(runtime_home: Path) -> Path:
    return runtime_home / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _installed_version(python: Path) -> str | None:
    if not python.is_file():
        return None
    probe = "from importlib.metadata import version; print(version('pindou-core'))"
    try:
        completed = subprocess.run([str(python), "-c", probe], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _bootstrap(manifest: dict[str, Any]) -> Path:
    if sys.version_info < MINIMUM_PYTHON:
        required = ".".join(map(str, MINIMUM_PYTHON))
        raise RuntimeError(f"Python {required}+ is required; found {sys.version.split()[0]}")

    core = manifest["core"]
    wheel = RUNTIME_ROOT / core["wheel"]
    if not wheel.is_file():
        raise RuntimeError(f"bundled core wheel is missing: {wheel}")
    if _sha256(wheel) != core["sha256"]:
        raise RuntimeError("bundled core wheel checksum does not match runtime/manifest.json")

    home = _runtime_home(core["version"])
    python = _venv_python(home)
    if _installed_version(python) == core["version"]:
        return python

    home.mkdir(parents=True, exist_ok=True)
    if not python.is_file():
        print("[pindou] Preparing this Skill's private runtime…", file=sys.stderr)
        venv.EnvBuilder(with_pip=True, clear=False).create(home)
    print("[pindou] Installing bundled core into its private runtime…", file=sys.stderr)
    install = subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade", str(wheel)],
        stdout=sys.stderr,
        stderr=sys.stderr,
        check=False,
    )
    if install.returncode != 0:
        raise RuntimeError("private runtime setup failed; confirm that Python can reach the package index and try again")
    if _installed_version(python) != core["version"]:
        raise RuntimeError("private runtime setup completed without the expected pindou-core version")
    return python


def main(argv: list[str] | None = None) -> int:
    try:
        manifest = _read_manifest()
        python = _bootstrap(manifest)
    except RuntimeError as exc:
        print(f"[pindou launcher error] {exc}", file=sys.stderr)
        return 3

    environment = os.environ.copy()
    environment["PINDOU_SKILL_ROOT"] = str(SKILL_ROOT)
    return subprocess.run([str(python), "-m", "pindou_core", *(argv if argv is not None else sys.argv[1:])], env=environment, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
