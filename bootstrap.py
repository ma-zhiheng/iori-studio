"""Shared first-run logic. Only the standard library is needed here."""
from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"
STAMP = ENV / "iori-ready"

# Check optional native imports on installation. A normal launch does a faster
# lookup to catch removed dependencies without loading the audio stack twice.
VENV_CHECK = """
import sys
if not (sys.prefix != sys.base_prefix and (3, 11) <= sys.version_info[:2] <= (3, 13)):
    raise SystemExit("Expected an isolated Python 3.11 to 3.13 environment.")
"""
CHECK = """
import importlib
import importlib.util
import sys
for name in ("fastapi", "uvicorn", "pydantic", "python_multipart", "httpx", "numpy",
             "scipy", "mido", "imageio_ffmpeg", "PIL", "verovio", "pymupdf"):
    if importlib.util.find_spec(name) is None:
        raise SystemExit("Missing package: " + name)
    if "full" in sys.argv:
        importlib.import_module(name)
"""


def environment(*args):
    return subprocess.run([str(PYTHON), "-I", *args], cwd=ROOT, check=False).returncode


def prepare(full=False):
    if not REQUIREMENTS.is_file() or not (ROOT / "iori" / "__main__.py").is_file():
        raise RuntimeError("Extract the complete repository before starting Iori Studio.")
    if not PYTHON.is_file():
        if ENV.exists() and any(ENV.iterdir()):
            raise RuntimeError("Incomplete .venv. Rename that folder and restart to rebuild it.")
        print("Creating an isolated Python environment...", flush=True)
        if subprocess.call([sys.executable, "-I", "-m", "venv", str(ENV)], cwd=ROOT):
            raise RuntimeError("Cannot create .venv. Check write access and the Python venv package.")
    # Check the environment before pip. In particular, never install into a
    # system interpreter if a .venv directory is missing its pyvenv.cfg.
    if not (ENV / "pyvenv.cfg").is_file() or environment("-c", VENV_CHECK):
        raise RuntimeError("Invalid .venv. Rename it, then restart using Python 3.11 to 3.13.")
    expected = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    ready = STAMP.is_file() and STAMP.read_bytes().strip() == expected.encode()
    if ready and not environment("-c", CHECK, "full" if full else "quick"):
        return
    print("Installing project dependencies into .venv...", flush=True)
    if environment("-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary",
                   "-r", str(REQUIREMENTS)):
        raise RuntimeError("Dependency installation failed. Check the pip output and network, then retry.")
    if environment("-c", CHECK, "full"):
        raise RuntimeError("An import failed. Check native libraries or rebuild .venv.")
    STAMP.write_text(expected + "\n", encoding="ascii")


def main(args):
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        raise RuntimeError("Use Python 3.11, 3.12 or 3.13 to start Iori Studio.")
    prepare("--check" in args)
    if "--check" in args:
        print("Iori Studio dependencies are ready. No server or browser opened.")
        return 0
    # The source checkout must remain importable for python -m iori.
    return subprocess.call([str(PYTHON), "-E", "-s", "-m", "iori", *args], cwd=ROOT)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, RuntimeError) as exc:
        sys.exit(f"Iori Studio: {exc}\nSee docs/install.md for troubleshooting.")
    except KeyboardInterrupt:
        sys.exit(130)
