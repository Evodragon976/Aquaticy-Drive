"""Dateien per Link teilen: wer den Link hat, kann genau diese Dateien herunterladen.

Der Link endet auf ``#<Marke>``. Alles hinter ``#`` schickt der Browser nie an einen Server -- es
steht also in keinem Protokoll. Die Marke besteht aus Konto, 128 Bit Zufall und einer Unterschrift;
geratene Marken fallen auf, ohne dass Drive dafuer im Speicher nachsieht.

Ein Link gilt hoechstens 30 Tage und fuer eine feste Zahl von Downloads. Mit Passwort geht er erst
nach dem Passwort auf. Teilen laesst sich nur, was Ai-guard und ClamAV fuer sauber halten.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import secrets
import threading
import time
from collections import OrderedDict
from typing import Any

from drive import ablage, krypto
from drive.gemeinsam import TAG, Bremse, Fehler, Stand
from drive.konto import schloss, stimmt

TAGE = (1, 7, 30)
MAL = (1, 5, 20, 100)
MAX_LINKS = 50
MAX_DATEIEN = 20
MIN_PASSWORT = 6
#: So lange gilt die Adresse, mit der der Browser eine Datei dann wirklich holt. Sie liefert die
#: Datei hoechstens dreimal aus: Das reicht, um einen abgebrochenen Download fortzusetzen.
HOLEN = 30 * 60
HOLEN_MAL = 3

_BESUCH = Bremse(120, 600, "Zu viele Zugriffe. Warte ein paar Minuten.")
_RATEN = Bremse(8, 15 * 60)
_RATEN_LINK = Bremse(60, 15 * 60)

_WEG = "Diesen Link gibt es nicht mehr. Frag die Person, von der du ihn hast."
PAUSE = "Dieser Link ist gerade nicht erreichbar. Frag die Person, von der du ihn hast."


# -- Marken ---------------------------------------------------------------------------------------

def _unterschrift(roh: bytes) -> bytes:
    return hmac.digest(krypto.schluessel("link"), roh, "sha256")[:8]


def marke(wer: str, kennung: str) -> str:
    """40 Zeichen: Konto (6 Byte), Kennung (16 Byte), Unterschrift (8 Byte)."""
    roh = bytes.fromhex(wer) + bytes.fromhex(kennung)
    return base64.urlsafe_b64encode(roh + _unterschrift(roh)).decode("ascii")


def _marke_lesen(text: Any) -> tuple[str, str]:
    try:
        alles = base64.b64decode(str(text or "")[:100].encode("ascii"), altchars=b"-_",
                                 validate=True)
    except (UnicodeError, binascii.Error, ValueError) as exc:
        raise Fehler(_WEG, 404) from exc
    roh, unterschrift = alles[:22], alles[22:]
    if len(alles) != 30 or not hmac.compare_digest(_unterschrift(roh), unterschrift):
        raise Fehler(_WEG, 404)
    return roh[:6].hex(), roh[6:].hex()


# -- Fuer die Person, der die Dateien gehoeren ----------------------------------------------------

def anlegen(wer: str, ids: Any, tage: Any, mal: Any, passwort: Any) -> str:
    """Macht einen Link. Returns: die Marke fuer die Adresse."""
    if (not isinstance(ids, list) or not 1 <= len(ids) <= MAX_DATEIEN
            or any(not isinstance(i, str) for i in ids)):
        raise Fehler(f"Wähle 1 bis {MAX_DATEIEN} Dateien aus.")
    if type(tage) is not int or tage not in TAGE or type(mal) is not int or mal not in MAL:
        raise Fehler("Diese Einstellung gibt es nicht.")
    text = str(passwort or "")
    if text and not MIN_PASSWORT <= len(text) <= 200:
        raise Fehler(f"Das Passwort für den Link braucht mindestens {MIN_PASSWORT} Zeichen.")
    kennung = secrets.token_hex(16)
    jetzt = int(time.time())
    link: dict[str, Any] = {
        "dateien": list(dict.fromkeys(ids)), "seit": jetzt, "bis": jetzt + tage * TAG,
        "mal": mal, "zahl": 0, "schloss": schloss(text) if text else None}

    def tun(stand: Stand) -> None:
        if kennung in stand["links"]:
            return
        for i in link["dateien"]:
            datei = stand["dateien"].get(i)
            if not datei:
                raise Fehler("Diese Datei gibt es nicht mehr.", 404)
            if not ablage.teilbar(datei):
                raise Fehler(f"„{datei['name']}“ lässt sich nicht teilen: Ai-guard hat sie noch "
                             "nicht fertig geprüft oder rät zur Vorsicht.", 409)
        if len(stand["links"]) >= MAX_LINKS:
            raise Fehler("Mehr Links gehen nicht. Lösch erst einen alten.", 409)
        stand["links"][kennung] = link
    ablage.aendern(wer, tun)
    return marke(wer, kennung)


def loeschen(wer: str, kennung: Any) -> None:
    def tun(stand: Stand) -> None:
        if stand["links"].pop(str(kennung), None) is None:
            raise Fehler("Diesen Link gibt es nicht mehr.", 404)
    ablage.aendern(wer, tun, frei=True)


def ansicht(wer: str, stand: Stand) -> list[dict[str, Any]]:
    """Die eigenen Links, die neuesten zuerst."""
    jetzt = time.time()
    return sorted(({"id": k, "marke": marke(wer, k), "dateien": e["dateien"], "bis": e["bis"],
                    "zahl": e["zahl"], "hoechstens": _hoechstens(e), "seit": e["seit"],
                    "passwort": bool(e["schloss"])}
                   for k, e in stand.get("links", {}).items() if e["bis"] > jetzt),
                  key=lambda e: -int(e["seit"]))


def _hoechstens(link: dict[str, Any]) -> int:
    return int(link["mal"]) * len(link["dateien"])


# -- Fuer alle, die den Link haben ----------------------------------------------------------------

def _gueltig(stand: Stand, kennung: str) -> dict[str, Any]:
    link = stand.get("links", {}).get(kennung)
    if not link or link["bis"] < time.time():
        raise Fehler(_WEG, 404)
    return dict(link)


def _finden(text: Any, ip: str) -> tuple[str, str, Stand, dict[str, Any]]:
    _BESUCH.zugriff(ip)
    wer, kennung = _marke_lesen(text)

    def tun(stand: Stand) -> tuple[str, str, Stand, dict[str, Any]]:
        return wer, kennung, stand, _gueltig(stand, kennung)
    try:
        return ablage.nachsehen(wer, tun, fremd=True)
    except Fehler as exc:  # Auch ein geloeschtes Konto heisst hier nur: Den Link gibt es nicht.
        raise Fehler(PAUSE if exc.status == 429 else _WEG, 404) from exc


def _ausweis(kennung: str, link: dict[str, Any]) -> dict[str, str]:
    return {"l": kennung, "h": str(link["schloss"]["hash"])[:16]}


def _aufgeschlossen(kennung: str, link: dict[str, Any], ausweis: Any) -> bool:
    if not link["schloss"]:
        return True
    try:
        angaben = krypto.marke_lesen("linkausweis", str(ausweis or ""))
    except krypto.KryptoFehler:
        return False
    return {k: angaben.get(k) for k in ("l", "h")} == _ausweis(kennung, link)


def _zeigbar(stand: Stand, link: dict[str, Any]) -> list[tuple[int, str, dict[str, Any]]]:
    return [(nr, i, stand["dateien"][i]) for nr, i in enumerate(link["dateien"])
            if i in stand["dateien"] and ablage.teilbar(stand["dateien"][i])]


def oeffnen(text: Any, passwort: Any, ausweis: Any, ip: str) -> dict[str, Any]:
    """Was der Link zeigt. Mit Passwort zuerst nur, dass eins noetig ist."""
    wer, kennung, stand, link = _finden(text, ip)
    if not _aufgeschlossen(kennung, link, ausweis):
        if not passwort:
            return {"passwort": True}
        _RATEN.pruefen(ip + kennung)
        _RATEN_LINK.pruefen(kennung)
        if not stimmt(link["schloss"], passwort):
            _RATEN.zaehlen(ip + kennung)
            _RATEN_LINK.zaehlen(kennung)
            raise Fehler("Das Passwort stimmt nicht.", 403)
        ausweis = krypto.marke("linkausweis", _ausweis(kennung, link), 3600)
    dateien = [{"nr": nr, "name": d["name"], "groesse": d["groesse"], "art": d["art"],
                "bild": _karte("linkbild", wer, kennung, i) if d.get("vorschau") else ""}
               for nr, i, d in _zeigbar(stand, link)]
    return {"passwort": False, "ausweis": ausweis if link["schloss"] else "", "bis": link["bis"],
            "uebrig": max(0, _hoechstens(link) - link["zahl"]), "dateien": dateien}


def _karte(zweck: str, wer: str, kennung: str, datei: str) -> str:
    return krypto.marke(zweck, {"k": wer, "l": kennung, "d": datei}, HOLEN)


def _noch_frei(link: dict[str, Any]) -> None:
    if link["zahl"] >= _hoechstens(link):
        raise Fehler("Dieser Link ist aufgebraucht. Frag die Person, von der du ihn hast.", 410)


def holen(text: Any, nr: Any, ausweis: Any, ip: str) -> str:
    """Zaehlt einen Download. Returns: die Karte, mit der der Browser die Datei holt."""
    wer, kennung, stand, link = _finden(text, ip)
    if not _aufgeschlossen(kennung, link, ausweis):
        raise Fehler("Gib zuerst das Passwort ein.", 403)
    datei = next((i for n, i, _ in _zeigbar(stand, link) if type(nr) is int and n == nr), "")
    if not datei:
        raise Fehler("Diese Datei gibt es nicht mehr.", 404)
    _noch_frei(link)  # Die Zahl waechst nur. Ist hier Schluss, dann auch im neuesten Stand.

    def tun(stand: Stand) -> None:
        eintrag = stand["links"].get(kennung)
        if not eintrag:
            raise Fehler(_WEG, 404)
        _noch_frei(eintrag)
        eintrag["zahl"] += 1
    try:
        ablage.aendern(wer, tun)
    except Fehler as exc:
        # Gruende aus dem Konto (Monat aufgebraucht, zu viel los) gehen Fremde nichts an.
        raise exc if exc.status in (404, 410) else Fehler(PAUSE, 503) from exc
    return _karte("linkdatei", wer, kennung, datei)


#: Karte -> so viele Bytes hat dieser Server damit schon ausgeliefert.
_GEHOLT: OrderedDict[str, int] = OrderedDict()
_SPERRE = threading.Lock()


def geholt(karte: str, menge: int, groesse: int) -> None:
    """Zaehlt mit, was eine Karte ausliefert. Sonst waere ein Link fuer *einen* Download fuer
    beliebig viele gut. Ohne *menge*: Darf noch ein Download beginnen?"""
    with _SPERRE:
        bisher = _GEHOLT.get(karte, 0) + menge
        if bisher >= HOLEN_MAL * groesse + (menge > 0):
            raise Fehler("Diese Adresse ist aufgebraucht. Öffne den Link noch einmal.", 410)
        _GEHOLT[karte] = bisher
        _GEHOLT.move_to_end(karte)
        while len(_GEHOLT) > 2000:
            _GEHOLT.popitem(last=False)


def einloesen(zweck: str, karte: str, ip: str) -> tuple[str, str, dict[str, Any]]:
    """Konto, Kennung und Datei zu einer Karte -- solange es Link und Datei noch gibt."""
    try:
        angaben = krypto.marke_lesen(zweck, karte)
    except krypto.KryptoFehler as exc:
        raise Fehler("Diese Adresse gilt nicht mehr. Öffne den Link noch einmal.", 404) from exc
    _BESUCH.zugriff(ip)
    wer, kennung, datei = str(angaben["k"]), str(angaben["l"]), str(angaben["d"])

    def tun(stand: Stand) -> dict[str, Any]:
        link = stand.get("links", {}).get(kennung)
        eintrag = stand["dateien"].get(datei)
        if not link or datei not in link["dateien"] or not eintrag or not ablage.teilbar(eintrag):
            raise Fehler(_WEG, 404)
        return dict(eintrag)
    try:
        eintrag = ablage.nachsehen(wer, tun, fremd=True)
    except Fehler as exc:
        raise Fehler(_WEG, 404) from exc
    geholt(karte, 0, int(eintrag["groesse"]))
    return wer, datei, eintrag
