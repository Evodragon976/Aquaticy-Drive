# Hinweise für KI-Agenten

## Prüfen

```bash
pip install -c constraints.txt -e ".[dev]"   # dazu playwright und Chromium für den Browser-Test
python tools/pruefung.py                     # alles, rund eine halbe Minute
```

Vor jedem Commit muss das mit 0 enden. Kein Schritt braucht Netz, Vercel oder einen Schlüssel.

## Aufbau

- `drive/app.py` Seite und API (WSGI, ohne Rahmenwerk). `drive/web/` die Oberfläche.
- `ablage.py` Verzeichnis, Ordner, Hochladen in Teilen von 4 MB, Aufräumen (Frist, 80 %).
- `speicher.py` Vercel Blob oder ein Ordner am Rechner. `krypto.py` Verschlüsselung und Marken.
- `konto.py` Anmeldung und Bremse. `aiguard.py` prüft Dateien. `arten.py` erkennt Dateiarten.
- `lesen.py` holt Text aus Dokumenten. `schreiber.py` wählt Sätze aus. `assistent.py` ist
  Aquaticy Standard und Max.

## Regeln

- **Sicherheitsregeln nie abschwächen** (Ai-guard, Anmeldung, Herkunftsprüfung, Kopfzeilen,
  Grenzen beim Entpacken). **Tests nie abschwächen, überspringen oder löschen.**
- Favoriten löscht Drive nie von selbst. Gefährliche Dateien kommen nie ins Verzeichnis.
- Dateien, Namen und Passwörter nie in Protokolle schreiben.
- HTML und SVG aus Dateien nie anzeigen, nur herunterladen. In der Oberfläche Text nur mit
  `textContent`, kein Code und keine Stile in der Seite selbst (Content-Security-Policy).
- Standard und Max sind keine Sprachmodelle und sagen das.
- Einfache Sprache mit „du“, kurze Sätze, kein „bitte“ in Knöpfen. Sichtbare Texte mit echten
  Umlauten, Kommentare und Bezeichner mit ae/oe/ue. Zeilen in Python höchstens 100 Zeichen.
- Neue Fassung: `NUMMER` in `tests/test_version.py`, `drive/__init__.py`, `pyproject.toml`,
  README-Titel, `CHANGELOG.md`. Pakete stehen in `constraints.txt` **und** `pyproject.toml`.
