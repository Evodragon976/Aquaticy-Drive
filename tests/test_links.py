"""Dateien per Link teilen: Wer den Link hat, kann genau diese Dateien ansehen und herunterladen --
und nicht mehr."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from drive import ablage, gemeinsam, haushalt, krypto, links
from drive.arten import ansehen_als
from tests.conftest import Geraet


@pytest.fixture
def gast(frisch: Geraet) -> Geraet:
    """Jemand ohne Konto, der einen Link bekommen hat."""
    return frisch


def _teilen(geraet: Geraet, *ids: str, **mehr: Any) -> str:
    antwort = geraet.json("POST", "/api/teilen",
                          {"tat": "neu", "ids": list(ids), "tage": 7, "mal": 5, **mehr})
    return str(antwort.get("marke") or antwort["fehler"])


def _oeffnen(gast: Geraet, marke: str, **mehr: Any) -> dict[str, Any]:
    return gast.json("POST", "/api/geteilt", {"marke": marke, **mehr})


def _holen(gast: Geraet, marke: str, nr: Any = 0, **mehr: Any) -> str:
    return str(gast.json("POST", "/api/geteilt/holen",
                         {"marke": marke, "nr": nr, **mehr}).get("weg", ""))


def _abruf(gast: Geraet, marke: str, nr: int = 0) -> tuple[str, str]:
    """Returns: die Wege zum Herunterladen und zum Ansehen."""
    antwort = gast.json("POST", "/api/geteilt/holen", {"marke": marke, "nr": nr})
    assert gast.status == 200
    return antwort["weg"], antwort["ansehen"]


def test_a_friend_without_an_account_gets_the_file(tablet: Geraet, gast: Geraet) -> None:
    inhalt = os.urandom(ablage.TEIL + 77)
    bild = "/9j/" + "A" * 400
    kennung = tablet.hoch("Urlaub Größe.bin", inhalt, bild=bild)["id"]
    tablet.hoch("geheim.txt", b"streng geheim")
    marke = _teilen(tablet, kennung)
    assert len(marke) == 40 and marke.replace("-", "").replace("_", "").isalnum()
    seite = _oeffnen(gast, marke)
    assert [(d["name"], d["groesse"]) for d in seite["dateien"]] == [
        ("Urlaub Größe.bin", len(inhalt))]
    assert "Jo" not in str(seite), "wem das Konto gehoert, geht den Gast nichts an"
    assert kennung not in str(seite)
    bildchen = gast.ruf("GET", "/api/geteilt/bild/" + seite["dateien"][0]["bild"])
    assert bildchen.startswith(b"\xff\xd8\xff")
    weg = _holen(gast, marke)
    assert gast.ruf("GET", weg) == inhalt
    assert gast.kopf["content-disposition"].startswith("attachment")
    assert gast.kopf["content-type"] == "application/octet-stream"
    assert "sandbox" in gast.kopf["content-security-policy"]
    assert gast.ruf("GET", weg, range="bytes=10-19") == inhalt[10:20], "fortsetzen geht"
    link = tablet.liste()["links"][0]
    assert (link["zahl"], link["hoechstens"], link["marke"]) == (1, 5, marke)
    gast.liste()
    assert gast.status == 401, "ein Link ist keine Anmeldung"


def test_several_files_in_one_link(tablet: Geraet, gast: Geraet) -> None:
    ids = [tablet.hoch(f"{n}.txt", str(n).encode())["id"] for n in range(3)]
    marke = _teilen(tablet, *ids, mal=1)
    assert [d["nr"] for d in _oeffnen(gast, marke)["dateien"]] == [0, 1, 2]
    assert [gast.ruf("GET", _holen(gast, marke, n)) for n in range(3)] == [b"0", b"1", b"2"]
    assert not _holen(gast, marke) and gast.status == 410, "einmal je Datei"


@pytest.mark.parametrize("nr", [1, -1, "0", None, True, 0.0, [0]])
def test_only_the_shared_files_can_be_fetched(tablet: Geraet, gast: Geraet, nr: Any) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"])
    assert not _holen(gast, marke, nr) and gast.status == 404


def test_one_download_is_not_good_for_many(tablet: Geraet, gast: Geraet) -> None:
    """Die Adresse aus einem Link gilt eine halbe Stunde. Wer sie weitergibt, soll damit nicht
    beliebig viele versorgen -- ein abgebrochener Download laesst sich aber fortsetzen."""
    inhalt = b"x" * 30_000
    weg = _holen(gast, _teilen(tablet, tablet.hoch("a.bin", inhalt)["id"], mal=1))
    assert gast.ruf("GET", weg, range="bytes=0-9999") == inhalt[:10_000]
    assert gast.ruf("GET", weg, range="bytes=10000-") == inhalt[10_000:]
    assert gast.ruf("GET", weg) == gast.ruf("GET", weg) == inhalt
    gast.json("GET", weg)
    assert gast.status == 410


# -- Ansehen --------------------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40
MP4 = b"\x00\x00\x00\x18ftypisom" + b"x" * 40
HTML = b"<!doctype html><script>alert(1)</script>"


@pytest.mark.parametrize(("name", "inhalt", "wie", "typ"), [
    ("foto.png", PNG, "bild", "image/png"), ("film.mp4", MP4, "video", "video/mp4"),
    ("film.mov", MP4, "video", "video/mp4"), ("brief.pdf", b"%PDF-1.4 x", "pdf", "application/pdf"),
    ("lied.mp3", b"ID3" + b"x" * 40, "audio", "audio/mpeg")])
def test_a_browser_shows_pictures_films_music_and_pdf(
        tablet: Geraet, gast: Geraet, name: str, inhalt: bytes, wie: str, typ: str) -> None:
    marke = _teilen(tablet, tablet.hoch(name, inhalt)["id"])
    assert _oeffnen(gast, marke)["dateien"][0]["ansehen"] == wie
    laden, ansehen = _abruf(gast, marke)
    assert gast.ruf("GET", ansehen) == inhalt and gast.kopf["content-type"] == typ
    assert gast.kopf["content-disposition"].startswith("inline") and not gast.keks
    assert gast.kopf["x-content-type-options"] == "nosniff"
    assert ("sandbox" in gast.kopf.get("content-security-policy", "")) == (wie != "pdf")
    assert gast.ruf("GET", ansehen, range="bytes=2-5") == inhalt[2:6] and gast.status == 206
    # Herunterladen bleibt Herunterladen.
    assert gast.ruf("GET", laden) == inhalt
    assert gast.kopf["content-disposition"].startswith("attachment")
    assert gast.kopf["content-type"] == "application/octet-stream"


@pytest.mark.parametrize("name", ["notiz.txt", "LIES.MD", "tabelle.csv", "daten.json"])
def test_text_is_never_sent_as_a_page(tablet: Geraet, gast: Geraet, name: str) -> None:
    """Die Seite holt sich den Text und zeigt ihn Zeichen fuer Zeichen. Ruft jemand die Adresse
    selbst auf, laedt der Browser die Datei herunter -- auch wenn HTML darin steht."""
    marke = _teilen(tablet, tablet.hoch(name, HTML)["id"])
    assert _oeffnen(gast, marke)["dateien"][0]["ansehen"] == "text"
    assert gast.ruf("GET", _abruf(gast, marke)[1]) == HTML
    assert gast.kopf["content-type"] == "application/octet-stream"
    assert gast.kopf["content-disposition"].startswith("attachment")
    assert "sandbox" in gast.kopf["content-security-policy"]


@pytest.mark.parametrize(("name", "inhalt"), [
    ("seite.html", b"<p>hallo</p>"), ("seite.htm", b"<p>hallo</p>"),
    ("bild.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"), ("archiv.xyz", b"abc"),
    ("foto.heic", b"\x00\x00\x00\x18ftypheic" + b"x" * 40)])
def test_everything_else_can_only_be_downloaded(tablet: Geraet, gast: Geraet, name: str,
                                                inhalt: bytes) -> None:
    marke = _teilen(tablet, tablet.hoch(name, inhalt)["id"])
    assert _oeffnen(gast, marke)["dateien"][0]["ansehen"] == ""
    laden, ansehen = _abruf(gast, marke)
    assert not ansehen
    # Auch mit der Karte zum Herunterladen fuehrt kein Weg an die Anzeige.
    gast.json("GET", laden.replace("/datei/", "/ansehen/"))
    assert gast.status == 404
    assert gast.ruf("GET", laden + "?zeigen=1") == inhalt
    assert gast.kopf["content-disposition"].startswith("attachment")
    assert gast.kopf["content-type"] == "application/octet-stream"


def test_a_page_disguised_as_a_picture_cannot_even_be_shared(tablet: Geraet) -> None:
    kennung = tablet.hoch("foto.png", b"<p>hallo</p>")["id"]
    assert "lässt sich nicht teilen" in _teilen(tablet, kennung)
    tablet.ruf("GET", f"/api/datei/{kennung}?zeigen=1&trotzdem=1")
    assert tablet.kopf["content-type"] == "application/octet-stream"
    # Selbst wenn: Es zaehlt, was beim Hochladen im Inhalt stand, nicht der Name.
    assert ansehen_als("foto.png", "application/octet-stream") == ""
    assert ansehen_als("foto.png", "text/html") == ansehen_als("x.html", "text/html") == ""


def test_a_whole_class_can_tap_at_the_same_second(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Frueher bekamen alle dieselbe Adresse. Fuer den vierten war dann nichts mehr uebrig."""
    marke = _teilen(tablet, tablet.hoch("foto.png", PNG)["id"], mal=20)
    jetzt = time.time()
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt)
    klasse = [Geraet() for _ in range(9)]
    wege = [_abruf(kind, marke) for kind in klasse]
    for kind, (laden, ansehen) in zip(klasse, wege, strict=True):
        assert kind.ruf("GET", ansehen) == kind.ruf("GET", laden) == PNG


