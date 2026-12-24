"""Aquaticy Standard und Aquaticy Max lesen eine Datei und sagen, worum es geht.

Beide sind keine Sprachmodelle: Sie waehlen Saetze aus der Datei und ordnen sie. Standard
antwortet kurz. Max liest genauer: mehr Saetze, Abschnitte, Termine, Betraege, Kontakte und was
zu tun ist. Die Antwort kommt in Bloecken; die Oberflaeche setzt sie nur als Text ein.
"""

from __future__ import annotations

import re
from typing import Any

from drive import schreiber
from drive.lesen import Dokument, groesse_text

Block = dict[str, Any]

_ARTEN: tuple[tuple[str, str], ...] = (
    ("eine Rechnung", r"rechnungs(?:nummer|datum|betrag)|\binvoice\b|zahlbar (?:bis|inner)"),
    ("eine Mahnung", r"\bmahnung|zahlungserinnerung|mahngebühr"),
    ("ein Kontoauszug", r"kontoauszug|kontostand (?:am|vom)|valuta"),
    ("ein Mietvertrag", r"mietvertrag|vermieter.{0,400}mieter|kaltmiete"),
    ("ein Arbeitsvertrag", r"arbeitsvertrag|arbeitgeber.{0,400}arbeitnehmer"),
    ("ein Vertrag", r"\bvertragspartner|dieser vertrag|vertragsgegenstand|\bagreement\b"),
    ("eine Kündigung", r"hiermit kündige|kündigung (?:zum|des)|fristgerecht"),
    ("ein Bescheid", r"\bbescheid\b.{0,2000}(?:widerspruch|rechtsbehelf)|rechtsbehelfsbelehrung"),
    ("eine Bewerbung", r"bewerbung (?:als|um)|bewerbe ich mich|lebenslauf|curriculum vitae"),
    ("ein Zeugnis", r"\bzeugnis\b|notendurchschnitt|versetzt in"),
    ("ein Protokoll", r"\bprotokoll\b.{0,600}(?:teilnehmer|anwesend|tagesordnung)|tagesordnung"),
    ("ein Rezept zum Kochen", r"\bzutaten\b.{0,1500}(?:zubereitung|ofen|minuten)"),
    ("ein Arztbrief oder Befund", r"\bbefund\b|diagnose[n:]|anamnese"),
    ("eine Anleitung", r"bedienungsanleitung|gebrauchsanweisung|user manual|schritt 1\b"),
    ("eine wissenschaftliche Arbeit", r"\babstract\b.{0,6000}references|literaturverzeichnis"),
    ("eine Einladung", r"laden (?:wir|ich) (?:dich|sie|euch).{0,40}ein|\beinladung\b"),
    ("ein Ticket oder eine Buchung", r"buchungs(?:nummer|code)|boarding|\bfahrkarte|\be-?ticket"),
)
_MONATE = ("januar|februar|märz|maerz|april|mai|juni|juli|august|september|oktober|november|"
           "dezember|january|february|march|may|june|july|october|december")
_DATUM = re.compile(
    rf"\b(?:\d{{1,2}}\.\s?\d{{1,2}}\.\s?(?:\d{{4}}|\d{{2}})\b|\d{{4}}-\d{{2}}-\d{{2}}\b|"
    rf"\d{{1,2}}\.?\s(?:{_MONATE})(?:\s\d{{4}})?\b)", re.IGNORECASE)
_BETRAG = re.compile(
    r"(?:(?:€|EUR|\$|USD|CHF|£)\s?\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?(?!\d)|"
    r"(?<![\d.,])\d{1,3}(?:[.\s]\d{3})*(?:,\d{1,2})?\s?(?:€|EUR\b|Euro\b|CHF\b)|"
    r"(?<![\d.,])\d{4,9}(?:,\d{1,2})?\s?(?:€|EUR\b|Euro\b|CHF\b))")
_MAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TELEFON = re.compile(r"(?:Tel(?:efon)?|Fon|Mobil|Handy|Phone)\.?:?\s*(\+?[\d][\d\s/()-]{5,20}\d)",
                      re.IGNORECASE)
