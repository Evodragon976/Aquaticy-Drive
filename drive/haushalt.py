"""Das Verzeichnis aller Konten: Namen, Platz und Schreibvorgaenge.

Vercel gibt im kostenlosen Tarif 1 GB Speicher und 2.000 Schreibvorgaenge im Monat. Wer darueber
kommt, wird nicht zur Kasse gebeten -- aber der Speicher ist dann fuer *alle* bis zu 30 Tage
gesperrt. Darum sichert sich jedes Konto hier Platz und Schreibvorgaenge in kleinen Schritten zu,
und die Summe bleibt immer unter der Grenze. Das kostet fast nichts: Ein Schritt reicht fuer viele
Uploads.

Niemand verdraengt andere: Die 80-%-Regel gilt je Konto (siehe ``ablage``). Ist der gemeinsame
Speicher voll, nimmt Drive nichts mehr an, loescht aber nie fremde Dateien.
"""

from __future__ import annotations

import json
import re
import secrets
import time
import unicodedata
from collections.abc import Callable
from typing import Any, TypeVar

from drive import krypto, speicher
from drive.gemeinsam import Fehler, wurzel, zahl

T = TypeVar("T")
Register = dict[str, Any]

STUFE_PLATZ = 10_000_000
STUFE_SCHREIBEN = 40
#: Mehr neue Konten am Tag gibt es nicht -- sonst legt ein Programm Tausende an.
NEU_AM_TAG = 10


def gesamt() -> int:
    """So viel passt insgesamt hinein. Vorgabe 1 GB -- so viel ist bei Vercel kostenlos."""
    return zahl("DRIVE_SPEICHER_MB", 1000, 50, 1_000_000) * 1_000_000


def je_konto() -> int:
    """So viel bekommt ein Konto."""
    return min(gesamt(), zahl("DRIVE_KONTO_MB", 250, 20, 1_000_000) * 1_000_000)


def schreiben_im_monat() -> int:
    """So oft darf Drive im Monat schreiben. Der Rest bis 2.000 ist Reserve (Aufraeumen)."""
    return zahl("DRIVE_SCHREIBEN_MONAT", 1600, 100, 100_000_000)


def hoechstzahl() -> int:
    """So viele Konten gibt es hoechstens. 0: keine neuen mehr."""
    return zahl("DRIVE_KONTEN", 50, 0, 100_000)


def heute() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time()))


def leer() -> Register:
    return {"v": 1, "konten": {}, "monat": heute()[:7], "neu": [heute(), 0]}