def _abspielen(gast: Geraet, weg: str, von: int) -> bytes:
    """Fragt wie Chrome und Firefox: alles ab hier -- und weiter, bis das Ende da ist."""
    daten = b""
    while True:
        daten += gast.ruf("GET", weg, range=f"bytes={von + len(daten)}-")
        assert gast.status == 206
        bis, _, groesse = gast.kopf["content-range"].rpartition("-")[2].partition("/")
        assert len(daten) == int(bis) + 1 - von
        if int(bis) + 1 == int(groesse):
            return daten


def test_a_player_gets_small_portions(tablet: Geraet, gast: Geraet) -> None:
    """Vercel sagt Drive nicht, dass der Browser abgebrochen hat. Ohne Grenze liefe nach jedem
    Sprung der ganze Rest ins Leere und zaehlte trotzdem."""
    film = MP4 + os.urandom(4 * ablage.TEIL)
    kennung = tablet.hoch("film.mp4", film)["id"]
    laden, ansehen = _abruf(gast, _teilen(tablet, kennung))
    for geraet, weg in ((gast, ansehen), (tablet, f"/api/datei/{kennung}?zeigen=1")):
        assert geraet.ruf("GET", weg, range="bytes=0-") == film[:2 * ablage.TEIL]
        assert geraet.kopf["content-range"] == f"bytes 0-{2 * ablage.TEIL - 1}/{len(film)}"
        von = ablage.TEIL + 5
        assert geraet.ruf("GET", weg, range=f"bytes={von}-") == film[von:3 * ablage.TEIL]
        # Mit einem Ende bekommt der Browser genau das. Safari spielt sonst nicht.
        assert geraet.ruf("GET", weg, range="bytes=0-1") == film[:2]
        assert geraet.ruf("GET", weg, range=f"bytes=7-{len(film) - 1}") == film[7:]
        assert geraet.ruf("GET", weg, range="bytes=-9") == film[-9:]
        # Mehrere Bereiche auf einmal gibt es nicht. Dann kommt alles, nicht nur der Anfang.
        for egal in ("", "bytes=0-1,5-"):
            assert geraet.ruf("GET", weg, range=egal) == film and geraet.status == 200
    # Ein abgebrochener Download geht am Stueck weiter.
    for geraet, weg in ((gast, laden), (tablet, f"/api/datei/{kennung}")):
        assert geraet.ruf("GET", weg, range="bytes=100-") == film[100:]


