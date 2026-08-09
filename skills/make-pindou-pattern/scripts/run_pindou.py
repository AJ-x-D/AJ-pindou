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
        ai = manifest["ai"]
        if manifest["schema_version"] != 2:
            raise ValueError("unsupported runtime manifest schema")
        for name, package in (("core", core), ("ai", ai)):
            if not all(isinstance(package[key], str) and package[key] for key in ("distribution", "version", "wheel", "sha256")):
                raise ValueError(f"missing required {name} fields")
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


def _installed_version(python: Path, distribution: str) -> str | None:
    if not python.is_file():
        return None
    probe = f"from importlib.metadata import version; print(version({distribution!r}))"
    try:
        completed = subprocess.run([str(python), "-c", probe], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _runtime_matches(runtime_home: Path, *, packages: dict[str, dict[str, str]]) -> bool:
    state_path = runtime_home / "runtime-state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    expected = {
        "packages": {
            package["distribution"]: {
                "version": package["version"],
                "wheel_sha256": package["sha256"],
            }
            for package in packages.values()
        }
    }
    return state == expected


def _write_runtime_state(runtime_home: Path, *, packages: dict[str, dict[str, str]]) -> None:
    state_path = runtime_home / "runtime-state.json"
    temp_path = runtime_home / ".runtime-state.json.tmp"
    temp_path.write_text(
        json.dumps(
            {
                "packages": {
                    package["distribution"]: {
                        "version": package["version"],
                        "wheel_sha256": package["sha256"],
                    }
                    for package in packages.values()
                }
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )
    os.replace(temp_path, state_path)


def _bootstrap(manifest: dict[str, Any]) -> Path:
    if sys.version_info < MINIMUM_PYTHON:
        required = ".".join(map(str, MINIMUM_PYTHON))
        raise RuntimeError(f"Python {required}+ is required; found {sys.version.split()[0]}")

    packages = {name: manifest[name] for name in ("core", "ai")}
    wheels: list[Path] = []
    for name, package in packages.items():
        wheel = RUNTIME_ROOT / package["wheel"]
        if not wheel.is_file():
            raise RuntimeError(f"bundled {name} wheel is missing: {wheel}")
        wheel_sha256 = _sha256(wheel)
        if wheel_sha256 != package["sha256"]:
            raise RuntimeError(f"bundled {name} wheel checksum does not match runtime/manifest.json")
        wheels.append(wheel)

    core = packages["core"]
    ai = packages["ai"]
    home = _runtime_home(f"{core['version']}-ai-{ai['version']}")
    python = _venv_python(home)
    versions_match = all(
        _installed_version(python, package["distribution"]) == package["version"]
        for package in packages.values()
    )
    if versions_match and _runtime_matches(home, packages=packages):
        return python

    home.mkdir(parents=True, exist_ok=True)
    if not python.is_file():
        print("[pindou] Preparing this Skill's private runtime…", file=sys.stderr)
        venv.EnvBuilder(with_pip=True, clear=False).create(home)
    print("[pindou] Installing bundled core and Provider adapter into its private runtime…", file=sys.stderr)
    install = subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--upgrade",
            "--force-reinstall",
            *(str(wheel) for wheel in wheels),
        ],
        stdout=sys.stderr,
        stderr=sys.stderr,
        check=False,
    )
    if install.returncode != 0:
        raise RuntimeError("private runtime setup failed; confirm that Python can reach the package index and try again")
    for package in packages.values():
        if _installed_version(python, package["distribution"]) != package["version"]:
            raise RuntimeError(
                f"private runtime setup completed without expected {package['distribution']} version"
            )
    _write_runtime_state(home, packages=packages)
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
    arguments = argv if argv is not None else sys.argv[1:]
    module = "pindou_ai" if arguments and arguments[0] == "provider" else "pindou_core"
    return subprocess.run([str(python), "-m", module, *arguments], env=environment, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
