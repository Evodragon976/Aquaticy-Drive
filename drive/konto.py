"""Konten: neu anlegen, anmelden, abmelden, Passwort aendern, loeschen.

Jeder kann sich ein Konto anlegen und sieht danach nur die eigenen Dateien. Es braucht keine
E-Mail-Adresse -- darum laesst sich ein vergessenes Passwort auch nicht zuruecksetzen.
"""

from __future__ import annotations

import base64
import secrets
import threading
from typing import Any

from drive import haushalt, krypto
from drive.ablage import aendern, anlegen, konto_loeschen, laden, leer, nachsehen, nebenbei
from drive.gemeinsam import Bremse, Fehler, Stand

SITZUNG = 60 * 86_400
KEKS = "__Host-drive"
MIN_PASSWORT = 10
_ZU_LEICHT = ("passwort", "password", "aquaticy", "123456", "qwertz", "qwerty", "abcdef")

#: Fehlversuche je Adresse und je Name -- so hilft es auch nicht, die Adresse zu wechseln.
BREMSE = Bremse(8, 15 * 60)
BREMSE_NAME = Bremse(40, 15 * 60)
#: Neue Konten je Adresse.
BREMSE_NEU = Bremse(5, 3600, "Von hier kamen gerade viele neue Konten. Warte eine Stunde.")
#: Zwei teure Passwort-Pruefungen gleichzeitig reichen -- mehr kosten nur Arbeitsspeicher.
_RECHNEN = threading.BoundedSemaphore(2)


def hash_von(passwort: str, salz: bytes) -> str:
    with _RECHNEN:
        return base64.b64encode(krypto.passwort_hash(passwort, salz)).decode("ascii")


def schloss(passwort: str) -> dict[str, str]:
    """Salz und Hash -- fuer Konten und fuer Links mit Passwort."""
    salz = secrets.token_bytes(16)
    return {"salz": base64.b64encode(salz).decode("ascii"), "hash": hash_von(passwort, salz)}


def stimmt(schloss_: dict[str, Any], passwort: Any) -> bool:
    return krypto.gleich(hash_von(str(passwort or "")[:200], base64.b64decode(schloss_["salz"])),
                         schloss_["hash"])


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
    return {"name": name, **schloss(passwort), "epoche": secrets.token_hex(8)}


def registrieren(name: Any, passwort: Any, ip: str) -> str:
    """Legt ein Konto an. Returns: die Sitzung."""
    BREMSE_NEU.pruefen(ip)
    wie = " ".join(str(name or "").split())
    if not 2 <= len(wie) <= 40 or not wie.isprintable():
        raise Fehler("Der Name braucht 2 bis 40 Zeichen.")
    geheim = _passwort_pruefen(passwort, wie)
    haushalt.eintragen_pruefen(haushalt.laden(frisch=False)[0], wie)
    BREMSE_NEU.zaehlen(ip)
    wer = secrets.token_hex(6)
    stand = leer()
    stand["konto"] = _neu(wie, geheim)
    # Erst das leere Verzeichnis, dann der Eintrag. War jemand mit demselben Namen schneller,
    # bleibt nur ein leerer Rest, den die Nacht wegraeumt.
    anlegen(wer, stand)
    haushalt.eintragen(wer, wie)
    return _sitzung(wer, stand["konto"])


def _sitzung(wer: str, konto: dict[str, Any]) -> str:
    return krypto.marke("sitzung", {"k": wer, "e": konto["epoche"]}, SITZUNG)


#: Zum Rechnen, wenn es den Namen gar nicht gibt: Die Antwort dauert dann genauso lange.
_NIEMAND = {"salz": base64.b64encode(b"niemand-niemand!").decode("ascii"), "hash": ""}


