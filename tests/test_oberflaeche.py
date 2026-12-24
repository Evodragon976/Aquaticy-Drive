"""Die Oberflaeche in einem echten Browser: vom Tablet hochladen, am Handy abholen.

Braucht Playwright und Chromium. Fehlt eins davon, werden diese Tests uebersprungen.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import threading
import time
import wave
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from wsgiref.simple_server import make_server

import pytest

from drive import ablage, links
from drive.gemeinsam import Fehler
from tests.conftest import PASSWORT, Geraet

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

    def ende(self) -> None:
        # Vielleicht ist noch eine Anfrage unterwegs, die ein Test umgeleitet hat.
        self.s.unroute_all(behavior="ignoreErrors")
        self.kontext.close()
        assert self.fehler == []


@pytest.fixture
def geraete(browser: Any, adresse: str) -> Iterator[tuple[Seite, Seite]]:
    tablet = Seite(browser, adresse, 1024, 1366)
    tablet.anmelden(neu=True)
    handy = Seite(browser, adresse, 390, 844)
    handy.anmelden()
    yield tablet, handy
    for g in (tablet, handy):
        g.ende()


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


def test_the_sorting_can_be_read_on_a_phone(geraete: tuple[Seite, Seite]) -> None:
    """Dort stand nur „Neue…“."""
    handy = geraete[1].s
    for breite in (320, 390):
        handy.set_viewport_size({"width": breite, "height": 700})
        fehlt = handy.locator("#sortieren").evaluate("""(f) => {
          const c = getComputedStyle(f);
          const stift = document.createElement("canvas").getContext("2d");
          stift.font = c.font;
          const platz = f.clientWidth - parseFloat(c.paddingLeft) - parseFloat(c.paddingRight);
          return [...f.options].filter((o) => stift.measureText(o.text).width > platz)
            .map((o) => o.text); }""")
        assert fehlt == []
        geraete[1].passt()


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
    s.locator("#titel", has_text="Favoriten").wait_for()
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


def test_the_upload_window_does_not_cover_the_buttons(geraete: tuple[Seite, Seite]) -> None:
    """Auf dem Tablet lag es neun Sekunden lang ueber „Löschen“ und „Auswahl beenden“."""
    frei = """() => [...document.querySelectorAll("#auswahl button")].map((k) => {
      const r = k.getBoundingClientRect();
      return k.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); })"""
    for geraet in geraete:
        geraet.hoch(("a.txt", "text/plain", b"abc"))
        geraet.fertig("a.txt")
        geraet.s.locator(".datei").first.wait_for()
        geraet.s.locator("#auswaehlen").click()
        geraet.s.locator(".datei .haupt").first.click()
        for breite in (geraet.s.viewport_size["width"], 900):
            geraet.s.set_viewport_size({"width": breite, "height": 844})
            geraet.s.locator("#auswahl").wait_for()
            assert geraet.s.locator("#laeuft").is_visible()
            assert geraet.s.evaluate(frei) == [True] * 6, breite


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
    anders["speicher"] = {"belegt": 780_000_000, "grenze": 1_000_000_000, "schwelle": 0.8,
                          "frei": 1_000_000_000}
    s.reload()
    s.locator("#meldung", has_text="Dein Speicher ist zu 78 % voll").wait_for()
    anders["protokoll"] = [{"name": "alt.mp4", "wann": 1_800_000_000, "grund": "voll"}]
    geraete[0].hoch(("neu.txt", "text/plain", b"hallo"))
    s.locator("#meldung", has_text="Automatisch gelöscht: „alt.mp4“").wait_for()
    s.locator("#meldung").get_by_role("button", name="Meldung schließen").click()
    geraete[0].datei("neu.txt").locator(".stern").click()
    s.locator('.datei .stern[aria-pressed="true"]').wait_for()
    assert s.locator("#meldung").is_hidden(), "einmal reicht"


def test_a_warning_before_others_fill_the_storage(geraete: tuple[Seite, Seite]) -> None:
    """Die eigenen 80 % sind weit weg. Trotzdem loescht Drive bald, denn alle teilen sich den
    Speicher. Das soll niemanden ueberraschen."""
    s = geraete[0].s
    anders = _liste_faelschen(geraete[0])
    voll = {"belegt": 300_000_000, "grenze": 1_000_000_000, "schwelle": 0.8, "frei": 420_000_000}
    anders["speicher"] = voll
    s.reload()
    s.locator("#app").wait_for()
    assert s.locator("#meldung").is_hidden(), "noch 120 MB: kein Grund zur Sorge"
    anders["speicher"] = {**voll, "frei": 370_000_000}
    s.reload()
    s.locator("#meldung", has_text="Der gemeinsame Speicher aller Konten ist fast voll").wait_for()


def test_making_room_is_told(geraete: tuple[Seite, Seite], monkeypatch: pytest.MonkeyPatch) -> None:
    tablet = geraete[0]
    monkeypatch.setattr("drive.haushalt.gesamt", lambda: 50_000_000)
    Geraet().konto("Kim").json("POST", "/api/hochladen/start",
                               {"name": "x.bin", "groesse": 38_000_000})
    tablet.hoch(("alt.bin", "", b"x" * 5_000_000))
    tablet.fertig("alt.bin")
    tablet.hoch(("neu.bin", "", b"x" * 6_000_000))
    tablet.s.locator("#laeuft li.gut", has_text="Platz gemacht: 1 Datei gelöscht").wait_for()
    tablet.datei("alt.bin").wait_for(state="detached")
    tablet.s.locator("#zu-einstellungen").click()
    fenster = tablet.s.locator("#einstellungen")
    assert "weil der gemeinsame Speicher voll war" in (fenster.text_content() or "")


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


# -- Ansehen und Anmelden hinter einem Link --------------------------------------------------------

FILM = """async () => {
  const c = document.createElement("canvas");
  c.width = 64; c.height = 36;
  const s = c.getContext("2d");
  const r = new MediaRecorder(c.captureStream(25), { mimeType: "video/webm" });
  const teile = [];
  r.ondataavailable = (e) => teile.push(e.data);
  r.start();
  for (let i = 0; i < 20; i++) {
    s.fillStyle = i % 2 ? "#0a5fc7" : "#41b8f5";
    s.fillRect(0, 0, 64, 36);
    await new Promise((f) => setTimeout(f, 40));
  }
  await new Promise((f) => { r.onstop = f; r.stop(); });
  return [...new Uint8Array(await new Blob(teile).arrayBuffer())];
}"""


def _ton(sekunden: int = 1) -> bytes:
    """16.000 Byte je Sekunde."""
    aus = io.BytesIO()
    with wave.open(aus, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x10" * 8000 * sekunden)
    return aus.getvalue()


def _link(*dateien: tuple[str, bytes], name: str = "Jo", bild: str = "", **mehr: Any) -> str:
    """Laedt ohne Umweg ueber die Oberflaeche hoch. Returns: das Ende der Adresse."""
    jo = Geraet().konto(name)
    ids = [jo.hoch(n, inhalt, bild=bild)["id"] for n, inhalt in dateien]
    antwort = jo.json("POST", "/api/teilen",
                      {"tat": "neu", "ids": ids, "tage": 7, "mal": 1, **mehr})
    return "/t#" + str(antwort["marke"])


@pytest.fixture
def gast(browser: Any, adresse: str) -> Iterator[Any]:
    """Oeffnet einen Link am Handy, ohne Konto. Jeder Fehler auf der Seite zaehlt."""
    offen: list[Seite] = []

    def oeffnen(link: str) -> Seite:
        offen.append(Seite(browser, adresse + link, 390, 844))
        offen[-1].anfragen = []  # type: ignore[attr-defined]
        offen[-1].s.on("request", lambda r, g=offen[-1]: g.anfragen.append(r.url))
        return offen[-1]
    yield oeffnen
    for g in offen:
        g.ende()


def _ansehen(g: Seite, name: str, was: str, bis: str = "visible") -> Any:
    g.s.locator(".datei", has_text=name).locator("button.haupt").click()
    feld = g.s.locator(f"#blatt .schau {was}")
    feld.wait_for(state=bis)
    return feld


def test_look_at_everything_without_an_account(browser: Any, adresse: str, gast: Any,
                                               tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    werkstatt = Seite(browser, adresse + "/t", 390, 844)
    film = bytes(werkstatt.s.evaluate(FILM))
    werkstatt.kontext.close()
    puffer = io.BytesIO()
    blatt = canvas.Canvas(puffer)
    blatt.drawString(72, 700, "Hallo")
    blatt.save()
    alles = [("Foto.png", _bild()), ("Film.webm", film), ("Ton.wav", _ton()),
             ("Brief.pdf", puffer.getvalue()), ("Notiz.txt", "Grüße & <b>Küsse</b>".encode()),
             ("Protokoll.docx", b"PK\x05\x06" + b"\0" * 18)]
    link = _link(*alles)
    g = gast(link)
    s = g.s
    s.locator("#titel", has_text="6 Dateien für dich").wait_for()
    assert not [u for u in g.anfragen if "/holen" in u], "nur aufmachen zaehlt noch nicht"

    foto = _ansehen(g, "Foto.png", "img")
    assert foto.evaluate("b => b.decode().then(() => b.naturalWidth)") == 512
    g.passt()
    s.go_back()
    s.locator("#blatt").wait_for(state="hidden")
    assert s.locator("#titel").is_visible(), "Zurueck schliesst nur das Bild"
    foto = _ansehen(g, "Foto.png", "img")
    foto.evaluate("b => { b.gemerkt = true; }")
    s.keyboard.press("Escape")
    vorher = len(g.anfragen)
    assert _ansehen(g, "Foto.png", "img").evaluate("b => b.gemerkt"), "dasselbe Bild"
    assert len(g.anfragen) == vorher, "noch einmal ansehen laedt nichts neu"
    with s.expect_download() as warten:
        s.locator("#blatt").get_by_role("button", name="Herunterladen").click()
    assert Path(warten.value.path()).read_bytes() == _bild(), "der Link gilt nur fuer ein Mal"
    s.keyboard.press("Escape")

    spielt = "async (v) => { v.muted = v.loop = true; await v.play(); while (!v.currentTime) " \
             "await new Promise((f) => setTimeout(f, 20)); return true; }"
    still = "async (v) => { for (let i = 0; i < 100 && !v.paused; i++) await new " \
            "Promise((f) => setTimeout(f, 20)); return v.paused; }"
    for name, art in (("Film.webm", "video"), ("Ton.wav", "audio")):
        spieler = _ansehen(g, name, art).element_handle()
        assert spieler.evaluate(spielt)
        s.locator("#blatt").get_by_role("button", name="Schließen").click()
        s.locator("#blatt").wait_for(state="hidden")
        assert spieler.evaluate(still), "geschlossen heisst still"

    pdf = _ansehen(g, "Brief.pdf", "a")
    assert pdf.get_attribute("target") == "_blank" and "noopener" in pdf.get_attribute("rel")
    kopf = s.evaluate("""async (weg) => { const a = await fetch(weg);
      return [a.headers.get("content-type"), a.headers.get("content-disposition")]; }""",
                      pdf.get_attribute("href"))
    assert kopf[0] == "application/pdf" and kopf[1].startswith("inline")
    s.keyboard.press("Escape")

    text = _ansehen(g, "Notiz.txt", "pre")
    assert text.text_content() == "Grüße & <b>Küsse</b>" and text.locator("b").count() == 0
    s.keyboard.press("Escape")
    assert s.locator(".datei", has_text="Protokoll").locator("button.haupt").count() == 0
    s.locator("#alle").get_by_role("button", name="Alle herunterladen").wait_for()

    # Fuenf Dateien angesehen, eine davon auch geladen: Das sind fuenf von sechs Abrufen.
    assert _abrufe() == 5
    zweiter = gast(link).s
    zweiter.locator(".datei", has_text="Foto.png").wait_for()
    with s.expect_download():
        s.get_by_role("button", name="„Protokoll.docx“ herunterladen").click()
    zweiter.locator(".datei", has_text="Foto.png").locator("button.haupt").click()
    zweiter.locator("#fehler", has_text="aufgebraucht").wait_for()
    assert zweiter.locator("#blatt").is_hidden()
    zweiter.reload()
    zweiter.locator("#titel", has_text="Dieser Link ist aufgebraucht").wait_for()


def test_every_download_counts_but_a_double_tap_does_not(gast: Any) -> None:
    link = _link(("a.txt", b"hallo"), ("b.txt", b"hallo"), mal=5)
    s = gast(link).s
    laden = s.get_by_role("button", name="„a.txt“ herunterladen")
    with s.expect_download():
        laden.dblclick()
    s.wait_for_timeout(300)
    vorher = _abrufe()
    assert vorher <= 2
    with s.expect_download():
        laden.click()
    assert _abrufe() == vorher + 1, "jeder weitere Download zaehlt"


def test_texts_in_every_alphabet(gast: Any) -> None:
    lang = "x" * 299_999 + "ü" + "ende"  # Das ü liegt genau auf der Grenze.
    g = gast(_link(("utf16.txt", "Grüße aus Łódź".encode("utf-16")),
                   ("alt.txt", "Schöne Grüße".encode("cp1252")), ("lang.txt", lang.encode()),
                   ("kaputt.txt", b"abc\0\1\2" * 9), ("leer.csv", b"a;b\r\n1;2\r\n")))
    for name, soll in (("utf16.txt", "Grüße aus Łódź"), ("alt.txt", "Schöne Grüße"),
                       ("lang.txt", "x" * 299_999), ("leer.csv", "a;b\r\n1;2\r\n")):
        assert _ansehen(g, name, "pre").text_content() == soll, name
        weiter = g.s.locator("#blatt", has_text="Das ist nur der Anfang").count()
        assert weiter == (name == "lang.txt")
        g.s.keyboard.press("Escape")
    hinweis = _ansehen(g, "kaputt.txt", ".mitte-text")
    assert "kein lesbarer Text" in hinweis.text_content()


def test_a_slow_photo_says_that_it_is_loading(gast: Any) -> None:
    g = gast(_link(("Foto.png", _bild()), ("a.txt", b"hallo")))
    wartet: list[Any] = []
    g.s.route("**/ansehen/**", lambda r: wartet.append(r))
    for mal in range(2):  # Zu und wieder auf: Es laedt weiter und erscheint im neuen Fenster.
        if mal:
            g.s.keyboard.press("Escape")
        foto = _ansehen(g, "Foto.png", "img", "attached")
        hinweis = g.s.locator("#blatt .arbeitet", has_text="Öffnet")
        assert hinweis.is_visible()
        for teil in (hinweis, foto):  # Das Bild waechst ueber den Hinweis.
            assert teil.evaluate("(x) => getComputedStyle(x).gridArea").startswith("1 / 1")
    assert len(wartet) == 1
    wartet[0].continue_()
    assert foto.evaluate("b => b.decode().then(() => b.naturalWidth)") == 512
    hinweis.wait_for(state="detached")
    assert foto.is_visible()
    g.s.keyboard.press("Escape")
    g.s.unroute_all()
    _ansehen(g, "a.txt", "pre")
    g.s.keyboard.press("Escape")
    assert _ansehen(g, "Foto.png", "img").is_visible()
    assert g.s.locator("#blatt .arbeitet").count() == 0


def test_what_the_browser_cannot_show(gast: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fotos vom iPhone (HEIC) kennt kaum ein Browser. Und manche Datei ist einfach kaputt."""
    import base64

    from PIL import Image

    puffer = io.BytesIO()
    Image.new("RGB", (400, 300), "#41b8f5").save(puffer, "JPEG")
    kleines = base64.b64encode(puffer.getvalue()).decode()
    heic = b"\x00\x00\x00\x18ftypheic" + b"x" * 5000
    g = gast(_link(("IMG_1.heic", heic), bild=kleines))
    g.s.get_by_role("button", name="Vorschau ansehen").click()
    bild = g.s.locator("#blatt .schau img")
    assert bild.evaluate("b => b.decode().then(() => b.naturalWidth)") == 400
    assert g.s.locator("#blatt", has_text="nur eine kleine Vorschau").count() == 1
    assert not [u for u in g.anfragen if "/holen" in u], "die Vorschau kostet keinen Abruf"

    film = b"\x00\x00\x00\x18ftypisom" + b"x" * 5000
    foto = b"\x89PNG\r\n\x1a\n" + b"x" * 5000
    for wer, name, inhalt in (("Kim", "Film.mp4", film), ("Mia", "Foto.png", foto)):
        kaputt = gast(_link((name, inhalt), name=wer))
        kaputt.s.get_by_role("button", name="Ansehen").click()
        kaputt.s.locator("#blatt", has_text="Browser kann diese Datei nicht zeigen").wait_for()
        with kaputt.s.expect_download() as warten:
            kaputt.s.locator("#blatt").get_by_role("button", name="Herunterladen").click()
        assert Path(warten.value.path()).read_bytes() == inhalt, "ohne einen zweiten Abruf"


