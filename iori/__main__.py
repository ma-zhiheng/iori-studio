"""Run a loopback workspace, optionally owning one local model process."""

import argparse
import os
import socket
import threading
import webbrowser
from contextlib import ExitStack
from pathlib import Path

import uvicorn

_LOCAL = Path(__file__).resolve().parents[1] / "local" / "llm"
_SERVER = (
    _LOCAL / "runtime" / ("llama-server.exe" if os.name == "nt" else "llama-server")
)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Iori Studio · local piano workbench")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--local-ai", action="store_true", help="Start an offline llama.cpp model"
    )
    parser.add_argument(
        "--llama-server", type=Path, help="Path to a trusted llama-server executable"
    )
    parser.add_argument(
        "--gguf", type=Path, help="Local instruction model in GGUF format"
    )
    args = parser.parse_args(argv)
    if (args.llama_server or args.gguf) and not args.local_ai:
        parser.error("Use --local-ai with --llama-server or --gguf.")
    if not 0 <= args.port <= 65535:
        parser.error("Port must be in 0..65535.")
    from .server import app

    with ExitStack() as stack:
        provider = None
        if args.local_ai:
            from .sidecar import launch

            print("Loading local AI…", flush=True)
            try:
                provider = stack.enter_context(
                    launch(
                        args.llama_server or _SERVER, args.gguf or _LOCAL / "qwen.gguf"
                    )
                )
            except ValueError as error:
                parser.error(f"{error} See docs/local-ai.md")
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", args.port))
            except OSError:
                if args.port != 8787:
                    raise
                sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        app.state.local_provider = provider
        try:
            url = f"http://127.0.0.1:{port}"
            print(f"Iori Studio · {url}", flush=True)
            if not args.no_browser:
                threading.Timer(1, webbrowser.open, [url]).start()
            uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)
        finally:
            app.state.local_provider = None


if __name__ == "__main__":
    main()
