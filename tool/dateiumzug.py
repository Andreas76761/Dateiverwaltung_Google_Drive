"""
Dateiumzug 2026 — Werkzeug
==========================

Ein Programm fuer den gesamten Ablauf aus dem Vorgehensplan:
Inventur, Sammeln, Dubletten, Bilder nach Jahr, Index und ein
Explorer mit zwei Ordnern.

Grundregel des Programms: es loescht nichts. Es kopiert, es verschiebt
in die Quarantaene oder in Jahresordner — mehr nicht. Jede Aktion, die
etwas auf der Platte veraendert, laeuft standardmaessig als Probelauf
und muss ausdruecklich bestaetigt werden.

Nur Standardbibliothek, damit die gebaute Datei klein und startklar ist.
"""

import csv
import hashlib
import json
import os
import queue
import re
import shutil
import stat as statmodul
import struct
import subprocess
import sys
import threading
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Dateiumzug 2026"
APP_VERSION = "2.0"

COPY_BUFFER = 1024 * 1024        # 1 MB je Leseschritt
DEFAULT_WORKERS = 4              # gleichzeitige Kopiervorgaenge
CHUNK = 512                      # Haeppchen, damit Abbrechen zuegig greift


# ============================================================
#  Einstellungen — bleiben zwischen zwei Starts erhalten
# ============================================================

def settings_file():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Dateiumzug2026", "einstellungen.json")


#  Steht hier etwas, hat die Einstellungsdatei beim Start nicht
#  getaugt. Das Fenster sagt es, sobald es offen ist.
SETTINGS_PROBLEM = ""


def load_settings():
    """
    Liest die Einstellungen.

    Dass die Datei fehlt, ist kein Fehler -- beim ersten Start gibt es
    sie noch nicht. Laesst sie sich aber nicht lesen, wird sie nicht
    stillschweigend durch Voreinstellungen ersetzt: darin stehen die
    Ausschlusslisten aus Phase 2, und die sollen auf allen vier
    Rechnern dieselben sein. Wer sie unbemerkt verliert, bekommt beim
    naechsten Rechner andere Ergebnisse und sucht den Grund lange.
    Darum wird sie beiseitegelegt statt ueberschrieben, und das
    Programm sagt beim Start, wo sie liegt.
    """
    global SETTINGS_PROBLEM
    path = settings_file()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            daten = json.load(f)
        if isinstance(daten, dict):
            return daten
        grund = "die Datei enthält keine Einstellungen"
    except (OSError, ValueError) as fehler:
        grund = str(fehler)
    beiseite = path + ".kaputt"
    try:
        os.replace(path, beiseite)
    except OSError:
        beiseite = ""
    SETTINGS_PROBLEM = (
        "Die Einstellungen liessen sich nicht lesen:\n{}\n\n{}\n\n"
        "Das Programm startet mit den Voreinstellungen. Eigene Regeln aus "
        "Register 2 sind damit nicht verloren, sondern stehen in der "
        "beiseitegelegten Datei.".format(
            grund,
            "Die alte Datei liegt jetzt hier:\n" + beiseite if beiseite
            else "Die alte Datei konnte nicht beiseitegelegt werden: " + path))
    return {}


