"""Platz und Schreibvorgaenge: Kein Konto draengt ein anderes hinaus, und Drive bleibt immer unter
den Grenzen, ab denen Vercel den Speicher fuer alle sperrt."""

from __future__ import annotations

import time
from collections import Counter
from typing import Any

import pytest

from drive import ablage, haushalt
from tests.conftest import Geraet

MB = 1_000_000


def _namen(geraet: Geraet) -> set[str]:
    return {d["name"] for d in geraet.liste()["dateien"]}


def _cron(geraet: Geraet) -> dict[str, Any]:
    return geraet.json("GET", "/api/aufraeumen", authorization="Bearer " + "c" * 32)


def test_a_full_account_never_costs_others_their_files(
        tablet: Geraet, fremd: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ablage, "grenze", lambda: 1000)
    tablet.hoch("alt.txt", b"a" * 300)
    for n in range(6):
        fremd.hoch(f"{n}.txt", b"b" * 300)
    assert _namen(tablet) == {"alt.txt"}
    assert len(_namen(fremd)) == 2, "nur die eigenen aeltesten fallen weg"


def test_the_shared_storage_is_never_overbooked(
        tablet: Geraet, fremd: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(haushalt, "gesamt", lambda: 100 * MB)  # 93 davon werden vergeben
    monkeypatch.setattr(haushalt, "je_konto", lambda: 100 * MB)
    tablet.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 60 * MB})
    assert tablet.status == 200
    antwort = fremd.json("POST", "/api/hochladen/start", {"name": "b.bin", "groesse": 40 * MB})
    assert fremd.status == 507 and "gemeinsame Speicher" in antwort["fehler"]
    fremd.json("POST", "/api/hochladen/start", {"name": "c.bin", "groesse": 30 * MB})
    assert fremd.status == 200
    konten = haushalt.laden()[0]["konten"].values()
    assert sum(k["platz"] for k in konten) <= 93 * MB


def test_running_uploads_count_too(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Halb hochgeladene Dateien liegen schon im Speicher."""
    monkeypatch.setattr(haushalt, "gesamt", lambda: 150 * MB)
    for _ in range(2):
        tablet.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 60 * MB})
        assert tablet.status == 200
    tablet.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 60 * MB})
    assert tablet.status == 507


def test_too_many_running_uploads_wait(tablet: Geraet) -> None:
    for _ in range(3):
        tablet.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 100 * MB})
        assert tablet.status == 200
    tablet.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 1})
    assert tablet.status == 429


def test_at_night_unused_space_is_given_back(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    kennung = tablet.hoch("a.bin", b"a" * 9 * MB)["id"]
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    platz = lambda: haushalt.laden()[0]["konten"][tablet.wer]["platz"]  # noqa: E731
    assert _cron(tablet)["reste"] == 0 and platz() == 10 * MB, "heute gilt die Zusage noch"
    jetzt = time.time() + 86_400
    monkeypatch.setattr("drive.ablage.time.time", lambda: jetzt)
    _cron(tablet)
    assert platz() == 0
    assert tablet.hoch("b.txt", b"abc")["id"], "und danach geht es einfach weiter"


def test_the_monthly_writes_have_a_hard_limit(
        tablet: Geraet, fremd: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIVE_SCHREIBEN_MONAT", "300")
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    zahl = 0
    while zahl < 400:
        tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [kennung], "an": zahl % 2})
        if tablet.status != 200:
            break
        zahl += 1
    assert tablet.status == 507 and 120 < zahl < 220
    # Wer wenig gebraucht hat, kann weiter hochladen. Loeschen und Herunterladen geht immer.
    assert fremd.hoch("b.txt", b"xyz")["id"]
    assert tablet.ruf("GET", f"/api/datei/{kennung}") == b"abc"
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    assert tablet.status == 200 and not _namen(tablet)
    assert sum(k["schreiben"] for k in haushalt.laden()[0]["konten"].values()) <= 300
    # Am Ersten beginnt der Monat neu.
    jetzt = time.time() + 32 * 86_400
    monkeypatch.setattr("drive.ablage.time.time", lambda: jetzt)
    assert tablet.hoch("neu.txt", b"abc")["id"]


def test_what_everyday_steps_cost(tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Vercel gibt im Monat 2.000 Schreib- und 10.000 Lesezugriffe frei. Hier steht, was die
    haeufigsten Schritte kosten. Wird etwas teurer, faellt es hier auf."""
    tablet.hoch("erstes.txt", b"abc")  # legt die Zusage beim Haushalt an
    bild = "/9j/" + "A" * 400

    def kosten(tun: Any) -> tuple[int, int]:
        zugriffe.clear()
        tun()
        return zugriffe["schreiben"], zugriffe["lesen"]
    foto = kosten(lambda: tablet.hoch("foto.jpg", b"\xff\xd8\xff" + b"x" * 5000, bild=bild))
    assert foto == (3, 2)  # Teil, Vorschau und Verzeichnis schreiben; Verzeichnis und Teil lesen
    gross = kosten(lambda: tablet.hoch("film.bin", b"x" * (5 * ablage.TEIL)))
    # Fuenf Teile und das Verzeichnis. Dazu einmal der Haushalt: Er sichert den Platz zu.
    assert gross == (7, 8)
    kennung = next(d["id"] for d in tablet.liste()["dateien"] if d["name"] == "foto.jpg")
    assert kosten(tablet.liste) == (0, 1)
    bilder = kosten(lambda: [tablet.ruf("GET", f"/api/vorschau/{kennung}") for _ in range(20)])
    assert bilder == (0, 20), "je Bild nur das Bild selbst, nicht jedes Mal das Verzeichnis"
    assert kosten(lambda: tablet.json("POST", "/api/dateien", {
        "tat": "favorit", "ids": [kennung], "an": True})) == (1, 0)
    link = tablet.json("POST", "/api/teilen", {"tat": "neu", "ids": [kennung], "tage": 7, "mal": 5})
    gast = Geraet()
    assert kosten(lambda: gast.json("POST", "/api/geteilt", {"marke": link["marke"]})) == (0, 0)
    weg = {}
    assert kosten(lambda: weg.update(gast.json(
        "POST", "/api/geteilt/holen", {"marke": link["marke"], "nr": 0}))) == (1, 0)
    assert kosten(lambda: gast.ruf("GET", weg["weg"])) == (0, 1)


@pytest.mark.parametrize(("wert", "zahl"), [("", 250), ("500", 500), ("quatsch", 250), ("5", 20),
                                            ("9999", 1000)])
def test_the_limits_can_be_changed(monkeypatch: pytest.MonkeyPatch, wert: str, zahl: int) -> None:
    monkeypatch.setenv("DRIVE_KONTO_MB", wert)
    assert haushalt.je_konto() == zahl * MB
