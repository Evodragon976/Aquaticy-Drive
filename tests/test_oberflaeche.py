"""Die Oberflaeche in einem echten Browser: vom Tablet hochladen, am Handy abholen.

Braucht Playwright und Chromium. Fehlt eins davon, werden diese Tests uebersprungen.
"""

from __future__ import annotations

import io
import os
import re
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from wsgiref.simple_server import make_server

import pytest

from tests.conftest import CODE, PASSWORT

sync_api = pytest.importorskip("playwright.sync_api")
CHROMIUM = "/opt/pw-browsers/chromium"

BRIEF = ("Einladung zum Sommerfest\n\nDas Sommerfest der Schule findet am 12. Juni 2026 auf dem "
         "Sportplatz statt. Alle Familien sind eingeladen und bringen einen Kuchen mit. Bitte "
         "melden Sie sich bis zum 1. Juni 2026 im Sekretariat an. Der Eintritt kostet 4,50 € für "
         "Erwachsene und ist für Kinder frei. Bei Regen feiert die Schule in der Turnhalle.\n")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_api.sync_playwright() as p:
        weg = {"executable_path": CHROMIUM} if os.path.exists(CHROMIUM) else {}
        try:
            b = p.chromium.launch(**weg)
        except sync_api.Error as exc:
            pytest.skip(f"kein Chromium: {str(exc)[:80]}")
        yield b
        b.close()


@pytest.fixture
def adresse() -> Iterator[str]:
    from drive.app import app
    from tools.start import Leise, Server

    with make_server("127.0.0.1", 0, app, Server, Leise) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://localhost:{server.server_port}"
        server.shutdown()


class Seite:
    """Ein Geraet im Browser. Jeder Fehler auf der Seite laesst den Test scheitern."""

    def __init__(self, browser: Any, adresse: str, breite: int, hoehe: int) -> None:
        self.kontext = browser.new_context(viewport={"width": breite, "height": hoehe},
                                           locale="de-DE", accept_downloads=True)
        self.s = self.kontext.new_page()
        self.s.set_default_timeout(10_000)
        self.fehler: list[str] = []
        self.s.on("pageerror", lambda e: self.fehler.append(str(e)))
        self.s.on("console", lambda m: self.fehler.append(m.text) if m.type == "error" and
                  "Failed to load resource" not in m.text else None)
        self.s.goto(adresse)

    def anmelden(self, einrichten: bool = False) -> None:
        self.s.locator("#tor-form").wait_for()
        if einrichten:
            self.s.locator("[name=code]").fill(CODE)
        self.s.locator("[name=name]").fill("Jo")
        self.s.locator("[name=passwort]").fill(PASSWORT)
        self.s.locator("#tor-knopf").click()
        self.s.locator("#app").wait_for()

    def hoch(self, *dateien: tuple[str, str, bytes]) -> None:
        self.s.locator("#wahl").set_input_files(
            [{"name": n, "mimeType": t, "buffer": b} for n, t, b in dateien])

    def fertig(self, name: str) -> None:
        self.s.locator("#laeuft li.gut", has_text=name).wait_for()

    def datei(self, name: str) -> Any:
        return self.s.locator(".datei", has_text=name)

    def passt(self) -> None:
        """Nichts ragt seitlich heraus."""
        assert self.s.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.fixture
def geraete(browser: Any, adresse: str) -> Iterator[tuple[Seite, Seite]]:
    tablet = Seite(browser, adresse, 1024, 1366)
    tablet.anmelden(einrichten=True)
    handy = Seite(browser, adresse, 390, 844)
    handy.anmelden()
    yield tablet, handy
    for g in (tablet, handy):
        g.kontext.close()
        assert g.fehler == []


def _bild() -> bytes:
    return (Path(__file__).parents[1] / "drive/web/icon-512.png").read_bytes()


def test_from_tablet_to_phone(geraete: tuple[Seite, Seite], tmp_path: Path) -> None:
    tablet, handy = geraete
    gross = os.urandom(9_000_000)  # drei Teile
    tablet.hoch(("Einladung.txt", "text/plain", BRIEF.encode()), ("logo.png", "image/png", _bild()),
                ("daten.bin", "application/octet-stream", gross))
    for name in ("Einladung.txt", "logo.png", "daten.bin"):
        tablet.fertig(name)
    handy.s.reload()
    handy.datei("daten.bin").wait_for()
    assert handy.datei("logo.png").locator(".bildchen img").count() == 1
    handy.passt()
    handy.datei("daten.bin").locator(".haupt").click()
    with handy.s.expect_download() as warten:
        handy.s.locator("#blatt").get_by_role("button", name="Herunterladen").click()
    warten.value.save_as(tmp_path / "da.bin")
    assert warten.value.suggested_filename == "daten.bin"
    assert (tmp_path / "da.bin").read_bytes() == gross
    handy.passt()


