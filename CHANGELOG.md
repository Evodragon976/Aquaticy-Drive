# Änderungen

## 1.0.1

Große Fehler- und Sicherheitssuche in allen Teilen von Aquaticy: zusammen 158 Funde, 33 davon in
Drive. Jeder Fund hat einen Test, der mit dem alten Code fehlschlägt.

Sicherheit:

- Ein Skript, das wie ein Bild oder eine PDF anfängt (`GIF89a=1;`), galt als sauber. Jetzt zählt
  auch die Endung, denn danach startet Windows eine Datei.
- Ai-guard sieht jetzt auch in tar.bz2, tar.xz, bz2 und xz hinein, in ZIP-Dateien mit einem Zeichen
  davor und in tar-Dateien mit sehr großen Programmen. Kann es ein Archiv nicht öffnen, sagt es das.
- Wer eine Datei ohne Endung hochlud und danach in `rechnung.js` umbenannte, umging die Prüfung.
- Word-Dateien, die eine Vorlage aus dem Netz nachladen, und PDF mit falscher Prüfsumme rutschten
  durch.
- Hörte ClamAV nach 5.000 Teilen auf, meldete es trotzdem „OK“. Jetzt gilt die Datei als nicht ganz
  geprüft.
- Gezielt gebaute PDF, Mails und Word-Dateien konnten Drive minutenlang für alle anhalten.
- Nach dem Abmelden sah das nächste Konto im selben Tab noch die Dateinamen des vorigen.

Dateien lesen:

- Word: Textfelder kamen dreifach. PowerPoint und E-Books: Folie 10 kam vor Folie 2.
- Excel: Zahlen standen roh da (19.989999999999998 statt 19,99), und Max rechnete mit 0.125 als 125.
- OpenOffice-Tabellen: Leere Zellen fielen weg, danach standen Werte in der falschen Spalte.
- RTF: Umlaute kamen doppelt. Mails mit seltenem Zeichensatz gingen nicht auf, und Webseiten ohne
  `</head>` galten als leer.
- Ein einziges kaputtes Zeichen machte alle Umlaute einer Textdatei unlesbar. Lange Textdateien ohne
  Leerzeilen brauchten bis zu 25 Minuten.
- Fotos vom Handy im Hochformat hießen „quer“. Ein Text, der mit „BM“ anfängt, galt als Bild.
- Bilder mit falscher Endung (WebP als .jpg, häufig aus dem Netz) lassen sich jetzt ansehen und
  teilen.

Hochladen, Teilen und Bedienen:

- Fragte das Handy nach einem Funkloch noch einmal nach, konnte Drive die Teile der gerade fertigen
  Datei löschen. Sie stand dann in der Liste, ließ sich aber nicht öffnen.
- „Scan Nr. 5“ wurde beim Umbenennen zu „Brief. 5“.
- Ein fremder Cookie auf derselben Adresse konnte dich immer wieder abmelden.
- Lädt ein geteiltes Foto nicht, nennt die Seite den echten Grund oder holt eine neue Adresse.
  Vorher stand dort, der Browser könne es nicht zeigen.
- Auf dem iPhone vergrößerte sich die Seite beim Antippen von zwei Feldern.
- Ein halbes Emoji im Namen oder ein kaputter Kopf einer Anfrage führte zu einem Fehler 500.

## 1.0.0

Die erste Fassung.

- Dateien hochladen und auf jedem Gerät abholen, mit Ordnern, Suche und Favoriten.
- Jeder legt sich ein eigenes Konto an. Ein Einrichtungscode ist nicht nötig.
- Dateien per Link teilen: Wer den Link hat, kann sie im Browser ansehen und herunterladen. Ein Konto
  braucht es dafür nicht, anmelden geht aber. Mit Ablauf, Zahl der Abrufe und auf Wunsch Passwort.
- Jedes Konto hat bis zu 1000 MB.
- Ai-guard und ClamAV prüfen jede Datei auf Schadprogramme.
- Aquaticy Standard und Max fassen Dateien zusammen und beantworten Fragen dazu.
- Der Speicher räumt sich selbst auf: nach einer Frist, ab 80 % und wenn der gemeinsame Speicher aller
  Konten voll ist. Dann weichen nur die eigenen ältesten Dateien. Favoriten bleiben.
- Als App für Handy und Tablet, hell oder mit schwarzem Hintergrund.
- Drive zählt mit, was es bei Vercel verbraucht, und hört auf, bevor Vercel etwas sperrt.

Noch am ersten Tag behoben:

- Wer Drive über eine der zusätzlichen Adressen von Vercel öffnete, verschickte Links mit dieser
  Adresse. Dort verlangt Vercel eine Anmeldung. Links zeigen jetzt immer auf die öffentliche Adresse.
- Tippten mehrere Leute in derselben Sekunde auf „Herunterladen“, bekamen sie dieselbe Adresse und
  teilten sich deren Menge. Ab dem vierten brach der Download ab.
- Mit sehr vielen winzigen Anfragen ließ sich über einen einzigen Link fast die ganze Datenmenge
  eines Monats verbrauchen. Jetzt zählt bei jedem Abruf, was wirklich fließt.
- Nach jedem Sprung in einem Video lieferte Drive den ganzen Rest aus, auch wenn ihn niemand mehr
  brauchte. Jetzt kommen Videos in Stücken. Auf iPhone, iPad und in Safari laden sie einmal ganz,
  danach kostet Springen nichts mehr.
- Eigene Videos und Musik laden erst, wenn du sie abspielst.
- Ein beschädigtes Video konnte in Sekunden alle Abrufe eines Links verbrauchen.
- Ließ sich ein Video nicht abspielen, stand dort immer, der Browser könne es nicht. Jetzt steht dort
  der wahre Grund, etwa eine aufgebrauchte Datenmenge.
- Während ein großes Foto lud, war die Fläche leer. Jetzt steht dort „Öffnet …“.
- Am Handy war im Feld zum Sortieren nur „Neue…“ zu lesen.
- Drive löschte alte Dateien schon, wenn ein Upload begann. Brach er ab oder war es ein Virus, waren
  sie trotzdem weg. Jetzt weichen sie erst, wenn die neue Datei geprüft und angekommen ist.
- Nach dem Hochladen verdeckte das Upload-Fenster auf dem Tablet die Knöpfe „Löschen“ und „Auswahl
  beenden“.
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
