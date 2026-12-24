"""Ai-guard fuer Dateien: sucht vor dem Speichern nach Schadsoftware -- mit eigenen Mustern
und mit dem Virenscanner ClamAV (``clamav.py``), der Millionen bekannte Viren kennt.

Drei Stufen: ``sauber``, ``vorsicht`` (bleibt, mit Hinweis und Rueckfrage beim Herunterladen)
und ``gefahr`` (wird sofort geloescht).

Die eigenen Muster fuehren nie etwas aus: getarnte Programme, Makros, die von selbst starten,
PDFs mit Startbefehl, Verknuepfungen und Skripte mit typischen Befehlen von Angreifern, ZIP-Bomben
und Archive -- auch ineinander. Eine ganz neue, unbekannte Schadsoftware findet auch beides
zusammen nicht immer. Das sagt auch die Oberflaeche.
"""

from __future__ import annotations

import bz2
import contextlib
import gzip
import html
import io
import lzma
import re
import tarfile
import time
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Any

from drive import clamav
from drive.arten import BILDER, endung, erkannt

SAUBER, VORSICHT, GEFAHR = "sauber", "vorsicht", "gefahr"
_RANG = {SAUBER: 0, VORSICHT: 1, GEFAHR: 2}

MAX_TIEFE = 3
MAX_EINTRAEGE = 3000
MAX_EINTRAG = 60 * 1024 * 1024
#: So viel darf ein Archiv insgesamt entpackt ergeben, bevor es als Bombe gilt.
MAX_ENTPACKT = 400 * 1024 * 1024

#: Echte Skripte sind winzig. Von riesigen liest Ai-guard nur Anfang und Ende -- "sauber" sind sie
#: ohnehin nie.
MAX_SKRIPT = 8 * 1024 * 1024
#: Laenger als so viele Sekunden prueft Ai-guard keine Datei. Sonst haelt eine kleine Datei, die
#: genau dafuer gebaut ist, Drive fuer alle an.
GEDULD = 60.0

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

_PROGRAMM = frozenset("exe scr com pif msi msp cpl dll sys apk xapk dmg pkg deb rpm appimage jar "
                      "app gadget msix appx iso img vhd vhdx".split())
_SKRIPT = frozenset("js jse vbs vbe wsf wsh hta ps1 psm1 bat cmd sh bash command scpt reg inf "
                    "sct url lnk settingcontent-ms py pl rb php".split())
#: Seiten: Der Browser fuehrt darin Skripte aus.
_SEITE = frozenset("html htm xhtml xht shtml svg mht mhtml".split())
#: Dahinter steckt immer ein ZIP-Archiv.
_ZIP = frozenset("zip docx docm dotx dotm xlsx xlsm xltx xltm pptx pptm potx ppsx odt ods odp epub "
                 "jar apk".split())
#: Da kann Ai-guard nicht hineinsehen.
_ZU = {"rar": "RAR", "7z": "7Z", "zst": "Zstandard", "cab": "CAB", "ace": "ACE"}
_HARMLOS = frozenset("jpg jpeg png gif webp bmp pdf doc docx xls xlsx ppt pptx txt mp3 mp4 mov "
                     "rtf odt zip heic avi wav".split())

#: Befehle, die in Skripten fast nur Angreifer brauchen.
_ANGRIFF = [(re.compile(m, re.IGNORECASE), t) for m, t in (
    (rb"sekurlsa::|lsadump::|invoke-mimikatz", "ein Werkzeug zum Stehlen von Passwörtern"),
    (rb"vssadmin(?:\.exe)?\s+delete\s+shadows|wbadmin\s+delete\s+catalog|"
     rb"bcdedit[^\r\n]{0,60}recoveryenabled\s+no", "löscht Sicherungen, typisch für Erpresser"),
    (rb"set-mppreference[^\r\n]{0,80}-disable|add-mppreference[^\r\n]{0,40}-exclusion",
     "schaltet den Virenschutz ab"),
    (rb"(?:/dev/tcp/\d|\bnc(?:at)?\b[^\r\n]{0,60}\s-e\s*/bin/)", "öffnet eine Hintertür"),
)]
_LADEN = re.compile(
    rb"downloadstring|downloadfile|invoke-webrequest|start-bitstransfer|bitsadmin|"
    rb"certutil[^\r\n]{0,60}-(?:urlcache|decode)|msxml2\.(?:server)?xmlhttp|winhttp\.winhttprequest|"
    rb"urldownloadtofile|adodb\.stream|(?:curl|wget)\s[^\r\n|]{4,300}\|\s*(?:sudo\s+)?(?:ba|z)?sh\b",
    re.IGNORECASE)
