"""Die Ablage: Verzeichnis der Dateien, Hochladen in Teilen, Ordner, Favoriten, Aufraeumen.

Alles steht in *einem* verschluesselten Verzeichnis (``index``). Jede Aenderung liest es, aendert
es und schreibt es nur zurueck, wenn es niemand inzwischen geaendert hat -- so gehen Handy und
Tablet sich nicht in die Quere.

Aufraeumen (``aufraeumen``), Favoriten bleiben immer:
1. Dateien, deren Frist vorbei ist (Einstellung, Vorgabe 90 Tage).
2. Ist der Speicher zu 80 % voll, die aeltesten, bis er wieder darunter liegt.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from drive import aiguard, krypto, speicher
from drive.arten import art_von, mime_von

T = TypeVar("T")
Stand = dict[str, Any]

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
TAG = 86_400
PROTOKOLL = 60


class Fehler(ValueError):
    """Eine Meldung fuer den Menschen vor dem Bildschirm."""

    def __init__(self, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.status = status


def grenze() -> int:
    """So viel passt hinein. Vorgabe 1 GB -- so viel ist bei Vercel kostenlos."""
    try:
        mb = int(os.environ.get("DRIVE_SPEICHER_MB", "1000"))
    except ValueError:
        mb = 1000
    return max(50, min(mb, 1_000_000)) * 1000 * 1000


def wurzel() -> str:
    """Vorschau-Fassungen bei Vercel fassen die echten Dateien nie an."""
    umgebung = os.environ.get("VERCEL_ENV", "production")
    return "drive/" if umgebung == "production" else "drive-vorschau/"


def leer() -> Stand:
    return {"v": 1, "konto": None, "einst": {"tage": 90}, "ordner": {}, "dateien": {},
            "protokoll": []}


# -- Verzeichnis --------------------------------------------------------------------------------

def laden() -> tuple[Stand, str | None]:
    """Das Verzeichnis und seine Fassung (None: es gibt noch keins)."""
    gelesen = speicher.holen().lesen(wurzel() + "index")
    if gelesen is None:
        return leer(), None
    stand = json.loads(krypto.auf(gelesen[0], "index"))
    if not isinstance(stand, dict) or stand.get("v") != 1:
        raise speicher.SpeicherFehler("Das Verzeichnis hat ein unbekanntes Format.")
    return stand, gelesen[1]


def aendern(tun: Callable[[Stand], T]) -> T:
    """Aendert das Verzeichnis. Hat inzwischen jemand geschrieben, beginnt es von vorn."""
    for versuch in range(8):
        stand, fassung = laden()
        ergebnis = tun(stand)
        daten = krypto.zu(json.dumps(stand, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8"), "index")
        try:
            speicher.holen().schreiben(wurzel() + "index", daten, nur_wenn=fassung,
                                       neu=fassung is None)
            return ergebnis
        except speicher.Veraltet:
            time.sleep((50 + secrets.randbelow(200)) / 1000 * (versuch + 1))
    raise Fehler("Gerade ändern zu viele Geräte gleichzeitig etwas. Versuch es gleich noch "
                 "einmal.", 409)


def belegt(stand: Stand) -> int:
    return sum(int(d["groesse"]) for d in stand["dateien"].values())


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


def ordner_anlegen(name: Any, eltern: Any) -> str:
    sauber = name_pruefen(name)

    def tun(stand: Stand) -> str:
        oben = _ordner_da(stand, eltern)
        if len(stand["ordner"]) >= MAX_ORDNER:
            raise Fehler("Mehr Ordner gehen nicht.")
        if any(o["in"] == oben and o["name"].casefold() == sauber.casefold()
               for o in stand["ordner"].values()):
            raise Fehler("Einen Ordner mit diesem Namen gibt es hier schon.")
        kennung = secrets.token_hex(6)
        stand["ordner"][kennung] = {"name": sauber, "in": oben}
        return kennung
    return aendern(tun)


def ordner_umbenennen(kennung: Any, name: Any) -> None:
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
    aendern(tun)


def ordner_loeschen(kennung: Any) -> int:
    """Loescht einen Ordner mit allem darin. Returns: Zahl der geloeschten Dateien."""
    def tun(stand: Stand) -> list[str]:
        if not _ordner_da(stand, kennung):
            raise Fehler("Diesen Ordner gibt es nicht mehr.", 404)
        weg = _unterordner(stand, str(kennung))
        for ordner in weg:
            del stand["ordner"][ordner]
        dateien = [i for i, d in stand["dateien"].items() if d["ordner"] in weg]
        return [pfad for i in dateien for pfad in _pfade(i, stand["dateien"].pop(i))]
    pfade = aendern(tun)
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


def datei_holen(kennung: str) -> dict[str, Any]:
    stand, _ = laden()
    datei = stand["dateien"].get(kennung)
    if not datei:
        raise Fehler("Diese Datei gibt es nicht mehr.", 404)
    return dict(datei)


def _mehrere(kennungen: Any) -> list[str]:
    if not isinstance(kennungen, list) or not kennungen or len(kennungen) > MAX_DATEIEN:
        raise Fehler("Es ist keine Datei gewählt.")
    return [str(k) for k in kennungen]


def umbenennen(kennung: Any, name: Any) -> str:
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
    return aendern(tun)


def verschieben(kennungen: Any, ordner: Any) -> None:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> None:
        ziel = _ordner_da(stand, ordner)
        for kennung in alle:
            datei = stand["dateien"].get(kennung)
            if datei and datei["ordner"] != ziel:
                datei["name"] = _freier_name(stand, datei["name"], ziel, kennung)
                datei["ordner"] = ziel
    aendern(tun)


def favorit(kennungen: Any, an: bool) -> None:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> None:
        for kennung in alle:
            datei = stand["dateien"].get(kennung)
            if datei and bool(datei.get("fav")) != an:
                datei["fav"] = an
                # Die Frist beginnt neu: Wer einen alten Favoriten abwaehlt, soll ihn nicht
                # schon in der naechsten Nacht verlieren.
                datei["ab"] = int(time.time())
    aendern(tun)


def loeschen(kennungen: Any) -> int:
    alle = _mehrere(kennungen)

    def tun(stand: Stand) -> tuple[int, list[str]]:
        weg = [k for k in dict.fromkeys(alle) if k in stand["dateien"]]
        return len(weg), [p for k in weg for p in _pfade(k, stand["dateien"].pop(k))]
    anzahl, pfade = aendern(tun)
    speicher.holen().loeschen(pfade)
    return anzahl


def inhalt(kennung: str, datei: dict[str, Any], von: int = 0,
           bis: int | None = None) -> Iterator[bytes]:
    """Der Inhalt von Byte *von* bis *bis* (einschliesslich) -- Teil fuer Teil entschluesselt."""
    ende = int(datei["groesse"]) - 1 if bis is None else bis
    if ende < von:
        return
    lager = speicher.holen()
    nummern = range(von // TEIL, ende // TEIL + 1)

    def teil(nummer: int) -> bytes:
        gelesen = lager.lesen(_teilpfad(kennung, nummer))
        if gelesen is None:
            raise speicher.SpeicherFehler("Ein Teil der Datei fehlt.")
        return krypto.auf(gelesen[0], f"d/{kennung}/{nummer}")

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


def ganz(kennung: str, datei: dict[str, Any]) -> bytes:
    daten = b"".join(inhalt(kennung, datei))
    if len(daten) != int(datei["groesse"]):
        raise speicher.SpeicherFehler("Die Datei ist unvollständig.")
    return daten


def vorschau(kennung: str) -> bytes | None:
    datei = datei_holen(kennung)
    gelesen = speicher.holen().lesen(_vorschaupfad(kennung)) if datei.get("vorschau") else None
    return krypto.auf(gelesen[0], f"v/{kennung}") if gelesen else None


# -- Hochladen ------------------------------------------------------------------------------------

def hochladen_start(name: Any, groesse: Any, ordner: Any) -> dict[str, Any]:
    sauber = name_pruefen(name, "Dateiname")
    if not isinstance(groesse, int) or isinstance(groesse, bool) or groesse <= 0:
        raise Fehler("Die Datei ist leer.")
    if groesse > MAX_DATEI:
        raise Fehler("Die Datei ist zu groß. Möglich sind höchstens 100 MB.", 413)
    stand, _ = laden()
    ziel = _ordner_da(stand, ordner)
    _platz_pruefen(stand, groesse)
    kennung = secrets.token_hex(12)
    marke = krypto.marke("hochladen", {"id": kennung, "n": sauber, "g": groesse, "o": ziel,
                                       "roh": aiguard.name_verdacht(str(name or ""))}, 6 * 3600)
    return {"marke": marke, "teil": TEIL, "teile": -(-groesse // TEIL)}


def _platz_pruefen(stand: Stand, groesse: int) -> None:
    """Passt die Datei hinein, wenn das Aufraeumen vorher Platz macht?"""
    fest = sum(int(d["groesse"]) for d in stand["dateien"].values() if d.get("fav"))
    if fest + groesse > grenze() * VOLL or belegt(stand) + groesse > grenze():
        raise Fehler("Der Speicher ist voll. Fast alles ist als Favorit markiert und wird darum "
                     "nicht gelöscht. Lösch etwas oder nimm Sterne weg.", 507)
    if len(stand["dateien"]) >= MAX_DATEIEN:
        raise Fehler("Mehr als 5.000 Dateien gehen nicht. Lösch erst etwas.", 507)


def _marke(marke: str) -> dict[str, Any]:
    try:
        return krypto.marke_lesen("hochladen", marke)
    except krypto.KryptoFehler as exc:
        raise Fehler("Das Hochladen hat zu lange gedauert. Fang noch einmal an.") from exc


def hochladen_teil(marke: str, nummer: int, daten: bytes) -> None:
    angaben = _marke(marke)
    groesse = int(angaben["g"])
    teile = -(-groesse // TEIL)
    soll = TEIL if nummer < teile - 1 else groesse - TEIL * (teile - 1)
    if not 0 <= nummer < teile or len(daten) != soll:
        raise Fehler("Dieser Teil passt nicht zur Datei. Fang noch einmal an.")
    speicher.holen().schreiben(_teilpfad(angaben["id"], nummer),
                               krypto.zu(daten, f"d/{angaben['id']}/{nummer}"))


def hochladen_abbruch(marke: str) -> None:
    angaben = _marke(marke)
    stand, _ = laden()
    if angaben["id"] not in stand["dateien"]:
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


def hochladen_fertig(marke: str, bild: Any = None) -> dict[str, Any]:
    """Setzt die Teile zusammen, laesst Ai-guard pruefen und nimmt die Datei auf.

    Gefaehrliches wird sofort geloescht und kommt nie ins Verzeichnis.
    """
    angaben = _marke(marke)
    kennung, name, groesse = str(angaben["id"]), str(angaben["n"]), int(angaben["g"])
    stand, _ = laden()
    if kennung in stand["dateien"]:  # Die Antwort ging verloren, das Geraet fragt noch einmal.
        return {"id": kennung, "geloescht": []}
    datei: dict[str, Any] = {"name": name, "groesse": groesse, "teile": -(-groesse // TEIL)}
    daten = ganz(kennung, datei)
    fund = aiguard.pruefen(name, daten, roher_name_verdaechtig=bool(angaben.get("roh")))
    if fund.stufe == "gefahr":
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise Fehler("Ai-guard hat die Datei gelöscht: " + " ".join(fund.gruende), 422)
    kleines = _bild_lesen(bild)
    if kleines:
        speicher.holen().schreiben(_vorschaupfad(kennung), krypto.zu(kleines, f"v/{kennung}"))
    jetzt = int(time.time())
    datei.update({"mime": mime_von(name, daten[:4096]), "art": art_von(name), "ordner": "",
                  "hoch": jetzt, "ab": jetzt, "fav": False, "vorschau": bool(kleines),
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
        weg = aendern(tun)
    except Fehler:
        speicher.holen().loeschen(_pfade(kennung, datei))
        raise
    _weg(weg)
    return {"id": kennung, "geloescht": [w["name"] for w in weg]}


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
        stand["protokoll"].insert(0, {"name": datei["name"], "wann": jetzt, "grund": grund})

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
    del stand["protokoll"][PROTOKOLL:]
    return weg


def _weg(liste: list[dict[str, Any]]) -> None:
    pfade = [p for w in liste for p in w["pfade"]]
    if pfade:
        speicher.holen().loeschen(pfade)


def aufraeumen_taeglich() -> dict[str, int]:
    """Einmal am Tag (Vercel Cron): Fristen, 80-%-Grenze und Reste abgebrochener Uploads."""
    jetzt = int(time.time())
    stand, fassung = laden()
    if fassung is None:
        return {"geloescht": 0, "reste": 0}
    weg: list[dict[str, Any]] = []
    if _aufraeumen(stand, jetzt):  # nur schreiben, wenn es wirklich etwas zu tun gibt
        weg = aendern(lambda s: _aufraeumen(s, jetzt))
        _weg(weg)
    # Erst auflisten, dann das Verzeichnis lesen: So gilt eine Datei, die gerade erst fertig
    # wurde, nie als Rest. Dazu kommt ein Tag Abstand -- eine Marke gilt sechs Stunden.
    vorhanden = speicher.holen().auflisten(wurzel())
    stand, _ = laden()
    reste = [pfad for pfad, zeit in vorhanden
             if zeit < jetzt - TAG and pfad.count("/") >= 2
             and pfad.split("/")[2] not in stand["dateien"]]
    if reste:
        speicher.holen().loeschen(reste)
    return {"geloescht": len(weg), "reste": len(reste)}


def frist_setzen(tage: Any) -> None:
    if tage not in TAGE or isinstance(tage, bool):
        raise Fehler("Diese Frist gibt es nicht.")

    def tun(stand: Stand) -> None:
        # Eine kuerzere Frist zaehlt ab heute -- niemand verliert dadurch sofort Dateien.
        if tage and (not stand["einst"].get("tage") or tage < stand["einst"]["tage"]):
            for datei in stand["dateien"].values():
                datei["ab"] = int(time.time())
        stand["einst"]["tage"] = tage
    aendern(tun)


# -- Ansicht --------------------------------------------------------------------------------------

def ansicht(stand: Stand) -> dict[str, Any]:
    """Alles fuer die Oberflaeche in einer Antwort (Sortieren und Suchen macht das Geraet)."""
    tage = int(stand["einst"].get("tage", 90))
    dateien = [{"id": i, "name": d["name"], "groesse": d["groesse"], "art": d["art"],
                "mime": d["mime"], "ordner": d["ordner"], "hoch": d["hoch"],
                "fav": bool(d.get("fav")), "vorschau": bool(d.get("vorschau")),
                "ende": ablauf(d, tage), "schutz": d["schutz"]}
               for i, d in stand["dateien"].items()]
    return {"dateien": dateien,
            "ordner": [{"id": i, "name": o["name"], "in": o["in"]}
                       for i, o in stand["ordner"].items()],
            "speicher": {"belegt": belegt(stand), "grenze": grenze(), "schwelle": SCHWELLE},
            "tage": tage, "fristen": list(TAGE), "max_datei": MAX_DATEI,
            "protokoll": stand["protokoll"][:20], "name": (stand["konto"] or {}).get("name", "")}
