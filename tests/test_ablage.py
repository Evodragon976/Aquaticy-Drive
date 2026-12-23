"""Hochladen, abholen, Ordner, Favoriten, Aufraeumen."""

from __future__ import annotations

import base64
import os
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pytest

from drive import ablage, krypto, speicher
from tests.conftest import PASSWORT, Geraet

MB = 1000 * 1000


def _dateien(geraet: Geraet) -> dict[str, dict[str, Any]]:
    return {d["name"]: d for d in geraet.liste()["dateien"]}


def _stand(geraet: Geraet) -> dict[str, Any]:
    return ablage.laden(geraet.wer)[0]


def _zeit(monkeypatch: pytest.MonkeyPatch, tage: float) -> None:
    jetzt = time.time() + tage * 86400
    monkeypatch.setattr("drive.ablage.time.time", lambda: jetzt)


def test_upload_on_the_tablet_download_on_the_phone(tablet: Geraet) -> None:
    inhalt = os.urandom(ablage.TEIL * 2 + 1234)
    antwort = tablet.hoch("Urlaub Größe.bin", inhalt)
    assert tablet.status == 200
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    geholt = handy.ruf("GET", f"/api/datei/{antwort['id']}")
    assert geholt == inhalt and handy.kopf["content-length"] == str(len(inhalt))
    assert handy.kopf["content-disposition"].startswith("attachment")
    assert "Urlaub%20Gr%C3%B6%C3%9Fe.bin" in handy.kopf["content-disposition"]