def _suchen(name: str, *, frisch: bool) -> tuple[str, dict[str, Any] | None]:
    wer = haushalt.finden(haushalt.laden(frisch=frisch)[0], name) if name else ""
    if not wer:
        return "", None
    # Zum Vergleichen reicht irgendein Stand. Passt es nicht, schaut ``anmelden`` genau nach.
    stand = laden(wer)[0] if frisch else nebenbei(wer, float("inf"))
    return wer, dict(stand["konto"])


def anmelden(name: Any, passwort: Any, ip: str) -> str:
    """Returns: die Sitzung. Wer nur raet, kostet keinen Zugriff auf den Speicher."""
    wie = haushalt.schluessel(str(name or "")[:200])
    BREMSE.pruefen(ip)
    BREMSE_NAME.pruefen(wie)
    wer, konto = _suchen(wie, frisch=False)
    passt = stimmt(konto or _NIEMAND, passwort)
    if not (konto and passt) and wie and haushalt.darf_frisch():
        # Vielleicht ist das Konto oder das Passwort keine Minute alt. Dann einmal genau.
        wer, neu = _suchen(wie, frisch=True)
        if neu and (not konto or neu["hash"] != konto["hash"]):
            konto, passt = neu, stimmt(neu, passwort)
    if not konto or not passt:
        BREMSE.zaehlen(ip)
        BREMSE_NAME.zaehlen(wie)
        raise Fehler("Name oder Passwort stimmt nicht.", 401)
    BREMSE.vergessen(ip)
    return _sitzung(wer, konto)


def angemeldet(marke: str, wie: str = "") -> tuple[str, Stand] | None:
    """Wem gehoert diese Sitzung? Returns: Konto und Verzeichnis, sonst None.

    Eine falsche oder fehlende Marke kostet keinen Zugriff auf den Speicher. *wie*: "frisch" liest
    das Verzeichnis neu, "nebenbei" nimmt den Zwischenspeicher von Vercel. Sonst reicht eins, das
    hoechstens ein paar Sekunden alt ist.
    """
    if not marke:
        return None
    try:
        inhalt = krypto.marke_lesen("sitzung", marke)
    except krypto.KryptoFehler:
        return None
    wer, epoche = str(inhalt.get("k") or ""), str(inhalt.get("e") or "")

    def tun(stand: Stand) -> Stand:
        if not krypto.gleich(epoche, stand["konto"]["epoche"]):
            raise Fehler("Melde dich noch einmal an.", 401)
        return stand
    try:
        if wie == "frisch":
            return wer, tun(laden(wer)[0])
        return wer, tun(nebenbei(wer)) if wie == "nebenbei" else nachsehen(wer, tun)
    except Fehler as exc:
        if exc.status == 401:
            return None
        raise


def ueberall_abmelden(wer: str) -> None:
    def tun(stand: Stand) -> None:
        stand["konto"]["epoche"] = secrets.token_hex(8)
    aendern(wer, tun, frei=True)


def _bestaetigen(wer: str, passwort: Any, ip: str) -> dict[str, Any]:
    """Vor folgenreichen Schritten noch einmal das Passwort."""
    BREMSE.pruefen(ip)
    konto: dict[str, Any] = laden(wer)[0]["konto"]
    if not stimmt(konto, passwort):
        BREMSE.zaehlen(ip)
        raise Fehler("Das Passwort stimmt nicht.", 403)
    return konto


def passwort_aendern(wer: str, alt: Any, neu: Any, ip: str) -> str:
    bisher = _bestaetigen(wer, alt, ip)
    konto = _neu(bisher["name"], _passwort_pruefen(neu, bisher["name"]))

    def tun(stand: Stand) -> None:
        if stand["konto"]["hash"] not in (bisher["hash"], konto["hash"]):
            raise Fehler("Das Passwort wurde gerade auf einem anderen Gerät geändert.", 409)
        stand["konto"] = konto
    aendern(wer, tun, frei=True)
    return _sitzung(wer, konto)


def loeschen(wer: str, passwort: Any, ip: str) -> None:
    _bestaetigen(wer, passwort, ip)
    konto_loeschen(wer)