_LINK = re.compile(r"\bhttps?://[^\s<>\"')\]]{4,200}")
_TUN = re.compile(
    r"\bbitte\b|\bspätestens\b|\bbis zum\b|\bfrist\b|\bmüssen sie\b|\bmusst du\b|\bzu zahlen\b|"
    r"\büberweisen\b|\beinreichen\b|\bwiderspruch\b|\bunterschr\w+|\bsenden sie\b|\bdeadline\b|"
    r"\bplease\b|\bmust\b|\bno later than\b", re.IGNORECASE)


def _dauer(woerter: int) -> str:
    minuten = max(1, round(woerter / 200))
    return "etwa 1 Minute" if minuten == 1 else f"etwa {minuten} Minuten"


def _zahl(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def sorte(text: str) -> str:
    """"eine Rechnung", "ein Vertrag" ... -- nur bei klaren Woertern, sonst leer."""
    anfang = text[:12_000].lower()
    return next((was for was, muster in _ARTEN if re.search(muster, anfang, re.DOTALL)), "")


def _wo(dok: Dokument, satz: str) -> str:
    """"Seite 3" -- wo der Satz steht (nur wenn es mehrere Abschnitte gibt)."""
    if len(dok.abschnitte) < 2:
        return ""
    probe = " ".join(satz.split())[:60]
    return next((k for k, t in dok.abschnitte if k and probe in " ".join(t.split())), "")


def _saetze(dok: Dokument, saetze: list[str]) -> list[dict[str, str]]:
    return [{"text": s, "wo": _wo(dok, s)} for s in saetze]


def zusammenfassen(name: str, dok: Dokument, modell: str, groesse: int) -> dict[str, Any]:
    """Worum geht es in der Datei?"""
    genau = modell == "max"
    text = dok.text
    fliess = "" if dok.tabelle else _alles(dok)
    anzahl = len(re.findall(r"\w+", text))
    bloecke: list[Block] = []
    was = sorte(text) if not dok.tabelle else ""
    kopf = f"Das ist {'wahrscheinlich ' + was if was else _artikel(dok.was)}"
    if was:
        kopf += f" ({dok.was})"
    bloecke.append({"art": "satz", "text": kopf + "."})
    kern = schreiber.kernsaetze(fliess, 7 if genau else 3, max_zeichen=2600 if genau else 900)
    if kern:
        bloecke.append({"art": "saetze", "titel": "Darum geht es", "saetze": _saetze(dok, kern)})
    elif fliess.strip() and not dok.tabelle:
        zeilen = [z for z in fliess.split("\n") if z.strip()]
        bloecke.append({"art": "liste", "titel": "Das steht drin",
                        "punkte": [schreiber.kuerzen(z, 180) for z in zeilen[:12 if genau else 6]]})
    if dok.tabelle:
        bloecke += _tabellen(dok, genau)
    if genau and fliess:
        bloecke += _genauer(dok, fliess, kern)
    stichwoerter = schreiber.schluesselwoerter(fliess, 10 if genau else 5) if anzahl > 60 else []
    if stichwoerter:
        bloecke.append({"art": "worte", "titel": "Stichwörter", "worte": stichwoerter})
    fakten = [*dok.fakten]
    if anzahl > 20:
        fakten += [("Wörter", _zahl(anzahl)), ("Lesezeit", _dauer(anzahl))]
    if not any(k == "Größe" for k, _ in fakten):
        fakten.append(("Größe", groesse_text(groesse)))
    bloecke.append({"art": "fakten", "titel": "Auf einen Blick", "fakten": fakten})
    hinweis = dok.hinweis or _nur_anfang(dok)
    if hinweis:
        bloecke.append({"art": "hinweis", "text": hinweis})
    return {"modell": "max" if genau else "standard", "bloecke": bloecke}


#: So viel liest Aquaticy hoechstens: rund 1.500 Seiten. Bei einem Protokoll mit 20 MB rechnete es
#: sonst minutenlang, und alle anderen warteten mit.
MAX_GELESEN = 3_000_000


def _alles(dok: Dokument) -> str:
    return "\n".join(t for _, t in dok.abschnitte)[:MAX_GELESEN]


def _nur_anfang(dok: Dokument) -> str:
    zeichen = 0 if dok.tabelle else sum(len(t) for _, t in dok.abschnitte)
    return ("Die Datei ist sehr lang. Gelesen habe ich nur den Anfang, rund 1.500 Seiten."
            if zeichen > MAX_GELESEN else "")


def _artikel(was: str) -> str:
    if was.startswith("Daten "):  # „Daten (JSON)“ hat keinen Artikel.
        return "eine Datei mit " + was
    vorn = {"PDF": "eine", "Präsentation": "eine", "Textdatei": "eine", "Tabelle": "eine",
            "Excel-Tabelle": "eine", "E-Mail": "eine", "Webseite": "eine"}.get(
                was.split(" ")[0], "ein")
    return f"{vorn} {was}"


def _genauer(dok: Dokument, text: str, kern: list[str]) -> list[Block]:
    """Was nur Max zeigt."""
    bloecke: list[Block] = []
    alle = schreiber.saetze(text, kurz=20, lang=420)
    zu_tun = [s for s in alle if _TUN.search(s) and (_DATUM.search(s) or _BETRAG.search(s)
                                                    or re.search(r"(?i)\bbitte\b|please", s))][:5]
    if zu_tun:
        bloecke.append({"art": "saetze", "titel": "Das ist zu tun", "saetze": _saetze(dok, zu_tun)})
    abschnitte = [(k, t) for k, t in dok.abschnitte
                  if k and len(t) > 200 and not re.match(r"(?:Seite|Kapitel) \d+$", k)]
    if len(abschnitte) >= 2:
        punkte = []
        for k, t in abschnitte[:12]:
            satz = schreiber.kernsaetze(t, 1)
            if satz:
                punkte.append({"text": schreiber.kuerzen(satz[0], 260), "wo": k})
        if punkte:
            bloecke.append({"art": "saetze", "titel": "Abschnitt für Abschnitt", "saetze": punkte})
    termine = _mit_umfeld(alle, _DATUM, 6)
    if termine:
        bloecke.append({"art": "paare", "titel": "Termine und Daten", "paare": termine})
    betraege = _mit_umfeld(alle or text.split("\n"), _BETRAG, 8)
    if betraege:
        bloecke.append({"art": "paare", "titel": "Beträge", "paare": betraege})
    kontakte = list(dict.fromkeys([*_MAIL.findall(text)[:5], *_TELEFON.findall(text)[:5],
                                   *(x.rstrip(".,;") for x in _LINK.findall(text)[:5])]))
    if kontakte:
        bloecke.append({"art": "liste", "titel": "Kontakte und Links", "punkte": kontakte[:10]})
    return bloecke


def _mit_umfeld(saetze: list[str], muster: re.Pattern[str], anzahl: int) -> list[list[str]]:
    """Fundstelle und der Satz dazu -- jede Fundstelle nur einmal."""
    ergebnis: list[list[str]] = []
    gesehen: set[str] = set()
    for satz in saetze:
        for treffer in muster.finditer(satz):
            fund = " ".join(treffer.group().split())
            if fund.lower() in gesehen:
                continue
            gesehen.add(fund.lower())
            von = max(0, treffer.start() - 90)
            umfeld = satz[von:treffer.end() + 70].strip()
            if von:
                umfeld = "… " + umfeld.split(" ", 1)[-1]
            if treffer.end() + 70 < len(satz):
                umfeld = umfeld.rsplit(" ", 1)[0] + " …"
            ergebnis.append([fund, umfeld])
            if len(ergebnis) >= anzahl:
                return ergebnis
    return ergebnis


def _als_zahl(text: str) -> float | None:
    sauber = re.sub(r"[€$£%\s]|EUR|CHF", "", text)
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+,\d+", sauber):
        sauber = sauber.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", sauber):
        sauber = sauber.replace(",", "")
    try:
        return float(sauber) if re.fullmatch(r"-?\d{1,15}(?:\.\d+)?", sauber) else None
    except ValueError:
        return None


def _als_datum(text: str) -> tuple[int, int, int] | None:
    treffer = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+\d{1,2}:\d\d(?::\d\d)?)?$", text)
    return (int(treffer[3]), int(treffer[2]), int(treffer[1])) if treffer else None


