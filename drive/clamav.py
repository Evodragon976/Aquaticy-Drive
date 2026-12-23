"""ClamAV: der Virenscanner. Er laeuft als eigener, interner Dienst (Ordner ``clamav/``).

Der Dienst bekommt keinen Schluessel und keinen Zugang zum Speicher. Kleine Dateien schickt Drive
direkt; Vercel laesst je Anfrage aber nur 4,5 MB durch. Groessere holt sich der Dienst deshalb bei
``pruefstoff`` ab -- mit einer Marke, die nur fuer diese eine Datei und nur fuenf Minuten gilt.

Ist der Dienst nicht erreichbar, heisst das Ergebnis "offen", nie "sauber".
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from datetime import datetime
from typing import Any

import httpx

from drive import krypto

DIREKT = 4_000_000
#: So lange wartet Drive insgesamt auf ein Ergebnis (die Funktion darf 300 Sekunden laufen).
GEDULD = 200.0
#: So lange laeuft der Dienst nach der letzten Anfrage sicher noch.
WACH = 60.0
#: Pausen vor den Versuchen. Startet der Container gerade, lehnt er in den ersten Sekunden ab.
PAUSEN = (0.0, 1.0, 2.0, 4.0)

_client: httpx.Client | None = None
_wach_seit = -WACH
_signaturen = ""


def _basis() -> str:
    return os.environ.get("CLAMAV_URL", "").strip().rstrip("/")


def an() -> bool:
    """Gehoert ClamAV hier dazu? Bei Vercel immer -- fehlt es dort, gilt es als nicht erreichbar."""
    return bool(_basis() or os.environ.get("VERCEL"))


def _verbindung() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(timeout=httpx.Timeout(100, connect=10), follow_redirects=False)
    return _client


def _bereit(ende: float) -> bool:
    """Wartet, bis der Dienst seine Signaturen geladen hat (nach einer Pause rund 15 Sekunden)."""
    global _wach_seit, _signaturen
    if time.monotonic() - _wach_seit < WACH:
        return True
    antwort = _verbindung().get(_basis() + "/bereit", timeout=max(1.0, ende - time.monotonic()))
    if antwort.status_code != 200:
        return False
    _signaturen = _tag_der_signaturen(str(antwort.json().get("version", "")))
    _wach_seit = time.monotonic()
    return True


def _tag_der_signaturen(version: str) -> str:
    """„ClamAV 1.5.5/28219/Tue Dec 22 06:27:30 2026“ -> „2026-12-22“."""
    treffer = re.fullmatch(r"ClamAV [^/]{1,30}/\d+/(.{20,30})", version.strip())
    try:
        return (datetime.strptime(" ".join(treffer[1].split()), "%a %b %d %H:%M:%S %Y")
                .strftime("%Y-%m-%d")) if treffer else ""
    except ValueError:
        return ""


def wecken() -> None:
    """Startet den Dienst schon beim Hochladen, damit das Pruefen danach nicht warten muss."""
    if not _basis() or time.monotonic() - _wach_seit < WACH:
        return

    def rufen() -> None:
        with contextlib.suppress(httpx.HTTPError, ValueError):
            _bereit(time.monotonic() + 60)
    threading.Thread(target=rufen, daemon=True).start()


def kosten(groesse: int) -> tuple[int, int]:
    """Lesezugriffe und Bytes fuer eine Pruefung: Grosse Dateien holt sich der Dienst selbst."""
    if not _basis():
        return 0, 0
    return (0, groesse) if groesse <= DIREKT else (groesse // DIREKT + 1, 2 * groesse)


def pruefen(kennung: str, datei: dict[str, Any], daten: bytes) -> tuple[str, str, str]:
    """Returns: (Ergebnis, Name des Virus, Tag der Signaturen). Ergebnis: sauber, fund, offen."""
    global _wach_seit
    ende = time.monotonic() + GEDULD
    absagen = 0
    for pause in PAUSEN:
        # Zwei klare Absagen reichen: Dann liegt es an der Datei, nicht am Start.
        if not _basis() or absagen >= 2 or time.monotonic() + pause > ende - 5:
            break
        time.sleep(pause)
        try:
            ergebnis = _fragen(kennung, datei, daten, ende) if _bereit(ende) else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            _wach_seit = -WACH  # Vielleicht hat Vercel ihn gerade beendet: noch einmal wecken.
            continue
        if ergebnis:
            _wach_seit = time.monotonic()
            return (*ergebnis, _signaturen)
        absagen += 1
        _wach_seit = -WACH
    return "offen", "", ""


def _fragen(kennung: str, datei: dict[str, Any], daten: bytes,
            ende: float) -> tuple[str, str] | None:
    warten = max(1.0, ende - time.monotonic())
    if len(daten) <= DIREKT:
        antwort = _verbindung().post(_basis() + "/pruefen", content=daten, timeout=warten,
                                     headers={"Content-Type": "application/octet-stream"})
    else:
        marke = krypto.marke("pruefstoff", {"id": kennung, "g": len(daten), "p": datei["pruef"]},
                             300)
        antwort = _verbindung().post(_basis() + "/pruefen", timeout=warten,
                                     json={"marke": marke, "groesse": len(daten)})
    if antwort.status_code != 200:
        return None
    angaben = antwort.json()
    if angaben["stand"] == "sauber":
        return "sauber", ""
    if angaben["stand"] == "fund":
        name = re.sub(r"[^\w.:/ -]", "", str(angaben.get("name") or ""))[:80]
        return "fund", name or "unbekannt"
    return None
