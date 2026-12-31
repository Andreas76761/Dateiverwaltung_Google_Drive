# Prüfung

Diese Skripte prüfen das Werkzeug **durch die echte Oberfläche**: Felder füllen,
Knopf drücken, Ergebnis aus der Tabelle lesen. Nicht die Funktionen darunter —
die Fehler, die zuletzt gefunden wurden, sassen genau dazwischen.

Geprüft wird gegen einen Bestand, bei dem für **jede einzelne Datei vorher
feststeht**, was herauskommen muss: Dubletten in bekannten Gruppen, Bilder mit
hinterlegtem Aufnahmejahr, Fallen mit gleichem Namen und gleicher Grösse bei
verschiedenem Inhalt, Ordner mit bekannter Kategorie.

## Loslegen

```
python3 tool/pruefung/alles.py --schnell
```

Das baut den Bestand, lässt drei Prüfungen laufen und braucht knapp fünf
Minuten — die meiste Zeit geht für den vollen Vergleich drauf, gegen den die
Streifensuche geprüft wird. Ohne `--schnell` kommt der Bildbestand dazu (ein
paar Minuten mehr, siehe unten).

Die Prüfung fasst die Einstellungen des Rechners nicht an, auf dem sie läuft,
und auch nicht seinen Abdruck-Speicher: beides legt sie in ihren eigenen
Ordner. Und weil `alles.py` den Bestand jedes Mal neu baut, verwirft es die
gemerkten Abdrücke des vorigen Durchgangs — an denselben Pfaden liegen jetzt
andere Bilder, bei gleicher Grösse und gleichem Datum.

Der Bestand landet in einem Ordner im Temp-Verzeichnis; etwa ein halbes
Gigabyte. Woanders hin:

```
DATEIUMZUG_PRUEFUNG=/pfad/zum/pruefstand python3 tool/pruefung/alles.py
```

## Was dafür dasein muss

| | Wofür | Fehlt es, dann |
|---|---|---|
| **Python 3.10 oder neuer** | das Programm selbst | — |
| **Tkinter** | die Oberfläche, die geprüft wird | sagt die Prüfung es und nennt das Paket |
| **Xvfb** (nur ohne Bildschirm) | ein Fenster für die Dauer des Laufs | sagt die Prüfung es und nennt den Aufruf |
| **ImageMagick** (freiwillig) | der Bildbestand für Register 5b | wird dieser Teil genannt und übersprungen |

Unter Windows ist Tkinter bei Python dabei und ein Bildschirm ohnehin da; dort
genügt Python. Unter Linux liegt Tkinter in einem eigenen Paket:

```
sudo apt-get install python3-tk xvfb imagemagick     # Debian, Ubuntu
sudo dnf install python3-tkinter xorg-x11-server-Xvfb ImageMagick   # Fedora
```

Fehlt etwas, bricht die Prüfung nicht mit einem Importfehler ab, der wie ein
Fehler im Programm aussieht, sondern sagt in einem Satz, was fehlt und wie es
nachzuholen ist — und nennt, wenn auf demselben Rechner ein anderer Python mit
Tkinter liegt, gleich dessen Pfad.

## Was wozu gehört

| Skript | Was es tut | Braucht |
|---|---|---|
| `mach_bestand.py` | baut 2.910 Dateien mit bekannter Wahrheit und schreibt sie als JSON daneben | nichts |
| `mach_bilder.py` | baut 120 Vorlagen à drei Fassungen, 240 Einzelbilder, vier HEIC-Proben und dieselbe Aufnahme als PNG | ImageMagick |
| `pruefe_gruppen.py` | hält die Streifensuche aus Register 5b gegen den vollen Vergleich, bei jeder Schärfe | nichts |
| `pruefe_register.py` | fährt jedes Register durch die Oberfläche | Tk, Anzeige |
| `pruefe_ausgaben.py` | gesicherte Listen, Regeländerungen, Kopieren im Explorer, Einstellungen, Abdruck-Speicher | Tk, Anzeige |
| `pruefe_aehnliche.py` | Register 5b am Bildbestand, alle drei Schärfen, dazu HEIC | Tk, Anzeige, Bildbestand |
| `generalprobe.py` | ein Durchlauf durch alle Phasen, dann der Vergleich der Listen untereinander | Tk, Anzeige |
| `alles.py` | ruft alles der Reihe nach auf | — |

Jedes Skript lässt sich einzeln starten und endet mit Rückgabewert 0, wenn
alles stimmt. Fehlt etwas — ImageMagick, der Bildbestand —, sagt das Skript das
und überspringt den Teil, statt zu scheitern.

**Ohne Bildschirm** (Server, CI) braucht Tk eine Anzeige. Unter Linux genügt:

```
xvfb-run -a python3 tool/pruefung/alles.py
```