def test_a_second_server_with_an_older_index_looks_again(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Auf Vercel laufen mehrere Server, und jeder merkt sich das Verzeichnis ein paar Sekunden.

    Was gerade ueber einen anderen Server kam, darf deshalb nicht „fehlen“ -- und ein aelterer
    Stand darf nichts ueberschreiben.
    """
    alt = OrderedDict(ablage._MERKER)
    datei = tablet.hoch("neu.txt", b"hallo")["id"]

    def zweiter_server() -> None:
        monkeypatch.setattr(ablage, "_MERKER", OrderedDict(alt))
        assert not (ablage._gemerkt(tablet.wer) or ({}, ""))[0]["dateien"]

    zweiter_server()
    assert tablet.ruf("GET", f"/api/datei/{datei}") == b"hallo"
    zweiter_server()
    tablet.json("POST", "/api/dateien", {"tat": "umbenennen", "id": datei, "name": "anders.txt"})
    assert tablet.status == 200
    zweiter_server()
    tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "Reise", "in": ""})
    assert tablet.status == 200
    assert [o["name"] for o in tablet.liste()["ordner"]] == ["Reise"]
    assert list(_dateien(tablet)) == ["anders.txt"]


def test_one_broken_account_does_not_stop_the_night_for_all(
        tablet: Geraet, fremd: Geraet, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    kaputt = tablet.hoch("a.txt", b"abc")["id"]
    fremd.hoch("alt.txt", b"abc")
    (tmp_path / "speicher" / "drive" / "k" / tablet.wer).write_bytes(b"kaputt" * 20)
    rest = tmp_path / "speicher" / "drive" / "d" / ("f" * 24) / "000"
    rest.parent.mkdir()
    rest.write_bytes(b"x")
    os.utime(rest, (1, 1))
    ablage._MERKER.clear()
    _zeit(monkeypatch, 91)
    zahl = fremd.json("GET", "/api/aufraeumen", authorization="Bearer " + "c" * 32)
    assert fremd.status == 200 and zahl["geloescht"] == 1, "beim anderen Konto ist die Frist um"
    assert zahl["reste"] == 0 and rest.exists(), "was dem kaputten Konto gehoert, weiss niemand"
    assert (tmp_path / "speicher" / "drive" / "d" / kaputt).exists()
    assert "[Drive] Aufraeumen: KryptoFehler" in capsys.readouterr().err


def test_nothing_lies_in_the_storage_in_the_clear(tablet: Geraet, tmp_path: Path) -> None:
    tablet.hoch("geheimer-name.txt", b"sehr geheimer Inhalt " * 50)
    roh = b"".join(p.read_bytes() for p in (tmp_path / "speicher").rglob("*") if p.is_file())
    assert len(roh) > 1000 and b"geheim" not in roh


def test_swapped_parts_are_noticed(tablet: Geraet, tmp_path: Path) -> None:
    kennung = tablet.hoch("a.bin", os.urandom(ablage.TEIL + 5))["id"]
    ort = tmp_path / "speicher" / "drive" / "d" / kennung
    (ort / "000").write_bytes((ort / "001").read_bytes())
    with pytest.raises(krypto.KryptoFehler):
        tablet.ruf("GET", f"/api/datei/{kennung}")


@pytest.mark.parametrize(("bereich", "von", "bis"), [
    ("bytes=0-0", 0, 0), ("bytes=10-19", 10, 19), ("bytes=-7", -7, None),
    ("bytes=4194300-4194310", 4194300, 4194310), ("bytes=4194304-", 4194304, None)])
def test_ranges_for_videos(tablet: Geraet, bereich: str, von: int, bis: int | None) -> None:
    inhalt = os.urandom(ablage.TEIL + 999)
    kennung = tablet.hoch("film.bin", inhalt)["id"]
    teil = tablet.ruf("GET", f"/api/datei/{kennung}", range=bereich)
    assert tablet.status == 206
    assert teil == (inhalt[von:] if bis is None else inhalt[von:bis + 1])
    tablet.ruf("GET", f"/api/datei/{kennung}", range="bytes=99999999-")
    assert tablet.status == 416


def test_zero_last_bytes_are_no_range(tablet: Geraet) -> None:
    """„bytes=-0“ gab 206 mit „bytes 10-9/10“ -- das ist kein Bereich."""
    kennung = tablet.hoch("a.bin", b"0123456789")["id"]
    for bereich in ("bytes=-0", "bytes=99-", "bytes=5-4", "bytes=10-"):
        tablet.ruf("GET", f"/api/datei/{kennung}", range=bereich)
        assert tablet.status == 416, bereich
    assert tablet.ruf("GET", f"/api/datei/{kennung}", range="bytes=-99") == b"0123456789"
    assert tablet.kopf["content-range"] == "bytes 0-9/10"
    tablet.ruf("HEAD", f"/api/datei/{kennung}", range="bytes=2-3")
    assert tablet.status == 200 and tablet.kopf["content-length"] == "10"
    assert "content-range" not in tablet.kopf, "Bereiche gibt es nur bei GET"


def test_html_and_svg_never_run_on_our_address(tablet: Geraet) -> None:
    for name, inhalt in (("seite.html", b"<html><script>alert(1)</script></html>"),
                         ("bild.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
                         ("falsch.png", b"<html><script>alert(1)</script></html>")):
        kennung = tablet.hoch(name, inhalt)["id"]
        tablet.ruf("GET", f"/api/datei/{kennung}?zeigen=1&trotzdem=1")
        assert tablet.kopf["content-type"] == "application/octet-stream"
        assert tablet.kopf["content-disposition"].startswith("attachment")
        assert "sandbox" in tablet.kopf["content-security-policy"]


def test_wrong_parts_and_sizes_are_refused(tablet: Geraet) -> None:
    for groesse in (0, -5, "12", True, 101 * MB):
        tablet.json("POST", "/api/hochladen/start", {"name": "x", "groesse": groesse})
        assert tablet.status in (400, 413), groesse
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.bin", "groesse": 10})
    for frage, roh in (("n=0", b"zu kurz"), ("n=1", b"0123456789"), ("n=-1", b"0123456789"),
                       ("n=x", b"0123456789")):
        tablet.ruf("PUT", f"/api/hochladen/teil?{frage}", roh=roh, x_marke=start["marke"])
        assert tablet.status == 400, frage
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"0123456789", x_marke="gefaelscht.x")
    assert tablet.status == 400
    tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    assert tablet.status == 502, "ohne Teile keine Datei"
    assert not tablet.liste()["dateien"]


def test_finishing_twice_keeps_one_file(tablet: Geraet) -> None:
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
    eins = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    zwei = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})
    assert eins["id"] == zwei["id"] and len(tablet.liste()["dateien"]) == 1


def test_an_open_tab_from_before_still_works(tablet: Geraet) -> None:
    """Wer die App beim Wechsel der Fassung offen hat, nutzt weiter das alte app.js. Fehlt darin ein
    Feld, meldet es bei jedem Upload einen Fehler, obwohl die Datei angekommen ist."""
    start = tablet.json("POST", "/api/hochladen/start", {"name": "a.txt", "groesse": 3})
    assert start["geloescht"] == []


def test_a_cancelled_upload_leaves_nothing(tablet: Geraet, tmp_path: Path) -> None:
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
    tablet.json("POST", "/api/hochladen/abbruch", {"marke": start["marke"]})
    assert not [p for p in (tmp_path / "speicher" / "drive" / "d").rglob("*") if p.is_file()]


def test_cancelling_after_finishing_does_not_destroy_the_file(tablet: Geraet) -> None:
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
    kennung = tablet.json("POST", "/api/hochladen/fertig", {"marke": start["marke"]})["id"]
    tablet.json("POST", "/api/hochladen/abbruch", {"marke": start["marke"]})
    assert tablet.ruf("GET", f"/api/datei/{kennung}") == b"abc"


def test_same_name_gets_a_number(tablet: Geraet) -> None:
    for _ in range(3):
        tablet.hoch("Foto.jpg.txt", b"abc")
    assert set(_dateien(tablet)) == {"Foto.jpg.txt", "Foto.jpg (2).txt", "Foto.jpg (3).txt"}


@pytest.mark.parametrize(("roh", "sauber"), [
    ("../../etc/passwd", "etc passwd"), ("a\x00b\n.txt", "a b .txt"), ("  x  .txt ", "x .txt"),
    ("C:\\tmp\\y.txt", "C tmp y.txt"), ("a" * 300 + ".pdf", "a" * 167 + ".pdf")])
def test_names_are_cleaned(roh: str, sauber: str) -> None:
    assert ablage.name_pruefen(roh) == sauber


@pytest.mark.parametrize("roh", ["", "   ", "...", "/", None])
def test_empty_names_are_refused(roh: Any) -> None:
    with pytest.raises(ablage.Fehler):
        ablage.name_pruefen(roh)


def test_renaming_keeps_the_ending(tablet: Geraet) -> None:
    kennung = tablet.hoch("notiz.txt", b"abc")["id"]
    neu = tablet.json("POST", "/api/dateien", {"tat": "umbenennen", "id": kennung,
                                               "name": "virus.exe"})
    assert neu["name"] == "virus.exe.txt"
    neu = tablet.json("POST", "/api/dateien", {"tat": "umbenennen", "id": kennung,
                                               "name": "Liste"})
    assert neu["name"] == "Liste.txt"


def test_folders(tablet: Geraet) -> None:
    oben = tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "Schule", "in": ""})["id"]
    unten = tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "Mathe", "in": oben})["id"]
    tablet.json("POST", "/api/ordner", {"tat": "neu", "name": "schule", "in": ""})
    assert tablet.status == 400, "gleicher Name am selben Ort"
    drin = tablet.hoch("a.txt", b"abc", ordner=unten)["id"]
    frei = tablet.hoch("b.txt", b"abc")["id"]
    tablet.json("POST", "/api/dateien", {"tat": "verschieben", "ids": [frei], "ordner": oben})
    assert _dateien(tablet)["b.txt"]["ordner"] == oben
    assert tablet.json("POST", "/api/ordner", {"tat": "loeschen", "id": oben})["anzahl"] == 2
    liste = tablet.liste()
    assert liste["ordner"] == [] and liste["dateien"] == []
    tablet.ruf("GET", f"/api/datei/{drin}")
    assert tablet.status == 404
    tablet.json("POST", "/api/ordner", {"tat": "loeschen", "id": ""})
    assert tablet.status == 404, "die oberste Ebene laesst sich nicht loeschen"


def test_deleting_removes_the_bytes(tablet: Geraet, tmp_path: Path) -> None:
    bild = base64.b64encode(b"\xff\xd8\xff" + b"x" * 500).decode()
    kennung = tablet.hoch("a.txt", b"abc", bild=bild)["id"]
    assert tablet.ruf("GET", f"/api/vorschau/{kennung}").startswith(b"\xff\xd8\xff")
    assert tablet.kopf["content-type"] == "image/jpeg"
    tablet.json("POST", "/api/dateien", {"tat": "loeschen", "ids": [kennung, "gibtsnicht"]})
    rest = {p.name for p in (tmp_path / "speicher").rglob("*") if p.is_file()}
    assert rest == {"konten", tablet.wer}


@pytest.mark.parametrize("bild", ["kein base64!", base64.b64encode(b"<svg>").decode(),
                                  "A" * 200_000, 7])
def test_only_small_real_pictures_become_previews(tablet: Geraet, bild: Any) -> None:
    kennung = tablet.hoch("a.txt", b"abc", bild=bild)["id"]
    tablet.ruf("GET", f"/api/vorschau/{kennung}")
    assert tablet.status == 404


# -- Aufraeumen --------------------------------------------------------------------------------

def _klein(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ein Speicher von 1000 Byte -- 80 % sind 800."""
    monkeypatch.setattr(ablage, "grenze", lambda: 1000)


def test_at_80_percent_the_oldest_go_first_but_never_favorites(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    _klein(monkeypatch)
    ids = []
    for tag, name in enumerate(["alt-stern.txt", "alt.txt", "mittel.txt"]):
        _zeit(monkeypatch, tag)
        ids.append(tablet.hoch(name, b"a" * 250)["id"])
    tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [ids[0]], "an": True})
    assert len(_dateien(tablet)) == 3, "750 von 1000 Byte: noch unter 80 %"
    _zeit(monkeypatch, 3)
    antwort = tablet.hoch("neu.txt", b"a" * 250)
    assert antwort["geloescht"] == ["alt.txt"]
    assert set(_dateien(tablet)) == {"alt-stern.txt", "mittel.txt", "neu.txt"}
    protokoll = tablet.liste()["protokoll"]
    assert protokoll[0]["name"] == "alt.txt" and protokoll[0]["grund"] == "voll"
    tablet.ruf("GET", f"/api/datei/{ids[1]}")
    assert tablet.status == 404


