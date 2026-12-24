"""Oeffnet eine Datei und holt den Text heraus -- damit man es nicht selbst tun muss.

PDF, Word, Excel, PowerPoint, OpenOffice, EPUB, RTF, E-Mail, HTML, Tabellen und alles, was Text
ist. Makros, Skripte und Verweise ins Netz werden nie ausgefuehrt oder geladen. XML liest
defusedxml (keine Entitaeten, keine DTD).
"""

from __future__ import annotations

import csv
import io
import json
import math
import posixpath
import re
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import EmailPolicy
from html.parser import HTMLParser
from itertools import islice
from typing import Any, Literal, cast
from urllib.parse import unquote

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from drive import zeichensatz
from drive.arten import art_von, endung, erkannt

MAX_ZEICHEN = 600_000
MAX_SEITEN = 400
MAX_XML = 40 * 1024 * 1024
MAX_ZEILEN = 20_000
ZEIT = 45.0


class NichtLesbar(ValueError):
    """Der Inhalt laesst sich nicht als Text lesen -- mit einem Satz, warum."""


@dataclass
class Dokument:
    """Was in der Datei steht. ``abschnitte``: (Ueberschrift, Text) je Seite, Folie, Blatt."""

    was: str
    abschnitte: list[tuple[str, str]] = field(default_factory=list)
    fakten: list[tuple[str, str]] = field(default_factory=list)
    tabelle: list[tuple[str, list[list[str]]]] = field(default_factory=list)
    hinweis: str = ""

    @property
    def text(self) -> str:
        return "\n\n".join(t for _, t in self.abschnitte if t)[:MAX_ZEICHEN]


def _tag(element: Any) -> str:
    return str(element.tag).rpartition("}")[2]


def _angabe(element: Any, name: str) -> str:
    """Eine Angabe am Element, egal mit welchem Namensraum."""
    return next((str(w) for k, w in element.attrib.items() if k.rpartition("}")[2] == name), "")


def fliessen(text: str) -> str:
    """Fuegt Zeilen zusammen, die nur wegen des Seitenrands umbrechen (PDF, Mails)."""
    absaetze: list[str] = []
    # Der offene Absatz in Stuecken, dazu seine Laenge. Eine Textdatei ohne Leerzeilen ist ein
    # einziger Absatz: Ihn je Zeile ganz anzusehen, dauerte bei 5 MB rund 25 Minuten.
    offen: list[str] = []
    laenge = 0
    for roh in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        zeile = " ".join(roh.split())
        ende = offen[-1][-2:] if offen else ""
        if not zeile:
            if offen:
                absaetze.append("".join(offen))
            offen, laenge = [], 0
            continue
        if offen and re.fullmatch(r"[a-zäöüß]-", ende) and re.match(r"[a-zäöüß]", zeile):
            offen[-1] = offen[-1][:-1]
            offen.append(zeile)
            laenge -= 1
        elif offen and (re.match(r"(?:[-–•*▪]|\d{1,2}[.)]|[a-z]\))\s", zeile)
                        or (laenge < 60 and not re.search(r"[,;a-zäöüß]$", ende))
                        or (laenge < 50 and re.match(r"[A-ZÄÖÜ0-9]", zeile)
                            and ". " not in "".join(offen))):
            absaetze.append("".join(offen))
            offen, laenge = [zeile], 0
        else:
            offen.append(" " + zeile if offen else zeile)
        laenge += len(offen[-1])
    if offen:
        absaetze.append("".join(offen))
    return "\n".join(absaetze)


def oeffnen(name: str, daten: bytes) -> Dokument:
    ende, typ = endung(name), erkannt(daten)
    try:
        if typ == "pdf":
            dok = _pdf(daten)
        elif typ == "zip":
            dok = _zip(ende, daten)
        elif typ == "rtf":
            dok = Dokument("Textdokument (RTF)", [("", fliessen(_rtf(daten)))])
        elif typ in ("jpg", "png", "gif", "webp", "bmp", "avif", "heic"):
            dok = _bild(typ, daten)
        elif typ == "ole":
            raise NichtLesbar("Das ist ein altes Office-Format (vor 2007) oder ein Dokument mit "
                              "Passwort. Speichere es als .docx, .xlsx oder .pptx, dann kann ich "
                              "es lesen.")
        elif typ in ("windows", "linux", "mac", "lnk"):
            raise NichtLesbar("Das ist ein Programm. Darin gibt es keinen Text zu lesen.")
        elif typ in ("rar", "7z", "gz", "bz2", "xz", "tar", "zst", "cab", "ace"):
            raise NichtLesbar("In so ein Archiv kann ich nicht hineinsehen. Pack es aus und lade "
                              "die Dateien einzeln hoch.")
        elif art_von(name) in ("video", "audio") or typ:
            raise NichtLesbar("Hören und sehen kann ich nicht. Ich lese nur Text – in Videos, "
                              "Musik und Sprachnachrichten steht keiner.")
        else:
            dok = _textdatei(ende, daten)
    except NichtLesbar:
        raise
    # Fremde Dateien enthalten jeden denkbaren Unsinn. Das soll nie wie ein Fehler von Drive wirken.
    except (zipfile.BadZipFile, ParseError, DefusedXmlException, LookupError, EOFError, ValueError,
            TypeError, AttributeError, AssertionError, RuntimeError, OSError) as exc:
        raise NichtLesbar("Die Datei ist beschädigt oder hat ein Passwort. Ich kann sie nicht "
                          "öffnen.") from exc
    if not dok.text.strip() and not dok.fakten and not dok.tabelle:
        raise NichtLesbar("In der Datei steht kein Text.")
    return dok


