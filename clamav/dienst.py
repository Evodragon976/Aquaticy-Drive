"""ClamAV als kleiner Dienst: nimmt eine Datei an und sagt, ob ein bekannter Virus darin ist.

Nur Drive erreicht ihn (interner Dienst bei Vercel). Er bekommt keinen Schluessel, keinen Namen
und keinen Zugang zum Speicher -- nur die Bytes, die er gerade pruefen soll. Nichts bleibt liegen.
"""

from __future__ import annotations

import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SOCKEL = os.environ.get("CLAMD_SOCKEL", "/tmp/clamd.sock")
EINSTELLUNG = os.environ.get("CLAMD_CONF", "/dienst/clamd.conf")
DATEN = os.environ.get("CLAMAV_DATEN", "/var/lib/clamav")
GROESSTE = 105 * 1000 * 1000
STUECK = 256 * 1024
#: So lange darf das Laden der Signaturen dauern (sonst rund 11 Sekunden).
LADEN = 75
#: Aeltere Signaturen holt der Dienst beim Start nach.
ZU_ALT = 3 * 86_400

_FERTIG = threading.Event()


def frage(befehl: bytes) -> str:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(SOCKEL)
        s.sendall(b"z" + befehl + b"\0")
        return s.recv(4096).rstrip(b"\0\n").decode("utf-8", "replace")


def verbinden() -> socket.socket:
    """Eine Verbindung zu clamd. Startet er gerade neu, wartet sie, bis er wieder da ist."""
    ende = time.time() + LADEN
    while True:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(100)
        try:
            s.connect(SOCKEL)
            return s
        except OSError:
            s.close()
            if time.time() > ende:
                raise
            time.sleep(0.3)


def alter() -> float:
    zeiten = [os.path.getmtime(os.path.join(DATEN, n)) for n in ("daily.cvd", "daily.cld")
              if os.path.exists(os.path.join(DATEN, n))]
    return time.time() - max(zeiten, default=0)


def starten() -> None:
    """Holt bei Bedarf neue Signaturen und startet clamd. Laeuft neben dem Web-Dienst."""
    if alter() > ZU_ALT:
        try:
            subprocess.run(["freshclam", "--config-file=/dienst/freshclam.conf", "--quiet"],
                           timeout=30, check=False, stdout=sys.stderr)
        except (OSError, subprocess.TimeoutExpired):
            print("[ClamAV] Neue Signaturen kamen nicht an, es gelten die alten.",
                  file=sys.stderr, flush=True)
    while True:
        prozess = subprocess.Popen(["clamd", "--config-file", EINSTELLUNG])
        while prozess.poll() is None:
            if not _FERTIG.is_set():
                try:
                    if frage(b"PING") == "PONG":
                        _FERTIG.set()
                except OSError:
                    pass
            time.sleep(0.2 if not _FERTIG.is_set() else 1)
        _FERTIG.clear()
        print("[ClamAV] clamd ist beendet und startet neu.", file=sys.stderr, flush=True)
        time.sleep(1)


def pruefen(quelle, laenge: int) -> dict[str, str]:
    """Reicht die Datei in Stuecken an clamd weiter (INSTREAM), ohne sie abzulegen."""
    with verbinden() as s:
        s.sendall(b"zINSTREAM\0")
        offen = laenge
        while offen:
            stueck = quelle.read(min(STUECK, offen))
            if not stueck:
                raise ConnectionError("Die Datei kam nicht ganz an.")
            offen -= len(stueck)
            s.sendall(struct.pack(">I", len(stueck)) + stueck)
        s.sendall(struct.pack(">I", 0))
        antwort = b""
        while not antwort.endswith(b"\0"):
            neu = s.recv(4096)
            if not neu:
                break
            antwort += neu
    text = antwort.rstrip(b"\0\n").decode("utf-8", "replace")
    if text.endswith(" OK"):
        return {"stand": "sauber"}
    fund = re.fullmatch(r"stream: (.+) FOUND", text)
    if fund:
        return {"stand": "fund", "name": fund[1][:120]}
    print(f"[ClamAV] {text[:200]}", file=sys.stderr, flush=True)
    return {"stand": "fehler"}


class Dienst(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def antwort(self, status: int, inhalt: dict[str, object]) -> None:
        roh = json.dumps(inhalt).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def do_GET(self) -> None:
        if self.path != "/bereit":
            self.antwort(404, {"stand": "unbekannt"})
        elif not _FERTIG.wait(LADEN):
            self.antwort(503, {"stand": "laedt"})
        else:
            self.antwort(200, {"stand": "bereit", "version": frage(b"VERSION")})

    def do_POST(self) -> None:
        self.close_connection = True
        try:
            laenge = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            laenge = -1
        if self.path != "/pruefen" or not 0 < laenge <= GROESSTE:
            self.antwort(400, {"stand": "fehler"})
            return
        if not _FERTIG.wait(LADEN):
            self.antwort(503, {"stand": "laedt"})
            return
        try:
            self.antwort(200, pruefen(self.rfile, laenge))
        except OSError as exc:
            print(f"[ClamAV] {type(exc).__name__}", file=sys.stderr, flush=True)
            self.antwort(502, {"stand": "fehler"})


if __name__ == "__main__":
    threading.Thread(target=starten, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "80"))), Dienst).serve_forever()