def save_settings(data):
    """
    Schreibt die Einstellungen in einem Zug.

    Erst daneben, dann an die richtige Stelle. Wird das Programm mitten
    im Schreiben beendet -- Rechner aus, Platte voll --, steht in der
    Datei entweder der alte oder der neue Stand, nie ein halber. Vorher
    wurde sie beim Oeffnen sofort geleert; ein Abbruch in diesem
    Augenblick kostete die Ausschlusslisten, ohne dass es jemand
    gemerkt haette.
    """
    try:
        path = settings_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        neben = path + ".neu"
        with open(neben, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(neben, path)
    except OSError:
        pass


SETTINGS = load_settings()


# ============================================================
#  Regelwerk aus dem Vorgehensplan
# ============================================================

CATS = {
    "dokument": "pdf doc docx odt rtf txt md xls xlsx ods csv ppt pptx odp",
    "bild": "jpg jpeg png heic heif webp tif tiff bmp gif psd psb xcf ai svg eps "
            "cr2 cr3 nef arw dng raf orf rw2",
    "video": "mp4 mov m4v avi mkv wmv mpg mpeg 3gp mts m2ts webm flv",
    "audio": "mp3 wav flac m4a aac ogg wma aiff",
    "archiv": "zip rar 7z tar gz bz2 iso pst ost mbox eml",
    "code": "js ts jsx tsx py java c cpp h hpp cs php rb go rs html css scss "
            "json xml yml yaml sql sh ps1",
}
EXT2CAT = {e: c for c, exts in CATS.items() for e in exts.split()}

# Phase 2 — Ausschlussliste
JUNK_DIRS = [
    "\\windows\\", "\\program files", "\\programdata\\", "\\appdata\\",
    "\\$recycle.bin\\", "\\system volume information\\", "\\recovery\\",
    "\\perflogs\\", "\\node_modules\\", "\\.git\\", "\\venv\\",
    "\\__pycache__\\", "\\build\\", "\\dist\\", "\\target\\", "\\packages\\",
    "\\temp\\", "\\tmp\\", "\\cache", "\\inetcache\\", "\\crashdumps\\",
    "\\virtual machines\\", "\\virtualbox vms\\", "\\hyper-v\\",
    "\\windowsimagebackup\\",
]
JUNK_EXTS = set(
    "dll exe sys msi cab lnk ini pyc obj class pdb tmp temp bak crdownload "
    "part log dmp vmdk vdi vhd vhdx img qcow2 wim esd regtrans-ms blf o".split()
)
JUNK_NAMES = {"thumbs.db", "desktop.ini"}

DEFAULT_JUNK_DIRS = list(JUNK_DIRS)
DEFAULT_JUNK_EXTS = set(JUNK_EXTS)
DEFAULT_JUNK_NAMES = set(JUNK_NAMES)

# Register 2 darf diese drei Listen ersetzen; gespeicherte Fassungen gewinnen.
if isinstance(SETTINGS.get("junk_dirs"), list):
    JUNK_DIRS = list(SETTINGS["junk_dirs"])
if isinstance(SETTINGS.get("junk_exts"), list):
    JUNK_EXTS = set(SETTINGS["junk_exts"])
if isinstance(SETTINGS.get("junk_names"), list):
    JUNK_NAMES = set(SETTINGS["junk_names"])
JUNK_PREFIXES = ("ntuser.dat", "~$")

VIDEO_EXTS = set(CATS["video"].split())

# Phase 5 — was in den Bilderordner wandert, was bleibt
IMAGE_MOVE_EXTS = set("jpg jpeg png heic heif webp tif tiff bmp gif".split())
EDIT_MOVE_EXTS = set("psd psb xcf ai svg eps".split())
RAW_STAY_EXTS = set("cr2 cr3 nef arw dng raf orf rw2".split())

DEFAULT_MAX_MB = 120.0
MIN_PLAUSIBLE_YEAR = 1995

# Formate, in denen ein Aufnahmedatum stehen kann
EXIF_EXTS = ("jpg", "jpeg", "tif", "tiff", "heic", "heif", "avif")
HEIF_KOPF = 262144   # so viel liest der erste Griff in eine HEIC-Datei


# ============================================================
#  Windows-Pfade ohne Laengengrenze
# ============================================================

def long_path(path):
    """Umgeht die 260-Zeichen-Grenze von Windows."""
    if os.name != "nt":
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def freier_platz(pfad):
    """
    Wieviel am Ziel noch frei ist, in Bytes -- None, wenn unbekannt.

    Der Zielordner muss noch nicht existieren: gefragt wird dann der
    naechste Ordner darueber, der es gibt. Auf demselben Laufwerk ist
    das dieselbe Antwort.
    """
    p = os.path.abspath(pfad)
    while p and not os.path.isdir(p):
        oben = os.path.dirname(p)
        if oben == p:
            return None
        p = oben
    try:
        return shutil.disk_usage(long_path(p)).free
    except OSError:
        return None


def short_path(path):
    """Macht long_path fuer die Anzeige wieder lesbar."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


# ============================================================
#  Dateieintrag
# ============================================================

# Wolkenspeicher legen Dateien gern als Huelle ab: der Name steht im
# Ordner, der Inhalt liegt nur online. Windows vermerkt das in den
# Dateimerkmalen -- OneDrive, Dropbox und iCloud setzen dieselben Bits.
# Andere Systeme kennen diese Merkmale nicht; dort ist die Antwort immer
# nein, und das stimmt auch.
ONLINE_MERKMALE = (getattr(statmodul, "FILE_ATTRIBUTE_OFFLINE", 0x1000)
                   | getattr(statmodul, "FILE_ATTRIBUTE_RECALL_ON_OPEN", 0x40000)
                   | getattr(statmodul, "FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS", 0x400000))


def nur_online(st):
    """Liegt der Inhalt dieser Datei nur in der Wolke?"""
    return bool(getattr(st, "st_file_attributes", 0) & ONLINE_MERKMALE)


class Entry:
    __slots__ = ("name", "rel", "abspath", "size", "mtime", "mtime_ns", "ext",
                 "cat", "digest", "online")

    def __init__(self, name, rel, abspath, size, mtime, online=False,
                 mtime_ns=None):
        self.name = name
        self.rel = rel
        self.abspath = abspath
        self.size = size
        self.mtime = mtime
        # Auf die Nanosekunde genau, nur fuer den Abdruck-Speicher: der
        # erkennt eine geaenderte Datei an Groesse und Zeitstempel, und
        # auf ganze Sekunden gerundet faellt zusammen, was Stunden
        # auseinanderliegen kann. Ganz zu schliessen ist die Luecke so
        # nicht -- wer eine Datei durch eine gleich grosse ersetzt und
        # den Zeitstempel mitnimmt, bekommt den alten Abdruck.
        self.mtime_ns = int(mtime * 1e9) if mtime_ns is None else mtime_ns
        self.online = online
        dot = name.rfind(".")
        self.ext = name[dot + 1:].lower() if dot > 0 else ""
        self.cat = EXT2CAT.get(self.ext, "sonstiges")
        self.digest = None

    @property
    def reldir(self):
        i = self.rel.replace("\\", "/").rfind("/")
        return self.rel[:i] if i > 0 else ""

    @property
    def size_mb(self):
        return self.size / 1048576.0

    @property
    def date(self):
        return datetime.fromtimestamp(self.mtime).strftime("%Y-%m-%d")


def is_junk(entry):
    low = ("\\" + entry.rel.replace("/", "\\")).lower()
    for d in JUNK_DIRS:
        if d in low:
            return True
    if entry.ext in JUNK_EXTS:
        return True
    n = entry.name.lower()
    if n in JUNK_NAMES or n.startswith(JUNK_PREFIXES):
        return True
    return False


# ============================================================
#  Abbruchsignal und Fortschritt
# ============================================================

class Job:
    """Traegt Fortschritt aus dem Arbeitsfaden zurueck in die Oberflaeche."""

    def __init__(self, out_queue):
        self.q = out_queue
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    @property
    def stopped(self):
        return self.cancelled.is_set()

    def say(self, text):
        self.q.put(("status", text))

    def progress(self, done, total):
        self.q.put(("progress", (done, total)))

    def stats(self, done, total, bytes_done, bytes_total, rate):
        self.q.put(("stats", (done, total, bytes_done, bytes_total, rate)))

    def done(self, kind, payload):
        self.q.put(("done", (kind, payload)))

    def failed(self, text):
        self.q.put(("failed", text))


# ============================================================
#  Einlesen
# ============================================================

def scan_folder(root, job, note_every=5000):
    """
    Liest einen Ordner samt Unterordnern.

    Verwendet os.scandir: Windows liefert Groesse und Datum schon beim
    Auflisten mit, eine gesonderte Abfrage je Datei entfaellt. Das ist
    rund fuenfmal schneller als der Weg ueber os.walk mit os.stat.
    """
    root = os.path.abspath(root)
    prefix = len(long_path(root).rstrip(os.sep)) + 1
    entries = []
    stack = [long_path(root)]
    while stack:
        if job.stopped:
            break
        current = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            continue
        with it:
            for e in it:
                if job.stopped:
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries.append(Entry(e.name, e.path[prefix:], e.path,
                                     st.st_size, st.st_mtime, nur_online(st),
                                     st.st_mtime_ns))
                if len(entries) % note_every == 0:
                    job.say("Gelesen: {} Dateien".format(fmt_count(len(entries))))
    return entries


# ============================================================
#  Pruefsummen und Dubletten
# ============================================================

def sha256_of(path, job, chunk=1024 * 1024):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                if job.stopped:
                    return None
                block = f.read(chunk)
                if not block:
                    break
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def find_duplicates(entries, job):
    """
    Gruppiert inhaltsgleiche Dateien. Erst nach Groesse vorsortieren,
    dann nur bei Gleichstand die Pruefsumme rechnen — das spart bei
    grossen Bestaenden den groessten Teil der Rechenzeit.
    """
    by_size = {}
    for e in entries:
        if e.size > 0:
            by_size.setdefault(e.size, []).append(e)

    candidates = [grp for grp in by_size.values() if len(grp) > 1]
    total = sum(len(g) for g in candidates)
    if not total:
        return []

    job.say("{:,} Dateien haben eine gleich grosse Zweitdatei — Pruefsummen werden gerechnet."
            .format(total).replace(",", "."))

    done = 0
    groups = []
    for grp in candidates:
        by_hash = {}
        for e in grp:
            if job.stopped:
                return groups
            e.digest = sha256_of(e.abspath, job)
            done += 1
            if done % 25 == 0:
                job.progress(done, total)
            if e.digest:
                by_hash.setdefault(e.digest, []).append(e)
        for digest, same in by_hash.items():
            if len(same) > 1:
                groups.append(same)
    job.progress(total, total)
    return groups


def rank_key(entry, priority_roots):
    """
    Bestimmt, welche Kopie das Original ist. Reihenfolge der Regeln:
    Vorrang des Quellordners, dann aelteres Datum, dann kuerzerer Pfad,
    dann laengerer, also sprechenderer Dateiname.
    """
    rel_low = entry.rel.lower()
    rank = len(priority_roots)
    for i, root in enumerate(priority_roots):
        if rel_low.startswith(root.lower()):
            rank = i
            break
    return (rank, entry.mtime, entry.rel.count(os.sep), -len(entry.name))


# ============================================================
#  Aufnahmejahr
# ============================================================

_NAME_DATE = re.compile(r"(19[89]\d|20[0-4]\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])")


def year_from_name(name):
    m = _NAME_DATE.search(name)
    if m:
        y = int(m.group(1))
        if MIN_PLAUSIBLE_YEAR <= y <= datetime.now().year:
            return y
    return None


def _parse_tiff_datetime(buf):
    """Liest DateTimeOriginal aus einem TIFF-Kopf (auch dem in JPEG-Dateien)."""
    try:
        if buf[:2] == b"II":
            endian = "<"
        elif buf[:2] == b"MM":
            endian = ">"
        else:
            return None
        magic, first = struct.unpack(endian + "HI", buf[2:8])
        if magic != 42:
            return None

        def read_ifd(offset):
            tags = {}
            if offset + 2 > len(buf):
                return tags
            count = struct.unpack(endian + "H", buf[offset:offset + 2])[0]
            for i in range(count):
                p = offset + 2 + i * 12
                if p + 12 > len(buf):
                    break
                tag, typ, num = struct.unpack(endian + "HHI", buf[p:p + 8])
                val = buf[p + 8:p + 12]
                if typ == 2 and num > 4:
                    off = struct.unpack(endian + "I", val)[0]
                    tags[tag] = buf[off:off + num - 1]
                elif typ == 4:
                    tags[tag] = struct.unpack(endian + "I", val)[0]
                else:
                    tags[tag] = val
            return tags

        ifd0 = read_ifd(first)
        raw = None
        exif_off = ifd0.get(0x8769)
        if isinstance(exif_off, int):
            sub = read_ifd(exif_off)
            raw = sub.get(0x9003) or sub.get(0x9004)
        if raw is None:
            raw = ifd0.get(0x0132)
        if isinstance(raw, bytes) and len(raw) >= 4:
            text = raw.decode("ascii", "ignore")
            y = int(text[:4])
            if MIN_PLAUSIBLE_YEAR <= y <= datetime.now().year:
                return y
    except Exception:
        return None
    return None


# ------------------------------------------------------------
#  HEIC und HEIF — der Behaelter, nicht das Bild
# ------------------------------------------------------------
#
#  Eine HEIC-Datei vom iPhone ist keine Bilddatei im gewohnten Sinn,
#  sondern ein Behaelter nach demselben Muster wie MP4: ineinander
#  geschachtelte Kaesten. Das Bild darin ist ein HEVC-Einzelbild, dafuer
#  braeuchte es einen Videodekoder. Ohne jeden Dekoder herauszuholen sind
#  aber: die EXIF-Daten mit dem Aufnahmedatum, die Bildgroesse, und ein
#  etwaiges eingebettetes JPEG. Das Aufnahmedatum ist der Grund fuer den
#  ganzen Aufwand -- es ist bei iPhone-Fotos die einzige verlaessliche
#  Quelle fuer das Jahr.


def _heif_boxes(data, start, ende):
    """Laeuft die Kaesten einer Ebene ab und liefert (typ, inhalt, ende)."""
    p = start
    while p + 8 <= ende:
        groesse = struct.unpack(">I", data[p:p + 4])[0]
        typ = data[p + 4:p + 8]
        kopf = 8
        if groesse == 1:
            if p + 16 > ende:
                return
            groesse = struct.unpack(">Q", data[p + 8:p + 16])[0]
            kopf = 16
        elif groesse == 0:
            groesse = ende - p
        if groesse < kopf or p + groesse > ende:
            return
        yield typ, p + kopf, p + groesse
        p += groesse


def _heif_zahl(data, p, breite):
    if breite == 0:
        return 0, p
    return int.from_bytes(data[p:p + breite], "big"), p + breite


def _heif_iloc(data, anfang, ende):
    """Wo die Teile liegen: {teil: [(versatz, laenge), ...]}."""
    version = data[anfang]
    p = anfang + 4
    b = data[p]
    offset_breite, laenge_breite = b >> 4, b & 15
    b = data[p + 1]
    basis_breite, index_breite = b >> 4, b & 15
    p += 2
    if version < 2:
        anzahl = struct.unpack(">H", data[p:p + 2])[0]
        p += 2
    else:
        anzahl = struct.unpack(">I", data[p:p + 4])[0]
        p += 4
    orte = {}
    for _ in range(anzahl):
        if p + 8 > ende:
            break
        if version < 2:
            teil = struct.unpack(">H", data[p:p + 2])[0]
            p += 2
        else:
            teil = struct.unpack(">I", data[p:p + 4])[0]
            p += 4
        if version >= 1:
            p += 2          # Bauart des Teils
        p += 2              # Verweis auf eine andere Datei
        basis, p = _heif_zahl(data, p, basis_breite)
        anzahl_stuecke = struct.unpack(">H", data[p:p + 2])[0]
        p += 2
        stuecke = []
        for _ in range(anzahl_stuecke):
            if index_breite:
                _, p = _heif_zahl(data, p, index_breite)
            off, p = _heif_zahl(data, p, offset_breite)
            lng, p = _heif_zahl(data, p, laenge_breite)
            stuecke.append((basis + off, lng))
        orte[teil] = stuecke
    return orte


def _heif_iinf(data, anfang, ende):
    """Welcher Teil welche Art hat: {teil: b'Exif' / b'hvc1' / b'jpeg' / ...}."""
    version = data[anfang]
    p = anfang + 4
    if version == 0:
        p += 2
    else:
        p += 4
    arten = {}
    for typ, a, e in _heif_boxes(data, p, ende):
        if typ != b"infe" or data[a] < 2:
            continue
        q = a + 4
        if data[a] == 2:
            teil = struct.unpack(">H", data[q:q + 2])[0]
            q += 2
        else:
            teil = struct.unpack(">I", data[q:q + 4])[0]
            q += 4
        arten[teil] = data[q + 2:q + 6]
    return arten


def _heif_groessen(data, anfang, ende):
    """ipco und ipma zusammen: {teil: (breite, hoehe)}."""
    eigenschaften = []
    zuordnung = {}
    for typ, a, e in _heif_boxes(data, anfang, ende):
        if typ == b"ipco":
            for ptyp, pa, pe in _heif_boxes(data, a, e):
                eigenschaften.append(
                    struct.unpack(">II", data[pa + 4:pa + 12]) if ptyp == b"ispe" else None)
        elif typ == b"ipma":
            version = data[a]
            merker = struct.unpack(">I", b"\x00" + data[a + 1:a + 4])[0]
            p = a + 4
            anzahl = struct.unpack(">I", data[p:p + 4])[0]
            p += 4
            for _ in range(anzahl):
                if p + 3 > ende:
                    break
                if version < 1:
                    teil = struct.unpack(">H", data[p:p + 2])[0]
                    p += 2
                else:
                    teil = struct.unpack(">I", data[p:p + 4])[0]
                    p += 4
                n = data[p]
                p += 1
                for _ in range(n):
                    if merker & 1:
                        index = struct.unpack(">H", data[p:p + 2])[0] & 0x7FFF
                        p += 2
                    else:
                        index = data[p] & 0x7F
                        p += 1
                    if 1 <= index <= len(eigenschaften) and eigenschaften[index - 1]:
                        zuordnung[teil] = eigenschaften[index - 1]
    return zuordnung


def heif_meta(kopf):
    """
    Liest den Beschreibungsteil einer HEIF-Datei.

    kopf sind die ersten Bytes der Datei. Ergebnis: dict mit primary,
    arten, orte und groessen -- oder None, wenn es keine HEIF-Datei ist.
    Die Bilddaten selbst liegen oft weit hinter diesem Bereich; die
    Fundstellen in orte zeigen darauf.
    """
    if len(kopf) < 12 or kopf[4:8] != b"ftyp":
        return None
    ftyp_ende = struct.unpack(">I", kopf[0:4])[0]
    marken = kopf[8:max(16, min(ftyp_ende, len(kopf)))]
    if not any(m in marken for m in (b"heic", b"heix", b"heim", b"heis", b"hevc",
                                     b"hevx", b"mif1", b"msf1", b"miaf", b"avif")):
        return None
    for typ, a, e in _heif_boxes(kopf, 0, len(kopf)):
        if typ != b"meta":
            continue
        ergebnis = {"primary": None, "arten": {}, "orte": {}, "groessen": {}}
        for btyp, ba, be in _heif_boxes(kopf, a + 4, e):
            if btyp == b"pitm":
                ergebnis["primary"] = (
                    struct.unpack(">H", kopf[ba + 4:ba + 6])[0] if kopf[ba] == 0
                    else struct.unpack(">I", kopf[ba + 4:ba + 8])[0])
            elif btyp == b"iinf":
                ergebnis["arten"] = _heif_iinf(kopf, ba, be)
            elif btyp == b"iloc":
                ergebnis["orte"] = _heif_iloc(kopf, ba, be)
            elif btyp == b"iprp":
                ergebnis["groessen"] = _heif_groessen(kopf, ba, be)
        return ergebnis
    return None


def _heif_teil(f, kopf, meta, teil):
    """Holt die Daten eines Teils -- aus dem Kopf, sonst von der Platte."""
    stuecke = meta["orte"].get(teil)
    if not stuecke:
        return b""
    out = []
    for versatz, laenge in stuecke:
        if laenge <= 0 or laenge > 64 * 1024 * 1024:
            return b""
        if versatz + laenge <= len(kopf):
            out.append(kopf[versatz:versatz + laenge])
        else:
            f.seek(versatz)
            out.append(f.read(laenge))
    return b"".join(out)


def _heif_teil_art(meta, art):
    for teil, a in meta["arten"].items():
        if a == art:
            return teil
    return None


def heif_exif(f, kopf, meta):
    """Der EXIF-Block einer HEIF-Datei als TIFF, oder None."""
    teil = _heif_teil_art(meta, b"Exif")
    if teil is None:
        return None
    roh = _heif_teil(f, kopf, meta, teil)
    if len(roh) < 8:
        return None
    # Die ersten vier Bytes sagen, wie weit vor dem TIFF-Kopf noch
    # etwas steht; bei allen geprueften Dateien ist das null.
    versatz = struct.unpack(">I", roh[:4])[0]
    rest = roh[4 + versatz:]
    return rest if rest[:2] in (b"II", b"MM") else None


def year_from_exif(path):
    """Aufnahmejahr aus JPEG, TIFF oder HEIC. Andere Formate liefern None."""
    try:
        with open(path, "rb") as f:
            head = f.read(2)
            if head in (b"II", b"MM"):
                f.seek(0)
                return _parse_tiff_datetime(f.read(65536))
            if head != b"\xff\xd8":
                f.seek(0)
                kopf = f.read(HEIF_KOPF)
                meta = heif_meta(kopf)
                if meta:
                    block = heif_exif(f, kopf, meta)
                    return _parse_tiff_datetime(block) if block else None
                return None
            while True:
                b = f.read(2)
                if len(b) < 2 or b[0] != 0xFF:
                    return None
                marker = b[1]
                if marker == 0xDA or marker == 0xD9:
                    return None
                ln_raw = f.read(2)
                if len(ln_raw) < 2:
                    return None
                ln = struct.unpack(">H", ln_raw)[0]
                if ln < 2:
                    return None
                data = f.read(ln - 2)
                if marker == 0xE1 and data[:6] == b"Exif\x00\x00":
                    return _parse_tiff_datetime(data[6:])
    except OSError:
        return None
    return None


def year_of(entry, use_exif=True):
    """Aufnahmejahr, sonst Jahr aus dem Dateinamen, sonst Dateidatum."""
    if use_exif and entry.ext in EXIF_EXTS:
        y = year_from_exif(entry.abspath)
        if y:
            return y, "exif"
    y = year_from_name(entry.name)
    if y:
        return y, "name"
    y = datetime.fromtimestamp(entry.mtime).year
    if MIN_PLAUSIBLE_YEAR <= y <= datetime.now().year:
        return y, "datei"
    return None, "unklar"


# ============================================================
#  Bildfingerabdruck — aehnliche Aufnahmen erkennen
# ============================================================
#
#  Gesucht ist ein 64-Bit-Wert, der zwei Fassungen derselben Aufnahme
#  zusammenbringt: andere Groesse, andere Kompression, derselbe Inhalt.
#  Dafuer braucht es ein kleines Graubild. Bei JPEG gibt es das fast
#  geschenkt -- der erste Wert jedes 8x8-Blocks ist dessen Mittelwert.
#  Wer nur ihn liest, hat das Bild in einem Achtel der Kantenlaenge
#  vorliegen, ohne je eine Ruecktransformation gerechnet zu haben.
#  Dasselbe von Hand fuer PNG. Alles mit der Standardbibliothek, damit
#  die gebaute Datei eine einzige bleibt.

ZIGZAG_FIRST = 0  # der DC-Wert steht immer an Position 0


class NotSupported(Exception):
    """Format erkannt, aber nicht lesbar (etwa progressives JPEG)."""


# ------------------------------------------------------------
#  JPEG: nur die DC-Werte der Helligkeit
# ------------------------------------------------------------

PEEK = 16  # so viele Bits schaut die Huffman-Tabelle auf einmal an


def _entropy_pieces(data, pos):
    """
    Schneidet die Bilddaten hinter SOS heraus, einmal statt Byte fuer Byte.

    Die 0xFF00-Fuellung verschwindet dabei gleich mit, und an jedem
    Restart-Marker entsteht ein neues Stueck. Das ist mehr als doppelt so
    schnell wie ein Leser, der jedes Byte selbst anfasst, weil das Suchen
    und Ersetzen in C laeuft und nicht in Python.
    """
    n = len(data)
    i = pos
    while True:
        i = data.find(b"\xff", i)
        if i < 0 or i + 1 >= n:
            i = n
            break
        nxt = data[i + 1]
        if nxt == 0x00 or nxt == 0xFF or 0xD0 <= nxt <= 0xD7:
            i += 2
            continue
        break
    roh = data[pos:i]
    stuecke = []
    start = 0
    j = 0
    while True:
        j = roh.find(b"\xff", j)
        if j < 0 or j + 1 >= len(roh):
            break
        if 0xD0 <= roh[j + 1] <= 0xD7:
            stuecke.append(roh[start:j])
            j += 2
            start = j
        else:
            j += 2
    stuecke.append(roh[start:])
    return [s.replace(b"\xff\x00", b"\xff") for s in stuecke]


_MASKS = [(1 << i) - 1 for i in range(72)]


def _build_huff(counts, symbols):
    """
    Baut eine Nachschlagetabelle ueber 16 Bit: Index -> (Zeichen, Laenge).

    Ein Huffman-Code ist hoechstens 16 Bit lang. Wer 16 Bit auf einmal
    anschaut, trifft das Zeichen mit einem einzigen Zugriff, statt sich Bit
    fuer Bit durch den Baum zu tasten.
    """
    table = [None] * (1 << PEEK)
    code = 0
    k = 0
    for length in range(1, 17):
        rest = PEEK - length
        for _ in range(counts[length - 1]):
            if k >= len(symbols):
                break
            start = code << rest
            span = 1 << rest
            table[start:start + span] = [(symbols[k], length)] * span
            code += 1
            k += 1
        code <<= 1
    return table




def jpeg_dc_plane(data):
    """
    Liefert (breite, hoehe, werte) der DC-Ebene des Helligkeitskanals.

    breite und hoehe sind Bloecke, nicht Pixel; ein Block sind 8x8 Pixel
    des Originals. werte ist eine flache Liste mit 0..255.
    """
    if data[:2] != b"\xff\xd8":
        raise NotSupported("kein JPEG")
    pos = 2
    n = len(data)
    qt = {}
    huff_dc = {}
    huff_ac = {}
    comps = []
    width = height = 0
    restart_interval = 0
    progressiv = False

    while pos + 1 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xD9:
            break
        if pos + 2 > n:
            break
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        seg = data[pos + 2:pos + seglen]
        if marker in (0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            raise NotSupported("JPEG-Variante ohne Baseline- oder Stufenkodierung")
        if marker in (0xC0, 0xC1, 0xC2):
            progressiv = marker == 0xC2
            height, width = struct.unpack(">HH", seg[1:5])
            ncomp = seg[5]
            comps = []
            for i in range(ncomp):
                cid, hv, tq = seg[6 + i * 3:9 + i * 3]
                comps.append({"id": cid, "h": hv >> 4, "v": hv & 15, "q": tq})
        elif marker == 0xDB:
            p = 0
            while p < len(seg):
                pq = seg[p] >> 4
                tq = seg[p] & 15
                p += 1
                if pq:
                    qt[tq] = struct.unpack(">64H", seg[p:p + 128])
                    p += 128
                else:
                    qt[tq] = tuple(seg[p:p + 64])
                    p += 64
        elif marker == 0xC4:
            p = 0
            while p + 17 <= len(seg):
                tc = seg[p] >> 4
                th = seg[p] & 15
                counts = list(seg[p + 1:p + 17])
                total = sum(counts)
                symbols = list(seg[p + 17:p + 17 + total])
                table = _build_huff(counts, symbols)
                if tc == 0:
                    huff_dc[th] = table
                else:
                    huff_ac[th] = table
                p += 17 + total
        elif marker == 0xDD:
            restart_interval = struct.unpack(">H", seg[0:2])[0]
        elif marker == 0xDA:
            ns = seg[0]
            scan = []
            for i in range(ns):
                cs, tt = seg[1 + i * 2:3 + i * 2]
                for c in comps:
                    if c["id"] == cs:
                        c["dc"] = tt >> 4
                        c["ac"] = tt & 15
                        scan.append(c)
                        break
            ss, se, a = seg[1 + ns * 2:4 + ns * 2]
            if progressiv:
                # In Stufen gespeicherte Bilder fangen mit einem Durchgang an,
                # der nur die DC-Werte enthaelt. Genau den brauchen wir; die
                # Nachbesserungen spaeterer Durchgaenge betreffen nur die
                # untersten Bits und sind fuer ein Achtelbild gleichgueltig.
                if ss != 0 or (a >> 4) != 0:
                    pos += seglen
                    continue
                return _decode_scan(data, pos + seglen, width, height, comps,
                                    scan, qt, huff_dc, huff_ac,
                                    restart_interval, dc_shift=a & 15)
            if ss != 0 or se < 63:
                raise NotSupported("Bild in mehreren Durchgaengen gespeichert")
            return _decode_scan(data, pos + seglen, width, height, comps,
                                scan, qt, huff_dc, huff_ac, restart_interval)
        pos += seglen
    raise NotSupported("kein Bilddatenblock gefunden")


def _decode_scan(data, pos, width, height, comps, scan, qt,
                 huff_dc, huff_ac, restart_interval, dc_shift=None):
    if not scan or not width or not height:
        raise NotSupported("Kopfdaten unvollstaendig")
    nur_dc = dc_shift is not None
    if len(scan) != len(comps) and not (nur_dc and len(scan) == 1):
        raise NotSupported("Bild in mehreren Durchgaengen gespeichert")

    hmax = max(c["h"] for c in comps)
    vmax = max(c["v"] for c in comps)
    y = comps[0]
    einzeln = len(scan) == 1 and len(comps) > 1
    if einzeln:
        # Durchgang mit nur einem Kanal: dann steht ein Block je Takt, und
        # das Raster ist das des Kanals selbst.
        if scan[0] is not y:
            raise NotSupported("erster Durchgang ohne Helligkeitskanal")
        mcux = (width + 7) // 8
        mcuy = (height + 7) // 8
        plane_w, plane_h = mcux, mcuy
    else:
        mcux = (width + 8 * hmax - 1) // (8 * hmax)
        mcuy = (height + 8 * vmax - 1) // (8 * vmax)
        plane_w = mcux * y["h"]
        plane_h = mcuy * y["v"]
    plane = [0] * (plane_w * plane_h)

    q0 = qt.get(y["q"], (16,) * 64)[ZIGZAG_FIRST]
    plan = []
    for c in scan:
        dct = huff_dc.get(c.get("dc", 0))
        act = huff_ac.get(c.get("ac", 0))
        if dct is None or (act is None and not nur_dc):
            raise NotSupported("Huffman-Tabelle fehlt")
        plan.append((c is y, dct, act,
                     1 if einzeln else c["h"], 1 if einzeln else c["v"]))

    stuecke = _entropy_pieces(data, pos)
    stueck = 0
    buf = stuecke[0]
    end = len(buf)
    bpos = acc = cnt = 0
    shift = dc_shift or 0
    pred = [0] * len(plan)
    seen = 0
    masken = _MASKS

    # Ab hier steht alles in oertlichen Namen und die Bitarbeit direkt im
    # Schleifenkoerper. Das sieht umstaendlicher aus als ein Leser mit
    # Methoden, ist aber bei einem Zwoelf-Megapixel-Bild der Unterschied
    # zwischen einer halben und einer ganzen Sekunde -- und das mal
    # zwanzigtausend Fotos.
    for my in range(mcuy):
        for mx in range(mcux):
            if restart_interval and seen == restart_interval:
                stueck += 1
                if stueck >= len(stuecke):
                    return _crop(plane, plane_w, plane_h, width, height)
                buf = stuecke[stueck]
                end = len(buf)
                bpos = acc = cnt = 0
                pred = [0] * len(plan)
                seen = 0
            for ci in range(len(plan)):
                ist_y, dct, act, ch, cv = plan[ci]
                for by in range(cv):
                    for bx in range(ch):
                        while cnt < 16:
                            if bpos < end:
                                acc = (acc << 8) | buf[bpos]
                                bpos += 1
                            else:
                                acc <<= 8
                            cnt += 8
                        eintrag = dct[(acc >> (cnt - 16)) & 0xFFFF]
                        if eintrag is None:
                            raise NotSupported("Huffman-Code nicht gefunden")
                        s = eintrag[0]
                        cnt -= eintrag[1]
                        acc &= masken[cnt]
                        if s:
                            while cnt < s:
                                if bpos < end:
                                    acc = (acc << 8) | buf[bpos]
                                    bpos += 1
                                else:
                                    acc <<= 8
                                cnt += 8
                            cnt -= s
                            v = (acc >> cnt) & masken[s]
                            acc &= masken[cnt]
                            if v < (1 << (s - 1)):
                                v -= masken[s]
                            pred[ci] += v
                        if ist_y:
                            val = ((pred[ci] << shift) * q0) // 8 + 128
                            if val < 0:
                                val = 0
                            elif val > 255:
                                val = 255
                            row = my * cv + by
                            col = mx * ch + bx
                            if row < plane_h and col < plane_w:
                                plane[row * plane_w + col] = val
                        if nur_dc:
                            continue
                        # Die Wechselwerte interessieren nicht, muessen aber
                        # aus dem Bitstrom heraus — sonst verrutscht alles.
                        k = 1
                        while k <= 63:
                            while cnt < 16:
                                if bpos < end:
                                    acc = (acc << 8) | buf[bpos]
                                    bpos += 1
                                else:
                                    acc <<= 8
                                cnt += 8
                            eintrag = act[(acc >> (cnt - 16)) & 0xFFFF]
                            if eintrag is None:
                                raise NotSupported("Huffman-Code nicht gefunden")
                            rs = eintrag[0]
                            cnt -= eintrag[1]
                            acc &= masken[cnt]
                            ssss = rs & 15
                            if ssss == 0:
                                if rs == 0xF0:
                                    k += 16
                                    continue
                                break
                            k += (rs >> 4) + 1
                            while cnt < ssss:
                                if bpos < end:
                                    acc = (acc << 8) | buf[bpos]
                                    bpos += 1
                                else:
                                    acc <<= 8
                                cnt += 8
                            cnt -= ssss
                            acc &= masken[cnt]
            seen += 1
    return _crop(plane, plane_w, plane_h, width, height)


def _crop(plane, plane_w, plane_h, width, height):
    want_w = min(plane_w, (width + 7) // 8)
    want_h = min(plane_h, (height + 7) // 8)
    if want_w == plane_w and want_h == plane_h:
        return plane_w, plane_h, plane
    out = []
    for r in range(want_h):
        out.extend(plane[r * plane_w:r * plane_w + want_w])
    return want_w, want_h, out


# ------------------------------------------------------------
#  PNG: entpacken, Filter zuruecknehmen, grau rechnen
# ------------------------------------------------------------

_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_SWAR = {}


def _swar(stride):
    """Hilfszahlen, um eine ganze Zeile byteweise zu addieren."""
    w = _SWAR.get(stride)
    if w is None:
        maske = int.from_bytes(b"\x7f" * stride, "big")
        hoch = int.from_bytes(b"\x80" * stride, "big")
        voll = (1 << (stride * 8)) - 1
        w = (maske, hoch, voll)
        if len(_SWAR) < 32:
            _SWAR[stride] = w
    return w


def _add_bytes(a, b, maske, hoch, voll):
    """a + b, Byte fuer Byte, ohne dass ein Uebertrag ins Nachbarbyte laeuft."""
    return (((a & maske) + (b & maske)) ^ ((a ^ b) & hoch)) & voll


def png_gray_plane(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise NotSupported("kein PNG")
    pos = 8
    n = len(data)
    width = height = 0
    depth = ctype = 0
    interlace = 0
    palette = None
    idat = []
    while pos + 8 <= n:
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            width, height, depth, ctype, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", body[:13])
        elif typ == b"PLTE":
            palette = body
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if not width or not height:
        raise NotSupported("PNG-Kopf unvollstaendig")
    if interlace:
        raise NotSupported("verschraenktes PNG")
    if depth not in (8, 16):
        raise NotSupported("PNG mit {} Bit je Kanal".format(depth))
    channels = _PNG_CHANNELS.get(ctype)
    if channels is None:
        raise NotSupported("PNG-Farbtyp {}".format(ctype))

    raw = zlib.decompress(b"".join(idat))
    bpp = channels * (depth // 8)
    stride = width * bpp
    step = depth // 8

    # Dasselbe Zwischenraster wie bei JPEG: ein Wert je 8x8 Bildpunkte.
    # Nur so kommen dieselbe Aufnahme als JPEG und als PNG auf denselben
    # Fingerabdruck. Die Zeilen muessen alle durch den Filter -- jede
    # haengt an der vorherigen --, aber in Grauwerte umrechnen muss man
    # nur die Bildpunkte, die im Raster auch landen.
    tw = max(1, (width + 7) // 8)
    th = max(1, (height + 7) // 8)
    spalten = []
    for tx in range(tw):
        x0 = (width * tx) // tw
        x1 = max(x0 + 1, (width * (tx + 1)) // tw)
        weite = max(1, (x1 - x0) // 2)
        spalten.append([x * bpp for x in range(x0, min(x1, width), weite)])
    zeilen_weite = max(1, height // (th * 2))
    summe = [0] * (tw * th)
    anzahl = [0] * (tw * th)

    prev = bytearray(stride)
    p = 0
    for row in range(height):
        if p >= len(raw):
            break
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if len(line) < stride:
            line.extend(b"\x00" * (stride - len(line)))
        if ft == 1:
            # Jeder Wert ist die Summe aller linken Nachbarn seiner Spur.
            # Statt Byte fuer Byte zu laufen, verdoppelt sich die
            # Schrittweite: nach zehn Runden ist eine Zeile mit tausend
            # Bildpunkten fertig, nicht nach tausend Schritten.
            maske, hoch, voll = _swar(stride)
            a = int.from_bytes(line, "big")
            d = bpp * 8
            grenze = stride * 8
            while d < grenze:
                a = _add_bytes(a, a >> d, maske, hoch, voll)
                d *= 2
            line = bytearray(a.to_bytes(stride, "big"))
        elif ft == 2:
            maske, hoch, voll = _swar(stride)
            line = bytearray(_add_bytes(
                int.from_bytes(line, "big"), int.from_bytes(prev, "big"),
                maske, hoch, voll).to_bytes(stride, "big"))
        elif ft == 3:
            for i in range(bpp):
                line[i] = (line[i] + (prev[i] >> 1)) & 0xFF
            for i in range(bpp, stride):
                line[i] = (line[i] + ((line[i - bpp] + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            # Paeth laesst sich nicht in einem Rutsch rechnen: jeder Wert
            # braucht den linken Nachbarn, den es erst nach seiner eigenen
            # Rechnung gibt. Hier bleibt es bei der Schleife; ein Versuch
            # mit Reissverschluss und Ringpuffer war messbar langsamer.
            for i in range(bpp):
                line[i] = (line[i] + prev[i]) & 0xFF
            for i in range(bpp, stride):
                a = line[i - bpp]
                b = prev[i]
                c = prev[i - bpp]
                pa = b - c
                if pa < 0:
                    pa = -pa
                pb = a - c
                if pb < 0:
                    pb = -pb
                pc = a + b - c - c
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    line[i] = (line[i] + a) & 0xFF
                elif pb <= pc:
                    line[i] = (line[i] + b) & 0xFF
                else:
                    line[i] = (line[i] + c) & 0xFF
        elif ft != 0:
            raise NotSupported("PNG-Filter {}".format(ft))
        prev = line

        if row % zeilen_weite:
            continue
        band = ((row * th) // height) * tw
        if ctype == 3:
            if palette is None:
                raise NotSupported("PNG ohne Farbtafel")
            for tx in range(tw):
                t = 0
                offs = spalten[tx]
                for o in offs:
                    idx = line[o] * 3
                    t += (palette[idx] * 77 + palette[idx + 1] * 151
                          + palette[idx + 2] * 28) >> 8
                summe[band + tx] += t
                anzahl[band + tx] += len(offs)
        elif ctype in (0, 4):
            for tx in range(tw):
                offs = spalten[tx]
                t = 0
                for o in offs:
                    t += line[o]
                summe[band + tx] += t
                anzahl[band + tx] += len(offs)
        else:
            step2 = 2 * step
            for tx in range(tw):
                offs = spalten[tx]
                t = 0
                for o in offs:
                    t += (line[o] * 77 + line[o + step] * 151
                          + line[o + step2] * 28) >> 8
                summe[band + tx] += t
                anzahl[band + tx] += len(offs)

    grob = [(summe[i] // anzahl[i]) if anzahl[i] else 0 for i in range(tw * th)]
    return tw, th, grob


# ------------------------------------------------------------
#  Verkleinern und Fingerabdruck
# ------------------------------------------------------------

def _anteile(src, dst):
    """
    Welche Quellzellen zu welchem Anteil in eine Zielzelle fallen.

    Mit ganzen Zellgrenzen zu rechnen reicht nicht. Ein Vorschaubild von
    160x120 ergibt 20x15 Kaestchen, das ganze Foto 500x375 -- beide sollen
    auf dasselbe 9x8-Raster kommen. Bei 20/9 liegen die Grenzen schief,
    und aus dem schiefen Schnitt wurden gemessen sechs bis acht
    abweichende Bits. Mit Bruchteilen stimmen die Raster ueberein.
    """
    out = []
    skala = float(src) / dst
    for i in range(dst):
        a = i * skala
        b = (i + 1) * skala
        teile = []
        j = int(a)
        while j < src and j < b:
            links = a if a > j else j
            rechts = b if b < j + 1 else j + 1
            if rechts > links:
                teile.append((j, rechts - links))
            j += 1
        if not teile:
            teile = [(min(int(a), src - 1), 1.0)]
        out.append(teile)
    return out


def area_resize(w, h, px, tw, th):
    """Verkleinert flaechentreu: jeder Quellpunkt zaehlt nach seinem Anteil."""
    sx = _anteile(w, tw)
    sy = _anteile(h, th)
    out = [0.0] * (tw * th)
    for ty in range(th):
        for yy, wy in sy[ty]:
            base = yy * w
            ziel = ty * tw
            for tx in range(tw):
                s = 0.0
                for xx, wx in sx[tx]:
                    s += px[base + xx] * wx
                out[ziel + tx] += s * wy
    flaeche = (float(w) / tw) * (float(h) / th)
    return [v / flaeche for v in out]


def dhash_bits(w, h, px):
    small = area_resize(w, h, px, 9, 8)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits <<= 1
            if small[y * 9 + x] > small[y * 9 + x + 1]:
                bits |= 1
    return bits


def jpeg_size(data):
    """Bildgroesse aus dem Kopf, ohne eine einzige Bildzeile zu lesen."""
    pos = 2
    n = len(data)
    while pos + 3 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker in (0xD9, 0xDA):
            break
        if pos + 2 > n:
            break
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[pos + 3:pos + 7])
            return w, h
        pos += seglen
    return 0, 0


def png_size(data):
    """
    Bildgroesse aus dem PNG-Kopf.

    Das Rechenraster von png_gray_plane hat ein Feld je acht Bildpunkte;
    seine Masse mal acht sind nicht die Bildgroesse, sondern auf das
    naechste Vielfache von acht aufgerundet. Genau das stand einmal im
    Bericht: ein Bild mit 1200 x 900 Punkten wurde als 1200 x 904
    gemeldet. Hier kommt die wirkliche Groesse her -- sie steht im IHDR,
    und der liegt immer an derselben Stelle.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or len(data) < 24:
        return 0, 0
    return struct.unpack(">II", data[16:24])


def exif_thumbnail(data):
    """
    Das Vorschaubild aus dem EXIF-Block, falls es zum Bild passt.

    Telefone und Kameras legen eines in jedes Foto. Daraus den
    Fingerabdruck zu nehmen kostet zwei Millisekunden statt zwei Sekunden.
    Gebraucht wird aber dasselbe Bild, nicht ein anderer Ausschnitt: ein
    beschnittenes Vorschaubild ergaebe einen anderen Abdruck als die
    verkleinerte Fassung derselben Aufnahme daneben. Darum muss das
    Seitenverhaeltnis stimmen.
    """
    volle_w, volle_h = jpeg_size(data)
    if not volle_w or not volle_h:
        return None
    pos = 2
    n = len(data)
    while pos + 3 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker in (0xD9, 0xDA):
            return None
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        if marker == 0xE1 and data[pos + 2:pos + 8] == b"Exif\x00\x00":
            return vorschau_taugt(_tiff_thumbnail(data[pos + 8:pos + seglen]),
                                  volle_w, volle_h)
        pos += seglen
    return None


def vorschau_taugt(thumb, volle_w, volle_h):
    """
    Gibt das Vorschaubild zurueck, wenn es dasselbe Bild zeigt.

    Gross genug muss es sein, und das Seitenverhaeltnis muss stimmen --
    ein beschnittenes oder aufgefuelltes Vorschaubild ergaebe einen
    anderen Abdruck als die verkleinerte Fassung derselben Aufnahme
    daneben.
    """
    if not thumb or thumb[:2] != b"\xff\xd8" or not volle_w or not volle_h:
        return None
    tw, th = jpeg_size(thumb)
    if not tw or not th:
        return None
    if not ((tw >= 100 and th >= 100) or (tw >= 140 and th >= 90)):
        return None
    if abs(tw * volle_h - th * volle_w) > 0.02 * volle_w * th:
        return None
    return thumb


def _tiff_thumbnail(buf):
    try:
        if buf[:2] == b"II":
            e = "<"
        elif buf[:2] == b"MM":
            e = ">"
        else:
            return None
        magic, first = struct.unpack(e + "HI", buf[2:8])
        if magic != 42:
            return None
        anzahl = struct.unpack(e + "H", buf[first:first + 2])[0]
        weiter = struct.unpack(e + "I", buf[first + 2 + anzahl * 12:
                                           first + 6 + anzahl * 12])[0]
        if not weiter or weiter + 2 > len(buf):
            return None
        anzahl1 = struct.unpack(e + "H", buf[weiter:weiter + 2])[0]
        off = laenge = 0
        for i in range(anzahl1):
            p = weiter + 2 + i * 12
            tag, typ, num = struct.unpack(e + "HHI", buf[p:p + 8])
            if typ == 4 and num == 1:
                wert = struct.unpack(e + "I", buf[p + 8:p + 12])[0]
                if tag == 0x0201:
                    off = wert
                elif tag == 0x0202:
                    laenge = wert
        if off and laenge and off + laenge <= len(buf):
            return buf[off:off + laenge]
    except (struct.error, IndexError):
        return None
    return None


def _hat_balken(w, h, px):
    """
    Erkennt Vorschaubilder mit aufgefuellten Raendern.

    Manche Geraete legen das Vorschaubild in einem festen
    Seitenverhaeltnis ab und fuellen mit Balken auf. Der Inhalt sitzt dann
    anders im Rahmen als im Foto selbst, und zwei verschiedene Fotos
    haetten durch dieselben Balken schon ein Stueck Aehnlichkeit
    geschenkt. Meist faellt so ein Bild schon durch das
    Seitenverhaeltnis auf -- aufgefuellt wird ja gerade dann, wenn es
    nicht passt. Das hier ist der Rest: gegenueberliegende Raender, beide
    in sich voellig gleichmaessig. Eine Wolkendecke ist das nicht, die hat
    einen Verlauf. Wer hier haengen bleibt, wird ganz durchgerechnet --
    das kostet Zeit, nie Richtigkeit.
    """
    def gleichmaessig(werte):
        hoch = tief = werte[0]
        for v in werte:
            if v > hoch:
                hoch = v
            elif v < tief:
                tief = v
        if hoch - tief > 2:
            return False
        # Aufgefuellt wird mit Schwarz, seltener mit Weiss. Ein gleichmaessiger
        # Streifen Himmel in der Bildmitte der Helligkeit ist kein Balken --
        # sonst verliert jedes Foto mit Verlauf den schnellen Weg.
        mittel = sum(werte) // len(werte)
        return mittel <= 20 or mittel >= 235

    band_h = max(1, h // 12)
    band_w = max(1, w // 12)
    oben = px[:band_h * w]
    unten = px[(h - band_h) * w:]
    if gleichmaessig(oben) and gleichmaessig(unten):
        return True
    links = [px[y * w + x] for y in range(h) for x in range(band_w)]
    rechts = [px[y * w + x] for y in range(h) for x in range(w - band_w, w)]
    return gleichmaessig(links) and gleichmaessig(rechts)


KOPF_BYTES = 262144  # so viel liest der erste Griff; EXIF steht am Anfang


def fingerprint(path, miniatur=True):
    """
    Fingerabdruck, Groesse und Weg, auf dem er zustande kam.

    Ergebnis: (abdruck, breite, hoehe, quelle). quelle ist "vorschau" oder
    "ganz" -- das steht hinterher im Bericht, damit nachvollziehbar
    bleibt, woraus der Wert kommt.
    """
    with open(path, "rb") as f:
        kopf = f.read(KOPF_BYTES)
        if kopf[:2] == b"\xff\xd8":
            volle_w, volle_h = jpeg_size(kopf)
            if miniatur:
                thumb = exif_thumbnail(kopf)
                if thumb:
                    w, h, px = jpeg_dc_plane(thumb)
                    if w >= 8 and h >= 8 and not _hat_balken(w, h, px):
                        return dhash_bits(w, h, px), volle_w, volle_h, "vorschau"
            rest = f.read()
            data = kopf + rest if rest else kopf
            w, h, px = jpeg_dc_plane(data)
            return dhash_bits(w, h, px), volle_w, volle_h, "ganz"
        if kopf[:8] == b"\x89PNG\r\n\x1a\n":
            rest = f.read()
            data = kopf + rest if rest else kopf
            w, h, px = png_gray_plane(data)
            if w < 2 or h < 2:
                raise NotSupported("Bild zu klein")
            volle_w, volle_h = png_size(kopf)
            return dhash_bits(w, h, px), volle_w, volle_h, "ganz"
        if kopf[4:8] == b"ftyp":
            return _heif_fingerprint(f, kopf, miniatur)
    raise NotSupported("Format wird nicht gelesen")


def _heif_fingerprint(f, kopf, miniatur=True):
    """
    Fingerabdruck einer HEIC-Datei -- soweit das ohne Videodekoder geht.

    Das Bild selbst ist ein HEVC-Einzelbild und bleibt verschlossen.
    Zwei Wege fuehren trotzdem zum Ziel: ein ganzes JPEG als Teil der
    Datei, oder ein Vorschaubild im EXIF-Block. Gibt es keines von
    beiden, sagt das Programm das -- und schweigt nicht einfach.

    miniatur=False schliesst den zweiten Weg aus. Das ganze JPEG in der
    Datei bleibt erlaubt: es ist keine Vorschau, sondern dieselbe
    Aufnahme in voller Groesse.
    """
    meta = heif_meta(kopf)
    if not meta:
        raise NotSupported("Format wird nicht gelesen")
    volle_w, volle_h = meta["groessen"].get(meta["primary"], (0, 0))

    teil = _heif_teil_art(meta, b"jpeg")
    if teil is not None:
        daten = _heif_teil(f, kopf, meta, teil)
        if daten[:2] == b"\xff\xd8":
            w, h, px = jpeg_dc_plane(daten)
            if w >= 8 and h >= 8:
                jw, jh = jpeg_size(daten)
                return (dhash_bits(w, h, px), volle_w or jw, volle_h or jh, "ganz")

    if not miniatur:
        raise NotSupported("HEIC ohne brauchbare Vorschau")
    block = heif_exif(f, kopf, meta)
    thumb = vorschau_taugt(_tiff_thumbnail(block), volle_w, volle_h) if block else None
    if thumb:
        w, h, px = jpeg_dc_plane(thumb)
        if w >= 8 and h >= 8 and not _hat_balken(w, h, px):
            return dhash_bits(w, h, px), volle_w, volle_h, "vorschau"
    raise NotSupported("HEIC ohne brauchbare Vorschau")


# int.bit_count zaehlt die gesetzten Bits etwa siebenmal schneller als der
# Umweg ueber bin(). Die Methode gibt es seit Python 3.10, und die gebaute
# .exe bringt 3.12 mit; aeltere Fassungen nehmen weiter den alten Weg.
if hasattr(int, "bit_count"):
    def bits_gesetzt(x):
        return x.bit_count()
else:
    def bits_gesetzt(x):
        return bin(x).count("1")


def distance(a, b):
    return bits_gesetzt(a ^ b)


# ------------------------------------------------------------
#  Abdruecke auf mehreren Kernen
# ------------------------------------------------------------
#  Ein Foto ohne brauchbare Vorschau braucht anderthalb Sekunden; das
#  ist reine Rechenarbeit, und Python rechnet in einem Prozess nur auf
#  einem Kern. Faeden bringen hier also nichts, Prozesse schon.
#
#  Nicht ueber multiprocessing: das gebaute Programm ist eine einzelne
#  Datei ohne Konsole, und ein Hilfsprozess startet dort das ganze
#  Programm neu. Mit einem eigenen Schalter ist sicher, wo er landet --
#  er macht kein Fenster auf, er liest Pfade und rechnet.

WORKER_FLAG = "--abdruecke"
PARALLEL_AB = 24          # darunter gar nicht erst nachdenken
PARALLEL_PROBE = 6        # so viele werden zum Messen selbst gerechnet
PARALLEL_LOHNT = 8.0      # erst ab so viel geschaetzter Restzeit lohnt es
PROBE_SEKUNDEN = 30.0     # so lange darf die erste Antwort brauchen


def abdruck_sicher(pfad, miniatur):
    """
    Ein Abdruck mit Urteil statt Ausnahme.

    ("ok", (abdruck, breite, hoehe, quelle)), ("nicht", grund) oder
    ("fehler", art). An einer Stelle entschieden, damit der eigene Weg
    und der ueber die Hilfsprozesse nicht auseinanderlaufen koennen.
    """
    try:
        return ("ok", fingerprint(pfad, miniatur=miniatur))
    except NotSupported as grund:
        return ("nicht", str(grund))
    except (OSError, ValueError, struct.error, zlib.error) as grund:
        return ("fehler", type(grund).__name__)


def abdruck_worker():
    """
    Der Hilfsprozess. Pro Zeile ein Auftrag, pro Zeile eine Antwort.

    Hinein: "1<TAB>pfad" (1 = Vorschaubilder erlaubt, 0 = nicht).
    Heraus: "ok<TAB>abdruck<TAB>breite<TAB>hoehe<TAB>quelle<TAB>pfad",
    "nicht<TAB>grund<TAB>pfad" oder "fehler<TAB>art<TAB>pfad".

    Der Pfad steht hinten, weil in Dateinamen ein Tabulator vorkommen
    darf -- vorn wuerde er die Felder verschieben. Ein Zeilenumbruch im
    Namen passt in dieses Protokoll nicht; unter Windows gibt es ihn
    nicht, und wo doch, kommt die Datei hier gar nicht erst zurueck und
    wird vom Aufrufer selbst gerechnet. Falsch wird nichts.

    Gelesen und geschrieben wird auf den Dateinummern 0 und 1, nicht
    ueber sys.stdin/stdout: im fensterlosen Programm sind die beiden
    nicht verlaesslich vorhanden, die Nummern schon, denn der Aufrufer
    haengt dort seine Leitungen ein.
    """
    ein = os.fdopen(0, "rb")
    aus = os.fdopen(1, "wb")
    while True:
        zeile = ein.readline()
        if not zeile:
            break
        roh = zeile.rstrip(b"\r\n")
        if not roh:
            break
        teile = roh.split(b"\t", 1)
        if len(teile) != 2:
            continue
        miniatur = teile[0] == b"1"
        pfad = teile[1].decode("utf-8", "surrogateescape")
        try:
            art, wert = abdruck_sicher(pfad, miniatur)
        except Exception as grund:                      # darf den Helfer nicht umbringen
            art, wert = "fehler", type(grund).__name__
        if art == "ok":
            bits, bw, bh, woher = wert
            antwort = "ok\t{:016x}\t{}\t{}\t{}\t{}".format(bits, bw, bh, woher, pfad)
        else:
            antwort = "{}\t{}\t{}".format(art, str(wert).replace("\t", " "), pfad)
        aus.write(antwort.encode("utf-8", "surrogateescape") + b"\n")
        aus.flush()


def worker_befehl():
    """Wie dasselbe Programm noch einmal zu starten ist."""
    if getattr(sys, "frozen", False):
        return [sys.executable, WORKER_FLAG]
    return [sys.executable, os.path.abspath(__file__), WORKER_FLAG]


def _starte_helfer():
    try:
        werkzeug = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, bufsize=0)
        if os.name == "nt":
            # Kein kurz aufblitzendes schwarzes Fenster je Helfer.
            werkzeug["creationflags"] = 0x08000000     # CREATE_NO_WINDOW
        return subprocess.Popen(worker_befehl(), **werkzeug)
    except (OSError, ValueError):
        return None


def abdruecke_parallel(pfade, miniatur, kerne, job, fortschritt=None):
    """
    Rechnet Abdruecke in Hilfsprozessen und liefert {pfad: ergebnis}.

    ergebnis ist ("ok", (abdruck, breite, hoehe, quelle)),
    ("nicht", grund) oder ("fehler", art).

    Das Ergebnis darf unvollstaendig sein -- es ist sogar der normale
    Fall beim Abbrechen. Wer hier nichts findet, rechnet die Datei wie
    bisher selbst; das ist der Rueckweg, wenn sich auf einem Rechner
    keine Hilfsprozesse starten lassen.

    Der erste Helfer bekommt zuerst allein einen Auftrag. Antwortet er
    nicht innerhalb von PROBE_SEKUNDEN, werden die uebrigen gar nicht
    mehr gestartet: dann stimmt etwas mit dieser Umgebung nicht, und ein
    kaputter Helfer ist besser als acht.
    """
    if not pfade:
        return {}
    kerne = max(1, min(16, kerne))
    marke = b"1\t" if miniatur else b"0\t"
    ergebnisse = queue.Queue()
    helfer = []

    def fuettern(p, meine):
        try:
            for pfad in meine:
                if job.stopped:
                    break
                p.stdin.write(marke + pfad.encode("utf-8", "surrogateescape") + b"\n")
            p.stdin.close()
        except OSError:
            pass

    def lesen(p):
        try:
            for zeile in p.stdout:
                ergebnisse.put(zeile)
        except (OSError, ValueError):
            pass
        finally:
            ergebnisse.put(None)        # dieser Helfer ist fertig

    def anspannen(p, meine):
        helfer.append(p)
        threading.Thread(target=fuettern, args=(p, meine), daemon=True).start()
        threading.Thread(target=lesen, args=(p,), daemon=True).start()

    scheiben = [pfade[k::kerne] for k in range(kerne)]
    erster = _starte_helfer()
    if erster is None:
        return {}
    anspannen(erster, scheiben[0])

    fertig = {}
    offen = len(pfade)
    beendet = 0
    nachgestartet = False
    zeitgrenze = PROBE_SEKUNDEN

    # Zurueck kommt nur, wonach gefragt wurde. Ein Dateiname mit einem
    # Zeilenumbruch darin zerfaellt unterwegs in zwei Zeilen; der Rest
    # davon kaeme sonst als eigener, erfundener Pfad im Ergebnis an.
    gesucht = set(pfade)

    def eintragen(zeile):
        teile = zeile.rstrip(b"\r\n").split(b"\t", 5)
        art = teile[0].decode("ascii", "replace")
        if art == "ok" and len(teile) == 6:
            pfad = teile[5].decode("utf-8", "surrogateescape")
            if pfad in gesucht:
                fertig[pfad] = ("ok", (int(teile[1], 16), int(teile[2]),
                                       int(teile[3]),
                                       teile[4].decode("utf-8", "replace")))
        elif art in ("nicht", "fehler") and len(teile) >= 3:
            pfad = teile[2].decode("utf-8", "surrogateescape")
            if pfad in gesucht:
                fertig[pfad] = (art, teile[1].decode("utf-8", "replace"))

    while beendet < len(helfer) and len(fertig) < offen:
        if job.stopped:
            break
        try:
            zeile = ergebnisse.get(timeout=zeitgrenze)
        except queue.Empty:
            break                       # keine Antwort -- der Aufrufer rechnet selbst
        if zeile is None:
            beendet += 1
            continue
        try:
            eintragen(zeile)
        except (ValueError, IndexError):
            pass
        if fortschritt:
            fortschritt(len(fertig), offen)
        if not nachgestartet:
            # Der erste hat geantwortet, also taugt der Weg auf diesem
            # Rechner. Jetzt die uebrigen dazu.
            nachgestartet = True
            for k in range(1, kerne):
                if not scheiben[k]:
                    continue
                p = _starte_helfer()
                if p is None:
                    break
                anspannen(p, scheiben[k])
            zeitgrenze = 60.0           # ab jetzt nur noch als Notbremse

    for p in helfer:
        try:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)       # abholen, sonst bleibt ein Eintrag stehen
        except (OSError, subprocess.SubprocessError):
            pass
    return fertig


# ------------------------------------------------------------
#  Gruppieren: wer gehoert zu wem
# ------------------------------------------------------------

def _baender(schwelle):
    """
    Zerlegt 64 Bit in Streifen.

    Jeder Vergleich mit jedem waere bei zwanzigtausend Fotos eine
    Viertelmilliarde Paare. Stattdessen: wer sich in hoechstens n Bits
    unterscheidet, muss bei n+1 Streifen in mindestens einem Streifen
    voellig uebereinstimmen -- sonst waere in jedem Streifen ein Fehler,
    das waeren n+1. Verglichen wird also nur, wer sich einen Streifen
    teilt.
    """
    # schwelle + 1 Streifen, immer -- bei Schaerfe "weit" sind das zehn.
    # Eine Obergrenze von acht war hier einmal eingetragen: dann stimmte
    # der Satz oben nicht mehr, und gemessen gingen 1,6 % der Paare im
    # Abstand 9 verloren, also genau die, fuer die man "weit" einschaltet.
    n = max(2, min(64, schwelle + 1))
    grenzen = []
    los = 0
    for i in range(n):
        breite = (64 - los) // (n - i)
        grenzen.append((los, breite))
        los += breite
    return grenzen


# Mehr als so viele VERSCHIEDENE Abdruecke in einem Streifen werden nicht
# mehr gegeneinander gehalten -- das waeren vierhundert Millionen
# Vergleiche. Erreicht wird die Zahl erst, wenn zwanzigtausend Bilder
# einander alle aehneln; dass es passiert ist, wird gemeldet und nicht
# verschwiegen.
EIMER_GRENZE = 20000


def _klassen_und_nachbarn(items, schwelle, fortschritt=None, grenze=EIMER_GRENZE):
    """
    Teilt die Abdruecke in Klassen und sucht die nahen Klassenpaare.

    Zuerst werden voellig gleiche Abdruecke zu einer Klasse
    zusammengefasst, und nur verschiedene Abdruecke kommen in die
    Streifen. Das ist nicht bloss schneller: tausend Fassungen derselben
    Aufnahme landen zwangslaeufig im selben Eimer, und ein Eimer, der
    nach Zahl der Eintraege abgeschnitten wird, verliert genau die
    Gruppe, die man sucht. Hier gemessen: 4001 gleiche Abdruecke ergaben
    vorher null Paare statt acht Millionen.

    Zurueck kommen {abdruck: [index, ...]} in der Reihenfolge von items,
    {abdruck: {abdruck: abstand}} fuer die nahen Klassen, und die Zahl
    der Eimer, die trotzdem zu gross waren.
    """
    klassen = {}
    for i, (_schluessel, bits) in enumerate(items):
        klassen.setdefault(bits, []).append(i)

    grenzen = _baender(schwelle)
    eimer = [{} for _ in grenzen]
    for bits in klassen:
        for b, (los, breite) in enumerate(grenzen):
            teil = (bits >> los) & ((1 << breite) - 1)
            eimer[b].setdefault(teil, []).append(bits)

    nachbarn = {}
    uebergangen = 0
    zaehl = bits_gesetzt
    for b, tabelle in enumerate(eimer):
        for liste in tabelle.values():
            if len(liste) < 2:
                continue
            if len(liste) > grenze:
                uebergangen += 1
                continue
            for ii in range(len(liste)):
                a = liste[ii]
                for jj in range(ii + 1, len(liste)):
                    c = liste[jj]
                    d = zaehl(a ^ c)
                    if d <= schwelle:
                        # Ein Klassenpaar kann in mehreren Streifen
                        # auftauchen; der Eintrag ueberschreibt sich dann
                        # mit demselben Wert.
                        nachbarn.setdefault(a, {})[c] = d
                        nachbarn.setdefault(c, {})[a] = d
        if fortschritt:
            fortschritt(b + 1, len(grenzen))
    return klassen, nachbarn, uebergangen


def find_similar_pairs(items, schwelle, fortschritt=None):
    """
    Alle Paare, die hoechstens schwelle Bits auseinanderliegen.

    items ist eine Liste (schluessel, abdruck); zurueck kommen die
    Abstaende als {(i, j): abstand} mit i < j. Gegen den Vergleich jedes
    mit jedem geprueft: bei 20 000 Abdruecken findet dieser Weg genau
    dieselben Paare in 0,3 Sekunden statt in 106.

    Wer nur Gruppen braucht, nimmt group_similar: bei vielen gleichen
    Bildern ist die Liste aller Paare quadratisch lang, die Gruppen
    nicht.
    """
    klassen, nachbarn, _uebergangen = _klassen_und_nachbarn(
        items, schwelle, fortschritt)
    abstaende = {}
    for liste in klassen.values():
        for ii in range(len(liste)):
            i = liste[ii]
            for jj in range(ii + 1, len(liste)):
                j = liste[jj]
                abstaende[(i, j) if i < j else (j, i)] = 0
    for a, nahe in nachbarn.items():
        for c, d in nahe.items():
            if c < a:
                continue                     # jedes Klassenpaar nur einmal
            for i in klassen[a]:
                for j in klassen[c]:
                    abstaende[(i, j) if i < j else (j, i)] = d
    return abstaende


def group_similar(items, schwelle, fortschritt=None):
    """
    Bildet Gruppen um je eine Fassung herum.

    items muss nach Guete sortiert sein, beste zuerst; die Reihenfolge
    entscheidet, wer eine Gruppe anfuehrt. Jedes Mitglied liegt dann
    hoechstens schwelle Bits von dieser Fassung entfernt.

    Zusammenhaengende Mengen zu bilden -- A zu B, B zu C, also alle drei
    in eine Gruppe -- war der erste Versuch und ging schief: in einem
    Durchlauf ueber 1000 Bilder zog eine Kette zwei voellig verschiedene
    Aufnahmen zusammen, weil eine kleine Fassung beiden nahe lag. In der
    Anzeige stand dann ein Abstand von 9 bei einer Schaerfe von 6. Mit
    einer Anfuehrerin je Gruppe kann das nicht passieren.

    Zurueck kommen die Gruppen und die Zahl der uebergangenen Eimer --
    ist sie nicht null, ist das Ergebnis unvollstaendig, und die Anzeige
    sagt das.
    """
    klassen, nachbarn, uebergangen = _klassen_und_nachbarn(
        items, schwelle, fortschritt)

    vergeben = set()
    gruppen = []
    for i in range(len(items)):
        if i in vergeben:
            continue
        bits = items[i][1]
        # Erst die voellig gleichen, dann die nahen -- in beiden Faellen
        # nach Abstand, damit die naechste Fassung zuerst anklopft.
        kandidaten = [(j, 0) for j in klassen[bits] if j != i]
        for c, d in sorted(nachbarn.get(bits, {}).items(), key=lambda x: x[1]):
            kandidaten.extend((j, d) for j in klassen[c])
        if not kandidaten:
            continue
        gruppe = [(i, 0)]
        vergeben.add(i)
        for j, d in kandidaten:
            if j not in vergeben:
                gruppe.append((j, d))
                vergeben.add(j)
        if len(gruppe) > 1:
            gruppen.append(gruppe)
        else:
            vergeben.discard(i)  # allein ist keine Gruppe; darf spaeter mit
    return gruppen, uebergangen


# ============================================================
#  Kopieren und Verschieben — nie loeschen
# ============================================================

def unique_target(folder, name, claimed=None):
    """
    Haengt eine Nummer an, statt eine vorhandene Datei zu ueberschreiben.

    claimed sammelt die Ziele, die im laufenden Vorhaben schon vergeben
    sind. Ohne diese Menge bekommen zwei gleichnamige Dateien aus
    verschiedenen Quellen dasselbe Ziel: beim Planen existiert noch keine
    von beiden, und die zweite faellt beim Ausfuehren still hinten runter.
    """
    def frei(path):
        if claimed is not None and path.lower() in claimed:
            return False
        return not os.path.exists(long_path(path))

    def nimm(path):
        if claimed is not None:
            claimed.add(path.lower())
        return path

    target = os.path.join(folder, name)
    if frei(target):
        return nimm(target)
    stem, ext = os.path.splitext(name)
    n = 2
    while True:
        cand = os.path.join(folder, "{}_{}{}".format(stem, n, ext))
        if frei(cand):
            return nimm(cand)
        n += 1


def _copy_exclusive(src, dst, size):
    """
    Legt das Ziel im Modus 'x' an: es entsteht nur, wenn es noch nicht
    existiert. Damit fallen Nachfragen und Anlegen in einem Schritt
    zusammen statt in zwei.
    """
    try:
        fdst = open(long_path(dst), "xb", buffering=0)
    except FileExistsError:
        return ("skip", 0)
    written = 0
    try:
        with open(long_path(src), "rb", buffering=0) as fsrc:
            while True:
                block = fsrc.read(COPY_BUFFER)
                if not block:
                    break
                fdst.write(block)
                written += len(block)
        fdst.close()
    except BaseException:
        # Angefangen und nicht fertig geworden -- volle Platte,
        # abgezogene Platte, unlesbare Quelle. Was am Ziel liegt, hat
        # dieses Programm vor Sekunden selbst angelegt und nie zu Ende
        # geschrieben; es gehoert niemandem. Es bleibt nicht liegen:
        # sonst haelt der empfohlene Wiederholungslauf die Huelle fuer
        # die Datei und meldet "schon vorhanden". Das ist die einzige
        # Stelle, an der das Programm etwas entfernt.
        try:
            fdst.close()
        except OSError:
            pass
        try:
            os.remove(long_path(dst))
        except OSError:
            pass
        raise
    try:
        shutil.copystat(long_path(src), long_path(dst))
    except OSError:
        pass
    return ("ok", written or size)


def transfer(items, job, dry_run=True, move=False, workers=DEFAULT_WORKERS):
    """
    items: Liste von (quelle, ziel) oder (quelle, ziel, groesse)

    Kopiert oder verschiebt. Loescht nie. Gibt einen Bericht zurueck.

    Die Zielordner entstehen einmal vorab statt bei jeder Datei erneut,
    und die Dateien laufen ueber mehrere Faeden gleichzeitig — beim
    Kopieren wartet ein Faden ohnehin die meiste Zeit auf die Platte.
    """
    report = {"ok": 0, "skip": 0, "fail": 0, "bytes": 0, "errors": []}
    total = len(items)
    if not total:
        return report
    total_bytes = sum((it[2] if len(it) > 2 else 0) for it in items)

    if not dry_run:
        job.say("Lege Zielordner an …")
        for d in sorted({os.path.dirname(i[1]) for i in items}):
            try:
                os.makedirs(long_path(d), exist_ok=True)
            except OSError:
                pass

    started = time.monotonic()
    seen = {"n": 0, "bytes": 0}

    def one(item):
        if job.stopped:
            return None
        src, dst = item[0], item[1]
        size = item[2] if len(item) > 2 else 0
        try:
            if dry_run:
                return ("skip", 0) if os.path.exists(long_path(dst)) else ("ok", size)
            if move:
                if os.path.exists(long_path(dst)):
                    return ("skip", 0)
                try:
                    os.replace(long_path(src), long_path(dst))
                except OSError:
                    shutil.move(long_path(src), long_path(dst))
                return ("ok", size)
            return _copy_exclusive(src, dst, size)
        except FileExistsError:
            return ("skip", 0)
        except Exception as exc:
            return ("fail", 0, "{} -> {}: {}".format(short_path(src), short_path(dst), exc))

    def account(res):
        if res is None:
            return
        kind = res[0]
        report[kind] += 1
        if kind == "ok":
            report["bytes"] += res[1]
            seen["bytes"] += res[1]
        elif kind == "fail" and len(res) > 2 and len(report["errors"]) < 200:
            report["errors"].append(res[2])
        seen["n"] += 1
        if seen["n"] % 25 == 0 or seen["n"] == total:
            elapsed = max(time.monotonic() - started, 0.001)
            job.stats(seen["n"], total, seen["bytes"], total_bytes,
                      seen["bytes"] / elapsed)

    workers = max(1, int(workers or 1))
    if workers == 1 or dry_run:
        for item in items:
            if job.stopped:
                break
            account(one(item))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, total, CHUNK):
                if job.stopped:
                    break
                for res in pool.map(one, items[start:start + CHUNK]):
                    account(res)
    return report


