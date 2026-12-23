"""Die Ablage eines Kontos: Verzeichnis, Hochladen in Teilen, Ordner, Favoriten, Aufraeumen.

Jedes Konto hat *ein* verschluesseltes Verzeichnis (``k/<konto>``). Jede Aenderung liest es,
aendert es und schreibt es nur zurueck, wenn es niemand inzwischen geaendert hat -- so gehen Handy
und Tablet sich nicht in die Quere. Eine Datei findet nur, in wessen Verzeichnis sie steht.

Aufraeumen (``aufraeumen_taeglich`` und nach jedem Hochladen), Favoriten bleiben immer:
1. Dateien, deren Frist vorbei ist (Einstellung, Vorgabe 90 Tage).
2. Ist der Speicher des Kontos zu 80 % voll, die aeltesten, bis er wieder darunter liegt.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from drive import aiguard, clamav, haushalt, krypto, speicher
from drive.arten import art_von, mime_von
from drive.gemeinsam import TAG, Bremse, Fehler, Stand, wurzel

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
            "protokoll": [], "links": {}}


# -- Verzeichnis --------------------------------------------------------------------------------

_MERKER: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
_SPERRE = threading.Lock()


def _pfad(wer: str) -> str:
    if not haushalt.KENNUNG.fullmatch(wer):
        raise Fehler("Melde dich zuerst an.", 401)
    return "k/" + wer


def _merken(wer: str, text: bytes, fassung: str) -> None:
    with _SPERRE:
        _MERKER.pop(wer, None)
        if fassung:
            _MERKER[wer] = (text, fassung, time.monotonic())
            while len(_MERKER) > 30:
                _MERKER.popitem(last=False)


def _gemerkt(wer: str) -> tuple[Stand, str] | None:
    with _SPERRE:
        eintrag = _MERKER.get(wer)
    if eintrag is None or time.monotonic() - eintrag[2] > FRISCH:
        return None
    return json.loads(eintrag[0]), eintrag[1]


def laden(wer: str) -> tuple[Stand, str]:
    """Das Verzeichnis eines Kontos, frisch aus dem Speicher, und seine Fassung."""
    pfad = _pfad(wer)
    _LESEN.zugriff(wer)
    gelesen = speicher.holen().lesen(wurzel() + pfad)
    if gelesen is None:
        _merken(wer, b"", "")
        raise Fehler("Dieses Konto gibt es nicht mehr.", 401)
    text = krypto.auf(gelesen[0], pfad)
    stand = json.loads(text)
    if not isinstance(stand, dict) or stand.get("v") != 1:
        raise speicher.SpeicherFehler("Das Verzeichnis hat ein unbekanntes Format.")
    _merken(wer, text, gelesen[1])
    return stand, gelesen[1]


def nachsehen(wer: str, tun: Callable[[Stand], T]) -> T:
    """Liest etwas nach. Fehlt es im gemerkten Stand, schaut es noch einmal frisch nach."""
    gemerkt = _gemerkt(wer)
    if gemerkt:
        try:
            return tun(gemerkt[0])
        except Fehler:
            pass
    return tun(laden(wer)[0])


def _packen(stand: Stand) -> bytes:
    return json.dumps(stand, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def anlegen(wer: str, stand: Stand) -> None:
    text = _packen(stand)
    pfad = _pfad(wer)
    _merken(wer, text, speicher.holen().schreiben(wurzel() + pfad, krypto.zu(text, pfad), neu=True))


def aendern(wer: str, tun: Callable[[Stand], T], *, kosten: int = 0, frei: bool = False) -> T:
    """Aendert das Verzeichnis. Hat inzwischen jemand geschrieben, beginnt es von vorn.

    *kosten*: Schreibvorgaenge, die sonst noch dazugehoeren (Teile einer Datei). *frei*: geht auch,
    wenn das Konto fuer diesen Monat nichts mehr uebrig hat (Loeschen).
    """
    pfad = _pfad(wer)
    _SCHREIBEN.zugriff(wer)
    # Der Stand aus der Anmeldung reicht fuer den ersten Versuch: Geschrieben wird nur, wenn er
    # noch gilt.
    gemerkt = _gemerkt(wer)
    for versuch in range(8):
        stand, fassung = gemerkt or laden(wer)
        try:
            ergebnis = tun(stand)
        except Fehler:
            if gemerkt is None:
                raise
            gemerkt = None  # Vielleicht war nur der gemerkte Stand zu alt.
            continue
        _links_pflegen(stand)
        _buchen(wer, stand, 1 + kosten, frei)
        text = _packen(stand)
        try:
            neu = speicher.holen().schreiben(wurzel() + pfad, krypto.zu(text, pfad),
                                             nur_wenn=fassung)
        except speicher.Veraltet:
            if gemerkt is None:
                time.sleep((50 + secrets.randbelow(200)) / 1000 * (versuch + 1))
            gemerkt = None
            continue
        _merken(wer, text, neu)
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


def belegt(stand: Stand) -> int:
    return sum(int(d["groesse"]) + int(d.get("vorschau") or 0) for d in stand["dateien"].values())


# -- Platz und Schreibvorgaenge (siehe haushalt) ------------------------------------------------

def _zaehler(stand: Stand) -> dict[str, Any]:
    zaehler: dict[str, Any] = stand.setdefault(
        "zaehler", {"tag": "", "benutzt": 0, "platz": 0, "schreiben": 0})
    if zaehler["tag"][:7] != haushalt.heute()[:7]:
        zaehler.update(tag="", benutzt=0, schreiben=0)
    return zaehler


def _reicht(zaehler: dict[str, Any], platz: int, schreiben: int) -> bool:
    """Die Zusage gilt einen Tag -- nachts gibt der Haushalt Ungenutztes wieder frei."""
    return bool(zaehler["tag"] == haushalt.heute() and platz <= zaehler["platz"]
                and schreiben <= zaehler["schreiben"])


def _buchen(wer: str, stand: Stand, anzahl: int, frei: bool) -> None:
    zaehler = _zaehler(stand)
    zaehler["benutzt"] += anzahl
    if _reicht(zaehler, belegt(stand), zaehler["benutzt"]):
        return
    try:
        platz, schreiben = haushalt.reservieren(wer, belegt(stand), zaehler["benutzt"] + 1)
    except Fehler as exc:
        if frei and exc.status != 401:
            zaehler["tag"] = zaehler["tag"] or haushalt.heute()[:7]
            return
        raise
    zaehler.update(tag=haushalt.heute(), platz=platz, schreiben=schreiben,
                   benutzt=zaehler["benutzt"] + 1)


# -- Namen und Ordner -----------------------------------------------------------------------------

_VERBOTEN = re.compile(r'[\x00-\x1f\x7f/\\<>:"|?*\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]')


def name_pruefen(name: Any, was: str = "Name") -> str:
    sauber = " ".join(_VERBOTEN.sub(" ", unicodedata.normalize("NFC", str(name or ""))).split())
    sauber = sauber.strip(". ")
    if len(sauber) > 180:
        stamm, punkt, endung = sauber.rpartition(".")
        sauber = (stamm[:170 - len(endung)] + punkt + endung if punkt and len(endung) <= 12
                  else sauber[:180]).strip()
    if not sauber:
        raise Fehler(f"Der {was} ist leer oder enthält nur ungültige Zeichen.")
    return sauber


def _freier_name(stand: Stand, name: str, ordner: str, ausser: str = "") -> str:
    """„Foto.jpg“ gibt es schon -> „Foto (2).jpg“."""
    vergeben = {d["name"].casefold() for i, d in stand["dateien"].items()
                if d["ordner"] == ordner and i != ausser}
    if name.casefold() not in vergeben:
        return name
    stamm, punkt, endung = name.rpartition(".")
    if not stamm:
        stamm, punkt, endung = name, "", ""
    nummer = 2
    while f"{stamm} ({nummer}){punkt}{endung}".casefold() in vergeben:
        nummer += 1
    return f"{stamm} ({nummer}){punkt}{endung}"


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
        endung = "." + datei["name"].rpartition(".")[2] if "." in datei["name"] else ""
        neu = sauber if sauber.casefold().endswith(endung.casefold()) else sauber + endung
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


def inhalt(kennung: str, datei: dict[str, Any], von: int = 0, bis: int | None = None, *,
           frisch: bool = False) -> Iterator[bytes]:
    """Der Inhalt von Byte *von* bis *bis* (einschliesslich) -- Teil fuer Teil entschluesselt.

    Jeder Teil muss zu der Pruefsumme passen, die beim Pruefen auf Viren entstand. Sonst koennte
    jemand nach der Pruefung einen Teil austauschen (die Marke zum Hochladen gilt noch) und den
    Link mit einem ganz anderen Inhalt verschicken.
    """
    ende = int(datei["groesse"]) - 1 if bis is None else bis
    if ende < von:
        return
    lager = speicher.holen()
    nummern = range(von // TEIL, ende // TEIL + 1)
    summen = datei.get("pruef")

    def teil(nummer: int) -> bytes:
        gelesen = lager.lesen(_teilpfad(kennung, nummer), frisch=frisch)
        if gelesen is None:
            raise speicher.SpeicherFehler("Ein Teil der Datei fehlt.")
        daten = krypto.auf(gelesen[0], f"d/{kennung}/{nummer}")
        if summen is not None and (nummer >= len(summen) or _summe(daten) != summen[nummer]):
            raise speicher.SpeicherFehler("Ein Teil der Datei ist nicht der geprüfte.")
        return daten

    # Immer zwei Teile voraus: schnell, ohne die ganze Datei im Arbeitsspeicher zu halten.
    with ThreadPoolExecutor(max_workers=2) as pool:
        wartend: list[tuple[int, Any]] = []
        for nummer in nummern:
            wartend.append((nummer, pool.submit(teil, nummer)))
            if len(wartend) > 2:
                yield _zuschnitt(*wartend.pop(0), von, ende)
        for eintrag in wartend:
            yield _zuschnitt(*eintrag, von, ende)


def _zuschnitt(nummer: int, kommend: Any, von: int, ende: int) -> bytes:
    daten: bytes = kommend.result()
    start = nummer * TEIL
    return daten[max(0, von - start):ende - start + 1]


def ganz(kennung: str, datei: dict[str, Any], *, frisch: bool = False) -> bytes:
    daten = b"".join(inhalt(kennung, datei, frisch=frisch))
    if len(daten) != int(datei["groesse"]):
        raise speicher.SpeicherFehler("Die Datei ist unvollständig.")
    return daten


def vorschau(kennung: str, datei: dict[str, Any]) -> bytes | None:
    if not datei.get("vorschau"):
        return None
    gelesen = speicher.holen().lesen(_vorschaupfad(kennung), frisch=False)
    return krypto.auf(gelesen[0], f"v/{kennung}") if gelesen else None


# -- Hochladen ------------------------------------------------------------------------------------

#: Laufende Uploads je Konto: Kennung -> (Bytes, wann). Nur im Arbeitsspeicher dieser Instanz.
_OFFEN: dict[str, dict[str, tuple[int, float]]] = {}
#: Was gerade fertig wurde, nimmt keine Teile mehr an.
_ABGESCHLOSSEN: OrderedDict[str, None] = OrderedDict()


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
        platz = belegt(stand) + _offen_dazu(wer, kennung, groesse)
        zaehler = _zaehler(stand)
        schreiben = zaehler["benutzt"] + teile + 3
        if not _reicht(zaehler, platz, schreiben):
            haushalt.reservieren(wer, platz, schreiben)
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
    return {"marke": marke, "teil": TEIL, "teile": teile}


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
    _SCHREIBEN.zugriff(str(angaben["k"]))
    speicher.holen().schreiben(_teilpfad(angaben["id"], nummer),
                               krypto.zu(daten, f"d/{angaben['id']}/{nummer}"))


def hochladen_abbruch(wer: str, marke: str) -> None:
    angaben = _marke(marke, wer)
    _offen_weg(wer, angaben["id"])
    if angaben["id"] not in laden(wer)[0]["dateien"]:
        teile = -(-int(angaben["g"]) // TEIL)
        speicher.holen().loeschen([_teilpfad(angaben["id"], n) for n in range(teile)])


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
    kennung, name, groesse = str(angaben["id"]), str(angaben["n"]), int(angaben["g"])
    if kennung in laden(wer)[0]["dateien"]:  # Die Antwort ging verloren, das Geraet fragt nach.
        return {"id": kennung, "geloescht": []}
    datei: dict[str, Any] = {"name": name, "groesse": groesse, "teile": -(-groesse // TEIL)}
    daten = ganz(kennung, datei, frisch=True)
    datei["pruef"] = pruefsummen(daten)
    fund = aiguard.pruefen(name, daten, roher_name_verdaechtig=bool(angaben.get("roh")))
    aiguard.mit_clamav(fund, kennung, datei, daten)
    if fund.stufe == aiguard.GEFAHR:
        _offen_weg(wer, kennung, fertig=True)
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise Fehler("Ai-guard hat die Datei gelöscht: " + " ".join(fund.gruende), 422)
    kleines = _bild_lesen(bild)
    if kleines:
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
        return _aufraeumen(stand, jetzt, behalten=kennung)
    try:
        weg = aendern(wer, tun, kosten=datei["teile"] + bool(kleines))
    except Fehler:
        _offen_weg(wer, kennung)
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise
    _offen_weg(wer, kennung, fertig=True)
    _weg(weg)
    return {"id": kennung, "geloescht": [w["name"] for w in weg]}


def nachpruefen(wer: str, kennung: str) -> dict[str, Any]:
    """Prueft eine Datei noch einmal -- etwa, weil ClamAV beim Hochladen nicht erreichbar war."""
    datei = datei_holen(wer, kennung)
    daten = ganz(kennung, datei)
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
    dateien = stand["dateien"]
    weg: list[dict[str, Any]] = []

    def nehmen(kennung: str, grund: str) -> None:
        datei = dateien.pop(kennung)
        weg.append({"name": datei["name"], "pfade": _pfade(kennung, datei)})
        _protokoll(stand, datei["name"], jetzt, grund)

    for kennung, datei in list(dateien.items()):
        ende = ablauf(datei, tage)
        if ende is not None and ende <= jetzt and kennung != behalten:
            nehmen(kennung, "frist")
    schwelle = grenze() * SCHWELLE
    voll = belegt(stand)
    for kennung, datei in sorted(dateien.items(), key=lambda e: (e[1]["hoch"], e[0])):
        if voll < schwelle:
            break
        if not datei.get("fav") and kennung != behalten:
            voll -= int(datei["groesse"])
            nehmen(kennung, "voll")
    return weg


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
    Verzeichnis nicht lesen, bricht alles ab -- sonst gaelten dessen Dateien als Reste.
    """
    jetzt = int(time.time())
    # Erst auflisten, dann die Verzeichnisse lesen: So gilt eine Datei, die gerade erst fertig
    # wurde, nie als Rest. Dazu kommt ein Tag Abstand -- eine Marke gilt sechs Stunden.
    vorhanden = speicher.holen().auflisten(wurzel())
    register, fassung = haushalt.laden()
    if fassung is None:
        return {"geloescht": 0, "geprueft": 0, "reste": 0}
    geloescht = geprueft = 0
    bekannt: set[str] = set()
    ruhig: dict[str, int] = {}
    for wer in register["konten"]:
        stand, _ = laden(wer)
        vorher = geloescht + geprueft
        if _aufraeumen(stand, jetzt):  # nur schreiben, wenn es wirklich etwas zu tun gibt
            weg = aendern(wer, lambda s: _aufraeumen(s, jetzt), frei=True)
            _weg(weg)
            geloescht += len(weg)
        for kennung, datei in list(stand["dateien"].items()):
            if geprueft < 10 and datei["schutz"].get("clamav") == "offen" and clamav.an():
                geprueft += 1
                try:
                    nachpruefen(wer, kennung)
                except Fehler as exc:
                    geloescht += exc.status == 422
        if geloescht + geprueft > vorher:
            stand, _ = laden(wer)
        bekannt |= set(stand["dateien"])
        if stand.get("zaehler", {}).get("tag") != haushalt.heute():
            ruhig[wer] = belegt(stand)
    haushalt.abgleichen(ruhig)
    reste = [pfad for pfad, zeit in vorhanden if zeit < jetzt - TAG
             and _ist_rest(pfad.removeprefix(wurzel()), register, bekannt)]
    if reste:
        speicher.holen().loeschen(reste)
    return {"geloescht": geloescht, "geprueft": geprueft, "reste": len(reste)}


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
    # Zuerst der Eintrag: Bleibt danach etwas liegen, raeumt es die Nacht weg.
    haushalt.austragen(wer)
    _merken(wer, b"", "")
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
                "ende": ablauf(d, tage), "schutz": schutz_von(d), "teilbar": teilbar(d)}
               for i, d in stand["dateien"].items()]
    return {"dateien": dateien,
            "ordner": [{"id": i, "name": o["name"], "in": o["in"]}
                       for i, o in stand["ordner"].items()],
            "speicher": {"belegt": belegt(stand), "grenze": grenze(), "schwelle": SCHWELLE},
            "tage": tage, "fristen": list(TAGE), "max_datei": MAX_DATEI,
            "protokoll": stand["protokoll"][:20], "name": (stand["konto"] or {}).get("name", ""),
            "clamav": clamav.an()}