def _schoen(wert: float) -> str:
    text = f"{wert:,.2f}".rstrip("0").rstrip(".")
    return text.replace(",", "§").replace(".", ",").replace("§", ".")


def _tabellen(dok: Dokument, genau: bool) -> list[Block]:
    bloecke: list[Block] = []
    for name, zeilen in dok.tabelle[:6 if genau else 2]:
        kopf = zeilen[0]
        # Beginnt die erste Zeile mit einem Datum, ist sie schon ein Eintrag, keine Ueberschrift.
        hat_kopf = (len(zeilen) > 1 and all(_als_zahl(w) is None for w in kopf if w)
                    and not _als_datum(kopf[0]))
        titel = f"Tabelle „{name}“" if len(dok.tabelle) > 1 else "Das steht in der Tabelle"
        if hat_kopf:
            bloecke.append({"art": "liste", "titel": titel,
                            "punkte": ["Spalten: " + ", ".join(w for w in kopf[:20] if w)]})
        if genau and hat_kopf:
            paare = []
            for i, spalte in enumerate(kopf[:40]):
                texte = [z[i] for z in zeilen[1:] if i < len(z) and z[i]]
                zahlen = [w for w in map(_als_zahl, texte) if w is not None]
                tage = sorted((d, t.split()[0]) for t in texte if (d := _als_datum(t)))
                if spalte and len(tage) >= 2 and len(tage) >= 0.8 * len(texte):
                    paare.append([spalte, f"von {tage[0][1]} bis {tage[-1][1]}"])
                elif spalte and len(zahlen) >= 2 and len(zahlen) >= 0.8 * len(texte):
                    paare.append([spalte, f"Summe {_schoen(sum(zahlen))} · von "
                                          f"{_schoen(min(zahlen))} bis {_schoen(max(zahlen))}"])
            if paare:
                bloecke.append({"art": "paare", "titel": "Die Spalten im Überblick",
                                "paare": paare[:15]})
        bloecke.append({"art": "tabelle", "titel": "Die ersten Zeilen",
                        "zeilen": [z[:8] for z in zeilen[:11 if genau else 6]]})
    return bloecke


