# Aquaticy Drive 1.0.1

Lade Dateien auf einem Gerät hoch und hole sie auf einem anderen ab. Zum Beispiel vom Tablet aufs
Handy. Du brauchst nur einen Browser. Auf dem Handy lässt sich Drive wie eine App installieren.

## Was Drive kann

- **Eigenes Konto für alle:** Name und Passwort reichen, ohne E-Mail-Adresse. Jeder sieht nur die
  eigenen Dateien.
- **Hochladen und abholen:** Bilder, Videos, Dokumente und alles andere, je Datei bis 100 MB.
- **Per Link teilen:** Wer den Link hat, kann die Datei ansehen und herunterladen, ohne Konto.
  Anmelden geht dort auch, muss aber niemand. Du bestimmst, wie lange und wie oft, und wenn du
  willst mit Passwort.
- **Ordnen:** Ordner, Suche, Sortieren und Ansichten für Bilder, Videos, Dokumente und Audio.
- **Ai-guard und ClamAV prüfen jede Datei**, bevor sie in dein Drive kommt. Schadprogramme werden
  sofort gelöscht. Bei Verdacht warnt Ai-guard dich vor dem Herunterladen.
- **Zusammenfassen:** Aquaticy Standard und Aquaticy Max sagen dir, worum es in einer Datei geht.
  Du kannst auch Fragen zur Datei stellen oder nur den Text öffnen.
- **Platz schaffen:** Jedes Konto hat bis zu 1000 MB. Ab 80 % löscht Drive deine ältesten Dateien.
  Außerdem hat jede Datei eine Frist (am Anfang 90 Tage, änderbar in den Einstellungen).
- **Favoriten bleiben:** Dateien mit Stern löscht Drive nie von selbst.
- **Hell oder Schwarz:** Wähle das Aussehen in den Einstellungen. Automatisch richtet es sich nach
  deinem Gerät.

## Gut zu wissen

- Standard und Max sind **keine Sprachmodelle**. Sie wählen Sätze aus deiner Datei aus und
  erfinden nichts. Max liest gründlicher und zeigt auch Termine, Beträge und Kontakte.
- Sie lesen PDF, Word, Excel, PowerPoint, OpenDocument, EPUB, E-Mails, Webseiten, Tabellen und
  Textdateien. Text auf Fotos und Scans können sie nicht lesen.
- ClamAV kennt Millionen Viren, Ai-guard typische Tricks. Einen **ganz neuen Virus** können beide
  übersehen. Öffne nur, was du kennst.
- Teilen geht nur mit Dateien, bei denen beide nichts gefunden haben.
- Hinter einem Link zeigt der Browser Bilder, Videos, Musik, PDF und reinen Text. Word, Excel und
  alles andere lädt man herunter.
- Ansehen und einmal Herunterladen zählen beim Link zusammen einmal.
- Auf iPhone, iPad und in Safari lädt ein Video erst ganz. Danach kannst du es abspielen. In
  anderen Browsern geht es sofort los, nur kleine Dateien laden auch dort zuerst.
- Den Speicher teilen sich alle Konten. Ist er voll, löscht Drive für deine neue Datei deine eigenen
  ältesten Dateien, nie die von anderen. Das passiert erst, wenn die neue geprüft und angekommen
  ist. Dateien mit Stern bleiben.
- Ein vergessenes Passwort lässt sich **nicht zurücksetzen**.
- Gelöscht ist gelöscht: Es gibt keinen Papierkorb.

## Sicherheit

- Dateien, Namen und Vorschaubilder liegen verschlüsselt (AES-256-GCM) in einem privaten
  Vercel-Blob-Speicher. Der Schlüssel steht nur in den Einstellungen des Vercel-Projekts.
- Es ist keine Ende-zu-Ende-Verschlüsselung: Der Server öffnet die Dateien, um sie zu prüfen und
  zusammenzufassen. Wer das Vercel-Projekt verwaltet, könnte sie lesen.
- ClamAV läuft in einem eigenen Container. Er bekommt weder Schlüssel noch Namen noch Zugang zum
  Speicher.
- Nach der Prüfung lässt sich eine Datei nicht mehr austauschen (Prüfsummen).
- Die Marke eines Links steht hinter dem `#` der Adresse. Diesen Teil schickt der Browser nie von
  selbst an einen Server.
- Die Seite lädt nichts von fremden Adressen und schickt nichts an andere Dienste.
- Nach acht falschen Passwörtern ist eine Viertelstunde Pause.

## Grenzen im kostenlosen Vercel-Tarif

