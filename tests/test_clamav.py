"""ClamAV: Drive fragt den Dienst, der Dienst fragt clamd -- und faellt etwas aus, heisst es nie
„sauber“. clamd selbst ist hier nachgebaut; der echte braucht 1 GB Arbeitsspeicher."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from wsgiref.simple_server import make_server

import httpx
import pytest

from drive import ablage, aiguard, clamav, krypto, pruefstoff
from tests.conftest import Geraet

VERSION = "ClamAV 1.5.5/28219/Tue Dec 22 06:27:30 2026"
DIENST = Path(__file__).parents[1] / "clamav" / "dienst.py"


class Nachbau:
    """Antwortet wie der Dienst. ``antworten``: was /pruefen der Reihe nach sagt."""

    def __init__(self, *antworten: Any) -> None:
        self.antworten = list(antworten)
        self.anfragen: list[httpx.Request] = []

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.anfragen.append(r)
        if r.url.path == "/bereit":
            return httpx.Response(200, json={"stand": "bereit", "version": VERSION})
        antwort = self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]
        if isinstance(antwort, Exception):
            raise antwort
        if isinstance(antwort, httpx.Response):
            return antwort
        return httpx.Response(200, json=antwort)

    @property
    def geprueft(self) -> list[httpx.Request]:
        return [r for r in self.anfragen if r.url.path == "/pruefen"]


@pytest.fixture
def dienst(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Nachbau]:
    def einrichten(*antworten: Any) -> Nachbau:
        nachbau = Nachbau(*antworten)
        monkeypatch.setenv("CLAMAV_URL", "http://clamav.intern/")
        monkeypatch.setattr(clamav, "_client",
                            httpx.Client(transport=httpx.MockTransport(nachbau)))
        return nachbau
    return einrichten


SAUBER = {"stand": "sauber"}


def _schutz(geraet: Geraet) -> dict[str, Any]:
    return dict(geraet.liste()["dateien"][0]["schutz"])


# -- Drive fragt ---------------------------------------------------------------------------------

def test_a_clean_file_passes_both(tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    nachbau = dienst(SAUBER)
    tablet.hoch("a.txt", b"abc")
    assert _schutz(tablet) == {"stufe": "sauber", "gruende": [], "clamav": "sauber",
                               "signaturen": "2026-12-22"}
    assert tablet.liste()["dateien"][0]["teilbar"]
    assert [r.content for r in nachbau.geprueft] == [b"abc"]
    assert not any("a.txt" in str(r.headers) + str(r.url) for r in nachbau.anfragen), \
        "der Dienst erfaehrt nicht einmal den Namen"


@pytest.mark.parametrize(("groesse", "bytes_", "teile"), [
    (3_000_000, 6_000_000, 0),  # annehmen und weiterschicken
    (9_000_000, 27_000_000, 3)])  # annehmen, dann holt der Dienst sie ab: aus dem Speicher und hin
def test_the_check_counts_too(tablet: Geraet, dienst: Callable[..., Nachbau],
                              groesse: int, bytes_: int, teile: int) -> None:
    from drive import ablage, haushalt

    dienst(SAUBER)

    def verbraucht() -> list[int]:
        stand = ablage.laden(tablet.wer)[0]["zaehler"]["v"]
        return [a + b for a, b in zip(stand, haushalt.offen(tablet.wer), strict=True)]
    vorher = verbraucht()
    tablet.hoch("a.bin", b"x" * groesse)
    mehr = [a - b for a, b in zip(verbraucht(), vorher, strict=True)]
    assert bytes_ <= mehr[2] < bytes_ + 50_000 and teile <= mehr[1] <= teile + 5


def test_a_known_virus_is_deleted(tablet: Geraet, dienst: Callable[..., Nachbau],
                                  tmp_path: Path) -> None:
    dienst({"stand": "fund", "name": "Win.Trojan.Agent-1<b>"})
    antwort = tablet.hoch("spiel.dat", b"x" * 500)
    assert tablet.status == 422 and "Win.Trojan.Agent-1b" in antwort["fehler"]
    assert tablet.liste()["dateien"] == []
    assert not list((tmp_path / "speicher" / "drive" / "d").rglob("0*"))


def test_a_mere_suspicion_only_warns(tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    dienst({"stand": "fund", "name": "Heuristics.Phishing.Email.SpoofedDomain"})
    tablet.hoch("werbung.eml", b"From: a@example.org\n\nHallo")
    schutz = _schutz(tablet)
    assert schutz["stufe"] == "vorsicht" and "verdächtig" in schutz["gruende"][0]
    assert not tablet.liste()["dateien"][0]["teilbar"]


@pytest.mark.parametrize("ausfall", [
    httpx.ConnectError("weg"), httpx.ReadTimeout("zu langsam"), httpx.Response(503),
    httpx.Response(502, json={"stand": "fehler"}), httpx.Response(200, text="<html>"),
    {"stand": "fehler"}, {"anders": 1}, [], {"stand": "Sauber"}])
def test_when_it_fails_it_never_says_clean(tablet: Geraet, dienst: Callable[..., Nachbau],
                                           ausfall: Any) -> None:
    dienst(ausfall)
    tablet.hoch("a.txt", b"abc")
    assert tablet.status == 200, "die Datei bleibt, nur ungeprueft"
    datei = tablet.liste()["dateien"][0]
    assert datei["schutz"]["clamav"] == "offen" and datei["teilbar"] is False


def test_a_service_that_was_just_restarted_gets_a_second_chance(
        tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    nachbau = dienst(httpx.ConnectError("gerade beendet"), SAUBER)
    tablet.hoch("a.txt", b"abc")
    assert _schutz(tablet)["clamav"] == "sauber" and len(nachbau.geprueft) == 2


def test_on_vercel_a_missing_service_counts_as_unreachable(
        monkeypatch: pytest.MonkeyPatch) -> None:
    assert not clamav.an()
    monkeypatch.setenv("VERCEL", "1")
    fund = aiguard.pruefen("a.txt", b"abc")
    aiguard.mit_clamav(fund, "ab" * 12, {}, b"abc")
    assert fund.als_dict()["clamav"] == "offen"


def test_checking_again(tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    dienst(httpx.ConnectError("weg"))
    kennung = tablet.hoch("a.txt", b"abc")["id"]
    dienst(SAUBER)
    assert tablet.json("POST", "/api/pruefen", {"id": kennung})["clamav"] == "sauber"
    assert tablet.liste()["dateien"][0]["teilbar"]
    dienst({"stand": "fund", "name": "Win.Trojan.Agent-1"})
    antwort = tablet.json("POST", "/api/pruefen", {"id": kennung})
    assert tablet.status == 422 and "Win.Trojan" in antwort["fehler"]
    liste = tablet.liste()
    assert not liste["dateien"] and liste["protokoll"][0]["grund"] == "virus"


def test_the_night_catches_up(tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    dienst(httpx.ConnectError("weg"))
    tablet.hoch("a.txt", b"abc")
    boese = tablet.hoch("b.txt", b"xyz")["id"]
    tablet.json("POST", "/api/dateien", {"tat": "favorit", "ids": [boese], "an": True})

    def antwort(r: httpx.Request) -> httpx.Response:
        if r.url.path == "/bereit":
            return httpx.Response(200, json={"stand": "bereit", "version": VERSION})
        return httpx.Response(200, json={"stand": "fund", "name": "Win.X-1"}
                              if r.content == b"xyz" else SAUBER)
    clamav._client = httpx.Client(transport=httpx.MockTransport(antwort))
    ergebnis = tablet.json("GET", "/api/aufraeumen", authorization="Bearer " + "c" * 32)
    assert ergebnis["geprueft"] == 2 and ergebnis["geloescht"] == 1
    liste = tablet.liste()
    assert [(d["name"], d["schutz"]["clamav"]) for d in liste["dateien"]] == [("a.txt", "sauber")]


@pytest.mark.parametrize(("version", "tag"), [
    (VERSION, "2026-12-22"), ("ClamAV 1.5.5/28210/Sun Dec  3 06:26:32 2026", "2026-12-03"),
    ("ClamAV 1.5.5", ""), ("", ""), ("ClamAV 1/2/unfug unfug unfug unfug", "")])
def test_the_day_of_the_virus_list(version: str, tag: str) -> None:
    assert clamav._tag_der_signaturen(version) == tag


# -- Grosse Dateien holt sich der Dienst ----------------------------------------------------------

def _abholen(marke: str, *, methode: str = "GET", pfad: str = "/pruefstoff") -> tuple[int, bytes]:
    gemerkt: list[int] = []

    def start(status: str, felder: Any) -> None:
        gemerkt.append(int(status[:3]))
    daten = b"".join(pruefstoff.app({"REQUEST_METHOD": methode, "PATH_INFO": pfad,
                                     "HTTP_X_MARKE": marke}, start))
    return gemerkt[0], daten


def test_a_big_file_is_fetched_with_a_ticket(tablet: Geraet,
                                             dienst: Callable[..., Nachbau]) -> None:
    nachbau = dienst(SAUBER)
    inhalt = os.urandom(ablage.TEIL * 2 + 5)
    tablet.hoch("film.bin", inhalt)
    auftrag = json.loads(nachbau.geprueft[0].content)
    assert auftrag["groesse"] == len(inhalt) and len(nachbau.geprueft[0].content) < 2000
    assert _abholen(auftrag["marke"]) == (200, inhalt)
    assert _abholen(auftrag["marke"], methode="POST")[0] == 403
    assert _abholen(auftrag["marke"], pfad="/anderes")[0] == 403


@pytest.mark.parametrize("angaben", [
    {"id": "ab" * 12, "g": 5, "p": []}, {"id": "../../konten", "g": 5, "p": ["x"]},
    {"id": "ab" * 12, "g": 5}, {"g": 5, "p": ["x"]}, {"id": "ab" * 12, "g": "x", "p": ["x"]}])
def test_wrong_tickets_get_nothing(angaben: dict[str, Any]) -> None:
    assert _abholen(krypto.marke("pruefstoff", angaben, 99)) == (403, b"")
    gut = {"id": "ab" * 12, "g": 5, "p": ["x"]}
    assert _abholen(krypto.marke("sitzung", gut, 99)) == (403, b""), "falscher Zweck"
    assert _abholen(krypto.marke("pruefstoff", gut, -1)) == (403, b""), "abgelaufen"
    assert _abholen("") == (403, b"")


def test_what_is_checked_is_what_is_kept(tablet: Geraet, dienst: Callable[..., Nachbau]) -> None:
    """Tauscht jemand einen Teil aus, waehrend geprueft wird, bekommt ClamAV ihn nicht."""
    nachbau = dienst(SAUBER)
    inhalt = os.urandom(ablage.TEIL + 5)
    kennung = tablet.hoch("film.bin", inhalt)["id"]
    from drive import speicher

    speicher.holen().schreiben(f"drive/d/{kennung}/001", krypto.zu(b"boese", f"d/{kennung}/1"))
    with pytest.raises(speicher.SpeicherFehler):
        _abholen(json.loads(nachbau.geprueft[0].content)["marke"])


# -- Der Dienst im Container (mit nachgebautem clamd) ----------------------------------------------

CLAMD = '''#!{python}
import json, os, socket, struct, sys
ort = os.environ["CLAMAV_DATEN"]
json.dump(sorted(os.environ), open(ort + "/umgebung.json", "w"))
sockel = os.environ["CLAMD_SOCKEL"]
if os.path.exists(sockel): os.unlink(sockel)
s = socket.socket(socket.AF_UNIX); s.bind(sockel); s.listen(8)
while True:
    v, _ = s.accept()
    f = v.makefile("rb")
    befehl = b""
    while not befehl.endswith(b"\\0"):
        befehl += f.read(1) or b"\\0"
    if befehl == b"zPING\\0": v.sendall(b"PONG\\0")
    elif befehl == b"zVERSION\\0": v.sendall(b"{version}\\0")
    elif befehl == b"zINSTREAM\\0":
        daten = b""
        while True:
            n = struct.unpack(">I", f.read(4) or b"\\0\\0\\0\\0")[0]
            if not n: break
            daten += f.read(n)
        if b"ABSTURZ" in daten: sys.exit(1)
        v.sendall(b"stream: Win.Test.Boese-1 FOUND\\0" if b"BOESE" in daten else b"stream: OK\\0")
    v.close()
'''


@pytest.fixture
def container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Any]]:
    """Startet den echten Dienst mit nachgebautem clamd -- und mit Geheimnissen, wie bei Vercel."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "daily.cvd").write_bytes(b"x")
    for name, text in (("clamd", CLAMD.replace("{python}", sys.executable)
                        .replace("{version}", VERSION)),
                       ("freshclam", f"#!/bin/sh\ntouch {tmp_path}/db/geholt\n")):
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    laeuft: list[subprocess.Popen[bytes]] = []
    stoff = make_server("127.0.0.1", 0, pruefstoff.app)
    threading.Thread(target=stoff.serve_forever, daemon=True).start()

    def starten(*, warten: bool = True) -> subprocess.Popen[bytes]:
        port = 20_000 + os.getpid() % 20_000
        prozess = subprocess.Popen([sys.executable, str(DIENST)], env={
            "PATH": f"{tmp_path}/bin:/usr/bin:/bin", "PORT": str(port),
            "CLAMD_SOCKEL": str(tmp_path / "s"), "CLAMAV_DATEN": str(tmp_path / "db"),
            "PRUEFSTOFF_URL": f"http://127.0.0.1:{stoff.server_port}",
            "DRIVE_SECRET": "sehr-geheim", "BLOB_READ_WRITE_TOKEN": "vercel_blob_rw_x",
            "CRON_SECRET": "auch-geheim"})
        laeuft.append(prozess)
        monkeypatch.setenv("CLAMAV_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(clamav, "_client", httpx.Client(timeout=20))
        for _ in range(100 if warten else 0):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/bereit", timeout=20).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        return prozess
    yield starten
    stoff.shutdown()
    for prozess in laeuft:
        os.kill(prozess.pid, signal.SIGKILL)
        prozess.wait()
    subprocess.run(["pkill", "-f", str(tmp_path / "bin" / "clamd")], check=False)


def test_the_whole_way_from_upload_to_clamd(container: Callable[..., Any], tablet: Geraet) -> None:
    container()
    tablet.hoch("klein.txt", b"harmlos")
    tablet.hoch("gross.bin", os.urandom(ablage.TEIL * 2 + 99))
    assert [d["schutz"]["clamav"] for d in tablet.liste()["dateien"]] == ["sauber", "sauber"]
    for groesse in (0, ablage.TEIL * 2):
        antwort = tablet.hoch("boese.bin", b"\0" * groesse + b"BOESE")
        assert tablet.status == 422 and "Win.Test.Boese-1" in antwort["fehler"]
    # Bringt eine Datei clamd zum Absturz, gilt sie als offen -- und die naechste geht wieder.
    tablet.hoch("absturz.bin", b"ABSTURZ")
    tablet.hoch("danach.txt", b"harmlos")
    stand = {d["name"]: d["schutz"]["clamav"] for d in tablet.liste()["dateien"]}
    assert stand["absturz.bin"] == "offen" and stand["danach.txt"] == "sauber"


def test_a_file_in_the_very_first_second_is_checked_too(
        container: Callable[..., Any], tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Startet der Container gerade, lehnt er Verbindungen noch ab. Das hiess gleich „offen“."""
    monkeypatch.setattr(clamav, "PAUSEN", (0.0, 1.0, 2.0, 4.0))
    container(warten=False)
    tablet.hoch("sofort.txt", b"harmlos")
    assert _schutz(tablet)["clamav"] == "sauber"


def test_the_scanner_never_sees_a_secret(container: Callable[..., Any], tmp_path: Path) -> None:
    """Vercel gibt jedem Dienst alle Variablen des Projekts. clamd liest fremde Dateien und soll
    bei einer Luecke nichts verraten koennen -- auch nicht ueber /proc."""
    prozess = container()
    sieht = json.loads((tmp_path / "db" / "umgebung.json").read_text())
    assert not {"DRIVE_SECRET", "BLOB_READ_WRITE_TOKEN", "CRON_SECRET"} & set(sieht)
    roh = Path(f"/proc/{prozess.pid}/environ").read_bytes()
    assert b"PORT=" in roh and b"geheim" not in roh and b"vercel_blob" not in roh


def test_old_virus_lists_are_refreshed_at_the_start(container: Callable[..., Any],
                                                    tmp_path: Path) -> None:
    alt = time.time() - 5 * 86_400
    os.utime(tmp_path / "db" / "daily.cvd", (alt, alt))
    container()
    assert (tmp_path / "db" / "geholt").exists()


def test_fresh_virus_lists_are_left_alone(container: Callable[..., Any], tmp_path: Path) -> None:
    container()
    assert not (tmp_path / "db" / "geholt").exists()


def test_the_service_refuses_strange_requests(container: Callable[..., Any]) -> None:
    container()
    basis = os.environ["CLAMAV_URL"]
    assert httpx.get(basis + "/umgebung").status_code == 404
    assert httpx.post(basis + "/anderes", content=b"x").status_code == 400
    assert httpx.post(basis + "/pruefen", content=b"").status_code == 400
    for auftrag in ({}, {"marke": "x" * 30}, {"marke": "a b\r\nX: y" * 9, "groesse": 5},
                    {"marke": "x" * 30, "groesse": -5}, {"marke": "x" * 30, "groesse": 10**12},
                    ["x"], {"marke": "x" * 30, "groesse": 5}):
        assert httpx.post(basis + "/pruefen", json=auftrag).status_code == 502, auftrag
