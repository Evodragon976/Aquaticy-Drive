"""Die Ablage eines Kontos: Verzeichnis, Hochladen in Teilen, Ordner, Favoriten, Aufraeumen.

Jedes Konto hat *ein* verschluesseltes Verzeichnis (``k/<konto>``). Jede Aenderung liest es,
aendert es und schreibt es nur zurueck, wenn es niemand inzwischen geaendert hat -- so gehen Handy
und Tablet sich nicht in die Quere. Eine Datei findet nur, in wessen Verzeichnis sie steht.

Aufraeumen (``aufraeumen_taeglich`` und nach jedem Hochladen), Favoriten bleiben immer:
1. Dateien, deren Frist vorbei ist (Einstellung, Vorgabe 90 Tage).
2. Ist der Speicher des Kontos zu 80 % voll, die aeltesten, bis er wieder darunter liegt.
3. Nur nach dem Hochladen: Haben andere Konten den gemeinsamen Speicher belegt, die eigenen
   aeltesten, bis die neue Datei hineinpasst. Reicht das nicht, bleibt alles, und Drive lehnt den
   Upload gleich am Anfang ab.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from drive import aiguard, clamav, haushalt, krypto, speicher
from drive.arten import ansehen_als, art_von, endung, mime_von, teile
from drive.gemeinsam import TAG, Bremse, Fehler, Stand, wurzel
from drive.haushalt import Aufgebraucht, Lager, Verbrauch

T = TypeVar("T")

TEIL = 4 * 1024 * 1024  # Vercel nimmt je Anfrage hoechstens 4,5 MB an.
MAX_DATEI = 100 * 1000 * 1000
MAX_DATEIEN = 5000
MAX_ORDNER = 500
MAX_VORSCHAU = 90_000
#: Ab hier loescht Aquaticy Drive die aeltesten Dateien ...
SCHWELLE = 0.80
#: ... und darueber nimmt es nichts mehr an (nur moeglich, wenn fast alles Favorit ist).
VOLL = 0.95
TAGE = (0, 7, 30, 90, 180, 365)
PROTOKOLL = 60
#: So lange (Sekunden) reicht zum Anmelden und Nachsehen ein gemerktes Verzeichnis. Vercel gibt im
#: Monat 10.000 Lesezugriffe frei -- fuenfzig Vorschaubilder sollen nicht fuenfzig davon kosten.
FRISCH = 15.0
#: Fuer Nebensachen darf es etwas aelter sein (``nebenbei``).
FRISCH_GENUG = 40.0
#: So viel darf ein Konto verbrauchen (Schreib-, Lesezugriffe, Bytes), bevor es im Verzeichnis
#: stehen muss. Endet dieser Server vorher, fehlt hoechstens das in der Rechnung.
TOLERANZ = (30, 40, 10_000_000)
#: Wird der Verbrauch eigens gebucht, dann gleich mit etwas Vorrat: Das kostet einen Zugriff.
VORRAT = (0, 40, 20_000_000)
#: Ein Video fragt nach "allem ab hier" und bricht meist bald ab. Darum meldet Drive dafuer immer
#: nur so viele Teile an. Einzeln waere zu oft: Jede Buchung kostet selbst einen Zugriff.
AUF_EINMAL = 10
#: Nach so vielen ruhigen Tagen gibt der Haushalt Zugesichertes, aber Ungenutztes wieder frei.
RUHIG = 3
#: Ein Upload, der laenger still steht, zaehlt nicht mehr als laufend.
OFFEN_SEKUNDEN = 3600
MAX_OFFEN = 3 * MAX_DATEI

_ZU_OFT = "Das war sehr viel auf einmal. Warte ein paar Minuten."
_LESEN = Bremse(900, 3600, _ZU_OFT)
_SCHREIBEN = Bremse(600, 3600, _ZU_OFT)


def grenze() -> int:
    """So viel passt in dieses Konto."""
    return haushalt.je_konto()


def leer() -> Stand:
    return {"v": 1, "konto": None, "einst": {"tage": 90}, "ordner": {}, "dateien": {},
            "protokoll": [], "links": {}, "zaehler": {
                "a": haushalt.abschnitt(), "tag": haushalt.heute(), "platz": 0, "v": [0, 0, 0],
                "zusage": list(haushalt.STUFEN)}}


# -- Verzeichnis --------------------------------------------------------------------------------

#: Konto -> (Inhalt, Fassung, laufende Nummer, Zaehler, seit wann gemerkt).
_MERKER: OrderedDict[str, tuple[bytes, str, int, dict[str, Any], float]] = OrderedDict()
_REIHEN: dict[str, threading.RLock] = {}
_SPERRE = threading.Lock()
#: So oft in der Stunde loest ein geteilter Link einen echten Zugriff aus. Sonst reicht der
#: Zwischenspeicher von Vercel.
_FREMD = Bremse(20, 3600)


def _pfad(wer: str) -> str:
    if not haushalt.KENNUNG.fullmatch(wer):
        raise Fehler("Melde dich zuerst an.", 401)
    return "k/" + wer


def nummer(stand: Stand) -> int:
    """Zaehlt mit jeder Aenderung hoch. So erkennt jeder den neueren Stand."""
    return int(stand.get("nr", 0))


def _vergessen(wer: str) -> None:
    with _SPERRE:
        _MERKER.pop(wer, None)


def _merken(wer: str, text: bytes, fassung: str, stand: Stand) -> None:
    if not fassung:  # Vercel hat sie nicht genannt -- dann lieber noch einmal nachlesen.
        _vergessen(wer)
        return
    nr = nummer(stand)
    with _SPERRE:
        if wer in _MERKER and _MERKER[wer][2] > nr:  # aus dem Zwischenspeicher, laengst ueberholt
            return
        _MERKER[wer] = (text, fassung, nr, _zaehler(stand), time.monotonic())
        _MERKER.move_to_end(wer)
        while len(_MERKER) > 30:
            _MERKER.popitem(last=False)


def _gemerkt(wer: str, alter: float = FRISCH) -> tuple[Stand, str] | None:
    with _SPERRE:
        eintrag = _MERKER.get(wer)
    if eintrag is None or time.monotonic() - eintrag[4] > alter:
        return None
    return json.loads(eintrag[0]), eintrag[1]


def _holen(wer: str, *, frisch: bool = True) -> tuple[Stand, str]:
    pfad = _pfad(wer)
    gelesen = speicher.holen().lesen(wurzel() + pfad, frisch=frisch)
    if gelesen is None:
        _vergessen(wer)
        raise Fehler("Dieses Konto gibt es nicht mehr.", 401)
    haushalt.zaehlen(wer, lesen=not gelesen.gratis, daten=len(gelesen.daten))
    text = krypto.auf(gelesen.daten, pfad)
    stand = json.loads(text)
    if not isinstance(stand, dict) or stand.get("v") != 1:
        raise speicher.SpeicherFehler("Das Verzeichnis hat ein unbekanntes Format.")
    _merken(wer, text, gelesen.fassung, stand)
    bekannt = None if frisch else _gemerkt(wer, float("inf"))
    if bekannt and nummer(bekannt[0]) > nummer(stand):  # Was hier geschrieben wurde, ist neuer.
        return bekannt
    return stand, gelesen.fassung


def laden(wer: str) -> tuple[Stand, str]:
    """Das Verzeichnis eines Kontos und seine Fassung, frisch aus dem Speicher.

    Hat das Konto nichts mehr uebrig, kommt es aus dem Zwischenspeicher von Vercel: So sieht man
    seine Dateien immer und kann sie loeschen.
    """
    _LESEN.zugriff(wer)
    try:
        _sichern(wer, [0, 1, 0])
    except Aufgebraucht:
        return _holen(wer, frisch=False)
    return _holen(wer)


def nebenbei(wer: str, alter: float = FRISCH_GENUG) -> Stand:
    """Das Verzeichnis, wie es sich dieser Server oder Vercel gemerkt hat: bis zu eine Minute alt,
    dafuer fast immer kostenlos. Fuer alles, was das Konto nicht gerade selbst angestossen hat."""
    gemerkt = _gemerkt(wer, alter)
    if gemerkt:
        return gemerkt[0]
    _LESEN.zugriff(wer)
    return _holen(wer, frisch=False)[0]


def nachsehen(wer: str, tun: Callable[[Stand], T], *, fremd: bool = False) -> T:
    """Liest etwas nach. Fehlt es im gemerkten Stand, schaut es noch einmal frisch nach.

    *fremd*: Das loest jemand ohne Anmeldung aus (ein geteilter Link).
    """
    gemerkt = _gemerkt(wer)
    stand = nebenbei(wer) if fremd else gemerkt[0] if gemerkt else None
    if stand:
        try:
            return tun(stand)
        except Fehler as exc:
            if fremd:
                try:
                    _FREMD.zugriff(wer)
                except Fehler:
                    raise exc from None
    return tun(laden(wer)[0])


def _packen(stand: Stand) -> bytes:
    return json.dumps(stand, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def anlegen(wer: str, stand: Stand) -> None:
    text = _packen(stand)
    pfad = _pfad(wer)
    fassung = speicher.holen().schreiben(wurzel() + pfad, krypto.zu(text, pfad), neu=True)
    _merken(wer, text, fassung, stand)


def _reihe(wer: str) -> threading.RLock:
    """In einem Server aendert immer nur einer das Verzeichnis. Das spart vergebliche Versuche."""
    with _SPERRE:
        return _REIHEN.setdefault(wer, threading.RLock())


def aendern(wer: str, tun: Callable[[Stand], T], *, frei: bool = False,
            vorab: Verbrauch | None = None) -> T:
    """Aendert das Verzeichnis. Hat inzwischen jemand geschrieben, beginnt es von vorn.

    *frei*: geht auch, wenn das Konto sonst nichts mehr uebrig hat (Loeschen). *vorab*: bucht
    Verbrauch, der gleich folgt.
    """
    pfad = _pfad(wer)
    _SCHREIBEN.zugriff(wer)
    gleich = vorab or [0, 0, 0]
    with _reihe(wer):
        # Der Stand aus der Anmeldung reicht fuer den ersten Versuch: Geschrieben wird nur, wenn
        # er noch gilt.
        gemerkt = _gemerkt(wer)
        if gemerkt is None and haushalt.knapp(wer):
            gemerkt = _holen(wer, frisch=False)
        for versuch in range(8):
            stand, fassung = gemerkt or _holen(wer)
            vorher = _packen(stand)
            try:
                ergebnis = tun(stand)
            except Fehler:
                if gemerkt is None:
                    raise
                gemerkt = None  # Vielleicht war nur der gemerkte Stand zu alt.
                continue
            _links_pflegen(stand)
            if vorab is None and _packen(stand) == vorher and _im_rahmen(wer):
                if gemerkt is None:
                    return ergebnis  # Es gibt nichts zu aendern.
                gemerkt = None
                continue
            bisher = haushalt.entnehmen(wer)
            try:
                _buchen(wer, stand, [a + b for a, b in zip(bisher, gleich, strict=True)], frei)
                stand["nr"] = nummer(stand) + 1
                text = _packen(stand)
                neu = speicher.holen().schreiben(wurzel() + pfad, krypto.zu(text, pfad),
                                                 nur_wenn=fassung)
            except Exception as exc:
                haushalt.zaehlen(wer, *bisher)  # steht noch nirgends
                if not isinstance(exc, speicher.Veraltet):
                    raise
                haushalt.zaehlen(wer, schreiben=1)  # auch ein vergeblicher Versuch zaehlt
                if gemerkt is None:
                    time.sleep((50 + secrets.randbelow(200)) / 1000 * (versuch + 1))
                gemerkt = None
                continue
            haushalt.zaehlen(wer, *(-n for n in gleich))
            _merken(wer, text, neu, stand)
            return ergebnis
    raise Fehler("Gerade ändern zu viele Geräte gleichzeitig etwas. Versuch es gleich noch "
                 "einmal.", 409)


def _links_pflegen(stand: Stand) -> None:
    """Abgelaufene Links und solche ohne Dateien fallen bei jeder Aenderung weg."""
    links = stand.setdefault("links", {})
    for kennung, link in list(links.items()):
        link["dateien"] = [i for i in link["dateien"] if i in stand["dateien"]]
        if not link["dateien"] or link["bis"] < time.time():
            del links[kennung]


def _platz(datei: dict[str, Any]) -> int:
    return int(datei["groesse"]) + int(datei.get("vorschau") or 0)


def belegt(stand: Stand) -> int:
    return sum(map(_platz, stand["dateien"].values()))


def _bleibt(stand: Stand, behalten: str = "") -> int:
    """So viel belegt, was Drive nie von selbst loescht: Favoriten und die neue Datei."""
    return sum(_platz(d) for i, d in stand["dateien"].items() if d.get("fav") or i == behalten)


# -- Platz und Verbrauch (siehe haushalt) ---------------------------------------------------------

def _zaehler(stand: Stand) -> dict[str, Any]:
    """Was das Konto im laufenden Abschnitt verbraucht hat und was ihm zugesichert ist."""
    zaehler: dict[str, Any] = stand.get("zaehler") or {"platz": 0, "tag": 0, "a": 0}
    if zaehler["a"] != haushalt.abschnitt():
        zaehler = {**zaehler, "a": haushalt.abschnitt(), "v": [0, 0, 0], "zusage": [0, 0, 0]}
    return zaehler


def _reicht(zaehler: dict[str, Any], platz: int, verbrauch: Verbrauch) -> bool:
    """Der Platz ist fuer heute zugesagt, der Verbrauch, bis das Konto ein paar Tage ruht."""
    ruht = haushalt.heute() - zaehler["tag"]
    return bool((platz == 0 or (ruht == 0 and platz <= zaehler["platz"])) and ruht < RUHIG
                and all(a <= b for a, b in zip(verbrauch, zaehler["zusage"], strict=True)))


def _buchen(wer: str, stand: Stand, menge: Verbrauch, frei: bool) -> None:
    """Schreibt den Verbrauch in das Verzeichnis -- samt dem Schreiben, das gleich folgt."""
    zaehler = dict(_zaehler(stand))
    verbrauch = [a + b for a, b in zip(zaehler["v"], menge, strict=True)]
    verbrauch[0] += 1
    if not _reicht(zaehler, belegt(stand), verbrauch):
        zaehler |= _zugesichert(haushalt.reservieren(wer, belegt(stand), verbrauch, reserve=frei))
    stand["zaehler"] = {**zaehler, "v": verbrauch, "tag": haushalt.heute()}


def _zugesichert(zusage: haushalt.Zusage) -> dict[str, Any]:
    """So steht eine Zusage im Verzeichnis."""
    return {"platz": zusage.platz, "zusage": zusage.verbrauch, "frei": zusage.frei}


def _im_rahmen(wer: str, menge: Verbrauch | None = None) -> bool:
    """Darf das noch ungebucht bleiben?"""
    return all(a + b <= c for a, b, c in zip(haushalt.offen(wer), menge or [0, 0, 0], TOLERANZ,
                                             strict=True))


def _zugesagt(wer: str, menge: Verbrauch) -> bool:
    """Reicht, was dem Konto zugesichert ist? Das steht auch in einem aelteren Verzeichnis."""
    with _SPERRE:
        eintrag = _MERKER.get(wer)
    if eintrag is None:  # Noch nie gesehen: Dann entscheidet die erste Buchung.
        return True
    zaehler = eintrag[3]
    bedarf = [sum(n) for n in zip(zaehler["v"], haushalt.offen(wer), menge, strict=True)]
    return zaehler["a"] == haushalt.abschnitt() and _reicht(zaehler, 0, bedarf)


def _sichern(wer: str, menge: Verbrauch) -> None:
    """Sorgt dafuer, dass das Konto so viel verbrauchen darf -- sonst ``Aufgebraucht``."""
    if _im_rahmen(wer, menge) and _zugesagt(wer, menge):
        return
    with _reihe(wer):
        if not (_im_rahmen(wer, menge) and _zugesagt(wer, menge)):
            aendern(wer, lambda stand: None,
                    vorab=[a + b for a, b in zip(menge, VORRAT, strict=True)])


def anmelden(wer: str, schreiben: int, lesen: int, daten: int) -> None:
    """Zaehlt Verbrauch, *bevor* er passiert. So kommen auch hundert Anfragen auf einmal nicht an
    der Grenze vorbei. Wer doch weniger braucht, zaehlt hinterher zurueck."""
    menge = [schreiben, lesen, daten]
    with _reihe(wer):
        _sichern(wer, menge)
        haushalt.zaehlen(wer, *menge)


# -- Namen und Ordner -----------------------------------------------------------------------------

_VERBOTEN = re.compile(r'[\x00-\x1f\x7f/\\<>:"|?*\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]')


def name_pruefen(name: Any, was: str = "Name") -> str:
    sauber = " ".join(_VERBOTEN.sub(" ", unicodedata.normalize("NFC", str(name or ""))).split())
    sauber = sauber.strip(". ")
    if len(sauber) > 180:
        stamm, ende = teile(sauber)
        sauber = (stamm[:171 - len(ende)] + ende).strip()
    if not sauber:
        raise Fehler(f"Der {was} ist leer oder enthält nur ungültige Zeichen.")
    return sauber


def _freier_name(stand: Stand, name: str, ordner: str, ausser: str = "") -> str:
    """„Foto.jpg“ gibt es schon -> „Foto (2).jpg“."""
    vergeben = {d["name"].casefold() for i, d in stand["dateien"].items()
                if d["ordner"] == ordner and i != ausser}
    if name.casefold() not in vergeben:
        return name
    stamm, ende = teile(name)
    nummer = 2
    while f"{stamm} ({nummer}){ende}".casefold() in vergeben:
        nummer += 1
    return f"{stamm} ({nummer}){ende}"


def _ordner_da(stand: Stand, ordner: Any) -> str:
    kennung = str(ordner or "")
    if kennung and kennung not in stand["ordner"]:
        raise Fehler("Diesen Ordner gibt es nicht mehr.", 404)
    return kennung


def _unterordner(stand: Stand, kennung: str) -> set[str]:
    """Der Ordner und alles darunter."""
    gefunden = {kennung}
    while True:
        mehr = {i for i, o in stand["ordner"].items() if o["in"] in gefunden} - gefunden
        if not mehr:
            return gefunden
        gefunden |= mehr


def ordner_anlegen(wer: str, name: Any, eltern: Any) -> str:
    sauber = name_pruefen(name)
    kennung = secrets.token_hex(6)

    def tun(stand: Stand) -> None:
        oben = _ordner_da(stand, eltern)
        if kennung in stand["ordner"]:  # Die Antwort ging verloren, der Ordner steht schon.
            return
        if len(stand["ordner"]) >= MAX_ORDNER:
            raise Fehler("Mehr Ordner gehen nicht.")
        if any(o["in"] == oben and o["name"].casefold() == sauber.casefold()
               for o in stand["ordner"].values()):
            raise Fehler("Einen Ordner mit diesem Namen gibt es hier schon.")
        stand["ordner"][kennung] = {"name": sauber, "in": oben}
    aendern(wer, tun)
    return kennung


def ordner_umbenennen(wer: str, kennung: Any, name: Any) -> None:
    sauber = name_pruefen(name)

    def tun(stand: Stand) -> None:
        ordner = stand["ordner"].get(_ordner_da(stand, kennung))
        if not ordner:
            raise Fehler("Diesen Ordner gibt es nicht mehr.", 404)
        if any(i != kennung and o["in"] == ordner["in"]
               and o["name"].casefold() == sauber.casefold()
               for i, o in stand["ordner"].items()):
            raise Fehler("Einen Ordner mit diesem Namen gibt es hier schon.")
        ordner["name"] = sauber
    aendern(wer, tun)


def ordner_loeschen(wer: str, kennung: Any) -> int:
    """Loescht einen Ordner mit allem darin. Returns: Zahl der geloeschten Dateien."""
    def tun(stand: Stand) -> list[str]:
        if not _ordner_da(stand, kennung):
            raise Fehler("Diesen Ordner gibt es nicht mehr.", 404)
        weg = _unterordner(stand, str(kennung))
        for ordner in weg:
            del stand["ordner"][ordner]
        dateien = [i for i, d in stand["dateien"].items() if d["ordner"] in weg]
        return [pfad for i in dateien for pfad in _pfade(i, stand["dateien"].pop(i))]
    pfade = aendern(wer, tun, frei=True)
    speicher.holen().loeschen(pfade)
    return len({p.split("/")[2] for p in pfade})


# -- Dateien --------------------------------------------------------------------------------------

def _teilpfad(kennung: str, nummer: int) -> str:
    return f"{wurzel()}d/{kennung}/{nummer:03d}"


def _vorschaupfad(kennung: str) -> str:
    return f"{wurzel()}v/{kennung}"


def _pfade(kennung: str, datei: dict[str, Any]) -> list[str]:
    return ([_teilpfad(kennung, n) for n in range(int(datei["teile"]))]
            + ([_vorschaupfad(kennung)] if datei.get("vorschau") else []))


def _datei_aus(stand: Stand, kennung: str) -> dict[str, Any]:
    datei = stand["dateien"].get(kennung)
    if not datei:
        raise Fehler("Diese Datei gibt es nicht mehr.", 404)
    return dict(datei)


def datei_holen(wer: str, kennung: str) -> dict[str, Any]:
    return nachsehen(wer, lambda stand: _datei_aus(stand, kennung))


def _mehrere(kennungen: Any) -> list[str]:
    if not isinstance(kennungen, list) or not kennungen or len(kennungen) > MAX_DATEIEN:
        raise Fehler("Es ist keine Datei gewählt.")
    return [str(k) for k in kennungen]


def umbenennen(wer: str, kennung: Any, name: Any) -> str:
    sauber = name_pruefen(name)

    def tun(stand: Stand) -> str:
        datei = stand["dateien"].get(str(kennung))
        if not datei:
            raise Fehler("Diese Datei gibt es nicht mehr.", 404)
        # Die Endung bleibt: Sonst laesst sich aus "foto.jpg" ein "foto.exe" machen, das nie
        # so geprueft wurde -- und das andere Geraet weiss nicht mehr, womit es sie oeffnet.
        ende = teile(datei["name"])[1]
        neu = sauber if sauber.casefold().endswith(ende.casefold()) else sauber + ende
        # Ganz ohne Endung liess sich eine Datei sonst danach "rechnung.js" nennen: geprueft als
        # Text, beim Oeffnen ein Skript.
        if not ende and aiguard.nie_so_geprueft(endung(neu)):
            raise Fehler("Mit dieser Endung hat Ai-guard die Datei nicht geprüft. Lade sie mit dem "
                         "richtigen Namen noch einmal hoch.", 409)
        datei["name"] = _freier_name(stand, neu, datei["ordner"], str(kennung))
        return str(datei["name"])
    return aendern(wer, tun)


def verschieben(wer: str, kennungen: Any, ordner: Any) -> None:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> None:
        ziel = _ordner_da(stand, ordner)
        for kennung in alle:
            datei = stand["dateien"].get(kennung)
            if datei and datei["ordner"] != ziel:
                datei["name"] = _freier_name(stand, datei["name"], ziel, kennung)
                datei["ordner"] = ziel
    aendern(wer, tun)


def favorit(wer: str, kennungen: Any, an: bool) -> None:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> None:
        for kennung in alle:
            datei = stand["dateien"].get(kennung)
            if datei and bool(datei.get("fav")) != an:
                datei["fav"] = an
                # Die Frist beginnt neu: Wer einen alten Favoriten abwaehlt, soll ihn nicht
                # schon in der naechsten Nacht verlieren.
                datei["ab"] = int(time.time())
    aendern(wer, tun)


def loeschen(wer: str, kennungen: Any) -> int:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> tuple[int, list[str]]:
        weg = [k for k in dict.fromkeys(alle) if k in stand["dateien"]]
        return len(weg), [p for k in weg for p in _pfade(k, stand["dateien"].pop(k))]
    anzahl, pfade = aendern(wer, tun, frei=True)
    speicher.holen().loeschen(pfade)
    return anzahl


def _summe(daten: bytes) -> str:
    return hashlib.sha256(daten).hexdigest()[:32]


def pruefsummen(daten: bytes) -> list[str]:
    return [_summe(daten[i:i + TEIL]) for i in range(0, len(daten), TEIL)]


#: Die zuletzt gelesenen Teile. Videos springen hin und her und fragen oft nur nach ein paar Bytes
#: -- holen laesst sich aber immer nur ein ganzer Teil.
_ZULETZT: OrderedDict[tuple[str, int], bytes] = OrderedDict()
MAX_ZULETZT = 48_000_000


def _begrenzt(vorrat: OrderedDict[tuple[str, int], bytes], hoechstens: int) -> None:
    while sum(map(len, vorrat.values())) > hoechstens:
        vorrat.popitem(last=False)


def inhalt(lager: Lager | speicher.Speicher, kennung: str, datei: dict[str, Any], von: int = 0,
           bis: int | None = None, *, frisch: bool = False, merken: bool = False,
           voraus: int = 2) -> Iterator[bytes]:
    """Der Inhalt von Byte *von* bis *bis* (einschliesslich) -- Teil fuer Teil entschluesselt.
    *voraus*: so viele Teile holt es schon, waehrend der vorige noch unterwegs ist.

    Jeder Teil muss zu der Pruefsumme passen, die beim Pruefen auf Viren entstand. Sonst koennte
    jemand nach der Pruefung einen Teil austauschen (die Marke zum Hochladen gilt noch) und den
    Link mit einem ganz anderen Inhalt verschicken.
    """
    ende = int(datei["groesse"]) - 1 if bis is None else bis
    if ende < von:
        return
    nummern = range(von // TEIL, ende // TEIL + 1)
    summen = datei.get("pruef")

    def teil(nummer: int) -> bytes:
        with _SPERRE:
            daten = _ZULETZT.get((kennung, nummer)) if merken else None
        if daten is not None:
            return daten
        gelesen = lager.lesen(_teilpfad(kennung, nummer), frisch=frisch)
        if gelesen is None:
            raise speicher.SpeicherFehler("Ein Teil der Datei fehlt.")
        daten = krypto.auf(gelesen.daten, f"d/{kennung}/{nummer}")
        if summen is not None and (nummer >= len(summen) or _summe(daten) != summen[nummer]):
            raise speicher.SpeicherFehler("Ein Teil der Datei ist nicht der geprüfte.")
        if merken:
            with _SPERRE:
                _ZULETZT[kennung, nummer] = daten
                _begrenzt(_ZULETZT, MAX_ZULETZT)
        return daten

    # Etwas voraus: schnell, ohne die ganze Datei im Arbeitsspeicher zu halten.
    with ThreadPoolExecutor(max_workers=2) as pool:
        wartend: list[tuple[int, Any]] = []
        for nummer in nummern:
            wartend.append((nummer, pool.submit(teil, nummer)))
            if len(wartend) > voraus:
                yield _zuschnitt(*wartend.pop(0), von, ende)
        for eintrag in wartend:
            yield _zuschnitt(*eintrag, von, ende)


def _zuschnitt(nummer: int, kommend: Any, von: int, ende: int) -> bytes:
    daten: bytes = kommend.result()
    start = nummer * TEIL
    return daten[max(0, von - start):ende - start + 1]


def ganz(wer: str, kennung: str, datei: dict[str, Any], *, frisch: bool = False) -> bytes:
    groesse = int(datei["groesse"])
    anmelden(wer, 0, -(-groesse // TEIL), groesse)
    daten = b"".join(inhalt(Lager(wer), kennung, datei, frisch=frisch))
    if len(daten) != groesse:
        raise speicher.SpeicherFehler("Die Datei ist unvollständig.")
    return daten


def liefern(wer: str, kennung: str, datei: dict[str, Any], von: int, bis: int, *,
            stueckweise: bool = False,
            karte: Callable[[int], None] = lambda menge: None) -> Iterator[bytes]:
    """Der Inhalt fuer ein Geraet. Reicht die freie Menge nicht, kommt die Absage gleich hier --
    und nicht erst mitten in der Datei.

    *karte*: zaehlt fuer einen geteilten Link dieselben Mengen und darf ablehnen.
    """
    erste, ende = von // TEIL, bis // TEIL + 1
    # In Videos springt man hin und her. Mehr Vorsprung waere dann meist umsonst geholt.
    voraus = 1 if stueckweise else 2
    #: Angemeldet, aber noch nicht geliefert: Teil -> (Lesezugriffe, Bytes).
    offen: dict[int, tuple[int, int]] = {}

    def kosten(n: int) -> tuple[int, int]:
        """Aus dem Speicher kommt immer der ganze Teil, zum Geraet nur das Gewuenschte."""
        hin = min(bis, n * TEIL + TEIL - 1) - max(von, n * TEIL) + 1
        if stueckweise and (kennung, n) in _ZULETZT:
            return 0, hin
        return 1, hin + min(TEIL, int(datei["groesse"]) - n * TEIL)

    def melden(nummern: range) -> int:
        neu = {n: kosten(n) for n in nummern}
        anmelden(wer, 0, sum(k[0] for k in neu.values()), sum(k[1] for k in neu.values()))
        offen.update(neu)
        return nummern.stop

    def stuecke(gemeldet: int, bezahlt: int) -> Iterator[bytes]:
        nummer = erste
        try:
            for stueck in inhalt(Lager(wer), kennung, datei, von, bis, merken=stueckweise,
                                 voraus=voraus):
                del offen[nummer]
                nummer += 1
                # Diesen Teil holt ``inhalt`` als naechstes. Vorher muss er angemeldet sein.
                kommt = nummer + voraus
                if gemeldet <= kommt < ende:
                    gemeldet = melden(range(gemeldet, min(ende, gemeldet + AUF_EINMAL)))
                if bezahlt <= kommt < ende:
                    karte(offen[kommt][1])
                    bezahlt += 1
                yield stueck
        finally:  # Hat das Geraet abgebrochen, ist alles wieder frei, was noch nicht unterwegs war.
            rest = {n: k for n, k in offen.items() if n >= nummer + voraus}
            haushalt.zaehlen(wer, lesen=-sum(k[0] for k in rest.values()),
                             daten=-sum(k[1] for k in rest.values()))
            karte(-sum(k[1] for n, k in rest.items() if n < bezahlt))
    # Eine ganze Datei kommt ganz oder gar nicht. Ein Video zahlt Teil fuer Teil.
    start = min(ende, erste + voraus + 1) if stueckweise else ende
    karte(sum(kosten(n)[1] for n in range(erste, start)))
    return stuecke(melden(range(erste, start)), start)


def vorschau(wer: str, kennung: str, datei: dict[str, Any]) -> bytes | None:
    if not datei.get("vorschau"):
        return None
    anmelden(wer, 0, 1, 2 * int(datei["vorschau"]))
    gelesen = Lager(wer).lesen(_vorschaupfad(kennung), frisch=False)
    return krypto.auf(gelesen.daten, f"v/{kennung}") if gelesen else None


# -- Hochladen ------------------------------------------------------------------------------------

#: Laufende Uploads je Konto: Kennung -> (Bytes, wann). Nur im Arbeitsspeicher dieser Instanz.
_OFFEN: dict[str, dict[str, tuple[int, float]]] = {}
#: Was gerade fertig wurde, nimmt keine Teile mehr an.
_ABGESCHLOSSEN: OrderedDict[str, None] = OrderedDict()
#: Teile, die dieser Server selbst angenommen hat. So muss er sie zum Pruefen nicht noch einmal
#: aus dem Speicher holen (schneller, und die Datenmenge ist begrenzt).
_TEILE: OrderedDict[tuple[str, int], bytes] = OrderedDict()
MAX_TEILE = 160_000_000


def _teil_merken(kennung: str, nummer: int, daten: bytes) -> None:
    with _SPERRE:
        _TEILE[kennung, nummer] = daten
        _begrenzt(_TEILE, MAX_TEILE)


def _teile_nehmen(kennung: str, anzahl: int) -> bytes:
    """Die ganze Datei, wenn alle Teile noch da sind. Danach ist der Platz wieder frei."""
    with _SPERRE:
        teile = [_TEILE.pop((kennung, n), None) for n in range(anzahl)]
    return b"" if None in teile else b"".join(t for t in teile if t)


def _kosten(groesse: int) -> Verbrauch:
    """Was ein Upload hoechstens verbraucht: annehmen, fuer Ai-guard holen, zu ClamAV schicken."""
    teile = -(-groesse // TEIL)
    return [teile + 3, 2 * teile + 2, 4 * groesse]


def _offen_dazu(wer: str, kennung: str, groesse: int) -> int:
    """Merkt sich den Upload. Returns: so viele Bytes laedt dieses Konto gerade hoch."""
    jetzt = time.monotonic()
    with _SPERRE:
        eigene = {i: e for i, e in _OFFEN.get(wer, {}).items()
                  if jetzt - e[1] < OFFEN_SEKUNDEN and i != kennung}
        summe = sum(e[0] for e in eigene.values()) + groesse
        if summe > MAX_OFFEN:
            raise Fehler("Es laufen schon viele Uploads. Warte, bis sie fertig sind.", 429)
        eigene[kennung] = (groesse, jetzt)
        _OFFEN[wer] = eigene
    return summe


def _offen_weg(wer: str, kennung: str, *, fertig: bool = False) -> None:
    with _SPERRE:
        _OFFEN.get(wer, {}).pop(kennung, None)
        if not _OFFEN.get(wer):
            _OFFEN.pop(wer, None)
        if fertig:
            _ABGESCHLOSSEN[kennung] = None
            while len(_ABGESCHLOSSEN) > 2000:
                _ABGESCHLOSSEN.popitem(last=False)


def hochladen_start(wer: str, name: Any, groesse: Any, ordner: Any) -> dict[str, Any]:
    sauber = name_pruefen(name, "Dateiname")
    if not isinstance(groesse, int) or isinstance(groesse, bool) or groesse <= 0:
        raise Fehler("Die Datei ist leer.")
    if groesse > MAX_DATEI:
        raise Fehler("Die Datei ist zu groß. Möglich sind höchstens 100 MB.", 413)
    kennung = secrets.token_hex(12)
    teile = -(-groesse // TEIL)

    def tun(stand: Stand) -> str:
        ziel = _ordner_da(stand, ordner)
        _platz_pruefen(stand, groesse)
        laeuft = _offen_dazu(wer, kennung, groesse)
        platz = belegt(stand) + laeuft
        zaehler = _zaehler(stand)
        bedarf = [sum(n) for n in zip(zaehler["v"], haushalt.offen(wer), _kosten(groesse),
                                      strict=True)]
        if not _reicht(zaehler, platz, bedarf):
            # Notfalls weichen danach alte Dateien (``_einpassen``). Hier zaehlt nur, ob das reicht.
            haushalt.reservieren(wer, platz, bedarf, notfalls=_bleibt(stand) + laeuft)
        return ziel
    try:
        ziel = nachsehen(wer, tun)
    except Fehler:
        _offen_weg(wer, kennung)
        raise
    clamav.wecken()
    marke = krypto.marke("hochladen", {"k": wer, "id": kennung, "n": sauber, "g": groesse,
                                       "o": ziel, "roh": aiguard.name_verdacht(str(name or ""))},
                         6 * 3600)
    # "geloescht" liest noch, wer die App vom 23.12.2026 in einem offenen Tab hat.
    return {"marke": marke, "teil": TEIL, "teile": teile, "geloescht": []}


def _einpassen(wer: str, stand: Stand, jetzt: int, neue: str) -> list[dict[str, Any]]:
    """Haben andere den gemeinsamen Speicher belegt, weichen fuer die neue Datei die eigenen
    aeltesten.

    Erst jetzt, wo sie geprueft und angekommen ist: Ein Upload, der abbricht oder ein Virus ist,
    kostet nie eine alte Datei. Bis hierher liegt kurz beides im Speicher. Das ist in Ordnung, denn
    Vercel rechnet mit dem Mittel des ganzen Monats.
    """
    zaehler = _zaehler(stand)
    bedarf = [a + b for a, b in zip(zaehler["v"], haushalt.offen(wer), strict=True)]
    bedarf[0] += 1  # das Verzeichnis selbst
    if _reicht(zaehler, belegt(stand), bedarf):
        return []
    zusage = haushalt.reservieren(wer, belegt(stand), bedarf, notfalls=_bleibt(stand, neue))
    stand["zaehler"] = {**zaehler, **_zugesichert(zusage), "tag": haushalt.heute()}
    return _aelteste_weg(stand, jetzt, zusage.platz + 1, "eng", neue)


def _platz_pruefen(stand: Stand, groesse: int) -> None:
    """Passt die Datei hinein, wenn das Aufraeumen danach Platz macht?"""
    fest = sum(int(d["groesse"]) for d in stand["dateien"].values() if d.get("fav"))
    if groesse > grenze() * VOLL:
        raise Fehler("Die Datei ist zu groß für deinen Speicher.", 413)
    if fest + groesse > grenze() * VOLL:
        raise Fehler("Dein Speicher ist voll. Fast alles ist als Favorit markiert und wird darum "
                     "nicht gelöscht. Lösch etwas oder nimm Sterne weg.", 507)
    if len(stand["dateien"]) >= MAX_DATEIEN:
        raise Fehler("Mehr als 5.000 Dateien gehen nicht. Lösch erst etwas.", 507)


def _marke(marke: str, wer: str = "") -> dict[str, Any]:
    """Die Angaben zum Upload. *wer*: nur, wenn sie zu diesem Konto gehoeren."""
    try:
        angaben = krypto.marke_lesen("hochladen", marke)
    except krypto.KryptoFehler as exc:
        raise Fehler("Das Hochladen hat zu lange gedauert. Fang noch einmal an.") from exc
    if wer and angaben["k"] != wer:
        raise Fehler("Dieses Hochladen gehört zu einem anderen Konto.", 403)
    return angaben


def hochladen_teil(marke: str, nummer: int, daten: bytes) -> None:
    """Nimmt einen Teil an. Die unterschriebene Marke reicht als Ausweis (spart Zugriffe)."""
    angaben = _marke(marke)
    groesse = int(angaben["g"])
    teile = -(-groesse // TEIL)
    soll = TEIL if nummer < teile - 1 else groesse - TEIL * (teile - 1)
    if not 0 <= nummer < teile or len(daten) != soll:
        raise Fehler("Dieser Teil passt nicht zur Datei. Fang noch einmal an.")
    if angaben["id"] in _ABGESCHLOSSEN:
        raise Fehler("Diese Datei ist schon fertig.", 409)
    wer = str(angaben["k"])
    _SCHREIBEN.zugriff(wer)
    anmelden(wer, 1, 0, len(daten))
    speicher.holen().schreiben(_teilpfad(angaben["id"], nummer),
                               krypto.zu(daten, f"d/{angaben['id']}/{nummer}"))
    _teil_merken(angaben["id"], nummer, daten)


#: Fertigmelden und Abbrechen laufen je Upload nacheinander. Nach einem Funkloch fragt das Handy
#: noch einmal nach, waehrend die erste Pruefung noch laeuft: Der zweite Aufruf wartet dann und
#: bekommt dieselbe Antwort, statt der fertigen Datei die Teile wegzunehmen.
_NACHEINANDER = [threading.Lock() for _ in range(64)]


def _nacheinander(kennung: str) -> threading.Lock:
    return _NACHEINANDER[int(kennung[:8], 16) % len(_NACHEINANDER)]


def _reste_weg(wer: str, kennung: str, datei: dict[str, Any]) -> None:
    """Loescht, was von einem gescheiterten Upload uebrig ist -- nie eine Datei, die doch in der
    Liste steht (ein anderer Server kann schneller gewesen sein). Im Zweifel raeumt die Nacht auf.
    """
    _teile_nehmen(kennung, int(datei["teile"]))
    try:
        if kennung in _holen(wer)[0]["dateien"]:
            return
    except (Fehler, speicher.SpeicherFehler, krypto.KryptoFehler):
        return
    speicher.holen().loeschen(_pfade(kennung, datei))


def hochladen_abbruch(wer: str, marke: str) -> None:
    angaben = _marke(marke, wer)
    kennung = str(angaben["id"])
    with _nacheinander(kennung):
        _offen_weg(wer, kennung)
        _reste_weg(wer, kennung, {"teile": -(-int(angaben["g"]) // TEIL)})


def _bild_lesen(text: Any) -> bytes:
    """Das kleine Vorschaubild vom Geraet (JPEG oder WebP) -- alles andere faellt weg."""
    if not isinstance(text, str) or not text or len(text) > MAX_VORSCHAU * 4 // 3 + 8:
        return b""
    try:
        bild = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return b""
    webp = bild[:4] == b"RIFF" and bild[8:12] == b"WEBP"
    return bild if webp or bild[:3] == b"\xff\xd8\xff" else b""


def hochladen_fertig(wer: str, marke: str, bild: Any = None) -> dict[str, Any]:
    """Setzt die Teile zusammen, laesst Ai-guard und ClamAV pruefen und nimmt die Datei auf.

    Gefaehrliches wird sofort geloescht und kommt nie ins Verzeichnis.
    """
    angaben = _marke(marke, wer)
    with _nacheinander(str(angaben["id"])):
        return _aufnehmen(wer, angaben, bild)


def _aufnehmen(wer: str, angaben: dict[str, Any], bild: Any) -> dict[str, Any]:
    kennung, name, groesse = str(angaben["id"]), str(angaben["n"]), int(angaben["g"])
    if kennung in laden(wer)[0]["dateien"]:  # Die Antwort ging verloren, das Geraet fragt nach.
        return {"id": kennung, "geloescht": []}
    datei: dict[str, Any] = {"name": name, "groesse": groesse, "teile": -(-groesse // TEIL)}
    daten = _teile_nehmen(kennung, datei["teile"])
    if len(daten) != groesse:
        daten = ganz(wer, kennung, datei, frisch=True)
    datei["pruef"] = pruefsummen(daten)
    fund = aiguard.pruefen(name, daten, roher_name_verdaechtig=bool(angaben.get("roh")))
    haushalt.zaehlen(wer, 0, *clamav.kosten(groesse))  # Zugesichert ist es seit dem Start.
    aiguard.mit_clamav(fund, kennung, datei, daten)
    if fund.stufe == aiguard.GEFAHR:
        _offen_weg(wer, kennung, fertig=True)
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise Fehler("Ai-guard hat die Datei gelöscht: " + " ".join(fund.gruende), 422)
    kleines = _bild_lesen(bild)
    if kleines:
        haushalt.zaehlen(wer, schreiben=1)
        speicher.holen().schreiben(_vorschaupfad(kennung), krypto.zu(kleines, f"v/{kennung}"))
    jetzt = int(time.time())
    datei.update({"mime": mime_von(name, daten[:4096]), "art": art_von(name), "ordner": "",
                  "hoch": jetzt, "ab": jetzt, "fav": False, "vorschau": len(kleines),
                  "schutz": fund.als_dict()})

    def tun(stand: Stand) -> list[dict[str, Any]]:
        if kennung in stand["dateien"]:
            return []
        _platz_pruefen(stand, groesse)
        # Wurde der Ordner inzwischen geloescht, landet die Datei ganz oben statt nirgends.
        datei["ordner"] = angaben["o"] if angaben["o"] in stand["ordner"] else ""
        datei["name"] = _freier_name(stand, name, datei["ordner"])
        stand["dateien"][kennung] = datei
        return (_aufraeumen(stand, jetzt, behalten=kennung)
                + _einpassen(wer, stand, jetzt, kennung))
    try:
        weg = aendern(wer, tun)
    except Fehler:
        _offen_weg(wer, kennung)
        _reste_weg(wer, kennung, datei)
        raise
    _offen_weg(wer, kennung, fertig=True)
    _weg(weg)
    return {"id": kennung, "geloescht": [w["name"] for w in weg]}


def nachpruefen(wer: str, kennung: str) -> dict[str, Any]:
    """Prueft eine Datei noch einmal -- etwa, weil ClamAV beim Hochladen nicht erreichbar war."""
    datei = datei_holen(wer, kennung)
    anmelden(wer, 0, *clamav.kosten(int(datei["groesse"])))
    daten = ganz(wer, kennung, datei)
    fund = aiguard.pruefen(datei["name"], daten)
    datei["pruef"] = pruefsummen(daten)
    aiguard.mit_clamav(fund, kennung, datei, daten)
    schlecht = fund.stufe == aiguard.GEFAHR

    def tun(stand: Stand) -> None:
        eintrag = stand["dateien"].get(kennung)
        if eintrag is None:
            raise Fehler("Diese Datei gibt es nicht mehr.", 404)
        if schlecht:
            del stand["dateien"][kennung]
            _protokoll(stand, eintrag["name"], int(time.time()), "virus")
        else:
            eintrag.update(schutz=fund.als_dict(), pruef=datei["pruef"])
    aendern(wer, tun, frei=schlecht)
    if schlecht:
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise Fehler("Ai-guard hat die Datei gelöscht: " + " ".join(fund.gruende), 422)
    return fund.als_dict()


# -- Aufraeumen -----------------------------------------------------------------------------------

def ablauf(datei: dict[str, Any], tage: int) -> int | None:
    """Wann die Frist dieser Datei endet -- None: nie (Favorit oder keine Frist)."""
    if datei.get("fav") or not tage:
        return None
    return max(int(datei["hoch"]), int(datei.get("ab", 0))) + tage * TAG


def _aufraeumen(stand: Stand, jetzt: int, behalten: str = "") -> list[dict[str, Any]]:
    """Nimmt Dateien aus dem Verzeichnis: erst abgelaufene, dann bei 80 % die aeltesten."""
    tage = int(stand["einst"].get("tage", 90))
    weg = []
    for kennung, datei in list(stand["dateien"].items()):
        ende = ablauf(datei, tage)
        if ende is not None and ende <= jetzt and kennung != behalten:
            weg.append(_nehmen(stand, kennung, jetzt, "frist"))
    return weg + _aelteste_weg(stand, jetzt, grenze() * SCHWELLE, "voll", behalten)


def _aelteste_weg(stand: Stand, jetzt: int, unter: float, grund: str,
                  behalten: str = "") -> list[dict[str, Any]]:
    """Nimmt die aeltesten Dateien heraus, bis weniger als *unter* Bytes belegt sind."""
    weg = []
    voll = belegt(stand)
    for kennung, datei in sorted(stand["dateien"].items(), key=lambda e: (e[1]["hoch"], e[0])):
        if voll < unter:
            break
        if not datei.get("fav") and kennung != behalten:
            voll -= _platz(datei)
            weg.append(_nehmen(stand, kennung, jetzt, grund))
    return weg


def _nehmen(stand: Stand, kennung: str, jetzt: int, grund: str) -> dict[str, Any]:
    """Nimmt eine Datei aus dem Verzeichnis. Returns: was ``_weg`` danach loescht."""
    datei = stand["dateien"].pop(kennung)
    _protokoll(stand, datei["name"], jetzt, grund)
    return {"name": datei["name"], "pfade": _pfade(kennung, datei)}


def _protokoll(stand: Stand, name: str, wann: int, grund: str) -> None:
    stand["protokoll"].insert(0, {"name": name, "wann": wann, "grund": grund})
    del stand["protokoll"][PROTOKOLL:]


def _weg(liste: list[dict[str, Any]]) -> None:
    pfade = [p for w in liste for p in w["pfade"]]
    if pfade:
        speicher.holen().loeschen(pfade)


def aufraeumen_taeglich() -> dict[str, int]:
    """Einmal am Tag (Vercel Cron): Fristen, 80-%-Grenze, offene Pruefungen und Reste.

    Reste sind Teile abgebrochener Uploads und geloeschter Konten. Laesst sich auch nur *ein*
    Verzeichnis nicht lesen, bleiben sie liegen -- sonst gaelten dessen Dateien als Reste.
    """
    jetzt = int(time.time())
    # Erst auflisten, dann die Verzeichnisse lesen: So gilt eine Datei, die gerade erst fertig
    # wurde, nie als Rest. Dazu kommt ein Tag Abstand -- eine Marke gilt sechs Stunden.
    vorhanden = speicher.holen().auflisten(wurzel())
    register, fassung = haushalt.laden()
    zahl = {"geloescht": 0, "geprueft": 0, "reste": 0}
    if fassung is None:
        return zahl
    bekannt: set[str] = set()
    platz: dict[str, int] = {}
    verbrauch: dict[str, tuple[int, Verbrauch]] = {}
    alle_lesbar = True
    for wer in register["konten"]:
        try:
            stand = _konto_aufraeumen(wer, jetzt, zahl)
        except (Fehler, speicher.SpeicherFehler, krypto.KryptoFehler) as exc:
            print(f"[Drive] Aufraeumen: {type(exc).__name__} bei einem Konto", file=sys.stderr,
                  flush=True)
            alle_lesbar = False
            continue
        bekannt |= set(stand["dateien"])
        zaehler = stand.get("zaehler") or {"tag": 0, "a": 0, "v": [0, 0, 0]}
        ruht = haushalt.heute() - zaehler["tag"]
        if ruht > 0:
            platz[wer] = belegt(stand)
        if ruht >= RUHIG:
            verbrauch[wer] = (zaehler["a"], zaehler["v"])
    haushalt.abgleichen(platz, verbrauch)
    reste = [pfad for pfad, zeit in vorhanden if alle_lesbar and zeit < jetzt - TAG
             and _ist_rest(pfad.removeprefix(wurzel()), register, bekannt)]
    if reste:
        speicher.holen().loeschen(reste)
    zahl["reste"] = len(reste)
    return zahl


def _konto_aufraeumen(wer: str, jetzt: int, zahl: dict[str, int]) -> Stand:
    stand = _holen(wer, frisch=False)[0]
    vorher = sum(zahl.values())
    if _aufraeumen(stand, jetzt):  # nur schreiben, wenn es wirklich etwas zu tun gibt
        weg = aendern(wer, lambda s: _aufraeumen(s, jetzt), frei=True)
        _weg(weg)
        zahl["geloescht"] += len(weg)
    for kennung, datei in list(stand["dateien"].items()):
        if zahl["geprueft"] < 10 and datei["schutz"].get("clamav") == "offen" and clamav.an():
            zahl["geprueft"] += 1
            try:
                nachpruefen(wer, kennung)
            except Fehler as exc:
                zahl["geloescht"] += exc.status == 422
    return _holen(wer)[0] if sum(zahl.values()) > vorher else stand


def _ist_rest(pfad: str, register: dict[str, Any], bekannt: set[str]) -> bool:
    bereich, _, name = pfad.partition("/")
    if bereich == "k":
        return name not in register["konten"]
    if bereich in ("d", "v"):
        return name.split("/")[0] not in bekannt
    return pfad == "index"  # das eine Verzeichnis vom ersten Tag, laengst umgezogen


def konto_loeschen(wer: str) -> None:
    """Loescht ein Konto mit allen Dateien und Links."""
    stand, _ = laden(wer)
    verbrauch = [max(0, a + b) for a, b in zip(_zaehler(stand)["v"], haushalt.offen(wer),
                                               strict=True)]
    # Zuerst der Eintrag: Bleibt danach etwas liegen, raeumt es die Nacht weg.
    haushalt.austragen(wer, verbrauch)
    _vergessen(wer)
    speicher.holen().loeschen([wurzel() + _pfad(wer),
                               *(p for i, d in stand["dateien"].items() for p in _pfade(i, d))])


def frist_setzen(wer: str, tage: Any) -> None:
    if tage not in TAGE or isinstance(tage, bool):
        raise Fehler("Diese Frist gibt es nicht.")

    def tun(stand: Stand) -> None:
        # Eine kuerzere Frist zaehlt ab heute -- niemand verliert dadurch sofort Dateien.
        if tage and (not stand["einst"].get("tage") or tage < stand["einst"]["tage"]):
            for datei in stand["dateien"].values():
                datei["ab"] = int(time.time())
        stand["einst"]["tage"] = tage
    aendern(wer, tun)


# -- Ansicht --------------------------------------------------------------------------------------

def schutz_von(datei: dict[str, Any]) -> dict[str, Any]:
    """Das Ergebnis der Pruefung. Ohne Angabe zu ClamAV (aeltere Datei) gilt sie als offen."""
    return {"clamav": "offen" if clamav.an() else "", **datei["schutz"]}


def teilbar(datei: dict[str, Any]) -> bool:
    """Weitergeben darf man nur, was beide Pruefungen bestanden hat."""
    schutz = schutz_von(datei)
    return schutz["stufe"] == aiguard.SAUBER and schutz["clamav"] in ("", "sauber")


def ansicht(stand: Stand) -> dict[str, Any]:
    """Alles fuer die Oberflaeche in einer Antwort (Sortieren und Suchen macht das Geraet)."""
    tage = int(stand["einst"].get("tage", 90))
    dateien = [{"id": i, "name": d["name"], "groesse": d["groesse"], "art": d["art"],
                "mime": d["mime"], "ordner": d["ordner"], "hoch": d["hoch"],
                "fav": bool(d.get("fav")), "vorschau": bool(d.get("vorschau")),
                "ende": ablauf(d, tage), "schutz": schutz_von(d), "teilbar": teilbar(d),
                "ansehbar": bool(ansehen_als(d["name"], d["mime"]))}
               for i, d in stand["dateien"].items()]
    return {"nr": nummer(stand), "dateien": dateien,
            "ordner": [{"id": i, "name": o["name"], "in": o["in"]}
                       for i, o in stand["ordner"].items()],
            # ``frei``: Mehr hatten die anderen Konten bei der letzten Zusage nicht uebrig.
            "speicher": {"belegt": belegt(stand), "grenze": grenze(), "schwelle": SCHWELLE,
                         "frei": min(grenze(), _zaehler(stand).get("frei", grenze()))},
            "tage": tage, "fristen": list(TAGE), "max_datei": MAX_DATEI,
            "protokoll": stand["protokoll"][:20], "name": (stand["konto"] or {}).get("name", ""),
            "clamav": clamav.an()}
