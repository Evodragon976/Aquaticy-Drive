"""Die festen Dateien der App: alles da, streng abgesichert, ohne fremde Adressen."""

from __future__ import annotations

import json
import re

import pytest

from drive import __version__
from drive.app import GESCHUETZT, OFFEN, SEITEN, WEB
from tests.conftest import Geraet


def test_every_page_file_is_served(frisch: Geraet) -> None:
    for pfad in SEITEN:
        antwort = frisch.ruf("GET", pfad)
        assert frisch.status == 200 and antwort, pfad
        assert "script-src 'self'" in frisch.kopf["content-security-policy"]
        assert frisch.kopf["x-content-type-options"] == "nosniff"
        frisch.ruf("GET", pfad, if_none_match=frisch.kopf["etag"])
        assert frisch.status == 304


def test_the_page_needs_no_inline_code(frisch: Geraet) -> None:
    seite = frisch.ruf("GET", "/").decode()
    assert __version__ in seite and "__VERSION__" not in seite
    assert not re.search(r"<script(?![^>]*src=)|\sstyle=|\son\w+=|<style", seite)
    geteilt = frisch.ruf("GET", "/t").decode()
    assert not re.search(r"<script(?![^>]*src=)|\sstyle=|\son\w+=|<style", geteilt)
    for datei in ("index.html", "teilen.html", "app.js", "teilen.js", "gemeinsam.js", "farbe.js",
                  "app.css", "sw.js", "manifest.webmanifest"):
        text = (WEB / datei).read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert not re.search(r"https?://", text), datei
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", text)


@pytest.mark.parametrize(("html", "js"), [("index.html", "app.js"), ("teilen.html", "teilen.js")])
def test_links_icons_and_ids_exist(html: str, js: str) -> None:
    seite = (WEB / html).read_text(encoding="utf-8")
    code = "".join((WEB / d).read_text(encoding="utf-8") for d in (js, "gemeinsam.js"))
    for ziel in re.findall(r'(?:href|src)="(/[^"]*)"', seite):
        assert ziel in SEITEN, ziel
    for ziel in re.findall(r'from "(/[^"]*)"', code):
        assert ziel in SEITEN, ziel
    symbole = set(re.findall(r'<symbol id="i-(\w+)"', seite))
    genutzt = set(re.findall(r'href="#i-(\w+)"', seite))
    for erstes in re.findall(r"\b(?:bild|rund|knopf)\(([^,)]*)", code):
        genutzt |= set(re.findall(r'"(\w+)"', erstes))
    assert genutzt <= symbole, genutzt - symbole
    kennungen = set(re.findall(r'\bid="([\w-]+)"', seite)) | {"frist-ok"}
    gesucht = set(re.findall(r'\$\("([\w-]+)"\)', code))
    assert gesucht <= kennungen, gesucht - kennungen


def test_the_app_can_be_installed(frisch: Geraet) -> None:
    plan = json.loads(frisch.ruf("GET", "/manifest.webmanifest"))
    assert plan["display"] == "standalone" and plan["short_name"] == "Drive"
    assert all(s["src"] in SEITEN for s in plan["icons"])


def test_the_offline_copy_never_holds_files() -> None:
    code = (WEB / "sw.js").read_text(encoding="utf-8")
    huelle = re.search(r"HUELLE = (\[.*?\])", code, re.S)
    assert huelle and all(p in SEITEN for p in json.loads(huelle[1]))
    assert "/api" not in huelle[1]


def test_what_works_without_an_account_is_written_down() -> None:
    """Jeder Weg hier ist fuer die ganze Welt offen. Kommt einer dazu, soll es auffallen."""
    assert set(OFFEN) == {
        ("GET", "/api/status"), ("POST", "/api/registrieren"), ("POST", "/api/anmelden"),
        ("GET", "/api/aufraeumen"),  # eigenes Geheimnis
        ("PUT", "/api/hochladen/teil"),  # unterschriebene Marke
        ("POST", "/api/geteilt"), ("POST", "/api/geteilt/holen")}  # Marke des Links
    assert not set(OFFEN) & set(GESCHUETZT)


def test_unknown_paths_and_methods(frisch: Geraet) -> None:
    for pfad in ("/../drive/app.py", "/web/app.js", "/.env", "/drive/app.py", "/pruefstoff",
                 "/bereit"):
        frisch.ruf("GET", pfad)
        assert frisch.status == 404, pfad
    frisch.ruf("POST", "/")
    assert frisch.status == 405
