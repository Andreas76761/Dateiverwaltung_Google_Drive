"""
Prueft, was der erste Teil nicht anfasst: gesicherte Listen, geaenderte
Regeln, das Kopieren im Explorer, die Einstellungen ueber einen Neustart
hinweg und den Speicher der Bildabdruecke.

Aufruf:  python3 tool/pruefung/pruefe_ausgaben.py
Vorher:  mach_bestand.py
"""

import csv
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gemeinsam
import mach_bestand

d = gemeinsam.werkzeug()
b = gemeinsam.Bericht("Listen, Regeln, Explorer, Einstellungen")
W = mach_bestand.wahrheit_lesen()
QUELLE = W["wurzel"]
ARBEIT = gemeinsam.arbeitsordner("ausgaben")

bedienung = gemeinsam.Bedienung(d)
warte = bedienung.warte


def zeilen(pfad):
    with open(pfad, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


shutil.rmtree(ARBEIT, ignore_errors=True)
os.makedirs(os.path.join(ARBEIT, "kopierziel"))

# Gezaehlt wird, was wirklich dasteht, nicht was beim Bauen notiert wurde:
# mach_bilder.py legt hinterher noch HEIC-Proben in den Bestand. Wer der
# alten Zahl glaubt, prueft an der Wirklichkeit vorbei.
da = gemeinsam.bestand(QUELLE)
soll_alle = len(da)
soll_mit = soll_alle - len(W["junk"]) - len(W["video"]) - len(W["ueber_grenze"])

app = gemeinsam.fenster(d)
app.var_limit.set(str(int(W["grenze_mb"])))
app.var_skip_video.set(True)
app.update()

# ================================================================
#  Eine Kopie, die mitten im Schreiben scheitert, darf am Ziel nichts
#  zurueckhalten. Vorher blieb dort eine Huelle liegen -- bei voller
#  Platte eine abgeschnittene Datei --, und der empfohlene
#  Wiederholungslauf meldete sie als "schon vorhanden". Hier wird die
#  Quelle unlesbar gemacht, indem an ihrer Stelle ein Ordner steht; das
#  geht ueberall und laeuft durch denselben Weg wie eine volle Platte.
print("Abgebrochene Kopie")
TEIL = gemeinsam.arbeitsordner("teilkopie")
shutil.rmtree(TEIL, ignore_errors=True)
t_quelle, t_ziel = os.path.join(TEIL, "quelle"), os.path.join(TEIL, "ziel")
os.makedirs(t_quelle)
os.makedirs(t_ziel)
with open(os.path.join(t_quelle, "heil.txt"), "wb") as f:
    f.write(b"vollstaendig" * 100)
os.makedirs(os.path.join(t_quelle, "kaputt.txt"))
posten = [(os.path.join(t_quelle, n), os.path.join(t_ziel, n), 1200)
          for n in ("heil.txt", "kaputt.txt")]
erst = d.transfer(posten, d.Job(d.queue.Queue()), dry_run=False, workers=1)
b.prueft("Kopie", "die heile Datei kommt an, die andere scheitert", (1, 0, 1),
         (erst["ok"], erst["skip"], erst["fail"]))
b.prueft("Kopie", "am Ziel liegt keine Hülle", ["heil.txt"], sorted(os.listdir(t_ziel)))
b.prueft("Kopie", "und sie ist vollständig", 1200,
         os.path.getsize(os.path.join(t_ziel, "heil.txt")))
nochmal = d.transfer(posten, d.Job(d.queue.Queue()), dry_run=False, workers=1)
b.prueft("Kopie", "die Wiederholung meldet den Fehlschlag wieder", (0, 1, 1),
         (nochmal["ok"], nochmal["skip"], nochmal["fail"]))
shutil.rmtree(TEIL, ignore_errors=True)

# ================================================================
#  Platz am Ziel. Die Auskunft selbst kommt vom Dateisystem; geprueft
#  wird, dass sie auch fuer einen noch nicht angelegten Zielordner
#  stimmt, und was der Probelauf daraus macht.
# ================================================================
#  Die Einstellungsdatei. Darin stehen die Ausschlusslisten aus
#  Phase 2 -- die sollen auf allen vier Rechnern dieselben sein. Eine
#  beschaedigte Datei darf deshalb nicht stillschweigend durch
#  Voreinstellungen ersetzt werden. Geprueft wird an einer eigenen
#  Datei, die echte bleibt unberuehrt.
# ================================================================
print("Einstellungsdatei")
EINST = os.path.join(ARBEIT, "einstellungen", "einstellungen.json")
echte_datei = d.settings_file
d.settings_file = lambda: EINST
try:
    shutil.rmtree(os.path.dirname(EINST), ignore_errors=True)
    d.SETTINGS_PROBLEM = ""
    b.prueft("Einstellungen", "beim ersten Start fehlt sie — kein Fehler",
             ({}, ""), (d.load_settings(), d.SETTINGS_PROBLEM))

    d.save_settings({"limit_mb": 120.0, "junk_exts": ["dll", "tmp"]})
    b.prueft("Einstellungen", "geschrieben und wieder gelesen",
             {"limit_mb": 120.0, "junk_exts": ["dll", "tmp"]}, d.load_settings())
    b.prueft("Einstellungen", "keine Zwischendatei bleibt liegen",
             ["einstellungen.json"], sorted(os.listdir(os.path.dirname(EINST))))

    # Eine halb geschriebene Datei, wie sie ein Abbruch hinterliesse
    with open(EINST, "w", encoding="utf-8") as f:
        f.write('{"limit_mb": 120.0, "junk_e')
    kaputt_inhalt = open(EINST, encoding="utf-8").read()
    d.SETTINGS_PROBLEM = ""
    gelesen = d.load_settings()
    b.prueft("Einstellungen", "beschädigt: Voreinstellungen statt Bruchstück",
             {}, gelesen)
    b.prueft("Einstellungen", "und das wird gesagt, nicht verschwiegen", True,
             "nicht lesen" in d.SETTINGS_PROBLEM, d.SETTINGS_PROBLEM[:60])
    b.prueft("Einstellungen", "die alte Datei ist nicht weg, nur beiseite",
             kaputt_inhalt, open(EINST + ".kaputt", encoding="utf-8").read())
    b.prueft("Einstellungen", "und wird nicht mehr für die echte gehalten",
             False, os.path.exists(EINST))

    # Etwas, das zwar JSON ist, aber keine Einstellungen
    with open(EINST, "w", encoding="utf-8") as f:
        f.write('["das", "ist", "eine", "Liste"]')
    d.SETTINGS_PROBLEM = ""
    b.prueft("Einstellungen", "JSON, aber keine Einstellungen", {},
             d.load_settings())
    b.prueft("Einstellungen", "auch das wird gesagt", True,
             bool(d.SETTINGS_PROBLEM), d.SETTINGS_PROBLEM[:60])
finally:
    d.settings_file = echte_datei
    d.SETTINGS_PROBLEM = ""
    shutil.rmtree(os.path.dirname(EINST), ignore_errors=True)

# ================================================================
print("Platz am Ziel")
b.prueft("Platz", "für einen vorhandenen Ordner", True,
         (d.freier_platz(ARBEIT) or 0) > 0, str(d.freier_platz(ARBEIT)))
b.prueft("Platz", "und für einen, den es noch nicht gibt, derselbe",
         d.freier_platz(ARBEIT),
         d.freier_platz(os.path.join(ARBEIT, "gibt", "es", "noch", "nicht")))

platz_quelle = os.path.join(QUELLE, "PC1", "Dokumente")
platz_ziel = os.path.join(ARBEIT, "platzziel")
echt_frei = d.freier_platz
try:
    d.freier_platz = lambda pfad: 1 << 40           # ein Terabyte frei
    t = app.tab_sam
    t.var_src.set(platz_quelle)
    t.var_dst.set(platz_ziel)
    app.update()
    vorher_warnungen = len(bedienung.warnungen)
    t.start(True)
    warte(t, app)
    b.prueft("Platz", "genug Platz: keine Warnung",
             vorher_warnungen, len(bedienung.warnungen))
    b.prueft("Platz", "aber die Zahlen stehen da", True,
             "frei" in t.summary.cget("text"), t.summary.cget("text"))

    d.freier_platz = lambda pfad: 1 << 10           # ein Kilobyte frei
    vorher_warnungen = len(bedienung.warnungen)
    t.start(True)
    warte(t, app)
    b.prueft("Platz", "zu wenig Platz: eine Warnung",
             vorher_warnungen + 1, len(bedienung.warnungen))
    b.prueft("Platz", "und sie sagt, worum es geht", True,
             "Platz am Ziel wird knapp" in bedienung.warnungen[-1],
             bedienung.warnungen[-1][:40])
    b.prueft("Platz", "der Probelauf hat trotzdem nichts geschrieben", False,
             os.path.exists(platz_ziel))
finally:
    d.freier_platz = echt_frei

# ================================================================
print("Register 1 · Listen sichern")
t = app.tab_inv
t.var_path.set(QUELLE)
t.start()
warte(t, app)
bedienung.speichern = os.path.join(ARBEIT, "inventur.csv")
t.export()
inv = zeilen(bedienung.speichern)
b.prueft("1 Inventur", "CSV hat eine Zeile je Datei", soll_alle, len(inv))
b.prueft("1 Inventur", "Spalte faehrt_mit stimmt", soll_mit,
         sum(1 for r in inv if r.get("faehrt_mit") == "ja"))

bedienung.speichern = os.path.join(ARBEIT, "nicht_uebernommen.csv")
t.export_register()
# Das Register listet alles, was nicht mitfaehrt, mit Grund -- nicht nur
# die zu grossen Dateien. So steht es auch im Vorgehensplan.
nicht = zeilen(bedienung.speichern)
b.prueft("1 Inventur", "Register der Nichtübernommenen",
         len(W["ueber_grenze"]) + len(W["junk"]) + len(W["video"]), len(nicht))
gruende = {}
for r in nicht:
    gruende[r["grund"]] = gruende.get(r["grund"], 0) + 1
b.prueft("1 Inventur", "Gründe stimmen",
         {"ausschlussliste": len(W["junk"]), "video": len(W["video"]),
          "zu gross": len(W["ueber_grenze"])}, gruende)

# ================================================================
print("Register 2 · Regeln ändern und zurücknehmen")
t = app.tab_reg
vorher_exts = set(d.JUNK_EXTS)
t.boxes["exts"].insert("1.0", "mp3\n")
t.apply()
b.prueft("2 Regeln", "neue Endung greift", True, "mp3" in d.JUNK_EXTS)
bedienung.ordner = QUELLE
t.probe()
warte(t, app)
mit_mp3 = t.summary.cget("text")
b.notiz("2 Regeln", "mit mp3 als Abfall", mit_mp3)
t.reset()
b.prueft("2 Regeln", "Auslieferungszustand stellt wieder her",
         vorher_exts, set(d.JUNK_EXTS))
t.probe()
warte(t, app)
b.notiz("2 Regeln", "wieder im Auslieferungszustand", t.summary.cget("text"))
b.prueft("2 Regeln", "Erprobung ändert sich mit der Regel", True,
         mit_mp3 != t.summary.cget("text"))

# ================================================================
print("Register 4 · Liste sichern")
t = app.tab_dup
t.var_root.set(os.path.join(QUELLE, "PC1"))
t.var_quar.set(os.path.join(ARBEIT, "quarantaene"))
t.start()
warte(t, app)
bedienung.speichern = os.path.join(ARBEIT, "dubletten.csv")
t.export()
dub = zeilen(bedienung.speichern)
b.prueft("4 Dubletten", "CSV so lang wie die Gruppen",
         sum(len(g) for g in t.groups), len(dub))
b.prueft("4 Dubletten", "jede Gruppe hat genau ein Original", len(t.groups),
         sum(1 for r in dub if r["dup_rolle"] == "original"))

# ================================================================
print("Explorer · auswählen und kopieren")
t = app.tab_exp
quelle_a = os.path.join(QUELLE, "EXT1", "Musik")
bedienung.ordner = quelle_a
t.a.load()
bedienung.ordner = os.path.join(ARBEIT, "kopierziel")
t.b.load()
bedienung.kurz_durchatmen(app)
t.preset()
t.var_max.set("")
t.refresh()
t.a.tree.selection_set(t.a.tree.get_children()[:5])
app.update()
vorher_quelle = sorted(os.listdir(quelle_a))
t.copy("a", "b")
warte(t, app)
kopiert = [n for _o, _u, dateien in os.walk(os.path.join(ARBEIT, "kopierziel"))
           for n in dateien]
b.prueft("Explorer", "markierte Dateien kopiert", 5, len(kopiert))
b.prueft("Explorer", "Quelle unverändert", vorher_quelle, sorted(os.listdir(quelle_a)))

# ================================================================
#  Der Speicher der Bildabdruecke. Er liegt neben den Einstellungen und
#  uebersteht einen Neustart -- und darf dabei nicht das Falsche
#  behalten. Der eigene Speicher wird vorher beiseitegelegt und
#  hinterher zurueckgeschrieben.
# ================================================================
print("Speicher der Bildabdrücke")
eigener = d.load_fingerprints()


def abdruck(n):
    return (1000 + n, 1600000000 + n, 0xAB00 + n, 600, 450, "ganz")


alt = {"/alt/{}.jpg".format(i): abdruck(i) for i in range(10)}
neu = {"/neu/{}.jpg".format(i): abdruck(100 + i) for i in range(5)}
zusammen = dict(alt)
zusammen.update(neu)

# Platz fuer fuenf: die eben berechneten muessen es sein, nicht die
# zuerst geladenen. Vorher brach das Schreiben nach der Reihenfolge im
# Speicher ab und warf genau die neuen weg.
d.save_fingerprints(zusammen, set(neu), grenze=5)
b.prueft("Abdrücke", "beim Abschneiden bleiben die neu berechneten",
         sorted(neu), sorted(d.load_fingerprints()))

# Reicht der Platz, bleibt alles -- und es kommt unverändert zurück.
d.save_fingerprints(zusammen, set(neu))
wieder = d.load_fingerprints()
b.prueft("Abdrücke", "sonst bleibt alles erhalten", len(zusammen), len(wieder))
b.prueft("Abdrücke", "und kommt unverändert zurück", zusammen, wieder)

# Nach einem vollständigen Lauf über /neu sind unangetastete Einträge
# unter /neu Dateien, die es dort nicht mehr gibt. Einträge ausserhalb
# bleiben unberührt.
behalten = "/neu/0.jpg"
d.save_fingerprints(zusammen, {behalten}, "/neu")
b.prueft("Abdrücke", "verschwundene Dateien werden vergessen",
         sorted(list(alt) + [behalten]), sorted(d.load_fingerprints()))

# Nach einem Abbruch wird nichts vergessen.
d.save_fingerprints(zusammen, {behalten}, None)
b.prueft("Abdrücke", "nach einem Abbruch wird nichts vergessen",
         sorted(zusammen), sorted(d.load_fingerprints()))

d.save_fingerprints(eigener, set(eigener))
b.prueft("Abdrücke", "der eigene Speicher ist wieder da",
         len(eigener), len(d.load_fingerprints()))
b.prueft("Abdrücke", "und keine Zwischendatei bleibt liegen", False,
         os.path.exists(d.fingerprint_file() + ".neu"))

# ================================================================
#  Dateien, die nur in der Wolke liegen. Unter Windows vermerkt das
#  Dateisystem das in den Merkmalen; hier gibt es die nicht, also wird
#  die Auskunft des Dateisystems nachgestellt. Geprueft wird damit das,
#  was das Programm daraus macht -- nicht Windows.
# ================================================================
print("Dateien, die nur online liegen")


class Merkmale:
    def __init__(self, bits):
        self.st_file_attributes = bits


b.prueft("Nur online", "Datei liegt ganz hier", False,
         d.nur_online(Merkmale(0x20)))                       # ARCHIVE
b.prueft("Nur online", "als ausgelagert vermerkt", True,
         d.nur_online(Merkmale(0x1000)))                     # OFFLINE
b.prueft("Nur online", "wird beim Öffnen geholt", True,
         d.nur_online(Merkmale(0x40000)))                    # RECALL_ON_OPEN
b.prueft("Nur online", "wird beim Lesen geholt", True,
         d.nur_online(Merkmale(0x400000)))                   # RECALL_ON_DATA_ACCESS
b.prueft("Nur online", "ohne diese Merkmale — etwa hier", False,
         d.nur_online(os.stat(__file__)))

# Und was das Programm damit macht: eine echte Datei, der die Merkmale
# untergeschoben werden, muss in Register 1 und 3 genannt werden.
echte_entries = d.scan_folder(os.path.join(QUELLE, "PC1", "Dokumente"),
                              d.Job(d.queue.Queue()))
b.prueft("Nur online", "im Prüfbestand liegt nichts in der Wolke", 0,
         sum(1 for e in echte_entries if e.online))
gefaelscht = d.Entry("x.pdf", "x.pdf", "/x.pdf", 1024, 0, True)
b.prueft("Nur online", "das Merkmal hängt an der Datei", True, gefaelscht.online)

# Jetzt mit untergeschobener Auskunft: liegt alles in der Wolke, müssen
# Register 1 und der Probelauf von Register 3 es sagen -- rechtzeitig,
# also bevor kopiert wird.
klein = os.path.join(QUELLE, "PC1", "Dokumente")
echt_nur_online = d.nur_online
d.nur_online = lambda st: True
try:
    t = app.tab_inv
    t.var_path.set(klein)
    t.start()
    warte(t, app)
    b.prueft("Nur online", "Register 1 nennt sie in der Statuszeile", True,
             "nur online" in t.status.cget("text"), t.status.cget("text"))

    t = app.tab_sam
    t.var_src.set(klein)
    t.var_dst.set(os.path.join(ARBEIT, "wolkenziel"))
    vorher_warnungen = len(bedienung.warnungen)
    t.start(True)                       # Probelauf -- es wird nichts geschrieben
    warte(t, app)
    b.prueft("Nur online", "der Probelauf warnt einmal",
             vorher_warnungen + 1, len(bedienung.warnungen))
    b.prueft("Nur online", "und sagt, was dagegen zu tun ist", True,
             "Immer auf diesem Gerät behalten" in bedienung.warnungen[-1],
             bedienung.warnungen[-1][:60])
    b.prueft("Nur online", "auch die Statuszeile nennt sie", True,
             "nur online" in t.status.cget("text"), t.status.cget("text"))
    b.prueft("Nur online", "und der Probelauf hat nichts geschrieben", False,
             os.path.exists(os.path.join(ARBEIT, "wolkenziel")))
finally:
    d.nur_online = echt_nur_online

# ================================================================
print("Einstellungen über einen Neustart")
alt_grenze = app.var_limit.get()
alt_faeden = app.var_workers.get()
app.var_limit.set("77")
app.var_workers.set("6")
app.persist()
gespeichert = d.load_settings()
b.prueft("Einstellungen", "Grenze gemerkt", 77.0, gespeichert.get("limit_mb"))
b.prueft("Einstellungen", "Fäden gemerkt", 6, gespeichert.get("workers"))
app.var_limit.set(alt_grenze)
app.var_workers.set(alt_faeden)
app.persist()

app.destroy()

# ================================================================
#  Und dass das Fenster die Meldung auch wirklich zeigt. Dafuer ein
#  frisches, nachdem das erste zu ist -- die Meldung kommt nur beim
#  Start, und nur wenn beim Lesen etwas war.
# ================================================================
print("Meldung beim Start")
d.SETTINGS_PROBLEM = "Die Einstellungen liessen sich nicht lesen: Probe."
try:
    vorher_warnungen = len(bedienung.warnungen)
    zweites = gemeinsam.fenster(d)
    for _ in range(60):
        zweites.update()
        time.sleep(0.02)
    b.prueft("Einstellungen", "das Fenster sagt es beim Start",
             vorher_warnungen + 1, len(bedienung.warnungen))
    b.prueft("Einstellungen", "und zwar den Grund", True,
             "nicht lesen" in bedienung.warnungen[-1], bedienung.warnungen[-1][:40])
    zweites.destroy()

    d.SETTINGS_PROBLEM = ""
    vorher_warnungen = len(bedienung.warnungen)
    drittes = gemeinsam.fenster(d)
    for _ in range(60):
        drittes.update()
        time.sleep(0.02)
    b.prueft("Einstellungen", "ohne Grund keine Meldung",
             vorher_warnungen, len(bedienung.warnungen))
    drittes.destroy()
finally:
    d.SETTINGS_PROBLEM = ""

sys.exit(b.ausgeben())