def test_exactly_80_percent_counts_as_reached(tablet: Geraet,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    _klein(monkeypatch)
    tablet.hoch("a.txt", b"a" * 400)
    assert tablet.hoch("b.txt", b"a" * 399)["geloescht"] == []
    tablet.json("POST", "/api/dateien", {"tat": "loeschen",
                                         "ids": [_dateien(tablet)["b.txt"]["id"]]})
    assert tablet.hoch("c.txt", b"a" * 400)["geloescht"] == ["a.txt"]


def test_a_store_full_of_favorites_refuses_and_deletes_nothing(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    _klein(monkeypatch)
    for name in ("a.txt", "b.txt", "c.txt"):
        kennung = tablet.hoch(name, b"a" * 300)["id"]
        tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [kennung], "an": True})
    antwort = tablet.hoch("d.txt", b"a" * 100)
    assert tablet.status == 507 and "Favorit" in antwort["fehler"]
    assert set(_dateien(tablet)) == {"a.txt", "b.txt", "c.txt"}


def _cron(geraet: Geraet) -> dict[str, Any]:
    return geraet.json("GET", "/api/aufraeumen", authorization="Bearer " + "c" * 32)


def test_the_deadline_deletes_old_files_but_not_favorites(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    tablet.hoch("weg.txt", b"abc")
    stern = tablet.hoch("bleibt.txt", b"abc")["id"]
    tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [stern], "an": True})
    assert _dateien(tablet)["bleibt.txt"]["ende"] is None
    _zeit(monkeypatch, 89)
    assert _cron(tablet)["geloescht"] == 0, "am 89. Tag noch nicht"


