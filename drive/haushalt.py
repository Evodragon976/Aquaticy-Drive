"""Das Verzeichnis aller Konten: Namen, Platz und Verbrauch.

Vercel gibt im kostenlosen Tarif feste Mengen frei: 1 GB Speicher und in 30 Tagen 2.000 Schreib-
und 10.000 Lesezugriffe sowie 10 GB Daten. Wer darueber kommt, wird nicht zur Kasse gebeten --
aber der Speicher ist dann 30 Tage lang fuer *alle* gesperrt, bei zu vielen Daten sogar jedes
andere Projekt desselben Vercel-Kontos. Darum zaehlt Drive alles mit und sichert jedem Konto Platz
und Verbrauch hier in Schritten zu. Die Summe bleibt immer unter der Grenze.

Jedes Konto darf den ganzen Speicher nutzen, aber alle teilen ihn sich. Ist er voll, macht ein Konto
fuer seine neue Datei mit den *eigenen* aeltesten Platz (siehe ``ablage``). Fremde Dateien loescht
Drive dafuer nie.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple, TypeVar

from drive import krypto, speicher
from drive.gemeinsam import TAG, Bremse, Fehler, wurzel, zahl

T = TypeVar("T")
Register = dict[str, Any]
#: Verbrauch steht ueberall in dieser Reihenfolge: Schreibzugriffe, Lesezugriffe, Bytes.
Verbrauch = list[int]

KENNUNG = re.compile(r"[0-9a-f]{12}")
#: In solchen Schritten sichert der Haushalt zu -- jeder Schritt kostet selbst einen Zugriff.
STUFE_PLATZ = 10_000_000
STUFEN = (20, 100, 50_000_000)
#: Vercel zaehlt die letzten 30 Tage. Drive rechnet in Abschnitten von zehn Tagen: der laufende
#: und die drei davor.
ABSCHNITT = 10 * TAG
ABSCHNITTE = 4
#: Mehr neue Konten am Tag gibt es nicht -- sonst legt ein Programm Tausende an.
NEU_AM_TAG = 10
KEIN_PLATZ = ("Der gemeinsame Speicher ist gerade voll. Lösch etwas oder versuch es später noch "
              "einmal.")
_MONATE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember")


class Aufgebraucht(Fehler):
    """Fuer 30 Tage ist nichts mehr uebrig."""

    def __init__(self, text: str) -> None:
        super().__init__(text, 507)


class Zusage(NamedTuple):
    """Was einem Konto zusteht."""

    platz: int
    #: Mehr Platz ist fuer dieses Konto gerade nicht zu haben. Den Rest belegen andere.
    frei: int
    verbrauch: Verbrauch


def gesamt() -> int:
    """So viel passt insgesamt hinein. Vorgabe 1 GB -- so viel ist bei Vercel kostenlos."""
    return zahl("DRIVE_SPEICHER_MB", 1000, 50, 1_000_000) * 1_000_000


def je_konto() -> int:
    """So viel bekommt ein Konto."""
    return min(gesamt(), zahl("DRIVE_KONTO_MB", 1000, 20, 1_000_000) * 1_000_000)


def grenzen(reserve: bool = False) -> Verbrauch:
    """So viel darf Drive in 30 Tagen verbrauchen. Loeschen (*reserve*) darf ein Achtel mehr.

    Der Abstand zu Vercels Grenzen ist Absicht: Vorschau-Fassungen und das naechtliche Aufraeumen
    nutzen denselben Speicher und zaehlen dort mit.
    """
    alle = [zahl("DRIVE_SCHREIBEN_MONAT", 1400, 100, 100_000_000),
            zahl("DRIVE_LESEN_MONAT", 7000, 500, 1_000_000_000),
            zahl("DRIVE_DATEN_GB", 7, 1, 1_000_000) * 1_000_000_000]
    return [n + n // 8 for n in alle] if reserve else alle


def hoechstzahl() -> int:
    """So viele Konten gibt es hoechstens. 0: keine neuen mehr."""
    return zahl("DRIVE_KONTEN", 50, 0, 100_000)


def heute() -> int:
    """Der laufende Tag als Nummer."""
    return int(time.time() // TAG)


def abschnitt() -> int:
    return int(time.time() // ABSCHNITT)


def schluessel(name: str) -> str:
    """„Jo  Müller“ und „jo müller“ sind derselbe Name."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


