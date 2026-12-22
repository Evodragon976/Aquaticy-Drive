"""Alles laeuft in einem Ordner unter tmp_path -- ohne Netz und ohne Vercel."""

from __future__ import annotations

import io
import json
from typing import Any
from wsgiref.util import setup_testing_defaults

import pytest

CODE = "code-1234"
PASSWORT = "Blaue Wellen 7"


class Geraet:
    """Ein Handy oder Tablet: ruft die App auf und merkt sich den Keks."""

    def __init__(self) -> None:
        self.keks = ""
        self.status = 0
        self.kopf: dict[str, str] = {}

    def ruf(self, methode: str, pfad: str, daten: Any = None, *, roh: bytes | None = None,
            drive: bool = True, ip: str = "203.0.113.5", **kopf: str) -> bytes:
        from drive.app import app

        pfad, _, frage = pfad.partition("?")
        koerper = roh if roh is not None else json.dumps(daten or {}).encode()
        env: dict[str, Any] = {"REQUEST_METHOD": methode, "PATH_INFO": pfad, "QUERY_STRING": frage,
                               "wsgi.input": io.BytesIO(koerper), "REMOTE_ADDR": ip,
                               "CONTENT_LENGTH": str(len(koerper)) if methode != "GET" else "",
                               "HTTP_COOKIE": self.keks}
        setup_testing_defaults(env)
        if drive:
            env["HTTP_X_DRIVE"] = "1"
        for name, wert in kopf.items():
            env["HTTP_" + name.upper()] = wert

        def start(status: str, felder: list[tuple[str, str]]) -> None:
            self.status = int(status[:3])
            self.kopf = {k.lower(): v for k, v in felder}
        antwort = b"".join(app(env, start))
        if "set-cookie" in self.kopf:
            self.keks = self.kopf["set-cookie"].split(";")[0]
        return antwort

    def json(self, methode: str, pfad: str, daten: Any = None, **mehr: Any) -> dict[str, Any]:
        antwort = json.loads(self.ruf(methode, pfad, daten, **mehr))
        assert isinstance(antwort, dict)
        return antwort

    def hoch(self, name: str, inhalt: bytes, ordner: str = "", bild: str = "") -> dict[str, Any]:
        """Laedt eine Datei hoch wie die Oberflaeche: Start, Teile, Fertig."""
        start = self.json("POST", "/api/hochladen/start",
                          {"name": name, "groesse": len(inhalt), "ordner": ordner})
        if self.status != 200:
            return start
        for n in range(start["teile"]):
            teil = inhalt[n * start["teil"]:(n + 1) * start["teil"]]
            self.ruf("PUT", f"/api/hochladen/teil?n={n}", roh=teil, x_marke=start["marke"])
            assert self.status == 200
        return self.json("POST", "/api/hochladen/fertig", {"marke": start["marke"], "bild": bild})

    def liste(self) -> dict[str, Any]:
        return self.json("GET", "/api/liste")


@pytest.fixture(autouse=True)
def umgebung(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from drive import konto

    for name in ("VERCEL", "VERCEL_ENV", "BLOB_READ_WRITE_TOKEN", "BLOB_STORE_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DRIVE_ORDNER", str(tmp_path / "speicher"))
    monkeypatch.setenv("DRIVE_SECRET", "t" * 48)
    monkeypatch.setenv("DRIVE_SETUP_CODE", CODE)
    monkeypatch.setenv("DRIVE_SPEICHER_MB", "1000")
    monkeypatch.setenv("CRON_SECRET", "c" * 32)
    monkeypatch.setattr(konto, "BREMSE", konto.Bremse(8, 900))
    # Dieselbe Rechnung, nur kuerzer -- sonst dauert jeder Test eine halbe Sekunde.
    import hashlib

    monkeypatch.setattr("drive.krypto.passwort_hash", lambda p, s: hashlib.scrypt(
        p.encode(), salt=s, n=2**4, r=8, p=1, dklen=32))


@pytest.fixture
def frisch() -> Geraet:
    """Ein Geraet ohne Anmeldung, noch ohne Konto."""
    return Geraet()


@pytest.fixture
def tablet() -> Geraet:
    geraet = Geraet()
    geraet.json("POST", "/api/einrichten", {"code": CODE, "name": "Jo", "passwort": PASSWORT})
    assert geraet.status == 200
    return geraet
