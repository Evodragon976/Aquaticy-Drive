"""Niemand kommt an die Dateien eines anderen Kontos -- auf keinem Weg."""

from __future__ import annotations

from typing import Any

import pytest

from drive.app import GESCHUETZT
from tests.conftest import PASSWORT, Geraet

BILD = "/9j/" + "A" * 400


@pytest.fixture
def opfer(tablet: Geraet) -> dict[str, Any]:
    """Jos Konto mit Datei, Ordner, Link und einem laufenden Upload."""
    ordner = tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "Privat", "in": ""})["id"]
    datei = tablet.hoch("geheim.txt", b"streng geheim", ordner=ordner, bild=BILD)["id"]
    link = tablet.json("POST", "/api/teilen", {"tat": "neu", "ids": [datei], "tage": 7, "mal": 5})
    assert tablet.status == 200
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    return {"datei": datei, "ordner": ordner, "marke": start["marke"],
            "link": tablet.liste()["links"][0]["id"], "linkmarke": link["marke"]}


ANGRIFFE: list[tuple[str, dict[str, Any]]] = [
    ("/api/dateien", {"tat": "umbenennen", "id": "{datei}", "name": "neu"}),
    ("/api/dateien", {"tat": "verschieben", "ids": ["{datei}"], "ordner": "{ordner}"}),
    ("/api/ordner", {"tat": "umbenennen", "id": "{ordner}", "name": "neu"}),
    ("/api/ordner", {"tat": "loeschen", "id": "{ordner}"}),
    ("/api/ordner", {"tat": "neu", "name": "drin", "in": "{ordner}"}),
    ("/api/lesen", {"id": "{datei}", "modell": "max"}),
    ("/api/lesen", {"id": "{datei}", "was": "text"}),
    ("/api/pruefen", {"id": "{datei}"}),
    ("/api/teilen", {"tat": "neu", "ids": ["{datei}"], "tage": 7, "mal": 5}),
    ("/api/teilen", {"tat": "loeschen", "id": "{link}"}),
    ("/api/hochladen/start", {"name": "a.txt", "groesse": 3, "ordner": "{ordner}"}),
    ("/api/hochladen/fertig", {"marke": "{marke}"}),
    ("/api/hochladen/abbruch", {"marke": "{marke}"}),
    ("/api/konto/loeschen", {"passwort": PASSWORT + "!"}),
]


def _einsetzen(wert: Any, opfer: dict[str, Any]) -> Any:
    if isinstance(wert, str):
        return opfer[wert[1:-1]] if wert.startswith("{") else wert
    if isinstance(wert, list):
        return [_einsetzen(w, opfer) for w in wert]
    return {k: _einsetzen(w, opfer) for k, w in wert.items()} if isinstance(wert, dict) else wert


@pytest.mark.parametrize(("pfad", "daten"), ANGRIFFE)
def test_foreign_ids_lead_nowhere(tablet: Geraet, fremd: Geraet, opfer: dict[str, Any],
                                  pfad: str, daten: dict[str, Any]) -> None:
    vorher = tablet.liste()
    fremd.json("POST", pfad, _einsetzen(daten, opfer))
    assert fremd.status in (403, 404), (pfad, fremd.status)
    assert tablet.liste() == vorher
    assert tablet.ruf("GET", f"/api/datei/{opfer['datei']}") == b"streng geheim"


def test_foreign_files_cannot_be_deleted_starred_or_fetched(
        tablet: Geraet, fremd: Geraet, opfer: dict[str, Any]) -> None:
    for tat in ("loeschen", "favorit"):
        fremd.json("POST", "/api/dateien", {"tat": tat, "ids": [opfer["datei"]], "an": True})
    assert [d["fav"] for d in tablet.liste()["dateien"]] == [False]
    for weg in ("datei", "vorschau"):
        antwort = fremd.ruf("GET", f"/api/{weg}/{opfer['datei']}")
        assert fremd.status == 404 and b"geheim" not in antwort
    assert tablet.ruf("GET", f"/api/vorschau/{opfer['datei']}")


def test_every_protected_route_was_thought_of() -> None:
    """Kommt ein neuer Weg dazu, gehoert er oben in die Liste (oder hierher, mit Grund)."""
    ohne_kennung = {
        "/api/liste", "/api/abmelden", "/api/passwort", "/api/frist"}  # nur das eigene Konto
    assert {p for _, p in GESCHUETZT} == {p for p, _ in ANGRIFFE} | ohne_kennung


def test_another_account_cannot_finish_my_upload(tablet: Geraet, fremd: Geraet) -> None:
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
    antwort = fremd.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    assert fremd.status == 403 and "anderen Konto" in antwort["fehler"]
    assert not fremd.liste()["dateien"]
    tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    assert [d["name"] for d in tablet.liste()["dateien"]] == ["x.txt"]