LANG = 700  # Sekunden, rund 11 MB: So etwas laedt Chrome in Happen.
WARTEN = "new Promise((f) => setTimeout(f, 20))"


def _jo() -> Geraet:
    jo = Geraet()
    jo.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    return jo


def _abrufe() -> int:
    return int(_jo().liste()["links"][0]["zahl"])


def test_a_long_recording_comes_in_portions(gast: Any) -> None:
    """Der Server schickt nur 8 MB auf einmal. Der Browser muss von selbst weiterfragen."""
    g = gast(_link(("Ton.wav", _ton(LANG))))
    bereiche: list[str] = []
    g.s.on("request", lambda r: bereiche.append(r.headers.get("range", ""))
           if "/ansehen/" in r.url else None)
    g.s.get_by_role("button", name="Anhören").click()
    ton = g.s.locator("#blatt audio")
    ton.wait_for()
    grenze = 8 * 1024 * 1024 / 16_000  # hier hoert die erste Antwort auf
    weiter = ton.evaluate(f"""async (v) => {{ v.muted = true; v.currentTime = {grenze - 1};
      v.playbackRate = 8; await v.play();
      for (let i = 0; i < 200 && v.currentTime < {grenze + 1}; i++) await {WARTEN};
      return [v.currentTime >= {grenze + 1}, v.error, v.isConnected]; }}""")
    assert weiter == [True, None, True]
    assert len(bereiche) >= 2 and all(re.fullmatch(r"bytes=\d+-", b) for b in bereiche)
    assert _abrufe() == 1


