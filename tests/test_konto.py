"""Konto anlegen, anmelden, abmelden, loeschen -- und wer nicht hineinkommt."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from drive import ablage, haushalt, krypto, speicher
from tests.conftest import PASSWORT, Geraet


def test_nobody_gets_in_without_an_account(frisch: Geraet) -> None:
    assert frisch.json("GET", "/api/status")["angemeldet"] is False
    for methode, pfad in (("GET", "/api/liste"), ("POST", "/api/dateien"),
                          ("POST", "/api/hochladen/start"), ("POST", "/api/lesen"),
                          ("POST", "/api/teilen"), ("POST", "/api/konto/loeschen"),
                          ("GET", "/api/datei/" + "a" * 24), ("GET", "/api/gibtsnicht")):
        frisch.ruf(methode, pfad)
        assert frisch.status == 401, pfad


def test_everyone_gets_an_own_account_without_a_code(tablet: Geraet, fremd: Geraet) -> None:
    tablet.hoch("meins.txt", b"abc")
    fremd.hoch("deins.txt", b"xyz")
    assert [d["name"] for d in tablet.liste()["dateien"]] == ["meins.txt"]
    assert [d["name"] for d in fremd.liste()["dateien"]] == ["deins.txt"]
    assert fremd.liste()["name"] == "Kim"


def test_the_old_setup_code_is_gone(frisch: Geraet) -> None:
    frisch.json("POST", "/api/einrichten", {"code": "x", "name": "Jo", "passwort": PASSWORT})
    assert frisch.status == 401


@pytest.mark.parametrize("name", ["jo", " JO ", "Jo", "\uff2ao"])
def test_a_name_exists_only_once(tablet: Geraet, frisch: Geraet, name: str) -> None:
    antwort = frisch.json("POST", "/api/registrieren", {"name": name, "passwort": PASSWORT})
    assert frisch.status == 409 and "gibt es schon" in antwort["fehler"]
    assert not frisch.keks


@pytest.mark.parametrize("name", ["", "x", "a" * 41, "a\u202eb", "a\nb\x00", None])
def test_strange_names_are_refused(frisch: Geraet, name: str | None) -> None:
    frisch.json("POST", "/api/registrieren", {"name": name, "passwort": PASSWORT})
    assert frisch.status == 400


@pytest.mark.parametrize("passwort", ["kurz", "aaaaaaaaaaaa", "passwort1234", "1234567890123"])
def test_weak_passwords_are_refused(frisch: Geraet, passwort: str) -> None:
    frisch.json("POST", "/api/registrieren", {"name": "Jo", "passwort": passwort})
    assert frisch.status == 400


def test_a_second_device_logs_in(tablet: Geraet) -> None:
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "JO ", "passwort": PASSWORT})
    assert handy.status == 200
    assert handy.liste()["name"] == "Jo"
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    felder = handy.kopf["set-cookie"]
    assert felder.startswith("__Host-drive=")
    for teil in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
        assert teil in felder


def test_a_wrong_name_and_a_wrong_password_sound_the_same(tablet: Geraet) -> None:
    dieb = Geraet()
    eins = dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": "falsch"})
    zwei = dieb.json("POST", "/api/anmelden", {"name": "Niemand", "passwort": PASSWORT})
    assert eins == zwei and dieb.status == 401
    for leer in ({}, {"name": "", "passwort": ""}, {"name": ["Jo"], "passwort": {}}):
        dieb.json("POST", "/api/anmelden", leer)
        assert dieb.status == 401


def test_guessing_is_slowed_down(tablet: Geraet) -> None:
    dieb = Geraet()
    for _ in range(8):
        dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": "falsch"})
        assert dieb.status == 401
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    assert dieb.status == 429
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT}, ip="198.51.100.9")
    assert dieb.status == 200, "andere Adressen sind nicht mit gesperrt"


def test_changing_the_address_does_not_help_guessing(tablet: Geraet) -> None:
    dieb = Geraet()
    for n in range(40):
        dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": "falsch"}, ip=f"10.0.0.{n}")
        assert dieb.status == 401
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT}, ip="10.0.1.1")
    assert dieb.status == 429


def test_logging_out_everywhere_ends_every_session(tablet: Geraet) -> None:
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    tablet.json("POST", "/api/abmelden", {"ueberall": True})
    handy.liste()
    assert handy.status == 401


def test_changing_the_password_logs_out_the_others(tablet: Geraet) -> None:
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    tablet.json("POST", "/api/passwort", {"alt": "falsch", "neu": "Neue Wellen 88"})
    assert tablet.status == 403
    tablet.json("POST", "/api/passwort", {"alt": PASSWORT, "neu": "Neue Wellen 88"})
    assert tablet.status == 200
    tablet.liste()
    assert tablet.status == 200
    handy.liste()
    assert handy.status == 401


def test_a_forged_or_foreign_token_is_refused(tablet: Geraet, fremd: Geraet) -> None:
    gut = tablet.keks
    epoche = krypto.marke_lesen("sitzung", gut.partition("=")[2])["e"]
    ich, sie = tablet.wer, fremd.wer
    marken = [krypto.marke("hochladen", {"k": ich, "e": epoche}, 99),
              # Mit der eigenen Sitzung kommt man nicht in ein fremdes Konto:
              krypto.marke("sitzung", {"k": sie, "e": epoche}, 99),
              krypto.marke("sitzung", {"k": "../x", "e": epoche}, 99),
              krypto.marke("sitzung", {"e": epoche}, 99),
              krypto.marke("sitzung", {"k": ich, "e": epoche}, -1), "", "a.b", "ä.ö"]
    for schlecht in (gut[:-3] + "abc", *("__Host-drive=" + m for m in marken)):
        tablet.keks = schlecht
        tablet.ruf("GET", "/api/liste")
        assert tablet.status == 401, schlecht


def test_foreign_pages_cannot_trigger_anything(tablet: Geraet) -> None:
    tablet.ruf("POST", "/api/dateien", {"tat": "loeschen", "ids": ["x"]}, drive=False)
    assert tablet.status == 403
    tablet.ruf("POST", "/api/dateien", {"tat": "loeschen", "ids": ["x"]},
               origin="https://evil.example")
    assert tablet.status == 403


def test_strangers_cost_no_storage_access(tablet: Geraet, zugriffe: Counter[str]) -> None:
    """Sonst koennte jeder Besucher (oder ein Bot) die freien Zugriffe des Monats aufbrauchen."""
    bot = Geraet()
    bot.keks = "__Host-drive=" + "a" * 60 + ".b"
    for pfad in ("/", "/t", "/api/status", "/api/liste", "/api/datei/" + "a" * 24,
                 "/api/geteilt/datei/" + "a" * 60):
        bot.ruf("GET", pfad)
    bot.json("POST", "/api/geteilt", {"marke": "A" * 40})
    bot.ruf("PUT", "/api/hochladen/teil?n=0", roh=b"abc", x_marke="gefaelscht.x")
    assert zugriffe["lesen"] == zugriffe["schreiben"] == 0


# -- Der Zwischenspeicher von Vercel hinkt bis zu einer Minute nach ----------------------------

def test_a_brand_new_account_can_log_in_elsewhere_at_once(
        tablet: Geraet, cdn: Callable[[], None], fremd: Geraet) -> None:
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Kim", "passwort": PASSWORT})
    assert handy.status == 200 and handy.liste()["name"] == "Kim"


def test_a_new_password_counts_at_once(tablet: Geraet, cdn: Callable[[], None]) -> None:
    cdn()
    tablet.json("POST", "/api/passwort", {"alt": PASSWORT, "neu": "Neue Wellen 88"})
    ablage._MERKER.clear()  # Ein anderer Server kennt nur, was im Zwischenspeicher steht.
    handy, dieb = Geraet(), Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": "Neue Wellen 88"})
    assert handy.status == 200 and handy.liste()["name"] == "Jo"
    ablage._MERKER.clear()
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    dieb.liste()
    assert dieb.status == 401, "mit dem alten Passwort kommt niemand mehr an die Dateien"


def test_guessing_cannot_force_real_accesses(
        tablet: Geraet, cdn: Callable[[], None], fremd: Geraet) -> None:
    """Nach zehn Fehlversuchen in der Stunde reicht jedem der Zwischenspeicher."""
    for n in range(12):
        Geraet().json("POST", "/api/anmelden", {"name": f"x{n}", "passwort": PASSWORT},
                      ip=f"10.0.0.{n}")
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "Kim", "passwort": PASSWORT})
    assert handy.status == 401, "Kim ist noch keine Minute alt"
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    assert handy.status == 200
    cdn()
    handy.json("POST", "/api/anmelden", {"name": "Kim", "passwort": PASSWORT})
    assert handy.status == 200


# -- Neue Konten haben Grenzen ----------------------------------------------

def test_one_address_cannot_make_endless_accounts() -> None:
    bot = Geraet()
    for n in range(5):
        bot.konto(f"Bot {n}")
    bot.json("POST", "/api/registrieren", {"name": "Bot 6", "passwort": PASSWORT})
    assert bot.status == 429


def test_only_a_few_new_accounts_a_day(monkeypatch: pytest.MonkeyPatch) -> None:
    for n in range(haushalt.NEU_AM_TAG):
        Geraet().json("POST", "/api/registrieren", {"name": f"Bot {n}", "passwort": PASSWORT},
                      ip=f"10.0.0.{n}")
    spaet = Geraet()
    spaet.json("POST", "/api/registrieren", {"name": "Zu viel", "passwort": PASSWORT})
    assert spaet.status == 403
    morgen = haushalt.heute() + 1
    monkeypatch.setattr(haushalt, "heute", lambda: morgen)
    spaet.konto("Morgen geht es")


def test_the_owner_can_close_the_door(tablet: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIVE_KONTEN", "0")
    neu = Geraet()
    neu.json("POST", "/api/registrieren", {"name": "Neu", "passwort": PASSWORT})
    assert neu.status == 403
    tablet.liste()
    assert tablet.status == 200, "bestehende Konten gehen weiter"


# -- Konto loeschen ----------------------------------------------

def test_deleting_an_account_removes_everything_of_it(
        tablet: Geraet, fremd: Geraet, tmp_path: Path) -> None:
    tablet.hoch("weg.txt", b"abc" * 100)
    bleibt = fremd.hoch("bleibt.txt", b"xyz")["id"]
    tablet.json("POST", "/api/konto/loeschen", {"passwort": "falsch"})
    assert tablet.status == 403 and tablet.liste()["dateien"]
    alt = Geraet()
    alt.keks, wer = tablet.keks, tablet.wer
    tablet.json("POST", "/api/konto/loeschen", {"passwort": PASSWORT})
    assert tablet.status == 200
    alt.liste()
    assert alt.status == 401, "auch andere Geraete sind draussen"
    pfade = [str(p) for p in (tmp_path / "speicher").rglob("*") if p.is_file()]
    assert not any(wer in p for p in pfade)
    assert len([p for p in pfade if "/d/" in p]) == 1
    assert fremd.ruf("GET", f"/api/datei/{bleibt}") == b"xyz"
    Geraet().konto("Jo")  # der Name ist wieder frei


# -- Umzug von 1.0.0 (ein Konto) ----------------------------------------------

def test_the_first_account_moves_over(frisch: Geraet) -> None:
    """Wer sich gleich am ersten Tag angemeldet hat, behaelt Konto und Dateien."""
    from drive.konto import _neu

    lager = speicher.holen()
    datei = {"name": "alt.txt", "groesse": 3, "teile": 1, "mime": "application/octet-stream",
             "art": "dokument", "ordner": "", "hoch": 1, "ab": 9e9, "fav": True, "vorschau": False,
             "schutz": {"stufe": "sauber", "gruende": []}}
    kennung = "ab" * 12
    alt = {"v": 1, "konto": _neu("Jo", PASSWORT), "einst": {"tage": 30}, "ordner": {},
           "dateien": {kennung: datei}, "protokoll": []}
    lager.schreiben("drive/index", krypto.zu(json.dumps(alt).encode(), "index"))
    lager.schreiben(f"drive/d/{kennung}/000", krypto.zu(b"abc", f"d/{kennung}/0"))
    frisch.json("POST", "/api/registrieren", {"name": "jo", "passwort": PASSWORT})
    assert frisch.status == 409, "der Name gehoert schon jemandem"
    frisch.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    assert frisch.status == 200
    # Links gab es damals noch nicht. Teilen geht trotzdem, auch gleich als Erstes.
    frisch.json("POST", "/api/teilen", {"tat": "neu", "ids": [kennung], "tage": 7, "mal": 1})
    assert frisch.status == 200 and len(frisch.liste()["links"]) == 1
    assert frisch.liste()["tage"] == 30
    assert frisch.ruf("GET", f"/api/datei/{kennung}") == b"abc"
    assert lager.lesen("drive/index") is None
    frisch.json("POST", "/api/pruefen", {"id": kennung})
    assert frisch.status == 200
    Geraet().konto("Kim")
    assert len(haushalt.laden()[0]["konten"]) == 2


def test_two_people_with_the_same_name_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Beide sehen „frei“, aber nur einer bekommt den Namen -- der andere eine klare Meldung."""
    echt = ablage.anlegen
    fremd = Geraet()

    def dazwischen(wer: str, stand: ablage.Stand) -> None:
        monkeypatch.setattr("drive.konto.anlegen", echt)
        fremd.konto("Jo")
        echt(wer, stand)
    monkeypatch.setattr("drive.konto.anlegen", dazwischen)
    langsam = Geraet()
    langsam.json("POST", "/api/registrieren", {"name": "Jo", "passwort": PASSWORT})
    assert langsam.status == 409 and not langsam.keks
    assert fremd.liste()["name"] == "Jo"
