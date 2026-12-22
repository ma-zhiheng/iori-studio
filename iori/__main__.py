"""Run a local-only workspace, optionally without opening a tab."""
import argparse
import socket
import threading
import webbrowser

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Iori Studio · local piano workbench")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError:
            if args.port != 8787:
                raise
            sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    from .server import app
    url = f"http://127.0.0.1:{port}"
    print(f"Iori Studio · {url}")
    if not args.no_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    main()
