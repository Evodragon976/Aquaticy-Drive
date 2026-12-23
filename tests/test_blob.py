"""Das Gespraech mit dem Blob-Speicher von Vercel -- mit einem nachgebauten Vercel."""

from __future__ import annotations

import json

import httpx
import pytest

from drive import speicher
from drive.speicher import Blob, SpeicherFehler, Veraltet


class Vercel:
    """Merkt sich Dateien und prueft jede Anfrage, wie Vercel es tut."""

    def __init__(self) -> None:
        self.dateien: dict[str, bytes] = {}
        self.fassung = 0
        self.stoerungen: list[int] = []
        self.anfragen: list[httpx.Request] = []
        #: Der Zwischenspeicher: Er merkt sich jede Antwort, bis der Test ihn leert.
        self.cdn: dict[str, tuple[bytes, str]] = {}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.anfragen.append(r)
        assert r.headers["authorization"] == "Bearer vercel_blob_rw_AbC123_geheim"
        if self.stoerungen:
            return httpx.Response(self.stoerungen.pop(0))
        if r.url.host == "abc123.private.blob.vercel-storage.com":
            assert r.method == "GET" and r.url.params.get("cache", "0") == "0"
            pfad = r.url.path[1:]
            if "cache" not in r.url.params and pfad in self.cdn:
                inhalt, etag = self.cdn[pfad]
                return httpx.Response(200, content=inhalt, headers={
                    "etag": etag, "x-vercel-cache": "HIT"})
            if pfad not in self.dateien:
                return httpx.Response(404)
            etag = f'"{self.fassung}"'
            if "cache" not in r.url.params:
                self.cdn[pfad] = (self.dateien[pfad], etag)
            return httpx.Response(200, content=self.dateien[pfad], headers={
                "etag": etag, "x-vercel-cache": "MISS"})
        assert r.url.host == "vercel.com" and r.url.path.startswith("/api/blob")
        assert r.headers["x-api-version"] == "13"
        assert r.headers["x-vercel-blob-store-id"] == "AbC123"
        if r.method == "PUT":
            assert r.headers["x-vercel-blob-access"] == "private"
            pfad = r.url.params["pathname"]
            if r.headers["x-allow-overwrite"] == "0" and pfad in self.dateien:
                return httpx.Response(400, json={"error": {"message": "This blob already exists"}})
            if r.headers.get("x-if-match", f'"{self.fassung}"') != f'"{self.fassung}"':
                return httpx.Response(412, json={"error": {"code": "precondition_failed"}})
            self.dateien[pfad] = r.content
            self.fassung += 1
            return httpx.Response(200, json={"pathname": pfad})
        if r.method == "POST":
            for pfad in json.loads(r.content)["urls"]:
                self.dateien.pop(pfad, None)
            return httpx.Response(200, json=None)
        alle = sorted(p for p in self.dateien if p.startswith(r.url.params["prefix"]))
        ab = int(r.url.params.get("cursor", "0"))
        return httpx.Response(200, json={
            "blobs": [{"pathname": p, "uploadedAt": "2026-12-22T10:00:00.000Z"}
                      for p in alle[ab:ab + 2]],
            "hasMore": ab + 2 < len(alle), "cursor": str(ab + 2)})


@pytest.fixture
def vercel(monkeypatch: pytest.MonkeyPatch) -> Vercel:
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_AbC123_geheim")
    monkeypatch.setattr(speicher, "_OIDC", "")
    monkeypatch.setattr("drive.speicher.time.sleep", lambda _: None)
    return Vercel()


def _blob(vercel: Vercel) -> Blob:
    return Blob(httpx.Client(transport=httpx.MockTransport(vercel)))


def test_write_read_list_and_delete(vercel: Vercel) -> None:
    blob = _blob(vercel)
    assert blob.lesen("drive/index") is None
    for n in range(5):
        blob.schreiben(f"drive/d/{n}", bytes([n]))
    blob.schreiben("anderes/x", b"x")
    gelesen = blob.lesen("drive/d/3")
    assert gelesen is not None and gelesen[0] == b"\x03"
    assert [p for p, _ in blob.auflisten("drive/")] == [f"drive/d/{n}" for n in range(5)]
    blob.loeschen(["drive/d/0", "drive/d/1"])
    assert len(blob.auflisten("drive/")) == 3 and "anderes/x" in vercel.dateien


def test_two_devices_cannot_overwrite_each_other(vercel: Vercel) -> None:
    blob = _blob(vercel)
    blob.schreiben("drive/index", b"eins", neu=True)
    with pytest.raises(Veraltet):
        blob.schreiben("drive/index", b"zwei", neu=True)
    gelesen = blob.lesen("drive/index")
    assert gelesen is not None
    blob.schreiben("drive/index", b"zwei", nur_wenn=gelesen[1])
    with pytest.raises(Veraltet):
        blob.schreiben("drive/index", b"drei", nur_wenn=gelesen[1])
    assert vercel.dateien["drive/index"] == b"zwei"


def test_only_answers_from_the_cache_are_free(vercel: Vercel) -> None:
    """Danach zaehlt Drive mit -- und wer den neuesten Stand braucht, bekommt nie einen alten."""
    blob = _blob(vercel)
    blob.schreiben("drive/a", b"alt")
    erst = blob.lesen("drive/a", frisch=False)
    assert erst and (erst.daten, erst.gratis) == (b"alt", False)
    blob.schreiben("drive/a", b"neu")
    gemerkt, genau = blob.lesen("drive/a", frisch=False), blob.lesen("drive/a")
    assert gemerkt and (gemerkt.daten, gemerkt.gratis) == (b"alt", True)
    assert genau and (genau.daten, genau.gratis) == (b"neu", False)
    with pytest.raises(Veraltet):  # Auf einem alten Stand laesst sich nichts aufbauen.
        blob.schreiben("drive/a", b"darauf", nur_wenn=gemerkt.fassung)


def test_short_outages_are_repeated_long_ones_reported(vercel: Vercel) -> None:
    blob = _blob(vercel)
    vercel.stoerungen = [503, 429]
    blob.schreiben("drive/a", b"a")
    assert vercel.dateien["drive/a"] == b"a"
    vercel.stoerungen = [500, 500, 500]
    with pytest.raises(SpeicherFehler):
        blob.lesen("drive/a")
    vercel.stoerungen = [403]
    with pytest.raises(SpeicherFehler) as fehler:
        blob.lesen("drive/a")
    assert "geheim" not in str(fehler.value)


def test_a_strange_store_name_never_becomes_an_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speicher, "_OIDC", "marke")
    monkeypatch.setenv("BLOB_STORE_ID", "store_boese.example/x")
    with pytest.raises(SpeicherFehler):
        Blob(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))).lesen("a")