def test_the_daily_job(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    tablet.hoch("weg.txt", b"abc")
    stern = tablet.hoch("bleibt.txt", b"abc")["id"]
    tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [stern], "an": True})
    basis = time.time()
    monkeypatch.setattr("drive.ablage.time.time", lambda: basis + 91 * 86400)
    assert _cron(tablet)["geloescht"] == 1
    stand = _stand(tablet)
    assert [d["name"] for d in stand["dateien"].values()] == ["bleibt.txt"]
    assert stand["protokoll"][0]["grund"] == "frist"
    # Stern weg: Die Frist beginnt neu -- nicht schon in der naechsten Nacht geloescht.
    ablage.favorit(tablet.wer, [stern], False)
    assert _cron(tablet)["geloescht"] == 0


def test_the_daily_job_removes_leftovers_only(tablet: Geraet, tmp_path: Path) -> None:
    fertig = tablet.hoch("fertig.txt", b"abc")["id"]
    start = tablet.json("POST", "/api/hochladen/start", {"name": "x.txt", "groesse": 3})
    tablet.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke=start["marke"])
    assert _cron(tablet)["reste"] == 0, "ein laufendes Hochladen ist kein Rest"
    alt = time.time() - 2 * 86400
    for p in (tmp_path / "speicher").rglob("*"):
        os.utime(p, (alt, alt))
    assert _cron(tablet)["reste"] == 1
    assert tablet.ruf("GET", f"/api/datei/{fertig}") == b"abc"


