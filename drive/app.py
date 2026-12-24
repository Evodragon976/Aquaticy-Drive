"""Der Einstieg: Seite und API als WSGI-Anwendung (Vercel und am eigenen Rechner).

Jede Anfrage unter ``/api/`` braucht die Anmeldung -- bis auf die in ``OFFEN``: Konto anlegen,
Anmelden, geteilte Links, Teile eines Uploads (unterschriebene Marke) und das taegliche Aufraeumen
(eigenes Geheimnis). Alles, was etwas aendert, braucht ausserdem den Kopf ``X-Drive`` und die
eigene Herkunft -- eine fremde Seite kann so nichts ausloesen.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from functools import lru_cache
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from drive import __version__, ablage, assistent, konto, krypto, links, speicher
from drive.gemeinsam import Fehler, Stand, adresse
from drive.haushalt import Aufgebraucht

Umgebung = dict[str, Any]
Start = Callable[..., Any]

WEB = Path(__file__).with_name("web")
SEITEN = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/t": ("teilen.html", "text/html; charset=utf-8"),
    "/teilen.js": ("teilen.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/gemeinsam.js": ("gemeinsam.js", "text/javascript; charset=utf-8"),
    "/farbe.js": ("farbe.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/logo.png": ("logo.png", "image/png"),
    "/favicon.ico": ("favicon-32.png", "image/png"),
    "/favicon-32.png": ("favicon-32.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
       "media-src 'self' blob:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
SCHUTZ = [
    ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"), ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    ("Strict-Transport-Security", "max-age=31536000"),
]
MAX_JSON = 512 * 1024
#: So viele Teile bekommt ein Browser beim Abspielen hoechstens je Anfrage. Er fragt nach "allem ab
#: hier" und bricht beim naechsten Sprung ab. Vercel sagt Python davon aber nichts (das gibt es nur
#: fuer Node.js): Drive lieferte dann jedes Mal den ganzen Rest, fuer niemanden.
HAPPEN = 2
_ID = re.compile(r"[0-9a-f]{24}")


class Anfrage:
    def __init__(self, env: Umgebung) -> None:
        self.env = env
        self.methode = str(env.get("REQUEST_METHOD", "GET")).upper()
        self.pfad = str(env.get("PATH_INFO") or "/")
        self.fragen = {k: v[0] for k, v in parse_qs(str(env.get("QUERY_STRING", ""))).items()}
        #: Wer angemeldet ist und dessen Verzeichnis -- setzt erst ``_api`` nach der Pruefung.
        self.konto = ""
        self.stand: Stand = {}

    def kopf(self, name: str) -> str:
        return str(self.env.get("HTTP_" + name.upper().replace("-", "_"), "") or "")

    @property
    def ip(self) -> str:
        """Die Adresse des Besuchers. ``x-real-ip`` setzt Vercel selbst."""
        if os.environ.get("VERCEL"):
            return self.kopf("x-real-ip") or "unbekannt"
        return str(self.env.get("REMOTE_ADDR") or "unbekannt")

    @property
    def keks(self) -> str:
        # Nicht mit SimpleCookie: Das hoert beim ersten fremden Cookie auf, den es nicht versteht,
        # und man bliebe trotz richtigem Passwort abgemeldet.
        paare = (teil.partition("=") for teil in self.kopf("cookie").split(";"))
        return next((wert.strip() for name, _, wert in paare if name.strip() == konto.KEKS), "")

    def koerper(self, grenze: int) -> bytes:
        try:
            laenge = int(self.env.get("CONTENT_LENGTH") or 0)
        except ValueError:
            laenge = -1
        if laenge < 0 or laenge > grenze:
            raise Fehler("Die Anfrage ist zu groß.", 413)
        daten: bytes = self.env["wsgi.input"].read(laenge) if laenge else b""
        return daten

    def json(self) -> dict[str, Any]:
        try:
            wert = _ohne_halbe(json.loads(self.koerper(MAX_JSON) or b"{}"))
        except (ValueError, RecursionError) as exc:
            raise Fehler("Die Anfrage ist unlesbar.") from exc
        if not isinstance(wert, dict):
            raise Fehler("Die Anfrage ist unlesbar.")
        return wert


def _ohne_halbe(wert: Any) -> Any:
    """Laesst halbe Emojis weg. Sie entstehen, wenn ein Geraet einen Namen mitten im Zeichen
    kuerzt, und lassen sich weder speichern noch verschluesseln."""
    if isinstance(wert, str):
        return wert.encode("utf-8", "ignore").decode("utf-8")
    if isinstance(wert, list):
        return [_ohne_halbe(w) for w in wert]
    if isinstance(wert, dict):
        return {_ohne_halbe(k): _ohne_halbe(w) for k, w in wert.items()}
    return wert


class Antwort:
    def __init__(self, status: int, kopf: list[tuple[str, str]],
                 inhalt: Iterable[bytes] = ()) -> None:
        self.status, self.kopf, self.inhalt = status, kopf, inhalt


def _json(daten: Any, status: int = 200, *mehr: tuple[str, str]) -> Antwort:
    # "replace": Halbe Zeichen aus einer fremden Datei sollen nicht die ganze Antwort verhindern.
    roh = json.dumps(daten, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")
    return Antwort(status, [("Content-Type", "application/json; charset=utf-8"),
                            ("Cache-Control", "no-store"), ("Content-Length", str(len(roh))),
                            *mehr], [roh])


def _keks(marke: str) -> tuple[str, str]:
    alter = konto.SITZUNG if marke else 0
    return ("Set-Cookie", f"{konto.KEKS}={marke}; Path=/; Max-Age={alter}; Secure; HttpOnly; "
                          "SameSite=Strict")


# -- Seite ----------------------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _seite(datei: str) -> tuple[bytes, str]:
    roh = (WEB / datei).read_bytes()
    if datei in ("index.html", "teilen.html", "sw.js"):
        roh = roh.replace(b"__VERSION__", __version__.encode("ascii"))
    return roh, '"' + hashlib.sha256(roh).hexdigest()[:20] + '"'


def _statisch(anfrage: Anfrage) -> Antwort:
    if anfrage.methode not in ("GET", "HEAD"):
        raise Fehler("Das geht hier nicht.", 405)
    datei, typ = SEITEN[anfrage.pfad]
    roh, marke = _seite(datei)
    kopf = [("Content-Type", typ), ("ETag", marke),
            ("Cache-Control", "public, max-age=0, must-revalidate"),
            ("Content-Security-Policy", CSP)]
    if anfrage.kopf("if-none-match").removeprefix("W/") == marke:
        return Antwort(304, kopf)
    return Antwort(200, [*kopf, ("Content-Length", str(len(roh)))], [roh])


# -- API ------------------------------------------------------------------------------------------

def _status(anfrage: Anfrage) -> Antwort:
    return _json({"version": __version__, "adresse": adresse(),
                  "angemeldet": konto.angemeldet(anfrage.keks) is not None})


def _registrieren(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    marke = konto.registrieren(d.get("name"), d.get("passwort"), anfrage.ip)
    return _json({"ok": True}, 200, _keks(marke))


def _anmelden(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    marke = konto.anmelden(d.get("name"), d.get("passwort"), anfrage.ip)
    return _json({"ok": True}, 200, _keks(marke))


def _aufraeumen(anfrage: Anfrage) -> Antwort:
    soll = os.environ.get("CRON_SECRET", "").strip()
    if len(soll) < 16 or not krypto.gleich(anfrage.kopf("authorization"), f"Bearer {soll}"):
        raise Fehler("Das geht hier nicht.", 401)
    return _json(ablage.aufraeumen_taeglich())


def _abmelden(anfrage: Anfrage) -> Antwort:
    if anfrage.json().get("ueberall"):
        konto.ueberall_abmelden(anfrage.konto)
    return _json({"ok": True}, 200, _keks(""))


def _passwort(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    marke = konto.passwort_aendern(anfrage.konto, d.get("alt"), d.get("neu"), anfrage.ip)
    return _json({"ok": True}, 200, _keks(marke))


def _konto_loeschen(anfrage: Anfrage) -> Antwort:
    konto.loeschen(anfrage.konto, anfrage.json().get("passwort"), anfrage.ip)
    return _json({"ok": True}, 200, _keks(""))


def _liste(anfrage: Anfrage) -> Antwort:
    """``?still=17``: Die App schaut nur nebenbei nach. Hat sie Stand 17 schon, reicht das."""
    still = anfrage.fragen.get("still", "")
    nr = ablage.nummer(anfrage.stand)
    if re.fullmatch(r"\d{1,12}", still) and nr <= int(still):
        return _json({"nr": nr})
    return _json({**ablage.ansicht(anfrage.stand), "adresse": adresse(),
                  "links": links.ansicht(anfrage.konto, anfrage.stand)})


def _start(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    return _json(ablage.hochladen_start(anfrage.konto, d.get("name"), d.get("groesse"),
                                        d.get("ordner")))


def _teil(anfrage: Anfrage) -> Antwort:
    nummer = anfrage.fragen.get("n", "")
    if not re.fullmatch(r"\d{1,3}", nummer):
        raise Fehler("Dieser Teil passt nicht zur Datei.")
    ablage.hochladen_teil(anfrage.kopf("x-marke"), int(nummer), anfrage.koerper(ablage.TEIL))
    return _json({"ok": True})


def _fertig(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    return _json(ablage.hochladen_fertig(anfrage.konto, str(d.get("marke") or ""), d.get("bild")))


def _abbruch(anfrage: Anfrage) -> Antwort:
    ablage.hochladen_abbruch(anfrage.konto, str(anfrage.json().get("marke") or ""))
    return _json({"ok": True})


def _dateien(anfrage: Anfrage) -> Antwort:
    d, wer = anfrage.json(), anfrage.konto
    tat, ids = d.get("tat"), d.get("ids")
    if tat == "loeschen":
        return _json({"anzahl": ablage.loeschen(wer, ids)})
    if tat == "verschieben":
        ablage.verschieben(wer, ids, d.get("ordner"))
    elif tat == "favorit":
        ablage.favorit(wer, ids, d.get("an") is True)
    elif tat == "umbenennen":
        return _json({"name": ablage.umbenennen(wer, d.get("id"), d.get("name"))})
    else:
        raise Fehler("Das kenne ich nicht.")
    return _json({"ok": True})


def _ordner(anfrage: Anfrage) -> Antwort:
    d, wer = anfrage.json(), anfrage.konto
    tat = d.get("tat")
    if tat == "neu":
        return _json({"id": ablage.ordner_anlegen(wer, d.get("name"), d.get("in"))})
    if tat == "umbenennen":
        ablage.ordner_umbenennen(wer, d.get("id"), d.get("name"))
        return _json({"ok": True})
    if tat == "loeschen":
        return _json({"anzahl": ablage.ordner_loeschen(wer, d.get("id"))})
    raise Fehler("Das kenne ich nicht.")


def _frist(anfrage: Anfrage) -> Antwort:
    ablage.frist_setzen(anfrage.konto, anfrage.json().get("tage"))
    return _json({"ok": True})


def _kennung(wert: Any) -> str:
    kennung = str(wert or "")
    if not _ID.fullmatch(kennung):
        raise Fehler("Diese Datei gibt es nicht mehr.", 404)
    return kennung


def _pruefen(anfrage: Anfrage) -> Antwort:
    return _json(ablage.nachpruefen(anfrage.konto, _kennung(anfrage.json().get("id"))))


def _teilen(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    if d.get("tat") == "neu":
        return _json({"marke": links.anlegen(anfrage.konto, d.get("ids"), d.get("tage"),
                                             d.get("mal"), d.get("passwort"))})
    if d.get("tat") == "loeschen":
        links.loeschen(anfrage.konto, d.get("id"))
        return _json({"ok": True})
    raise Fehler("Das kenne ich nicht.")


#: Zuletzt geoeffnete Dokumente: Wer mehrere Fragen stellt, wartet nur beim ersten Mal, und die
#: Datei muss nicht jedes Mal neu aus dem Speicher kommen.
_DOKUMENTE: OrderedDict[tuple[str, str], tuple[float, Any]] = OrderedDict()
_SPERRE = threading.Lock()


def _dokument(wer: str, kennung: str, datei: dict[str, Any]) -> Any:
    from drive import lesen

    # Der Inhalt einer Datei aendert sich nie. Wer sie sehen darf, hat ``_lesen`` schon geprueft.
    schluessel = (kennung, datei["name"].rpartition(".")[2])
    with _SPERRE:
        seit, dok = _DOKUMENTE.get(schluessel, (0.0, None))
    if dok is None or time.monotonic() - seit > 600:
        try:
            dok = lesen.oeffnen(datei["name"], ablage.ganz(wer, kennung, datei))
        except lesen.NichtLesbar as exc:
            dok = str(exc)
    with _SPERRE:
        _DOKUMENTE[schluessel] = (time.monotonic(), dok)
        _DOKUMENTE.move_to_end(schluessel)
        while len(_DOKUMENTE) > 4:
            _DOKUMENTE.popitem(last=False)
    if isinstance(dok, str):
        raise lesen.NichtLesbar(dok)
    return dok


def _lesen(anfrage: Anfrage) -> Antwort:
    from drive import lesen

    d = anfrage.json()
    kennung = _kennung(d.get("id"))
    datei = ablage.datei_holen(anfrage.konto, kennung)
    try:
        dok = _dokument(anfrage.konto, kennung, datei)
    except lesen.NichtLesbar as exc:
        return _json({"bloecke": [{"art": "hinweis", "text": str(exc)}]})
    if d.get("was") == "text":
        abschnitte = [{"titel": k, "text": t} for k, t in dok.abschnitte if t.strip()]
        zeichen, gekuerzt = 0, []
        for a in abschnitte:
            if zeichen > 300_000:
                break
            gekuerzt.append({**a, "text": a["text"][:300_000 - zeichen]})
            zeichen += len(a["text"])
        return _json({"abschnitte": gekuerzt, "hinweis": dok.hinweis})
    modell = "max" if d.get("modell") == "max" else "standard"
    frage = " ".join(str(d.get("frage") or "").split())[:500]
    if frage:
        return _json(assistent.antworten(dok, modell, frage))
    return _json(assistent.zusammenfassen(datei["name"], dok, modell, int(datei["groesse"])))


def _bereich(text: str, groesse: int) -> tuple[int, int] | None:
    """``bytes=0-499`` -> (0, 499). None: ganze Datei. Mehrere Bereiche gibt es nicht."""
    treffer = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", text.strip())
    if not treffer or treffer.groups() == ("", ""):
        return None
    if treffer[1]:
        von = int(treffer[1])
        bis = min(int(treffer[2]) if treffer[2] else groesse - 1, groesse - 1)
    else:  # die letzten n Byte -- "bytes=-0" sind keine
        von, bis = max(0, groesse - int(treffer[2])), groesse - 1
    if von >= groesse or bis < von:
        raise Fehler("Diesen Bereich gibt es nicht.", 416)
    return von, bis


def _datei(anfrage: Anfrage, kennung: str) -> Antwort:
    datei = ablage.datei_holen(anfrage.konto, kennung)
    if datei["schutz"]["stufe"] != "sauber" and "trotzdem" not in anfrage.fragen:
        raise Fehler("Ai-guard rät zur Vorsicht. Bestätige das Herunterladen in der App.", 409)
    zeigen = "zeigen" in anfrage.fragen and datei["mime"] != "application/octet-stream"
    return _ausliefern(anfrage, anfrage.konto, kennung, datei, zeigen)


def _ausliefern(anfrage: Anfrage, wer: str, kennung: str, datei: dict[str, Any], zeigen: bool,
                karte: Callable[[int], None] = lambda menge: None) -> Antwort:
    groesse = int(datei["groesse"])
    # Einen Bereich gibt es nur bei GET (RFC 9110, 14.2).
    gefragt = anfrage.kopf("range") if anfrage.methode == "GET" else ""
    bereich = _bereich(gefragt, groesse)
    von, bis = bereich or (0, groesse - 1)
    if bereich and zeigen and gefragt.rstrip().endswith("-"):
        # Weniger zu schicken ist erlaubt (15.3.7), der Browser fragt dann weiter. Nennt er selbst
        # ein Ende, bekommt er genau das: Safari spielt sonst nicht.
        bis = min(bis, (von // ablage.TEIL + HAPPEN) * ablage.TEIL - 1)
    einfach = re.sub(r"[^A-Za-z0-9._ -]", "_", datei["name"])
    kopf = [
        ("Content-Type", datei["mime"] if zeigen else "application/octet-stream"),
        ("Content-Disposition", f"{'inline' if zeigen else 'attachment'}; "
                                f"filename=\"{einfach}\"; "
                                f"filename*=UTF-8''{quote(datei['name'], safe='')}"),
        ("Content-Length", str(bis - von + 1)), ("Accept-Ranges", "bytes"),
        ("Cache-Control", "private, no-store"),
    ]
    # Der PDF-Betrachter von Chrome startet mit einer so strengen Regel nicht.
    if datei["mime"] != "application/pdf" or not zeigen:
        kopf.append(("Content-Security-Policy", "default-src 'none'; img-src 'self'; media-src "
                                                "'self'; style-src 'unsafe-inline'; sandbox"))
    if bereich:
        kopf.append(("Content-Range", f"bytes {von}-{bis}/{groesse}"))
    if anfrage.methode == "HEAD":
        return Antwort(200, kopf)
    return Antwort(206 if bereich else 200, kopf, _still_enden(ablage.liefern(
        wer, kennung, datei, von, bis, stueckweise=bool(bereich), karte=karte)))


def _still_enden(stuecke: Iterable[bytes]) -> Iterable[bytes]:
    """Geht die Menge mitten in einem Video aus, laesst sich nichts mehr melden: Die Antwort laeuft
    ja schon. Sie endet, das Geraet fragt nach dem Rest und bekommt dann den Grund."""
    with contextlib.suppress(Fehler):
        yield from stuecke


def _vorschau(anfrage: Anfrage, kennung: str) -> Antwort:
    return _bild(anfrage.konto, kennung, ablage.datei_holen(anfrage.konto, kennung))


def _bild(wer: str, kennung: str, datei: dict[str, Any]) -> Antwort:
    bild = ablage.vorschau(wer, kennung, datei)
    if not bild:
        raise Fehler("Dazu gibt es kein Bild.", 404)
    typ = "image/webp" if bild[:4] == b"RIFF" else "image/jpeg"
    return Antwort(200, [("Content-Type", typ), ("Content-Length", str(len(bild))),
                         ("Cache-Control", "private, max-age=31536000, immutable")], [bild])


def _geteilt(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    return _json(links.oeffnen(d.get("marke"), d.get("passwort"), d.get("ausweis"), anfrage.ip))


def _geteilt_holen(anfrage: Anfrage) -> Antwort:
    d = anfrage.json()
    laden, ansehen = links.holen(d.get("marke"), d.get("nr"), d.get("ausweis"), anfrage.ip)
    return _json({"weg": "/api/geteilt/datei/" + laden,
                  "ansehen": "/api/geteilt/ansehen/" + ansehen if ansehen else ""})


def _geteilte_datei(anfrage: Anfrage, was: str, karte: str) -> Antwort:
    zweck = "link" + was
    try:
        wer, kennung, datei = links.einloesen(zweck, karte, anfrage.ip)
        if was == "bild":
            return _bild(wer, kennung, datei)
        # Reiner Text hat keinen Typ zum Anzeigen. Den liest die Seite selbst ein.
        zeigen = was == "ansehen" and datei["mime"] != "application/octet-stream"
        return _ausliefern(anfrage, wer, kennung, datei, zeigen, lambda menge: links.geholt(
            zweck, karte, menge, int(datei["groesse"])))
    except Aufgebraucht as exc:
        raise Fehler(links.PAUSE, 503) from exc


#: Alles, was ohne Anmeldung geht. ``tests/test_seite.py`` haelt diese Liste fest.
OFFEN: dict[tuple[str, str], Callable[[Anfrage], Antwort]] = {
    ("GET", "/api/status"): _status,
    ("POST", "/api/registrieren"): _registrieren,
    ("POST", "/api/anmelden"): _anmelden,
    ("GET", "/api/aufraeumen"): _aufraeumen,
    ("PUT", "/api/hochladen/teil"): _teil,
    ("POST", "/api/geteilt"): _geteilt,
    ("POST", "/api/geteilt/holen"): _geteilt_holen,
}
GESCHUETZT: dict[tuple[str, str], Callable[[Anfrage], Antwort]] = {
    ("GET", "/api/liste"): _liste,
    ("POST", "/api/abmelden"): _abmelden,
    ("POST", "/api/passwort"): _passwort,
    ("POST", "/api/konto/loeschen"): _konto_loeschen,
    ("POST", "/api/hochladen/start"): _start,
    ("POST", "/api/hochladen/fertig"): _fertig,
    ("POST", "/api/hochladen/abbruch"): _abbruch,
    ("POST", "/api/dateien"): _dateien,
    ("POST", "/api/ordner"): _ordner,
    ("POST", "/api/frist"): _frist,
    ("POST", "/api/lesen"): _lesen,
    ("POST", "/api/pruefen"): _pruefen,
    ("POST", "/api/teilen"): _teilen,
}


def _herkunft_pruefen(anfrage: Anfrage) -> None:
    herkunft = anfrage.kopf("origin")
    try:
        eigene = not herkunft or urlsplit(herkunft).netloc == anfrage.kopf("host")
    except ValueError:  # "http://[" ist keine Adresse
        eigene = False
    if anfrage.kopf("x-drive") != "1" or not eigene:
        raise Fehler("Diese Anfrage kommt nicht aus der App.", 403)


def _api(anfrage: Anfrage) -> Antwort:
    if anfrage.methode not in ("GET", "HEAD"):
        _herkunft_pruefen(anfrage)
    weg = (anfrage.methode, anfrage.pfad)
    if weg in OFFEN:
        return OFFEN[weg](anfrage)
    geteilt = re.fullmatch(r"/api/geteilt/(datei|ansehen|bild)/([\w.-]{20,1500})", anfrage.pfad,
                           re.ASCII)
    if geteilt and anfrage.methode in ("GET", "HEAD"):
        return _geteilte_datei(anfrage, geteilt[1], geteilt[2])
    wie = "nebenbei" if "still" in anfrage.fragen else "frisch"
    gefunden = konto.angemeldet(anfrage.keks, wie if weg == ("GET", "/api/liste") else "")
    if gefunden is None:
        raise Fehler("Melde dich zuerst an.", 401)
    anfrage.konto, anfrage.stand = gefunden
    if weg in GESCHUETZT:
        return GESCHUETZT[weg](anfrage)
    treffer = re.fullmatch(r"/api/(datei|vorschau)/([0-9a-f]{24})", anfrage.pfad)
    if treffer and anfrage.methode in ("GET", "HEAD"):
        return (_datei if treffer[1] == "datei" else _vorschau)(anfrage, treffer[2])
    raise Fehler("Das gibt es hier nicht.", 404)


def _behandeln(anfrage: Anfrage) -> Antwort:
    try:
        if anfrage.pfad in SEITEN:
            return _statisch(anfrage)
        if anfrage.pfad.startswith("/api/"):
            return _api(anfrage)
        raise Fehler("Diese Seite gibt es nicht.", 404)
    except Fehler as exc:
        return _json({"fehler": str(exc)}, exc.status)
    except (speicher.SpeicherFehler, krypto.KryptoFehler) as exc:
        print(f"[Drive] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return _json({"fehler": "Der Speicher antwortet gerade nicht richtig. Versuch es gleich "
                                "noch einmal."}, 502)
    except Exception as exc:  # nie eine Ablaufverfolgung an den Browser
        print(f"[Drive] {type(exc).__name__} bei {anfrage.methode} {anfrage.pfad[:40]}",
              file=sys.stderr, flush=True)
        return _json({"fehler": "Da ist etwas schiefgegangen. Versuch es noch einmal."}, 500)


def app(env: Umgebung, start_response: Start) -> Iterable[bytes]:
    speicher.oidc_merken(str(env.get("HTTP_X_VERCEL_OIDC_TOKEN", "") or ""))
    antwort = _behandeln(Anfrage(env))
    start_response(f"{antwort.status} {HTTPStatus(antwort.status).phrase}",
                   [*SCHUTZ, *antwort.kopf])
    return antwort.inhalt
