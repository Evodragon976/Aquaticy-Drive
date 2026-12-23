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

from tests.conftest import PASSWORT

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

    def anmelden(self, neu: bool = False, name: str = "Jo") -> None:
        self.s.locator("#tor-form").wait_for()
        if neu:
            self.s.get_by_role("button", name="Konto anlegen").click()
        self.s.locator("[name=name]").fill(name)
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
    tablet.anmelden(neu=True)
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


def test_new_files_appear_by_themselves(geraete: tuple[Seite, Seite]) -> None:
    """Das Handy liegt offen da, das Tablet laedt hoch. Nach einer Weile ruht das Nachsehen."""
    tablet, handy = geraete
    handy.s.clock.install()
    handy.s.reload()
    handy.s.locator("#app").wait_for()
    fragen: list[str] = []
    handy.s.on("request", lambda r: fragen.append(r.url) if "/api/liste" in r.url else None)
    tablet.hoch(("neu.txt", "text/plain", b"hallo"))
    tablet.fertig("neu.txt")
    assert handy.datei("neu.txt").count() == 0
    handy.s.clock.run_for(46_000)
    handy.datei("neu.txt").wait_for()
    handy.s.clock.run_for(45_000)
    assert handy.datei("neu.txt").count() == 1, "gibt es nichts Neues, bleibt alles, wie es ist"
    handy.s.clock.run_for(600_000)
    assert 2 <= len(fragen) <= 4 and all("?still=" in f for f in fragen)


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


def _liste_faelschen(seite: Seite) -> dict[str, Any]:
    """Was hier hineinkommt, ersetzt den echten Teil der Liste."""
    anders: dict[str, Any] = {}

    def antworten(route: Any) -> None:
        echt = route.fetch()
        route.fulfill(response=echt, json={**echt.json(), **anders})
    seite.s.route("**/api/liste*", antworten)
    return anders


def test_the_notice_about_deleted_files_comes_once(geraete: tuple[Seite, Seite]) -> None:
    """Stand schon eine Meldung da, kam der Hinweis nicht (oder erst irgendwann spaeter)."""
    s = geraete[0].s
    anders = _liste_faelschen(geraete[0])
    anders["speicher"] = {"belegt": 195_000_000, "grenze": 250_000_000, "schwelle": 0.8}
    s.reload()
    s.locator("#meldung", has_text="Dein Speicher ist zu 78 % voll").wait_for()
    anders["protokoll"] = [{"name": "alt.mp4", "wann": 1_800_000_000, "grund": "voll"}]
    geraete[0].hoch(("neu.txt", "text/plain", b"hallo"))
    s.locator("#meldung", has_text="Automatisch gelöscht: „alt.mp4“").wait_for()
    s.locator("#meldung").get_by_role("button", name="Meldung schließen").click()
    geraete[0].datei("neu.txt").locator(".stern").click()
    s.locator('.datei .stern[aria-pressed="true"]').wait_for()
    assert s.locator("#meldung").is_hidden(), "einmal reicht"


def test_a_folder_inside_itself_does_not_hang_the_page(geraete: tuple[Seite, Seite]) -> None:
    """So etwas gibt es nicht. Kaeme es doch, soll „Verschieben“ nicht endlos laufen."""
    tablet = geraete[0]
    anders = _liste_faelschen(tablet)
    anders["ordner"] = [{"id": "aaaaaaaaaaaa", "name": "Kreis", "in": ""},
                        {"id": "aaaaaaaaaaaa", "name": "Kreis", "in": "aaaaaaaaaaaa"}]
    tablet.hoch(("a.txt", "text/plain", b"hallo"))
    tablet.fertig("a.txt")
    tablet.datei("a.txt").locator(".haupt").click()
    tablet.s.locator("#blatt").get_by_role("button", name="Verschieben").click()
    tablet.s.locator(".ziele button", has_text="Kreis").wait_for()
    assert tablet.s.locator(".ziele button").count() == 2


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
    assert handy.s.locator("#tor-knopf").text_content() == "Anmelden"


def test_share_with_someone_without_an_account(geraete: tuple[Seite, Seite], browser: Any,
                                               adresse: str) -> None:
    tablet, _ = geraete
    inhalt = os.urandom(5_000_000)
    tablet.hoch(("Film <b>.bin", "application/octet-stream", inhalt),
                ("Foto.png", "image/png", _bild()))
    tablet.fertig("Foto.png")
    tablet.fertig("Film")
    s = tablet.s
    s.locator("#auswaehlen").click()
    for name in ("Film", "Foto"):
        tablet.datei(name).locator(".haupt").click()
    s.locator("#auswahl").get_by_role("button", name="Link teilen").click()
    s.locator("#frage").get_by_label("Wie oft").select_option("5")
    s.locator("#frage").get_by_label("Passwort").fill("Sesam 77")
    s.locator("#frage").get_by_role("button", name="Link machen").click()
    link = s.locator("#frage .linkfeld input").input_value()
    assert link.startswith(adresse + "/t#")
    s.locator("#frage").get_by_role("button", name="Fertig").click()
    assert s.locator(".linkmarke").count() == 2
    s.locator("#wege").get_by_text("Geteilt").click()
    s.locator("#titel", has_text="Geteilt").wait_for()
    assert s.locator(".datei").count() == 2

    gast = Seite(browser, link, 390, 844)
    g = gast.s
    g.locator("#passwort").fill("falsch")
    g.get_by_role("button", name="Öffnen").click()
    g.locator("#fehler", has_text="stimmt nicht").wait_for()
    g.locator("#passwort").fill("Sesam 77")
    g.get_by_role("button", name="Öffnen").click()
    g.locator(".datei", has_text="Film").wait_for()
    assert g.locator("#titel").text_content() == "2 Dateien für dich"
    assert g.locator(".datei b b").count() == 0
    assert g.locator(".bildchen img").evaluate("b => b.decode().then(() => b.naturalWidth)") > 0
    gast.passt()
    with g.expect_download() as warten:
        g.locator(".datei", has_text="Film").get_by_role("button").click()
    assert Path(warten.value.path()).read_bytes() == inhalt

    # Der Link ist weg, sobald man ihn loescht.
    tablet.datei("Film").locator(".haupt").click()
    s.locator("#blatt .link").wait_for()
    s.locator("#blatt").get_by_role("button", name="Link löschen").click()
    s.locator("#frage").get_by_role("button", name="Link löschen").click()
    s.locator("#blatt .link").wait_for(state="detached")
    g.reload()
    g.locator("#titel", has_text="Das klappt nicht").wait_for()
    assert gast.fehler == []
    gast.kontext.close()