# ============================================================
#  Hilfsdarstellung
# ============================================================

def fmt_size(b):
    if b >= 1099511627776:
        return "{:.2f} TB".format(b / 1099511627776)
    if b >= 1073741824:
        return "{:.2f} GB".format(b / 1073741824)
    if b >= 1048576:
        return "{:.1f} MB".format(b / 1048576)
    if b >= 1024:
        return "{:.0f} KB".format(b / 1024)
    return "{} B".format(b)


def fmt_count(n):
    return "{:,}".format(n).replace(",", ".")


def fmt_time(seconds):
    seconds = int(max(seconds, 0))
    if seconds < 90:
        return "{} s".format(seconds)
    if seconds < 5400:
        return "{} min".format(round(seconds / 60))
    return "{:.1f} h".format(seconds / 3600).replace(".", ",")


# ============================================================
#  Oberflaeche — gemeinsames Geruest
# ============================================================

class Section(ttk.Frame):
    """Ein Register mit Kopfzeile, Arbeitsflaeche, Fortschritt und Protokoll."""

    def __init__(self, master, app, title, lead):
        super().__init__(master, padding=(14, 12))
        self.app = app
        self.job = None
        self.q = queue.Queue()

        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text=title, style="H1.TLabel").pack(anchor="w")
        ttk.Label(head, text=lead, style="Lead.TLabel", wraplength=980,
                  justify="left").pack(anchor="w", pady=(2, 10))

        self.body = ttk.Frame(self)
        self.body.pack(fill="both", expand=True)

        foot = ttk.Frame(self)
        foot.pack(fill="x", pady=(10, 0))
        self.bar = ttk.Progressbar(foot, mode="determinate")
        self.bar.pack(fill="x")
        line = ttk.Frame(foot)
        line.pack(fill="x", pady=(4, 0))
        self.status = ttk.Label(line, text="Bereit.", style="Status.TLabel")
        self.status.pack(side="left")
        self.detail = ttk.Label(line, text="", style="Detail.TLabel")
        self.detail.pack(side="right")

        self._go = []          # Knoepfe, die einen Vorgang starten
        self._stop = []        # Abbrechen-Knoepfe

    # -- Knoepfe waehrend eines Vorgangs sperren ---------------------

    def wire(self, go=(), stop=()):
        self._go = list(go)
        self._stop = list(stop)
        self._set_running(False)

    def _set_running(self, running):
        for b in self._go:
            try:
                b.configure(state="disabled" if running else "normal")
            except tk.TclError:
                pass
        for b in self._stop:
            try:
                b.configure(state="normal" if running else "disabled")
            except tk.TclError:
                pass

    # -- Arbeitsfaden ------------------------------------------------

    def run(self, target, on_done):
        if self.job and not self.job.stopped:
            messagebox.showinfo(APP_NAME, "Es läuft noch ein Vorgang. Bitte abwarten oder abbrechen.")
            return
        self.job = Job(self.q)
        self._on_done = on_done
        self.bar.configure(value=0, maximum=100)
        self.detail.configure(text="")
        self._set_running(True)

        def wrapper():
            try:
                target(self.job)
            except Exception:
                self.job.failed(traceback.format_exc(limit=3))

        threading.Thread(target=wrapper, daemon=True).start()
        self.after(100, self._pump)

    def stop(self):
        if self.job:
            self.job.cancel()
            self.say("Abbruch angefordert …")

    def _pump(self):
        alive = True
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    self.say(payload)
                elif kind == "progress":
                    done, total = payload
                    self.bar.configure(maximum=max(total, 1), value=done)
                    self.detail.configure(text="{} von {}".format(
                        fmt_count(done), fmt_count(total)))
                elif kind == "stats":
                    done, total, bd, bt, rate = payload
                    self.bar.configure(maximum=max(total, 1), value=done)
                    self.detail.configure(text=self._detail(done, total, bd, bt, rate))
                elif kind == "failed":
                    self.say("Fehler — der Vorgang wurde abgebrochen.")
                    self._set_running(False)
                    self.job = None
                    messagebox.showerror(APP_NAME, payload)
                    alive = False
                elif kind == "done":
                    self._set_running(False)
                    self.bar.configure(value=self.bar["maximum"])
                    # Der Vorgang ist vorbei, also aus der Hand legen. Sonst
                    # haelt run() ihn fuer laufend und weist jeden weiteren
                    # ab -- und genau das ist der uebliche Weg: erst
                    # Probelauf, dann Ausfuehren. Vor dem Rueckruf loesen,
                    # weil manche Rueckrufe gleich den naechsten starten.
                    self.job = None
                    self._on_done(*payload)
                    alive = False
        except queue.Empty:
            pass
        if alive and self.job:
            self.after(100, self._pump)

    @staticmethod
    def _detail(done, total, bytes_done, bytes_total, rate):
        parts = ["{} / {}".format(fmt_count(done), fmt_count(total))]
        if bytes_total:
            parts.append("{} / {}".format(fmt_size(bytes_done), fmt_size(bytes_total)))
        if rate > 0:
            parts.append("{}/s".format(fmt_size(int(rate))))
            rest = bytes_total - bytes_done
            if rest > 0 and bytes_total:
                parts.append("noch {}".format(fmt_time(rest / rate)))
        return "   ·   ".join(parts)

    def say(self, text):
        self.status.configure(text=text)

    def _gleicher_ordner(self):
        """
        Wacht darueber, dass ein Knopf auf den Ordner wirkt, der im Feld
        steht -- und nicht auf den vom vorigen Durchlauf.

        Beim Pruefen aufgefallen: Ordner im Feld geaendert, "Suchen" wies
        ihn ab, weil es ihn nicht gab, und der Knopf daneben haette
        danach die Treffer des vorigen Ordners verschoben. Ein Tippfehler
        im Pfad reicht dafuer aus.
        """
        jetzt = os.path.abspath(self.var_root.get().strip() or ".")
        gesucht = os.path.abspath(getattr(self, "groups_root", "") or ".")
        if jetzt == gesucht:
            return True
        messagebox.showwarning(
            APP_NAME,
            "Die Treffer stammen aus einem anderen Ordner:\n\n{}\n\n"
            "Im Feld steht jetzt:\n\n{}\n\nBitte zuerst neu suchen."
            .format(gesucht, jetzt))
        return False