_STARTEN = re.compile(
    rb"\biex\b|invoke-expression|-e(?:nc|ncodedcommand)\s+[a-z0-9+/=]{40,}|frombase64string|"
    rb"wscript\.shell|shell\.application|\bshell\s*\(|start-process|\bmshta\b|regsvr32|rundll32|"
    rb"powershell(?:\.exe)?\s[^\r\n]{0,80}-w(?:indowstyle)?\s+h|\|\s*(?:sudo\s+)?(?:ba|z)?sh\b",
    re.IGNORECASE)
_VBA_AUTO = re.compile(
    rb"\b(?:auto_?(?:open|exec|close|new|exit)|document_(?:open|close|new)|workbook_(?:open|"
    rb"activate|beforeclose)|presentation_open|\w+_(?:layout|painted|gotfocus))\b", re.IGNORECASE)
_VBA_TAT = re.compile(
    rb"\bshell\b|createobject|getobject|urldownloadtofile|powershell|wscript|cmd(?:\.exe)?\s*/c|"
    rb"declare\s+(?:ptrsafe\s+)?(?:function|sub)|\bkill\s|open\s[^\r\n]{1,120}for\s+(?:output|binary)"
    rb"|callbyname|environ\s*\(", re.IGNORECASE)
_RICHTUNG = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass
class Fund:
    """Das Ergebnis der Pruefung."""

    stufe: str = SAUBER
    gruende: list[str] = field(default_factory=list)
    #: "sauber", "offen" (nicht erreichbar), "fund" -- leer, wenn es hier kein ClamAV gibt.
    clamav: str = ""
    #: Von welchem Tag die Signaturen waren, zum Beispiel "2026-12-22".
    signaturen: str = ""

    def dazu(self, stufe: str, grund: str) -> None:
        if _RANG[stufe] > _RANG[self.stufe]:
            self.stufe, self.gruende = stufe, []
        if stufe == self.stufe and grund not in self.gruende and len(self.gruende) < 5:
            self.gruende.append(grund)

    def als_dict(self) -> dict[str, Any]:
        ergebnis: dict[str, Any] = {"stufe": self.stufe, "gruende": self.gruende}
        if self.clamav:
            ergebnis.update(clamav=self.clamav, signaturen=self.signaturen)
        return ergebnis


@dataclass
class _Budget:
    """Gilt fuer die ganze Datei mit allen Archiven darin."""

    eintraege: int = MAX_EINTRAEGE
    bytes: int = MAX_ENTPACKT
    ende: float = field(default_factory=lambda: time.monotonic() + GEDULD)


class _Bombe(Exception):
    pass


class _ZuLang(Exception):
    pass


def name_verdacht(name: str) -> bool:
    """Unsichtbare Zeichen, die einen Namen umdrehen ("rechnung<RLO>fdp.exe")."""
    return bool(_RICHTUNG.search(name))


def nie_so_geprueft(ende: str) -> bool:
    """Was hinter so einer Endung steht, muss Ai-guard erst als Programm, Skript oder Seite pruefen.
    Einfach umbenennen geht darum nicht."""
    return ende in _PROGRAMM | _SKRIPT | _SEITE


def pruefen(name: str, daten: bytes, *, roher_name_verdaechtig: bool = False) -> Fund:
    fund = Fund()
    if roher_name_verdaechtig:
        fund.dazu(GEFAHR, "Der Name enthält unsichtbare Zeichen, die die echte Endung verstecken.")
    try:
        _datei(name, daten, fund, 0, _Budget())
    except _ZuLang:
        fund.dazu(VORSICHT, "Die Datei ist so aufgebaut, dass Ai-guard sie nicht ganz prüfen kann.")
    except _Bombe:
        if MAX_ENTPACKT > 100 * len(daten):
            fund.dazu(GEFAHR, "Das Archiv bläht sich beim Entpacken riesig auf (ZIP-Bombe).")
        else:
            fund.dazu(VORSICHT, "Das Archiv ist entpackt zu groß, um alles zu prüfen.")
    return fund