def schluessel(name: str) -> str:
    """„Jo  Müller“ und „jo müller“ sind derselbe Name."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


# -- Lesen und schreiben --------------------------------------------------------------------------

def laden() -> tuple[Register, str | None]:
    gelesen = speicher.holen().lesen(wurzel() + "konten")
    if gelesen is None:
        if _uebernehmen():
            return laden()
        return leer(), None
    register = json.loads(krypto.auf(gelesen[0], "konten"))
    if not isinstance(register, dict) or register.get("v") != 1:
        raise speicher.SpeicherFehler("Das Verzeichnis der Konten hat ein unbekanntes Format.")
    return register, gelesen[1]


def _packen(register: Register) -> bytes:
    return json.dumps(register, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def aendern(tun: Callable[[Register], T]) -> T:
    """Aendert das Verzeichnis -- und schreibt nur, wenn sich wirklich etwas geaendert hat."""
    for versuch in range(8):
        register, fassung = laden()
        vorher = _packen(register)
        ergebnis = tun(register)
        nachher = _packen(register)
        if nachher == vorher and fassung is not None:
            return ergebnis
        try:
            speicher.holen().schreiben(wurzel() + "konten", krypto.zu(nachher, "konten"),
                                       nur_wenn=fassung, neu=fassung is None)
            return ergebnis
        except speicher.Veraltet:
            time.sleep((50 + secrets.randbelow(200)) / 1000 * (versuch + 1))
    raise Fehler("Gerade ist viel los. Versuch es gleich noch einmal.", 409)


def _uebernehmen() -> bool:
    """Fassung 1.0.0 vom ersten Tag kannte nur *ein* Konto (``index``). Es zieht hier um."""
    lager = speicher.holen()
    gelesen = lager.lesen(wurzel() + "index")
    if gelesen is None:
        return False
    stand = json.loads(krypto.auf(gelesen[0], "index"))
    konto = stand.get("konto") if isinstance(stand, dict) else None
    if not konto:
        return False
    wer = secrets.token_hex(6)
    lager.schreiben(wurzel() + "k/" + wer, krypto.zu(_packen(stand), "k/" + wer), neu=True)
    register = leer()
    register["konten"][wer] = _eintrag(str(konto["name"]))
    try:
        lager.schreiben(wurzel() + "konten", krypto.zu(_packen(register), "konten"), neu=True)
    except speicher.Veraltet:  # Eine andere Instanz war schneller. Unser Rest faellt nachts weg.
        return True
    lager.loeschen([wurzel() + "index"])
    return True


def _eintrag(name: str) -> dict[str, Any]:
    return {"name": name, "seit": int(time.time()), "platz": 0, "schreiben": 0}


# -- Konten ---------------------------------------------------------------------------------------

def finden(register: Register, name: str) -> str:
    """Die Kennung zu einem Namen -- leer, wenn es ihn nicht gibt."""
    gesucht = schluessel(name)
    return next((i for i, k in register["konten"].items() if schluessel(k["name"]) == gesucht), "")


def eintragen_pruefen(register: Register, name: str) -> None:
    """Darf dieses Konto neu dazukommen?"""
    if finden(register, name):
        raise Fehler("Diesen Namen gibt es schon. Nimm einen anderen.", 409)
    neu = register["neu"][1] if register["neu"][0] == heute() else 0
    if len(register["konten"]) >= hoechstzahl() or neu >= NEU_AM_TAG:
        raise Fehler("Gerade sind keine neuen Konten möglich. Versuch es morgen noch einmal.", 403)


def eintragen(wer: str, name: str) -> None:
    def tun(register: Register) -> None:
        if wer in register["konten"]:  # Die Antwort ging verloren, der Eintrag steht schon.
            return
        eintragen_pruefen(register, name)
        neu = register["neu"][1] if register["neu"][0] == heute() else 0
        register["neu"] = [heute(), neu + 1]
        register["konten"][wer] = _eintrag(name)
    aendern(tun)


def austragen(wer: str) -> None:
    aendern(lambda register: register["konten"].pop(wer, None))


# -- Platz und Schreibvorgaenge -------------------------------------------------------------------

def _stufe(wert: int, schritt: int) -> int:
    return -(-max(0, wert) // schritt) * schritt


def _monatswechsel(register: Register) -> None:
    if register["monat"] != heute()[:7]:
        register["monat"] = heute()[:7]
        for konto in register["konten"].values():
            konto["schreiben"] = 0


def reservieren(wer: str, platz: int, schreiben: int) -> tuple[int, int]:
    """Sichert dem Konto Platz und Schreibvorgaenge zu. Returns: was ihm jetzt zusteht."""
    def tun(register: Register) -> tuple[int, int]:
        _monatswechsel(register)
        konto = register["konten"].get(wer)
        if konto is None:
            raise Fehler("Dieses Konto gibt es nicht mehr.", 401)
        andere = [k for i, k in register["konten"].items() if i != wer]
        if platz > konto["platz"]:
            frei = gesamt() * 93 // 100 - sum(k["platz"] for k in andere)
            if platz > frei:
                raise Fehler("Der gemeinsame Speicher ist gerade voll. Lösch etwas oder versuch "
                             "es später noch einmal.", 507)
            konto["platz"] = min(frei, _stufe(platz, STUFE_PLATZ))
        if schreiben > konto["schreiben"]:
            alle = schreiben_im_monat()
            frei = alle - sum(k["schreiben"] for k in andere)
            # Ein Drittel bleibt fuer die, die noch wenig gebraucht haben.
            if andere and schreiben > alle // 5:
                frei -= alle // 3
            if schreiben > frei:
                raise Fehler("Diesen Monat geht nichts mehr: Der kostenlose Speicher erlaubt nur "
                             "eine feste Zahl an Änderungen. Am 1. geht es weiter. Herunterladen "
                             "und löschen kannst du immer.", 507)
            konto["schreiben"] = min(frei, _stufe(schreiben, STUFE_SCHREIBEN))
        return konto["platz"], konto["schreiben"]
    return aendern(tun)


def abgleichen(belegt: dict[str, int]) -> None:
    """Gibt nachts Platz frei, den ein Konto nicht mehr braucht (nach dem Loeschen)."""
    def tun(register: Register) -> None:
        _monatswechsel(register)
        for wer, bytes_ in belegt.items():
            konto = register["konten"].get(wer)
            if konto:
                konto["platz"] = min(konto["platz"], _stufe(bytes_, STUFE_PLATZ))
    aendern(tun)


KENNUNG = re.compile(r"[0-9a-f]{12}")