def _aufbrauchen() -> None:
    """Als haette jemand die Menge aller Adressen von bisher verbraucht."""
    links._GEHOLT.update(dict.fromkeys(links._GEHOLT, 10 ** 12))


SPRINGEN = f"""async (v, wo) => {{ v.muted = true; await v.play(); v.currentTime = wo;
  for (let i = 0; i < 250 && v.isConnected && (v.error || v.seeking || v.paused
    || v.readyState < 3 || v.currentTime < wo); i++) await {WARTEN};
  return [v.isConnected && !v.paused, v.error, v.currentTime >= wo, v.src]; }}"""


def test_a_worn_out_address_is_renewed_while_playing(gast: Any) -> None:
    """Nach sehr vielen Spruengen ist die Menge weg. Es geht an derselben Stelle weiter."""
    g = gast(_link(("Ton.wav", _ton(LANG)), mal=5))
    g.s.get_by_role("button", name="Anhören").click()
    ton = g.s.locator("#blatt audio")
    ton.wait_for()
    *gut, adresse = ton.evaluate(SPRINGEN, 1)
    assert gut == [True, None, True]
    _aufbrauchen()
    *gut, neue = ton.evaluate(SPRINGEN, 650)  # Das hat Chrome noch nicht geladen.
    assert gut == [True, None, True] and neue != adresse and _abrufe() == 2
    for _ in range(3):  # Inzwischen holen andere den Rest.
        Geraet().json("POST", "/api/geteilt/holen", {"marke": g.s.url.split("#")[1], "nr": 0})
    _aufbrauchen()
    ton.evaluate("(v) => { v.currentTime = 560; }")
    g.s.locator("#fehler", has_text="Dieser Link ist aufgebraucht").wait_for()
    assert g.s.locator("#blatt").is_hidden()


