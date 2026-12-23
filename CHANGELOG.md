# Änderungen

## 1.0.0

Die erste Fassung.

- Dateien hochladen und auf jedem Gerät abholen, mit Ordnern, Suche und Favoriten.
- Jeder legt sich ein eigenes Konto an. Ein Einrichtungscode ist nicht nötig.
- Dateien per Link teilen, mit Ablauf, Zahl der Downloads und auf Wunsch mit Passwort.
- Ai-guard und ClamAV prüfen jede Datei auf Schadprogramme.
- Aquaticy Standard und Max fassen Dateien zusammen und beantworten Fragen dazu.
- Der Speicher räumt sich selbst auf: nach einer Frist und ab 80 %. Favoriten bleiben.
- Als App für Handy und Tablet, hell oder mit schwarzem Hintergrund.
- Drive zählt mit, was es bei Vercel verbraucht, und hört auf, bevor Vercel etwas sperrt.

Noch am ersten Tag behoben:

- Nach etwa vier Dateien ließ sich auf Vercel nichts mehr ändern oder hochladen. Vercel nennt die
  Fassung großer Verzeichnisse beim Lesen anders als beim Schreiben.
- Nach der Prüfung ließen sich Teile einer Datei noch einmal hochladen und so austauschen. Jetzt
  passt jeder Teil zu einer Prüfsumme, sonst kommt er nicht heraus.
- Excel-Daten standen als Zahl im Text (46096 statt 15.03.2026), und Max addierte sie.
- `bytes=-0` bekam eine leere Antwort mit ungültigem Bereich statt des Fehlers 416.
- „Das ist Daten (JSON).“ heißt jetzt „Das ist eine Datei mit Daten (JSON).“
- Beim Löschen eines Ordners verschwand die Rückfrage, bevor man sie bestätigen konnte.
- War schon eine Meldung zu sehen, kam der Hinweis auf automatisch gelöschte Dateien nicht.
- Ein einzelnes beschädigtes Konto hielt das nächtliche Aufräumen für alle an.
- Playwright fehlte in den Entwickler-Paketen. Die Oberfläche blieb dadurch ungeprüft, ohne dass
  es auffiel.
