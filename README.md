# Aquaticy Drive 1.0.0

Lade Dateien auf einem Gerät hoch und hole sie auf einem anderen ab. Zum Beispiel vom Tablet aufs
Handy. Du brauchst nur einen Browser. Auf dem Handy lässt sich Drive wie eine App installieren.

## Was Drive kann

- **Hochladen und abholen:** Bilder, Videos, Dokumente und alles andere, je Datei bis 100 MB.
- **Ordnen:** Ordner, Suche, Sortieren und Ansichten für Bilder, Videos, Dokumente und Audio.
- **Ai-guard prüft jede Datei**, bevor sie in dein Drive kommt. Schadprogramme löscht er sofort.
  Bei Verdacht warnt er dich vor dem Herunterladen.
- **Zusammenfassen:** Aquaticy Standard und Aquaticy Max sagen dir, worum es in einer Datei geht.
  Du kannst auch Fragen zur Datei stellen oder nur den Text öffnen.
- **Platz schaffen:** Ab 80 % löscht Drive die ältesten Dateien. Außerdem hat jede Datei eine Frist
  (am Anfang 90 Tage, änderbar in den Einstellungen).
- **Favoriten bleiben:** Dateien mit Stern löscht Drive nie von selbst.
- **Hell oder Schwarz:** Wähle das Aussehen in den Einstellungen. Automatisch richtet es sich nach
  deinem Gerät.

## Gut zu wissen

- Standard und Max sind **keine Sprachmodelle**. Sie wählen Sätze aus deiner Datei aus und
  erfinden nichts. Max liest gründlicher und zeigt auch Termine, Beträge und Kontakte.
- Sie lesen PDF, Word, Excel, PowerPoint, OpenDocument, EPUB, E-Mails, Webseiten, Tabellen und
  Textdateien. Text auf Fotos und Scans können sie nicht lesen.
- Ai-guard ist **kein voller Virenscanner**. Er kennt typische Tricks, aber nicht jeden Virus.
- Es gibt ein Konto. Damit meldest du dich auf allen deinen Geräten an.
- Gelöscht ist gelöscht: Es gibt keinen Papierkorb.

## Sicherheit

- Dateien, Namen und Vorschaubilder liegen verschlüsselt (AES-256-GCM) in einem privaten
  Vercel-Blob-Speicher. Der Schlüssel steht nur in den Einstellungen des Vercel-Projekts.
- Es ist keine Ende-zu-Ende-Verschlüsselung: Der Server öffnet die Dateien, um sie zu prüfen und
  zusammenzufassen.
- Die Seite lädt nichts von fremden Adressen und schickt nichts an andere Dienste.
- Nach acht falschen Passwörtern ist eine Viertelstunde Pause.

## Auf Vercel einrichten

1. Projekt aus diesem Repo anlegen.
2. Einen **privaten** Blob-Speicher anlegen (Region Frankfurt) und mit dem Projekt verbinden.
3. Diese Variablen setzen, dann neu bereitstellen:

| Variable | Wofür |
|---|---|
| `DRIVE_SECRET` | Schlüssel für alle Dateien, mindestens 32 Zeichen. **Nie ändern**, sonst sind alle Dateien unlesbar. |
| `DRIVE_SETUP_CODE` | Code für das Anlegen des Kontos, mindestens 8 Zeichen. |
| `CRON_SECRET` | Schützt das tägliche Aufräumen, mindestens 16 Zeichen. |
| `DRIVE_SPEICHER_MB` | Größe des Speichers in MB. Ohne Angabe: 1000. |

4. Die Seite öffnen, Code eingeben und das Konto anlegen.

## Am eigenen Rechner

```bash
pip install -c constraints.txt -e .
python tools/start.py
```

Die Ausgabe nennt die Adresse und den Einrichtungscode. Die Dateien liegen dann im Ordner `daten`.

## Lizenz

MIT, siehe `LICENSE`.