def mit_clamav(fund: Fund, kennung: str, datei: dict[str, Any], daten: bytes) -> None:
    """Laesst zusaetzlich ClamAV pruefen. Was Ai-guard schon loescht, braucht das nicht mehr."""
    if not clamav.an() or fund.stufe == GEFAHR:
        return
    fund.clamav, virus, fund.signaturen = clamav.pruefen(kennung, datei, daten)
    if fund.clamav == "fund" and virus.startswith("Heuristics.Limits."):
        fund.dazu(VORSICHT, "ClamAV konnte sie nicht ganz prüfen. Sie ist zu groß oder zu sehr "
                            "verschachtelt.")
    elif fund.clamav == "fund" and virus.startswith("Heuristics."):
        # Eine Vermutung, kein bekannter Virus -- trifft zum Beispiel auch echte Werbe-Mails.
        fund.dazu(VORSICHT, f"ClamAV findet sie verdächtig („{virus}“).")
    elif fund.clamav == "fund":
        fund.dazu(GEFAHR, f"ClamAV kennt sie als Schadprogramm („{virus}“).")


def _datei(name: str, daten: bytes, fund: Fund, tiefe: int, budget: _Budget) -> None:
    if time.monotonic() > budget.ende:
        raise _ZuLang
    ende, typ = endung(name), erkannt(daten)
    wo = f" („{name.rsplit('/', 1)[-1][:60]}“ im Archiv)" if tiefe else ""
    if EICAR in daten[:200]:
        fund.dazu(GEFAHR, f"Sie enthält die Testsignatur für Virenscanner (EICAR){wo}.")
    _name(name, ende, typ, fund, wo)
    if typ in ("windows", "linux", "mac"):
        _programm(ende, daten, fund, wo)
    elif typ == "lnk" or ende == "lnk":
        _verknuepfung(daten, fund, wo)
    elif typ == "pdf":
        _pdf(daten, fund, wo)
    elif typ == "ole":
        _ole(daten, fund, wo)
    elif typ == "rtf":
        _rtf(daten, fund, wo)
    elif typ == "onenote":
        if re.search(rb"<script|wscript|powershell|cmd\.exe|<hta:", daten, re.IGNORECASE):
            fund.dazu(GEFAHR, f"In der OneNote-Datei steckt ein verstecktes Skript{wo}.")
    elif typ in ("gz", "bz2", "xz", "tar") or ende == "tar":
        _tar(name, typ, daten, fund, tiefe, budget, wo)
    elif typ in _ZU:
        fund.dazu(VORSICHT, f"In {_ZU[typ]}-Archive kann Ai-guard nicht hineinsehen{wo}.")
    # Das andere Geraet richtet sich nach der Endung, nicht nach den ersten Bytes: Windows startet
    # "rechnung.js" auch dann, wenn sie wie ein GIF beginnt, und ein ZIP geht auch auf, wenn vorne
    # noch etwas anderes steht.
    if typ == "zip" or ((ende in _ZIP or not typ) and zipfile.is_zipfile(io.BytesIO(daten))):
        _zip(daten, fund, tiefe, budget, wo)
    if ende in _SKRIPT and ende != "lnk" and typ not in ("windows", "linux", "mac", "lnk"):
        _skript(daten, fund, wo)
    elif ende in _SEITE or (not typ and re.match(rb"\s*(?:<!doctype html|<html|<svg)",
                                                 daten[:300], re.IGNORECASE)):
        _html(ende, daten, fund, wo)


def _name(name: str, ende: str, typ: str, fund: Fund, wo: str) -> None:
    teile = name.lower().rsplit("/", 1)[-1].split(".")
    if ende in _PROGRAMM | _SKRIPT and len(teile) > 2 and teile[-2].strip() in _HARMLOS:
        fund.dazu(GEFAHR, f"Sie tarnt sich: Hinter „.{teile[-2].strip()}“ steht noch "
                          f"„.{ende}“{wo}.")
    if name_verdacht(name):
        fund.dazu(GEFAHR, f"Der Name enthält unsichtbare Zeichen{wo}.")
    if typ in ("windows", "linux", "mac", "lnk") and ende in _HARMLOS:
        fund.dazu(GEFAHR, f"Sie sieht aus wie „.{ende}“, ist aber ein Programm{wo}.")
    elif ende in _PROGRAMM:
        fund.dazu(VORSICHT, f"Das ist ein Programm (.{ende}). Öffne es nur, wenn du weißt, "
                            f"woher es kommt{wo}.")
    passt = {**dict.fromkeys(("jpg", "jpeg", "png", "gif"), BILDER), "pdf": {"pdf"}}
    if ende in passt and typ not in {*passt[ende], "windows", "linux", "mac", "lnk"}:
        fund.dazu(VORSICHT, f"Der Inhalt passt nicht zur Endung „.{ende}“{wo}.")


