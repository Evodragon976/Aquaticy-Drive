"""Einrichten, Anmelden, Abmelden -- und wer nicht hineinkommt."""

from __future__ import annotations

import pytest

from tests.conftest import CODE, PASSWORT, Geraet


def test_nobody_gets_in_without_an_account(frisch: Geraet) -> None:
    status = frisch.json("GET", "/api/status")
    assert status["konto"] is False and status["angemeldet"] is False
    for methode, pfad in (("GET", "/api/liste"), ("POST", "/api/dateien"),
                          ("POST", "/api/hochladen/start"), ("POST", "/api/lesen"),
                          ("GET", "/api/datei/" + "a" * 24), ("GET", "/api/gibtsnicht")):
        frisch.ruf(methode, pfad)
        assert frisch.status == 401, pfad


def test_the_setup_code_is_needed_and_works_once(frisch: Geraet) -> None:
    neu = {"code": "falsch", "name": "Jo", "passwort": PASSWORT}
    assert "Einrichtungscode" in frisch.json("POST", "/api/einrichten", neu)["fehler"]
    assert frisch.status == 403
    frisch.json("POST", "/api/einrichten", {**neu, "code": CODE})
    assert frisch.status == 200 and frisch.json("GET", "/api/status")["angemeldet"]
    fremd = Geraet()
    fremd.json("POST", "/api/einrichten", {**neu, "code": CODE, "name": "Fremd"})
    assert fremd.status == 409 and not fremd.keks


def test_without_a_code_on_the_server_nobody_can_set_up(
        frisch: Geraet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIVE_SETUP_CODE", "")
    frisch.json("POST", "/api/einrichten", {"code": "", "name": "Jo", "passwort": PASSWORT})
    assert frisch.status == 503


@pytest.mark.parametrize("passwort", ["kurz", "aaaaaaaaaaaa", "passwort1234", "1234567890123"])
def test_weak_passwords_are_refused(frisch: Geraet, passwort: str) -> None:
    frisch.json("POST", "/api/einrichten", {"code": CODE, "name": "Jo", "passwort": passwort})
    assert frisch.status == 400


def test_a_second_device_logs_in(tablet: Geraet) -> None:
    handy = Geraet()
    handy.json("POST", "/api/anmelden", {"name": "JO ", "passwort": PASSWORT})
    assert handy.status == 200
    assert handy.liste()["name"] == "Jo"
    felder = handy.kopf  # der Keks kam mit der Anmeldung
    handy.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    felder = handy.kopf["set-cookie"]
    assert felder.startswith("__Host-drive=")
    for teil in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
        assert teil in felder


def test_guessing_is_slowed_down(tablet: Geraet) -> None:
    dieb = Geraet()
    for _ in range(8):
        dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": "falsch"})
        assert dieb.status == 401
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT})
    assert dieb.status == 429
    dieb.json("POST", "/api/anmelden", {"name": "Jo", "passwort": PASSWORT}, ip="198.51.100.9")
    assert dieb.status == 200, "andere Adressen sind nicht mit gesperrt"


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


def test_a_forged_or_foreign_token_is_refused(tablet: Geraet) -> None:
    from drive import krypto

    gut = tablet.keks
    for schlecht in (gut[:-3] + "abc", "__Host-drive=", "__Host-drive=a.b", "__Host-drive=ä.ö",
                     "__Host-drive=" + krypto.marke("hochladen", {"e": "x"}, 99)):
        tablet.keks = schlecht
        tablet.ruf("GET", "/api/liste")
        assert tablet.status == 401, schlecht


def test_foreign_pages_cannot_trigger_anything(tablet: Geraet) -> None:
    tablet.ruf("POST", "/api/dateien", {"tat": "loeschen", "ids": ["x"]}, drive=False)
    assert tablet.status == 403
    tablet.ruf("POST", "/api/dateien", {"tat": "loeschen", "ids": ["x"]},
               origin="https://evil.example")
    assert tablet.status == 403
