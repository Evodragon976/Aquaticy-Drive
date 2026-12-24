"""Welche Art Datei ist das? Endung und erste Bytes -- nie die Angabe des Browsers."""

from __future__ import annotations

import re

ARTEN: dict[str, frozenset[str]] = {
    "bild": frozenset("jpg jpeg png gif webp avif heic heif bmp tif tiff svg ico dng raw".split()),
    "video": frozenset("mp4 mov m4v webm mkv avi 3gp mpg mpeg".split()),
    "audio": frozenset("mp3 m4a aac wav ogg oga opus flac amr".split()),
    "dokument": frozenset(
        "pdf doc docx docm odt rtf txt md csv tsv xls xlsx xlsm ods ppt pptx pptm odp epub html "
        "htm json xml eml log ics pages numbers key tex yaml yml ini".split()),
}

#: Nur diese Typen zeigt der Browser selbst an. Alles andere wird immer heruntergeladen --
#: HTML und SVG koennten sonst auf unserer Adresse eigenen Code ausfuehren.
ANZEIGEN: dict[str, str] = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif",
    "webp": "image/webp", "avif": "image/avif", "bmp": "image/bmp", "pdf": "application/pdf",
    "mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/mp4", "webm": "video/webm",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "wav": "audio/wav",
    "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac",
}

#: Reiner Text. Den zeigt die Seite Zeichen fuer Zeichen an. HTML und SVG fehlen mit Absicht.
TEXT = frozenset("txt md csv tsv json xml log ics yaml yml ini tex".split())


def teile(name: str) -> tuple[str, str]:
    """Trennt die Endung ab: "Foto.jpg" -> ("Foto", ".jpg").

    Nicht jeder Punkt gehoert zu einer Endung: "Scan Nr. 5", "Version 1.2". Eine Endung ist kurz,
    hat keinen Leerraum und mindestens einen Buchstaben.
    """
    treffer = re.fullmatch(r"(.+)(\.(?=[^.]*[A-Za-z])[A-Za-z0-9_-]{1,20})", name, re.DOTALL)
    return (treffer[1], treffer[2]) if treffer else (name, "")


def endung(name: str) -> str:
    return teile(name)[1][1:].lower()


def art_von(name: str) -> str:
    ende = endung(name)
    return next((art for art, enden in ARTEN.items() if ende in enden), "andere")


def erkannt(kopf: bytes) -> str:
    """Was die ersten Bytes sagen -- "" heisst: nicht erkannt (zum Beispiel Text)."""
    if kopf[:2] == b"MZ":
        # Erst die zweite Kennung zaehlt -- ein Text, der mit "MZ" beginnt, ist kein Programm.
        stelle = int.from_bytes(kopf[60:64], "little")
        return "windows" if kopf[stelle:stelle + 4] == b"PE\x00\x00" else ""
    if kopf[:4] == b"\x7fELF":
        return "linux"
    if kopf[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
                    b"\xfe\xed\xfa\xce"):
        return "mac"
    if kopf[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and (
            0 < int.from_bytes(kopf[4:8], "big") < 30):
        return "mac"  # fuer mehrere Prozessoren. Java-Klassen beginnen genauso, dort steht mehr.
    if kopf[:8] == b"\x4c\x00\x00\x00\x01\x14\x02\x00":
        return "lnk"
    if kopf[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "ole"
    if b"%PDF-" in kopf[:1024]:
        return "pdf"
    if kopf[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if kopf[:5] == b"{\\rtf":
        return "rtf"
    if kopf[:3] == b"\xff\xd8\xff":
        return "jpg"
    if kopf[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if kopf[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if kopf[:4] == b"RIFF":
        return {b"WEBP": "webp", b"WAVE": "wav", b"AVI ": "avi"}.get(kopf[8:12], "")
    if kopf[4:8] == b"ftyp":
        marke = kopf[8:12]
        return ("avif" if marke in (b"avif", b"avis") else
                "heic" if marke in (b"heic", b"heix", b"mif1", b"hevc") else "mp4")
    if kopf[:4] == b"\x1aE\xdf\xa3":
        return "webm"
    if kopf[:4] == b"OggS":
        return "ogg"
    if kopf[:4] == b"fLaC":
        return "flac"
    if kopf[:3] == b"ID3" or (len(kopf) > 1 and kopf[0] == 0xFF and kopf[1] & 0xE6 == 0xE2):
        return "mp3"
    # Auch "BMW zur Werkstatt" beginnt mit "BM": Erst die Groesse des Bildkopfs entscheidet.
    if kopf[:2] == b"BM" and (
            int.from_bytes(kopf[14:18], "little") in (12, 40, 52, 56, 64, 108, 124)):
        return "bmp"
    if kopf[:4] == b"Rar!":
        return "rar"
    if kopf[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    if kopf[:2] == b"\x1f\x8b":
        return "gz"
    if kopf[:3] == b"BZh" and kopf[4:10] == b"1AY&SY":
        return "bz2"
    if kopf[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if kopf[257:262] == b"ustar":
        return "tar"
    if kopf[:4] == b"\x28\xb5\x2f\xfd":
        return "zst"
    if kopf[:8] == b"MSCF\x00\x00\x00\x00":
        return "cab"
    if kopf[7:14] == b"**ACE**":
        return "ace"
    if kopf[:16] == b"\xe4\x52\x5c\x7b\x8c\xd8\xa7\x4d\xae\xb1\x53\x78\xd0\x29\x96\xd3":
        return "onenote"
    return ""


#: Bilder heissen oft falsch: Viele ".jpg" aus dem Netz sind WebP oder PNG. Das ist harmlos -- der
#: Browser bekommt den Typ, der zum Inhalt passt.
BILDER = frozenset({"jpg", "jpeg", "png", "gif", "webp", "avif", "bmp", "heic", "heif"})

#: Endungen, die zu einem erkannten Inhalt passen (nur wo die Oberflaeche anzeigt).
_PASST = {
    "pdf": {"pdf"}, "mp4": {"mp4"}, "m4v": {"mp4"},
    "mov": {"mp4"}, "webm": {"webm"}, "mp3": {"mp3"}, "m4a": {"mp4"}, "aac": {"mp3", ""},
    "wav": {"wav"}, "ogg": {"ogg"}, "oga": {"ogg"}, "opus": {"ogg"}, "flac": {"flac"},
}


def mime_von(name: str, kopf: bytes) -> str:
    """Der Typ zum Anzeigen -- nur wenn Endung *und* Inhalt passen, sonst nur Herunterladen."""
    ende, inhalt = endung(name), erkannt(kopf)
    if ende in BILDER and inhalt in BILDER:
        return ANZEIGEN.get(inhalt, "application/octet-stream")
    if ende in _PASST and inhalt in _PASST[ende]:
        return ANZEIGEN[ende]
    return "application/octet-stream"


def ansehen_als(name: str, mime: str) -> str:
    """Wie ein Browser die Datei zeigen kann: bild, video, audio, pdf, text -- oder "" (gar nicht).

    *mime* stammt aus ``mime_von``, passt also zum Inhalt.
    """
    if mime in ANZEIGEN.values():
        art = mime.partition("/")[0]
        return {"image": "bild", "application": "pdf"}.get(art, art)
    return "text" if endung(name) in TEXT else ""