def test_a_broken_link_says_so(browser: Any, adresse: str) -> None:
    for ende, text in (("/t", "Hier fehlt etwas"), ("/t#abc", "Das klappt nicht")):
        gast = Seite(browser, adresse + ende, 390, 844)
        gast.s.locator("#titel", has_text=text).wait_for()
        assert gast.fehler == []
        gast.kontext.close()


def test_two_people_and_deleting_an_account(geraete: tuple[Seite, Seite], browser: Any,
                                            adresse: str) -> None:
    tablet, _ = geraete
    tablet.hoch(("meins.txt", "text/plain", b"abc"))
    tablet.fertig("meins.txt")
    kim = Seite(browser, adresse, 390, 844)
    kim.s.get_by_role("button", name="Konto anlegen").click()
    kim.s.locator("[name=name]").fill("jo")
    kim.s.locator("[name=passwort]").fill(PASSWORT)
    kim.s.locator("#tor-knopf").click()
    kim.s.locator("#tor-fehler", has_text="gibt es schon").wait_for()
    kim.s.locator("[name=name]").fill("Kim")
    kim.s.locator("#tor-knopf").click()
    kim.s.locator("#leer").wait_for()
    assert kim.s.locator(".datei").count() == 0
    kim.s.locator("#zu-einstellungen").click()
    kim.s.get_by_role("button", name="Konto löschen").click()
    kim.s.locator("#frage input").fill("falsch")
    kim.s.get_by_role("button", name="Alles löschen").click()
    kim.s.locator("#frage .fehler", has_text="stimmt nicht").wait_for()
    kim.s.locator("#frage input").fill(PASSWORT)
    kim.s.get_by_role("button", name="Alles löschen").click()
    kim.s.locator("#tor").wait_for()
    assert tablet.datei("meins.txt").is_visible() and kim.fehler == []
    kim.kontext.close()


def test_deleting_a_folder_asks_and_then_does_it(geraete: tuple[Seite, Seite]) -> None:
    """Die Rueckfrage verschwand sofort wieder: Das Schliessen davor raeumte sie weg."""
    s = geraete[0].s
    s.locator("#neuer-ordner").click()
    s.locator("#frage input").fill("Alt")
    s.locator("#frage [type=submit]").click()
    s.locator(".ordnerkarte .rund").click()
    s.locator("#frage").get_by_role("button", name="Löschen").click()
    s.locator("#frage h2", has_text="Ordner „Alt“ löschen?").wait_for()
    s.wait_for_timeout(200)
    s.locator("#frage").get_by_role("button", name="Löschen").click()
    s.locator(".ordnerkarte").wait_for(state="detached")


def test_when_the_scanner_was_away(geraete: tuple[Seite, Seite],
                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from drive import clamav

    tablet, _ = geraete
    monkeypatch.setattr(clamav, "an", lambda: True)
    monkeypatch.setattr(clamav, "pruefen", lambda *_: ("offen", "", ""))
    tablet.hoch(("a.txt", "text/plain", b"abc"))
    tablet.fertig("a.txt")
    tablet.datei("a.txt").locator(".haupt").click()
    blatt = tablet.s.locator("#blatt")
    blatt.locator(".wache", has_text="ClamAV hat noch nicht geprüft").wait_for()
    blatt.get_by_role("button", name="Link teilen").click()
    tablet.s.locator("#frage", has_text="lässt sich nicht teilen").wait_for()
    tablet.s.locator("#frage").get_by_role("button", name="Schließen").click()
    monkeypatch.setattr(clamav, "pruefen", lambda *_: ("sauber", "", "2026-12-22"))
    blatt.get_by_role("button", name="Jetzt prüfen").click()
    blatt.locator(".wache", has_text="Ai-guard und ClamAV haben nichts gefunden").wait_for()
    assert "22. Dezember 2026" in (blatt.locator(".wache").text_content() or "")


def test_black_background_can_be_chosen(browser: Any, adresse: str) -> None:
    g = Seite(browser, adresse, 390, 844)
    g.anmelden(neu=True)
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
    g.anmelden(neu=True)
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