def antworten(dok: Dokument, modell: str, frage: str) -> dict[str, Any]:
    """Eine Frage zur Datei. Steht nichts dazu drin, sagt Aquaticy das."""
    genau = modell == "max"
    text = "" if dok.tabelle else _alles(dok)
    bloecke: list[Block] = []
    if dok.tabelle:
        worte = [w for w in re.findall(r"\w{3,}", frage.lower())
                 if w not in schreiber._STOPP and w not in schreiber._FRAGEWORT]
        for _, zeilen in dok.tabelle:
            treffer = [z[:8] for z in zeilen[1:]
                       if any(w in " ".join(z).lower() for w in worte)][:12 if genau else 5]
            if treffer:
                bloecke.append({"art": "tabelle", "titel": "Passende Zeilen",
                                "zeilen": [zeilen[0][:8], *treffer]})
    else:
        saetze = schreiber.antwortsaetze(text, frage, 6 if genau else 2,
                                         max_zeichen=2200 if genau else 700)
        if not saetze:  # Listen und Formulare haben oft keine ganzen Saetze.
            worte = [w[:6] for w in schreiber.woerter(frage) if w not in schreiber._FRAGEWORT]
            saetze = [schreiber.kuerzen(z, 300) for z in text.split("\n")
                      if z.strip() and any(w in z.lower() for w in worte)][:6 if genau else 2]
        if saetze:
            bloecke.append({"art": "saetze", "titel": "Das steht dazu in der Datei",
                            "saetze": _saetze(dok, saetze)})
    if not bloecke:
        bloecke.append({"art": "satz", "text": "Dazu finde ich in der Datei nichts. Frag mit "
                                               "anderen Wörtern, am besten mit einem Wort, das in "
                                               "der Datei steht."})
        if _nur_anfang(dok):
            bloecke.append({"art": "hinweis", "text": _nur_anfang(dok)})
    return {"modell": "max" if genau else "standard", "bloecke": bloecke}