def test_summary_question_and_text(geraete: tuple[Seite, Seite]) -> None:
    _, handy = geraete
    handy.hoch(("Einladung.txt", "text/plain", BRIEF.encode()))
    handy.fertig("Einladung.txt")
    handy.datei("Einladung.txt").locator(".haupt").click()
    blatt = handy.s.locator("#blatt")
    blatt.get_by_role("button", name="Zusammenfassen").click()
    blatt.locator(".antwort", has_text="Sommerfest").wait_for()
    blatt.get_by_role("button", name="Max").click()
    assert blatt.locator(".antwort").text_content() == ""
    blatt.get_by_role("button", name="Zusammenfassen").click()
    blatt.locator(".antwort", has_text="Termine und Daten").wait_for()
    blatt.get_by_role("button", name="Standard").click()
    blatt.locator(".antwort", has_text="Sommerfest").wait_for()  # gemerkt, ohne neue Anfrage
    blatt.get_by_label("Frage zur Datei").fill("Was kostet der Eintritt?")
    blatt.get_by_role("button", name="Fragen").click()
    blatt.locator(".antwort", has_text="4,50").wait_for()
    assert "keine Sprachmodelle" in (blatt.text_content() or "")
    blatt.get_by_role("button", name="Text öffnen").click()
    handy.s.locator("#lesen", has_text="Turnhalle").wait_for()
    handy.passt()
    handy.s.go_back()  # Zurueck schliesst erst den Text, dann die Datei
    handy.s.locator("#lesen").wait_for(state="hidden")
    assert blatt.is_visible()
    handy.s.go_back()
    blatt.wait_for(state="hidden")
    assert handy.datei("Einladung.txt").is_visible()


def test_danger_is_refused_and_caution_asks(geraete: tuple[Seite, Seite]) -> None:
    tablet, _ = geraete
    tablet.hoch(("rechnung.pdf.exe", "application/octet-stream", b"MZ" + b"\0" * 400))
    tablet.s.locator("#laeuft li.schlecht", has_text="Ai-guard").wait_for()
    assert tablet.datei("rechnung").count() == 0
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr("setup.bat", "echo hallo")
    tablet.hoch(("werkzeug.zip", "application/zip", puffer.getvalue()))
    tablet.fertig("werkzeug.zip")
    tablet.datei("werkzeug.zip").locator(".haupt").click()
    tablet.s.locator("#blatt .wache.vorsicht").wait_for()
    tablet.s.locator("#blatt").get_by_role("button", name="Herunterladen").click()
    with tablet.s.expect_download() as warten:
        tablet.s.get_by_role("button", name="Trotzdem laden").click()
    assert warten.value.suggested_filename == "werkzeug.zip"


def test_names_never_become_code(geraete: tuple[Seite, Seite]) -> None:
    tablet, _ = geraete
    tablet.s.locator("#neuer-ordner").click()
    tablet.s.locator("#frage input").fill("&lt;b&gt; & 'x'")
    tablet.s.locator("#frage [type=submit]").click()
    karte = tablet.s.locator(".ordnerkarte")
    karte.wait_for()
    assert tablet.s.locator(".ordnerkarte b").count() == 0
    tablet.hoch(("a.txt", "text/plain",
                 b"<img src=x onerror=window.boese=1> Dieser Satz ist lang genug zum Lesen."))
    tablet.fertig("a.txt")
    tablet.datei("a.txt").locator(".haupt").click()
    tablet.s.locator("#blatt").get_by_role("button", name="Text öffnen").click()
    tablet.s.locator("#lesen", has_text="onerror").wait_for()
    assert tablet.s.locator("#lesen img").count() == 0
    assert tablet.s.evaluate("window.boese") is None