def test_viewing_and_downloading_count_once(tablet: Geraet, gast: Geraet) -> None:
    """Ein Video fragt nach vielen Stuecken. Der Download danach muss trotzdem ganz ankommen."""
    film = MP4 + os.urandom(2 * ablage.TEIL)
    marke = _teilen(tablet, tablet.hoch("film.mp4", film)["id"], mal=1)
    laden, ansehen = _abruf(gast, marke)
    for von in (0, len(film) - 10, 48, 0, 5_000_000, 100, 7_000_000):
        assert _abspielen(gast, ansehen, von) == film[von:]
    assert gast.ruf("GET", laden) == film
    assert tablet.liste()["links"][0]["zahl"] == 1
    gast.json("POST", "/api/geteilt/holen", {"marke": marke, "nr": 0})
    assert gast.status == 410, "die naechste Person kommt zu spaet"


def test_viewing_ends_too(tablet: Geraet, gast: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Auch die Adresse zum Ansehen soll niemand von Hand zu Hand geben."""
    marke = _teilen(tablet, tablet.hoch("foto.png", PNG)["id"])
    for mehr, mal in ((links.ANSEHEN_MEHR, 8), (3 * len(PNG), 5)):  # kleine und grosse Dateien
        monkeypatch.setattr(links, "ANSEHEN_MEHR", mehr)
        laden, ansehen = _abruf(gast, marke)
        for _ in range(mal):
            assert gast.ruf("GET", ansehen) == PNG and gast.status == 200
        gast.json("GET", ansehen)
        assert gast.status == 410
        assert gast.ruf("GET", laden) == PNG, "der Download hat seine eigene Menge"


@pytest.mark.parametrize("wozu", [0, 1])
def test_one_fetch_cannot_drain_the_month(tablet: Geraet, gast: Geraet, wozu: int,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """Wer immer nur nach einem Byte fragt, holt jedes Mal einen ganzen Teil aus dem Speicher. Mit
    700 Anfragen waren so fast 3 GB weg -- fuer einen Link, der nur ein Mal gelten sollte."""
    monkeypatch.setattr(ablage, "MAX_ZULETZT", 0)  # wie bei einem Film mit sehr vielen Teilen
    monkeypatch.setattr(links, "ANSEHEN_MEHR", 0)
    film = MP4 + b"x" * (3 * ablage.TEIL)
    marke = _teilen(tablet, tablet.hoch("film.mp4", film)["id"], mal=1)
    weg = _abruf(gast, marke)[wozu]
    zahl = 0
    while gast.status in (200, 206):
        von = zahl % 3 * ablage.TEIL
        gast.ruf("GET", weg, range=f"bytes={von}-{von}")
        zahl += 1
        assert zahl < 30, "das hoert nie auf"
    assert gast.status == 410
    assert zahl * ablage.TEIL <= 2 * 3 * len(film) + ablage.TEIL


def test_a_film_ends_quietly_when_nothing_is_left(tablet: Geraet, gast: Geraet,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Mitten in der Datei gibt es keine Meldung mehr. Die naechste Anfrage nennt den Grund."""
    monkeypatch.setattr(links, "_hoechstmenge", lambda *_: 7 * ablage.TEIL)
    film = MP4 + b"x" * (5 * ablage.TEIL)
    ansehen = _abruf(gast, _teilen(tablet, tablet.hoch("film.mp4", film)["id"]))[1]
    stueck = gast.ruf("GET", ansehen, range=f"bytes=0-{len(film) - 1}")
    assert gast.status == 206 and int(gast.kopf["content-length"]) == len(film)
    assert ablage.TEIL <= len(stueck) < len(film) and film.startswith(stueck)
    antwort = gast.json("GET", ansehen, range=f"bytes={len(stueck)}-")
    assert gast.status == 410 and "aufgebraucht" in antwort["fehler"]


def test_a_cancelled_download_can_start_again(tablet: Geraet, gast: Geraet) -> None:
    """Was nicht mehr geflossen ist, bekommt die Karte zurueck."""
    film = MP4 + b"x" * (9 * ablage.TEIL)
    kennung = tablet.hoch("film.mp4", film)["id"]
    weg = _abruf(gast, _teilen(tablet, kennung, mal=1))[0]
    karte = weg.rpartition("/")[2]
    datei = ablage.datei_holen(tablet.wer, kennung)
    for _ in range(4):  # viermal der ganze Film waere zu viel
        stuecke = ablage.liefern(tablet.wer, kennung, datei, 0, len(film) - 1, karte=lambda m: (
            links.geholt("linkdatei", karte, m, len(film))))
        next(stuecke)
        stuecke.close()  # type: ignore[attr-defined]
    assert gast.ruf("GET", weg) == film


def test_preview_pictures_are_limited_too(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("foto.png", PNG, bild="/9j/" + "A" * 400)["id"])
    weg = "/api/geteilt/bild/" + _oeffnen(gast, marke)["dateien"][0]["bild"]
    for _ in range(300):
        assert gast.ruf("GET", weg).startswith(b"\xff\xd8\xff")
    gast.ruf("GET", weg)
    assert gast.status == 429
    assert _abruf(gast, marke), "das bremst nur die Bilder"


def test_each_card_opens_only_its_own_door(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("foto.png", PNG, bild="/9j/" + "A" * 400)["id"])
    bild = "/api/geteilt/bild/" + _oeffnen(gast, marke)["dateien"][0]["bild"]
    laden, ansehen = _abruf(gast, marke)
    for weg in (bild, laden, ansehen):
        karte = weg.rpartition("/")[2]
        for was in ("bild", "datei", "ansehen"):
            gast.ruf("GET", f"/api/geteilt/{was}/{karte}")
            assert gast.status == (200 if f"/{was}/" in weg else 404), (weg[:22], was)


def test_cards_end_with_the_link(tablet: Geraet, gast: Geraet,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """Kurz vor Schluss geholt, gilt eine Adresse nicht laenger als der Link selbst."""
    marke = _teilen(tablet, tablet.hoch("foto.png", PNG)["id"], tage=1)
    jetzt = time.time()
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt + 86_300)
    wege = _abruf(gast, marke)
    assert all(gast.ruf("GET", weg) == PNG for weg in wege)
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt + 86_500)
    for weg in wege:
        gast.json("GET", weg)
        assert gast.status == 404