def _programm(ende: str, daten: bytes, fund: Fund, wo: str) -> None:
    for muster, text in _ANGRIFF:
        if muster.search(daten):
            fund.dazu(GEFAHR, f"Das Programm enthält {text}{wo}.")
    fund.dazu(VORSICHT, f"Das ist ein Programm. Öffne es nur, wenn du weißt, woher es kommt{wo}.")


def _verknuepfung(daten: bytes, fund: Fund, wo: str) -> None:
    flach = daten.replace(b"\x00", b"")
    if re.search(rb"powershell|cmd\.exe|mshta|wscript|cscript|rundll32|regsvr32|curl|bitsadmin",
                 flach, re.IGNORECASE):
        fund.dazu(GEFAHR, f"Die Verknüpfung startet einen versteckten Befehl{wo}.")
    else:
        fund.dazu(VORSICHT, f"Das ist eine Windows-Verknüpfung{wo}.")


def _skript(daten: bytes, fund: Fund, wo: str) -> None:
    if len(daten) > 2 * MAX_SKRIPT:
        daten = daten[:MAX_SKRIPT] + b"\n" + daten[-MAX_SKRIPT:]
    flach = daten.replace(b"\x00", b"")
    for muster, text in _ANGRIFF:
        if muster.search(flach):
            fund.dazu(GEFAHR, f"Das Skript enthält {text}{wo}.")
    laden, starten = _LADEN.search(flach), _STARTEN.search(flach)
    # "curl ... | sh" allein steht in vielen Anleitungen und Install-Skripten: nur Vorsicht.
    if laden and starten and not re.match(rb"(?:curl|wget)\s", laden.group(), re.IGNORECASE):
        fund.dazu(GEFAHR, f"Das Skript lädt etwas aus dem Netz und startet es{wo}.")
    fund.dazu(VORSICHT, f"Das ist ein Skript. Starte es nur, wenn du ihm vertraust{wo}.")


def _html(ende: str, daten: bytes, fund: Fund, wo: str) -> None:
    if ende == "svg" and re.search(rb"<script|\son\w+\s*=|javascript:", daten, re.IGNORECASE):
        fund.dazu(VORSICHT, f"In dem Bild (SVG) steckt ein Skript{wo}.")
    # Der Anfang eines Programms oder ZIP-Archivs in Base64, dazu ein automatischer Download.
    if (re.search(rb"createobjecturl|mssaveoropenblob", daten, re.IGNORECASE)
            and re.search(rb"[\"'`](?:TVqQ|TVpQ|UEsDB|4AsFYwAA)[A-Za-z0-9+/]{200}", daten)):
        fund.dazu(GEFAHR, f"Die Seite schmuggelt eine versteckte Datei auf dein Gerät{wo}.")
    if re.search(rb"type\s*=\s*[\"']?password", daten, re.IGNORECASE):
        fund.dazu(VORSICHT, f"Die Seite fragt nach einem Passwort. Das kann Betrug sein{wo}.")


def _entfalten(gepackt: memoryview, grenze: int) -> bytes:
    """Entpackt, so weit es geht. PDF-Programme lesen auch Stroeme mit falscher Pruefsumme oder
    kaputtem Ende. Darum zaehlt auch hier, was bis dahin herauskam.

    In kleinen Schritten: zlib kopiert bei jedem Aufruf den ganzen Rest.
    """
    auspacker, aus = zlib.decompressobj(-15), bytearray()
    for stelle in range(0, len(gepackt), 4096):
        davor = auspacker.copy()
        try:
            aus += auspacker.decompress(gepackt[stelle:stelle + 4096], grenze - len(aus))
        except zlib.error:
            with contextlib.suppress(zlib.error):  # noch einmal, Byte fuer Byte bis zum Fehler
                for i in range(stelle, min(stelle + 4096, len(gepackt))):
                    aus += davor.decompress(gepackt[i:i + 1])
            break
        if auspacker.eof or len(aus) >= grenze:
            break
    return bytes(aus)