Vercel gibt 1 GB Speicher frei und in 30 Tagen 2.000 Schreibzugriffe, 10.000 Lesezugriffe und
10 GB Daten. Wer darüber kommt, zahlt nichts. Aber dann ist der Speicher 30 Tage gesperrt, und bei
zu vielen Daten kann Vercel sogar **alle Projekte des Kontos** anhalten.

Darum zählt Drive alles mit und hört vorher auf: bei 930 MB, 1.400 Schreibzugriffen, 7.000
Lesezugriffen und 7 GB Daten. Was das heißt:

| Schritt | Kosten |
|---|---|
| Ein Foto (3 MB) hochladen | 3 Schreibzugriffe, rund 6 MB |
| Ein Video (100 MB) hochladen | rund 30 Schreibzugriffe, 300 MB |
| Eine Datei ansehen oder herunterladen | das Doppelte ihrer Größe |
| Eine Datei über einen Link öffnen | dazu 1 Schreibzugriff |

Zusammen reicht das in 30 Tagen für rund 450 Fotos. Oder für rund 14 Videos mit 100 MB, die einmal
hoch und einmal herunter wandern. Links für viele Leute kosten am meisten: Öffnen 45 Leute je 20
Fotos, sind das schon 900 Schreibzugriffe. Ist alles aufgebraucht, nennt Drive den Tag, an dem es
weitergeht. Seine Dateien sieht man immer, und löschen geht auch dann noch.

Die 930 MB gelten für alle Konten zusammen. Ein einziges Konto kann sie füllen, dann bleibt für
andere nichts. Bei den Zugriffen und Daten bleibt ein Drittel für die, die noch wenig gebraucht
haben.

Jeder kann ein Konto anlegen, auch Fremde. Sind alle dabei, die du kennst, setze `DRIVE_KONTEN` auf
`0`. Dann gibt es keine neuen Konten mehr. Links gehen trotzdem weiter ohne Konto auf.

## Auf Vercel einrichten

1. Projekt aus diesem Repo anlegen. Vercel baut daraus drei Dienste: Drive, ClamAV und einen
   kleinen Helfer, bei dem ClamAV große Dateien abholt. Von außen erreichbar ist nur Drive.
2. Einen **privaten** Blob-Speicher anlegen (Region Frankfurt) und mit dem Projekt verbinden.
3. Diese Variablen setzen, dann neu bereitstellen:

| Variable | Wofür |
|---|---|
| `DRIVE_SECRET` | Schlüssel für alle Dateien, mindestens 32 Zeichen. **Nie ändern**, sonst sind alle Dateien unlesbar. |
| `CRON_SECRET` | Schützt das tägliche Aufräumen, mindestens 16 Zeichen. |
| `DRIVE_KONTEN` | So viele Konten gibt es höchstens. Ohne Angabe: 50. `0`: keine neuen. |
| `DRIVE_KONTO_MB` | Platz je Konto in MB. Ohne Angabe: 1000. |
| `DRIVE_SPEICHER_MB` | Größe des ganzen Speichers in MB. Ohne Angabe: 1000. |
| `DRIVE_SCHREIBEN_MONAT` | Schreibzugriffe in 30 Tagen. Ohne Angabe: 1400. |
| `DRIVE_LESEN_MONAT` | Lesezugriffe in 30 Tagen. Ohne Angabe: 7000. |
| `DRIVE_DATEN_GB` | Daten in 30 Tagen, in GB. Ohne Angabe: 7. |

Die ersten zwei sind Pflicht, der Rest nur, wenn du etwas ändern willst.

Öffentlich ist nur die Hauptadresse des Projekts. An allen anderen Adressen, die Vercel dazu anlegt,
verlangt Vercel selbst eine Anmeldung. Darum zeigen Links zu geteilten Dateien immer auf die
Hauptadresse, egal über welche Adresse du Drive öffnest.

Die Virenliste holt Vercel bei jeder neuen Fassung. Ist sie älter als drei Tage, holt ClamAV beim
Start nach, was fehlt.

## Am eigenen Rechner

```bash
pip install -c constraints.txt -e .
python tools/start.py
```

Die Ausgabe nennt die Adresse. Die Dateien liegen dann im Ordner `daten`. ClamAV läuft hier nicht
mit, es prüft nur Ai-guard. Nimm dafür Chrome, Edge oder Firefox: Ohne https merkt sich Safari die
Anmeldung nicht. Auf Vercel ist das egal, dort läuft alles über https.

## Lizenz

MIT, siehe `LICENSE`. ClamAV gehört nicht zu diesem Repo: Vercel lädt es beim Bauen als fertiges
Bild. Es steht unter der GPL-2.0.
