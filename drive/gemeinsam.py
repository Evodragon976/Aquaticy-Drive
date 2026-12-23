"""Was alle Module brauchen: Meldungen, Zahlen aus der Umgebung und der Ort im Speicher."""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Any

Stand = dict[str, Any]
TAG = 86_400


class Fehler(ValueError):
    """Eine Meldung fuer den Menschen vor dem Bildschirm."""

    def __init__(self, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.status = status


def wurzel() -> str:
    """Vorschau-Fassungen bei Vercel fassen die echten Dateien nie an."""
    umgebung = os.environ.get("VERCEL_ENV", "production")
    return "drive/" if umgebung == "production" else "drive-vorschau/"


def adresse() -> str:
    """Die Adresse, unter der alle Drive erreichen. Leer: die, die gerade im Browser steht.

    Vercel gibt jeder Fassung noch weitere Adressen und verlangt dort eine Anmeldung bei Vercel.
    Wer Drive ueber so eine Adresse oeffnet, soll trotzdem Links verschicken, die alle aufbekommen.
    """
    name = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
    # In Vorschau-Fassungen steht die Variable auch. Deren Links kennt die echte Fassung nicht.
    if os.environ.get("VERCEL_ENV") != "production" or not re.fullmatch(r"[a-z0-9.-]+", name):
        return ""
    return "https://" + name


def zahl(name: str, vorgabe: int, kleinste: int, groesste: int) -> int:
    """Eine ganze Zahl aus der Umgebung. Unsinn zaehlt wie nicht gesetzt."""
    try:
        wert = int(os.environ.get(name, "").strip() or vorgabe)
    except ValueError:
        wert = vorgabe
    return max(kleinste, min(wert, groesste))


class Bremse:
    """Hoechstens so viele Versuche je Schluessel (Adresse, Konto) in einem Zeitfenster.

    Gilt je Instanz: Es bremst Ausprobieren und Dauerfeuer, ist aber keine harte Grenze. Die
    harten Grenzen stehen im Haushalt.
    """

    def __init__(self, versuche: int, sekunden: int,
                 text: str = "Zu viele Versuche. Warte eine Viertelstunde.") -> None:
        self.versuche, self.sekunden, self.text = versuche, sekunden, text
        self._zeiten: OrderedDict[str, deque[float]] = OrderedDict()
        self._sperre = threading.Lock()

    def pruefen(self, wer: str) -> None:
        with self._sperre:
            zeiten = self._zeiten.get(wer)
            while zeiten and zeiten[0] < time.monotonic() - self.sekunden:
                zeiten.popleft()
            if zeiten and len(zeiten) >= self.versuche:
                raise Fehler(self.text, 429)

    def zaehlen(self, wer: str) -> None:
        with self._sperre:
            self._zeiten.setdefault(wer, deque()).append(time.monotonic())
            self._zeiten.move_to_end(wer)
            while len(self._zeiten) > 5000:
                self._zeiten.popitem(last=False)

    def zugriff(self, wer: str) -> None:
        """Pruefen und gleich mitzaehlen."""
        self.pruefen(wer)
        self.zaehlen(wer)

    def vergessen(self, wer: str) -> None:
        with self._sperre:
            self._zeiten.pop(wer, None)