def pick_folder(title, start=None):
    kwargs = {"title": title, "mustexist": True}
    if start and os.path.isdir(start):
        kwargs["initialdir"] = start
    p = filedialog.askdirectory(**kwargs)
    return p or None


def _sortierwert(wert):
    """
    Zahlen als Zahlen, alles andere als Text.

    Die Tabellen zeigen Zahlen deutsch -- 1.234,56. Wer das als Text
    sortiert, bekommt 1.000 vor 999. Darum erst der Versuch als Zahl,
    und nur wenn der scheitert, der Text in Kleinschreibung.
    """
    roh = (wert or "").strip()
    try:
        return (0, float(roh.replace(".", "").replace(",", ".")), "")
    except ValueError:
        return (1, 0.0, roh.lower())


def _sortieren(tree, columns, spalte, umgekehrt):
    erste = columns[0]

    def schluessel(kennung):
        # Die Zeile "... weitere ausgeblendet" gehoert ans Ende, egal
        # wonach sortiert wird -- sie ist keine Zeile mit Inhalt.
        platzhalter = str(tree.set(kennung, erste)).startswith("…")
        return (platzhalter, _sortierwert(tree.set(kennung, spalte)))

    kinder = sorted(tree.get_children(""), key=schluessel, reverse=umgekehrt)
    for stelle, kennung in enumerate(kinder):
        tree.move(kennung, "", stelle)
    pfeil = "  ▼" if umgekehrt else "  ▲"
    for col in columns:
        tree.heading(col, text=(col + pfeil) if col == spalte else col)
    tree.heading(spalte, command=lambda: _sortieren(tree, columns, spalte, not umgekehrt))


def _weitersuchen(tree, columns, var, melde):
    begriff = var.get().strip().lower()
    if not begriff:
        melde("")
        return
    kinder = list(tree.get_children(""))
    stelle = {k: i for i, k in enumerate(kinder)}
    treffer = [k for k in kinder
               if any(begriff in str(tree.set(k, c)).lower() for c in columns)]
    if not treffer:
        melde("nichts gefunden")
        return
    gewaehlt = tree.selection()
    ab = stelle.get(gewaehlt[-1], -1) if gewaehlt else -1
    weiter = [k for k in treffer if stelle[k] > ab]
    ziel = weiter[0] if weiter else treffer[0]
    tree.selection_set(ziel)
    tree.focus(ziel)
    tree.see(ziel)
    melde("{} von {} Treffern".format(treffer.index(ziel) + 1, len(treffer)))


def make_tree(parent, columns, widths, height=14, suchen=False):
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=height,
                        selectmode="extended")
    for col, w in zip(columns, widths):
        # Klick auf die Spaltenueberschrift sortiert, noch ein Klick
        # dreht um. Sortiert wird nur, was angezeigt wird.
        tree.heading(col, text=col,
                     command=lambda c=col: _sortieren(tree, columns, c, False))
        tree.column(col, width=w, anchor="e" if col in ("Grösse", "MB", "Anzahl") else "w")
    ysb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    xsb = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

    zeile = 0
    if suchen:
        leiste = ttk.Frame(frame)
        leiste.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Label(leiste, text="Suchen").pack(side="left")
        var = tk.StringVar()
        feld = ttk.Entry(leiste, textvariable=var, width=28)
        feld.pack(side="left", padx=6)
        anzeige = ttk.Label(leiste, text="", style="Hint.TLabel")
        anzeige.pack(side="left", padx=8)

        def melde(text):
            anzeige.configure(text=text)

        def los(_ereignis=None):
            _weitersuchen(tree, columns, var, melde)

        ttk.Button(leiste, text="Weiter", command=los).pack(side="left")
        feld.bind("<Return>", los)
        tree.suchfeld = var
        tree.weitersuchen = los
        zeile = 1

    tree.grid(row=zeile, column=0, sticky="nsew")
    ysb.grid(row=zeile, column=1, sticky="ns")
    xsb.grid(row=zeile + 1, column=0, sticky="ew")
    frame.rowconfigure(zeile, weight=1)
    frame.columnconfigure(0, weight=1)
    return frame, tree


MAX_ROWS = 3000


# ============================================================
#  Register 1 — Inventur
# ============================================================

class InventurTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 1 · Inventur",
            "Einen Quellordner einlesen und sehen, was darin steckt: Anzahl, Volumen, "
            "Aufteilung nach Art, und wie viel davon unter der Grenze bleibt. "
            "Es wird nur gelesen.")

        top = ttk.Frame(self.body)
        top.pack(fill="x")
        ttk.Label(top, text="Quelle").pack(side="left")
        self.var_path = tk.StringVar(value=app.recall("inventur"))
        ttk.Entry(top, textvariable=self.var_path).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Label(top, text="Kürzel").pack(side="left")
        self.var_id = tk.StringVar(value="PC1")
        ttk.Entry(top, textvariable=self.var_id, width=8).pack(side="left", padx=(6, 8))
        b_pick = ttk.Button(top, text="Ordner …", command=self.choose)
        b_pick.pack(side="left")
        b_go = ttk.Button(top, text="Einlesen", style="Go.TButton", command=self.start)
        b_go.pack(side="left", padx=6)
        b_stop = ttk.Button(top, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left")
        self.wire(go=(b_pick, b_go), stop=(b_stop,))

        frame, self.tree = make_tree(
            self.body, ("Art", "Anzahl", "Grösse", "davon ≤ Grenze", "über Grenze"),
            (180, 110, 130, 150, 130), height=10)
        frame.pack(fill="both", expand=True, pady=10)

        bottom = ttk.Frame(self.body)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Inventur als CSV sichern", command=self.export).pack(side="left")
        ttk.Button(bottom, text="Register Nicht übernommen sichern",
                   command=self.export_register).pack(side="left", padx=6)
        self.summary = ttk.Label(bottom, text="", style="Sum.TLabel")
        self.summary.pack(side="right")

    def choose(self):
        p = pick_folder("Quellordner wählen", self.app.recall("inventur"))
        if p:
            self.var_path.set(p)
            self.app.remember("inventur", p)

    def start(self):
        root = self.var_path.get().strip()
        if not root or not os.path.isdir(root):
            messagebox.showwarning(APP_NAME, "Bitte zuerst einen vorhandenen Ordner wählen.")
            return
        self.say("Lese …")
        self.run(lambda job: job.done("inv", scan_folder(root, job)), self.finish)

    def finish(self, _kind, entries):
        self.app.set_source(self.var_id.get().strip() or "PC?", self.var_path.get().strip(), entries)
        limit = self.app.limit_bytes()
        stats = {}
        for e in entries:
            junk = is_junk(e)
            key = "— davon ausgeschlossen" if junk else e.cat
            s = stats.setdefault(key, [0, 0, 0, 0])
            s[0] += 1
            s[1] += e.size
            if e.size <= limit:
                s[2] += 1
            else:
                s[3] += 1

        for row in self.tree.get_children():
            self.tree.delete(row)
        order = ["dokument", "bild", "video", "audio", "archiv", "code", "sonstiges",
                 "— davon ausgeschlossen"]
        for key in order:
            if key in stats:
                n, b, under, over = stats[key]
                self.tree.insert("", "end", values=(key, fmt_count(n), fmt_size(b),
                                                    fmt_count(under), fmt_count(over)))
        # Die Videoregel gehoert hier genauso dazu wie in allen anderen
        # Registern. Ohne sie verspricht die Inventur mehr Mitfahrer, als
        # Register 3 dann kopiert -- und widerspricht dem Register der
        # nicht uebernommenen Dateien gleich nebenan.
        skip_video = self.app.var_skip_video.get()
        keep = [e for e in entries
                if not is_junk(e) and e.size <= limit
                and not (skip_video and e.ext in VIDEO_EXTS)]
        kb = sum(e.size for e in keep)
        self.summary.configure(
            text="{} Dateien gelesen · {} · davon fahren {} mit ({})".format(
                fmt_count(len(entries)), fmt_size(sum(e.size for e in entries)),
                fmt_count(len(keep)), fmt_size(kb)))

        # Dateien aus OneDrive, Dropbox oder iCloud, die nur online
        # liegen, sehen im Ordner vollstaendig aus. Beim Kopieren holt
        # Windows sie aus der Wolke -- das dauert, braucht Platz und
        # schlaegt fehl, wenn die Verbindung steht, der Dienst aber
        # nicht. Wer das vorher weiss, stellt sie auf "Immer auf diesem
        # Geraet behalten" und laesst den Abgleich durchlaufen. Wer es
        # nicht weiss, merkt es mitten in Phase 3.
        wolke = [e for e in keep if e.online]
        if wolke:
            self.say("Fertig — aber {} Dateien ({}) liegen nur online. Vor dem "
                     "Sammeln „Immer auf diesem Gerät behalten“ setzen und den "
                     "Abgleich abwarten.".format(
                         fmt_count(len(wolke)), fmt_size(sum(e.size for e in wolke))))
        else:
            self.say("Fertig. Die Zahlen stehen oben, die Auswahl ist für die "
                     "nächsten Register gemerkt.")

    def export(self):
        entries = self.app.current_entries()
        if not entries:
            messagebox.showinfo(APP_NAME, "Erst einen Ordner einlesen.")
            return
        path = filedialog.asksaveasfilename(
            title="Inventur sichern", defaultextension=".csv",
            initialfile="inventur_{}.csv".format(self.app.source_id or "quelle"),
            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        limit = self.app.limit_bytes()
        skip_video = self.app.var_skip_video.get()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["quelle_id", "original_pfad", "dateiname", "endung",
                        "groesse_mb", "geaendert_am", "kategorie", "faehrt_mit"])
            for e in entries:
                mit = "nein" if (is_junk(e) or e.size > limit
                                 or (skip_video and e.ext in VIDEO_EXTS)) else "ja"
                w.writerow([self.app.source_id, e.reldir, e.name, e.ext,
                            "{:.2f}".format(e.size_mb).replace(".", ","),
                            e.date, e.cat, mit])
        self.say("Gesichert: " + path)

    def export_register(self):
        entries = self.app.current_entries()
        if not entries:
            messagebox.showinfo(APP_NAME, "Erst einen Ordner einlesen.")
            return
        path = filedialog.asksaveasfilename(
            title="Register sichern", defaultextension=".csv",
            initialfile="register_nicht_uebernommen.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        limit = self.app.limit_bytes()
        skip_video = self.app.var_skip_video.get()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["quelle_id", "original_pfad", "dateiname", "groesse_mb",
                        "geaendert_am", "grund"])
            for e in entries:
                grund = None
                if is_junk(e):
                    grund = "ausschlussliste"
                elif skip_video and e.ext in VIDEO_EXTS:
                    grund = "video"
                elif e.size > limit:
                    grund = "zu gross"
                if grund:
                    w.writerow([self.app.source_id, e.reldir, e.name,
                                "{:.2f}".format(e.size_mb).replace(".", ","), e.date, grund])
        self.say("Gesichert: " + path)


# ============================================================
#  Register 2 — Regeln
# ============================================================

class RegelnTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 2 · Regeln",
            "Was mitfährt und was nicht. Einmal festgelegt, gilt es für alle übrigen "
            "Register. Die Regeln bleiben gespeichert und stehen beim nächsten Start "
            "wieder da.")

        top = ttk.LabelFrame(self.body, text="Grenzen", padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Dateien höchstens").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=app.var_limit, width=7).grid(row=0, column=1, padx=6)
        ttk.Label(top, text="MB").grid(row=0, column=2, sticky="w")
        ttk.Checkbutton(top, text="Video nicht übernehmen",
                        variable=app.var_skip_video).grid(row=0, column=3, padx=(24, 0))
        ttk.Label(top, text="Gleichzeitige Kopiervorgänge").grid(row=0, column=4, padx=(24, 6))
        ttk.Spinbox(top, from_=1, to=16, width=4,
                    textvariable=app.var_workers).grid(row=0, column=5)
        ttk.Label(top, style="Hint.TLabel",
                  text="4 ist ein guter Wert. Bei einer einzelnen älteren USB-Platte "
                       "kann 1 oder 2 schneller sein — mehr Köpfe, mehr Suchen.").grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))

        lists = ttk.Frame(self.body)
        lists.pack(fill="both", expand=True, pady=10)
        self.boxes = {}
        specs = [
            ("dirs", "Ordner überspringen", "Ein Eintrag je Zeile. Trifft zu, wenn der "
                                            "Pfad ihn enthält."),
            ("exts", "Endungen überspringen", "Ohne Punkt, ein Eintrag je Zeile."),
            ("names", "Dateinamen überspringen", "Vollständiger Name, ein Eintrag je Zeile."),
        ]
        for i, (key, title, hint) in enumerate(specs):
            frame = ttk.LabelFrame(lists, text=title, padding=6)
            frame.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            # Der Hinweis wird zuerst gepackt: sonst nimmt er sich den Platz
            # neben der Liste statt darunter.
            ttk.Label(frame, text=hint, style="Hint.TLabel", wraplength=250).pack(
                side="bottom", anchor="w", fill="x", pady=(6, 0))
            box = tk.Text(frame, width=26, height=14, font=("Consolas", 9),
                          wrap="none", relief="solid", borderwidth=1)
            sb = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
            box.configure(yscrollcommand=sb.set)
            box.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            lists.columnconfigure(i, weight=1)
            self.boxes[key] = box
        lists.rowconfigure(0, weight=1)

        row = ttk.Frame(self.body)
        row.pack(fill="x")
        b_save = ttk.Button(row, text="Regeln übernehmen", style="Go.TButton",
                            command=self.apply)
        b_save.pack(side="left")
        b_reset = ttk.Button(row, text="Auslieferungszustand", command=self.reset)
        b_reset.pack(side="left", padx=6)
        b_test = ttk.Button(row, text="An einem Ordner erproben …", command=self.probe)
        b_test.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        self.wire(go=(b_save, b_reset, b_test), stop=(b_stop,))

        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w", pady=(8, 0))

        self.fill(JUNK_DIRS, sorted(JUNK_EXTS), sorted(JUNK_NAMES))

    # -- Inhalt ------------------------------------------------------

    def fill(self, dirs, exts, names):
        for key, values in (("dirs", dirs), ("exts", exts), ("names", names)):
            box = self.boxes[key]
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(values))

    def read(self, key):
        raw = self.boxes[key].get("1.0", "end").splitlines()
        return [line.strip() for line in raw if line.strip()]

    def apply(self):
        global JUNK_DIRS, JUNK_EXTS, JUNK_NAMES
        JUNK_DIRS = [d.lower() for d in self.read("dirs")]
        JUNK_EXTS = {e.lstrip("*.").lower() for e in self.read("exts")}
        JUNK_NAMES = {n.lower() for n in self.read("names")}
        self.app.persist()
        self.say("Übernommen und gespeichert. Gilt ab sofort für alle Register.")
        self.summary.configure(text="{} Ordnermuster · {} Endungen · {} Dateinamen".format(
            len(JUNK_DIRS), len(JUNK_EXTS), len(JUNK_NAMES)))

    def reset(self):
        if not messagebox.askyesno(APP_NAME, "Die drei Listen auf den Auslieferungszustand "
                                             "zurücksetzen?"):
            return
        self.fill(DEFAULT_JUNK_DIRS, sorted(DEFAULT_JUNK_EXTS), sorted(DEFAULT_JUNK_NAMES))
        self.apply()

    # -- Erprobung ---------------------------------------------------

    def probe(self):
        self.apply()
        folder = pick_folder("Ordner zum Erproben wählen")
        if not folder:
            return

        limit = self.app.limit_bytes()
        skip_video = self.app.var_skip_video.get()

        def work(job):
            job.say("Lese …")
            entries = scan_folder(folder, job)
            res = {"mit": 0, "mit_bytes": 0, "junk": 0, "video": 0, "gross": 0,
                   "gesamt": len(entries), "gesamt_bytes": 0}
            for e in entries:
                res["gesamt_bytes"] += e.size
                if is_junk(e):
                    res["junk"] += 1
                elif skip_video and e.ext in VIDEO_EXTS:
                    res["video"] += 1
                elif e.size > limit:
                    res["gross"] += 1
                else:
                    res["mit"] += 1
                    res["mit_bytes"] += e.size
            job.done("probe", res)

        self.run(work, self.probe_done)

    def probe_done(self, _kind, res):
        anteil = (100.0 * res["mit"] / res["gesamt"]) if res["gesamt"] else 0
        self.summary.configure(
            text="Von {} Dateien ({}) fahren {} mit — {} Prozent, {}.".format(
                fmt_count(res["gesamt"]), fmt_size(res["gesamt_bytes"]),
                fmt_count(res["mit"]), round(anteil), fmt_size(res["mit_bytes"])))
        self.say("Zurückgehalten: {} durch die Listen · {} Video · {} über der Grenze."
                 .format(fmt_count(res["junk"]), fmt_count(res["video"]),
                         fmt_count(res["gross"])))