def _pdf(daten: bytes, fund: Fund, wo: str) -> None:
    """Sucht in den Objekten -- auch in gepackten und in Namen wie ``/J#61vaScript``."""
    stuecke = [daten]
    offen = 60 * 1024 * 1024
    ansicht = memoryview(daten)
    for treffer in re.finditer(rb"/ObjStm\b", daten):
        if offen <= 0:
            fund.dazu(VORSICHT, "Die PDF ist so aufgebaut, dass Ai-guard sie nicht ganz prüfen "
                                f"kann{wo}.")
            break
        start = daten.find(b"stream", treffer.end(), treffer.end() + 600)
        if start < 0:
            continue
        start += 6
        while daten[start:start + 1] in (b"\r", b"\n"):
            start += 1
        kopf = daten[start:start + 2]
        if len(kopf) < 2 or kopf[0] & 15 != 8 or int.from_bytes(kopf, "big") % 31:
            offen -= 300
            continue
        mehr = _entfalten(ansicht[start + 2:start + 8_000_000], min(offen, 20 * 1024 * 1024))
        offen -= len(mehr) + 5000  # Auch ein Fehlversuch kostet Zeit.
        stuecke.append(mehr)

    def hat(name: bytes) -> bool:
        return any(re.search(rb"/" + name + rb"(?![A-Za-z])", s) for s in klar)
    klar = [re.sub(rb"#([0-9a-fA-F]{2})", lambda m: bytes([int(m[1], 16)]), s) for s in stuecke]
    if hat(b"Launch") and any(re.search(rb"/S\s*/Launch", s) for s in klar):
        fund.dazu(GEFAHR, f"Die PDF will beim Öffnen ein Programm starten{wo}.")
    skript = hat(b"JavaScript") or any(re.search(rb"/S\s*/JS\b", s) for s in klar)
    von_selbst = hat(b"OpenAction") or hat(b"AA")
    if skript and von_selbst and hat(b"EmbeddedFile"):
        fund.dazu(GEFAHR, f"Die PDF öffnet per Skript eine eingebettete Datei{wo}.")
    elif skript:
        fund.dazu(VORSICHT, f"Die PDF enthält ein Skript{wo}.")
    if hat(b"EmbeddedFile"):
        fund.dazu(VORSICHT, f"In der PDF steckt noch eine andere Datei{wo}.")


def _vba_entpacken(daten: bytes, start: int) -> bytes:
    """Entpackt gepackten Makro-Code (MS-OVBA 2.4.1). Bricht bei Unsinn einfach ab."""
    aus = bytearray()
    i = start + 1
    while i + 2 <= len(daten) and len(aus) < 2_000_000:
        kopf = int.from_bytes(daten[i:i + 2], "little")
        if (kopf >> 12) & 7 != 3:
            break
        ende = min(len(daten), i + (kopf & 0xFFF) + 3)
        i += 2
        blockstart = len(aus)
        if not kopf & 0x8000:
            aus += daten[i:ende]
            i = ende
            continue
        while i < ende:
            merker = daten[i]
            i += 1
            for bit in range(8):
                if i >= ende:
                    break
                if not merker >> bit & 1:
                    aus.append(daten[i])
                    i += 1
                    continue
                marke = int.from_bytes(daten[i:i + 2], "little")
                i += 2
                stelle = len(aus) - blockstart
                bits = max(4, (stelle - 1).bit_length()) if stelle > 0 else 4
                laenge = (marke & (0xFFFF >> bits)) + 3
                zurueck = (marke >> (16 - bits)) + 1
                if zurueck > len(aus):
                    return bytes(aus)
                for _ in range(laenge):
                    aus.append(aus[-zurueck])
    return bytes(aus)


