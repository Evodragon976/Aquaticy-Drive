"""Reicht dem Virenscanner eine grosse Datei -- ein eigener, interner Dienst bei Vercel.

Von aussen fuehrt kein Weg hierher (``vercel.json`` leitet nur zu Drive). Dazu braucht jede Anfrage
eine Marke von Drive, die nur fuer eine Datei und nur fuenf Minuten gilt. In der Marke stehen auch
die Pruefsummen: So prueft ClamAV genau die Bytes, die Drive danach aufnimmt.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Iterable
from typing import Any

from drive import ablage, krypto, speicher


def app(env: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
    speicher.oidc_merken(str(env.get("HTTP_X_VERCEL_OIDC_TOKEN", "") or ""))
    try:
        if env.get("REQUEST_METHOD") != "GET" or env.get("PATH_INFO") != "/pruefstoff":
            raise krypto.KryptoFehler("Diesen Weg gibt es nicht.")
        angaben = krypto.marke_lesen("pruefstoff", str(env.get("HTTP_X_MARKE") or ""))
        kennung, groesse = str(angaben["id"]), int(angaben["g"])
        summen = [str(s) for s in angaben["p"]]
        if not re.fullmatch(r"[0-9a-f]{24}", kennung) or len(summen) != -(-groesse // ablage.TEIL):
            raise krypto.KryptoFehler("Diese Marke passt nicht.")
    except (krypto.KryptoFehler, KeyError, TypeError, ValueError) as exc:
        print(f"[Pruefstoff] {type(exc).__name__}", file=sys.stderr, flush=True)
        start_response("403 Forbidden", [("Content-Length", "0"), ("Cache-Control", "no-store")])
        return []
    start_response("200 OK", [("Content-Type", "application/octet-stream"),
                              ("Content-Length", str(groesse)), ("Cache-Control", "no-store"),
                              ("X-Content-Type-Options", "nosniff")])
    # Was das verbraucht, hat Drive schon beim Konto gebucht (``clamav.kosten``).
    return ablage.inhalt(speicher.holen(), kennung, {"groesse": groesse, "pruef": summen})
