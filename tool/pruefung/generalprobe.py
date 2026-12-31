"""
Ein Durchlauf durch den ganzen Ablauf -- und dann der Vergleich der
Ergebnisse untereinander.

Die anderen Pruefungen nehmen sich jedes Register einzeln vor. Hier geht
es um das, was dazwischen passiert: ob die Listen, die nacheinander
entstehen, auch zueinander passen. Die Inventur verspricht eine Zahl,
die Register 3 kopieren muss. Register 4 nennt Duplikate, die in der
Quarantaene wieder auftauchen muessen. Der Index in Register 8 darf nur
Dubletten- und Aehnlichkeitsangaben enthalten, die vorher jemand
aufgeschrieben hat. Und am Ende muss der Abgleich sagen: vollstaendig.

Register 7 bleibt aussen vor. Es verschiebt ganze Ordner und wuerde die
Zuordnung zwischen den Listen verwischen; geprueft wird es in
pruefe_register.py.

Aufruf:  xvfb-run -a python3 tool/pruefung/generalprobe.py
Vorher:  mach_bestand.py
"""

import csv
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gemeinsam
import mach_bestand

d = gemeinsam.werkzeug()
b = gemeinsam.Bericht("Generalprobe · passen die Listen zueinander")
W = mach_bestand.wahrheit_lesen()
QUELLE = W["wurzel"]
ARBEIT = gemeinsam.arbeitsordner("generalprobe")

bedienung = gemeinsam.Bedienung(d)
warte = bedienung.warte


