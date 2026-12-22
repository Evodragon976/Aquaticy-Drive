"""Startet Aquaticy Drive am eigenen Rechner: ``python tools/start.py [Ordner] [Port]``."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class Leise(WSGIRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    ordner = Path(sys.argv[1] if len(sys.argv) > 1 else "daten").resolve()
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8770
    ordner.mkdir(parents=True, exist_ok=True)
    geheim = ordner / "geheim.txt"
    if not geheim.exists():
        geheim.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        geheim.chmod(0o600)
    os.environ["DRIVE_ORDNER"] = str(ordner / "speicher")
    os.environ.setdefault("DRIVE_SECRET", geheim.read_text(encoding="utf-8"))
    code = os.environ.setdefault("DRIVE_SETUP_CODE", secrets.token_hex(5))
    from drive.app import app

    with make_server("127.0.0.1", port, app, Server, Leise) as server:
        print(f"Aquaticy Drive: http://localhost:{port}  Einrichtungscode: {code}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
