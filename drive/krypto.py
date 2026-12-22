"""Verschluesselung und Unterschriften -- alles haengt an DRIVE_SECRET (mindestens 32 Zeichen).

Jeder Zweck bekommt per HKDF-SHA256 einen eigenen Schluessel. Inhalte liegen mit AES-256-GCM
im Speicher; der Ort (Datei und Teilnummer) steckt im AAD, damit niemand Teile vertauscht.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE = 12
#: So viel groesser ist ein verschluesselter Teil als sein Inhalt (Nonce und Pruefsumme).
AUFSCHLAG = NONCE + 16


class KryptoFehler(ValueError):
    """Falscher Schluessel, beschaedigte Daten oder eine ungueltige Unterschrift."""


def geheimnis() -> bytes:
    wert = os.environ.get("DRIVE_SECRET", "").strip()
    if len(wert) < 32:
        raise KryptoFehler("DRIVE_SECRET fehlt oder ist zu kurz (mindestens 32 Zeichen).")
    return wert.encode("utf-8")


def schluessel(zweck: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"aquaticy-drive/v1/" + zweck.encode("utf-8")).derive(geheimnis())


def zu(daten: bytes, ort: str) -> bytes:
    nonce = secrets.token_bytes(NONCE)
    return nonce + AESGCM(schluessel("inhalt")).encrypt(nonce, daten, ort.encode("utf-8"))


def auf(daten: bytes, ort: str) -> bytes:
    if len(daten) < AUFSCHLAG:
        raise KryptoFehler("Die Daten sind beschädigt.")
    try:
        return AESGCM(schluessel("inhalt")).decrypt(daten[:NONCE], daten[NONCE:],
                                                    ort.encode("utf-8"))
    except InvalidTag as exc:
        raise KryptoFehler("Die Daten passen nicht zu DRIVE_SECRET.") from exc


def _b64(daten: bytes) -> str:
    return base64.urlsafe_b64encode(daten).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def marke(zweck: str, inhalt: dict[str, Any], sekunden: int) -> str:
    """Eine unterschriebene Marke mit Ablauf (Anmeldung, laufendes Hochladen)."""
    roh = _b64(json.dumps({**inhalt, "bis": int(time.time()) + sekunden},
                          separators=(",", ":")).encode("utf-8"))
    return roh + "." + _b64(hmac.digest(schluessel("marke/" + zweck), roh.encode("ascii"),
                                        "sha256"))


def marke_lesen(zweck: str, text: str) -> dict[str, Any]:
    """Der Inhalt einer Marke -- oder KryptoFehler (falsch, fremder Zweck, abgelaufen)."""
    roh, _, unterschrift = str(text or "")[:4096].partition(".")
    try:
        soll = hmac.digest(schluessel("marke/" + zweck), roh.encode("ascii"), "sha256")
        if not hmac.compare_digest(soll, _unb64(unterschrift)):
            raise KryptoFehler("Ungültige Marke.")
        inhalt = json.loads(_unb64(roh))
    except (UnicodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise KryptoFehler("Ungültige Marke.") from exc
    if not isinstance(inhalt, dict) or float(inhalt.get("bis", 0)) < time.time():
        raise KryptoFehler("Die Marke ist abgelaufen.")
    return inhalt


def passwort_hash(passwort: str, salz: bytes) -> bytes:
    return hashlib.scrypt(passwort.encode("utf-8"), salt=salz, n=2**15, r=8, p=3,
                          maxmem=128 * 1024 * 1024, dklen=32)


def gleich(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