@pytest.mark.parametrize("sekunden", [1, LANG])
def test_an_address_worn_out_from_the_start_is_renewed(
        gast: Any, monkeypatch: pytest.MonkeyPatch, sekunden: int) -> None:
    """Wer dieselbe Datei spaeter noch einmal oeffnet, kommt mit einer aufgebrauchten Adresse."""
    karten: list[str] = []
    echt = links.geholt

    def geholt(zweck: str, karte: str, menge: int, groesse: int) -> None:
        karten.append(karte)
        echt(zweck, karte, 10 ** 12 if karte == karten[0] else menge, groesse)
    monkeypatch.setattr(links, "geholt", geholt)
    g = gast(_link(("Ton.wav", _ton(sekunden)), mal=5))
    assert _ansehen(g, "Ton.wav", "audio").evaluate(SPRINGEN, 0.1)[:3] == [True, None, True]
    assert len(set(karten)) == 2 and _abrufe() == 2


@pytest.mark.parametrize("sekunden", [1, LANG])
def test_a_new_address_that_fails_too_is_the_last(
        gast: Any, monkeypatch: pytest.MonkeyPatch, sekunden: int) -> None:
    """Sonst holte die Seite immer weiter neue Adressen, bis der Link aufgebraucht ist."""
    def geholt(*_: Any) -> None:
        raise Fehler("Diese Adresse ist aufgebraucht.", 410)
    monkeypatch.setattr(links, "geholt", geholt)
    g = gast(_link(("Ton.wav", _ton(sekunden)), mal=5))
    g.s.get_by_role("button", name="Anhören").click()
    g.s.locator("#fehler", has_text="Diese Adresse ist aufgebraucht").wait_for()
    assert g.s.locator("#blatt").is_hidden() and _abrufe() == 2