# -- Mitzaehlen -----------------------------------------------------------------------------------

#: Was dieser Server seit der letzten Buchung verbraucht hat. Unter null: ein Vorrat, der schon
#: gebucht ist.
_OFFEN: dict[str, Verbrauch] = {}
#: Wem gerade etwas nicht mehr reichte: (Konto, mit Reserve) -> (bis wann, Meldung, Art, Menge).
#: Wer noch einmal so viel will, bekommt die Absage ohne jeden Zugriff auf den Speicher.
_AUS: dict[tuple[str, bool], tuple[float, str, int, int]] = {}
_SPERRE = threading.Lock()


def zaehlen(wer: str, schreiben: int = 0, lesen: int = 0, daten: int = 0) -> None:
    with _SPERRE:
        bisher = _OFFEN.get(wer, [0, 0, 0])
        _OFFEN[wer] = [a + b for a, b in zip(bisher, (schreiben, lesen, daten), strict=True)]


def offen(wer: str) -> Verbrauch:
    with _SPERRE:
        return list(_OFFEN.get(wer, [0, 0, 0]))


def entnehmen(wer: str) -> Verbrauch:
    """Nimmt heraus, was noch nicht gebucht ist. Ein Vorrat bleibt stehen."""
    with _SPERRE:
        bisher = _OFFEN.get(wer, [0, 0, 0])
        _OFFEN[wer] = [min(0, n) for n in bisher]
        return [max(0, n) for n in bisher]


def knapp(wer: str) -> bool:
    """Reichte es fuer dieses Konto gerade schon einmal nicht mehr?"""
    return any(i == wer and time.monotonic() < e[0] for (i, _), e in list(_AUS.items()))


class Lager:
    """Der Speicher fuer Zugriffe, die ein Konto schon angemeldet hat (``ablage.anmelden``). Kam
    die Antwort aus dem Zwischenspeicher von Vercel, bekommt es den Zugriff zurueck."""

    def __init__(self, wer: str) -> None:
        self._wer, self._echt = wer, speicher.holen()

    def lesen(self, pfad: str, *, frisch: bool = True) -> speicher.Gelesen | None:
        gelesen = self._echt.lesen(pfad, frisch=frisch)
        if gelesen and gelesen.gratis:
            zaehlen(self._wer, lesen=-1)
        return gelesen


# -- Lesen und schreiben --------------------------------------------------------------------------

def leer() -> Register:
    return {"v": 1, "konten": {}, "neu": [heute(), 0], "sonst": {}}


def laden(*, frisch: bool = True) -> tuple[Register, str | None]:
    """*frisch*: genau jetzt. Sonst reicht der Zwischenspeicher von Vercel (bis zu eine Minute
    alt, dafuer kostenlos)."""
    gelesen = speicher.holen().lesen(wurzel() + "konten", frisch=frisch)
    if gelesen is None:
        if not frisch or _uebernehmen():
            return laden()
        return leer(), None
    register = json.loads(krypto.auf(gelesen.daten, "konten"))
    if not isinstance(register, dict) or register.get("v") != 1:
        raise speicher.SpeicherFehler("Das Verzeichnis der Konten hat ein unbekanntes Format.")
    return register, gelesen.fassung


#: So oft in der Stunde darf jemand *ohne* Konto einen echten Zugriff ausloesen. Noetig ist der
#: nur, wenn ein Konto oder Passwort keine Minute alt ist.
_OHNE_KONTO = Bremse(10, 3600)


def darf_frisch() -> bool:
    try:
        _OHNE_KONTO.zugriff("alle")
    except Fehler:
        return False
    return True