# ============================================================
#  Register 3 — Sammeln
# ============================================================

class SammelnTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 3 · Sammeln",
            "Aus einem Quellordner alles auf die Sammelplatte kopieren, was den Regeln "
            "entspricht. Erst als Probelauf, dann echt. Die Quelle bleibt unangetastet.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_src = tk.StringVar()
        self.var_dst = tk.StringVar()
        for i, (lab, var, title) in enumerate([
                ("Von", self.var_src, "Quellordner"),
                ("Nach", self.var_dst, "Zielordner auf der Sammelplatte")]):
            ttk.Label(g, text=lab, width=6).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(g, textvariable=var).grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, t=title: self._pick(v, t)).grid(row=i, column=2, pady=3)
        g.columnconfigure(1, weight=1)

        opts = ttk.Frame(self.body)
        opts.pack(fill="x", pady=(10, 0))
        b_dry = ttk.Button(opts, text="Probelauf", command=lambda: self.start(True))
        b_dry.pack(side="left")
        b_go = ttk.Button(opts, text="Wirklich kopieren", style="Go.TButton",
                          command=lambda: self.start(False))
        b_go.pack(side="left", padx=6)
        b_stop = ttk.Button(opts, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left")
        self.wire(go=(b_dry, b_go), stop=(b_stop,))

        frame, self.tree = make_tree(self.body, ("Datei", "Ordner", "MB", "Geändert"),
                                     (260, 380, 90, 110), height=13, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")

    def _pick(self, var, title):
        p = pick_folder(title, var.get() or self.app.recall("sammeln"))
        if p:
            var.set(p)
            self.app.remember("sammeln", p)

    def _plan(self, job, src, dst, limit, skip_video):
        entries = scan_folder(src, job)
        items, chosen = [], []
        for e in entries:
            if is_junk(e):
                continue
            if skip_video and e.ext in VIDEO_EXTS:
                continue
            if e.size > limit:
                continue
            chosen.append(e)
            items.append((e.abspath, os.path.join(dst, e.rel), e.size))
        return items, chosen

    def start(self, dry):
        src, dst = self.var_src.get().strip(), self.var_dst.get().strip()
        if not os.path.isdir(src):
            messagebox.showwarning(APP_NAME, "Der Quellordner fehlt.")
            return
        if not dst:
            messagebox.showwarning(APP_NAME, "Bitte einen Zielordner wählen.")
            return
        if os.path.abspath(dst).lower().startswith(os.path.abspath(src).lower()):
            messagebox.showwarning(APP_NAME, "Das Ziel darf nicht innerhalb der Quelle liegen.")
            return
        if not dry and not messagebox.askyesno(
                APP_NAME,
                "Jetzt wirklich kopieren?\n\nVon:  {}\nNach: {}\n\n"
                "Es wird nur kopiert. In der Quelle ändert sich nichts."
                .format(src, dst)):
            return

        # Alles, was aus der Oberflaeche kommt, wird hier gelesen -- im
        # Faden selbst hat Tkinter darauf nichts zu suchen.
        limit = self.app.limit_bytes()
        skip_video = self.app.var_skip_video.get()
        workers = self.app.workers()

        def work(job):
            job.say("Lese Quelle …")
            items, chosen = self._plan(job, src, dst, limit, skip_video)
            if job.stopped:
                job.done("copy", (None, chosen, True))
                return
            job.say("{} Dateien vorgemerkt.".format(fmt_count(len(items))))
            rep = transfer(items, job, dry_run=dry, move=False, workers=workers)
            job.done("copy", (rep, chosen, dry))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        rep, chosen, dry = payload
        for row in self.tree.get_children():
            self.tree.delete(row)
        for e in chosen[:MAX_ROWS]:
            self.tree.insert("", "end", values=(e.name, e.reldir,
                                                "{:.2f}".format(e.size_mb).replace(".", ","), e.date))
        rest = len(chosen) - MAX_ROWS
        if rest > 0:
            self.tree.insert("", "end", values=("… und {} weitere".format(fmt_count(rest)), "", "", ""))

        if rep is None:
            self.say("Abgebrochen.")
            return
        total = sum(e.size for e in chosen)
        # Was wirklich geschrieben wird: schon Vorhandenes zaehlt nicht
        # mit. Beim Probelauf steht genau das in rep["bytes"].
        noetig = rep["bytes"]
        frei = freier_platz(self.var_dst.get().strip()) if dry else None
        # Nur beim Probelauf: der freie Platz ist eine Beobachtung, kein
        # Versprechen. Nach dem Kopieren ist er ein anderer, und in der
        # Zusammenfassung stuende dann eine Zahl, die sich zwischen
        # Probelauf und Ausfuehrung aendert -- ausgerechnet in der
        # Zeile, an der man die beiden vergleicht.
        platz = ""
        if frei is not None:
            platz = " · braucht {} · frei {}".format(fmt_size(noetig), fmt_size(frei))
        self.summary.configure(text="{} Dateien · {}{}".format(
            fmt_count(len(chosen)), fmt_size(total), platz))
        wolke = [e for e in chosen if e.online]
        wort = "Probelauf" if dry else "Kopiert"
        self.say("{}: {} bereit, {} übersprungen (schon vorhanden), {} fehlgeschlagen. "
                 "Nichts gelöscht.{}".format(
                     wort, fmt_count(rep["ok"]), fmt_count(rep["skip"]),
                     fmt_count(rep["fail"]),
                     " · {} liegen nur online".format(fmt_count(len(wolke))) if wolke else ""))
        # Der Probelauf ist der Moment, in dem es noch etwas nuetzt: wer
        # erst beim Kopieren merkt, dass der Platz nicht reicht, hat
        # Stunden umsonst laufen lassen und einen halb gefuellten
        # Zielordner. Zehn Prozent Luft, weil der Zielordner selbst,
        # die Quarantaene und das Dateisystem auch noch etwas brauchen.
        if dry and frei is not None and noetig > frei * 0.9:
            messagebox.showwarning(
                APP_NAME,
                "Der Platz am Ziel wird knapp.\n\n"
                "Zu kopieren:  {}\nFrei:         {}\n\n"
                "Das reicht nicht oder nur eben. Vor dem Kopieren eine grössere "
                "Platte nehmen oder die Quelle in Abschnitten übertragen — und "
                "daran denken, dass die Quarantäne aus Register 4 später noch "
                "dazukommt.".format(fmt_size(noetig), fmt_size(frei)))
        # Beim Probelauf ist noch Zeit, etwas daran zu aendern -- danach
        # laedt Windows die Dateien mitten im Kopieren aus der Wolke.
        if wolke and dry:
            messagebox.showwarning(
                APP_NAME,
                "{} der vorgemerkten Dateien ({}) liegen nur online — OneDrive, "
                "Dropbox oder iCloud halten hier nur eine Hülle vor.\n\n"
                "Beim Kopieren holt Windows sie einzeln aus der Wolke. Das "
                "dauert, braucht denselben Platz noch einmal, und es schlägt "
                "fehl, wenn der Dienst gerade nicht erreichbar ist.\n\n"
                "Besser vorher: im Explorer den Ordner mit der rechten Maustaste, "
                "„Immer auf diesem Gerät behalten“, und den Abgleich abwarten.".format(
                    fmt_count(len(wolke)), fmt_size(sum(e.size for e in wolke))))
        if rep["errors"]:
            messagebox.showwarning(APP_NAME, "Einige Dateien gingen nicht:\n\n"
                                   + "\n".join(rep["errors"][:12]))


# ============================================================
#  Register 3 — Dubletten
# ============================================================

class DublettenTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 4 · Dubletten",
            "Inhaltsgleiche Dateien finden — über die Prüfsumme, nicht über den Namen. "
            "Die beste Kopie bleibt liegen, die übrigen wandern in die Quarantäne. "
            "Gelöscht wird nichts.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_root = tk.StringVar()
        self.var_quar = tk.StringVar()
        for i, (lab, var, title) in enumerate([
                ("Prüfen", self.var_root, "Sammelplatte oder Ordner"),
                ("Quarantäne", self.var_quar, "Quarantäne-Ordner")]):
            ttk.Label(g, text=lab, width=11).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(g, textvariable=var).grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, t=title: self._pick(v, t)).grid(row=i, column=2, pady=3)
        ttk.Label(g, text="Vorrang").grid(row=2, column=0, sticky="w", pady=3)
        self.var_prio = tk.StringVar()
        ttk.Entry(g, textvariable=self.var_prio).grid(row=2, column=1, sticky="ew", padx=8, pady=3)
        ttk.Label(g, text="Unterordner in Vorrangfolge, mit Komma getrennt — z. B.  PC1, PC2, EXT1",
                  style="Hint.TLabel").grid(row=3, column=1, sticky="w", padx=8)
        g.columnconfigure(1, weight=1)

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(10, 0))
        b_go = ttk.Button(row, text="Suchen", style="Go.TButton", command=self.start)
        b_go.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        b_exp = ttk.Button(row, text="Liste sichern", command=self.export)
        b_exp.pack(side="left")
        b_quar = ttk.Button(row, text="Duplikate in Quarantäne verschieben",
                            command=self.quarantine)
        b_quar.pack(side="left", padx=6)
        self.wire(go=(b_go, b_exp, b_quar), stop=(b_stop,))

        frame, self.tree = make_tree(self.body, ("Rolle", "Datei", "Ordner", "MB", "Gruppe"),
                                     (90, 260, 360, 80, 90), height=13, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")
        self.groups = []
        self.groups_root = ""     # Ordner, aus dem die Treffer stammen

    def _pick(self, var, title):
        p = pick_folder(title, var.get() or self.app.recall("dubletten"))
        if p:
            var.set(p)
            self.app.remember("dubletten", p)

    def start(self):
        root = self.var_root.get().strip()
        if not os.path.isdir(root):
            messagebox.showwarning(APP_NAME, "Bitte einen vorhandenen Ordner wählen.")
            return
        prio = [p.strip() for p in self.var_prio.get().split(",") if p.strip()]

        def work(job):
            job.say("Lese Ordner …")
            entries = [e for e in scan_folder(root, job) if not is_junk(e)]
            job.say("{} Dateien. Suche gleich grosse …".format(fmt_count(len(entries))))
            groups = find_duplicates(entries, job)
            for grp in groups:
                grp.sort(key=lambda e: rank_key(e, prio))
            job.done("dup", (groups, root))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        groups, root = payload
        self.groups = groups
        self.groups_root = root
        for row in self.tree.get_children():
            self.tree.delete(row)
        shown, waste, dupes = 0, 0, 0
        for gi, grp in enumerate(groups, 1):
            for j, e in enumerate(grp):
                if j > 0:
                    dupes += 1
                    waste += e.size
                if shown < MAX_ROWS:
                    self.tree.insert("", "end", values=(
                        "Original" if j == 0 else "Duplikat", e.name, e.reldir,
                        "{:.2f}".format(e.size_mb).replace(".", ","), "G-{:04d}".format(gi)))
                    shown += 1
        if shown >= MAX_ROWS:
            self.tree.insert("", "end", values=("…", "weitere Zeilen ausgeblendet", "", "", ""))
        self.summary.configure(text="{} Gruppen · {} Duplikate · {} doppelt belegt".format(
            fmt_count(len(groups)), fmt_count(dupes), fmt_size(waste)))
        self.say("Fertig. Prüfe die Rollen stichprobenartig, bevor du verschiebst.")

    def export(self):
        if not self.groups:
            messagebox.showinfo(APP_NAME, "Erst suchen.")
            return
        path = filedialog.asksaveasfilename(
            title="Dublettenliste sichern", defaultextension=".csv",
            initialfile="dubletten.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["dup_gruppe", "dup_rolle", "original_pfad", "dateiname",
                        "groesse_mb", "geaendert_am", "pruefsumme"])
            for gi, grp in enumerate(self.groups, 1):
                for j, e in enumerate(grp):
                    w.writerow(["G-{:04d}".format(gi), "original" if j == 0 else "duplikat",
                                e.reldir, e.name, "{:.2f}".format(e.size_mb).replace(".", ","),
                                e.date, e.digest or ""])
        self.say("Gesichert: " + path)

    def quarantine(self):
        if not self.groups or not self._gleicher_ordner():
            if not self.groups:
                messagebox.showinfo(APP_NAME, "Erst suchen.")
            return
        quar = self.var_quar.get().strip()
        if not quar:
            messagebox.showwarning(APP_NAME, "Bitte einen Quarantäne-Ordner wählen.")
            return
        root = os.path.abspath(self.var_root.get().strip())
        items = []
        for grp in self.groups:
            for e in grp[1:]:
                items.append((e.abspath, os.path.join(quar, e.rel), e.size))
        if not items:
            messagebox.showinfo(APP_NAME, "Es gibt nichts zu verschieben.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                "{} Duplikate in die Quarantäne verschieben?\n\nNach: {}\n\n"
                "Die Dateien bleiben vollständig erhalten und lassen sich jederzeit "
                "zurückholen. Gelöscht wird nichts.".format(fmt_count(len(items)), quar)):
            return
        if os.path.abspath(quar).lower().startswith(root.lower()):
            if not messagebox.askyesno(
                    APP_NAME,
                    "Die Quarantäne liegt innerhalb des geprüften Ordners. "
                    "Das funktioniert, aber ein erneuter Suchlauf findet die Dateien wieder.\n\n"
                    "Trotzdem fortfahren?"):
                return
        workers = self.app.workers()
        self.run(lambda job: job.done("quar", transfer(items, job, dry_run=False, move=True,
                                                      workers=workers)),
                 self.after_move)

    def after_move(self, _kind, rep):
        self.say("Verschoben: {} · übersprungen: {} · fehlgeschlagen: {}. Nichts gelöscht."
                 .format(fmt_count(rep["ok"]), fmt_count(rep["skip"]), fmt_count(rep["fail"])))
        if rep["errors"]:
            messagebox.showwarning(APP_NAME, "\n".join(rep["errors"][:12]))


# ============================================================
#  Register 4 — Bilder nach Jahr
# ============================================================

class BilderTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 5 · Bilder nach Jahr",
            "Alle Bilder aus allen Quellen in einen Ordner, sortiert nach Aufnahmejahr. "
            "Das Jahr kommt aus den EXIF-Daten, sonst aus dem Dateinamen, sonst aus dem "
            "Dateidatum. RAW und Schnittprojekte bleiben, wo sie sind.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_src = tk.StringVar()
        self.var_dst = tk.StringVar()
        for i, (lab, var, title) in enumerate([
                ("Von", self.var_src, "Sammelplatte"),
                ("Nach", self.var_dst, "Zielordner für die Bilder")]):
            ttk.Label(g, text=lab, width=6).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(g, textvariable=var).grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, t=title: self._pick(v, t)).grid(row=i, column=2, pady=3)
        g.columnconfigure(1, weight=1)

        opts = ttk.Frame(self.body)
        opts.pack(fill="x", pady=(10, 0))
        self.var_edit = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Bearbeitungsdateien mitnehmen (PSD, XCF, AI, SVG, EPS)",
                        variable=self.var_edit).pack(side="left")
        self.var_copy = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="kopieren statt verschieben", variable=self.var_copy).pack(side="left", padx=14)

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(8, 0))
        b_dry = ttk.Button(row, text="Probelauf", command=lambda: self.start(True))
        b_dry.pack(side="left")
        b_go = ttk.Button(row, text="Ausführen", style="Go.TButton",
                          command=lambda: self.start(False))
        b_go.pack(side="left", padx=6)
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left")
        b_exp = ttk.Button(row, text="Liste sichern", command=self.export)
        b_exp.pack(side="left", padx=6)
        self.wire(go=(b_dry, b_go, b_exp), stop=(b_stop,))

        frame, self.tree = make_tree(self.body, ("Jahr", "Quelle", "Datei", "Ordner", "MB"),
                                     (80, 90, 260, 340, 80), height=12, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")

    def _pick(self, var, title):
        p = pick_folder(title, var.get() or self.app.recall("bilder"))
        if p:
            var.set(p)
            self.app.remember("bilder", p)

    def start(self, dry):
        src, dst = self.var_src.get().strip(), self.var_dst.get().strip()
        if not os.path.isdir(src) or not dst:
            messagebox.showwarning(APP_NAME, "Bitte Quelle und Ziel wählen.")
            return
        move = not self.var_copy.get()
        if not dry and not messagebox.askyesno(
                APP_NAME,
                "Bilder jetzt {}?\n\nNach: {}\n\nGelöscht wird nichts."
                .format("verschieben" if move else "kopieren", dst)):
            return
        take_edit = self.var_edit.get()
        workers = self.app.workers()

        def work(job):
            job.say("Lese …")
            entries = scan_folder(src, job)
            wanted = []
            for e in entries:
                if is_junk(e):
                    continue
                if e.ext in RAW_STAY_EXTS:
                    continue
                if e.ext in IMAGE_MOVE_EXTS or (take_edit and e.ext in EDIT_MOVE_EXTS):
                    wanted.append(e)
            job.say("{} Bilder gefunden. Ermittle Aufnahmejahre …".format(fmt_count(len(wanted))))
            plan, rows = [], []
            claimed = set()
            umbenannt = 0
            for i, e in enumerate(wanted, 1):
                if job.stopped:
                    break
                if i % 200 == 0:
                    job.progress(i, len(wanted))
                    job.say("Jahr {} von {}".format(i, len(wanted)))
                year, source = year_of(e)
                folder = os.path.join(dst, str(year) if year else "_Jahr_unklar")
                target = unique_target(folder, e.name, claimed)
                if os.path.basename(target) != e.name:
                    umbenannt += 1
                plan.append((e.abspath, target, e.size))
                rows.append((str(year) if year else "unklar", source, e,
                             os.path.basename(target)))
            rep = transfer(plan, job, dry_run=dry, move=move, workers=workers)
            job.done("img", (rep, rows, dry, umbenannt))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        rep, rows, dry, umbenannt = payload
        self.rows = rows
        self.dst = self.var_dst.get().strip()
        for r in self.tree.get_children():
            self.tree.delete(r)
        per_year = {}
        for year, source, e, ziel in rows:
            per_year[year] = per_year.get(year, 0) + 1
        for year, source, e, ziel in rows[:MAX_ROWS]:
            self.tree.insert("", "end", values=(year, source, ziel, e.reldir,
                                                "{:.2f}".format(e.size_mb).replace(".", ",")))
        if len(rows) > MAX_ROWS:
            self.tree.insert("", "end", values=("…", "", "weitere ausgeblendet", "", ""))
        unklar = per_year.get("unklar", 0)
        self.summary.configure(text="{} Bilder · {} Jahresordner · {} ohne verwertbares Datum"
                               .format(fmt_count(len(rows)), fmt_count(len(per_year)), fmt_count(unklar)))
        self.say("{}: {} bereit, {} übersprungen, {} fehlgeschlagen{}."
                 .format("Probelauf" if dry else "Fertig", fmt_count(rep["ok"]),
                         fmt_count(rep["skip"]), fmt_count(rep["fail"]),
                         " · {} wegen Namensgleichheit nummeriert".format(fmt_count(umbenannt))
                         if umbenannt else ""))


    def export(self):
        rows = getattr(self, "rows", None)
        if not rows:
            messagebox.showinfo(APP_NAME, "Erst einen Probelauf oder Durchlauf machen.")
            return
        path = filedialog.asksaveasfilename(
            title="Bilderliste sichern", defaultextension=".csv",
            initialfile="bilder.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["quelle_id", "herkunft_pfad", "dateiname", "ziel_name",
                        "groesse_mb", "jahr", "jahr_quelle", "ziel_ordner"])
            for jahr, quelle, e, ziel in rows:
                erste = e.rel.replace("\\", "/").split("/")[0]
                w.writerow([erste, e.reldir, e.name, ziel,
                            "{:.2f}".format(e.size_mb).replace(".", ","),
                            jahr, quelle, jahr])
        self.say("Gesichert: " + path + " — diese Datei liest Register 8 ein.")