def _makros(daten: bytes, fund: Fund, wo: str) -> None:
    code = bytearray()  # bytes wuerde bei jedem Stueck alles bisherige kopieren
    stelle = daten.find(b"\x00Attribut")
    while stelle >= 0 and len(code) < 8_000_000:
        if stelle >= 3 and daten[stelle - 3] == 1:
            code += _vba_entpacken(daten, stelle - 3)
        stelle = daten.find(b"\x00Attribut", stelle + 1)
    if _VBA_AUTO.search(code) and _VBA_TAT.search(code):
        fund.dazu(GEFAHR, "Ein Makro startet beim Öffnen von selbst und greift auf den Rechner "
                          f"zu{wo}.")
    fund.dazu(VORSICHT, f"Das Dokument enthält Makros. Schalte sie nur ein, wenn du dem Absender "
                        f"vertraust{wo}.")


def _ole(daten: bytes, fund: Fund, wo: str) -> None:
    def weit(text: str) -> bytes:
        return text.encode("utf-16-le")
    if weit("_VBA_PROJECT") in daten or b"\x00Attribut" in daten:
        _makros(daten, fund, wo)
    if weit("Equation Native") in daten or weit("Ole10Native") in daten:
        fund.dazu(VORSICHT, f"In dem Dokument steckt ein eingebettetes Objekt{wo}.")
    if weit("EncryptedPackage") in daten:
        fund.dazu(VORSICHT, f"Das Dokument hat ein Passwort. Ai-guard kann nicht "
                            f"hineinsehen{wo}.")


def _rtf(daten: bytes, fund: Fund, wo: str) -> None:
    flach = re.sub(rb"\s+", b"", daten[:20_000_000]).lower()
    if b"\\objupdate" in flach or b"equation.3" in flach or b"4571756174696f6e2e33" in flach:
        fund.dazu(GEFAHR, f"Das Dokument nutzt eine bekannte Lücke in Word aus{wo}.")
    elif b"\\objdata" in flach:
        fund.dazu(VORSICHT, f"In dem Dokument steckt ein eingebettetes Objekt{wo}.")


def _entpacken(archiv: zipfile.ZipFile, info: zipfile.ZipInfo, budget: _Budget) -> bytes | None:
    """Ein Eintrag -- nie mehr als erlaubt, egal was im Archiv steht."""
    grenze = min(MAX_EINTRAG, budget.bytes)
    with archiv.open(info) as quelle:
        daten = quelle.read(grenze + 1)
    budget.bytes -= len(daten)
    if budget.bytes <= 0:
        raise _Bombe
    return daten if len(daten) <= grenze else None


def _zip(daten: bytes, fund: Fund, tiefe: int, budget: _Budget, wo: str) -> None:
    try:
        archiv = zipfile.ZipFile(io.BytesIO(daten))
        eintraege = [e for e in archiv.infolist() if not e.is_dir()]
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
        fund.dazu(VORSICHT, f"Das Archiv ist beschädigt. Ai-guard kann nicht hineinsehen{wo}.")
        return
    budget.eintraege -= len(eintraege)
    if budget.eintraege < 0:
        fund.dazu(VORSICHT, f"Das Archiv enthält zu viele Dateien, um alle zu prüfen{wo}.")
        return
    namen = {e.filename for e in eintraege}
    if any(n.startswith(("/", "\\")) or ".." in re.split(r"[/\\]", n) for n in namen):
        fund.dazu(GEFAHR, f"Das Archiv will Dateien außerhalb seines Ordners ablegen{wo}.")
    if any(e.flag_bits & 1 for e in eintraege):
        fund.dazu(VORSICHT, f"Das Archiv hat ein Passwort. Ai-guard kann nicht hineinsehen{wo}.")
    office = "[Content_Types].xml" in namen
    for info in eintraege:
        if info.flag_bits & 1:
            continue
        try:
            inhalt = _entpacken(archiv, info, budget)
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError, NotImplementedError,
                RuntimeError, ValueError):
            fund.dazu(VORSICHT, f"Ein Teil des Archivs lässt sich nicht lesen{wo}.")
            continue
        if inhalt is None:
            _zu_gross(info.filename, fund, wo)
            continue
        if office:
            _office(info.filename, inhalt, fund, wo)
        if tiefe + 1 > MAX_TIEFE:
            fund.dazu(VORSICHT, f"Das Archiv ist sehr tief verschachtelt{wo}.")
            return
        if not (office and info.filename.endswith((".xml", ".rels"))):
            _datei(info.filename, inhalt, fund, tiefe + 1, budget)