def test_a_long_film_can_be_watched_to_the_end(tablet: Geraet, gast: Geraet,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    marke = _teilen(tablet, tablet.hoch("film.mp4", MP4)["id"])
    laden, ansehen = _abruf(gast, marke)
    jetzt = time.time()
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt + 2.5 * 3600)
    assert gast.ruf("GET", ansehen, range="bytes=20-") == MP4[20:]
    gast.json("GET", laden)
    assert gast.status == 404, "die Adresse zum Herunterladen gilt kuerzer"


def test_two_people_at_home_can_look_at_all_photos(tablet: Geraet) -> None:
    """Beide haben dieselbe Adresse im Netz. Zwanzig Fotos ansehen und laden ist kein Angriff."""
    bild = "/9j/" + "A" * 400
    marke = _teilen(tablet, *(tablet.hoch(f"{n}.png", PNG, bild=bild)["id"] for n in range(20)))
    for gast in (Geraet(), Geraet()):
        for d in _oeffnen(gast, marke)["dateien"]:
            for weg in ("/api/geteilt/bild/" + d["bild"], *_abruf(gast, marke, d["nr"])):
                assert gast.ruf("GET", weg) and gast.status == 200


def test_links_lead_to_the_public_address(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vercel verlangt an allen anderen Adressen eine eigene Anmeldung. Ein Link dorthin waere fuer
    andere wertlos, egal ueber welche Adresse man Drive selbst geoeffnet hat."""
    def adressen() -> set[str]:
        return {tablet.liste()["adresse"], tablet.json("GET", "/api/status")["adresse"]}
    assert adressen() == {""}, "am eigenen Rechner: die Adresse aus dem Browser"
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "drive.example")
    assert adressen() == {""}
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert adressen() == {"https://drive.example"}
    for unsinn in ("", "boese.example/x#", "a b", "x@y"):
        monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", unsinn)
        assert adressen() == {""}
    # Eine Vorschau hat eigene Dateien. Ihre Links gehen nur dort auf.
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "drive.example")
    assert gemeinsam.adresse() == ""


def test_a_link_works_at_once_and_ends_at_once(
        tablet: Geraet, gast: Geraet, cdn: Callable[[], None]) -> None:
    """Auch wenn der Zwischenspeicher von Vercel noch den alten Stand hat."""
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    cdn()
    marke = _teilen(tablet, kennung)
    ablage._MERKER.clear()
    assert _oeffnen(gast, marke)["dateien"], "eben erst angelegt"
    cdn()
    tablet.json("POST", "/api/teilen", {"tat": "loeschen", "id": tablet.liste()["links"][0]["id"]})
    ablage._MERKER.clear()
    assert not _holen(gast, marke) and gast.status == 404, "geloescht: kein Download mehr"


def test_strangers_do_not_learn_about_the_limits_of_an_account(
        tablet: Geraet, gast: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    marke = _teilen(tablet, tablet.hoch("a.bin", b"x" * 6_000_000)["id"])
    weg = _holen(gast, marke)
    monkeypatch.setattr("drive.haushalt.grenzen", lambda reserve=False: [0, 0, 0])
    monkeypatch.setattr(ablage, "TOLERANZ", (0, 0, 0))
    for versuch in (lambda: gast.json("GET", weg), lambda: gast.json(
            "POST", "/api/geteilt/holen", {"marke": marke, "nr": 0})):
        haushalt.zaehlen(tablet.wer, 99, 99, 99_000_000)
        antwort = versuch()
        assert gast.status == 503 and "gerade nicht erreichbar" in antwort["fehler"]


def test_a_link_ends_after_its_days(tablet: Geraet, gast: Geraet,
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"], tage=1)
    jetzt = time.time()
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt + 86_000)
    assert _oeffnen(gast, marke)["dateien"]
    monkeypatch.setattr("drive.links.time.time", lambda: jetzt + 86_500)
    _oeffnen(gast, marke)
    assert gast.status == 404 and not _holen(gast, marke)
    assert not links.ansicht(tablet.wer, ablage.laden(tablet.wer)[0])


def test_a_deleted_link_stops_at_once(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"])
    weg = _holen(gast, marke)
    tablet.json("POST", "/api/teilen", {"tat": "loeschen", "id": tablet.liste()["links"][0]["id"]})
    assert tablet.status == 200 and tablet.liste()["links"] == []
    for versuch in (lambda: _oeffnen(gast, marke), lambda: _holen(gast, marke),
                    lambda: gast.ruf("GET", weg)):
        versuch()
        assert gast.status == 404
    assert tablet.liste()["dateien"], "die Datei selbst bleibt"


def test_deleting_the_file_or_the_account_ends_the_link(tablet: Geraet, gast: Geraet) -> None:
    from tests.conftest import PASSWORT

    erste, zweite = (tablet.hoch(n, b"abc")["id"] for n in ("a.txt", "b.txt"))
    beide, eine = _teilen(tablet, erste, zweite), _teilen(tablet, zweite)
    weg = _holen(gast, beide)
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [erste]})
    gast.ruf("GET", weg)
    assert gast.status == 404
    assert [d["name"] for d in _oeffnen(gast, beide)["dateien"]] == ["b.txt"]
    tablet.json("POST", "/api/konto/loeschen", {"passwort": PASSWORT})
    antwort = _oeffnen(gast, eine)
    assert gast.status == 404 and "Link" in antwort["fehler"]


def test_a_password_protects_the_link(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("geheimname.txt", b"abc")["id"], passwort="Sesam 77")
    zu = _oeffnen(gast, marke)
    assert zu == {"passwort": True}, "ohne Passwort verraet die Seite nicht einmal den Namen"
    assert not _holen(gast, marke) and gast.status == 403
    _oeffnen(gast, marke, passwort="falsch")
    assert gast.status == 403
    offen = _oeffnen(gast, marke, passwort="Sesam 77")
    assert offen["dateien"][0]["name"] == "geheimname.txt"
    assert gast.ruf("GET", _holen(gast, marke, ausweis=offen["ausweis"])) == b"abc"
    # Der Ausweis gilt nur fuer diesen einen Link.
    anderer = _teilen(tablet, tablet.hoch("b.txt", b"xyz")["id"], passwort="Sesam 77")
    assert _oeffnen(gast, anderer, ausweis=offen["ausweis"]) == {"passwort": True}
    assert tablet.liste()["links"][0]["passwort"] is True
    assert "schloss" not in str(tablet.liste())


def test_guessing_the_link_password_is_slowed_down(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"], passwort="Sesam 77")
    for _ in range(8):
        _oeffnen(gast, marke, passwort="falsch")
        assert gast.status == 403
    _oeffnen(gast, marke, passwort="Sesam 77")
    assert gast.status == 429


def test_guessed_and_damaged_links_are_refused(tablet: Geraet, gast: Geraet) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"])
    kennung = bytes.fromhex(tablet.wer)
    import base64

    ohne = base64.urlsafe_b64encode(kennung + b"x" * 24).decode()
    for schlecht in ("", "x", marke[:-1], marke[:-4] + "AAAA", "A" + marke[1:], marke + "AAAA",
                     ohne, "ä" * 40, None, 7, ["x"], {"a": 1}, "=" * 40):
        _oeffnen(gast, schlecht)  # type: ignore[arg-type]
        assert gast.status == 404, schlecht
    for weg in ("/api/geteilt/datei/" + krypto.marke("sitzung", {"k": tablet.wer}, 99),
                "/api/geteilt/datei/" + krypto.marke("linkbild", {
                    "k": tablet.wer, "l": "x", "d": "y"}, 99)):
        gast.ruf("GET", weg)
        assert gast.status == 404


def test_only_checked_files_can_be_shared(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    programm = tablet.hoch("werkzeug.bat", b"@echo off\r\necho hallo\r\n")["id"]
    assert "lässt sich nicht teilen" in _teilen(tablet, programm) and tablet.status == 409
    # Mit ClamAV reicht Ai-guard allein nicht: Ein offenes Ergebnis ist kein sauberes.
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    assert {d["name"]: d["teilbar"] for d in tablet.liste()["dateien"]} == {
        "werkzeug.bat": False, "a.txt": True}
    monkeypatch.setenv("CLAMAV_URL", "http://clamav.example")
    assert "lässt sich nicht teilen" in _teilen(tablet, kennung)


@pytest.mark.parametrize("falsch", [
    {"tage": 0}, {"tage": 365}, {"tage": "7"}, {"tage": True}, {"mal": 0}, {"mal": 1000},
    {"mal": None}, {"ids": []}, {"ids": "x"}, {"ids": [7]}, {"ids": ["x"] * 21},
    {"passwort": "kurz"}, {"passwort": "x" * 201}])
def test_wrong_settings_are_refused(tablet: Geraet, falsch: dict[str, Any]) -> None:
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    tablet.json("POST", "/api/teilen", {"tat": "neu", "ids": [kennung], "tage": 7, "mal": 5,
                                        **falsch})
    assert tablet.status == 400
    assert tablet.liste()["links"] == []


def test_not_endless_links(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(links, "MAX_LINKS", 2)
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    _teilen(tablet, kennung)
    _teilen(tablet, kennung)
    assert "alten" in _teilen(tablet, kennung) and tablet.status == 409


def test_the_file_behind_a_link_cannot_be_swapped_after_the_check(
        tablet: Geraet, gast: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Die Marke zum Hochladen gilt sechs Stunden. Ein zweites Mal hochgeladene Teile duerfen eine
    gepruefte Datei nicht heimlich ersetzen."""
    start = tablet.json("POST", "/api/hochladen/start", {"name": "a.txt", "groesse": 5})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"brav!", x_marke=start["marke"])
    kennung = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})["id"]
    marke = _teilen(tablet, kennung)
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"boese", x_marke=start["marke"])
    assert tablet.status == 409
    # Eine andere Instanz weiss nichts vom Abschluss und nimmt den Teil an -- trotzdem kommt er
    # nie heraus: Er passt nicht zur Pruefsumme.
    monkeypatch.setattr(ablage, "_ABGESCHLOSSEN", {})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"boese", x_marke=start["marke"])
    assert tablet.status == 200
    weg = _holen(gast, marke)
    from drive.speicher import SpeicherFehler

    with pytest.raises(SpeicherFehler):
        gast.ruf("GET", weg)


def test_the_link_page_never_leaks_the_link(gast: Geraet) -> None:
    seite = gast.ruf("GET", "/t").decode()
    assert gast.status == 200 and "noindex" in seite
    assert gast.kopf["referrer-policy"] == "no-referrer"


def test_the_index_holds_no_readable_link(tablet: Geraet, tmp_path: Path) -> None:
    marke = _teilen(tablet, tablet.hoch("a.txt", b"abc")["id"], passwort="Sesam 77")
    roh = b"".join(p.read_bytes() for p in (tmp_path / "speicher").rglob("*") if p.is_file())
    assert marke.encode() not in roh and b"Sesam" not in roh
