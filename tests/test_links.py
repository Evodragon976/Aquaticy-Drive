"""Dateien per Link teilen: Wer den Link hat, bekommt genau diese Dateien -- und nicht mehr."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from drive import ablage, haushalt, krypto, links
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