# -- PDF ------------------------------------------------------------------------------------------

def _pdf(daten: bytes) -> Dokument:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    beginn = time.monotonic()
    try:
        leser = PdfReader(io.BytesIO(daten))
        if leser.is_encrypted and not leser.decrypt(""):
            raise NichtLesbar("Die PDF hat ein Passwort. Ohne das Passwort kann ich sie nicht "
                              "öffnen.")
        anzahl = len(leser.pages)
        dok = Dokument("PDF", fakten=[("Seiten", str(anzahl))])
        zeichen = 0
        for nummer in range(min(anzahl, MAX_SEITEN)):
            if zeichen > MAX_ZEICHEN or time.monotonic() - beginn > ZEIT:
                dok.hinweis = f"Die PDF ist sehr lang. Gelesen habe ich die ersten {nummer} Seiten."
                break
            try:
                text = fliessen(leser.pages[nummer].extract_text() or "")
            except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError,
                    RecursionError):
                text = ""
            zeichen += len(text)
            dok.abschnitte.append((f"Seite {nummer + 1}", text))
        else:
            if anzahl > MAX_SEITEN:
                dok.hinweis = (f"Die PDF ist sehr lang. Gelesen habe ich die ersten {MAX_SEITEN} "
                               "Seiten.")
        titel = str(getattr(leser.metadata, "title", "") or "").strip()
    except NichtLesbar:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError,
            RecursionError, NotImplementedError) as exc:
        raise NichtLesbar("Die PDF ist beschädigt. Ich kann sie nicht öffnen.") from exc
    if titel and len(titel) < 200 and titel.lower() not in ("untitled", "unbenannt"):
        dok.fakten.append(("Titel", titel))
    if zeichen < 20:
        raise NichtLesbar(f"Die PDF hat {anzahl} Seite{'n' if anzahl != 1 else ''}, aber keinen "
                          "Text – wahrscheinlich ein Scan oder Foto. Bilder kann ich nicht "
                          "lesen.")
    return dok


# -- Office, OpenOffice, EPUB (alles ZIP) ---------------------------------------------------------

def _eintrag(archiv: zipfile.ZipFile, name: str) -> bytes:
    with archiv.open(name) as quelle:
        daten = quelle.read(MAX_XML + 1)
    if len(daten) > MAX_XML:
        raise NichtLesbar("Das Dokument ist zu groß zum Lesen.")
    return daten


def _nummer(name: str) -> int:
    treffer = re.search(r"(\d+)\.xml$", name)
    return int(treffer.group(1)) if treffer else 0


def _zip(ende: str, daten: bytes) -> Dokument:
    archiv = zipfile.ZipFile(io.BytesIO(daten))
    namen = archiv.namelist()
    if "word/document.xml" in namen:
        return _docx(archiv)
    if "xl/workbook.xml" in namen:
        return _xlsx(archiv)
    if "ppt/presentation.xml" in namen:
        return _pptx(archiv, namen)
    if "content.xml" in namen and "mimetype" in namen:
        return _odf(ende, archiv)
    if "META-INF/container.xml" in namen and ende == "epub":
        return _epub(archiv, namen)
    dateien = [i for i in archiv.infolist() if not i.is_dir()]
    zeilen = "\n".join(f"{i.filename} – {groesse_text(i.file_size)}" for i in dateien[:300])
    rest = f"\n… und {len(dateien) - 300} weitere" if len(dateien) > 300 else ""
    return Dokument("Archiv", [("Inhalt", zeilen + rest)],
                    [("Dateien", str(len(dateien))),
                     ("Entpackt", groesse_text(sum(i.file_size for i in dateien)))])


#: Dasselbe noch einmal fuer alte Programme, und Geloeschtes, das Word oder Writer nur gemerkt hat.
_DOPPELT = frozenset({"Fallback", "tracked-changes"})
#: Zeichen, die als eigenes Element im Text stehen.
_ZEICHEN = {"tab": " ", "br": " ", "cr": " ", "s": " ", "line-break": " ", "noBreakHyphen": "-"}