# ============================================================
#  Register 5b — Aehnliche Bilder
# ============================================================

HASH_EXTS = set("jpg jpeg png heic heif avif".split())
UNGEPRUEFT_EXTS = set("webp tif tiff bmp gif".split())

# Gemessen an Vorlagen mit bekanntem Ergebnis: dieselbe Aufnahme in anderer
# Groesse oder Kompression liegt bis 4 Bit auseinander, fremde Bilder ab 8.
# Dazwischen liegt die Grenze.
SCHAERFEN = [
    ("streng — nur sehr nahe Fassungen", 3),
    ("normal — empfohlen", 6),
    ("weit — findet mehr, auch Fehlgriffe", 9),
]


def fingerprint_file():
    return os.path.join(os.path.dirname(settings_file()), "bildabdruecke.csv")


def load_fingerprints():
    """Gemerkte Abdruecke: Pfad -> (groesse, geaendert, abdruck, breite, hoehe, quelle)."""
    cache = {}
    try:
        with open(fingerprint_file(), "r", encoding="utf-8") as f:
            for row in csv.reader(f, delimiter=";"):
                if len(row) != 7:
                    continue
                try:
                    cache[row[0]] = (int(row[1]), int(row[2]), int(row[3], 16),
                                     int(row[4]), int(row[5]), row[6])
                except ValueError:
                    continue
    except OSError:
        pass
    return cache


# So viele Abdruecke werden gemerkt. Zwanzigtausend Fotos brauchen ein
# Zwanzigstel davon; die Zahl ist fuer den Fall, dass das Werkzeug ueber
# Jahre an mehreren Rechnern und Platten laeuft.
ABDRUECKE_GRENZE = 400000


def save_fingerprints(cache, benutzt=None, wurzel=None, grenze=ABDRUECKE_GRENZE):
    """
    Merkt die Abdruecke fuer den naechsten Lauf.

    benutzt sind die Pfade, die dieser Durchgang angefasst hat. Daran
    haengen zwei Dinge:

    Reicht der Platz nicht, fliegen die unbenutzten zuerst heraus.
    Vorher brach das Schreiben nach grenze Zeilen in der vorhandenen
    Reihenfolge ab -- das sind die aus der Datei geladenen alten
    Eintraege, und die eben berechneten fielen hinten herunter. Ab dann
    haette jeder weitere Lauf dieselben Bilder neu gerechnet, bei einem
    Foto ohne brauchbare Vorschau anderthalb Sekunden je Stueck.

    Steht wurzel dabei, war der Lauf vollstaendig. Dann sind Eintraege
    unter wurzel, die niemand angefasst hat, Dateien, die dort nicht mehr
    liegen -- verschoben, umbenannt, geloescht. Sie werden vergessen,
    sonst waechst die Datei nur und wird nie kleiner. Bei einem
    abgebrochenen Lauf bleibt wurzel leer und nichts wird vergessen: dort
    ist unangetastet kein Hinweis auf eine fehlende Datei, sondern nur
    darauf, dass es nicht mehr weiterging.
    """
    benutzt = set(benutzt or ())
    # normcase, nicht lower: unter Windows ist der Pfad gleich, wenn er
    # sich nur in der Schreibweise unterscheidet, unter Linux nicht.
    praefix = (os.path.normcase(os.path.join(os.path.abspath(wurzel), ""))
               if wurzel else None)
    vorrang, rest = [], []
    for pfad in cache:
        if pfad in benutzt:
            vorrang.append(pfad)
        elif praefix and os.path.normcase(pfad).startswith(praefix):
            continue
        else:
            rest.append(pfad)
    # Wie bei den Einstellungen: erst daneben, dann in einem Zug an die
    # Stelle. Wer zwei Fenster offen hat, laesst sonst zwei Laeufe
    # gleichzeitig in dieselbe Datei schreiben.
    try:
        path = fingerprint_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        neben = path + ".neu"
        with open(neben, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            for pfad in (vorrang + rest)[:grenze]:
                v = cache[pfad]
                w.writerow([pfad, v[0], v[1], "{:016x}".format(v[2]), v[3], v[4], v[5]])
            f.flush()
            os.fsync(f.fileno())
        os.replace(neben, path)
    except OSError:
        pass


class AehnlicheTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 5b · Ähnliche Bilder",
            "Dieselbe Aufnahme in zwei Auflösungen, einmal beschnitten, einmal neu "
            "gespeichert — das findet keine Prüfsumme. Hier bekommt jedes Bild einen "
            "Fingerabdruck aus seinem eigenen Inhalt; wer dicht beieinanderliegt, "
            "kommt in eine Gruppe. Die Gruppen werden nur angezeigt und notiert. "
            "Gelöscht wird nichts.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_root = tk.StringVar()
        self.var_quar = tk.StringVar()
        for i, (lab, var, title) in enumerate([
                ("Prüfen", self.var_root, "Bilderordner"),
                ("Quarantäne", self.var_quar, "Quarantäne-Ordner")]):
            ttk.Label(g, text=lab, width=11).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(g, textvariable=var).grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, t=title: self._pick(v, t)).grid(row=i, column=2, pady=3)
        g.columnconfigure(1, weight=1)

        opts = ttk.Frame(self.body)
        opts.pack(fill="x", pady=(10, 0))
        ttk.Label(opts, text="Schärfe").pack(side="left")
        self.var_schaerfe = ttk.Combobox(opts, state="readonly", width=34,
                                         values=[s[0] for s in SCHAERFEN])
        self.var_schaerfe.current(1)
        self.var_schaerfe.pack(side="left", padx=(6, 16))
        self.var_thumb = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Vorschaubilder der Kamera nutzen (viel schneller)",
                        variable=self.var_thumb).pack(side="left")
        self.var_kerne = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="mehrere Kerne nutzen",
                        variable=self.var_kerne).pack(side="left", padx=(16, 0))

        ttk.Label(self.body, style="Hint.TLabel", wraplength=980, justify="left",
                  text="Fotos tragen ein kleines Vorschaubild in sich. Daraus ist der "
                       "Fingerabdruck in Millisekunden fertig statt in Sekunden — geprüft "
                       "wurde, dass derselbe Wert herauskommt. Passt das Vorschaubild nicht "
                       "zum Bild, rechnet das Programm von allein das ganze Bild durch.\n"
                       "Gelesen werden JPEG und PNG. Bei HEIC vom iPhone geht nur, was "
                       "als JPEG mit darin liegt — das Bild selbst ist ein Videoeinzelbild "
                       "und bleibt verschlossen; was dabei übrig bleibt, steht unten. "
                       "TIFF, WebP, BMP und GIF werden gezählt, aber nicht verglichen."
                  ).pack(anchor="w", pady=(4, 0))

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(8, 0))
        b_go = ttk.Button(row, text="Suchen", style="Go.TButton", command=self.start)
        b_go.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        b_exp = ttk.Button(row, text="Liste sichern", command=self.export)
        b_exp.pack(side="left")
        b_quar = ttk.Button(row, text="Kleinere Fassungen in Quarantäne",
                            command=self.quarantine)
        b_quar.pack(side="left", padx=6)
        self.wire(go=(b_go, b_exp, b_quar), stop=(b_stop,))

        # Neun Zeilen, nicht zwölf: ueber der Tabelle steht in diesem
        # Register eine Zeile mehr als in den anderen, und bei der
        # kleinsten zulaessigen Fenstergroesse schnitt sonst die
        # Statuszeile unten ab.
        frame, self.tree = make_tree(
            self.body, ("Gruppe", "Rolle", "Datei", "Ordner", "Pixel", "MB", "Abstand", "gelesen"),
            (80, 90, 230, 250, 110, 70, 70, 70), height=9, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")
        self.gruppen = []
        self.groups_root = ""     # Ordner, aus dem die Treffer stammen

    def _pick(self, var, title):
        p = pick_folder(title, var.get() or self.app.recall("aehnlich"))
        if p:
            var.set(p)
            self.app.remember("aehnlich", p)

    def start(self):
        root = self.var_root.get().strip()
        if not os.path.isdir(root):
            messagebox.showwarning(APP_NAME, "Bitte einen vorhandenen Ordner wählen.")
            return
        schwelle = SCHAERFEN[self.var_schaerfe.current()][1]
        thumb = self.var_thumb.get()
        kerne = self.app.workers() if self.var_kerne.get() else 1

        def work(job):
            job.say("Lese Ordner …")
            alle = [e for e in scan_folder(root, job) if not is_junk(e)]
            bilder = [e for e in alle if e.ext in HASH_EXTS]
            andere = sum(1 for e in alle if e.ext in UNGEPRUEFT_EXTS)
            job.say("{} Bilder. Berechne Fingerabdrücke …".format(fmt_count(len(bilder))))

            cache = load_fingerprints()

            def gemerkt(e):
                """Der gemerkte Abdruck, wenn er noch gilt."""
                alt = cache.get(e.abspath)
                # Ohne Vorschaubilder darf kein gemerkter Vorschau-Abdruck
                # durchgehen. Sonst bleibt der Schalter ohne Wirkung,
                # solange die Datei unveraendert ist -- wer dem Ergebnis
                # misstraut und ihn abschaltet, bekaeme dasselbe zurueck.
                if alt and not thumb and alt[5] == "vorschau":
                    return None
                if alt and (alt[0], alt[1]) == (e.size, e.mtime_ns):
                    return alt
                return None

            # Was neu zu rechnen ist, auf die Kerne verteilen. Ein Foto
            # ohne brauchbare Vorschau braucht anderthalb Sekunden; bei
            # Tausenden macht das Stunden aus.
            #
            # Ob es sich lohnt, wird gemessen statt geschaetzt: ein paar
            # Bilder selbst rechnen, dann hochrechnen. Das gebaute
            # Programm ist eine einzelne Datei, und jeder Helfer entpackt
            # sich erst einmal selbst -- bei einer Handvoll schneller
            # Vorschaubilder waere parallel also langsamer. Aus demselben
            # Grund bekommt jeder Helfer eine ganze Scheibe der Arbeit
            # und nicht eine Datei.
            vorab = {}
            offen = [e for e in bilder if gemerkt(e) is None]
            if kerne > 1 and len(offen) >= PARALLEL_AB:
                probe = offen[:PARALLEL_PROBE]
                t_probe = time.time()
                for e in probe:
                    vorab[e.abspath] = abdruck_sicher(e.abspath, thumb)
                je_bild = (time.time() - t_probe) / len(probe)
                rest = offen[PARALLEL_PROBE:]
                if je_bild * len(rest) >= PARALLEL_LOHNT:
                    job.say("{} Abdrücke auf {} Kernen, geschätzt {} …".format(
                        fmt_count(len(rest)), kerne,
                        fmt_time(je_bild * len(rest) / kerne)))
                    vom_helfer = abdruecke_parallel(
                        [e.abspath for e in rest], thumb, kerne, job,
                        lambda a, b: job.progress(a, b))
                    if vom_helfer:
                        vorab.update(vom_helfer)
                    else:
                        job.say("Mehrere Kerne gehen hier nicht — "
                                "rechne der Reihe nach.")
            if job.stopped:
                job.done("sim", (None, 0, 0, 0, 0, 0, 0, 0, root))
                return

            items, fehler, aus_cache, vorschau, ohne_vorschau = [], 0, 0, 0, 0
            benutzt = set()
            t0 = time.time()
            for i, e in enumerate(bilder, 1):
                if job.stopped:
                    break
                if i % 25 == 0 or i == len(bilder):
                    job.progress(i, len(bilder))
                    rest = ""
                    verbraucht = time.time() - t0
                    if verbraucht > 2 and i > aus_cache:
                        je = verbraucht / i
                        rest = " · noch etwa " + fmt_time(je * (len(bilder) - i))
                    job.say("Abdruck {} von {}{}".format(
                        fmt_count(i), fmt_count(len(bilder)), rest))
                alt = gemerkt(e)
                if alt:
                    bits, bw, bh, woher = alt[2], alt[3], alt[4], alt[5]
                    aus_cache += 1
                else:
                    # Entweder liegt das Urteil schon vor -- von einem
                    # Helfer oder aus der Messprobe --, oder es wird hier
                    # gefaellt. Das Urteil selbst sieht in jedem Fall
                    # gleich aus.
                    art, wert = (vorab.get(e.abspath)
                                 or abdruck_sicher(e.abspath, thumb))
                    if art != "ok":
                        # HEIC ohne eingebettetes JPEG ist kein Fehler der
                        # Datei und keiner des Programms -- es ist einfach
                        # verschlossen. Das wird getrennt gezaehlt und
                        # genannt, statt es unter "nicht lesbar" zu verstecken.
                        if art == "nicht" and "Vorschau" in wert:
                            ohne_vorschau += 1
                        else:
                            fehler += 1
                        continue
                    bits, bw, bh, woher = wert
                    cache[e.abspath] = (e.size, e.mtime_ns, bits, bw, bh, woher)
                if woher == "vorschau":
                    vorschau += 1
                benutzt.add(e.abspath)
                items.append((e, bits, bw, bh, woher))
            # Nur nach einem vollstaendigen Lauf darf aufgeraeumt werden:
            # wer abbricht, hat den Rest des Ordners nie angesehen.
            save_fingerprints(cache, benutzt, None if job.stopped else root)

            if job.stopped:
                job.done("sim", (None, 0, 0, 0, 0, 0, 0, 0, root))
                return
            job.say("Vergleiche {} Abdrücke …".format(fmt_count(len(items))))
            # Beste zuerst: die groesste Fassung fuehrt ihre Gruppe an.
            items.sort(key=lambda it: (-(it[2] * it[3]), -it[0].size, len(it[0].rel)))
            rohe, uebergangen = group_similar(
                [(i, it[1]) for i, it in enumerate(items)], schwelle,
                lambda a, b: job.progress(a, b))
            gruppen = [[(items[i][0], items[i][2], items[i][3], items[i][4], d)
                        for i, d in g] for g in rohe]
            gruppen.sort(key=lambda g: -len(g))
            job.done("sim", (gruppen, len(items), fehler, andere, aus_cache,
                             vorschau, ohne_vorschau, uebergangen, root))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        (gruppen, geprueft, fehler, andere, aus_cache, vorschau,
         ohne_vorschau, uebergangen, root) = payload
        self.groups_root = root
        if gruppen is None:
            self.say("Abgebrochen. Die bereits berechneten Abdrücke sind gemerkt.")
            return
        self.gruppen = gruppen
        for r in self.tree.get_children():
            self.tree.delete(r)
        shown, fassungen, belegt = 0, 0, 0
        for gi, grp in enumerate(gruppen, 1):
            for j, (e, bw, bh, woher, d) in enumerate(grp):
                if j > 0:
                    fassungen += 1
                    belegt += e.size
                if shown < MAX_ROWS:
                    self.tree.insert("", "end", values=(
                        "A-{:04d}".format(gi), "beste" if j == 0 else "Fassung",
                        e.name, e.reldir,
                        "{} × {}".format(bw, bh) if bw and bh else "?",
                        "{:.2f}".format(e.size_mb).replace(".", ","),
                        "—" if j == 0 else str(d), woher))
                    shown += 1
        if shown >= MAX_ROWS:
            self.tree.insert("", "end", values=("…", "weitere ausgeblendet", "", "", "", "", "", ""))
        self.summary.configure(
            text="{} Gruppen · {} ähnliche Fassungen · {} belegt · {} Bilder geprüft".format(
                fmt_count(len(gruppen)), fmt_count(fassungen), fmt_size(belegt),
                fmt_count(geprueft)))
        # Die Statuszeile ist eine Zeile und wird nicht umgebrochen — kurz halten.
        teile = []
        if vorschau:
            teile.append("{} per Vorschaubild".format(fmt_count(vorschau)))
        if aus_cache:
            teile.append("{} schon bekannt".format(fmt_count(aus_cache)))
        if ohne_vorschau:
            teile.append("{} HEIC ohne Vorschau".format(fmt_count(ohne_vorschau)))
        if andere:
            teile.append("{} andere Formate".format(fmt_count(andere)))
        if fehler:
            teile.append("{} nicht lesbar".format(fmt_count(fehler)))
        if uebergangen:
            teile.append("unvollständig")
        self.say("Fertig{}{}".format(" — " if teile else ".", " · ".join(teile)))
        if uebergangen:
            # Das darf nicht in einer Statuszeile untergehen: sonst liest
            # sich ein unvollstaendiges Ergebnis wie ein vollstaendiges.
            messagebox.showwarning(
                APP_NAME,
                "In diesem Ordner liegen mehr als {} Bilder, die einander alle "
                "ähneln. So viele konnten nicht gegeneinander gehalten werden; "
                "{} Vergleichsgruppe(n) wurden übergangen.\n\n"
                "Die angezeigten Gruppen stimmen, aber es fehlen welche. Mit "
                "einer strengeren Schärfe oder in kleineren Ordnern wird die "
                "Suche vollständig.".format(fmt_count(EIMER_GRENZE), uebergangen))

    def export(self):
        if not self.gruppen:
            messagebox.showinfo(APP_NAME, "Erst suchen.")
            return
        path = filedialog.asksaveasfilename(
            title="Liste ähnlicher Bilder sichern", defaultextension=".csv",
            initialfile="aehnliche_bilder.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["aehnlich_gruppe", "aehnlich_rolle", "herkunft_pfad", "dateiname",
                        "breite", "hoehe", "groesse_mb", "abstand", "abdruck_quelle"])
            for gi, grp in enumerate(self.gruppen, 1):
                for j, (e, bw, bh, woher, d) in enumerate(grp):
                    w.writerow(["A-{:04d}".format(gi), "beste" if j == 0 else "fassung",
                                e.reldir, e.name, bw, bh,
                                "{:.2f}".format(e.size_mb).replace(".", ","),
                                d, woher])
        self.say("Gesichert: " + path)

    def quarantine(self):
        if not self.gruppen or not self._gleicher_ordner():
            if not self.gruppen:
                messagebox.showinfo(APP_NAME, "Erst suchen.")
            return
        quar = self.var_quar.get().strip()
        if not quar:
            messagebox.showwarning(APP_NAME, "Bitte einen Quarantäne-Ordner wählen.")
            return
        items = []
        for grp in self.gruppen:
            for e, _bw, _bh, _woher, _d in grp[1:]:
                items.append((e.abspath, os.path.join(quar, e.rel), e.size))
        if not items:
            messagebox.showinfo(APP_NAME, "Es gibt nichts zu verschieben.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                "{} kleinere Fassungen in die Quarantäne verschieben?\n\nNach: {}\n\n"
                "Ähnlich ist nicht gleich: hier bleibt ein Rest Urteilssache. "
                "Die Dateien bleiben vollständig erhalten und lassen sich jederzeit "
                "zurückholen. Gelöscht wird nichts.".format(fmt_count(len(items)), quar)):
            return
        root = os.path.abspath(self.var_root.get().strip())
        if os.path.abspath(quar).lower().startswith(root.lower()):
            if not messagebox.askyesno(
                    APP_NAME,
                    "Die Quarantäne liegt innerhalb des geprüften Ordners. "
                    "Das funktioniert, aber ein erneuter Suchlauf findet die Dateien wieder."
                    "\n\nTrotzdem fortfahren?"):
                return
        workers = self.app.workers()
        self.run(lambda job: job.done("quar", transfer(items, job, dry_run=False, move=True,
                                                      workers=workers)),
                 self.after_move)

    def after_move(self, _kind, rep):
        self.say("Verschoben: {} · übersprungen: {} · fehlgeschlagen: {}. Nichts gelöscht."
                 .format(fmt_count(rep["ok"]), fmt_count(rep["skip"]), fmt_count(rep["fail"])))
        if rep["errors"]:
            messagebox.showwarning(APP_NAME, "\n".join(rep["errors"][:12]))


# ============================================================
#  Register 5 — Explorer
# ============================================================

class Pane(ttk.Frame):
    def __init__(self, master, label, on_change):
        super().__init__(master)
        self.entries = []
        self.view = []
        self.root = ""
        self.on_change = on_change

        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text=label, style="PaneId.TLabel").pack(side="left")
        self.path_lbl = ttk.Label(head, text="kein Ordner", style="Hint.TLabel")
        self.path_lbl.pack(side="left", padx=8)
        ttk.Button(head, text="Ordner …", command=self.load).pack(side="right")

        frame, self.tree = make_tree(self, ("Datei", "Ordner", "MB", "Geändert"),
                                     (200, 260, 80, 95), height=15)
        frame.pack(fill="both", expand=True, pady=6)
        self.stats = ttk.Label(self, text="—", style="Hint.TLabel")
        self.stats.pack(anchor="w")

    def load(self):
        p = pick_folder("Ordner wählen", self.root or None)
        if not p:
            return
        job = Job(queue.Queue())
        self.root = p
        self.entries = scan_folder(p, job)
        self.path_lbl.configure(text="{}  ·  {} Dateien".format(
            os.path.basename(p) or p, fmt_count(len(self.entries))))
        self.on_change()

    def show(self, rows):
        self.view = rows
        for r in self.tree.get_children():
            self.tree.delete(r)
        # Jede Zeile bekommt ihre Nummer als Kennung. Ueber die Stelle in
        # der Liste ginge es auch -- bis jemand eine Spalte sortiert oder
        # die Platzhalterzeile anklickt. Die lag vorher an der Stelle der
        # ersten nicht angezeigten Datei, und genau die waere dann
        # kopiert worden: eine, die niemand gesehen und gewaehlt hat.
        for i, e in enumerate(rows[:MAX_ROWS]):
            self.tree.insert("", "end", iid=str(i),
                             values=(e.name, e.reldir,
                                     "{:.2f}".format(e.size_mb).replace(".", ","), e.date))
        if len(rows) > MAX_ROWS:
            self.tree.insert("", "end", iid="mehr", values=("… {} weitere".format(
                fmt_count(len(rows) - MAX_ROWS)), "", "", ""))
        self.stats.configure(text="{} von {} Dateien · {}".format(
            fmt_count(len(rows)), fmt_count(len(self.entries)),
            fmt_size(sum(e.size for e in rows))))

    def selected(self):
        gewaehlt = []
        for kennung in self.tree.selection():
            if kennung.isdigit() and int(kennung) < len(self.view):
                gewaehlt.append(self.view[int(kennung)])
        return gewaehlt


class ExplorerTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Explorer · zwei Ordner nebeneinander",
            "Filtern nach Name, Grösse, Datum und Art. Vergleichen, was auf welcher Seite "
            "fehlt. Auswahl von einer Seite zur anderen kopieren. Ohne Löschfunktion.")

        f = ttk.LabelFrame(self.body, text="Filter", padding=8)
        f.pack(fill="x")
        self.var_name = tk.StringVar()
        self.var_min = tk.StringVar()
        self.var_max = tk.StringVar()
        self.var_from = tk.StringVar()
        self.var_to = tk.StringVar()
        self.var_ext = tk.StringVar()
        self.var_cat = tk.StringVar(value="alle")
        self.var_cmp = tk.StringVar(value="alle zeigen")
        self.var_junk = tk.BooleanVar(value=True)

        # Zwei Zeilen zu je drei Feldpaaren — so bleibt auch im schmalsten
        # zugelassenen Fenster jedes Feld vollstaendig sichtbar.
        fields = [
            (0, "Name enthält", self.var_name, 24),
            (0, "MB von", self.var_min, 8), (0, "bis", self.var_max, 8),
            (1, "Datum von", self.var_from, 12), (1, "bis", self.var_to, 12),
            (1, "Endungen", self.var_ext, 18),
        ]
        cols = {0: 0, 1: 0}
        for row_i, lab, var, width in fields:
            ttk.Label(f, text=lab).grid(row=row_i, column=cols[row_i], sticky="e",
                                        padx=(8, 3), pady=(0 if row_i == 0 else 6, 0))
            ttk.Entry(f, textvariable=var, width=width).grid(
                row=row_i, column=cols[row_i] + 1, sticky="w",
                pady=(0 if row_i == 0 else 6, 0))
            var.trace_add("write", lambda *a: self.refresh())
            cols[row_i] += 2

        ttk.Label(f, text="Art").grid(row=0, column=6, sticky="e", padx=(16, 3))
        cb = ttk.Combobox(f, textvariable=self.var_cat, width=13, state="readonly",
                          values=["alle"] + list(CATS.keys()) + ["sonstiges"])
        cb.grid(row=0, column=7, sticky="w")
        ttk.Label(f, text="Vergleich").grid(row=1, column=6, sticky="e", padx=(16, 3), pady=(6, 0))
        cb2 = ttk.Combobox(f, textvariable=self.var_cmp, width=18, state="readonly",
                           values=["alle zeigen", "nur hier vorhanden", "auf beiden Seiten",
                                   "Grösse weicht ab"])
        cb2.grid(row=1, column=7, sticky="w", pady=(6, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        cb2.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        # Eigene Zeile statt einer weiteren Spalte: sonst schiebt sich beides
        # im schmalen Fenster ueber den rechten Rand hinaus.
        extra = ttk.Frame(f)
        extra.grid(row=2, column=0, columnspan=8, sticky="w", padx=(8, 0), pady=(8, 0))
        ttk.Checkbutton(extra, text="Ausschlussliste anwenden", variable=self.var_junk,
                        command=self.refresh).pack(side="left")
        ttk.Button(extra, text="Voreinstellung Phase 2",
                   command=self.preset).pack(side="left", padx=(16, 0))

        panes = ttk.Frame(self.body)
        panes.pack(fill="both", expand=True, pady=10)
        self.a = Pane(panes, "Seite A", self.refresh)
        self.b = Pane(panes, "Seite B", self.refresh)
        self.a.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self.b.pack(side="left", fill="both", expand=True, padx=(5, 0))

        act = ttk.Frame(self.body)
        act.pack(fill="x")
        b_ab = ttk.Button(act, text="Auswahl A → B kopieren", style="Go.TButton",
                          command=lambda: self.copy("a", "b"))
        b_ab.pack(side="left")
        b_ba = ttk.Button(act, text="Auswahl B → A kopieren", style="Go.TButton",
                          command=lambda: self.copy("b", "a"))
        b_ba.pack(side="left", padx=6)
        b_csv = ttk.Button(act, text="Auswahl als CSV sichern", command=self.export)
        b_csv.pack(side="left")
        b_stop = ttk.Button(act, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        # Als einziges Register hatte der Explorer seine Knoepfe nicht
        # angemeldet: waehrend des Kopierens blieb alles bedienbar, und
        # einen Abbrechen-Knopf gab es gar nicht.
        self.wire(go=(b_ab, b_ba, b_csv), stop=(b_stop,))
        ttk.Label(act, text="Mehrfachauswahl mit Strg oder Umschalt. Gelöscht wird nie.",
                  style="Hint.TLabel").pack(side="right")

    def preset(self):
        self.var_name.set("")
        self.var_min.set("")
        self.var_max.set(str(int(self.app.limit_mb())))
        self.var_from.set("")
        self.var_to.set("")
        self.var_ext.set("")
        self.var_cat.set("alle")
        self.var_junk.set(True)
        self.refresh()

    @staticmethod
    def _num(text):
        try:
            return float(text.replace(",", ".")) * 1048576
        except ValueError:
            return None

    @staticmethod
    def _day(text):
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                return datetime.strptime(text.strip(), fmt).timestamp()
            except ValueError:
                continue
        return None

    def refresh(self, *_):
        name = self.var_name.get().strip().lower()
        lo, hi = self._num(self.var_min.get()), self._num(self.var_max.get())
        d1, d2 = self._day(self.var_from.get()), self._day(self.var_to.get())
        if d2:
            d2 += 86399
        exts = {x.strip().lstrip("*.").lower() for x in
                re.split(r"[\s,;]+", self.var_ext.get()) if x.strip()}
        cat = self.var_cat.get()
        cmp_mode = self.var_cmp.get()
        junk = self.var_junk.get()

        def matches(e):
            if junk and is_junk(e):
                return False
            if name:
                if "*" in name:
                    rx = "^" + ".*".join(re.escape(p) for p in name.split("*")) + "$"
                    if not re.match(rx, e.name.lower()):
                        return False
                elif name not in e.name.lower():
                    return False
            if lo is not None and e.size < lo:
                return False
            if hi is not None and e.size > hi:
                return False
            if d1 is not None and e.mtime < d1:
                return False
            if d2 is not None and e.mtime > d2:
                return False
            if exts and e.ext not in exts:
                return False
            if cat != "alle" and e.cat != cat:
                return False
            return True

        idx_a = {e.rel.lower(): e for e in self.a.entries}
        idx_b = {e.rel.lower(): e for e in self.b.entries}

        def compare(e, other):
            if cmp_mode == "alle zeigen":
                return True
            m = other.get(e.rel.lower())
            if cmp_mode == "nur hier vorhanden":
                return m is None
            if cmp_mode == "auf beiden Seiten":
                return m is not None
            if cmp_mode == "Grösse weicht ab":
                return m is not None and m.size != e.size
            return True

        self.a.show([e for e in self.a.entries if matches(e) and compare(e, idx_b)])
        self.b.show([e for e in self.b.entries if matches(e) and compare(e, idx_a)])
        self.say("Bereit.")

    def copy(self, src, dst):
        s = getattr(self, src)
        t = getattr(self, dst)
        picked = s.selected()
        if not picked:
            messagebox.showinfo(APP_NAME, "Erst Zeilen in der Liste markieren.")
            return
        if not t.root:
            messagebox.showinfo(APP_NAME, "Die Zielseite hat noch keinen Ordner.")
            return
        if not messagebox.askyesno(
                APP_NAME, "{} Dateien kopieren?\n\nNach: {}\n\nEs wird nur kopiert."
                .format(fmt_count(len(picked)), t.root)):
            return
        items = [(e.abspath, os.path.join(t.root, e.rel), e.size) for e in picked]
        workers = self.app.workers()
        self.run(lambda job: job.done("cp", transfer(items, job, dry_run=False, move=False,
                                                     workers=workers)),
                 lambda k, rep: self.say(
                     "Kopiert: {} · übersprungen: {} · fehlgeschlagen: {}. Nichts gelöscht."
                     .format(fmt_count(rep["ok"]), fmt_count(rep["skip"]), fmt_count(rep["fail"]))))

    def export(self):
        rows = [("A", e) for e in self.a.selected()] + [("B", e) for e in self.b.selected()]
        if not rows:
            rows = [("A", e) for e in self.a.view] + [("B", e) for e in self.b.view]
        if not rows:
            messagebox.showinfo(APP_NAME, "Nichts zu sichern.")
            return
        path = filedialog.asksaveasfilename(
            title="Auswahl sichern", defaultextension=".csv",
            initialfile="auswahl.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["seite", "ordner", "dateiname", "endung", "groesse_mb",
                        "geaendert_am", "kategorie"])
            for side, e in rows:
                w.writerow([side, e.reldir, e.name, e.ext,
                            "{:.2f}".format(e.size_mb).replace(".", ","), e.date, e.cat])
        self.say("Gesichert: " + path)


# ============================================================
#  Register 6 — Kategorien
# ============================================================

KATEGORIEN = ["01_Dokumente", "02_Bilder_RAW", "03_Audio", "04_Projekte",
              "05_Code", "06_Archive", "07_Sonstiges"]

CAT2ORDNER = {
    "dokument": "01_Dokumente",
    "audio": "03_Audio",
    "code": "05_Code",
    "archiv": "06_Archive",
    "sonstiges": "07_Sonstiges",
}


def folder_survey(entries, depth=2):
    """
    Fasst die Dateien zu Ordnern der gewuenschten Tiefe zusammen und
    schlaegt je Ordner eine Kategorie vor — die Art, die dort das meiste
    Volumen ausmacht. Volumen statt Anzahl, weil hundert Vorschaubilder
    neben zehn Vertraegen sonst die Zuordnung kippen.
    """
    buckets = {}
    for e in entries:
        parts = e.rel.replace("\\", "/").split("/")
        if len(parts) <= depth:
            key = "/".join(parts[:-1]) or "."
        else:
            key = "/".join(parts[:depth])
        b = buckets.setdefault(key, {"n": 0, "bytes": 0, "cats": {}})
        b["n"] += 1
        b["bytes"] += e.size
        cat = e.cat
        if cat == "bild":
            cat = "bild_raw" if e.ext in RAW_STAY_EXTS else "bild"
        b["cats"][cat] = b["cats"].get(cat, 0) + e.size

    rows = []
    for key in sorted(buckets):
        b = buckets[key]
        best = max(b["cats"].items(), key=lambda kv: kv[1])[0] if b["cats"] else "sonstiges"
        if best == "bild_raw":
            ziel = "02_Bilder_RAW"
        elif best in ("bild", "video"):
            ziel = "07_Sonstiges"
        else:
            ziel = CAT2ORDNER.get(best, "07_Sonstiges")
        rows.append({"pfad": key, "n": b["n"], "bytes": b["bytes"],
                     "art": best, "ziel": ziel})
    return rows


class KategorienTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 7 · Kategorien",
            "Ordner statt Einzeldateien einsortieren. Das Programm schlägt je Ordner eine "
            "Kategorie vor — nach dem Volumen, nicht nach der Anzahl. Doppelklick auf eine "
            "Zeile ändert den Vorschlag, dann wird in einem Zug verschoben.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_root = tk.StringVar()
        ttk.Label(g, text="Quelle", width=8).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=self.var_root).grid(row=0, column=1, sticky="ew", padx=8, pady=3)
        ttk.Button(g, text="…", width=4,
                   command=lambda: self._pick(self.var_root)).grid(row=0, column=2, pady=3)
        ttk.Label(g, text="Der Ordner einer Quelle, z. B.  G:\\Meine Ablage\\"
                          "Andreas_2026_Dateiverwaltung\\10_PC1",
                  style="Hint.TLabel").grid(row=1, column=1, sticky="w", padx=8)
        g.columnconfigure(1, weight=1)

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(10, 0))
        ttk.Label(row, text="Ebene").pack(side="left")
        self.var_depth = tk.StringVar(value="2")
        ttk.Combobox(row, textvariable=self.var_depth, width=4, state="readonly",
                     values=["1", "2", "3"]).pack(side="left", padx=(4, 12))
        b_go = ttk.Button(row, text="Vorschläge berechnen",
                          style="Go.TButton", command=self.start)
        b_go.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        b_exp = ttk.Button(row, text="Ordnerregister sichern", command=self.export)
        b_exp.pack(side="left")
        b_mv = ttk.Button(row, text="Jetzt verschieben", command=self.apply)
        b_mv.pack(side="left", padx=6)
        self.wire(go=(b_go, b_exp, b_mv), stop=(b_stop,))

        frame, self.tree = make_tree(self.body, ("Ordner", "Dateien", "Grösse", "Art", "Ziel"),
                                     (420, 90, 110, 110, 150), height=14, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.tree.bind("<Double-1>", self.edit_row)

        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")
        self.rows = []
        self.entries = []

    def _pick(self, var):
        p = pick_folder("Ordner wählen", var.get() or self.app.recall("kategorien"))
        if p:
            var.set(p)
            self.app.remember("kategorien", p)

    def start(self):
        root = self.var_root.get().strip()
        if not os.path.isdir(root):
            messagebox.showwarning(APP_NAME, "Bitte einen vorhandenen Ordner wählen.")
            return
        depth = int(self.var_depth.get())

        def work(job):
            job.say("Lese …")
            entries = [e for e in scan_folder(root, job) if not is_junk(e)]
            job.say("Fasse zu Ordnern zusammen …")
            job.done("kat", (entries, folder_survey(entries, depth)))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        self.entries, self.rows = payload
        self.refresh_tree()
        offen = sum(1 for r in self.rows if r["ziel"] == "07_Sonstiges")
        self.summary.configure(
            text="{} Ordner · {} landen in 07_Sonstiges und wollen angesehen werden"
            .format(fmt_count(len(self.rows)), fmt_count(offen)))
        self.say("Doppelklick auf eine Zeile ändert das Ziel. Erst dann verschieben.")

    def refresh_tree(self):
        for r in self.tree.get_children():
            self.tree.delete(r)
        for i, r in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(i),
                             values=(r["pfad"], fmt_count(r["n"]), fmt_size(r["bytes"]),
                                     r["art"], r["ziel"]))

    def edit_row(self, _ev):
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        cur = self.rows[idx]["ziel"]
        nxt = KATEGORIEN[(KATEGORIEN.index(cur) + 1) % len(KATEGORIEN)] \
            if cur in KATEGORIEN else KATEGORIEN[0]
        self.rows[idx]["ziel"] = nxt
        self.tree.item(sel[0], values=(self.rows[idx]["pfad"], fmt_count(self.rows[idx]["n"]),
                                       fmt_size(self.rows[idx]["bytes"]),
                                       self.rows[idx]["art"], nxt))

    def apply(self):
        if not self.rows:
            messagebox.showinfo(APP_NAME, "Erst Vorschläge berechnen.")
            return
        root = os.path.abspath(self.var_root.get().strip())
        items = []
        for r in self.rows:
            if r["pfad"] in (".", "") or r["pfad"] in KATEGORIEN:
                continue
            if r["pfad"].split("/")[0] in KATEGORIEN:
                continue
            src = os.path.join(root, r["pfad"].replace("/", os.sep))
            dst = os.path.join(root, r["ziel"], os.path.basename(r["pfad"]))
            if os.path.isdir(long_path(src)):
                items.append((src, dst))
        # Die tiefsten zuerst. Ein Ordner kann in einem anderen liegen,
        # der ebenfalls umzieht -- liegen lose Dateien direkt in PC1,
        # bekommt PC1 eine eigene Zeile neben PC1/Fotos. Zieht PC1
        # zuerst, nimmt es Fotos mit, und der eigene Vorschlag fuer
        # Fotos geht ins Leere: es landet unter der Kategorie des
        # Elternordners, und der Lauf meldet nur "fehlgeschlagen". Von
        # innen nach aussen kommt jeder Ordner dorthin, wo sein eigener
        # Vorschlag ihn haben will.
        items.sort(key=lambda paar: paar[0].replace("/", os.sep).count(os.sep),
                   reverse=True)
        if not items:
            messagebox.showinfo(APP_NAME, "Es gibt nichts zu verschieben — "
                                          "vermutlich ist schon alles einsortiert.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                "{} Ordner in ihre Kategorien verschieben?\n\nInnerhalb von:\n{}\n\n"
                "Die Ordner bleiben vollständig erhalten, sie liegen danach eine Ebene "
                "tiefer. Gelöscht wird nichts.".format(fmt_count(len(items)), root)):
            return

        def work(job):
            rep = {"ok": 0, "skip": 0, "fail": 0, "bytes": 0, "errors": []}
            for i, (src, dst) in enumerate(items, 1):
                if job.stopped:
                    break
                job.progress(i, len(items))
                job.say("Verschiebe {} von {}".format(i, len(items)))
                try:
                    if os.path.exists(long_path(dst)):
                        rep["skip"] += 1
                        continue
                    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
                    shutil.move(long_path(src), long_path(dst))
                    rep["ok"] += 1
                except Exception as exc:
                    rep["fail"] += 1
                    if len(rep["errors"]) < 200:
                        rep["errors"].append("{}: {}".format(short_path(src), exc))
            job.done("mv", rep)

        self.run(work, lambda k, rep: self.say(
            "Verschoben: {} · übersprungen: {} · fehlgeschlagen: {}. Nichts gelöscht."
            .format(fmt_count(rep["ok"]), fmt_count(rep["skip"]), fmt_count(rep["fail"]))))

    def export(self):
        if not self.rows:
            messagebox.showinfo(APP_NAME, "Erst Vorschläge berechnen.")
            return
        path = filedialog.asksaveasfilename(
            title="Ordnerregister sichern", defaultextension=".csv",
            initialfile="ordnerregister.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["ordner_id", "ziel_pfad", "anzahl_dateien", "tags",
                        "aufbewahrung", "wichtigkeit", "geprueft_am"])
            for i, r in enumerate(self.rows, 1):
                w.writerow(["O-{:03d}".format(i),
                            "{}/{}".format(r["ziel"], os.path.basename(r["pfad"])),
                            r["n"], "", "", "", ""])
        self.say("Gesichert: " + path + " — Tags und Aufbewahrung füllst du in Sheets.")


# ============================================================
#  Register 7 — Index zusammenführen
# ============================================================

def read_csv_rows(path):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, "r", newline="", encoding=enc) as f:
                sample = f.read(4096)
                f.seek(0)
                delim = ";" if sample.count(";") >= sample.count(",") else ","
                return list(csv.DictReader(f, delimiter=delim))
        except (UnicodeDecodeError, OSError):
            continue
    return []


class IndexTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 8 · Index",
            "Aus dem fertigen Archiv und den Listen der vorherigen Register eine einzige "
            "Index-Datei bauen — mit allen achtzehn Spalten. Was von Hand kommt, bleibt leer: "
            "Tags, Aufbewahrung, Status und Notiz füllst du danach in Sheets.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_root = tk.StringVar()
        self.var_dup = tk.StringVar()
        self.var_img = tk.StringVar()
        self.var_sim = tk.StringVar()
        rows = [
            ("Archiv", self.var_root, "folder", "Der fertige Zielordner — Sammelplatte oder Drive"),
            ("Dubletten", self.var_dup, "file", "dubletten.csv aus Register 4 — freiwillig"),
            ("Bilder", self.var_img, "file", "bilder.csv aus Register 5 — freiwillig"),
            ("Ähnliche", self.var_sim, "file", "aehnliche_bilder.csv aus Register 5b — freiwillig"),
        ]
        for i, (lab, var, kind, hint) in enumerate(rows):
            ttk.Label(g, text=lab, width=10).grid(row=i * 2, column=0, sticky="w", pady=(3, 0))
            ttk.Entry(g, textvariable=var).grid(row=i * 2, column=1, sticky="ew", padx=8, pady=(3, 0))
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, k=kind: self._pick(v, k)).grid(row=i * 2, column=2, pady=(3, 0))
            ttk.Label(g, text=hint, style="Hint.TLabel").grid(row=i * 2 + 1, column=1, sticky="w", padx=8)
        g.columnconfigure(1, weight=1)

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(10, 0))
        b_go = ttk.Button(row, text="Index bauen", style="Go.TButton", command=self.start)
        b_go.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        b_exp = ttk.Button(row, text="Index sichern", command=self.export)
        b_exp.pack(side="left")
        self.wire(go=(b_go, b_exp), stop=(b_stop,))

        frame, self.tree = make_tree(
            self.body, ("datei_id", "quelle_id", "dateiname", "kategorie", "MB", "dup_rolle"),
            (90, 90, 280, 130, 80, 100), height=13, suchen=True)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")
        self.index = []

    def _pick(self, var, kind):
        p = pick_folder("Ordner wählen") if kind == "folder" else \
            filedialog.askopenfilename(title="CSV wählen", filetypes=[("CSV", "*.csv"), ("Alle", "*.*")])
        if p:
            var.set(p)

    def start(self):
        root = self.var_root.get().strip()
        if not os.path.isdir(root):
            messagebox.showwarning(APP_NAME, "Bitte den Archivordner wählen.")
            return
        dup_csv, img_csv = self.var_dup.get().strip(), self.var_img.get().strip()
        sim_csv = self.var_sim.get().strip()

        def work(job):
            job.say("Lese Archiv …")
            entries = [e for e in scan_folder(root, job) if not is_junk(e)]

            # Verknuepft wird ueber Pfad UND Name — das ist je Zeile
            # eindeutig. Name und Groesse allein reichen nicht: eine
            # Sicherungskopie traegt denselben Namen wie ihr Original, und
            # eine unbeteiligte Datei kann zufaellig beides teilen. Dann
            # bekaeme sie eine Dubletten-Angabe, die ihr nicht gehoert.
            AMBIG = object()

            def merke(tabelle, schluessel, zeile):
                if schluessel in tabelle and tabelle[schluessel] is not zeile:
                    tabelle[schluessel] = AMBIG      # mehrdeutig, also unbrauchbar
                else:
                    tabelle[schluessel] = zeile

            def hole(tabelle, schluessel):
                z = tabelle.get(schluessel)
                return None if z is AMBIG else z

            dup_by_path, dup_hits, sim_hits = {}, 0, 0
            if dup_csv and os.path.isfile(dup_csv):
                job.say("Lese Dublettenliste …")
                for r in read_csv_rows(dup_csv):
                    pfad = (r.get("original_pfad") or "").replace("\\", "/").lower()
                    dup_by_path[(pfad, r.get("dateiname", "").lower())] = r

            # Bilder liegen im Archiv in Jahresordnern, ihr Herkunftspfad
            # steht nur in dieser Liste. Der Schluessel enthaelt darum auch
            # den Jahresordner: eine Datei ausserhalb davon kann gar nicht
            # zufaellig darauf passen.
            img_by_ziel = {}
            if img_csv and os.path.isfile(img_csv):
                job.say("Lese Bilderliste …")
                for r in read_csv_rows(img_csv):
                    mb = (r.get("groesse_mb") or "").replace(",", ".")
                    ziel = (r.get("ziel_name") or r.get("dateiname") or "").lower()
                    merke(img_by_ziel, ((r.get("jahr") or "").lower(), ziel, mb), r)

            # Register 5b laeuft ueber den Bilderordner, der Index oft ueber
            # das ganze Archiv darueber. Der Schluessel ist darum der
            # Dateiname und der Ordner, in dem die Datei unmittelbar liegt --
            # der ist in beiden Faellen derselbe. Wird er mehrdeutig, bleibt
            # die Spalte leer; eine falsche Angabe waere schlimmer als keine.
            sim_by_key = {}
            if sim_csv and os.path.isfile(sim_csv):
                job.say("Lese Liste ähnlicher Bilder …")
                for r in read_csv_rows(sim_csv):
                    ordner = (r.get("herkunft_pfad") or "").replace("\\", "/").rstrip("/")
                    merke(sim_by_key, (ordner.rsplit("/", 1)[-1].lower(),
                                       (r.get("dateiname") or "").lower()), r)

            job.say("Baue Index …")
            out = []
            for i, e in enumerate(entries, 1):
                if job.stopped:
                    break
                if i % 2000 == 0:
                    job.progress(i, len(entries))
                parts = e.rel.replace("\\", "/").split("/")
                quelle = parts[0] if len(parts) > 1 else ""
                mb = "{:.2f}".format(e.size_mb)
                name = e.name.lower()
                pfad = e.reldir.replace("\\", "/").lower()
                jahr = pfad.rsplit("/", 1)[-1]
                img = hole(img_by_ziel, (jahr, name, mb))
                if img:
                    # ueber die verzeichnete Herkunft zurueck zur Dublettenzeile
                    d = dup_by_path.get(
                        ((img.get("herkunft_pfad") or "").replace("\\", "/").lower(),
                         (img.get("dateiname") or "").lower()))
                else:
                    d = dup_by_path.get((pfad, name))
                if d:
                    dup_hits += 1
                sim = hole(sim_by_key, (jahr, name))
                if sim:
                    sim_hits += 1
                out.append({
                    "datei_id": "{:06d}".format(i),
                    "quelle_id": (img.get("quelle_id") if img else "") or quelle,
                    "original_pfad": (img.get("herkunft_pfad") if img else "") or e.reldir,
                    "dateiname": e.name,
                    "endung": e.ext,
                    "groesse_mb": mb.replace(".", ","),
                    "geaendert_am": e.date,
                    "pruefsumme": (d.get("pruefsumme") if d else ""),
                    "dup_gruppe": (d.get("dup_gruppe") if d else ""),
                    "dup_rolle": (d.get("dup_rolle") if d else ""),
                    "aehnlich_gruppe": (sim.get("aehnlich_gruppe") if sim else ""),
                    "aehnlich_rolle": (sim.get("aehnlich_rolle") if sim else ""),
                    "kategorie": e.cat,
                    "ziel_pfad": e.reldir,
                    "tags": "", "aufbewahrung": "",
                    # Wer in einer Aehnlichkeitsgruppe nicht die beste Fassung
                    # ist, bekommt gleich einen Vermerk: das sind die Zeilen,
                    # die ein Auge brauchen.
                    "status": "unklar" if (sim and sim.get("aehnlich_rolle") == "fassung") else "neu",
                    "notiz": "",
                })
            job.done("idx", (out, dup_hits, sim_hits, bool(img_by_ziel)))

        self.run(work, self.finish)

    def finish(self, _kind, payload):
        self.index, dup_hits, sim_hits, had_img = payload
        for r in self.tree.get_children():
            self.tree.delete(r)
        for r in self.index[:MAX_ROWS]:
            self.tree.insert("", "end", values=(r["datei_id"], r["quelle_id"], r["dateiname"],
                                                r["kategorie"], r["groesse_mb"], r["dup_rolle"]))
        if len(self.index) > MAX_ROWS:
            self.tree.insert("", "end", values=("…", "", "weitere ausgeblendet", "", "", ""))
        self.summary.configure(
            text="{} Zeilen · {} mit Dubletten-Angabe{}{}".format(
                fmt_count(len(self.index)), fmt_count(dup_hits),
                " · {} ähnlich".format(fmt_count(sim_hits)) if sim_hits else "",
                " · Bilderherkunft eingespielt" if had_img else ""))
        self.say("Fertig. Sichern, in Sheets importieren, dann Tags und Aufbewahrung füllen.")

    def export(self):
        if not self.index:
            messagebox.showinfo(APP_NAME, "Erst den Index bauen.")
            return
        path = filedialog.asksaveasfilename(
            title="Index sichern", defaultextension=".csv",
            initialfile="Dateiindex_2026.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        cols = ["datei_id", "quelle_id", "original_pfad", "dateiname", "endung",
                "groesse_mb", "geaendert_am", "pruefsumme", "dup_gruppe", "dup_rolle",
                "aehnlich_gruppe", "aehnlich_rolle",
                "kategorie", "ziel_pfad", "tags", "aufbewahrung", "status", "notiz"]
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, delimiter=";")
            w.writeheader()
            for r in self.index:
                w.writerow(r)
        self.say("Gesichert: " + path)


