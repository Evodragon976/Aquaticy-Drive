"""Dateien oeffnen und mit Standard und Max zusammenfassen -- mit echten Dokumenten."""

from __future__ import annotations

import io
import os
from typing import Any

import pytest

from drive import assistent, lesen
from tests.conftest import Geraet

BRIEF = [
    "Sehr geehrte Frau Muster, die Stadtwerke erhöhen zum 1. März 2027 den Preis für Strom.",
    "Der neue Arbeitspreis beträgt 34,5 Cent je Kilowattstunde und gilt für alle Haushalte.",
    "Grund für die Erhöhung sind gestiegene Kosten beim Ausbau der Stromnetze in der Region.",
    "Bitte überweisen Sie den offenen Betrag von 128,40 € bis zum 15.01.2027 auf unser Konto.",
    "Sie können den Vertrag innerhalb von sechs Wochen ohne Angabe von Gründen beenden.",
    "Bei Fragen erreichen Sie uns unter Telefon: 0721 123456 oder hilfe@stadtwerke.example.",
    "Unsere Berater helfen auch beim Sparen von Strom und kommen dafür gern ins Haus.",
]


def _pdf(seiten: list[list[str]]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    puffer = io.BytesIO()
    c = canvas.Canvas(puffer, pagesize=A4)
    for saetze in seiten:
        text = c.beginText(60, 780)
        zeile = ""
        for wort in " ".join(saetze).split():  # umbrechen wie auf echtem Papier
            if len(zeile) + len(wort) > 70:
                text.textLine(zeile)
                zeile = ""
            zeile += (" " if zeile else "") + wort
        text.textLine(zeile)
        c.drawText(text)
        c.showPage()
    c.save()
    return puffer.getvalue()


def _docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_heading("Preisänderung", 1)
    for satz in BRIEF[:4]:
        d.add_paragraph(satz)
    d.add_heading("Ihre Rechte", 1)
    for satz in BRIEF[4:]:
        d.add_paragraph(satz)
    puffer = io.BytesIO()
    d.save(puffer)
    return puffer.getvalue()


def _xlsx() -> bytes:
    import openpyxl

    mappe = openpyxl.Workbook()
    blatt = mappe.active
    blatt.title = "Ausgaben"
    for zeile in (["Monat", "Miete", "Strom"], ["Januar", 800, 61.5], ["Februar", 800, 58.25],
                  ["März", 820, None]):
        blatt.append(zeile)
    puffer = io.BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()


def _pptx() -> bytes:
    from pptx import Presentation

    p = Presentation()
    for titel, text in (("Ziele", BRIEF[1]), ("Kosten", BRIEF[2])):
        folie = p.slides.add_slide(p.slide_layouts[1])
        folie.shapes.title.text = titel
        folie.placeholders[1].text = text
    puffer = io.BytesIO()
    p.save(puffer)
    return puffer.getvalue()


def _alles(antwort: dict[str, Any]) -> str:
    return repr(antwort)


def test_pdf_lines_become_sentences_again() -> None:
    dok = lesen.oeffnen("brief.pdf", _pdf([BRIEF[:4], BRIEF[4:]]))
    assert [k for k, _ in dok.abschnitte] == ["Seite 1", "Seite 2"]
    assert BRIEF[1] in dok.text and BRIEF[5] in dok.text


def test_standard_is_short_max_reads_closer() -> None:
    dok = lesen.oeffnen("brief.pdf", _pdf([BRIEF[:4], BRIEF[4:]]))
    kurz = assistent.zusammenfassen("brief.pdf", dok, "standard", 1000)
    lang = assistent.zusammenfassen("brief.pdf", dok, "max", 1000)
    titel = {b.get("titel") for b in lang["bloecke"]}
    assert {"Darum geht es", "Das ist zu tun", "Termine und Daten", "Beträge",
            "Kontakte und Links"} <= titel
    assert "Das ist zu tun" not in {b.get("titel") for b in kurz["bloecke"]}
    kern = [next(b for b in a["bloecke"] if b.get("titel") == "Darum geht es")["saetze"]
            for a in (kurz, lang)]
    assert len(kern[0]) == 3 < len(kern[1])
    for satz in kern[1]:
        assert satz["text"] in BRIEF, "nichts wird erfunden"
        assert satz["wo"] in ("Seite 1", "Seite 2")
    alles = _alles(lang)
    for fund in ("128,40 €", "15.01.2027", "1. März 2027", "hilfe@stadtwerke.example",
                 "0721 123456"):
        assert fund in alles, fund


def test_questions() -> None:
    dok = lesen.oeffnen("brief.docx", _docx())
    antwort = assistent.antworten(dok, "standard", "Wie hoch ist der neue Arbeitspreis?")
    assert BRIEF[1] in _alles(antwort)
    antwort = assistent.antworten(dok, "max", "Wie lange fliegt eine Rakete zum Jupiter?")
    assert "finde ich in der Datei nichts" in _alles(antwort)


def test_word() -> None:
    dok = lesen.oeffnen("brief.docx", _docx())
    assert dok.was == "Word-Dokument"
    assert [k for k, _ in dok.abschnitte] == ["Preisänderung", "Ihre Rechte"]


def test_excel() -> None:
    dok = lesen.oeffnen("a.xlsx", _xlsx())
    assert dok.tabelle[0][0] == "Ausgaben" and dok.tabelle[0][1][1] == ["Januar", "800", "61,5"]
    alles = _alles(assistent.zusammenfassen("a.xlsx", dok, "max", 1))
    assert "Summe 2.420" in alles and "Summe 119,75" in alles
    zeilen = _alles(assistent.antworten(dok, "standard", "Was war im Februar?"))
    assert "58,25" in zeilen and "Januar" not in zeilen


def test_powerpoint() -> None:
    dok = lesen.oeffnen("a.pptx", _pptx())
    assert [k for k, _ in dok.abschnitte] == ["Folie 1", "Folie 2"] and BRIEF[2] in dok.text


@pytest.mark.parametrize(("name", "daten", "was", "drin"), [
    ("a.txt", "\n".join(BRIEF).encode(), "Textdatei", "Kilowattstunde"),
    ("a.txt", "Grüße aus Köln, hier ist es schön.".encode("cp1252"), "Textdatei", "Grüße"),
    ("a.txt", "Grüße aus Köln".encode("utf-16"), "Textdatei", "Köln"),
    ("a.md", b"# Titel\n\nHallo **Welt** und [Link](https://x.de).", "Textdatei (Markdown)",
     "Hallo Welt und Link"),
    ("a.csv", "Name;Alter\nJö;12\nIda;9\n".encode(), "Tabelle (CSV)", "Jö | 12"),
    ("a.html", b"<html><title>T</title><script>boese()</script><p>Hallo &amp; Tsch&uuml;ss",
     "Webseite", "Hallo & Tschüss"),
    ("a.json", b'{"a": 1, "b": [2]}', "Daten (JSON)", '"b"'),
    ("a.rtf", b"{\\rtf1{\\fonttbl{\\f0 Arial;}}Hallo \\b Welt\\b0\\par Gr\\'fc\\'dfe}",
     "Textdokument (RTF)", "Hallo Welt"),
    ("a.eml", b"From: Ida <ida@x.de>\nSubject: Fest\nContent-Type: text/plain\n\nKomm am Montag.",
     "E-Mail", "Komm am Montag."),
])
def test_many_formats(name: str, daten: bytes, was: str, drin: str) -> None:
    dok = lesen.oeffnen(name, daten)
    assert dok.was == was and drin in dok.text
    assert "boese" not in dok.text
    for modell in ("standard", "max"):
        assert assistent.zusammenfassen(name, dok, modell, len(daten))["bloecke"]


def test_pictures_are_honest() -> None:
    png = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (640).to_bytes(4, "big") + (480).to_bytes(4, "big")
    alles = _alles(assistent.zusammenfassen("a.png", lesen.oeffnen("a.png", png), "max", 9))
    assert "640 × 480 Pixel" in alles and "kann ich nicht erkennen" in alles


@pytest.mark.parametrize(("name", "daten", "satz"), [
    ("scan.pdf", None, "Scan oder Foto"), ("a.mp3", b"ID3" + b"\0" * 99, "Hören"),
    ("a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 99, ".docx"),
    ("a.pdf", b"%PDF-1.4 kaputt", "beschädigt"), ("a.docx", b"PK\x03\x04kaputt", "beschädigt"),
    ("a.xyz", bytes(range(256)) * 9, "Format"), ("a.txt", b"  \n ", "kein Text")])
def test_what_cannot_be_read_says_why(name: str, daten: bytes | None, satz: str) -> None:
    with pytest.raises(lesen.NichtLesbar, match=satz):
        lesen.oeffnen(name, _pdf([[""]]) if daten is None else daten)


def test_xml_tricks_are_refused() -> None:
    import zipfile

    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr("word/document.xml", '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                                        "<w:document xmlns:w='w'><w:p><w:t>&x;</w:t></w:p>"
                                        "</w:document>")
    with pytest.raises(lesen.NichtLesbar):
        lesen.oeffnen("a.docx", puffer.getvalue())


@pytest.mark.parametrize("kopf", [b"%PDF-1.7\n", b"PK\x03\x04", b"{\\rtf1", b"\x89PNG\r\n\x1a\n",
                                  b"\xff\xd8\xff", b"RIFF1234WEBPVP8L", b"BM", b"<html>",
                                  b"{\"a\":"])
def test_garbage_never_crashes(kopf: bytes) -> None:
    for endung in ("txt", "csv", "json", "eml", "epub", "xlsx"):
        for daten in (kopf + os.urandom(2000), kopf + b"a, b; c\n" * 50, kopf):
            try:
                dok = lesen.oeffnen("x." + endung, daten)
            except lesen.NichtLesbar:
                continue
            for modell in ("standard", "max"):
                assistent.zusammenfassen("x", dok, modell, 1)
                assistent.antworten(dok, modell, "was ist a?")


@pytest.mark.parametrize("muster", ["x", "a@", "1.", "1 ", "€ 1.", "Bitte 1. Mai ", "Vermieter ",
                                    "protokoll ", "\n", "Telefon: 1 ", "https://", "| ", "A. "])
def test_hostile_text_is_fast(muster: str) -> None:
    import time

    start = time.monotonic()
    dok = lesen.oeffnen("a.txt", (muster * (600_000 // len(muster))).encode() + b"Ende")
    assistent.zusammenfassen("a.txt", dok, "max", 1)
    assistent.antworten(dok, "max", "Wann ist das Ende von Vermieter?")
    assert time.monotonic() - start < 10


def test_over_the_api(tablet: Geraet) -> None:
    kennung = tablet.hoch("brief.pdf", _pdf([BRIEF[:4], BRIEF[4:]]))["id"]
    antwort = tablet.json("POST", "/api/lesen", {"id": kennung, "modell": "max"})
    assert antwort["modell"] == "max" and "Darum geht es" in _alles(antwort)
    antwort = tablet.json("POST", "/api/lesen", {"id": kennung, "frage": "Welcher Betrag offen?"})
    assert antwort["modell"] == "standard" and "128,40" in _alles(antwort)
    antwort = tablet.json("POST", "/api/lesen", {"id": kennung, "was": "text"})
    assert [a["titel"] for a in antwort["abschnitte"]] == ["Seite 1", "Seite 2"]
    kennung = tablet.hoch("lied.mp3", b"ID3" + b"\0" * 99)["id"]
    antwort = tablet.json("POST", "/api/lesen", {"id": kennung})
    assert antwort["bloecke"][0]["art"] == "hinweis"


def test_a_missing_pdf_title_is_not_shown() -> None:
    """reportlab und viele Programme schreiben "untitled" hinein -- das hilft niemandem."""
    import io

    from reportlab.pdfgen import canvas

    from drive import lesen

    puffer = io.BytesIO()
    blatt = canvas.Canvas(puffer)
    blatt.drawString(50, 700, "Ein Satz ohne Titel im Dokument.")
    blatt.save()
    assert "Titel" not in dict(lesen.oeffnen("a.pdf", puffer.getvalue()).fakten)


def _mappe(*zeilen: list[Any], formate: dict[str, str], ab_1904: bool = False) -> bytes:
    import io

    import openpyxl
    from openpyxl.utils.datetime import CALENDAR_MAC_1904

    mappe = openpyxl.Workbook()
    if ab_1904:
        mappe.epoch = CALENDAR_MAC_1904
    blatt = mappe.active
    assert blatt is not None
    for zeile in zeilen:
        blatt.append(zeile)
    for spalte, form in formate.items():
        for zelle in blatt[spalte][1:]:
            zelle.number_format = form
    puffer = io.BytesIO()
    mappe.save(puffer)
    return puffer.getvalue()


@pytest.mark.parametrize("ab_1904", [False, True])
def test_excel_dates_read_like_dates(ab_1904: bool) -> None:
    """Excel speichert den 15.3.2026 als 46096. Genau so stand es im Text, und Max addierte es."""
    from datetime import datetime, time, timedelta

    from drive import assistent, lesen

    daten = _mappe(
        ["Fällig", "Beginn", "Uhrzeit", "Dauer", "Anteil", "Betrag", "Farbe", "Text"],
        [datetime(2026, 4, 1), datetime(2026, 3, 15, 8, 30), time(8, 24), timedelta(hours=26,
         minutes=5), 0.19, 1234.56, 7, "Zahlung fällig bis 15.03.2026"],
        [datetime(2026, 3, 15), datetime(2026, 3, 16, 17, 5, 9), time(23, 59, 58), timedelta(
         minutes=90), 0.125, 100, 8, "zweite"],
        formate={"A": "dd.mm.yyyy", "B": "yyyy\\-mm\\-dd\\ hh:mm:ss", "C": "h:mm", "D": "[h]:mm:ss",
                 "E": "0.0%", "F": '#,##0.00\\ "€"', "G": "[Red]0"}, ab_1904=ab_1904)
    dok = lesen.oeffnen("a.xlsx", daten)
    (_, zeilen), = dok.tabelle
    assert zeilen[1] == ["01.04.2026", "15.03.2026 08:30", "08:24", "26:05", "19 %", "1234,56",
                         "7", "Zahlung fällig bis 15.03.2026"]
    assert zeilen[2] == ["15.03.2026", "16.03.2026 17:05:09", "23:59:58", "1:30", "12,5 %", "100",
                         "8", "zweite"]
    bloecke = assistent.zusammenfassen("a.xlsx", dok, "max", 1)["bloecke"]
    spalten = dict(next(b["paare"] for b in bloecke if b["art"] == "paare"))
    assert spalten["Fällig"] == "von 15.03.2026 bis 01.04.2026"
    assert spalten["Betrag"].startswith("Summe 1.334,56")
    assert "46" not in str(spalten["Beginn"])


def test_a_list_that_starts_with_a_date_has_no_heading() -> None:
    from drive import assistent, lesen

    dok = lesen.oeffnen("a.csv", b"01.03.2026;Miete\n02.03.2026;Strom\n")
    bloecke = assistent.zusammenfassen("a.csv", dok, "max", 1)["bloecke"]
    assert not any("Spalten: 01.03.2026" in str(b) for b in bloecke)


@pytest.mark.parametrize(("name", "daten", "satz"), [
    ("a.json", b'{"name": "Jo", "alter": 7}', "Das ist eine Datei mit Daten (JSON)."),
    ("a.csv", b"a;b\n1;2\n3;4\n", "Das ist eine Tabelle (CSV)."),
    ("a.txt", b"Kurzer Text ohne besonderen Anlass.", "Das ist eine Textdatei.")])
def test_the_first_sentence_is_good_german(name: str, daten: bytes, satz: str) -> None:
    from drive import assistent, lesen

    dok = lesen.oeffnen(name, daten)
    assert assistent.zusammenfassen(name, dok, "standard", 1)["bloecke"][0]["text"] == satz