def test_the_daily_job_needs_its_secret(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    for kopf in ("", "Bearer falsch"):
        tablet.json("GET", "/api/aufraeumen", authorization=kopf)
        assert tablet.status == 401
    monkeypatch.setenv("CRON_SECRET", "")
    tablet.json("GET", "/api/aufraeumen", authorization="Bearer ")
    assert tablet.status == 401


def test_a_shorter_deadline_starts_today(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    tablet.hoch("a.txt", b"abc")
    _zeit(monkeypatch, 60)
    tablet.json("POST", "/api/frist", {"tage": 7})
    # Die Datei ist 60 Tage alt; sie faellt erst in 7 Tagen weg, nicht heute Nacht.
    ende = next(iter(ablage.ansicht(_stand(tablet))["dateien"]))["ende"]
    assert ende - ablage.time.time() > 6.9 * 86400
    for falsch in (3, -1, "7", False, None, [7]):
        tablet.json("POST", "/api/frist", {"tage": falsch})
        assert tablet.status in (400, 401)


def test_never_means_never(tablet: Geraet) -> None:
    tablet.hoch("a.txt", b"abc")
    tablet.json("POST", "/api/frist", {"tage": 0})
    assert _dateien(tablet)["a.txt"]["ende"] is None


def test_two_devices_at_once_lose_nothing(tablet: Geraet) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda n: ablage.ordner_anlegen(tablet.wer, f"Ordner {n}", ""), range(6)))
    assert len(tablet.liste()["ordner"]) == 6


def test_a_wrong_secret_never_overwrites_the_index(
        tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    tablet.hoch("a.txt", b"abc")
    monkeypatch.setenv("DRIVE_SECRET", "x" * 48)
    tablet.ruf("POST", "/api/registrieren", {"name": "Neu", "passwort": "Neue Wellen 88"})
    assert tablet.status == 502
    monkeypatch.setenv("DRIVE_SECRET", "t" * 48)
    assert "a.txt" in _dateien(tablet)


def test_previews_on_vercel_never_touch_the_real_files(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ablage.wurzel() == "drive/"
    monkeypatch.setenv("VERCEL_ENV", "preview")
    assert ablage.wurzel() == "drive-vorschau/"


def test_on_vercel_a_local_folder_is_never_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    assert isinstance(speicher.holen(), speicher.Blob)