def _absaetze(wurzel: Any, *, gemischt: bool = False) -> list[tuple[str, str, str]]:
    """Alle Absaetze der Reihe nach: (Element, Vorlage, Text).

    Ein Textfeld oder eine Fussnote steckt *in* einem anderen Absatz und zaehlt darum fuer sich --
    sonst stuende der Text mehrfach da. *gemischt*: Bei OpenOffice steht der Text direkt in den
    Elementen und dahinter, bei Word und PowerPoint nur in ``t``. Ein Durchgang ohne Rekursion:
    Auch tausende ineinander gesteckte Absaetze halten Drive nicht auf.
    """
    fertig: list[tuple[str, list[str], list[str]]] = []
    offen: list[tuple[str, list[str], list[str]]] = []
    stapel: list[tuple[Any, Iterator[Any]]] = [(None, iter((wurzel,)))]
    while stapel:
        eltern, kinder = stapel[-1]
        element = next(kinder, None)
        if element is None:
            stapel.pop()
            if eltern is not None and _tag(eltern) in ("p", "h"):
                offen.pop()
        elif (tag := _tag(element)) not in _DOPPELT:
            if tag in ("p", "h"):
                offen.append((tag, [], []))
                fertig.append(offen[-1])
            if offen:
                if tag == "pStyle":
                    offen[-1][1].append(_angabe(element, "val"))
                offen[-1][2].append(_ZEICHEN.get(tag, ""))
                if element.text and (gemischt or tag == "t"):
                    offen[-1][2].append(element.text)
            stapel.append((element, iter(element)))
            continue
        else:
            eltern = element
        if gemischt and offen and eltern is not None and eltern.tail:
            offen[-1][2].append(eltern.tail)
    return [(tag, "".join(stil[:1]), zeile) for tag, stil, stuecke in fertig
            if (zeile := " ".join("".join(stuecke).split()))]


def _docx(archiv: zipfile.ZipFile) -> Dokument:
    wurzel = fromstring(_eintrag(archiv, "word/document.xml"), forbid_dtd=True)
    abschnitte: list[tuple[str, list[str]]] = [("", [])]
    for _, stil, zeile in _absaetze(wurzel):
        if re.match(r"(?i)(?:heading|berschrift|überschrift|title|titel)", stil):
            abschnitte.append((zeile[:200], []))
        else:
            abschnitte[-1][1].append(zeile)
    fertig = [(k, "\n".join(z)) for k, z in abschnitte if k or z]
    return Dokument("Word-Dokument", fertig)


def _bezuege(archiv: zipfile.ZipFile, name: str) -> dict[str, str]:
    """Kennung -> Pfad im Archiv, aus einer ``.rels``-Datei."""
    ort = posixpath.dirname(posixpath.dirname(name))
    return {str(r.get("Id")): posixpath.normpath(posixpath.join(
                "/" + ort, str(r.get("Target") or ""))).lstrip("/")
            for r in fromstring(_eintrag(archiv, name), forbid_dtd=True)}


