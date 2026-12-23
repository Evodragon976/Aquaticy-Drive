"""Alles laeuft in einem Ordner unter tmp_path -- ohne Netz und ohne Vercel."""

from __future__ import annotations

import base64
import io
import json
import threading
from collections import Counter
from collections.abc import Callable
from typing import Any
from wsgiref.util import setup_testing_defaults

import pytest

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

    def konto(self, name: str = "Jo") -> Geraet:
        """Legt ein Konto an und ist danach angemeldet."""
        self.json("POST", "/api/registrieren", {"name": name, "passwort": PASSWORT})
        assert self.status == 200
        return self

    @property
    def wer(self) -> str:
        """Die Kennung des angemeldeten Kontos (auch, wenn der Test die Uhr verstellt hat)."""
        roh = self.keks.partition("=")[2].partition(".")[0]
        return str(json.loads(base64.urlsafe_b64decode(roh + "=" * (-len(roh) % 4)))["k"])


@pytest.fixture(autouse=True)
def umgebung(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from drive import clamav, haushalt, konto, links
    from drive.gemeinsam import Bremse

    for name in ("VERCEL", "VERCEL_ENV", "BLOB_READ_WRITE_TOKEN", "BLOB_STORE_ID", "CLAMAV_URL",
                 "DRIVE_KONTEN", "DRIVE_KONTO_MB", "DRIVE_SCHREIBEN_MONAT", "DRIVE_LESEN_MONAT",
                 "DRIVE_DATEN_GB", "VERCEL_PROJECT_PRODUCTION_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DRIVE_ORDNER", str(tmp_path / "speicher"))
    monkeypatch.setenv("DRIVE_SECRET", "t" * 48)
    monkeypatch.setenv("DRIVE_SPEICHER_MB", "1000")
    monkeypatch.setenv("CRON_SECRET", "c" * 32)
    monkeypatch.setattr(konto, "BREMSE", Bremse(8, 900))
    monkeypatch.setattr(konto, "BREMSE_NAME", Bremse(40, 900))
    monkeypatch.setattr(konto, "BREMSE_NEU", Bremse(5, 3600))
    monkeypatch.setattr(haushalt, "_OHNE_KONTO", Bremse(10, 3600))
    monkeypatch.setattr(links, "_BESUCH", Bremse(120, 600))
    monkeypatch.setattr(links, "_KARTEN", Bremse(900, 600))
    monkeypatch.setattr(links, "_BILDER", Bremse(300, 600))
    monkeypatch.setattr(links, "_RATEN", Bremse(8, 900))
    monkeypatch.setattr(links, "_RATEN_LINK", Bremse(60, 900))
    monkeypatch.setattr(clamav, "_wach_seit", -1e9)
    monkeypatch.setattr(clamav, "PAUSEN", (0.0, 0.0, 0.0, 0.0))
    monkeypatch.setattr(clamav, "_signaturen", "")
    # Dieselbe Rechnung, nur kuerzer -- sonst dauert jeder Test eine halbe Sekunde.
    import hashlib

    monkeypatch.setattr("drive.krypto.passwort_hash", lambda p, s: hashlib.scrypt(
        p.encode(), salt=s, n=2**4, r=8, p=1, dklen=32))


@pytest.fixture
def frisch() -> Geraet:
    """Ein Geraet ohne Anmeldung."""
    return Geraet()


@pytest.fixture
def tablet() -> Geraet:
    return Geraet().konto("Jo")


@pytest.fixture
def fremd() -> Geraet:
    """Jemand anderes mit einem eigenen Konto."""
    return Geraet().konto("Kim")


@pytest.fixture
def zugriffe(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Zaehlt wie Vercel: Schreiben, Lesen (aus dem Zwischenspeicher umsonst) und alle Bytes, die
    aus dem Speicher oder zwischen Geraet und Drive fliessen."""
    from drive import app, speicher

    zaehler: Counter[str] = Counter()
    im_cdn: dict[str, str] = {}
    # Der Ordner liest beim Schreiben selbst nach, ob sich etwas geaendert hat -- das zaehlt nicht.
    drin = threading.local()
    echt_lesen, echt_schreiben = speicher.Ordner.lesen, speicher.Ordner.schreiben
    echt_app = app.app

    def lesen(self: Any, pfad: str, *, frisch: bool = True) -> Any:
        gelesen = echt_lesen(self, pfad)
        if getattr(drin, "an", False):
            return gelesen
        gratis = gelesen is not None and not frisch and im_cdn.get(pfad) == gelesen.fassung
        zaehler["lesen"] += not gratis
        if gelesen is None:
            return None
        if not frisch:
            im_cdn[pfad] = gelesen.fassung
        zaehler["daten"] += len(gelesen.daten)
        return gelesen._replace(gratis=gratis)

    def schreiben(self: Any, *a: Any, **k: Any) -> Any:
        zaehler["schreiben"] += 1
        drin.an = True
        try:
            return echt_schreiben(self, *a, **k)
        finally:
            drin.an = False

    def gemessen(env: dict[str, Any], start: Any) -> Any:
        zaehler["daten"] += int(env.get("CONTENT_LENGTH") or 0)
        for stueck in echt_app(env, start):
            zaehler["daten"] += len(stueck)
            yield stueck
    monkeypatch.setattr(speicher.Ordner, "lesen", lesen)
    monkeypatch.setattr(speicher.Ordner, "schreiben", schreiben)
    monkeypatch.setattr(app, "app", gemessen)
    return zaehler


@pytest.fixture
def cdn(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Ein Zwischenspeicher wie bei Vercel, der hinterherhinkt. Jeder Aufruf holt ihn auf den Stand
    von jetzt."""
    from drive import ablage, speicher

    alt: dict[str, Any] = {}
    echt = speicher.Ordner.lesen

    def lesen(self: Any, pfad: str, *, frisch: bool = True) -> Any:
        return echt(self, pfad) if frisch else alt.get(pfad)

    def jetzt() -> None:
        lager = speicher.holen()
        alt.clear()
        for pfad, _ in lager.auflisten(""):
            gelesen = echt(lager, pfad)
            assert gelesen
            alt[pfad] = gelesen._replace(gratis=True)
        ablage._MERKER.clear()  # und kein Server erinnert sich an etwas
    monkeypatch.setattr(speicher.Ordner, "lesen", lesen)
    jetzt()
    return jetzt