def test_a_worn_out_photo_address_is_renewed(gast: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Statt "Dein Browser kann diese Datei nicht zeigen" -- am Browser lag es nicht."""
    karten: list[str] = []
    echt = links.geholt

    def geholt(zweck: str, karte: str, menge: int, groesse: int) -> None:
        karten.append(karte)
        echt(zweck, karte, 10 ** 12 if karte == karten[0] else menge, groesse)
    monkeypatch.setattr(links, "geholt", geholt)
    g = gast(_link(("Foto.png", _bild()), mal=5))
    assert _ansehen(g, "Foto.png", "img").evaluate("b => b.naturalWidth") == 512
    assert len(set(karten)) == 2 and _abrufe() == 2


def test_the_reason_is_told_when_a_photo_does_not_come(gast: Any,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    def geholt(*_: Any) -> None:
        raise Fehler("Diese Adresse ist aufgebraucht.", 410)
    monkeypatch.setattr(links, "geholt", geholt)
    g = gast(_link(("Foto.png", _bild()), mal=5))
    g.s.get_by_role("button", name="Ansehen").click()
    g.s.locator("#fehler", has_text="Diese Adresse ist aufgebraucht").wait_for()
    assert g.s.locator("#blatt").is_hidden() and _abrufe() == 2


@pytest.mark.parametrize("wie", ["abgerissen", "leer"])
def test_loading_gives_up_after_a_few_tries(gast: Any, wie: str) -> None:
    g = gast(_link(("Ton.wav", _ton()), mal=5))
    g.s.clock.install()
    g.s.reload()
    versuche: list[Any] = []

    def antworten(route: Any) -> None:
        versuche.append(route.request)
        if wie == "leer":
            route.fulfill(status=206, body=b"")
        else:
            route.abort()
    g.s.route("**/ansehen/**", antworten)
    g.s.get_by_role("button", name="Anhören").click()
    g.s.locator("#blatt .arbeitet", has_text="Lädt").wait_for()
    for _ in range(40):
        g.s.clock.run_for(500)
    g.s.locator("#fehler", has_text="Keine Verbindung").wait_for()
    assert len(versuche) == 4 and _abrufe() == 1


def test_a_short_trouble_costs_no_new_fetch(gast: Any) -> None:
    """Die Adresse geht noch. Dann spielt dieselbe weiter -- aber nicht wieder und wieder."""
    g = gast(_link(("Ton.wav", _ton(LANG)), mal=5))
    g.s.get_by_role("button", name="Anhören").click()
    ton = g.s.locator("#blatt audio")
    ton.wait_for()
    adresse = ton.evaluate(SPRINGEN, 1)[3]
    stoerung = lambda r: r.fulfill(status=502, body="Bad Gateway")  # noqa: E731
    g.s.route("**/ansehen/**", stoerung, times=1)
    assert ton.evaluate(SPRINGEN, 650) == [True, None, True, adresse]
    g.s.route("**/ansehen/**", stoerung, times=1)
    ton.evaluate("(v) => { v.currentTime = 560; }")
    g.s.locator("#blatt", has_text="Dein Browser kann diese Datei nicht zeigen").wait_for()
    assert _abrufe() == 1


def test_the_reason_is_told_when_nothing_plays(geraete: tuple[Seite, Seite],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Ist die Datenmenge des Monats weg, liegt es nicht am Browser."""
    s = geraete[1].s
    _jo().hoch("Ton.wav", _ton(LANG))
    s.reload()
    monkeypatch.setattr("drive.haushalt.grenzen", lambda reserve=False: [0, 0, 0])
    monkeypatch.setattr("drive.ablage._reicht", lambda *_: False)
    geraete[1].datei("Ton.wav").locator(".haupt").click()
    s.locator("#blatt").get_by_role("button", name="Abspielen").click()
    s.locator("#blatt .gross", has_text="30 Tage").wait_for()


def test_a_damaged_spot_does_not_ask_for_a_new_address(gast: Any) -> None:
    g = gast(_link(("Ton.wav", _ton(LANG)), mal=5))
    g.s.get_by_role("button", name="Anhören").click()
    ton = g.s.locator("#blatt audio")
    ton.wait_for()
    ton.evaluate(f"""async (v) => {{ while (v.readyState < 1) await {WARTEN};
      Object.defineProperty(v, "error", {{ value: {{ code: 3 }} }});
      v.dispatchEvent(new Event("error")); }}""")
    g.s.locator("#blatt", has_text="Dein Browser kann diese Datei nicht zeigen").wait_for()
    assert _abrufe() == 1


def test_a_big_video_nobody_can_play_counts_once(gast: Any) -> None:
    """Etwa ein Film vom iPhone. Auch beim zweiten Mal liegt es an der Datei, nicht am Link."""
    g = gast(_link(("Film.mp4", b"\x00\x00\x00\x18ftypisom" + b"x" * 11_000_000), mal=5))
    g.s.evaluate("""() => { window.versuche = 0;
      document.addEventListener("loadstart", () => { window.versuche++; }, true); }""")
    for mal in (1, 2):
        g.s.get_by_role("button", name="Ansehen").click()
        g.s.locator("#blatt", has_text="Dein Browser kann diese Datei nicht zeigen").wait_for()
        assert g.s.evaluate("window.versuche") == mal, "noch einmal laden hilft da nicht"
        g.s.keyboard.press("Escape")
        g.s.locator("#blatt").wait_for(state="hidden")
    assert _abrufe() == 1


def test_on_an_iphone_the_file_is_loaded_once(browser: Any, adresse: str) -> None:
    """Safari bestellt nach jedem Sprung alles bis zum Ende. Dort laedt die Datei darum einmal ganz,
    Stueck fuer Stueck. Danach kommt keine Anfrage mehr, egal wie oft jemand springt."""
    ton = _ton(2 * LANG)[:44] + os.urandom(16_000 * 2 * LANG)  # drei Stuecke
    stueck = 2 * ablage.TEIL
    link = _link(("Ton.wav", ton), ("a.txt", b"hallo"))
    g = Seite(browser, "about:blank", 390, 844)
    g.kontext.add_init_script("""
      Object.defineProperty(navigator, "vendor", { get: () => "Apple Computer, Inc." });
      const echt = URL.createObjectURL;
      URL.createObjectURL = (b) => { window.ganz = b; return echt(b); };""")
    g.s.goto(adresse + link)
    bereiche: list[str] = []
    g.s.on("request", lambda r: bereiche.append(r.headers.get("range", ""))
           if "/ansehen/" in r.url else None)

    def holprig(route: Any) -> None:
        """Beim zweiten Stueck reisst die Verbindung ab, einmal sofort und einmal unterwegs."""
        if len(bereiche) == 2:
            route.abort()
        elif len(bereiche) == 3:
            route.fulfill(status=206, content_type="audio/wav", body=ton[stueck:stueck + 1000])
        else:
            route.continue_()
    g.s.route("**/ansehen/**", holprig)
    feld = _ansehen(g, "Ton.wav", "audio")
    zwei = f"bytes={stueck}-{2 * stueck - 1}"
    assert bereiche == [
        f"bytes=0-{stueck - 1}", zwei, zwei, f"bytes={stueck + 1000}-{2 * stueck - 1}",
        f"bytes={2 * stueck}-{len(ton) - 1}"], "nichts doppelt, und weiter, wo es aufhoerte"
    pruefsumme = g.s.evaluate("""async () => Array.from(new Uint8Array(await crypto.subtle.digest(
      "SHA-256", await window.ganz.arrayBuffer())))""")
    assert bytes(pruefsumme) == hashlib.sha256(ton).digest()
    assert g.s.evaluate("window.ganz.type") == "audio/wav", "ohne Typ spielt Safari nichts"
    for wo in (1200, 3, 450, 1390, 100):
        assert feld.evaluate(SPRINGEN, wo)[:3] == [True, None, True]
    assert len(bereiche) == 5 and _abrufe() == 1
    g.s.unroute_all(behavior="ignoreErrors")
    g.ende()


def test_closing_the_window_stops_the_loading(browser: Any, adresse: str) -> None:
    """Vercel merkt den Abbruch nicht. Also darf danach kein weiteres Stueck bestellt werden."""
    link = _link(("Ton.wav", _ton(3 * LANG)))
    g = Seite(browser, "about:blank", 390, 844)
    g.kontext.add_init_script(
        "Object.defineProperty(navigator, 'vendor', { get: () => 'Apple Computer, Inc.' })")
    g.s.goto(adresse + link)
    bereiche: list[str] = []
    g.s.on("request", lambda r: bereiche.append(r.headers.get("range", ""))
           if "/ansehen/" in r.url else None)
    with g.s.expect_response("**/ansehen/**"):
        g.s.get_by_role("button", name="Anhören").click()
    g.s.keyboard.press("Escape")
    g.s.wait_for_timeout(500)
    assert len(bereiche) < 5, "fuenf Stuecke waeren die ganze Datei"
    vorher = len(bereiche)
    g.s.wait_for_timeout(500)
    assert len(bereiche) == vorher
    g.ende()


def test_a_recording_can_be_opened_again_and_again(gast: Any) -> None:
    """Jedes Mal laedt sie neu. Ist die Menge der Adresse weg, holt die Seite eine neue."""
    link = _link(("Ton.wav", _ton()), mal=5)
    g = gast(link)

    def oeffnen(zahl: int) -> None:
        assert _ansehen(g, "Ton.wav", "audio").evaluate(SPRINGEN, 0.1)[:3] == [True, None, True]
        assert _abrufe() == zahl
        g.s.keyboard.press("Escape")
        g.s.locator("#blatt").wait_for(state="hidden")
    oeffnen(1)
    oeffnen(1)
    _aufbrauchen()
    oeffnen(2)
    oeffnen(2)
    for _ in range(3):  # Inzwischen holen andere den Rest.
        Geraet().json("POST", "/api/geteilt/holen", {"marke": link[3:], "nr": 0})
    _aufbrauchen()
    g.s.locator(".datei button.haupt").click()
    g.s.locator("#fehler", has_text="Dieser Link ist aufgebraucht").wait_for()
    assert g.s.locator("#blatt").is_hidden()


def test_nothing_plays_out_of_nowhere(geraete: tuple[Seite, Seite]) -> None:
    """Noch waehrend die Datei laedt, benennt man sie um. Das Fenster baut sich dabei neu auf."""
    s = geraete[1].s
    geraete[1].hoch(("Ton.wav", "audio/wav", _ton(250)))
    geraete[1].fertig("Ton.wav")
    s.evaluate("""() => { window.gespielt = 0;
      HTMLMediaElement.prototype.play = async () => { window.gespielt++; }; }""")
    netz = s.context.new_cdp_session(s)
    netz.send("Network.enable")
    netz.send("Network.emulateNetworkConditions", {"offline": False, "latency": 5,
                                                   "downloadThroughput": 3e6,
                                                   "uploadThroughput": 3e6})
    geraete[1].datei("Ton.wav").locator(".haupt").click()
    with s.expect_response(lambda r: "/api/datei/" in r.url) as antwort:
        s.locator("#blatt").get_by_role("button", name="Abspielen").click()
    s.locator("#blatt").get_by_role("button", name="Umbenennen").click()
    s.locator("#frage input").fill("Lied")
    s.locator("#frage [type=submit]").click()
    s.locator("#blatt h2", has_text="Lied.wav").first.wait_for()
    antwort.value.finished()
    s.wait_for_timeout(200)
    assert s.evaluate("window.gespielt") == 0
    s.locator("#blatt").get_by_role("button", name="Abspielen").wait_for()


def test_the_own_video_loads_only_when_played(geraete: tuple[Seite, Seite]) -> None:
    handy = geraete[1]
    s = handy.s
    handy.hoch(("Ton.wav", "audio/wav", _ton(20)), ("kaputt.mp4", "video/mp4",
                                                   b"\x00\x00\x00\x18ftypisom" + b"x" * 5000))
    handy.fertig("Ton.wav")
    handy.fertig("kaputt.mp4")
    geladen: list[Any] = []
    s.on("request", lambda r: geladen.append(r) if "/api/datei/" in r.url else None)
    handy.datei("Ton.wav").locator(".haupt").click()
    start = s.locator("#blatt").get_by_role("button", name="Abspielen")
    start.wait_for()
    s.wait_for_timeout(200)
    assert geladen == [], "nur nachsehen kostet nichts"
    start.click()
    ton = s.locator("#blatt audio")
    ton.wait_for()
    assert ton.evaluate(f"""async (v) => {{ v.muted = true; await v.play();
      while (v.currentTime < 0.1) await {WARTEN}; return true; }}""")
    assert [r.headers["range"] for r in geladen] == ["bytes=0-320043"], "klein: in einem Stueck"
    handy.passt()
    s.keyboard.press("Escape")
    handy.datei("kaputt.mp4").locator(".haupt").click()
    s.locator("#blatt").get_by_role("button", name="Abspielen").click()
    s.locator("#blatt", has_text="Dein Browser kann diese Datei nicht abspielen").wait_for()


def test_the_link_password_runs_out_while_watching(gast: Any,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    g = gast(_link(("a.txt", b"hallo"), ("b.txt", b"hallo"), passwort="Sesam 77"))
    g.s.locator("#passwort").fill("Sesam 77")
    g.s.get_by_role("button", name="Öffnen").click()
    assert _ansehen(g, "a.txt", "pre").text_content() == "hallo"
    g.s.keyboard.press("Escape")
    jetzt = time.time()
    monkeypatch.setattr("drive.krypto.time.time", lambda: jetzt + 3700)
    g.s.locator(".datei", has_text="b.txt").locator("button.haupt").click()
    g.s.locator("#titel", has_text="Mit Passwort geschützt").wait_for()
    assert g.s.locator("#passwort").is_visible() and g.s.locator("#blatt").is_hidden()
    g.s.get_by_role("button", name="Öffnen").click()
    assert _ansehen(g, "b.txt", "pre").text_content() == "hallo"


def test_a_second_link_in_the_same_tab(gast: Any) -> None:
    """Die Dateien haben dort dieselben Nummern. Nichts vom ersten Link darf stehen bleiben."""
    erster = _link(("a.txt", b"vom ersten Link"), passwort="Sesam 77")
    zweiter = _link(("b.txt", b"vom zweiten Link"), name="Kim")
    g = gast(erster)
    g.s.locator("#passwort").fill("Sesam 77")
    g.s.get_by_role("button", name="Öffnen").click()
    g.s.get_by_role("button", name="Ansehen").click()
    g.s.locator("#blatt pre", has_text="vom ersten Link").wait_for()
    g.s.evaluate("(ende) => { location.hash = ende; }", zweiter.partition("#")[2])
    g.s.locator(".datei", has_text="b.txt").wait_for()
    assert g.s.locator("#blatt").is_hidden()
    g.s.get_by_role("button", name="Ansehen").click()
    g.s.locator("#blatt pre", has_text="vom zweiten Link").wait_for()


def test_signing_in_behind_a_link_is_a_choice(gast: Any, adresse: str) -> None:
    link = _link(("Foto.png", _bild()), mal=5)
    g = gast(link)
    s = g.s
    s.locator("#titel", has_text="Eine Datei für dich").wait_for()
    assert "brauchst du kein Konto" in (s.locator("#ohne-konto").text_content() or "")
    assert s.locator("#tor").is_hidden() and s.locator("#mein").is_hidden()
    s.get_by_role("button", name="Anmelden").click()
    s.get_by_role("button", name="Ohne Konto weiter").click()
    s.locator("#tor").wait_for(state="hidden")
    _ansehen(g, "Foto.png", "img")
    s.keyboard.press("Escape")

    s.get_by_role("button", name="Konto anlegen").click()
    fenster = s.locator("#tor")
    fenster.locator("[name=name]").fill("Jo")
    fenster.locator("[name=passwort]").fill(PASSWORT)
    fenster.locator("#tor-knopf").click()
    fenster.locator("#tor-fehler", has_text="gibt es schon").wait_for()
    g.passt()
    fenster.locator("[name=name]").fill("Kim")
    fenster.locator("#tor-knopf").click()
    fenster.wait_for(state="hidden")
    assert s.locator(".datei", has_text="Foto.png").is_visible(), "die Dateien bleiben stehen"
    assert s.locator("#ohne-konto").is_hidden() and s.locator("#anmelden").is_hidden()
    s.get_by_role("link", name="Mein Drive").click()
    s.locator("#app").wait_for()
    s.locator("#leer").wait_for()  # Kims eigenes, leeres Drive
    s.goto("about:blank")
    s.goto(adresse + link)
    s.locator("#mein").wait_for()
    assert s.locator("#anmelden").is_hidden(), "beim naechsten Mal weiss die Seite es schon"


def test_a_copied_link_has_the_public_address(geraete: tuple[Seite, Seite],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "drive.example")
    tablet = geraete[0]
    tablet.hoch(("a.txt", "text/plain", b"abc"), ("b.bin", "", b"abc"))
    tablet.fertig("b.bin")
    tablet.fertig("a.txt")
    frage = tablet.s.locator("#frage")
    for name, text in (("b.bin", "kann die Datei herunterladen, auch ohne Konto."),
                       ("a.txt", "kann die Datei ansehen und herunterladen, auch ohne Konto.")):
        tablet.s.keyboard.press("Escape")
        tablet.s.keyboard.press("Escape")
        tablet.datei(name).locator(".haupt").click()
        tablet.s.locator("#blatt").get_by_role("button", name="Link teilen").click()
        assert text in (frage.text_content() or "")
    frage.get_by_role("button", name="Link machen").click()
    feld = frage.locator(".linkfeld input")
    feld.wait_for()
    assert feld.input_value().startswith("https://drive.example/t#")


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


def test_after_signing_out_nothing_of_the_last_person_stays(geraete: tuple[Seite, Seite]) -> None:
    """Zwei Menschen, ein Tablet: Die Liste der Uploads zeigte dem naechsten Konto noch die Namen
    der Dateien des vorigen, und im Suchfeld stand dessen Suche."""
    tablet, _ = geraete
    tablet.hoch(("geheimer-brief.txt", "text/plain", b"Hallo"))
    tablet.fertig("geheimer-brief.txt")
    tablet.s.locator("#suche").fill("geheim")
    tablet.s.locator("#zu-einstellungen").click()
    tablet.s.get_by_role("button", name="Abmelden", exact=True).click()
    tablet.anmelden(neu=True, name="Kim")
    assert "geheim" not in tablet.s.locator("body").inner_text()
    assert tablet.s.locator("#laeuft").is_hidden()
    assert tablet.s.locator("#suche").input_value() == ""


def test_a_lost_connection_during_the_check_never_cancels_the_upload(
        geraete: tuple[Seite, Seite]) -> None:
    """Der Server prueft vielleicht noch. Ein Abbruch naehme der fertigen Datei ihre Teile weg."""
    _, handy = geraete
    abbrueche: list[str] = []
    handy.s.on("request", lambda r: abbrueche.append(r.url) if "abbruch" in r.url else None)
    handy.s.route("**/api/hochladen/fertig", lambda r: r.abort())
    handy.hoch(("brief.txt", "text/plain", b"Hallo"))
    handy.s.locator("#laeuft li.schlecht", has_text="Keine Verbindung").wait_for()
    handy.s.wait_for_timeout(300)
    assert abbrueche == []