def zeilen(pfad):
    with open(pfad, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def sichere(tab, methode, name):
    """Laesst ein Register seine Liste schreiben und liest sie zurueck."""
    bedienung.speichern = os.path.join(ARBEIT, name)
    getattr(tab, methode)()
    return zeilen(bedienung.speichern)


shutil.rmtree(ARBEIT, ignore_errors=True)
for u in ("archiv", "quarantaene", "bilder", "drive"):
    os.makedirs(os.path.join(ARBEIT, u))
ARCHIV = os.path.join(ARBEIT, "archiv")
QUAR = os.path.join(ARBEIT, "quarantaene")
JAHRE = os.path.join(ARBEIT, "bilder")

quelle_vorher = gemeinsam.bestand(QUELLE)
print("{} Dateien in der Quelle\n".format(len(quelle_vorher)))

app = gemeinsam.fenster(d)
app.var_limit.set(str(int(W["grenze_mb"])))
app.var_skip_video.set(True)
app.update()

# ================================================================
print("Phase 1 · Inventur")
t = app.tab_inv
t.var_path.set(QUELLE)
t.start()
warte(t, app)
inv = sichere(t, "export", "inventur.csv")
nicht = sichere(t, "export_register", "register_nicht_uebernommen.csv")
mitfahrer = [r for r in inv if r["faehrt_mit"] == "ja"]
b.prueft("1 → Quelle", "die Inventur zählt jede Datei genau einmal",
         len(quelle_vorher), len(inv))
b.prueft("1 → 1", "Mitfahrer und Nichtübernommene ergeben zusammen alle",
         len(inv), len(mitfahrer) + len(nicht))

# ================================================================
print("Phase 3 · Sammeln")
t = app.tab_sam
t.var_src.set(QUELLE)
t.var_dst.set(ARCHIV)
t.start(False)
warte(t, app)
im_archiv = gemeinsam.bestand(ARCHIV)
b.prueft("1 → 3", "kopiert wird genau, was die Inventur versprochen hat",
         len(mitfahrer), len(im_archiv))

# ================================================================
print("Phase 4 · Dubletten und Quarantäne")
t = app.tab_dup
t.var_root.set(ARCHIV)
t.var_quar.set(QUAR)
t.var_prio.set("PC1, PC2, EXT1")
t.start()
warte(t, app)
dub = sichere(t, "export", "dubletten.csv")
duplikate = [r for r in dub if r["dup_rolle"] == "duplikat"]
t.quarantine()
warte(t, app)
in_quar = gemeinsam.bestand(QUAR)
nach_quar = gemeinsam.bestand(ARCHIV)
b.prueft("4 → Quarantäne", "jedes genannte Duplikat liegt dort",
         len(duplikate), len(in_quar))
b.prueft("4 → 3", "und fehlt dafür im Archiv",
         len(im_archiv) - len(duplikate), len(nach_quar))
b.prueft("4 → Quarantäne", "nichts ist dabei verschwunden",
         len(im_archiv), len(nach_quar) + len(in_quar))

# ================================================================
print("Phase 5 · Bilder nach Jahr")
t = app.tab_img
t.var_src.set(ARCHIV)
t.var_dst.set(JAHRE)
t.var_copy.set(False)                      # verschieben, wie im Plan
t.start(False)
warte(t, app)
bild_csv = sichere(t, "export", "bilder.csv")
in_jahren = gemeinsam.bestand(JAHRE)
b.prueft("5 → Jahresordner", "jede Zeile der Bilderliste liegt dort",
         len(bild_csv), len(in_jahren))
rest_archiv = gemeinsam.bestand(ARCHIV)
b.prueft("5 → 3", "und fehlt dafür im Archiv",
         len(nach_quar) - len(in_jahren), len(rest_archiv))

# ================================================================
print("Phase 5b · Ähnliche")
t = app.tab_sim
t.var_root.set(JAHRE)
t.var_schaerfe.current(1)
t.start()
warte(t, app)
sim_csv = sichere(t, "export", "aehnliche.csv") if t.gruppen else []
gruppen_mit_bester = {}
for r in sim_csv:
    gruppen_mit_bester.setdefault(r["aehnlich_gruppe"], []).append(r["aehnlich_rolle"])
b.prueft("5b", "jede Gruppe hat genau eine beste Fassung",
         [], [g for g, rollen in gruppen_mit_bester.items()
              if rollen.count("beste") != 1])

# ================================================================
print("Phase 8 · Index")
t = app.tab_idx
t.var_root.set(JAHRE)
t.var_dup.set(os.path.join(ARBEIT, "dubletten.csv"))
t.var_img.set(os.path.join(ARBEIT, "bilder.csv"))
t.var_sim.set(os.path.join(ARBEIT, "aehnliche.csv") if sim_csv else "")
t.start()
warte(t, app)
index = sichere(t, "export", "index.csv")
b.prueft("8 → Jahresordner", "eine Indexzeile je Datei",
         len(in_jahren), len(index))

dup_gruppen = {r["dup_gruppe"] for r in dub}
sim_gruppen = {r["aehnlich_gruppe"] for r in sim_csv}
b.prueft("8 → 4", "keine erfundene Dublettengruppe im Index", [],
         sorted({r["dup_gruppe"] for r in index
                 if r["dup_gruppe"] and r["dup_gruppe"] not in dup_gruppen}))
b.prueft("8 → 5b", "keine erfundene Ähnlichkeitsgruppe im Index", [],
         sorted({r["aehnlich_gruppe"] for r in index
                 if r["aehnlich_gruppe"] and r["aehnlich_gruppe"] not in sim_gruppen}))
b.prueft("8 → 5", "jede Indexzeile weiss, aus welcher Quelle sie kommt",
         [], [r["dateiname"] for r in index if not r["quelle_id"]][:5])

# ================================================================
print("Phase 9 · Abgleich")
drive = os.path.join(ARBEIT, "drive", "Andreas_2026")
shutil.copytree(JAHRE, drive)              # der "Upload" -- fehlerfrei
t = app.tab_abg
t.var_a.set(JAHRE)
t.var_b.set(drive)
t.var_proben.set("5")
t.var_lesen.set(True)
t.start()
warte(t, app)
liste = t.bericht[0] if t.bericht else []
b.prueft("9 → alles", "nach einem sauberen Upload: keine Abweichung", (0, 0, 0),
         (sum(len(q["fehlt"]) for q in liste),
          sum(len(q["extra"]) for q in liste),
          sum(len(q["anders"]) for q in liste)))
b.prueft("9", "und jede Probe nachgerechnet", [],
         [u for q in liste for _e, _bb, u in q["proben"] if u != "gleich"])
b.prueft("9", "das Register sagt es auch so", True,
         "Vollständig" in t.status.cget("text"), t.status.cget("text"))

# ================================================================
print("Zum Schluss: die Quelle")
b.prueft("alles → Quelle", "nach dem ganzen Durchlauf unverändert", (0, 0, 0),
         gemeinsam.unterschied(quelle_vorher, gemeinsam.bestand(QUELLE)))
b.notiz("Durchlauf", "Bilanz", "{} Dateien · {} ins Archiv · {} in Quarantäne · "
        "{} Bilder nach Jahr · {} Indexzeilen".format(
            len(quelle_vorher), len(im_archiv), len(in_quar), len(in_jahren),
            len(index)))

app.destroy()
sys.exit(b.ausgeben())
