"""Platz und Verbrauch: Kein Konto draengt ein anderes hinaus, und Drive bleibt immer unter den
Grenzen, ab denen Vercel den Speicher (oder gleich alle Projekte) fuer 30 Tage sperrt."""

from __future__ import annotations

import time
from collections import Counter, OrderedDict
from collections.abc import Callable
from typing import Any

import pytest

from drive import ablage, haushalt, links, speicher
from drive.gemeinsam import Bremse
from tests.conftest import PASSWORT, Geraet

MB = 1_000_000
TAG = 86_400


def _namen(geraet: Geraet) -> set[str]:
    return {d["name"] for d in geraet.liste()["dateien"]}


def _cron(geraet: Geraet) -> dict[str, Any]:
    return geraet.json("GET", "/api/aufraeumen", authorization="Bearer " + "c" * 32)


def _spaeter(monkeypatch: pytest.MonkeyPatch, tage: float) -> None:
    jetzt = time.time() + tage * TAG
    monkeypatch.setattr("drive.ablage.time.time", lambda: jetzt)


# -- Platz ----------------------------------------------------------------------------------------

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


@pytest.fixture
def eng(fremd: Geraet, monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Alle Konten teilen sich 93 MB, 60 davon hat Kim. Returns: stellt die Uhr (Minuten ab
    Mittag) -- sonst waeren alle Dateien gleich alt."""
    monkeypatch.setattr(haushalt, "gesamt", lambda: 100 * MB)
    mittag = (time.time() // TAG + 0.5) * TAG

    def uhr(minute: float) -> None:
        monkeypatch.setattr("drive.ablage.time.time", lambda: mittag + 60 * minute)
    uhr(0)
    fremd.json("POST", "/api/hochladen/start", {"name": "kim.bin", "groesse": 60 * MB})
    assert fremd.status == 200
    return uhr


def _fuellen(geraet: Geraet, uhr: Callable[[float], None], *dateien: tuple[str, int]) -> list[str]:
    ids = []
    for minute, (name, mb) in enumerate(dateien):
        uhr(minute)
        ids.append(geraet.hoch(name, b"x" * mb * MB)["id"])
        assert geraet.status == 200
        if name.startswith("stern"):
            geraet.json("POST", "/api/dateien", {"tat": "favorit", "ids": ids[-1:], "an": True})
    uhr(len(dateien))
    return ids


def test_a_full_shared_storage_costs_only_the_own_oldest_files(
        tablet: Geraet, fremd: Geraet, eng: Callable[[float], None]) -> None:
    """Jedes Konto darf 1000 MB belegen, aber mehr gibt es auch fuer alle zusammen nicht. Bei 80 %
    kaeme es dann nie an. Also machen vorher die eigenen aeltesten Dateien Platz."""
    ids = _fuellen(tablet, eng, ("stern.bin", 5), ("alt.bin", 10), ("mittel.bin", 10))
    start = tablet.json("POST", "/api/hochladen/start", {"name": "neu.bin", "groesse": 15 * MB})
    assert start["geloescht"] == ["alt.bin"], "nur so viele wie noetig"
    protokoll = tablet.liste()["protokoll"]
    assert [(p["name"], p["grund"]) for p in protokoll] == [("alt.bin", "eng")]
    assert not [p for p, _ in speicher.holen().auflisten("") if ids[1] in p], "wirklich geloescht"
    for n in range(start["teile"]):
        tablet.ruf("PUT", f"/api/hochladen/teil?n={n}", x_marke=start["marke"],
                   roh=b"x" * min(ablage.TEIL, 15 * MB - n * ablage.TEIL))
    ende = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    assert tablet.status == 200 and ende["geloescht"] == []
    assert _namen(tablet) == {"stern.bin", "mittel.bin", "neu.bin"}
    konten = haushalt.laden()[0]["konten"]
    assert konten[fremd.wer]["platz"] == 60 * MB
    assert sum(k["platz"] for k in konten.values()) <= 93 * MB
    assert tablet.liste()["speicher"]["frei"] == 33 * MB, "so viel haben die anderen uebrig"


@pytest.mark.parametrize("grund", ["favoriten", "laeuft", "verbrauch"])
def test_a_refused_upload_never_costs_a_file(
        tablet: Geraet, eng: Callable[[float], None], monkeypatch: pytest.MonkeyPatch,
        grund: str) -> None:
    """Erst muss feststehen, dass die neue Datei wirklich kommen darf. Dann weicht die alte."""
    _fuellen(tablet, eng, ("alt.bin", 8), ("stern.bin", 20 if grund == "favoriten" else 1))
    if grund == "laeuft":
        tablet.json("POST", "/api/hochladen/start", {"name": "x.bin", "groesse": 20 * MB})
        assert tablet.status == 200
    if grund == "verbrauch":
        monkeypatch.setattr(haushalt, "grenzen", lambda reserve=False: [
            9000, 9000, 9000 * MB if reserve else 90 * MB])
    zugesagt = lambda: haushalt.laden()[0]["konten"][tablet.wer]["platz"]  # noqa: E731
    vorher, platz = _namen(tablet), zugesagt()
    antwort = tablet.json("POST", "/api/hochladen/start", {"name": "neu.bin", "groesse": 27 * MB})
    assert tablet.status == 507
    assert ("30 Tage" if grund == "verbrauch" else "gemeinsame Speicher") in antwort["fehler"]
    assert _namen(tablet) == vorher and "alt.bin" in vorher
    assert not tablet.liste()["protokoll"]
    assert zugesagt() == platz, "abgelehnt heisst auch: Es bleibt Platz fuer andere"


def test_trying_again_costs_no_more_files(
        tablet: Geraet, eng: Callable[[float], None]) -> None:
    """Am Handy reisst das Netz ab, und man tippt noch einmal. Der gescheiterte Versuch belegt
    nichts -- er darf keine weiteren alten Dateien kosten."""
    _fuellen(tablet, eng, ("alt.bin", 10), ("mittel.bin", 10))
    neue = {"name": "neu.bin", "groesse": 15 * MB}
    assert tablet.json("POST", "/api/hochladen/start", neue)["geloescht"] == ["alt.bin"]
    assert tablet.json("POST", "/api/hochladen/start", neue)["geloescht"] == []
    for _ in range(3):  # Irgendwann heisst es warten. Aber es kostet nie noch eine Datei.
        tablet.json("POST", "/api/hochladen/start", neue)
        assert tablet.status == 507 and _namen(tablet) == {"mittel.bin"}


def test_two_different_files_at_once_need_more_room(
        tablet: Geraet, eng: Callable[[float], None]) -> None:
    _fuellen(tablet, eng, ("alt.bin", 10), ("mittel.bin", 10))
    for name, weg in (("eins.bin", "alt.bin"), ("zwei.bin", "mittel.bin")):
        start = tablet.json("POST", "/api/hochladen/start", {"name": name, "groesse": 15 * MB})
        assert start["geloescht"] == [weg]


def test_a_star_set_in_the_meantime_still_counts(
        tablet: Geraet, eng: Callable[[float], None], monkeypatch: pytest.MonkeyPatch) -> None:
    """Zwischen Pruefen und Loeschen markiert ein anderes Geraet die alte Datei."""
    ids = _fuellen(tablet, eng, ("alt.bin", 10), ("mittel.bin", 1))
    echt = ablage._platz_schaffen

    def dazwischen(wer: str, hoechstens: int) -> list[str]:
        ablage.favorit(wer, ids[:1], True)
        return echt(wer, hoechstens)
    monkeypatch.setattr(ablage, "_platz_schaffen", dazwischen)
    antwort = tablet.json("POST", "/api/hochladen/start", {"name": "neu.bin", "groesse": 30 * MB})
    assert tablet.status == 507 and "gemeinsame Speicher" in antwort["fehler"]
    assert _namen(tablet) == {"alt.bin", "mittel.bin"}, "ganz oder gar nicht"


def _beginnen(geraet: Geraet, name: str, mb: int) -> str:
    """Laedt alle Teile hoch, meldet die Datei aber noch nicht fertig."""
    start = geraet.json("POST", "/api/hochladen/start", {"name": name, "groesse": mb * MB})
    assert geraet.status == 200 and start["geloescht"] == []
    for n in range(start["teile"]):
        geraet.ruf("PUT", f"/api/hochladen/teil?n={n}", x_marke=start["marke"],
                   roh=b"x" * min(ablage.TEIL, mb * MB - n * ablage.TEIL))
    return str(start["marke"])


def test_two_uploads_over_two_servers_both_arrive(
        tablet: Geraet, eng: Callable[[float], None]) -> None:
    """Kein Server weiss, was ueber den anderen laeuft. Am Ende passt nicht alles hinein."""
    _fuellen(tablet, eng, ("alt.bin", 10), ("mittel.bin", 1))
    marken = []
    for name in ("eins.bin", "zwei.bin"):
        marken.append(_beginnen(tablet, name, 12))
        ablage._OFFEN.clear()
    enden = [tablet.json("POST", "/api/hochladen/fertig", {"marke": m}) for m in marken]
    assert [e["geloescht"] for e in enden] == [[], ["alt.bin"]]
    assert _namen(tablet) == {"mittel.bin", "eins.bin", "zwei.bin"}


def test_an_upload_over_night_still_finds_room(
        tablet: Geraet, fremd: Geraet, eng: Callable[[float], None]) -> None:
    """Nachts gibt der Haushalt zurueck, was noch niemand belegt hat. Dann nimmt es Kim."""
    _fuellen(tablet, eng, ("alt.bin", 10), ("mittel.bin", 1))
    eng(11.5 * 60)
    marke = _beginnen(tablet, "neu.bin", 20)
    eng(15.5 * 60)
    _cron(tablet)
    assert haushalt.laden()[0]["konten"][tablet.wer]["platz"] == 20 * MB
    ablage._OFFEN.clear()  # Nach einer Stunde gilt kein Upload mehr als laufend.
    fremd.json("POST", "/api/hochladen/start", {"name": "kim2.bin", "groesse": 70 * MB})
    assert fremd.status == 200
    ende = tablet.json("POST", "/api/hochladen/fertig", {"marke": marke})
    assert tablet.status == 200 and ende["geloescht"] == ["alt.bin"]
    assert _namen(tablet) == {"mittel.bin", "neu.bin"}
    assert sum(k["platz"] for k in haushalt.laden()[0]["konten"].values()) <= 93 * MB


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


def test_at_night_what_was_not_needed_is_given_back(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    kennung = tablet.hoch("a.bin", b"a" * 9 * MB)["id"]
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    konto = lambda: haushalt.laden()[0]["konten"][tablet.wer]  # noqa: E731
    zugesagt = next(iter(konto()["v"].values()))
    assert _cron(tablet)["reste"] == 0 and konto()["platz"] == 10 * MB, "heute gilt die Zusage noch"
    _spaeter(monkeypatch, 1)
    _cron(tablet)
    assert konto()["platz"] == 0
    assert next(iter(konto()["v"].values())) == zugesagt, "vielleicht geht es morgen weiter"
    _spaeter(monkeypatch, 4)
    _cron(tablet)
    wirklich = next(iter(konto()["v"].values()))
    assert 5 <= wirklich[0] < zugesagt[0] and 0 < wirklich[2] < zugesagt[2]
    assert tablet.hoch("b.txt", b"abc")["id"], "und danach geht es einfach weiter"


# -- Verbrauch ------------------------------------------------------------------------------------

@pytest.fixture
def knapp(monkeypatch: pytest.MonkeyPatch) -> tuple[int, int, int]:
    """Kleine Grenzen. Returns: was Vercel dann hoechstens hergibt, im selben Verhaeltnis wie in
    echt (etwa 10.000 statt 7.000 Lesezugriffe)."""
    klein = [240, 700, 160 * MB]
    monkeypatch.setattr(haushalt, "grenzen", lambda reserve=False: [
        n + n // 8 * reserve for n in klein])
    # Hier soll nur der Haushalt halten, nicht eine der Bremsen je Stunde.
    for name in ("_SCHREIBEN", "_LESEN", "_FREMD"):
        monkeypatch.setattr(ablage, name, Bremse(10**9, 3600))
    for name in ("_BESUCH", "_KARTEN", "_BILDER"):
        monkeypatch.setattr(links, name, Bremse(10**9, 3600))
    return 300, 1000, 200 * MB


GROSS = b"x" * (5 * MB)


def _abbrechen(g: Geraet) -> None:
    """Hochladen und kurz vor Schluss abbrechen: Die Datei steht nie im Verzeichnis."""
    start = g.json("POST", "/api/hochladen/start", {"name": "a.bin", "groesse": 3})
    if g.status == 200:
        g.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
        if g.status == 200:
            g.json("POST", "/api/hochladen/abbruch", {"marke": start["marke"]})


def _wiederholen(g: Geraet) -> None:
    """Denselben Teil immer wieder schicken."""
    if not hasattr(g, "marke"):
        g.marke = g.json("POST", "/api/hochladen/start",  # type: ignore[attr-defined]
                         {"name": "a.bin", "groesse": 3})["marke"]
    g.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=g.marke)  # type: ignore[attr-defined]


def _datei(g: Geraet, inhalt: bytes = GROSS, name: str = "gross.bin") -> str:
    if not hasattr(g, "datei"):
        g.datei = g.hoch(name, inhalt)["id"]  # type: ignore[attr-defined]
    return str(g.datei)  # type: ignore[attr-defined]


def _herunterladen(g: Geraet) -> None:
    g.ruf("GET", f"/api/datei/{_datei(g)}")


def _bereich(g: Geraet) -> None:
    """Ein Video, das immer wieder an dieselbe Stelle springt."""
    g.ruf("GET", f"/api/datei/{_datei(g)}", range="bytes=4100000-4900000")


def _karte(g: Geraet) -> None:
    """Ein Link fuer *einen* Download -- und die Adresse daraus geht von Hand zu Hand."""
    if not hasattr(g, "karte"):
        link = g.json("POST", "/api/teilen", {"tat": "neu", "ids": [_datei(g)], "tage": 1,
                                              "mal": 1})
        g.karte = Geraet().json("POST", "/api/geteilt/holen",  # type: ignore[attr-defined]
                                {"marke": link["marke"], "nr": 0})["weg"]
    gast = Geraet()
    gast.ruf("GET", g.karte)  # type: ignore[attr-defined]
    g.status = gast.status


def _link(g: Geraet) -> None:
    if not hasattr(g, "link"):
        g.link = g.json("POST", "/api/teilen", {  # type: ignore[attr-defined]
            "tat": "neu", "ids": [_datei(g)], "tage": 1, "mal": 100})["marke"]
    gast = Geraet()
    weg = gast.json("POST", "/api/geteilt/holen",
                    {"marke": g.link, "nr": 0})  # type: ignore[attr-defined]
    if gast.status == 200:
        gast.ruf("GET", weg["weg"])
    g.status = gast.status


def _ansehen(g: Geraet) -> None:
    """Ein Film hinter einem Link: erst der Anfang, dann das Ende, dann alles -- und ein Sprung."""
    if not hasattr(g, "film"):
        kennung = g.hoch("film.mp4", b"\x00\x00\x00\x18ftypisom" + GROSS)["id"]
        g.film = g.json("POST", "/api/teilen", {  # type: ignore[attr-defined]
            "tat": "neu", "ids": [kennung], "tage": 1, "mal": 100})["marke"]
    gast = Geraet()
    antwort = gast.json("POST", "/api/geteilt/holen",
                        {"marke": g.film, "nr": 0})  # type: ignore[attr-defined]
    for bereich in ("bytes=0-99", "bytes=4990000-", "bytes=100-", "bytes=4500000-"):
        if gast.status in (200, 206):
            gast.ruf("GET", antwort["ansehen"], range=bereich)
    g.status = 200 if gast.status == 206 else gast.status


def _umbenennen(g: Geraet) -> None:
    g.zahl = getattr(g, "zahl", 0) + 1  # type: ignore[attr-defined]
    g.json("POST", "/api/dateien", {"tat": "umbenennen", "id": _datei(g, b"abc", "a.txt"),
                                    "name": f"{g.zahl}.txt"})  # type: ignore[attr-defined]


def _hochladen(g: Geraet) -> None:
    g.hoch("a.bin", GROSS)


def _virus(g: Geraet) -> None:
    g.hoch("a.exe", b"MZ" + b"x" * (3 * MB))
    g.status = 200 if g.status == 422 else g.status


def _nachpruefen(g: Geraet) -> None:
    g.json("POST", "/api/pruefen", {"id": _datei(g)})


def _ueberall(g: Geraet) -> None:
    g.json("POST", "/api/abmelden", {"ueberall": True})
    g.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    if g.status == 401:
        g.json("POST", "/api/anmelden", {"name": "Kim", "passwort": PASSWORT})


VERSUCHE: list[Callable[[Geraet], None]] = [
    _abbrechen, _wiederholen, _herunterladen, _bereich, _karte, _link, _ansehen, _umbenennen,
    _hochladen, _virus, _nachpruefen, _ueberall]


@pytest.mark.parametrize("versuch", VERSUCHE)
def test_nobody_gets_beyond_what_vercel_gives(
        tablet: Geraet, fremd: Geraet, knapp: tuple[int, int, int], zugriffe: Counter[str],
        versuch: Callable[[Geraet], None]) -> None:
    """Zwei Konten tun immer wieder dasselbe. Es zaehlt nicht, was Drive glaubt, sondern was der
    Speicher und die Leitung wirklich gesehen haben."""
    abgelehnt = 0
    for geraet in (tablet, fremd):
        for _ in range(260):
            versuch(geraet)
            if geraet.status != 200:
                abgelehnt += 1
            if abgelehnt >= 20:
                break
        abgelehnt = 0
    hoechstens = dict(zip(("schreiben", "lesen", "daten"), knapp, strict=True))
    assert all(zugriffe[k] <= n for k, n in hoechstens.items()), (zugriffe, hoechstens)


def _bereiche(g: Geraet) -> None:
    """Je ein Byte aus jedem Teil -- der Speicher muss trotzdem ganze Teile hergeben."""
    ablage._ZULETZT.clear()
    for von in (0, ablage.TEIL):
        g.ruf("GET", f"/api/datei/{_datei(g)}", range=f"bytes={von}-{von}")


def _bild(g: Geraet) -> None:
    bild = g.hoch("foto.jpg", b"\xff\xd8\xff" + b"x" * 5000, bild="/9j/" + "A" * 90_000)
    for _ in range(3):
        g.ruf("GET", f"/api/vorschau/{bild['id']}")


def _lesen(g: Geraet) -> None:
    g.json("POST", "/api/lesen", {"id": _datei(g), "modell": "max"})


def _gleichzeitig(g: Geraet) -> None:
    """Zwei Server aendern etwas. Der zweite scheitert zuerst, denn sein Stand ist zu alt."""
    alt = OrderedDict(ablage._MERKER)
    for name in ("eins", "zwei"):
        ablage._MERKER.update(alt)
        g.json("POST", "/api/ordner", {"tat": "neu", "name": name, "in": ""})
        assert g.status == 200


def test_the_books_are_right(zugriffe: Counter[str]) -> None:
    """Kassenpruefung: Was Drive gebucht hat, muss zu dem passen, was der Speicher gesehen hat --
    von der ersten Anfrage bis zum geloeschten Konto."""
    jo, kim = Geraet().konto("Jo"), Geraet().konto("Kim")
    schritte = [v for v in VERSUCHE if v is not _ueberall]
    for geraet in (jo, kim):
        for schritt in [*schritte, _bereiche, _bild, _gleichzeitig, _lesen, _bereiche, _link,
                        _abbrechen]:
            schritt(geraet)
            geraet.liste()
    kim.json("POST", "/api/konto/loeschen", {"passwort": PASSWORT})
    assert kim.status == 200
    echt = [zugriffe["schreiben"], zugriffe["lesen"], zugriffe["daten"]]
    gebucht = [a + b for a, b in zip(ablage._holen(jo.wer)[0]["zaehler"]["v"],
                                     haushalt.offen(jo.wer), strict=True)]
    gebucht[1] -= 1  # das Nachsehen eben
    for menge in haushalt.laden()[0]["sonst"].values():
        gebucht = [a + b for a, b in zip(gebucht, menge, strict=True)]
    assert gebucht[0] == echt[0], "jeder Schreibzugriff, keiner doppelt"
    assert echt[1] <= gebucht[1] <= 1.4 * echt[1]
    # Nur die Seiten selbst (JSON) zaehlen nicht mit. Das sind ein paar Kilobyte.
    assert echt[2] - MB // 2 <= gebucht[2] <= 1.2 * echt[2]


def test_looking_costs_nothing_forever(tablet: Geraet, knapp: tuple[int, int, int],
                                       zugriffe: Counter[str]) -> None:
    """Immer wieder neu laden: Irgendwann kommt die Liste nur noch aus dem Zwischenspeicher."""
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    for _ in range(1500):
        assert [d["name"] for d in tablet.liste()["dateien"]] == ["a.txt"]
    assert zugriffe["lesen"] <= knapp[1] and zugriffe["schreiben"] <= knapp[0]
    # Herunterladen geht jetzt nicht mehr. Loeschen schon.
    antwort = tablet.json("GET", f"/api/datei/{kennung}")
    assert tablet.status == 507 and "Löschen kannst du trotzdem" in antwort["fehler"]
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    assert tablet.status == 200
    ablage._MERKER.clear()
    assert not _namen(tablet)


def test_a_big_refusal_does_not_stop_the_small_things(
        tablet: Geraet, knapp: tuple[int, int, int]) -> None:
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    tablet.json("POST", "/api/hochladen/start", {"name": "film.mp4", "groesse": 90 * MB})
    assert tablet.status == 507
    for n in range(3 * haushalt.STUFEN[0]):  # So viel ist noch nicht zugesagt.
        tablet.json("POST", "/api/dateien", {"tat": "umbenennen", "id": kennung, "name": f"{n}"})
        assert tablet.status == 200
    assert tablet.hoch("c.txt", b"abc")["id"]


def test_a_refused_account_costs_nothing_more(tablet: Geraet, knapp: tuple[int, int, int],
                                              zugriffe: Counter[str]) -> None:
    while tablet.status == 200:
        _umbenennen(tablet)
    for n in range(150):
        # So viel Spielraum bleibt hoechstens, bis es gebucht sein muss.
        if n == ablage.TOLERANZ[1] + ablage.VORRAT[1] + 5:
            zugriffe.clear()
        ablage._MERKER.clear()  # die 15 Sekunden sind jedes Mal um
        _umbenennen(tablet)
        assert tablet.status == 507
    assert zugriffe["lesen"] == zugriffe["schreiben"] == 0


def test_a_download_says_no_before_it_starts(
        tablet: Geraet, knapp: tuple[int, int, int]) -> None:
    """Eine halbe Datei nuetzt niemandem. Reicht es nicht, kommt vorher eine Meldung."""
    kennung = tablet.hoch("film.mp4", b"x" * (15 * MB))["id"]
    for _ in range(10):
        antwort = tablet.ruf("GET", f"/api/datei/{kennung}")
        if tablet.status != 200:
            break
        assert len(antwort) == 15 * MB
    assert tablet.status == 507 and b"Ab dem " in antwort


def test_a_running_download_stops_when_nothing_is_left(
        tablet: Geraet, knapp: tuple[int, int, int]) -> None:
    """Hundert Downloads auf einmal kaemen sonst alle an der Pruefung vorbei."""
    kennung = tablet.hoch("film.mp4", b"x" * (20 * MB))["id"]
    datei = ablage.datei_holen(tablet.wer, kennung)
    laufend = []
    with pytest.raises(haushalt.Aufgebraucht):
        for _ in range(100):
            laufend.append(ablage.liefern(tablet.wer, kennung, datei, 0, 20 * MB - 1))
    assert 1 <= len(laufend) * 40 * MB < knapp[2], "schon der Start zaehlt, nicht erst das Ende"
    # Videos melden immer nur das naechste Stueck an. Sie brechen dann mittendrin ab.
    next(laufend[0])
    laufend[0].close()  # gibt zurueck, was noch fehlte
    video = ablage.liefern(tablet.wer, kennung, datei, 0, 20 * MB - 1, stueckweise=True)
    haushalt.zaehlen(tablet.wer, daten=knapp[2])  # Inzwischen hat jemand den Rest verbraucht.
    with pytest.raises(haushalt.Aufgebraucht):
        b"".join(video)


def test_a_cancelled_download_gives_the_rest_back(tablet: Geraet) -> None:
    kennung = tablet.hoch("film.mp4", b"x" * (30 * MB))["id"]
    datei = ablage.datei_holen(tablet.wer, kennung)
    verbraucht = lambda: (ablage.laden(tablet.wer)[0]["zaehler"]["v"][2]  # noqa: E731
                          + haushalt.offen(tablet.wer)[2])
    vorher = verbraucht()
    download = ablage.liefern(tablet.wer, kennung, datei, 0, 30 * MB - 1)
    next(download)
    download.close()  # type: ignore[attr-defined]
    # Ein Stueck kam an, zwei waren schon unterwegs. Der Rest der 60 MB ist wieder frei.
    assert 4 * ablage.TEIL < verbraucht() - vorher < 7 * ablage.TEIL


def test_a_jump_in_a_video_costs_two_parts_at_most(
        tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Der Browser fragt nach allem ab hier und bricht beim naechsten Sprung wieder ab."""
    laenge = 12 * ablage.TEIL
    kennung = tablet.hoch("film.mp4", b"x" * laenge)["id"]
    datei = ablage.datei_holen(tablet.wer, kennung)
    zugriffe.clear()
    for von in (8, 2, 5):
        film = ablage.liefern(tablet.wer, kennung, datei, von * ablage.TEIL, laenge - 1,
                              stueckweise=True)
        next(film)
        film.close()  # type: ignore[attr-defined]
    # Dazu kommt, was das Buchen selbst liest: Verzeichnis und Haushalt.
    assert zugriffe["lesen"] <= 3 * 2 + 2 and zugriffe["daten"] < 6.1 * ablage.TEIL


def test_a_long_video_is_counted_to_the_last_byte(
        tablet: Geraet, zugriffe: Counter[str]) -> None:
    film = b"x" * (14 * ablage.TEIL + 5)
    kennung = tablet.hoch("film.mp4", film)["id"]

    def gebucht() -> list[int]:
        stand = ablage._holen(tablet.wer)[0]["zaehler"]["v"]
        return [a + b for a, b in zip(stand, haushalt.offen(tablet.wer), strict=True)]
    # Beim zweiten Mal liegen die Teile im Zwischenspeicher von Vercel: Bytes ja, Zugriffe nein.
    for bereich, teile in (("bytes=0-", 15), (f"bytes={9 * ablage.TEIL}-", 0)):
        ablage._ZULETZT.clear()
        vorher = gebucht()
        zugriffe.clear()
        stueck = tablet.ruf("GET", f"/api/datei/{kennung}", range=bereich)
        echt = Counter(zugriffe)
        mehr = [a - b for a, b in zip(gebucht(), vorher, strict=True)]
        assert echt["daten"] >= 2 * len(stueck)
        assert teile <= echt["lesen"] <= teile + 2, "dazu hoechstens Verzeichnis und Haushalt"
        assert echt["lesen"] <= mehr[1] <= echt["lesen"] + 3
        assert echt["daten"] <= mehr[2] <= echt["daten"] + 100_000


def test_a_jumping_video_does_not_load_the_same_part_again(
        tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Manche Geraete fragen erst nach zwei Bytes und dann in kleinen Happen."""
    film = bytes(range(250)) * 40_000  # 10 MB, drei Teile
    kennung = tablet.hoch("film.mp4", film)["id"]
    zugriffe.clear()
    for von in (0, 1000, 5_000_000, 100, 9_000_000, 4_190_000, 5_000_100):
        stueck = tablet.ruf("GET", f"/api/datei/{kennung}", range=f"bytes={von}-{von + 9999}")
        assert tablet.status == 206 and stueck == film[von:von + 10_000]
    assert zugriffe["lesen"] == 3 and zugriffe["daten"] < 1.1 * len(film)
    assert sum(map(len, ablage._ZULETZT.values())) <= ablage.MAX_ZULETZT


def test_right_after_a_change_nobody_sees_the_old_list(
        tablet: Geraet, cdn: Callable[[], None], monkeypatch: pytest.MonkeyPatch) -> None:
    """Hat ein Konto nichts mehr uebrig, kommt die Liste aus dem Zwischenspeicher -- von gestern."""
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    cdn()
    monkeypatch.setattr(haushalt, "grenzen", lambda reserve=False: [9000 if reserve else 0] * 2
                        + [9000 * MB if reserve else 0])
    haushalt.zaehlen(tablet.wer, lesen=5000)
    assert _namen(tablet) == {"a.txt"} and haushalt.knapp(tablet.wer)
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    assert tablet.status == 200
    for _ in range(2):  # Der alte Stand verdraengt auch den gemerkten nicht.
        haushalt.zaehlen(tablet.wer, lesen=5000)
        assert not _namen(tablet)
        assert not tablet.json("GET", "/api/liste?still=0")["dateien"]


def test_a_new_server_knows_that_nothing_is_left(
        tablet: Geraet, knapp: tuple[int, int, int], zugriffe: Counter[str]) -> None:
    """Vercel startet staendig neue Server. Die wissen nur, was im Verzeichnis steht."""
    while tablet.status == 200:
        _herunterladen(tablet)
    zugriffe.clear()
    for _ in range(10):
        for merker in (haushalt._OFFEN, haushalt._AUS, ablage._MERKER):
            merker.clear()
        _herunterladen(tablet)
        assert tablet.status == 507
    assert zugriffe["daten"] < MB


def test_a_new_account_does_not_bring_a_new_allowance(
        frisch: Geraet, fremd: Geraet, knapp: tuple[int, int, int], zugriffe: Counter[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Aufbrauchen, Konto loeschen, neu anlegen: Was verbraucht ist, bleibt verbraucht."""
    monkeypatch.setattr("drive.konto.BREMSE_NEU", Bremse(10**9, 3600))
    monkeypatch.setattr(haushalt, "NEU_AM_TAG", 10**9)
    for n in range(12):
        geraet = Geraet()
        geraet.json("POST", "/api/registrieren", {"name": f"Neu {n}", "passwort": PASSWORT})
        if geraet.status != 200:
            break
        for _ in range(200):
            _umbenennen(geraet)
            if geraet.status != 200:
                break
        geraet.json("POST", "/api/konto/loeschen", {"passwort": PASSWORT})
        assert geraet.status == 200
    assert geraet.status == 403, "irgendwann gibt es auch keine neuen Konten mehr"
    assert zugriffe["schreiben"] <= knapp[0]


def test_what_is_used_counts_for_thirty_days(
        tablet: Geraet, knapp: tuple[int, int, int], monkeypatch: pytest.MonkeyPatch) -> None:
    while tablet.status == 200:
        _umbenennen(tablet)
    antwort = tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "x", "in": ""})
    assert tablet.status == 507
    monkeypatch.setattr(haushalt, "_AUS", {})
    wieder = next(n for n in range(29, 42) if _tag_in(n) in antwort["fehler"])
    assert 30 <= wieder <= 40
    for tage, status in ((29, 507), (wieder - 1, 507), (wieder, 200)):
        with monkeypatch.context() as uhr:
            _spaeter(uhr, tage)
            tablet.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
            tablet.json("POST", "/api/ordner", {"tat": "neu", "name": f"{tage}", "in": ""})
            assert tablet.status == status, tage
            haushalt._AUS.clear()


