"""ClamAV als kleiner Dienst: nimmt eine Datei an und sagt, ob ein bekannter Virus darin ist.

Nur Drive erreicht ihn (interner Dienst bei Vercel). ClamAV liest fremde, vielleicht boesartige
Dateien und koennte dabei selbst eine Luecke haben. Darum wirft der Dienst beim Start alle
Geheimnisse weg, die Vercel jedem Dienst im Projekt mitgibt (``saubere_umgebung``), laeuft ohne
besondere Rechte und legt nichts ab. Er kennt weder Namen noch Schluessel noch den Speicher.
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
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

#: Nur das bleibt uebrig. Schluessel und Zugang zum Speicher gehoeren nicht dazu.
BEHALTEN = ("PATH", "HOME", "TZ", "PORT", "PRUEFSTOFF_URL", "SSL_CERT_FILE", "CURL_CA_BUNDLE",
            "CLAMD_SOCKEL", "CLAMD_CONF", "FRESHCLAM_CONF", "CLAMAV_DATEN")
HIER = os.path.dirname(os.path.abspath(__file__))
# Im Container gibt es nur diesen einen Nutzer -- niemand kann ihm in /tmp etwas unterschieben.
SOCKEL = os.environ.get("CLAMD_SOCKEL", "/tmp/clamd.sock")  # noqa: S108  # nosec B108
EINSTELLUNG = os.environ.get("CLAMD_CONF", os.path.join(HIER, "clamd.conf"))
AKTUALISIEREN = os.environ.get("FRESHCLAM_CONF", os.path.join(HIER, "freshclam.conf"))
DATEN = os.environ.get("CLAMAV_DATEN", "/var/lib/clamav")
#: Der Dienst, bei dem grosse Dateien abzuholen sind (Vercel laesst je Anfrage nur 4,5 MB durch).
PRUEFSTOFF = os.environ.get("PRUEFSTOFF_URL", "").rstrip("/")
GROESSTE = 100_000_000
STUECK = 256 * 1024
#: So lange darf das Laden der Signaturen dauern (sonst rund 11 Sekunden).
LADEN = 75
#: Aeltere Signaturen holt der Dienst beim Start nach.
ZU_ALT = 3 * 86_400


def saubere_umgebung(umgebung: dict[str, str]) -> dict[str, str]:
    return {**{k: umgebung[k] for k in BEHALTEN if k in umgebung}, "DIENST_SAUBER": "1"}


def melden(text: str) -> None:
    print(f"[ClamAV] {text}", file=sys.stderr, flush=True)


def verbinden() -> socket.socket:
    """Eine Verbindung zu clamd. Er nimmt erst an, wenn seine Signaturen geladen sind -- startet er
    gerade (noch einmal), wartet sie so lange."""
    ende = time.monotonic() + LADEN
    while True:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(100)
        try:
            s.connect(SOCKEL)
            return s
        except OSError:
            s.close()
            if time.monotonic() > ende:
                raise
            time.sleep(0.3)


def frage(befehl: bytes) -> str:
    with verbinden() as s:
        s.sendall(b"z" + befehl + b"\0")
        return s.recv(4096).rstrip(b"\0\n").decode("utf-8", "replace")


def alter() -> float:
    zeiten = [os.path.getmtime(os.path.join(DATEN, n)) for n in ("daily.cvd", "daily.cld")
              if os.path.exists(os.path.join(DATEN, n))]
    return time.time() - max(zeiten, default=0)


def signaturen_holen() -> None:
    """Holt nur nach, was seit dem Bauen dazukam. Klappt es nicht, gelten die alten weiter."""
    try:
        ergebnis = subprocess.run(["freshclam", "--config-file=" + AKTUALISIEREN, "--quiet"],
                                  timeout=30, check=False, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        melden(f"Signaturen aktualisiert (Ergebnis {ergebnis.returncode}).")
    except (OSError, subprocess.TimeoutExpired) as exc:
        melden(f"Neue Signaturen kamen nicht an: {type(exc).__name__}. Es gelten die alten.")


def betreiben() -> None:
    """Haelt clamd am Laufen. Laeuft neben dem Web-Dienst."""
    if alter() > ZU_ALT:
        signaturen_holen()
    while True:
        subprocess.run(["clamd", "--config-file", EINSTELLUNG], check=False)
        melden("clamd ist beendet und startet neu.")
        time.sleep(1)


def pruefen(quelle: Any, laenge: int) -> dict[str, str]:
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
    if text == "stream: OK":
        return {"stand": "sauber"}
    fund = re.fullmatch(r"stream: (.+) FOUND", text)
    if fund:
        return {"stand": "fund", "name": fund[1][:120]}
    melden(text[:200] or "clamd gab keine Antwort.")
    return {"stand": "fehler"}


def abholen(auftrag: Any) -> dict[str, str]:
    """Holt eine grosse Datei ab und prueft sie dabei."""
    marke, laenge = str(auftrag["marke"]), int(auftrag["groesse"])
    if not re.fullmatch(r"[A-Za-z0-9_.-]{20,4000}", marke) or not 0 < laenge <= GROESSTE:
        raise ValueError("Dieser Auftrag passt nicht.")
    anfrage = urllib.request.Request(PRUEFSTOFF + "/pruefstoff", headers={"X-Marke": marke})
    # Die Adresse kommt nur aus der Umgebung (Vercel setzt sie), nie aus dem Auftrag.
    with urllib.request.urlopen(anfrage, timeout=60) as quelle:  # nosec B310
        return pruefen(quelle, laenge)


class Dienst(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, format: str, *args: object) -> None:
        return

    def antwort(self, status: int, inhalt: dict[str, str]) -> None:
        roh = json.dumps(inhalt).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def do_GET(self) -> None:
        if self.path != "/bereit":
            self.antwort(404, {"stand": "unbekannt"})
            return
        try:
            version = frage(b"VERSION")
        except OSError:
            version = ""
        self.antwort(200 if version else 503, {"stand": "bereit" if version else "laedt",
                                               "version": version})

    def do_POST(self) -> None:
        self.close_connection = True
        try:
            laenge = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            laenge = -1
        if self.path != "/pruefen" or not 0 < laenge <= GROESSTE:
            self.antwort(400, {"stand": "fehler"})
            return
        try:
            if self.headers.get("Content-Type") == "application/json":
                ergebnis = abholen(json.loads(self.rfile.read(min(laenge, 8192))))
            else:
                ergebnis = pruefen(self.rfile, laenge)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            melden(type(exc).__name__)
            ergebnis = {"stand": "fehler"}
        self.antwort(200 if ergebnis["stand"] != "fehler" else 502, ergebnis)


def main() -> None:
    if os.environ.get("DIENST_SAUBER") != "1":
        # Neu starten statt nur loeschen: So steht nichts mehr in /proc/<pid>/environ.
        os.execve(sys.executable, [sys.executable, os.path.abspath(__file__)],
                  saubere_umgebung(dict(os.environ)))
    threading.Thread(target=betreiben, daemon=True).start()
    # Im Container muss der Dienst an allen Schnittstellen lauschen. Von aussen fuehrt kein Weg hin.
    ueberall = "0.0.0.0"  # nosec B104
    ThreadingHTTPServer((ueberall, int(os.environ.get("PORT", "80"))), Dienst).serve_forever()


if __name__ == "__main__":
    main()
