"""Ein Konto fuer alle eigenen Geraete: einrichten, anmelden, abmelden, Passwort aendern.

Wer die Adresse kennt, kann damit noch nichts: Das Konto legt nur an, wer den Einrichtungscode
(``DRIVE_SETUP_CODE``) hat, und danach gibt es kein zweites.
"""

from __future__ import annotations

import base64
import os
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Any

from drive import krypto
from drive.ablage import Fehler, Stand, aendern

SITZUNG = 60 * 86_400
KEKS = "__Host-drive"
MIN_PASSWORT = 10
_ZU_LEICHT = ("passwort", "password", "aquaticy", "123456", "qwertz", "qwerty", "abcdef")


class Bremse:
    """Hoechstens so viele Fehlversuche je Adresse in einem Zeitfenster (je Instanz)."""

    def __init__(self, versuche: int, sekunden: int) -> None:
        self.versuche, self.sekunden = versuche, sekunden
        self._zeiten: OrderedDict[str, deque[float]] = OrderedDict()
        self._sperre = threading.Lock()

    def pruefen(self, wer: str) -> None:
        with self._sperre:
            zeiten = self._zeiten.get(wer)
            while zeiten and zeiten[0] < time.monotonic() - self.sekunden:
                zeiten.popleft()
            if zeiten and len(zeiten) >= self.versuche:
                raise Fehler("Zu viele Versuche. Warte eine Viertelstunde.", 429)

    def fehlversuch(self, wer: str) -> None:
        with self._sperre:
            self._zeiten.setdefault(wer, deque()).append(time.monotonic())
            self._zeiten.move_to_end(wer)
            while len(self._zeiten) > 5000:
                self._zeiten.popitem(last=False)

    def vergessen(self, wer: str) -> None:
        with self._sperre:
            self._zeiten.pop(wer, None)


BREMSE = Bremse(8, 15 * 60)
#: Zwei teure Passwort-Pruefungen gleichzeitig reichen -- mehr kosten nur Arbeitsspeicher.
_RECHNEN = threading.BoundedSemaphore(2)


def _hash(passwort: str, salz: bytes) -> str:
    with _RECHNEN:
        return base64.b64encode(krypto.passwort_hash(passwort, salz)).decode("ascii")


def _passwort_pruefen(passwort: Any, name: str) -> str:
    text = str(passwort or "")
    if len(text) < MIN_PASSWORT:
        raise Fehler(f"Das Passwort braucht mindestens {MIN_PASSWORT} Zeichen.")
    if len(text) > 200:
        raise Fehler("Das Passwort ist zu lang (höchstens 200 Zeichen).")
    klein = text.casefold()
    if (len(set(klein)) < 5 or klein.isdigit() or name.casefold() == klein
            or any(klein.strip("0123456789!?.") == w for w in _ZU_LEICHT)):
        raise Fehler("Dieses Passwort ist zu leicht zu erraten.")
    return text


def _neu(name: str, passwort: str) -> dict[str, Any]:
    salz = secrets.token_bytes(16)
    return {"name": name, "salz": base64.b64encode(salz).decode("ascii"),
            "hash": _hash(passwort, salz), "epoche": secrets.token_hex(8)}


def einrichten(code: Any, name: Any, passwort: Any, wer: str) -> str:
    """Legt das eine Konto an. Returns: die Sitzung."""
    BREMSE.pruefen(wer)
    soll = os.environ.get("DRIVE_SETUP_CODE", "").strip()
    if len(soll) < 8:
        raise Fehler("Der Einrichtungscode fehlt auf dem Server (DRIVE_SETUP_CODE).", 503)
    if not krypto.gleich(str(code or "").strip(), soll):
        BREMSE.fehlversuch(wer)
        raise Fehler("Der Einrichtungscode stimmt nicht.", 403)
    wie = " ".join(str(name or "").split())
    if not 2 <= len(wie) <= 40 or not wie.isprintable():
        raise Fehler("Der Name braucht 2 bis 40 Zeichen.")
    konto = _neu(wie, _passwort_pruefen(passwort, wie))

    def tun(stand: Stand) -> None:
        if stand["konto"]:
            raise Fehler("Das Konto gibt es schon. Melde dich an.", 409)
        stand["konto"] = konto
    aendern(tun)
    return _sitzung(konto)


def _sitzung(konto: dict[str, Any]) -> str:
    return krypto.marke("sitzung", {"e": konto["epoche"]}, SITZUNG)


def _stimmt(konto: dict[str, Any], passwort: Any) -> bool:
    return krypto.gleich(_hash(str(passwort or "")[:200], base64.b64decode(konto["salz"])),
                         konto["hash"])


def anmelden(stand: Stand, name: Any, passwort: Any, wer: str) -> str:
    BREMSE.pruefen(wer)
    konto = stand["konto"]
    if not konto:
        raise Fehler("Es gibt noch kein Konto. Richte zuerst eins ein.", 409)
    # Immer beides pruefen: Die Antwortzeit verraet so nicht, ob der Name stimmt.
    richtig = _stimmt(konto, passwort)
    if not (krypto.gleich(" ".join(str(name or "").split()).casefold(),
                          konto["name"].casefold()) and richtig):
        BREMSE.fehlversuch(wer)
        raise Fehler("Name oder Passwort stimmt nicht.", 401)
    BREMSE.vergessen(wer)
    return _sitzung(konto)


def angemeldet(stand: Stand, marke: str) -> bool:
    if not marke or not stand["konto"]:
        return False
    try:
        inhalt = krypto.marke_lesen("sitzung", marke)
    except krypto.KryptoFehler:
        return False
    return krypto.gleich(str(inhalt.get("e", "")), stand["konto"]["epoche"])


def ueberall_abmelden() -> str:
    """Alle Geraete abmelden. Returns: eine neue Sitzung fuer dieses hier."""
    def tun(stand: Stand) -> str:
        stand["konto"]["epoche"] = secrets.token_hex(8)
        return _sitzung(stand["konto"])
    return aendern(tun)


def passwort_aendern(stand: Stand, alt: Any, neu: Any, wer: str) -> str:
    BREMSE.pruefen(wer)
    name = stand["konto"]["name"]
    if not _stimmt(stand["konto"], alt):
        BREMSE.fehlversuch(wer)
        raise Fehler("Das bisherige Passwort stimmt nicht.", 403)
    konto = _neu(name, _passwort_pruefen(neu, name))

    def tun(stand: Stand) -> None:
        stand["konto"] = konto
    aendern(tun)
    return _sitzung(konto)