# ============================================================
#  Register 9 — Abgleich
# ============================================================

def quelle_von(rel):
    """Die erste Ebene eines Pfades -- im Zielbaum ist das die Quelle."""
    teile = rel.replace("\\", "/").split("/")
    return teile[0] if len(teile) > 1 else "(Wurzel)"


def vergleichsschluessel(rel):
    """
    Der Pfad als Schluessel fuer den Vergleich zweier Baeume.

    normcase, nicht lower: unter Windows sind zwei Pfade gleich, wenn sie
    sich nur in der Schreibweise unterscheiden, unter Linux nicht.
    """
    return os.path.normcase(rel.replace("\\", "/"))


def stichprobe_waehlen(kandidaten, anzahl, schwelle=20 * 1048576):
    """
    Waehlt gleichmaessig verteilte Dateien fuer die Stichprobe.

    Nicht die ersten: die liegen alle im selben Unterordner, und dann
    sagt die Stichprobe nur etwas ueber diesen einen aus. Grosse Dateien
    bleiben aussen vor, solange es kleine gibt -- jede Probe muss aus
    Drive heruntergeladen werden, und der Nachweis haengt nicht an der
    Groesse. Gibt es nur grosse, kommen die kleinsten davon dran.
    """
    if anzahl <= 0 or not kandidaten:
        return []
    klein = [e for e in kandidaten if 0 < e.size <= schwelle]
    if len(klein) < anzahl:
        gross = sorted((e for e in kandidaten if e.size > schwelle),
                       key=lambda e: e.size)
        klein = klein + gross[:anzahl - len(klein)]
    klein.sort(key=lambda e: e.rel)
    if len(klein) <= anzahl:
        return klein
    schritt = len(klein) / float(anzahl)
    return [klein[min(len(klein) - 1, int(i * schritt))] for i in range(anzahl)]


class AbgleichTab(Section):
    def __init__(self, master, app):
        super().__init__(
            master, app, "Phase 9 · Abgleich",
            "Der Nachweis, dass oben wirklich alles liegt. Links die Sammelplatte, "
            "rechts der gestreamte Drive-Ordner — verglichen wird Datei für Datei "
            "über ihren Pfad, gezählt wird je Quelle. Dazu eine Stichprobe, die "
            "gelesen und nachgerechnet wird: daran fallen leere Hüllen auf, die "
            "wie Dateien aussehen. Verändert wird nichts.")

        g = ttk.Frame(self.body)
        g.pack(fill="x")
        self.var_a = tk.StringVar()
        self.var_b = tk.StringVar()
        for i, (lab, var, title) in enumerate([
                ("Sammelplatte", self.var_a, "Der Ordner, der hochgeladen wurde"),
                ("Drive", self.var_b, "Der Drive-Ordner im Explorer, meist G:\\")]):
            ttk.Label(g, text=lab, width=13).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Entry(g, textvariable=var).grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            ttk.Button(g, text="…", width=4,
                       command=lambda v=var, t=title: self._pick(v, t)).grid(row=i, column=2, pady=3)
        g.columnconfigure(1, weight=1)

        opts = ttk.Frame(self.body)
        opts.pack(fill="x", pady=(8, 0))
        ttk.Label(opts, text="Stichprobe je Quelle").pack(side="left")
        self.var_proben = tk.StringVar(value="5")
        ttk.Spinbox(opts, from_=0, to=50, width=4,
                    textvariable=self.var_proben).pack(side="left", padx=(6, 16))
        self.var_lesen = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Stichprobe nachrechnen — lädt die Dateien aus Drive herunter",
                        variable=self.var_lesen).pack(side="left")

        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(10, 0))
        b_go = ttk.Button(row, text="Abgleichen", style="Go.TButton", command=self.start)
        b_go.pack(side="left")
        b_stop = ttk.Button(row, text="Abbrechen", command=self.stop)
        b_stop.pack(side="left", padx=6)
        b_exp = ttk.Button(row, text="Bericht sichern", command=self.export)
        b_exp.pack(side="left")
        self.wire(go=(b_go, b_exp), stop=(b_stop,))

        frame, self.tree = make_tree(
            self.body,
            ("Quelle", "Anzahl", "in Drive", "Abweichung", "fehlen", "nur in Drive",
             "Grösse ungleich", "Stichprobe"),
            (210, 90, 90, 100, 80, 100, 120, 170), height=12)
        frame.pack(fill="both", expand=True, pady=10)
        self.summary = ttk.Label(self.body, text="", style="Sum.TLabel")
        self.summary.pack(anchor="w")
        self.bericht = []

    def _pick(self, var, title):
        p = pick_folder(title, var.get() or self.app.recall("abgleich"))
        if p:
            var.set(p)
            self.app.remember("abgleich", p)

    def start(self):
        a_root = self.var_a.get().strip()
        b_root = self.var_b.get().strip()
        if not os.path.isdir(a_root) or not os.path.isdir(b_root):
            messagebox.showwarning(APP_NAME, "Bitte beide Ordner wählen.")
            return
        if os.path.normcase(os.path.abspath(a_root)) == os.path.normcase(
                os.path.abspath(b_root)):
            messagebox.showwarning(
                APP_NAME, "Beide Felder zeigen auf denselben Ordner. "
                "Ein Vergleich mit sich selbst sagt nichts aus.")
            return
        try:
            proben = max(0, int(self.var_proben.get()))
        except ValueError:
            proben = 5
        nachrechnen = self.var_lesen.get()

        def work(job):
            job.say("Lese die Sammelplatte …")
            hier = [e for e in scan_folder(a_root, job) if not is_junk(e)]
            if job.stopped:
                job.done("abgleich", (None, a_root, b_root))
                return
            job.say("Lese den Drive-Ordner — das kann dauern, er wird gestreamt …")
            dort = [e for e in scan_folder(b_root, job) if not is_junk(e)]
            if job.stopped:
                job.done("abgleich", (None, a_root, b_root))
                return

            karte_a = {vergleichsschluessel(e.rel): e for e in hier}
            karte_b = {vergleichsschluessel(e.rel): e for e in dort}
            job.say("Vergleiche {} gegen {} Dateien …".format(
                fmt_count(len(karte_a)), fmt_count(len(karte_b))))

            quellen = {}

            def eintrag(name):
                return quellen.setdefault(name, {
                    "name": name, "a_n": 0, "a_b": 0, "b_n": 0, "b_b": 0,
                    "fehlt": [], "extra": [], "anders": [], "proben": []})

            for s, e in karte_a.items():
                q = eintrag(quelle_von(e.rel))
                q["a_n"] += 1
                q["a_b"] += e.size
                andere = karte_b.get(s)
                if andere is None:
                    q["fehlt"].append(e)
                elif andere.size != e.size:
                    q["anders"].append((e, andere))
            for s, e in karte_b.items():
                q = eintrag(quelle_von(e.rel))
                q["b_n"] += 1
                q["b_b"] += e.size
                if s not in karte_a:
                    q["extra"].append(e)

            # Stichprobe: nur Dateien, die auf beiden Seiten gleich gross
            # daliegen. Alles andere ist oben schon als Abweichung
            # vermerkt und braucht keine Pruefsumme mehr.
            # Einmal nach Quelle sortieren statt je Quelle durch alle
            # Dateien zu gehen: bei neun Quellen und dreihunderttausend
            # Dateien ist das der Unterschied zwischen einmal und
            # neunmal durchlaufen.
            nach_quelle = {}
            for s, e in karte_a.items():
                nach_quelle.setdefault(quelle_von(e.rel), []).append((s, e))

            aufgaben = []
            for q in quellen.values():
                heikel = {vergleichsschluessel(e.rel) for e in q["fehlt"]}
                heikel.update(vergleichsschluessel(a.rel) for a, _b in q["anders"])
                kandidaten = [e for s, e in nach_quelle.get(q["name"], ())
                              if s not in heikel]
                for e in stichprobe_waehlen(kandidaten, proben):
                    aufgaben.append((q, e, karte_b[vergleichsschluessel(e.rel)]))

            if nachrechnen and aufgaben:
                job.say("Rechne {} Proben nach …".format(fmt_count(len(aufgaben))))
                for i, (q, e, b) in enumerate(aufgaben, 1):
                    if job.stopped:
                        break
                    job.progress(i, len(aufgaben))
                    da = sha256_of(e.abspath, job)
                    db = sha256_of(b.abspath, job)
                    if da is None or db is None:
                        # Auch ein Abbruch laesst sha256_of mit leeren
                        # Haenden zurueckkommen. Das ist kein Urteil ueber
                        # die Datei, und es darf keines werden -- sonst
                        # stuende in dem Bericht, der die Vollstaendigkeit
                        # beweisen soll, eine Falschaussage ueber eine
                        # einwandfreie Datei.
                        if job.stopped:
                            break
                        urteil = "nicht lesbar"
                    elif da == db:
                        urteil = "gleich"
                    else:
                        urteil = "Prüfsumme weicht ab"
                    q["proben"].append((e, b, urteil))
                if job.stopped:
                    # Ein halber Abgleich darf nicht aussehen wie ein
                    # ganzer: die uebrigen Proben fehlen einfach.
                    job.done("abgleich", (None, a_root, b_root))
                    return
            elif aufgaben:
                for q, e, b in aufgaben:
                    q["proben"].append((e, b, "nur gezählt"))

            # Der Bericht wird gelesen, nicht nur gezaehlt: nach Pfad
            # sortiert stehen die Fundstellen eines Ordners beieinander.
            for q in quellen.values():
                q["fehlt"].sort(key=lambda e: e.rel)
                q["extra"].sort(key=lambda e: e.rel)
                q["anders"].sort(key=lambda paar: paar[0].rel)
            liste = sorted(quellen.values(), key=lambda q: q["name"])
            job.done("abgleich", (liste, a_root, b_root))

        self.run(work, self.finish)

    # -- Ergebnis ----------------------------------------------------

    @staticmethod
    def _abweichung(q):
        if not q["a_n"]:
            return 100.0 if q["b_n"] else 0.0
        return (q["b_n"] - q["a_n"]) * 100.0 / q["a_n"]

    @staticmethod
    def _proben_text(q):
        if not q["proben"]:
            return "—"
        gut = sum(1 for _e, _b, u in q["proben"] if u in ("gleich", "nur gezählt"))
        wort = ("gezählt" if any(u == "nur gezählt" for _e, _b, u in q["proben"])
                else "gleich")
        if gut == len(q["proben"]):
            return "{} von {} {}".format(gut, len(q["proben"]), wort)
        return "{} von {} {} — {} nicht".format(
            gut, len(q["proben"]), wort, len(q["proben"]) - gut)

    def finish(self, _kind, payload):
        liste, a_root, b_root = payload
        if liste is None:
            self.say("Abgebrochen. Es wurde nichts verändert.")
            return
        self.bericht = (liste, a_root, b_root)
        for r in self.tree.get_children():
            self.tree.delete(r)
        a_n = b_n = fehlt = extra = anders = proben_schlecht = auffaellig = 0
        for q in liste:
            abw = self._abweichung(q)
            a_n += q["a_n"]
            b_n += q["b_n"]
            fehlt += len(q["fehlt"])
            extra += len(q["extra"])
            anders += len(q["anders"])
            schlecht = sum(1 for _e, _b, u in q["proben"]
                           if u not in ("gleich", "nur gezählt"))
            proben_schlecht += schlecht
            # Ueber einem Prozent nachgehen -- so steht es im Vorgehensplan.
            krumm = abs(abw) > 1.0 or q["fehlt"] or q["anders"] or schlecht
            if krumm:
                auffaellig += 1
            self.tree.insert("", "end", values=(
                ("! " if krumm else "") + q["name"],
                fmt_count(q["a_n"]), fmt_count(q["b_n"]),
                "{:+.1f} %".format(abw).replace(".", ","),
                fmt_count(len(q["fehlt"])), fmt_count(len(q["extra"])),
                fmt_count(len(q["anders"])), self._proben_text(q)))
        self.summary.configure(
            text="{} Quellen · {} Dateien hier, {} in Drive · {} fehlen · "
                 "{} nur in Drive · {} mit anderer Grösse".format(
                     fmt_count(len(liste)), fmt_count(a_n), fmt_count(b_n),
                     fmt_count(fehlt), fmt_count(extra), fmt_count(anders)))
        if not auffaellig:
            self.say("Vollständig. Alle Quellen unter einem Prozent Abweichung, "
                     "keine fehlende Datei, jede Probe nachgerechnet.")
        else:
            self.say("{} von {} Quellen brauchen einen Blick — mit ! gekennzeichnet. "
                     "Bericht sichern und die Zeilen durchgehen.".format(
                         auffaellig, len(liste)))

    def export(self):
        if not self.bericht:
            messagebox.showinfo(APP_NAME, "Erst abgleichen.")
            return
        liste, a_root, b_root = self.bericht
        path = filedialog.asksaveasfilename(
            title="Abgleich sichern", defaultextension=".csv",
            initialfile="abgleich_2026.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return

        def mb(n):
            return "{:.2f}".format(n / 1048576.0).replace(".", ",")

        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["quelle", "art", "pfad", "dateiname", "anzahl_hier",
                        "anzahl_drive", "mb_hier", "mb_drive", "hinweis"])
            w.writerow(["", "ordner hier", a_root, "", "", "", "", "", ""])
            w.writerow(["", "ordner drive", b_root, "", "", "", "", "", ""])
            for q in liste:
                abw = self._abweichung(q)
                w.writerow([q["name"], "quelle", "", "", q["a_n"], q["b_n"],
                            mb(q["a_b"]), mb(q["b_b"]),
                            "Abweichung {:+.1f} %".format(abw).replace(".", ",")])
                for e in q["fehlt"]:
                    w.writerow([q["name"], "fehlt in drive", e.reldir, e.name,
                                "", "", mb(e.size), "", "nicht hochgeladen"])
                for e in q["extra"]:
                    w.writerow([q["name"], "nur in drive", e.reldir, e.name,
                                "", "", "", mb(e.size),
                                "hier nicht vorhanden"])
                for e, andere in q["anders"]:
                    w.writerow([q["name"], "groesse weicht ab", e.reldir, e.name,
                                "", "", mb(e.size), mb(andere.size),
                                "unvollständig übertragen oder verändert"])
                for e, andere, urteil in q["proben"]:
                    w.writerow([q["name"], "stichprobe", e.reldir, e.name,
                                "", "", mb(e.size), mb(andere.size), urteil])
        self.say("Gesichert: " + path)


# ============================================================
#  Hauptfenster
# ============================================================

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("{} — Werkzeug".format(APP_NAME))
        self.geometry("1240x840")
        self.minsize(1040, 760)

        self.source_id = ""
        self.source_path = ""
        self._entries = []

        self._styles()

        bar = ttk.Frame(self, padding=(14, 10, 14, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text=APP_NAME, style="Brand.TLabel").pack(side="left")
        ttk.Label(bar, text="Andreas_2026_Dateiverwaltung   ·   Version " + APP_VERSION,
                  style="Hint.TLabel").pack(side="left", padx=12)

        ttk.Label(bar, text="Grenze MB").pack(side="left", padx=(24, 4))
        self.var_limit = tk.StringVar(value=str(SETTINGS.get("limit_mb", int(DEFAULT_MAX_MB))))
        ttk.Entry(bar, textvariable=self.var_limit, width=6).pack(side="left")
        self.var_skip_video = tk.BooleanVar(value=bool(SETTINGS.get("skip_video", True)))
        ttk.Checkbutton(bar, text="Video nicht übernehmen",
                        variable=self.var_skip_video).pack(side="left", padx=12)
        ttk.Label(bar, text="Fäden").pack(side="left", padx=(12, 4))
        self.var_workers = tk.StringVar(value=str(SETTINGS.get("workers", DEFAULT_WORKERS)))
        ttk.Spinbox(bar, from_=1, to=16, width=3,
                    textvariable=self.var_workers).pack(side="left")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)
        self.tab_inv = InventurTab(nb, self)
        self.tab_reg = RegelnTab(nb, self)
        self.tab_sam = SammelnTab(nb, self)
        self.tab_dup = DublettenTab(nb, self)
        self.tab_img = BilderTab(nb, self)
        self.tab_sim = AehnlicheTab(nb, self)
        self.tab_kat = KategorienTab(nb, self)
        self.tab_idx = IndexTab(nb, self)
        self.tab_abg = AbgleichTab(nb, self)
        self.tab_exp = ExplorerTab(nb, self)
        nb.add(self.tab_inv, text="  1 · Inventur  ")
        nb.add(self.tab_reg, text="  2 · Regeln  ")
        nb.add(self.tab_sam, text="  3 · Sammeln  ")
        nb.add(self.tab_dup, text="  4 · Dubletten  ")
        nb.add(self.tab_img, text="  5 · Bilder  ")
        nb.add(self.tab_sim, text="  5b · Ähnliche  ")
        nb.add(self.tab_kat, text="  7 · Kategorien  ")
        nb.add(self.tab_idx, text="  8 · Index  ")
        nb.add(self.tab_abg, text="  9 · Abgleich  ")
        nb.add(self.tab_exp, text="  Explorer  ")

        foot = ttk.Frame(self, padding=(14, 0, 14, 10))
        foot.pack(fill="x")
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        ttk.Label(foot, style="Hint.TLabel",
                  text="Dieses Programm löscht nichts. Es kopiert, oder es verschiebt in die "
                       "Quarantäne beziehungsweise in Jahresordner — und fragt vorher.").pack(anchor="w")

        # Taugte die Einstellungsdatei beim Start nicht, wird das gesagt,
        # sobald ein Fenster da ist, dem man es sagen kann.
        if SETTINGS_PROBLEM:
            self.after(300, lambda: messagebox.showwarning(APP_NAME, SETTINGS_PROBLEM))

    def _styles(self):
        st = ttk.Style(self)
        try:
            st.theme_use("vista" if os.name == "nt" else "clam")
        except tk.TclError:
            pass
        ink, accent, muted = "#16211f", "#0d5c55", "#5b6a67"
        st.configure("Brand.TLabel", font=("Segoe UI Semibold", 13), foreground=accent)
        st.configure("H1.TLabel", font=("Segoe UI Semibold", 13), foreground=ink)
        st.configure("Lead.TLabel", font=("Segoe UI", 9), foreground=muted)
        st.configure("Hint.TLabel", font=("Segoe UI", 8), foreground=muted)
        st.configure("Status.TLabel", font=("Consolas", 9), foreground=accent)
        st.configure("Detail.TLabel", font=("Consolas", 9), foreground=muted)
        st.configure("Sum.TLabel", font=("Segoe UI Semibold", 9), foreground=ink)
        st.configure("PaneId.TLabel", font=("Segoe UI Semibold", 9), foreground=accent)
        st.configure("Go.TButton", font=("Segoe UI Semibold", 9))
        st.configure("Treeview", rowheight=20, font=("Consolas", 9))
        st.configure("Treeview.Heading", font=("Segoe UI", 8))

    # -- gemeinsamer Zustand ----------------------------------------

    def limit_mb(self):
        try:
            return float(self.var_limit.get().replace(",", "."))
        except ValueError:
            return DEFAULT_MAX_MB

    def limit_bytes(self):
        return self.limit_mb() * 1048576

    def workers(self):
        try:
            return max(1, min(16, int(self.var_workers.get())))
        except ValueError:
            return DEFAULT_WORKERS

    def set_source(self, sid, path, entries):
        self.source_id, self.source_path, self._entries = sid, path, entries

    def current_entries(self):
        return self._entries

    # -- Einstellungen ----------------------------------------------

    def remember(self, key, value):
        """Merkt sich einen zuletzt benutzten Pfad."""
        if value:
            SETTINGS.setdefault("pfade", {})[key] = value

    def recall(self, key):
        return SETTINGS.get("pfade", {}).get(key, "")

    def persist(self):
        SETTINGS["limit_mb"] = self.limit_mb()
        SETTINGS["skip_video"] = bool(self.var_skip_video.get())
        SETTINGS["workers"] = self.workers()
        SETTINGS["junk_dirs"] = list(JUNK_DIRS)
        SETTINGS["junk_exts"] = sorted(JUNK_EXTS)
        SETTINGS["junk_names"] = sorted(JUNK_NAMES)
        save_settings(SETTINGS)

    def on_close(self):
        self.persist()
        self.destroy()


def main():
    # Ganz vorn, vor allem anderen: ein Hilfsprozess fuer die Abdruecke
    # darf hier kein Fenster aufmachen, sondern nur rechnen.
    if WORKER_FLAG in sys.argv[1:]:
        abdruck_worker()
        return
    try:
        app = App()
        app.mainloop()
    except Exception:
        log = os.path.join(os.path.expanduser("~"), "dateiumzug-fehler.txt")
        try:
            with open(log, "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except OSError:
            pass
        try:
            messagebox.showerror(APP_NAME, "Unerwarteter Fehler.\nProtokoll: " + log)
        except Exception:
            print(traceback.format_exc(), file=sys.stderr)


if __name__ == "__main__":
    main()
