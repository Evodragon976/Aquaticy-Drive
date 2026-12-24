# Hinweise für KI-Agenten

## Prüfen

```bash
pip install -c constraints.txt -e ".[dev]"
python -m playwright install chromium        # einmal, für die Oberfläche in einem echten Browser
python tools/pruefung.py                     # alles, rund eine halbe Minute
```

Vor jedem Commit muss das mit 0 enden. Fehlt Playwright, ist das ein Fehler: Sonst wäre die Kette
grün, ohne dass jemand die Oberfläche geprüft hat. Kein Schritt braucht Netz, Vercel, Docker oder
einen Schlüssel.

Wer etwas in `clamav/` ändert, baut zusätzlich das Bild: `docker build -t clamdienst clamav`, dann
`docker run --rm -e PORT=8080 -p 8080:8080 clamdienst` und `curl localhost:8080/bereit`.

## Aufbau

- `drive/app.py` Seite und API (WSGI, ohne Rahmenwerk). `drive/web/` die Oberfläche: `app.js` die
  App, `teilen.js` die Seite hinter einem Link (`/t#…`), `gemeinsam.js` für beide (auch Fenster und
  die Karte zum Anmelden).
- `konto.py` Konten und Anmeldung. `haushalt.py` das Verzeichnis aller Konten und die harten
  Grenzen für Platz und Verbrauch. `gemeinsam.py` Meldungen, Bremsen und die öffentliche Adresse.
- `ablage.py` Dateien eines Kontos: Ordner, Hochladen in Teilen von 4 MB, Aufräumen (Frist, 80 %).
  `links.py` Teilen per Link: Ein Abruf zählt einmal und gibt zwei Karten aus, eine zum Ansehen und
  eine zum Herunterladen. `arten.py` sagt, was der Browser zeigen darf.
- `speicher.py` Vercel Blob oder ein Ordner am Rechner. `krypto.py` Verschlüsselung und Marken.
- `aiguard.py` prüft Dateien mit eigenen Mustern und fragt `clamav.py`. Der Scanner selbst läuft
  als eigener Dienst (`clamav/`). Große Dateien holt er bei `pruefstoff.py` ab, weil Vercel je
  Anfrage nur 4,5 MB durchlässt.
- `lesen.py` holt Text aus Dokumenten. `schreiber.py` wählt Sätze aus. `assistent.py` ist
  Aquaticy Standard und Max.
- `zeichensatz.py` macht aus fremden Bytes Text. Nie `bytes.decode` mit einem Namen aus der Datei:
  Manche Zeichensätze halten Python an.

Im Speicher: `konten` (alle Namen), `k/<konto>` (Verzeichnis eines Kontos), `d/<datei>/<teil>`,
`v/<datei>` (Vorschau). Vorschau-Fassungen bei Vercel haben einen eigenen Bereich.

## Regeln

- **Sicherheitsregeln nie abschwächen** (Ai-guard, ClamAV, Anmeldung, Herkunftsprüfung,
  Kopfzeilen, Prüfsummen, Grenzen beim Entpacken). **Tests nie abschwächen, überspringen oder
  löschen.**
- Jeder Weg in `app.py` steht entweder in `OFFEN` (für die ganze Welt, festgehalten in
  `tests/test_seite.py`) oder in `GESCHUETZT`. Ein neuer geschützter Weg gehört in die Angriffe in
  `tests/test_fremd.py`.
- Favoriten löscht Drive nie von selbst. Nie Dateien eines Kontos löschen, um einem anderen Platz
  zu machen. Gefährliche Dateien kommen nie ins Verzeichnis.
- Muss für eine neue Datei etwas weichen, dann erst ganz am Ende, wenn sie geprüft und angekommen
  ist, und ganz oder gar nicht. Ein Upload, der abbricht, abgelehnt wird oder ein Virus ist, kostet
  nie eine alte Datei.
- Antwortet ClamAV nicht, heißt das Ergebnis „offen“, nie „sauber“. Teilen lässt sich nur, was
  beide geprüft haben.
- Der ClamAV-Dienst bekommt keine Geheimnisse. Vercel gibt jedem Dienst alle Variablen des
  Projekts; `dienst.py` wirft sie beim Start weg.
- **Jeder Zugriff und jedes Byte zählt** (siehe README, Grenzen), sonst sperrt Vercel den Speicher
  oder alle Projekte des Kontos. Wer etwas liest, schreibt oder ausliefert, meldet es vorher mit
  `ablage.anmelden` an. `tests/test_haushalt.py` vergleicht die Buchführung mit dem, was der
  Speicher wirklich gesehen hat. Ein neuer Weg gehört dort in `VERSUCHE`.
- Vercel sagt Python nicht, wenn ein Browser abbricht. Alles, was dann noch kommt, fließt ins Leere
  und zählt. Darum schickt `app.py` zum Abspielen höchstens `HAPPEN` Teile je Anfrage. Nennt der
  Browser selbst ein Ende, bekommt er genau das, sonst spielt Safari nicht. Auf Apple-Geräten lädt
  `abspielen` (`gemeinsam.js`) die Datei darum einmal ganz, Stück für Stück.
- Eine neue Adresse zum Ansehen zählt als Abruf. Die Seite holt sie nur, wenn die alte nichts mehr
  hergibt (404, 410), nie weil die Datei kaputt ist, und nie zwei ohne Erfolg hintereinander.
- Wer die App beim Wechsel der Fassung offen hat, nutzt weiter das alte `app.js`. Felder in den
  Antworten darum nicht einfach streichen.
- Wer ohne Anmeldung kommt, löst fast nie einen echten Zugriff aus. Dafür gibt es den
  Zwischenspeicher von Vercel (`frisch=False`): kostenlos, aber bis zu eine Minute alt.
- Dateien, Namen und Passwörter nie in Protokolle schreiben.
- HTML und SVG aus Dateien nie anzeigen, nur herunterladen. In der Oberfläche Text nur mit
  `textContent`, kein Code und keine Stile in der Seite selbst (Content-Security-Policy).
- Ohne Konto geht hinter einem Link nur Ansehen und Herunterladen. Text aus Dokumenten (Word, PDF …)
  holt der Server dort nie heraus: Das kostet Rechenzeit, und die zählt der Haushalt nicht mit.
- Adressen zum Weitergeben immer mit `gemeinsam.adresse()`. An allen anderen Adressen des Projekts
  verlangt Vercel eine Anmeldung.
- Standard und Max sind keine Sprachmodelle und sagen das.
- Einfache Sprache mit „du“, kurze Sätze, kein „bitte“ in Knöpfen. Sichtbare Texte mit echten
  Umlauten, Kommentare und Bezeichner mit ae/oe/ue. Zeilen in Python höchstens 100 Zeichen.
- Neue Fassung: `NUMMER` in `tests/test_version.py`, `drive/__init__.py`, `pyproject.toml`,
  README-Titel, `CHANGELOG.md`. Pakete stehen in `constraints.txt` **und** `pyproject.toml`.