`xvfb-run` startet die Anzeige für die Dauer des Aufrufs und räumt sie danach
weg. Ein von Hand gestarteter `Xvfb` geht auch, muss dann aber den ganzen Lauf
über stehen bleiben — stirbt er mittendrin, scheitern alle Prüfungen mit
*couldn't connect to display*, und das sieht nach einem Fehler im Programm aus,
ist aber keiner.

## Was geprüft wird

**Register 1 · Inventur** — Anzahl und Volumen gegen eine unabhängige Zählung;
die Spalte `faehrt_mit` in der CSV; das Register der Nichtübernommenen samt
Grund je Zeile.

**Register 2 · Regeln** — eine Endung ergänzen, erproben, auf den
Auslieferungszustand zurücksetzen; die Zahl der Mitfahrer muss sich mit der
Regel ändern und danach wieder stimmen.

**Register 3 · Sammeln** — Probelauf schreibt nichts; Ausführung kopiert genau
die erwarteten Dateien; Quelle danach unverändert; Stichproben byteweise
verglichen; Umlaute und ein neun Ebenen tiefer Pfad; die Wiederholung
überspringt alles Vorhandene.

**Register 4 · Dubletten** — die Wahrheit wird hier **selbst ausgerechnet**
(alle inhaltsgleichen Dateien über ihre Prüfsumme), nicht bloss den gepflanzten
Gruppen geglaubt: der Bestand enthält auch Dubletten, die beim Bauen nebenbei
entstehen. Keine Gruppe darf fehlen, keine erfunden sein, keine Falle
zuschnappen, und das Original muss überall der Vorrangregel folgen.

**Register 5 · Bilder** — jedes Aufnahmejahr und woher es stammt: EXIF muss ein
widersprechendes Dateidatum schlagen, ein Datum im Namen muss greifen, wenn
EXIF fehlt. Namensgleiche aus zwei Quellen müssen nummeriert werden, keine
darf verloren gehen.

**Register 5b · Ähnliche** — am Bildbestand mit bekannter Wahrheit: mindestens
95 von 100 Vorlagen finden ihre Fassungen, höchstens jede zwanzigste Gruppe
enthält Fremdes, kein Mitglied liegt weiter von der besten Fassung entfernt als
die Schärfe erlaubt, und die grösste Fassung führt jede Gruppe an. Dazu die
HEIC-Proben: eine mit eingebettetem JPEG, eine mit Vorschaubild, eine mit
Aufnahmedatum, eine verschlossene — die muss draussen bleiben und als solche
genannt werden. Dieselbe Aufnahme liegt dort auch als PNG und muss mit in die
Gruppe; die **gemeldete Bildgrösse** muss die wirkliche sein (450 Punkte Höhe
sind nicht durch acht teilbar — ein aufgerundetes Rechenraster fiele hier auf).
Zum Schluss ein zweiter Lauf über denselben Ordner mit **abgewählten
Vorschaubildern**: der Schalter muss auch dann greifen, wenn die Abdrücke schon
gemerkt sind, und bei HEIC überhaupt.

**Die Streifensuche** (`pruefe_gruppen.py`, ohne Bilder und ohne Fenster) — bei
20.000 Fingerabdrücken muss sie genau dieselben Paare finden wie der Vergleich
jedes mit jedem, und zwar bei **jeder** der drei Schärfen. Geprüft wird
ausserdem, dass es je Schärfe einen Streifen mehr gibt als erlaubte
Abweichungen — sonst kann die Abkürzung Paare übersehen —, dass Paare knapp
jenseits der Schwelle nicht hereinrutschen, und dass tausende **völlig gleiche**
Bilder eine Gruppe mit allen Mitgliedern bilden statt durchzufallen.

**Register 7 · Kategorien** — Ordner, deren Kategorie feststeht; das Volumen
muss die Anzahl schlagen.

**Register 8 · Index** — jede Dubletten- und jede Ähnlichkeitsangabe muss an
der richtigen Datei stehen und an keiner unbeteiligten. Geprüft wird über die
Prüfsumme der Datei im Archiv, nicht über ihren Namen.

**Mehrere Kerne** — die Abdrücke werden in Hilfsprozessen gerechnet. Geprüft
wird nicht die Zeit, sondern dass **genau dasselbe** herauskommt: dieselben
Abdrücke, dieselben Gruppen wie auf einem Kern. Dazu die drei Fälle, in denen
es schiefgehen kann — es lohnt sich nicht (dann darf kein Helfer starten), es
lässt sich kein Helfer starten (dann muss das Programm allein weiterrechnen),
und ein Helfer antwortet nicht (dann muss es nach der Probezeit aufgeben, ohne
einen Prozess zurückzulassen). Der Hilfsprozess wird ausserdem von Hand
befragt: eine lesbare Datei, eine verschlossene, eine nicht vorhandene. Und
mit Dateinamen, die wehtun — Umlaute, ein Tabulator, ein Emoji, ein kaputtes
Byte, ein Zeilenumbruch: nichts davon darf ein falsches Ergebnis oder einen
erfundenen Pfad zurückliefern.

