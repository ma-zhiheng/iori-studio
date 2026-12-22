"""Own one short-lived, authenticated llama.cpp process for the local studio."""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx

_HOST = "127.0.0.1"
_ALIAS = "qwen-iori"
_STARTUP_SECONDS = 120
# In particular, never forward provider keys, proxies or LLAMA_ARG_* defaults.
_RUNTIME_ENV = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "USERPROFILE",
    "HOME",
    "LANG",
    "LC_ALL",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
)


class LocalProvider(dict[str, str | bool]):
    """Expose only provider fields when copied, and retain the original process."""

    def __init__(self, process, address: str, key: str):
        super().__init__(url=address + "/v1", model=_ALIAS, key=key, local_model=True)
        self._process = process

    def alive(self) -> bool:
        return self._process.poll() is None


def _bind_windows_job(process, stack: ExitStack) -> bool:
    """Best effort if the terminal closes without letting Python run cleanup."""
    # Use the original CPython handle. Reopening by PID risks a recycled PID.
    handle = getattr(process, "_handle", None)
    if os.name != "nt" or not isinstance(handle, int):
        return False
    import ctypes as c
    from ctypes.wintypes import DWORD, HANDLE

    class Limits(c.Structure):
        # winnt.h JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Group adjacent fields
        # of identical width and let ctypes align pointer-sized fields.
        _fields_ = [
            ("time_limits", c.c_int64 * 2),
            ("flags", DWORD),
            ("working_set", c.c_size_t * 2),
            ("active_processes", DWORD),
            ("affinity", c.c_size_t),
            ("priority_and_scheduling", DWORD * 2),
            ("io_counters", c.c_uint64 * 6),
            ("memory_limits", c.c_size_t * 4),
        ]

    try:
        api = c.WinDLL("kernel32")
        api.CreateJobObjectW.restype = HANDLE
        job = HANDLE(api.CreateJobObjectW(None, None))
        if not job:
            return False
        stack.callback(api.CloseHandle, job)
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
            return False
        # An outer job can disallow nested assignment. Normal cleanup still runs.
        return bool(api.AssignProcessToJobObject(job, HANDLE(handle)))
    except (OSError, AttributeError):
        return False


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((_HOST, 0))
        return sock.getsockname()[1]


def _ready(process, address: str, key: str) -> None:
    deadline = time.monotonic() + _STARTUP_SECONDS
    with httpx.Client(timeout=1, follow_redirects=False, trust_env=False) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise ValueError(
                    "本地模型进程已退出，请检查模型、内存及 llama-server 版本。"
                )
            try:
                health = client.get(address + "/health")
                if health.status_code == 200:
                    # A free port can be claimed between bind and process startup.
                    # Require a live child, the expected protocol and our model alias.
                    if (
                        health.json().get("status") != "ok"
                        or process.poll() is not None
                    ):
                        raise ValueError
                    models = client.get(
                        address + "/v1/models",
                        headers={"Authorization": f"Bearer {key}"},
                    )
                    if (
                        models.status_code == 200
                        and models.json()["data"][0]["id"] == _ALIAS
                        and process.poll() is None
                    ):
                        return
                    raise ValueError
                if health.status_code != 503:
                    raise ValueError
            except httpx.TransportError:
                pass  # The process may still be starting its HTTP listener.
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                raise ValueError(
                    "无法确认本地模型服务，请检查端口或服务版本。"
                ) from None
            time.sleep(0.25)
    raise ValueError("本地模型加载超时，请检查内存或换用较小的模型。")


def _stop(process) -> None:
    # Only signal the Popen handle we created, never a process found via a port.
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    except ProcessLookupError:
        process.wait(timeout=5)


@contextmanager
def launch(server: Path, model: Path) -> Iterator[LocalProvider]:
    """Start the supplied executable, yield a provider config, then reap it."""
    with ExitStack() as stack:
        try:
            server = Path(server).expanduser().resolve()
            model = Path(model).expanduser().resolve()
            if not server.is_file() or (
                os.name == "nt" and server.suffix.lower() != ".exe"
            ):
                raise ValueError("请选择本机的 llama-server 可执行文件。")
            if not model.is_file() or model.suffix.lower() != ".gguf":
                raise ValueError("请选择本机的 .gguf 模型文件。")
            port = _port()
            address = f"http://{_HOST}:{port}"
            key = secrets.token_urlsafe(32)
            with tempfile.TemporaryDirectory(prefix="iori-llama-") as folder:
                key_file = Path(folder) / "api-key"
                fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as output:
                    output.write((key + "\n").encode("ascii"))
                command = [
                    str(server),
                    "--model",
                    str(model),
                    "--host",
                    _HOST,
                    "--port",
                    str(port),
                    "--api-key-file",
                    str(key_file),
                    "--cors-origins",
                    "localhost",
                    "--no-webui",
                    "--offline",
                    "--no-mmproj",
                    "--no-agent",
                    "--no-slots",
                    "--alias",
                    _ALIAS,
                    "--threads",
                    "6",
                    "--threads-batch",
                    "8",
                    "--parallel",
                    "1",
                    "--ctx-size",
                    "6144",
                    "--n-predict",
                    "384",
                    "--temp",
                    "0",
                    "--seed",
                    "42",
                ]
                process = subprocess.Popen(
                    command,
                    cwd=server.parent,
                    env={k: os.environ[k] for k in _RUNTIME_ENV if k in os.environ},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                try:
                    _bind_windows_job(process, stack)
                finally:
                    stack.callback(_stop, process)
                _ready(process, address, key)
        except (OSError, subprocess.SubprocessError, httpx.HTTPError):
            raise ValueError(
                "无法启动本地模型，请检查程序路径、执行权限及临时目录。"
            ) from None
        # The file was needed only during startup. Never keep it for the session.
        yield LocalProvider(process, address, key)
