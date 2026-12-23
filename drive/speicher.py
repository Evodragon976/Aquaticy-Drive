"""Wo die Bytes liegen: privater Vercel-Blob-Speicher -- oder ein Ordner zum Testen.

Protokoll wie im offiziellen Paket ``@vercel/blob`` 3.0.1 (API-Fassung 13): Schreiben per PUT,
Lesen per GET am privaten Host, Loeschen per POST ``/delete``. ``x-if-match`` sorgt dafuer,
dass zwei Geraete gleichzeitig nie die Aenderung des anderen ueberschreiben.

Anmeldung wie im Paket: OIDC (Vercel schickt das Token je Anfrage im Kopf
``x-vercel-oidc-token``, dazu ``BLOB_STORE_ID``), sonst ``BLOB_READ_WRITE_TOKEN``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import httpx

API_URL = "https://vercel.com/api/blob"
API_VERSION = "13"
_OIDC = ""


def oidc_merken(token: str) -> None:
    """Das OIDC-Token aus der Anfrage (Vercel setzt den Kopf selbst). Es gilt fuer das Projekt,
    nicht fuer einen Besucher -- darum reicht das zuletzt gesehene."""
    global _OIDC
    if token:
        _OIDC = token


class SpeicherFehler(RuntimeError):
    """Der Speicher antwortet nicht wie erwartet."""


class Veraltet(SpeicherFehler):
    """Jemand anderes hat inzwischen geschrieben (oder die Datei gibt es schon)."""


class Gelesen(NamedTuple):
    daten: bytes
    fassung: str
    #: Kam aus dem Zwischenspeicher von Vercel -- das zaehlt nicht als Zugriff.
    gratis: bool = False


class Speicher(Protocol):
    def lesen(self, pfad: str, *, frisch: bool = True) -> Gelesen | None: ...

    def schreiben(self, pfad: str, daten: bytes, *, nur_wenn: str | None = None,
                  neu: bool = False) -> str: ...

    def loeschen(self, pfade: list[str]) -> None: ...

    def auflisten(self, anfang: str) -> list[tuple[str, float]]: ...


def _kennung(wert: str) -> str:
    wert = wert.strip().removeprefix("store_")
    if not wert.isalnum() or len(wert) > 64:
        raise SpeicherFehler("Die Kennung des Blob-Speichers hat ein unbekanntes Format.")
    return wert


class Blob:
    """Der private Blob-Speicher bei Vercel."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(60, connect=10), follow_redirects=False,
            limits=httpx.Limits(max_connections=16))

    @staticmethod
    def _zugang() -> tuple[str, str]:
        oidc = (_OIDC or os.environ.get("VERCEL_OIDC_TOKEN", "")).strip()
        kennung = os.environ.get("BLOB_STORE_ID", "").strip()
        if oidc and kennung:
            return oidc, _kennung(kennung)
        token = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
        teile = token.split("_")
        if len(teile) > 4:
            return token, _kennung(teile[3])
        raise SpeicherFehler("Der Blob-Speicher ist nicht verbunden.")

    def _senden(self, methode: str, url: str, **mehr: Any) -> httpx.Response:
        """Mit zwei Wiederholungen bei Netzfehlern und vollem Server."""
        for versuch in range(3):
            try:
                antwort = self._client.request(methode, url, **mehr)
            except httpx.HTTPError as exc:
                if versuch == 2:
                    raise SpeicherFehler("Der Speicher ist gerade nicht erreichbar.") from exc
            else:
                if antwort.status_code not in (429, 500, 502, 503, 504) or versuch == 2:
                    return antwort
            time.sleep(0.3 * 2**versuch)
        raise SpeicherFehler("Der Speicher ist gerade nicht erreichbar.")

    def _kopf(self, token: str, kennung: str, **mehr: str) -> dict[str, str]:
        return {"authorization": f"Bearer {token}", "x-api-version": API_VERSION,
                "x-vercel-blob-store-id": kennung, **mehr}

    def lesen(self, pfad: str, *, frisch: bool = True) -> Gelesen | None:
        """*frisch* umgeht den Zwischenspeicher von Vercel. Sonst ist die Antwort bis zu eine
        Minute alt. Teile von Dateien aendern sich nie -- da reicht das immer."""
        token, kennung = self._zugang()
        antwort = self._senden(
            "GET", f"https://{kennung}.private.blob.vercel-storage.com/{pfad}",
            params={"cache": "0"} if frisch else None,
            headers={"authorization": f"Bearer {token}"})
        if antwort.status_code == 404:
            return None
        if antwort.status_code != 200:
            raise SpeicherFehler(f"Der Speicher antwortet mit HTTP {antwort.status_code}.")
        if "/k/" in pfad:
            ohne = self._client.get(f"https://{kennung}.private.blob.vercel-storage.com/{pfad}",
                                    params={"cache": "0"} if frisch else None, headers={
                                        "authorization": f"Bearer {token}",
                                        "accept-encoding": "identity"})
            print(f"[Etag] GET frisch={frisch} {len(antwort.content)} etag={antwort.headers.get('etag')} "
                  f"enc={antwort.headers.get('content-encoding')} type={antwort.headers.get('content-type')} "
                  f"{antwort.headers.get('x-vercel-cache')} | identity: etag={ohne.headers.get('etag')} "
                  f"enc={ohne.headers.get('content-encoding')} {ohne.headers.get('x-vercel-cache')}", flush=True)
        return Gelesen(antwort.content, antwort.headers.get("etag", ""),
                       antwort.headers.get("x-vercel-cache") == "HIT")

    def schreiben(self, pfad: str, daten: bytes, *, nur_wenn: str | None = None,
                  neu: bool = False) -> str:
        """Returns: die neue Fassung (leer, wenn Vercel sie nicht nennt)."""
        token, kennung = self._zugang()
        kopf = self._kopf(token, kennung, **{
            "x-vercel-blob-access": "private", "x-add-random-suffix": "0",
            "x-allow-overwrite": "0" if neu else "1",
            "x-content-type": "application/octet-stream"})
        if nur_wenn is not None:
            kopf["x-if-match"] = nur_wenn
        antwort = self._senden("PUT", f"{API_URL}/", params={"pathname": pfad}, content=daten,
                               headers=kopf)
        if "/k/" in pfad:
            print(f"[Etag] PUT {len(daten)} if-match={nur_wenn} -> {antwort.status_code} "
                  f"{antwort.text[:300]!r}", flush=True)
        if antwort.status_code in (200, 201):
            try:
                angaben = json.loads(antwort.content or b"{}")
            except ValueError:
                return ""
            return str(angaben.get("etag") or "") if isinstance(angaben, dict) else ""
        text = antwort.text[:300]
        if antwort.status_code in (409, 412) or "precondition" in text or (
                neu and "already exists" in text):
            raise Veraltet("Der Stand hat sich inzwischen geändert.")
        raise SpeicherFehler(f"Der Speicher nimmt nicht an (HTTP {antwort.status_code}).")

    def loeschen(self, pfade: list[str]) -> None:
        token, kennung = self._zugang()
        for i in range(0, len(pfade), 500):
            antwort = self._senden("POST", f"{API_URL}/delete",
                                   json={"urls": pfade[i:i + 500]},
                                   headers=self._kopf(token, kennung))
            if antwort.status_code not in (200, 204, 404):
                raise SpeicherFehler(f"Löschen ging nicht (HTTP {antwort.status_code}).")

    def auflisten(self, anfang: str) -> list[tuple[str, float]]:
        from datetime import datetime

        token, kennung = self._zugang()
        ergebnis: list[tuple[str, float]] = []
        zeiger = ""
        while True:
            fragen = {"prefix": anfang, "limit": "1000", **({"cursor": zeiger} if zeiger else {})}
            antwort = self._senden("GET", API_URL, params=fragen,
                                   headers=self._kopf(token, kennung))
            if antwort.status_code != 200:
                raise SpeicherFehler(f"Auflisten ging nicht (HTTP {antwort.status_code}).")
            daten = json.loads(antwort.content)
            for blob in daten.get("blobs", []):
                zeit = datetime.fromisoformat(str(blob["uploadedAt"]).replace("Z", "+00:00"))
                ergebnis.append((str(blob["pathname"]), zeit.timestamp()))
            zeiger = str(daten.get("cursor") or "")
            if not daten.get("hasMore") or not zeiger:
                return ergebnis