**Register 9 · Abgleich** — der Drive-Ordner ist hier eine Kopie des Archivs.
Erst unversehrt: keine Quelle weicht ab, nichts fehlt, jede Probe wird
nachgerechnet und ist gleich. Dann mit bekannten Schäden — zwei Dateien
entfernt, eine auf sieben Byte beschnitten, eine fremde dazugelegt —, und
jede davon muss namentlich im Bericht stehen. Zum Schluss zwei Fälle: eine Datei mit
richtiger Grösse und anderem Inhalt — die muss die Stichprobe fangen, und
nichts sonst —, und ein **Abbruch mitten im Nachrechnen**. Der muss als
Abbruch gemeldet werden, darf keinen halben Bericht hinterlassen und keine
Datei zu Unrecht als unlesbar nennen. Abgebrochen wird dabei nicht nach
einer festen Zeit, sondern sobald der Fortschrittsbalken sich bewegt: sonst
wäre der Lauf auf einem schnellen Rechner schon vorbei und die Prüfung
prüfte nichts.

**Explorer** — sieben Filter- und Vergleichsproben, jede gegen eine unabhängige
Nachzählung; Markieren und Kopieren, Quelle unverändert. Dazu die Zeile
„… weitere“, die erscheint, wenn mehr Dateien da sind als angezeigt werden:
sie darf keine Datei liefern, die danebenliegenden echten Zeilen schon.

**Tabellen** — Klick auf die Überschrift sortiert, noch ein Klick dreht um, die
Überschrift zeigt die Richtung; Zahlen im deutschen Format werden als Zahlen
sortiert und nicht als Text. Das Suchfeld wählt die nächste passende Zeile aus
und lässt die Auswahl stehen, wenn es nichts findet.

**Abbrechen** — mitten im Lauf gestoppt: keine halbe Datei, Quelle unverändert.

**Quarantäne** — verschieben, nicht löschen: alles wieder auffindbar, nichts
verschwunden. Und: steht ein anderer Ordner im Feld als der, in dem gesucht
wurde, darf der Knopf nichts tun und muss sagen warum.

**Einstellungen** — Grenze und Fäden über einen Neustart hinweg.

**Abdruck-Speicher** — die gemerkten Bildabdrücke überstehen den Neustart unverändert; ist
die Obergrenze erreicht, bleiben die im Lauf neu berechneten und nicht die ältesten; nach
einem vollständigen Lauf werden Einträge aus dem geprüften Ordner vergessen, zu denen keine
Datei mehr gehört, nach einem Abbruch keiner. Der Speicher des Rechners, auf dem geprüft
wird, wird vorher beiseitegelegt und hinterher zurückgeschrieben.

**Die Generalprobe** geht den ganzen Ablauf einmal durch — Inventur, Sammeln,
Dubletten samt Quarantäne, Bilder nach Jahr, Ähnliche, Index, Abgleich — und
hält danach die Listen gegeneinander, die dabei entstanden sind. Jede einzeln
stimmt schon; hier geht es um das, was dazwischen passiert. Die Inventur
verspricht eine Zahl, die Register 3 kopieren muss. Register 4 nennt Duplikate,
die in der Quarantäne wieder auftauchen müssen, und die im Archiv dann fehlen.
Der Index darf nur Dubletten- und Ähnlichkeitsangaben enthalten, die vorher
jemand aufgeschrieben hat. Der Abgleich muss nach einem sauberen Upload
*vollständig* sagen. Und ganz am Ende: die Quelle ist unverändert.

## Warum die Oberfläche und nicht die Funktionen darunter

Weil die Fehler dort sassen. Drei Beispiele aus dem letzten Durchgang:

- Jedes Register verweigerte den **zweiten** Vorgang — also genau den Weg
  *Probelauf, dann Ausführen*. Eine Prüfung, die jedes Register nur einmal
  startet, sieht das nie.
- Register 8 brach am Ende jedes Laufs mit einer Fehlermeldung ab, weil beim
  Umbau ein alter Name stehen geblieben war. Die Logik darunter war in Ordnung.
- Der Quarantäne-Knopf hätte auf die Treffer des vorigen Ordners gewirkt.

## Was die Skripte mit der Oberfläche anstellen

Rückfragen werden mit Ja beantwortet, Ordner- und Speichern-Dialoge liefern,
was vorher hineingelegt wurde — sonst bliebe jede Prüfung an einem Fenster
stehen, das niemand sieht. Gewartet wird nicht über eine feste Zeit, sondern
bis das Register seine Knöpfe wieder freigibt.

Die Prüfung **löscht nichts ausserhalb ihres eigenen Ordners**. Der Bestand
wird vor jedem Lauf neu gebaut, alles andere bleibt, wo es ist.