def _zu_gross(name: str, fund: Fund, wo: str) -> None:
    """Den Inhalt liest hier niemand. Der Name verraet eine Tarnung trotzdem."""
    im_archiv = f" („{name.rsplit('/', 1)[-1][:60]}“ im Archiv)"
    if endung(name) in _PROGRAMM | _SKRIPT:
        _name(name, endung(name), "", fund, im_archiv)
    fund.dazu(VORSICHT, f"Eine Datei im Archiv ist zu groß zum Prüfen{wo}.")


#: Diese Bezuege laedt Word beim Oeffnen von selbst.
_VON_SELBST = re.compile(r"/(?:attachedTemplate|oleObject|frame)\s*[\"']")


def _office(name: str, inhalt: bytes, fund: Fund, wo: str) -> None:
    if name.lower().endswith(".bin") and b"\x00Attribut" in inhalt:
        _makros(inhalt, fund, wo)
    if name.endswith(".rels"):
        # XML erlaubt 'so' und "so", &#69;xternal, einen Namensraum davor und auch UTF-16.
        text = inhalt.decode("utf-16" if inhalt[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8",
                             "replace")
        for roh in re.findall(r"<(?:\w{1,20}:)?Relationship\b[^>]{0,2000}>", text):
            bezug = html.unescape(roh)
            if re.search(r"[\"']\s*External\s*[\"']", bezug) and _VON_SELBST.search(bezug):
                fund.dazu(GEFAHR, f"Das Dokument lädt beim Öffnen heimlich etwas aus dem "
                                  f"Netz{wo}.")
    if name.startswith("word/") and re.search(rb"DDEAUTO", inhalt):
        fund.dazu(GEFAHR, f"Das Dokument startet beim Öffnen ein anderes Programm{wo}.")


#: Nur gepackt, ohne tar darin: ein einzelner Inhalt.
_GEPACKT: dict[str, Any] = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}


def _tar(name: str, typ: str, daten: bytes, fund: Fund, tiefe: int, budget: _Budget,
         wo: str) -> None:
    if tiefe + 1 > MAX_TIEFE:
        fund.dazu(VORSICHT, f"Das Archiv ist sehr tief verschachtelt{wo}.")
        return
    leer = True
    try:
        with tarfile.open(fileobj=io.BytesIO(daten), mode="r|*") as archiv:
            for eintrag in archiv:
                leer = False
                budget.eintraege -= 1
                if budget.eintraege < 0:
                    fund.dazu(VORSICHT, f"Das Archiv enthält zu viele Dateien{wo}.")
                    return
                budget.bytes -= max(0, eintrag.size)
                if budget.bytes <= 0:
                    raise _Bombe
                if eintrag.name.startswith("/") or ".." in eintrag.name.split("/"):
                    fund.dazu(GEFAHR, "Das Archiv will Dateien außerhalb seines Ordners "
                                      f"ablegen{wo}.")
                quelle = archiv.extractfile(eintrag) if eintrag.isfile() else None
                if quelle and eintrag.size <= MAX_EINTRAG:
                    _datei(eintrag.name, quelle.read(), fund, tiefe + 1, budget)
                elif quelle:
                    _zu_gross(eintrag.name, fund, wo)
    except (tarfile.TarError, OSError, EOFError, zlib.error, lzma.LZMAError, ValueError):
        if not leer:
            fund.dazu(VORSICHT, f"Ein Teil des Archivs lässt sich nicht lesen{wo}.")
    if not leer or typ not in _GEPACKT:
        return
    try:
        with _GEPACKT[typ](io.BytesIO(daten)) as gepackt:
            grenze = min(MAX_EINTRAG, budget.bytes)
            inhalt = gepackt.read(grenze + 1)
    except (OSError, EOFError, zlib.error, lzma.LZMAError):
        fund.dazu(VORSICHT, f"Das Archiv ist beschädigt. Ai-guard kann nicht hineinsehen{wo}.")
        return
    if len(inhalt) > 300 * len(daten) and len(inhalt) > 20_000_000:
        raise _Bombe
    if len(inhalt) > grenze:
        fund.dazu(VORSICHT, f"Das Archiv ist entpackt zu groß, um alles zu prüfen{wo}.")
        return
    budget.bytes -= len(inhalt)
    _datei(re.sub(r"\.(?:t?gz|t?bz2?|t?xz)$", "", name, flags=re.IGNORECASE), inhalt, fund,
           tiefe + 1, budget)