def _packen(register: Register) -> bytes:
    return json.dumps(register, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def aendern(tun: Callable[[Register], T]) -> T:
    """Aendert das Verzeichnis -- und schreibt nur, wenn sich wirklich etwas geaendert hat."""
    for versuch in range(1, 9):
        register, fassung = laden()
        vorher = _packen(register)
        ergebnis = tun(register)
        if _packen(register) == vorher and fassung is not None:
            return ergebnis
        _dazu(register["sonst"], [versuch, versuch, 0])  # auch das hier kostet
        try:
            speicher.holen().schreiben(wurzel() + "konten",
                                       krypto.zu(_packen(register), "konten"),
                                       nur_wenn=fassung, neu=fassung is None)
            return ergebnis
        except speicher.Veraltet:
            time.sleep((50 + secrets.randbelow(200)) / 1000 * versuch)
    raise Fehler("Gerade ist viel los. Versuch es gleich noch einmal.", 409)


def _uebernehmen() -> bool:
    """Fassung 1.0.0 vom ersten Tag kannte nur *ein* Konto (``index``). Es zieht hier um."""
    lager = speicher.holen()
    gelesen = lager.lesen(wurzel() + "index")
    if gelesen is None:
        return False
    stand = json.loads(krypto.auf(gelesen.daten, "index"))
    konto = stand.get("konto") if isinstance(stand, dict) else None
    if not konto:
        return False
    stand["links"] = {}
    wer = secrets.token_hex(6)
    lager.schreiben(wurzel() + "k/" + wer, krypto.zu(_packen(stand), "k/" + wer), neu=True)
    register = leer()
    register["konten"][wer] = _eintrag(str(konto["name"]), {})
    try:
        lager.schreiben(wurzel() + "konten", krypto.zu(_packen(register), "konten"), neu=True)
    except speicher.Veraltet:  # Eine andere Instanz war schneller. Unser Rest faellt nachts weg.
        return True
    lager.loeschen([wurzel() + "index"])
    return True


def _eintrag(name: str, verlauf: dict[str, Verbrauch]) -> dict[str, Any]:
    return {"name": name, "seit": int(time.time()), "platz": 0, "v": verlauf}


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
    reicht = all(a + b <= c for a, b, c in zip(_verbraucht(register), STUFEN, grenzen(),
                                               strict=True))
    if len(register["konten"]) >= hoechstzahl() or neu >= NEU_AM_TAG or not reicht:
        raise Fehler("Gerade sind keine neuen Konten möglich. Versuch es morgen noch einmal.", 403)


def eintragen(wer: str, name: str) -> None:
    def tun(register: Register) -> None:
        if wer in register["konten"]:  # Die Antwort ging verloren, der Eintrag steht schon.
            return
        eintragen_pruefen(register, name)
        neu = register["neu"][1] if register["neu"][0] == heute() else 0
        register["neu"] = [heute(), neu + 1]
        # Der erste Schritt ist ihm gleich zugesagt (genau so steht es in ``ablage.leer``).
        register["konten"][wer] = _eintrag(name, {str(abschnitt()): list(STUFEN)})
        _dazu(register["sonst"], [1, 0, 0])  # sein leeres Verzeichnis
    aendern(tun)


def austragen(wer: str, verbrauch: Verbrauch) -> None:
    """*verbrauch*: was das Konto im laufenden Abschnitt wirklich verbraucht hat."""
    def tun(register: Register) -> None:
        konto = register["konten"].pop(wer, None)
        # Was verbraucht ist, bleibt verbraucht. Sonst finge man mit jedem Konto von vorn an.
        for wann, menge in (konto["v"] if konto else {}).items():
            _dazu(register["sonst"], verbrauch if wann == str(abschnitt()) else menge, wann)
    aendern(tun)


# -- Platz und Verbrauch --------------------------------------------------------------------------

def _dazu(verlauf: dict[str, Verbrauch], menge: Iterable[int], wann: str = "") -> None:
    wann = wann or str(abschnitt())
    bisher = verlauf.get(wann, [0, 0, 0])
    verlauf[wann] = [a + b for a, b in zip(bisher, menge, strict=True)]


def _verlaeufe(register: Register) -> list[dict[str, Verbrauch]]:
    """Alles, was Vercel noch zaehlt. Aelteres faellt hier weg."""
    alle: list[dict[str, Verbrauch]] = [k["v"] for k in register["konten"].values()]
    alle.append(register["sonst"])
    for verlauf in alle:
        for wann in [w for w in verlauf if int(w) <= abschnitt() - ABSCHNITTE]:
            del verlauf[wann]
    return alle


def _verbraucht(register: Register) -> Verbrauch:
    return [sum(m[n] for v in _verlaeufe(register) for m in v.values()) for n in range(3)]


def _stufe(wert: int, schritt: int) -> int:
    return -(-max(0, wert) // schritt) * schritt


def _wann_wieder(register: Register, art: int) -> str:
    """An dem Tag faellt der aelteste Verbrauch aus der Rechnung."""
    erster = min((int(w) for v in _verlaeufe(register) for w, m in v.items() if m[art]),
                 default=abschnitt())
    tag = time.gmtime((erster + ABSCHNITTE) * ABSCHNITT)
    return f"{tag.tm_mday}. {_MONATE[tag.tm_mon - 1]}"


def reservieren(wer: str, platz: int, bedarf: Verbrauch, *, notfalls: int | None = None,
                reserve: bool = False) -> Zusage:
    """Sichert dem Konto Platz und Verbrauch zu. Returns: was ihm jetzt zusteht.

    *bedarf*: alles, was es im laufenden Abschnitt verbraucht hat und gleich verbrauchen will.
    *notfalls*: So wenig Platz reicht zur Not, weil es dafuer eigene alte Dateien loescht. Dann
    steht ihm vielleicht weniger zu als *platz*.
    """
    bis, text, art, menge = _AUS.get((wer, reserve), (0.0, "", 0, 0))
    if time.monotonic() < bis and bedarf[art] >= menge:
        raise Aufgebraucht(text)
    zaehlen(wer, lesen=1)

    def tun(register: Register) -> Zusage:
        konto = register["konten"].get(wer)
        if konto is None:
            raise Fehler("Dieses Konto gibt es nicht mehr.", 401)
        uebrig = max(0, gesamt() * 93 // 100 - sum(
            k["platz"] for i, k in register["konten"].items() if i != wer))
        if platz > konto["platz"] and not reserve:
            if (platz if notfalls is None else notfalls) > uebrig:
                raise Fehler(KEIN_PLATZ, 507)
            konto["platz"] = min(uebrig, _stufe(platz, STUFE_PLATZ))
        alle, verbraucht = grenzen(reserve), _verbraucht(register)
        hat = list(konto["v"].get(str(abschnitt()), [0, 0, 0]))
        for n, braucht in enumerate(bedarf):
            if braucht <= hat[n]:
                continue
            eigen = sum(m[n] for m in konto["v"].values()) - hat[n]
            frei = alle[n] - verbraucht[n] + hat[n]
            # Ein Drittel bleibt fuer die, die noch wenig gebraucht haben.
            if len(register["konten"]) > 1 and not reserve and eigen + braucht > alle[n] // 5:
                frei -= alle[n] // 3
            if braucht > frei:
                text = ("Die kostenlose Menge für 30 Tage ist aufgebraucht. Ab dem "
                        f"{_wann_wieder(register, n)} geht es weiter."
                        + ("" if reserve else " Löschen kannst du trotzdem."))
                _AUS[wer, reserve] = (time.monotonic() + 3600, text, n, braucht)
                raise Aufgebraucht(text)
            hat[n] = min(frei, braucht + max(STUFEN[n], braucht // 4))
        if any(hat):
            konto["v"][str(abschnitt())] = hat
        return Zusage(konto["platz"], uebrig, hat)
    return aendern(tun)


def abgleichen(platz: dict[str, int], verbrauch: dict[str, tuple[int, Verbrauch]]) -> None:
    """Nimmt nachts zurueck, was Konten zugesichert war und was sie nicht gebraucht haben.

    *platz*: Konto -> belegte Bytes. *verbrauch*: Konto -> (Abschnitt, wirklicher Verbrauch).
    """
    def tun(register: Register) -> None:
        for wer, konto in register["konten"].items():
            if wer in platz:
                konto["platz"] = min(konto["platz"], _stufe(platz[wer], STUFE_PLATZ))
            wann, menge = verbrauch.get(wer, (0, []))
            if str(wann) in konto["v"]:
                konto["v"][str(wann)] = [min(a, b) for a, b in
                                         zip(konto["v"][str(wann)], menge, strict=True)]
    aendern(tun)