def _folien(archiv: zipfile.ZipFile, namen: list[str]) -> list[str]:
    """Die Folien, wie sie im Vortrag aufeinander folgen. Die Dateinamen zaehlen oft anders."""
    try:
        bezuege = _bezuege(archiv, "ppt/_rels/presentation.xml.rels")
        ablauf = fromstring(_eintrag(archiv, "ppt/presentation.xml"), forbid_dtd=True)
        # ``id`` ohne Namensraum ist eine Nummer. Gemeint ist die Kennung mit "}".
        folien = [bezuege.get(w, "") for e in ablauf.iter() if _tag(e) == "sldId"
                  for k, w in e.attrib.items() if k.endswith("}id")]
    except (KeyError, ParseError, DefusedXmlException):
        folien = []
    vorhanden = set(namen)
    return [f for f in folien if f in vorhanden] or sorted(
        (n for n in namen if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=_nummer)


def _pptx(archiv: zipfile.ZipFile, namen: list[str]) -> Dokument:
    folien = _folien(archiv, namen)
    dok = Dokument("Präsentation", fakten=[("Folien", str(len(folien)))])
    for i, name in enumerate(folien[:MAX_SEITEN], 1):
        absaetze = _absaetze(fromstring(_eintrag(archiv, name), forbid_dtd=True))
        dok.abschnitte.append((f"Folie {i}", "\n".join(zeile for _, _, zeile in absaetze)))
    return dok


def _spalte(bezug: str) -> int:
    zahl = 0
    # Mehr als drei Buchstaben hat keine Spalte ("XFD" ist die letzte).
    for buchstabe in re.match(r"[A-Z]{0,4}", bezug or "").group():  # type: ignore[union-attr]
        zahl = zahl * 26 + ord(buchstabe) - 64
    return zahl - 1


#: Eingebaute Formate fuer Datum und Uhrzeit (ECMA-376, 18.8.30). Eigene stehen in styles.xml.
_DATUMSFORMAT = {**dict.fromkeys((14, 15, 16, 17), "d.m.y"), 22: "d.m.y h:mm",
                 **dict.fromkeys((18, 19, 20, 21, 45, 47), "h:mm:ss"), 46: "[h]:mm:ss",
                 **dict.fromkeys((*range(27, 37), *range(50, 59)), "d.m.y"),
                 9: "0%", 10: "0.00%"}


def _formatart(code: str) -> str:
    """Was ein Zahlenformat meint: "datum", "zeit", "beides", "dauer", "prozent" oder ""."""
    erster = code.split(";")[0].lower()
    dauer = re.search(r"\[(?:h+|m+|s+)\]", erster)
    # Texte, Farben, Waehrungen und Bedingungen zaehlen nicht: "Red" enthaelt auch ein d.
    klar = re.sub(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]|am/pm|a/p', "", erster)
    if dauer:
        return "dauer"
    zeit = bool(re.search(r"[hs]", klar))
    datum = bool(re.search(r"[dy]", klar)) or ("m" in klar and not zeit)
    if klar.strip() in ("general", "standard"):
        return ""
    if "%" in klar:
        return "prozent"
    return "beides" if datum and zeit else "datum" if datum else "zeit" if zeit else ""


def _zellformate(archiv: zipfile.ZipFile) -> list[str]:
    """Zu jeder Formatnummer einer Zelle (``s``), was die Zahl darin bedeutet."""
    if "xl/styles.xml" not in archiv.namelist():
        return []
    codes = dict(_DATUMSFORMAT)
    formate: list[str] = []
    for teil in fromstring(_eintrag(archiv, "xl/styles.xml"), forbid_dtd=True):
        if _tag(teil) == "numFmts":
            for eigenes in teil:
                nummer = str(eigenes.get("numFmtId") or "")
                if nummer.isdigit():
                    codes[int(nummer)] = str(eigenes.get("formatCode") or "")
        elif _tag(teil) == "cellXfs":
            for form in teil:
                nummer = str(form.get("numFmtId") or "0")
                formate.append(_formatart(codes.get(int(nummer), "") if nummer.isdigit() else ""))
    return formate


def _excelzahl(roh: str) -> str:
    """"19.989999999999998" -> "19,99". Excel zeigt hoechstens 15 Stellen, und mit Punkt gaelte
    "0.125" hinterher als 125."""
    try:
        zahl = float(roh)
    except ValueError:
        return roh
    if not math.isfinite(zahl) or not (zahl == 0 or 1e-9 <= abs(zahl) < 1e15):
        return roh.replace(".", ",")
    return format(Decimal(f"{zahl:.15g}"), "f").replace(".", ",")


def _excelwert(roh: str, art: str, ab_1904: bool) -> str:
    """Excel speichert ein Datum als Zahl der Tage seit 1900. Hier wird wieder ein Datum daraus."""
    try:
        zahl = float(roh)
    except ValueError:
        return roh
    if art == "prozent":
        return f"{zahl * 100:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " %"
    if not 0 <= zahl < 2_958_466:  # 31.12.9999
        return roh
    sekunden = round((zahl % 1) * 86_400)
    if art == "dauer":
        minuten = (int(zahl) * 86_400 + sekunden) // 60
        return f"{minuten // 60}:{minuten % 60:02d}"
    # Excel haelt 1900 fuer ein Schaltjahr: Bis zum 28.2.1900 zaehlt ein Tag weniger.
    beginn = datetime(1904, 1, 1) if ab_1904 else datetime(1899, 12, 31 if zahl < 60 else 30)
    wann = beginn + timedelta(days=int(zahl), seconds=sekunden)
    uhr = wann.strftime("%H:%M:%S" if wann.second else "%H:%M")
    if art == "zeit":
        return uhr
    tag = f"{wann.day:02d}.{wann.month:02d}.{wann.year}"
    return f"{tag} {uhr}" if art != "datum" and sekunden else tag


def _xlsx(archiv: zipfile.ZipFile) -> Dokument:
    texte: list[str] = []
    if "xl/sharedStrings.xml" in archiv.namelist():
        for si in fromstring(_eintrag(archiv, "xl/sharedStrings.xml"), forbid_dtd=True):
            texte.append("".join(t.text or "" for t in si.iter() if _tag(t) == "t"))
    mappe = fromstring(_eintrag(archiv, "xl/workbook.xml"), forbid_dtd=True)
    formate = _zellformate(archiv)
    ab_1904 = any(_tag(e) == "workbookPr" and e.get("date1904") in ("1", "true") for e in mappe)
    bezuege = _bezuege(archiv, "xl/_rels/workbook.xml.rels")
    dok = Dokument("Excel-Tabelle")
    uebrig = MAX_ZEILEN
    for blatt in (b for b in mappe.iter() if _tag(b) == "sheet"):
        kennung = next((v for k, v in blatt.attrib.items() if k.endswith("}id")), "")
        pfad = bezuege.get(kennung, "")
        if pfad not in archiv.namelist() or "worksheets" not in pfad:
            continue
        zeilen: list[list[str]] = []
        for zeile in fromstring(_eintrag(archiv, pfad), forbid_dtd=True).iter():
            if _tag(zeile) != "row" or uebrig <= 0:
                continue
            werte: list[str] = []
            for zelle in zeile:
                stelle = _spalte(str(zelle.get("r") or ""))
                if stelle > 200:
                    break
                while 0 <= len(werte) < stelle:
                    werte.append("")
                roh = "".join(t.text or "" for t in zelle.iter() if _tag(t) in ("v", "t"))
                if zelle.get("t") == "s" and roh.isdigit() and int(roh) < len(texte):
                    roh = texte[int(roh)]
                elif zelle.get("t") in (None, "n"):
                    nummer = str(zelle.get("s") or "")
                    stil = int(nummer) if re.fullmatch(r"[0-9]{1,6}", nummer) else -1
                    roh = (_excelwert(roh, formate[stil], ab_1904)
                           if roh and 0 <= stil < len(formate) and formate[stil]
                           else _excelzahl(roh))
                elif zelle.get("t") == "b":
                    roh = {"1": "WAHR", "0": "FALSCH"}.get(roh, roh)
                elif zelle.get("t") == "d":  # ein Datum nach ISO 8601, ganz ohne Zahl
                    roh = re.sub(r"^(\d{4})-(\d\d)-(\d\d)(?:T00:00(?::00)?)?", r"\3.\2.\1", roh)
                werte.append(" ".join(roh.split())[:300])
            if any(werte):
                zeilen.append(werte)
                uebrig -= 1
        if zeilen:
            dok.tabelle.append((str(blatt.get("name") or "Tabelle"), zeilen))
    if uebrig <= 0:
        dok.hinweis = f"Die Tabelle ist sehr lang. Gelesen habe ich {MAX_ZEILEN:,} Zeilen.".replace(
            ",", ".")
    _tabellentext(dok)
    return dok


def _tabellentext(dok: Dokument) -> None:
    for name, zeilen in dok.tabelle:
        dok.fakten.append((f"Tabelle „{name}“" if len(dok.tabelle) > 1 else "Umfang",
                           f"{len(zeilen)} Zeilen, {max(len(z) for z in zeilen)} Spalten"))
        dok.abschnitte.append((name, "\n".join(" | ".join(z) for z in zeilen[:2000])))


def _mal(element: Any, name: str) -> int:
    """Gleiche Nachbarn speichert OpenOffice nur einmal und schreibt dazu, wie oft sie vorkommen."""
    mal = _angabe(element, name)
    return int(mal) if re.fullmatch(r"[1-9][0-9]{0,8}", mal) else 1


def _ods_zeile(zeile: Any) -> list[str]:
    """Die Werte einer Tabellenzeile, jeder in seiner Spalte. Leer: Die Zeile ist leer."""
    werte: list[str] = []
    for zelle in zeile:
        # Verdeckt: Hier reicht eine verbundene Zelle hinein. Die Spalte zaehlt trotzdem.
        if _tag(zelle) in ("table-cell", "covered-table-cell") and len(werte) < 200:
            text = " ".join(z for _, _, z in _absaetze(zelle, gemischt=True))[:300]
            werte += [text] * min(_mal(zelle, "number-columns-repeated"), 200 - len(werte))
    while werte and not werte[-1]:
        werte.pop()
    return werte


def _odf(ende: str, archiv: zipfile.ZipFile) -> Dokument:
    wurzel = fromstring(_eintrag(archiv, "content.xml"), forbid_dtd=True)
    was = {"ods": "Tabelle (OpenDocument)", "odp": "Präsentation (OpenDocument)"}.get(
        ende, "Textdokument (OpenDocument)")
    if ende == "ods":
        dok = Dokument(was)
        for tabelle in (t for t in wurzel.iter() if _tag(t) == "table"):
            zeilen: list[list[str]] = []
            for zeile in (z for z in tabelle.iter() if _tag(z) == "table-row"):
                werte = _ods_zeile(zeile)
                if werte:
                    zeilen += [werte] * min(_mal(zeile, "number-rows-repeated"),
                                            MAX_ZEILEN - len(zeilen))
                if len(zeilen) >= MAX_ZEILEN:
                    break
            if zeilen:
                name = next((v for k, v in tabelle.attrib.items() if k.endswith("}name")), "")
                dok.tabelle.append((name or "Tabelle", zeilen))
        _tabellentext(dok)
        return dok
    abschnitte: list[tuple[str, list[str]]] = [("", [])]
    for tag, _, zeile in _absaetze(wurzel, gemischt=True):
        if tag == "h":
            abschnitte.append((zeile[:200], []))
        else:
            abschnitte[-1][1].append(zeile)
    return Dokument(was, [(k, "\n".join(z)) for k, z in abschnitte if k or z])


def _kapitel(archiv: zipfile.ZipFile, namen: list[str]) -> list[str]:
    """Die Kapitel, wie sie im Buch aufeinander folgen. Im Archiv liegen sie oft anders."""
    try:
        behaelter = fromstring(_eintrag(archiv, "META-INF/container.xml"), forbid_dtd=True)
        paket = next(unquote(_angabe(e, "full-path")) for e in behaelter.iter()
                     if _tag(e) == "rootfile")
        buch = fromstring(_eintrag(archiv, paket), forbid_dtd=True)
        ort = posixpath.dirname(paket)
        ziele = {e.get("id"): posixpath.normpath(posixpath.join(ort, unquote(_angabe(e, "href"))))
                 for e in buch.iter() if _tag(e) == "item"}
        reihe = [ziele.get(e.get("idref"), "") for e in buch.iter() if _tag(e) == "itemref"]
    except (KeyError, StopIteration, ParseError, DefusedXmlException):
        reihe = []
    vorhanden = set(namen)
    return [n for n in dict.fromkeys(reihe) if n in vorhanden] or [
        n for n in namen if n.lower().endswith((".xhtml", ".html", ".htm"))]


def _epub(archiv: zipfile.ZipFile, namen: list[str]) -> Dokument:
    dok = Dokument("E-Book")
    zeichen = 0
    for name in _kapitel(archiv, namen)[:MAX_SEITEN]:
        titel, text = _html_text(zeichensatz.lesen(_eintrag(archiv, name)))
        if text.strip():
            dok.abschnitte.append((titel or f"Kapitel {len(dok.abschnitte) + 1}", text))
            zeichen += len(text)
        if zeichen > MAX_ZEICHEN:
            dok.hinweis = "Das Buch ist sehr lang. Gelesen habe ich nur den Anfang."
            break
    dok.fakten.append(("Kapitel", str(len(dok.abschnitte))))
    return dok


# -- Text -----------------------------------------------------------------------------------------

class _Html(HTMLParser):
    _AUS = frozenset({"script", "style", "noscript", "template", "svg", "head", "nav", "footer"})
    #: Alles andere beendet den Kopf, auch ohne </head> -- das darf in HTML fehlen.
    _IM_KOPF = frozenset({"head", "title", "meta", "link", "base", "style", "script", "noscript",
                          "template"})
    _BLOCK = frozenset("p div br li tr h1 h2 h3 h4 h5 h6 section article table ul ol blockquote "
                       "header main dd dt".split())

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stuecke: list[str] = []
        self.titel = ""
        self._aus: list[str] = []
        self._im_titel = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag not in self._IM_KOPF and "head" in self._aus:
            del self._aus[self._aus.index("head"):]
        if tag == "title" and not self.titel:
            self._im_titel = True
        if tag in self._AUS:
            self._aus.append(tag)
        elif tag in self._BLOCK:
            self.stuecke.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._im_titel = False
        if tag in self._aus:
            while self._aus and self._aus.pop() != tag:
                pass
        elif tag in self._BLOCK:
            self.stuecke.append("\n")

    def handle_data(self, data: str) -> None:
        if self._im_titel:
            self.titel += data
        elif not self._aus:
            self.stuecke.append(data)


def _html_text(quelle: str) -> tuple[str, str]:
    leser = _Html()
    leser.feed(quelle[:5_000_000])
    zeilen = (" ".join(z.split()) for z in "".join(leser.stuecke).split("\n"))
    return " ".join(leser.titel.split())[:200], "\n".join(z for z in zeilen if z)


#: Zeichen, fuer die RTF ein eigenes Wort hat.
_RTF_WORT = {"par": "\n", "line": "\n", "row": "\n", "sect": "\n", "page": "\n", "tab": " ",
             "cell": " ", "emspace": " ", "enspace": " ", "endash": "–", "emdash": "—",
             "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”"}
_RTF_ZEICHEN = {"{": "{", "}": "}", "\\": "\\", "~": " ", "_": "-"}
_RTF_STUMM = frozenset({"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header",
                        "footer"})


def _rtf(daten: bytes) -> str:
    text = daten[:10_000_000].decode("latin-1")
    aus: list[str] = []
    tiefe, stumm, seite = 0, 0, "cp1252"
    # Hinter jedem \u steht ein Ersatz fuer alte Programme ("\u252\'fc"). Wer \u kennt, laesst
    # ihn weg -- so viele Zeichen, wie \uc sagt. Sonst wird aus "Müller" ein "Müüller".
    ersatz, weg = [1], 0
    for treffer in re.finditer(
            r"([{}])|\\'([0-9a-fA-F]{2})|\\([a-z]+)(-?\d{1,9})? ?|\\([^a-z])|([^{}\\]+)", text):
        klammer, hexa, wort, wert, zeichen, klar = treffer.groups()
        if klammer:
            weg = 0
            if klammer == "{":
                tiefe += 1
                ersatz.append(ersatz[-1])
            else:
                tiefe -= 1
                stumm = 0 if tiefe < stumm else stumm
                del ersatz[max(1, len(ersatz) - 1):]
        elif stumm:
            continue
        elif zeichen == "*" or wort in _RTF_STUMM:
            stumm = tiefe
        elif wort == "uc":
            ersatz[-1] = max(0, min(int(wert or 1), 10))
        elif wort == "ansicpg":
            seite = zeichensatz.alphabet(f"cp{wert}") or "cp1252"
        elif wort == "u":
            aus.append(chr(int(wert or 0) % 65536))
            weg = ersatz[-1]
        elif weg and (hexa or klar):
            if klar and len(klar) > weg:
                aus.append(klar[weg:].replace("\r", "").replace("\n", ""))
            weg = max(0, weg - len(klar or "x"))
        elif hexa:
            aus.append(bytes([int(hexa, 16)]).decode(seite, "replace"))
        elif wort in _RTF_WORT:
            aus.append(_RTF_WORT[wort])
        elif zeichen in _RTF_ZEICHEN:
            aus.append(_RTF_ZEICHEN[zeichen])
        elif klar:
            aus.append(klar.replace("\r", "").replace("\n", ""))
    # Ein Emoji steht als zwei Haelften da. Erst zusammen sind sie ein Zeichen.
    return "".join(aus).encode("utf-16", "surrogatepass").decode("utf-16", "replace")


#: So lang darf eine Kopfzeile einer Mail sein. Der Leser von Python wird mit ihrer Laenge
#: quadratisch langsam: 200 KB "a=b; a=b; ..." hielten den Server 24 Sekunden an, 2 MB Stunden.
MAX_KOPF = 2_000


class _KurzeKoepfe(EmailPolicy):
    def header_source_parse(self, sourcelines: Any) -> tuple[str, str]:
        name, wert = super().header_source_parse(sourcelines)
        return name[:200], wert[:MAX_KOPF]


def _email(daten: bytes) -> Dokument:
    nachricht = cast(EmailMessage, BytesParser(policy=_KurzeKoepfe()).parsebytes(daten))
    dok = Dokument("E-Mail")
    for kopf, wie in (("from", "Von"), ("to", "An"), ("date", "Datum"), ("subject", "Betreff")):
        if nachricht.get(kopf):
            dok.fakten.append((wie, str(nachricht[kopf])[:300]))
    teil = nachricht.get_body(preferencelist=("plain", "html"))
    if teil is not None:
        roh = teil.get_payload(decode=True)
        # Nicht get_content(): Das nimmt jeden Zeichensatz, den die Mail nennt, auch "punycode".
        text = zeichensatz.lesen(roh if isinstance(roh, bytes) else b"",
                                 f"text/{teil.get_content_subtype()}; "
                                 f"charset={teil.get_content_charset() or 'utf-8'}")
        dok.abschnitte.append(("", _html_text(text)[1] if teil.get_content_subtype() == "html"
                               else fliessen(text.replace("\r\n", "\n"))))
    anhaenge = [str(a.get_filename() or "ohne Namen")
                for a in islice(nachricht.iter_attachments(), 20)]
    if anhaenge:
        dok.fakten.append(("Anhänge", ", ".join(anhaenge)))
    return dok


#: Fett, kursiv, Code -- und Links, von denen nur der Text bleibt. Mit festen Laengen: Sonst braucht
#: eine Zeile aus lauter "[" minutenlang.
_MD_ZEICHEN = re.compile(r"[*_`]{1,3}|!?\[([^\[\]]{0,1000})\]\((?:[^()]{0,1000}|"
                         r"[^()]{0,1000}\([^()]{0,300}\)[^()]{0,300})\)")


def _textdatei(ende: str, daten: bytes) -> Dokument:
    probe = daten[:20_000]
    fremd = sum(z < 9 or 13 < z < 27 or 27 < z < 32 for z in probe)
    if probe[:2] not in (b"\xff\xfe", b"\xfe\xff") and fremd > len(probe) // 100:
        raise NichtLesbar("Dieses Format kenne ich nicht. Ich finde darin keinen lesbaren Text.")
    if ende == "eml":
        return _email(daten)
    text = zeichensatz.lesen(daten[:20_000_000], "" if ende in ("html", "htm", "xhtml", "xml")
                             else "text/plain")
    if ende in ("csv", "tsv"):
        try:
            trenner = ("\t" if ende == "tsv"
                       else csv.Sniffer().sniff(text[:20_000], ";,\t|").delimiter)
        except csv.Error:
            trenner = ";" if text[:5000].count(";") > text[:5000].count(",") else ","
        zeilen = []
        try:
            for werte in csv.reader(io.StringIO(text), delimiter=trenner):
                if any(w.strip() for w in werte):
                    zeilen.append([" ".join(w.split())[:300] for w in werte[:200]])
                if len(zeilen) >= MAX_ZEILEN:
                    break
        except csv.Error:
            pass
        if zeilen:
            dok = Dokument("Tabelle (CSV)", tabelle=[("Tabelle", zeilen)])
            _tabellentext(dok)
            return dok
    if ende in ("html", "htm", "xhtml") or re.match(r"\s*(?:<!doctype html|<html)", text[:300],
                                                    re.IGNORECASE):
        titel, inhalt = _html_text(text)
        return Dokument("Webseite", [("", inhalt)], [("Titel", titel)] if titel else [])
    if ende == "json":
        try:
            wert = json.loads(text)
        except (ValueError, RecursionError):
            pass
        else:
            umfang = (f"Liste mit {len(wert)} Einträgen" if isinstance(wert, list) else
                      "Felder: " + ", ".join(map(str, list(wert)[:15])) if isinstance(wert, dict)
                      else "ein einzelner Wert")
            return Dokument("Daten (JSON)", [("", text)], [("Aufbau", umfang[:400])])
    if ende in ("md", "markdown"):
        abschnitte: list[tuple[str, list[str]]] = [("", [])]
        for zeile in text.split("\n"):
            kopf = re.match(r"#{1,4}\s+(.+)", zeile)
            if kopf:
                abschnitte.append((kopf.group(1).strip("# ")[:200], []))
            else:
                abschnitte[-1][1].append(
                    _MD_ZEICHEN.sub(r"\1", zeile))
        return Dokument("Textdatei (Markdown)", [(k, fliessen("\n".join(z)))
                                                 for k, z in abschnitte if k or any(z)])
    was = "Textdatei" if ende in ("txt", "log", "") else f"Textdatei (.{ende})"
    code = ende not in ("txt", "") or text.count("\n    ") > text.count("\n") // 4
    return Dokument(was, [("", text if code else fliessen(text))])


# -- Bilder ---------------------------------------------------------------------------------------

def _masse(typ: str, d: bytes) -> tuple[int, int]:
    def gross(a: int, n: int = 2) -> int:
        return int.from_bytes(d[a:a + n], "big")

    def klein(a: int, n: int = 2) -> int:
        return int.from_bytes(d[a:a + n], "little")
    if typ == "png":
        return gross(16, 4), gross(20, 4)
    if typ == "gif":
        return klein(6), klein(8)
    if typ == "bmp":
        return klein(18, 4), klein(22, 4)
    if typ == "webp" and d[12:16] == b"VP8X":
        return klein(24, 3) + 1, klein(27, 3) + 1
    if typ == "webp" and d[12:16] == b"VP8 ":
        return klein(26) & 0x3FFF, klein(28) & 0x3FFF
    if typ == "webp" and d[12:16] == b"VP8L":
        zahl = klein(21, 4)
        return (zahl & 0x3FFF) + 1, (zahl >> 14 & 0x3FFF) + 1
    if typ == "jpg":
        i, quer = 2, False
        while i + 9 < len(d) and d[i] == 0xFF:
            if d[i + 1] in range(0xC0, 0xD0) and d[i + 1] not in (0xC4, 0xC8, 0xCC):
                masse = gross(i + 7), gross(i + 5)
                return masse[::-1] if quer else masse
            if d[i + 1] == 0xE1 and d[i + 4:i + 10] == b"Exif\0\0":
                quer = _gedreht(d[i + 10:i + 2 + gross(i + 2)])
            i += 2 + gross(i + 2)
    return 0, 0


def _gedreht(exif: bytes) -> bool:
    """Handys speichern Fotos immer quer und schreiben dazu, wie man sie halten muss (Angabe 274).
    5 bis 8 heisst: um 90 Grad drehen -- aus quer wird hochkant."""
    reihe: Literal["little", "big"] = "little" if exif[:2] == b"II" else "big"

    def lies(a: int, n: int = 2) -> int:
        return int.from_bytes(exif[a:a + n], reihe)
    tafel = lies(4, 4)
    for stelle in range(tafel + 2, tafel + 2 + 12 * min(lies(tafel), 200), 12):
        if lies(stelle) == 274:
            return 5 <= lies(stelle + 8) <= 8
    return False


def _bild(typ: str, daten: bytes) -> Dokument:
    breite, hoehe = _masse(typ, daten)
    dok = Dokument(f"Bild ({typ.upper()})",
                   hinweis="Was auf dem Bild zu sehen ist, kann ich nicht erkennen. Ich lese nur "
                           "Text.")
    dok.fakten.append(("Größe", groesse_text(len(daten))))
    if breite and hoehe:
        dok.fakten.append(("Maße", f"{breite} × {hoehe} Pixel"))
        lage = "hochkant" if hoehe > breite else "quer" if breite > hoehe else "quadratisch"
        dok.fakten.append(("Lage", lage))
    return dok


def groesse_text(zahl: float) -> str:
    for einheit in ("Byte", "KB", "MB"):
        if zahl < 1000:
            return (f"{zahl:.0f}" if einheit == "Byte" or zahl >= 100 else
                    f"{zahl:.1f}".replace(".", ",")) + f" {einheit}"
        zahl /= 1000
    return f"{zahl:.2f} GB".replace(".", ",")