_ORDNER_SPERRE = threading.Lock()


class Ordner:
    """Derselbe Speicher in einem Ordner -- fuer Tests und zum Ausprobieren am Rechner."""

    def __init__(self, wurzel: Path) -> None:
        self.wurzel = Path(wurzel)

    def _pfad(self, pfad: str) -> Path:
        if not re.fullmatch(r"[a-z0-9/_-]+", pfad) or ".." in pfad:
            raise SpeicherFehler("Ungültiger Pfad.")
        return self.wurzel / pfad

    def lesen(self, pfad: str, *, frisch: bool = True) -> Gelesen | None:
        try:
            daten = self._pfad(pfad).read_bytes()
        except FileNotFoundError:
            return None
        return Gelesen(daten, hashlib.sha256(daten).hexdigest())

    def schreiben(self, pfad: str, daten: bytes, *, nur_wenn: str | None = None,
                  neu: bool = False) -> str:
        with _ORDNER_SPERRE:
            alt = self.lesen(pfad)
            if (neu and alt is not None) or (
                    nur_wenn is not None and (alt is None or alt.fassung != nur_wenn)):
                raise Veraltet("Der Stand hat sich inzwischen geändert.")
            ziel = self._pfad(pfad)
            ziel.parent.mkdir(parents=True, exist_ok=True)
            neben = ziel.with_name(ziel.name + ".neu")
            neben.write_bytes(daten)
            neben.replace(ziel)
            return hashlib.sha256(daten).hexdigest()

    def loeschen(self, pfade: list[str]) -> None:
        for pfad in pfade:
            self._pfad(pfad).unlink(missing_ok=True)

    def auflisten(self, anfang: str) -> list[tuple[str, float]]:
        return [(str(p.relative_to(self.wurzel)), p.stat().st_mtime)
                for p in sorted(self.wurzel.rglob("*"))
                if p.is_file() and str(p.relative_to(self.wurzel)).startswith(anfang)]


_BLOB: Blob | None = None


def holen() -> Speicher:
    """Der Speicher dieser Umgebung. Ein Ordner gilt nur, wenn er ausdruecklich gesetzt ist."""
    global _BLOB
    ordner = os.environ.get("DRIVE_ORDNER", "").strip()
    if ordner and not os.environ.get("VERCEL"):
        return Ordner(Path(ordner))
    if _BLOB is None:
        _BLOB = Blob()
    return _BLOB