def test_folders_stars_search_and_delete(geraete: tuple[Seite, Seite]) -> None:
    tablet, handy = geraete
    s = tablet.s
    s.locator("#neuer-ordner").click()
    s.locator("#frage input").fill("Schule")
    s.locator("#frage [type=submit]").click()
    s.locator(".ordnerkarte a").click()
    s.locator("#titel", has_text="Schule").wait_for()
    tablet.hoch(("eins.txt", "text/plain", b"eins eins"), ("zwei.txt", "text/plain", b"zwei zwei"))
    tablet.fertig("eins.txt")
    tablet.fertig("zwei.txt")
    tablet.datei("eins.txt").wait_for()
    tablet.datei("eins.txt").locator(".stern").click()
    s.locator("#wege").get_by_text("Favoriten").click()
    tablet.datei("eins.txt").wait_for()
    assert s.locator(".datei").count() == 1

    s.locator("#wege").get_by_text("Meine Dateien").click()
    s.locator("#titel", has_text="Meine Dateien").wait_for()
    assert s.locator(".datei").count() == 0
    s.locator("#suche").fill("zwei")
    tablet.datei("zwei.txt").locator(".haupt").click()
    s.locator("#blatt").get_by_role("button", name="Umbenennen").click()
    s.locator("#frage input").fill("drei")
    s.locator("#frage [type=submit]").click()
    s.locator("#blatt h2", has_text="drei.txt").first.wait_for()
    s.locator("#blatt").get_by_role("button", name="Verschieben").click()
    s.locator(".ziele button", has_text="Meine Dateien").click()
    s.keyboard.press("Escape")
    s.locator("#suche").fill("")
    tablet.datei("drei.txt").wait_for()

    s.locator("#auswaehlen").click()
    tablet.datei("drei.txt").locator(".haupt").click()
    s.locator("#auswahl").get_by_role("button", name="Löschen").click()
    s.locator("#frage").get_by_role("button", name="Löschen").click()
    tablet.datei("drei.txt").wait_for(state="detached")
    assert handy.s.locator("#app").is_visible()


def test_settings_and_logout_everywhere(geraete: tuple[Seite, Seite]) -> None:
    tablet, handy = geraete
    tablet.s.locator("#zu-einstellungen").click()
    fenster = tablet.s.locator("#einstellungen")
    fenster.locator("select").select_option("30")
    fenster.get_by_text("Gespeichert.").wait_for()
    fenster.get_by_role("button", name="Auf allen Geräten abmelden").click()
    tablet.s.locator("#tor").wait_for()
    handy.s.reload()
    handy.s.locator("#tor").wait_for()
    assert not handy.s.locator("#feld-code").is_visible()


def test_black_background_can_be_chosen(browser: Any, adresse: str) -> None:
    g = Seite(browser, adresse, 390, 844)
    g.anmelden(einrichten=True)
    grund = "getComputedStyle(document.body).backgroundColor"
    assert g.s.evaluate(grund) == "rgb(243, 247, 250)"
    g.s.locator("#zu-einstellungen").click()
    fenster = g.s.locator("#einstellungen")
    fenster.get_by_role("button", name="Schwarz").click()
    assert g.s.evaluate(grund) == "rgb(0, 0, 0)"
    g.s.reload()
    g.s.locator("#app").wait_for()
    assert g.s.evaluate(grund) == "rgb(0, 0, 0)"  # die Wahl bleibt
    assert g.s.locator("meta[name=theme-color]").get_attribute("content") == "#000000"
    g.s.locator("#zu-einstellungen").click()
    fenster.get_by_role("button", name="Automatisch").click()
    assert g.s.evaluate(grund) == "rgb(243, 247, 250)"
    g.s.emulate_media(color_scheme="dark")  # das Geraet wird dunkel, die Seite folgt sofort
    g.s.locator("html[data-farbe=schwarz]").wait_for(state="attached")
    assert g.s.evaluate(grund) == "rgb(0, 0, 0)"
    fenster.get_by_role("button", name="Hell").click()
    assert g.s.evaluate(grund) == "rgb(243, 247, 250)"
    assert g.fehler == []
    g.kontext.close()


def test_wrong_password_and_no_outside_requests(browser: Any, adresse: str) -> None:
    g = Seite(browser, adresse, 390, 844)
    fremd: list[str] = []
    g.s.on("request", lambda r: None if r.url.startswith((adresse, "blob:", "data:"))
           else fremd.append(r.url))
    g.anmelden(einrichten=True)
    g.hoch(("bild.png", "image/png", _bild()))
    g.fertig("bild.png")
    g.s.locator("#zu-einstellungen").click()
    g.s.get_by_role("button", name="Abmelden", exact=True).click()
    g.s.locator("[name=name]").fill("Jo")
    g.s.locator("[name=passwort]").fill("ganz falsch 12")
    g.s.locator("#tor-knopf").click()
    g.s.locator("#tor-fehler", has_text=re.compile(".+")).wait_for()
    g.passt()
    assert fremd == [] and g.fehler == []
    g.kontext.close()