def _tag_in(tage: int) -> str:
    monate = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
              "Oktober", "November", "Dezember")
    tag = time.gmtime(time.time() + tage * TAG)
    return f"Ab dem {tag.tm_mday}. {monate[tag.tm_mon - 1]} geht es weiter"


def test_one_account_leaves_something_for_the_others(
        tablet: Geraet, fremd: Geraet, knapp: tuple[int, int, int]) -> None:
    while tablet.status == 200:
        _umbenennen(tablet)
    for _ in range(2 * haushalt.STUFEN[0]):  # mehr als der erste Schritt, den jedes Konto hat
        _umbenennen(fremd)
        assert fremd.status == 200
    assert fremd.ruf("GET", f"/api/datei/{_datei(fremd)}") == b"abc"


# -- Was der Alltag kostet ------------------------------------------------------------------------

def test_what_everyday_steps_cost(tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Hier steht, was die haeufigsten Schritte kosten. Wird etwas teurer, faellt es hier auf."""
    tablet.hoch("erstes.txt", b"abc")  # legt die Zusage beim Haushalt an
    bild = "/9j/" + "A" * 400

    def kosten(tun: Any) -> tuple[int, int]:
        zugriffe.clear()
        tun()
        return zugriffe["schreiben"], zugriffe["lesen"]
    foto = kosten(lambda: tablet.hoch("foto.jpg", b"\xff\xd8\xff" + b"x" * 5000, bild=bild))
    assert foto == (3, 1)  # Teil, Vorschau und Verzeichnis schreiben, das Verzeichnis lesen
    gross = kosten(lambda: tablet.hoch("film.bin", b"x" * (5 * ablage.TEIL)))
    # Fuenf Teile und das Verzeichnis. Dazu einmal unterwegs gebucht und einmal der Haushalt.
    assert gross == (8, 3)
    kennung = next(d["id"] for d in tablet.liste()["dateien"] if d["name"] == "foto.jpg")
    assert kosten(tablet.liste) == (0, 1)
    bilder = kosten(lambda: [tablet.ruf("GET", f"/api/vorschau/{kennung}") for _ in range(20)])
    assert bilder == (0, 1), "nur beim ersten Mal, dann aus dem Zwischenspeicher"
    favorit = lambda: tablet.json("POST", "/api/dateien", {  # noqa: E731
        "tat": "favorit", "ids": [kennung], "an": True})
    assert kosten(favorit) == (1, 0)
    assert kosten(favorit) == (0, 1), "schon ein Favorit: nichts zu schreiben"
    link = tablet.json("POST", "/api/teilen", {"tat": "neu", "ids": [kennung], "tage": 7, "mal": 5})
    gast = Geraet()
    assert kosten(lambda: gast.json("POST", "/api/geteilt", {"marke": link["marke"]})) == (0, 0)
    weg = {}
    assert kosten(lambda: weg.update(gast.json(
        "POST", "/api/geteilt/holen", {"marke": link["marke"], "nr": 0}))) == (1, 0)
    assert kosten(lambda: gast.ruf("GET", weg["ansehen"])) == (0, 1)
    assert gast.status == 200
    assert kosten(lambda: gast.ruf("GET", weg["weg"])) == (0, 0), "Vercel hat die Datei noch"
    assert gast.status == 200


def test_a_quiet_look_costs_nothing(tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Die App schaut alle 45 Sekunden nach, ob ein anderes Geraet etwas geaendert hat."""
    tablet.hoch("a.txt", b"abc")
    nr = tablet.liste()["nr"]
    tablet.json("GET", f"/api/liste?still={nr}")
    zugriffe.clear()
    for _ in range(100):
        assert tablet.json("GET", f"/api/liste?still={nr}") == {"nr": nr}
    assert zugriffe["lesen"] == 0 and zugriffe["daten"] < 0.2 * MB
    tablet.hoch("b.txt", b"abc")
    neu = tablet.json("GET", f"/api/liste?still={nr}")
    assert len(neu["dateien"]) == 2 and neu["nr"] > nr


def test_guessing_passwords_costs_almost_nothing(
        tablet: Geraet, zugriffe: Counter[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Dafuer braucht niemand ein Konto. Es darf den Speicher also nicht leer saugen."""
    monkeypatch.setattr("drive.konto.BREMSE_NAME", Bremse(10**9, 900))
    for n in range(300):
        name = "Jo" if n % 2 else f"Niemand {n}"
        Geraet().json("POST", "/api/anmelden", {"name": name, "passwort": f"falsch {n} abc"},
                      ip=f"198.51.100.{n % 250}")
    assert zugriffe["lesen"] <= 2 * 10 + 3 and not zugriffe["schreiben"]


def test_many_questions_read_the_file_once(tablet: Geraet, zugriffe: Counter[str]) -> None:
    text = ("Der Fluss ist 300 km lang. Er fließt durch drei Länder. " * 60_000).encode()
    kennung = tablet.hoch("fluss.txt", text)["id"]
    zugriffe.clear()
    for frage in ("Wie lang ist der Fluss?", "Welche Länder?", "", "Fluss?"):
        tablet.json("POST", "/api/lesen", {"id": kennung, "modell": "max", "frage": frage})
        assert tablet.status == 200
    assert zugriffe["daten"] < 1.5 * len(text)
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung]})
    tablet.json("POST", "/api/lesen", {"id": kennung, "modell": "max"})
    assert tablet.status == 404, "geloescht ist geloescht, auch wenn sie noch jemand im Kopf hat"


def test_the_parts_do_not_have_to_come_back(tablet: Geraet, zugriffe: Counter[str]) -> None:
    inhalt = bytes(range(256)) * 40_000  # drei Teile
    zugriffe.clear()
    eins = tablet.hoch("a.bin", inhalt)["id"]
    assert zugriffe["daten"] < 1.1 * len(inhalt)
    # Kamen die Teile ueber einen anderen Server, holt dieser sie aus dem Speicher.
    start = tablet.json("POST", "/api/hochladen/start", {"name": "b.bin", "groesse": len(inhalt)})
    for n in range(start["teile"]):
        tablet.ruf("PUT", f"/api/hochladen/teil?n={n}", x_marke=start["marke"],
                   roh=inhalt[n * ablage.TEIL:(n + 1) * ablage.TEIL])
        ablage._TEILE.clear()
    zwei = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})["id"]
    assert tablet.ruf("GET", f"/api/datei/{eins}") == tablet.ruf("GET", f"/api/datei/{zwei}")
    assert not ablage._TEILE, "danach ist der Arbeitsspeicher wieder frei"


def test_the_memory_for_parts_is_limited(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ablage, "MAX_TEILE", 10 * MB)
    marken = [tablet.json("POST", "/api/hochladen/start", {"name": "a", "groesse": 3 * MB})["marke"]
              for _ in range(5)]
    for marke in marken:
        tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"x" * 3 * MB, x_marke=marke)
    assert sum(map(len, ablage._TEILE.values())) <= 10 * MB
    for marke in marken:
        tablet.json("POST", "/api/hochladen/fertig", {"marke": marke})
        assert tablet.status == 200


@pytest.mark.parametrize(("wert", "alle", "zahl"), [
    ("", "", 1000), ("", "5000", 1000), ("", "600", 600), ("500", "", 500), ("quatsch", "", 1000),
    ("5", "", 20), ("9999", "", 1000), ("9999", "20000", 9999)])
def test_the_limits_can_be_changed(monkeypatch: pytest.MonkeyPatch, wert: str, alle: str,
                                   zahl: int) -> None:
    monkeypatch.setenv("DRIVE_KONTO_MB", wert)
    monkeypatch.setenv("DRIVE_SPEICHER_MB", alle)
    assert haushalt.je_konto() == zahl * MB


def test_everyone_gets_1000_mb(tablet: Geraet, fremd: Geraet) -> None:
    for geraet in (tablet, fremd):
        assert geraet.liste()["speicher"] == {
            "belegt": 0, "grenze": 1000 * MB, "schwelle": 0.8, "frei": 1000 * MB}


def test_the_limits_stay_below_those_of_vercel(monkeypatch: pytest.MonkeyPatch) -> None:
    """Vercel gibt 2.000 Schreib-, 10.000 Lesezugriffe und 10 GB her. Ein Fuenftel Abstand bleibt
    fuer alles, was Drive nicht zaehlt: Vorschau-Fassungen, Auflisten, Seiten."""
    for sonst, loeschen, vercel in zip(haushalt.grenzen(), haushalt.grenzen(True),
                                       [2000, 10_000, 10_000 * MB], strict=True):
        assert sonst < loeschen <= vercel * 8 // 10
    monkeypatch.setenv("DRIVE_SCHREIBEN_MONAT", "50000")
    monkeypatch.setenv("DRIVE_LESEN_MONAT", "60000")
    monkeypatch.setenv("DRIVE_DATEN_GB", "70")
    assert haushalt.grenzen() == [50_000, 60_000, 70_000 * MB]
