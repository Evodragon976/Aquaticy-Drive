"""Dateien per Link teilen: Wer den Link hat, kann genau diese Dateien ansehen und herunterladen.
Ein Konto braucht es dafuer nicht.

Der Link endet auf ``#<Marke>``. Alles hinter ``#`` schickt der Browser nie an einen Server -- es
steht also in keinem Protokoll. Die Marke besteht aus Konto, 128 Bit Zufall und einer Unterschrift;
geratene Marken fallen auf, ohne dass Drive dafuer im Speicher nachsieht.

Ein Link gilt hoechstens 30 Tage und fuer eine feste Zahl von Abrufen. Mit Passwort geht er erst
nach dem Passwort auf. Teilen laesst sich nur, was Ai-guard und ClamAV fuer sauber halten.

Ein Abruf (``holen``) gibt zwei Karten aus: eine zum Ansehen und eine zum Herunterladen. Beide haben
ihre eigene Menge. Sonst bliebe nach einem Video, in dem jemand hin und her springt, fuer den
Download nichts uebrig -- und der braeche mittendrin ab.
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
from drive.arten import ansehen_als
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
#: Ansehen dauert laenger (Film, Hoerbuch). Kleine Dateien darf man achtmal ansehen, grosse zweimal
#: und dazu springen: Ein Video laedt nach jedem Sprung neu.
ANSEHEN = 3 * 3600
ANSEHEN_MAL = 8
ANSEHEN_GROSS = 2
ANSEHEN_MEHR = 40_000_000

_ZU_VIEL = "Zu viele Zugriffe. Warte ein paar Minuten."
_BESUCH = Bremse(120, 600, _ZU_VIEL)
#: Vorschaubilder: zwanzig je Seite. Sie haben keine eigene Menge, darum bremst hier die Zahl.
_BILDER = Bremse(300, 600, _ZU_VIEL)
#: Wer eine Karte hat, ist schon gezaehlt, und die Karte hat ihre Menge. Zwanzig Fotos ansehen und
#: herunterladen sind schnell vierzig Anfragen, und hinter einer Adresse sitzt oft eine ganze
#: Familie oder Schule.
_KARTEN = Bremse(900, 600, _ZU_VIEL)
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
                "ansehen": ansehen_als(d["name"], d["mime"]),
                "bild": _karte("linkbild", wer, kennung, i) if d.get("vorschau") else ""}
               for nr, i, d in _zeigbar(stand, link)]
    return {"passwort": False, "ausweis": ausweis if link["schloss"] else "", "bis": link["bis"],
            "uebrig": max(0, _hoechstens(link) - link["zahl"]), "dateien": dateien}


def _karte(zweck: str, wer: str, kennung: str, datei: str, dauer: int = HOLEN) -> str:
    # Der Zufall macht jede Karte einmalig. Sonst teilten sich alle, die in derselben Sekunde
    # auf den Link tippen, eine einzige Menge.
    return krypto.marke(zweck, {"k": wer, "l": kennung, "d": datei, "z": secrets.token_hex(6)},
                        dauer)


def _noch_frei(link: dict[str, Any]) -> None:
    if link["zahl"] >= _hoechstens(link):
        raise Fehler("Dieser Link ist aufgebraucht. Frag die Person, von der du ihn hast.", 410)


def holen(text: Any, nr: Any, ausweis: Any, ip: str) -> tuple[str, str]:
    """Zaehlt einen Abruf. Returns: die Karte zum Herunterladen und die zum Ansehen (leer, wenn der
    Browser so eine Datei nicht zeigen kann)."""
    wer, kennung, stand, link = _finden(text, ip)
    if not _aufgeschlossen(kennung, link, ausweis):
        raise Fehler("Gib zuerst das Passwort ein.", 403)
    datei, eintrag = next(((i, d) for n, i, d in _zeigbar(stand, link)
                           if type(nr) is int and n == nr), ("", {}))
    if not datei:
        raise Fehler("Diese Datei gibt es nicht mehr.", 404)
    _noch_frei(link)  # Die Zahl waechst nur. Ist hier Schluss, dann auch im neuesten Stand.

    def tun(stand: Stand) -> None:
        jetzt = stand["links"].get(kennung)
        if not jetzt:
            raise Fehler(_WEG, 404)
        _noch_frei(jetzt)
        jetzt["zahl"] += 1
    try:
        ablage.aendern(wer, tun)
    except Fehler as exc:
        # Gruende aus dem Konto (Monat aufgebraucht, zu viel los) gehen Fremde nichts an.
        raise exc if exc.status in (404, 410) else Fehler(PAUSE, 503) from exc
    zeigbar = ansehen_als(eintrag["name"], eintrag["mime"])
    return (_karte("linkdatei", wer, kennung, datei),
            _karte("linkansehen", wer, kennung, datei, ANSEHEN) if zeigbar else "")


#: Karte -> so viele Bytes sind dafuer schon geflossen.
_GEHOLT: OrderedDict[str, int] = OrderedDict()
_SPERRE = threading.Lock()


def _hoechstmenge(zweck: str, groesse: int) -> int:
    """Jede Datei fliesst zweimal: aus dem Speicher und zum Geraet."""
    if zweck == "linkansehen":
        return 2 * min(ANSEHEN_MAL * groesse, ANSEHEN_GROSS * groesse + ANSEHEN_MEHR)
    return 2 * HOLEN_MAL * groesse


def geholt(zweck: str, karte: str, menge: int, groesse: int) -> None:
    """Zaehlt mit, was fuer eine Karte fliesst -- bevor es fliesst. Sonst waere ein Link fuer
    *einen* Abruf fuer beliebig viele gut.

    Es zaehlt auch, was aus dem Speicher kommt: Wer immer nur nach einem Byte fragt, holt jedes Mal
    einen ganzen Teil heraus. Unter null: angemeldet, aber doch nicht gebraucht.
    """
    with _SPERRE:
        summe = _GEHOLT.get(karte, 0) + menge
        if menge > 0 and summe > _hoechstmenge(zweck, groesse):
            raise Fehler("Diese Adresse ist aufgebraucht. Öffne den Link noch einmal.", 410)
        _GEHOLT[karte] = summe
        _GEHOLT.move_to_end(karte)
        while len(_GEHOLT) > 2000:
            _GEHOLT.popitem(last=False)


def einloesen(zweck: str, karte: str, ip: str) -> tuple[str, str, dict[str, Any]]:
    """Konto, Kennung und Datei zu einer Karte -- solange es Link und Datei noch gibt."""
    try:
        angaben = krypto.marke_lesen(zweck, karte)
    except krypto.KryptoFehler as exc:
        raise Fehler("Diese Adresse gilt nicht mehr. Öffne den Link noch einmal.", 404) from exc
    (_BILDER if zweck == "linkbild" else _KARTEN).zugriff(ip)
    wer, kennung, datei = str(angaben["k"]), str(angaben["l"]), str(angaben["d"])

    def tun(stand: Stand) -> dict[str, Any]:
        link, eintrag = _gueltig(stand, kennung), stand["dateien"].get(datei)
        if datei not in link["dateien"] or not eintrag or not ablage.teilbar(eintrag):
            raise Fehler(_WEG, 404)
        return dict(eintrag)
    try:
        return wer, datei, ablage.nachsehen(wer, tun, fremd=True)
    except Fehler as exc:
        raise Fehler(_WEG, 404) from exc
