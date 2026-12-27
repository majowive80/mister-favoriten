"""MiSTer-Favoriten: .mgl-Dateien in _@Favorites suchen, anlegen, ordnen, loeschen.

Nur Standardbibliothek. Kommandozeile und Kern in einer Datei, die Weboberflaeche
liegt in server.py / ui.html.
"""
import argparse
import datetime
import errno
import html
import json
import os
import re
import sqlite3
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bestof
import launchbox
from covers import NUMBERING, regions, short_name, title_key
from genres import GENRES, Genres
from lang import LANGUAGES, of_system, set_language, tr

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = r"\\mister\sdcard"
FAVORITES = "_@Favorites"
PATH_PREFIX = "../../../../../media/fat/"
SKIP_DIRS = {"#recycle", "@eadir", "palettes"}
SKIP_FILE = re.compile(r"^(boot\d*\.rom|mister-(boot|demo)\..*|cd_bios\.rom)$", re.I)


def is_bios(rel):
    """BIOS-Dateien sind keine Spiele: Ordner mit „BIOS“ im Namen, die Kennung [BIOS] oder ein Name, der auf BIOS endet.
    „Spiel + ST BIOS“ ist dagegen ein Spiel."""
    if "bios" not in rel.lower():  # fast alle Namen, schnell erledigt
        return False
    *folders, name = rel.split("/")
    stem = name.rsplit(".", 1)[0]
    if "[bios]" in stem.lower() or any(re.search(r"\bbios\b", folder, re.I) for folder in folders):
        return True
    plain = re.sub(r"(\s*(\([^()]*\)|\[[^\[\]]*\]))+$", "", stem)
    return "+" not in plain and bool(re.search(r"\bbios$", plain, re.I))


NO_GENRE = "Ohne Genre"  # Auswahl im Spielbrowser fuer alles, was keine Zuordnung hat
START_FOLDER = ".mister-favoriten"  # hier liegt die kurzlebige .mgl fuer "Starten"
REMOTE_PORT = 8182
# Bevorzugte Fassung: je Wahl die Punkte der Regionen (alles andere: 10). "germany" hat eigene, feinere Regeln.
REGIONS = {"germany": "Deutsch", "europe": "Europa", "usa": "USA", "japan": "Japan"}
REGIONS_EN = {"germany": "German", "europe": "Europe", "usa": "USA", "japan": "Japan"}
REGION_POINTS = {"europe": {"europe": 50, "world": 40, "germany": 30, "usa": 20, "japan": 5},
                 "usa": {"usa": 50, "world": 40, "europe": 25, "germany": 15, "japan": 5},
                 "japan": {"japan": 50, "world": 40, "usa": 25, "europe": 20, "germany": 15}}


class FavError(Exception):
    pass


# Netzwerkfehler, die alle dasselbe heißen: der MiSTer ist weg (errno unter Linux, winerror unter Windows).
GONE_ERRNO = {getattr(errno, name) for name in (
    "EHOSTDOWN", "EHOSTUNREACH", "ENETUNREACH", "ENETDOWN", "ETIMEDOUT", "ECONNREFUSED", "ECONNRESET",
    "ECONNABORTED", "ENOTCONN", "ESTALE", "EREMOTEIO", "EIO") if hasattr(errno, name)}
GONE_WINDOWS = {53, 59, 64, 67, 121, 1203, 1222, 1231, 1232, 1236}


def unreachable():
    return tr("Der MiSTer ist nicht erreichbar. Ist er eingeschaltet und im Netzwerk? Kurz warten und nochmal versuchen.",
              "Cannot reach the MiSTer. Is it switched on and connected to the network? Wait a moment and try again.")


def explain(error, root=None):
    """Aus „[Errno 112] Host is down: …“ wird ein Satz, der sagt, was los ist und was hilft."""
    if not isinstance(error, OSError):
        return str(error)
    win = getattr(error, "winerror", None)
    code = error.errno if win is None else None  # dieselbe Zahl heißt je nach System etwas anderes
    path = str(error.filename or "")
    card = not path or (root is not None and path.startswith(str(root)))
    name = re.split(r"[\\/]+", path.rstrip("\\/"))[-1]
    if card and (win in GONE_WINDOWS or code in GONE_ERRNO):
        return unreachable()
    if win in (32, 33):
        return tr(f"„{name}“ wird gerade benutzt. Kurz warten und nochmal versuchen.",
                  f"“{name}” is in use right now. Wait a moment and try again.")
    if win in (5, 86, 1219, 1326) or code in (errno.EACCES, errno.EPERM):
        if card:
            return tr("Kein Zugriff auf die SD-Karte des MiSTer. Stimmen Benutzername und Kennwort der Netzwerkfreigabe?",
                      "No access to the MiSTer's SD card. Are user name and password of the network share correct?")
        return tr(f"Kein Zugriff auf {path}. Bitte die Berechtigungen prüfen.", f"No access to {path}. Please check the permissions.")
    if win in (39, 112) or code == errno.ENOSPC:
        return tr("Kein Platz mehr auf der SD-Karte.", "The SD card is full.") if card else \
            tr("Kein Speicherplatz mehr auf diesem Rechner.", "No disk space left on this computer.")
    if win == 19 or code == errno.EROFS:
        return tr("Die SD-Karte ist schreibgeschützt.", "The SD card is write-protected.") if card else \
            tr(f"{path} ist schreibgeschützt.", f"{path} is read-only.")
    if name and (win in (2, 3) or code == errno.ENOENT):
        return tr(f"„{name}“ gibt es nicht mehr. „Neu einlesen“ holt den aktuellen Stand.",
                  f"“{name}” is not there any more. “Rescan” reads the current state.") if card else \
            tr(f"Datei nicht gefunden: {path}", f"File not found: {path}")
    text = error.strerror or str(error)
    return tr(f"Das hat nicht geklappt: {text}", f"That did not work: {text}")


class Exists(FavError):
    pass


class NeedsEntry(FavError):
    def __init__(self, entries):
        super().__init__(tr("Die ZIP enthält mehrere ROMs, bitte eine auswählen.",
                            "The ZIP holds several ROMs, please choose one."))
        self.entries = entries


def normalize(text):
    return " ".join(re.sub(r"[^0-9a-zäöüß]+", " ", text.lower()).split())


def score(rel, query="", label=None, region="germany"):
    """Hoeher = bevorzugte Fassung. Voreinstellung: Deutsch vor Europa vor Welt vor USA."""
    low = rel.lower()
    stem = low.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    german = re.search(r"\((germany|g)\)|\[t\+ger", low) or "deutsch" in low
    europe = re.search(r"\((europe|e)\)", low)
    if region in REGION_POINTS:
        points = max((REGION_POINTS[region].get(r, 10) for r in regions(stem)), default=10)
    elif german:
        points = 50
    elif europe and re.search(r"\([^)]*\bde\b[^)]*\)", low):
        points = 45
    elif europe:
        points = 30
    elif re.search(r"\((world|w)\)", low):
        points = 25
    elif re.search(r"\((usa|u)[,)]", low):
        points = 20
    elif re.search(r"\((japan|j)\)", low):
        points = 5
    else:
        points = 10
    if re.search(r"\((beta|proto|demo|sample|pirate|hack)|\[(h|b\d|a\d|o\d|f\d|p\d|t\d|t-)", low):
        points -= 40
    if "[!]" in low:
        points += 3
    if "1g1r" in low:
        points += 2
    if query:
        title = normalize(re.split(r"[(\[]", label or stem)[0])
        if title == query:
            points += 100
        elif title.startswith(query):
            points += 40
    return points


def game_key(name):
    """Zwei Dateien mit demselben Schluessel sind dasselbe Spiel in verschiedenen Fassungen."""
    name = NUMBERING.sub("", name)
    return title_key(name) or name.lower()


def shown_name(stem, title):
    """Besteht der Dateiname nur aus dem Kuerzel, den echten Titel zeigen."""
    return title if title and stem.lower() == short_name(stem) else stem


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", name or "")
    name = " ".join(name.split()).strip(" .")
    if not name:
        raise FavError(tr("Der Name ist leer.", "The name is empty."))
    return name[:180]


def remote_post(url, payload, timeout=20):
    """JSON an MiSTer Remote schicken (nur das Heimnetz, ohne Anmeldung)."""
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return
    except urllib.error.HTTPError as error:
        detail = error.read(300).decode("utf-8", "replace")
        raise FavError(tr(f"MiSTer Remote meldet Fehler {error.code}: {detail}",
                          f"MiSTer Remote reports error {error.code}: {detail}"))
    except (urllib.error.URLError, OSError) as error:
        raise FavError(tr("MiSTer Remote antwortet nicht. Ist der MiSTer an, und läuft MiSTer Remote darauf?",
                          "MiSTer Remote does not answer. Is the MiSTer on and MiSTer Remote running on it?")) from error


def load_systems(data):
    """systems.json, ergaenzt um data/systems.json: eigene Ordnernamen oder zusaetzliche Systeme."""
    systems = json.loads((HERE / "systems.json").read_text(encoding="utf-8"))
    try:
        own = json.loads((data / "systems.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return systems
    except ValueError as error:
        raise FavError(f"{data / 'systems.json'} " + tr("ist kein gültiges JSON: ", "is not valid JSON: ") + str(error))
    for key, spec in own.items():
        systems[key] = {**systems.get(key, {}), **spec}
    return systems


def normalize_address(text):
    """'mister', eine IP oder ein Netzwerkpfad werden zum Netzwerkpfad der SD-Karte; alles andere ist ein Pfad."""
    text = (text or "").strip().strip('"').strip()
    url = re.match(r"(?:smb|https?)://([^/:]+)", text, re.I)
    if url:
        text = url.group(1)
    if not text:
        raise FavError(tr("Bitte die Adresse des MiSTer eintragen.", "Please enter the address of your MiSTer."))
    if re.fullmatch(r"[\w.\-]+", text):
        return "\\\\" + text + "\\sdcard"
    if text.startswith(("\\\\", "//")):
        parts = [p for p in re.split(r"[\\/]+", text) if p]
        if not parts:
            raise FavError(tr("Bitte die Adresse des MiSTer eintragen.", "Please enter the address of your MiSTer."))
        return "\\\\" + "\\".join(parts if len(parts) > 1 else [*parts, "sdcard"])
    return text + "\\" if re.fullmatch(r"[A-Za-z]:", text) else text


def remote_for(root):
    """Adresse von MiSTer Remote: die Umgebung geht vor, sonst der Rechner aus dem Netzwerkpfad."""
    host = re.match(r"^\\\\([^\\]+)\\", str(root))
    return os.environ.get("MISTER_REMOTE") or f"http://{host.group(1) if host else 'mister'}:{REMOTE_PORT}/api"


def looks_like_card(root):
    try:
        return any((root / name).is_dir() for name in (FAVORITES, "_Console", "games"))
    except OSError:
        return False


def check_mister(root):
    """Ist unter diesem Pfad eine MiSTer-Karte, und antwortet MiSTer Remote?"""
    result = {"ok": False, "favorites": False, "remote": False, "error": None}
    try:
        with os.scandir(root) as entries:
            names = {entry.name.lower() for entry in entries}
    except OSError as error:
        if getattr(error, "winerror", None) in (2, 3) or (getattr(error, "winerror", None) is None and error.errno == errno.ENOENT):
            result["error"] = tr("Unter dieser Adresse ist nichts zu finden. Stimmen Name oder IP-Adresse, und ist der MiSTer an?",
                                 "Nothing found at this address. Are name or IP address correct, and is the MiSTer on?")
        else:
            result["error"] = explain(error, root)
    else:
        if names & {FAVORITES.lower(), "_console", "games"}:
            result.update(ok=True, favorites=FAVORITES.lower() in names)
        else:
            result["error"] = tr("Erreichbar, aber das ist keine MiSTer-Karte (weder games noch _Console gefunden).",
                                 "Reachable, but this is not a MiSTer card (found neither games nor _Console).")
    try:
        address = urllib.parse.urlparse(remote_for(root))
        with socket.create_connection((address.hostname, address.port or 80), timeout=3):
            result["remote"] = True
    except (OSError, TypeError, ValueError):
        pass
    return result


def load_settings(data):
    """data/settings.json: was auf der Einrichtungsseite gewaehlt wurde."""
    try:
        settings = json.loads((data / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


class Mister:
    def __init__(self, root=None, data=None):
        self.data = Path(data or os.environ.get("MISTER_DATA") or HERE / "data")
        settings = load_settings(self.data)
        fixed = root or os.environ.get("MISTER_ROOT")
        self.fixed_root = bool(fixed)  # von aussen vorgegeben, die Oberflaeche aendert daran nichts
        self.root = Path(fixed or settings.get("mister") or DEFAULT_ROOT)
        self.remote = remote_for(self.root)
        self.region = settings.get("region") if settings.get("region") in REGIONS else "germany"
        # None: die Sprache folgt dem Browser bzw. dem Rechner
        self.language = settings.get("language") if settings.get("language") in LANGUAGES else None
        self.post = remote_post  # in Tests austauschbar
        self.systems = load_systems(self.data)
        self.genres = Genres(self.data)
        self.listed_genres = bestof.genre_table()
        self.shelves = {}  # Zwischenspeicher des Spielbrowsers

    # ---------------------------------------------------------------- Pfade

    @property
    def fav_root(self):
        return self.root / FAVORITES

    def require_online(self):
        reason = unreachable()
        try:
            if self.fav_root.is_dir():
                return
            if looks_like_card(self.root):
                self.fav_root.mkdir(exist_ok=True)  # auf einer frischen Karte gibt es den Ordner noch nicht
                return
        except OSError as error:
            reason = explain(error, self.root)
        if str(self.root).startswith("\\\\"):  # am PC hilft die Adresse weiter, im Container ist sie nur ein Ordnername
            reason += tr(f" Adresse: {self.root} (unter „Einstellungen“ änderbar).", f" Address: {self.root} (change it under “Settings”).")
        raise FavError(reason)

    # ---------------------------------------------------------------- Einstellungen

    def setup_needed(self):
        """Erster Start: nichts eingestellt, nichts vorgegeben und noch nie eingelesen."""
        return not (self.fixed_root or (self.data / "settings.json").exists() or self.load_index()["scanned"])

    def apply_settings(self, address=None, region=None, language=None):
        """Speichert Adresse, Region und Sprache ("de", "en" oder "auto"). Liefert True, wenn die ROMs neu eingelesen werden muessen."""
        if region is not None and region not in REGIONS:
            raise FavError(tr("Region gibt es nicht: ", "Unknown region: ") + str(region))
        if language not in (None, "auto", *LANGUAGES):
            raise FavError(tr("Sprache gibt es nicht: ", "Unknown language: ") + str(language))
        root = self.root
        if address is not None and not self.fixed_root:
            root = Path(normalize_address(address))
        moved = root != self.root
        rescan = moved or not self.load_index()["scanned"]
        if rescan:  # nur eine erreichbare Karte speichern, sonst bleibt ein Tippfehler stehen
            found = check_mister(root)
            if not found["ok"]:
                raise FavError(found["error"])
        settings = load_settings(self.data)
        if not self.fixed_root:
            settings["mister"] = str(root)
        settings["region"] = region or self.region
        if language:
            settings["language"] = language
        self.data.mkdir(parents=True, exist_ok=True)
        temp = self.data / "settings.tmp"
        temp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.data / "settings.json")
        if moved:  # Index und Status gehoeren zur alten Karte
            self.root, self.remote = root, remote_for(root)
            self.index_file.unlink(missing_ok=True)
            self.cache_file.unlink(missing_ok=True)
        self.region = settings["region"]
        self.language = settings.get("language") if settings.get("language") in LANGUAGES else None
        self.shelves = {}
        return rescan

    def score(self, rel, query="", label=None):
        return score(rel, query, label, self.region)

    def fat(self, rel):
        return self.root.joinpath(*rel.split("/"))

    def folder_parts(self, folder):
        """Ordner relativ zu _@Favorites. Jede Ebene beginnt mit '_' (sonst
        zeigt das MiSTer-Menue sie nicht, und 'cores' bleibt unerreichbar)."""
        parts = [p for p in (folder or "").replace("\\", "/").split("/") if p]
        for p in parts:
            if not p.startswith("_") or p in (".", ".."):
                raise FavError(tr("Ungültiger Ordner: ", "Invalid folder: ") + str(folder))
        return parts

    def folder_path(self, folder):
        return self.fav_root.joinpath(*self.folder_parts(folder))

    def item_path(self, item):
        item = (item or "").replace("\\", "/").strip("/")
        if item.lower().endswith(".mgl"):
            folder, _, name = item.rpartition("/")
            if name != safe_name(name):
                raise FavError(tr("Ungültiger Dateiname: ", "Invalid file name: ") + name)
            return self.folder_path(folder) / name
        if not item:
            raise FavError(tr("Der Favoritenordner selbst bleibt unangetastet.",
                              "The favorites folder itself is never touched."))
        return self.folder_path(item)

    # ---------------------------------------------------------------- Index

    @property
    def index_file(self):
        return self.data / "index.json"

    def load_index(self):
        try:
            index = json.loads(self.index_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"scanned": None, "games": []}
        # Beim Lesen gefiltert, damit es auch ohne neues Einlesen wirkt.
        index["games"] = [game for game in index["games"] if not is_bios(game["rel"])]
        return index

    def extensions(self, system):
        spec = self.systems[system]
        exts = {e for slot in spec["slots"] for e in slot["exts"]}
        # CD-Images lassen sich nicht aus einer ZIP mounten.
        if any(slot["type"] == "f" for slot in spec["slots"]) and system != "neogeo":
            exts.add("zip")
        return exts

    @property
    def titles_file(self):
        return self.data / "titles.json"

    def load_titles(self):
        """{System: {Romset-Kuerzel: echter Titel}}"""
        try:
            return json.loads(self.titles_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _read_romsets(self, tables):
        """Namenslisten des Neo-Geo-Cores (romsets.xml): Kuerzel -> Titel."""
        titles = {}
        for rel in tables:
            try:
                text = self.fat(rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for tag in re.findall(r"<romset\b[^>]*>", text):
                attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
                if attrs.get("name") and attrs.get("altname"):
                    for short in attrs["name"].split(","):
                        # ':' darf in keinem Dateinamen stehen, sonst heisst der Favorit "Titel  Untertitel"
                        title = re.sub(r"\s*:\s*", " - ", html.unescape(attrs["altname"]))
                        titles.setdefault(short.strip().lower(), title)
        return titles

    def scan(self, progress=lambda text: None):
        self.require_online()
        old = self.load_index()["games"]
        games, warnings, listings = [], [], {}
        tables = {f"games/neogeo/{name}": f"games/NeoGeo/{name}" for name in ("romsets.xml", "gog-romsets.xml")}
        for system, spec in self.systems.items():
            exts = self.extensions(system)
            for top in spec["roots"]:
                progress(f"{spec['label']}: {top}")
                if top not in listings:
                    listings[top] = self._walk(top)
                files, complete = listings[top]
                if system == "neogeo":
                    tables.update((f.lower(), f) for f in files if f.lower().endswith("romsets.xml"))
                found = [f for f in files if f.rsplit(".", 1)[-1].lower() in exts]
                # Manche Ordner lesen zwei Systeme (z. B. games/GAMEBOY): ZIPs zaehlen nur beim ersten.
                if top in spec.get("shared", ()):
                    found = [f for f in found if not f.lower().endswith(".zip")]
                if not complete:
                    before = [g["rel"] for g in old if g["system"] == system and g["rel"].startswith(top + "/")]
                    if before:
                        warnings.append(tr(f"{top} war nicht vollständig lesbar, alter Stand bleibt erhalten.",
                                           f"{top} could not be read completely, the previous list is kept."))
                        found = sorted(set(found) | set(before))
                games += [{"system": system, "rel": f} for f in found]
        self.data.mkdir(parents=True, exist_ok=True)
        index = {"scanned": datetime.datetime.now().isoformat(timespec="minutes"), "games": games}
        tmp = self.index_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.index_file)
        titles = self._read_romsets(tables.values())
        if titles:  # sonst lieber die alte Liste behalten
            self.titles_file.write_text(json.dumps({"neogeo": titles}, ensure_ascii=False), encoding="utf-8")
        self.cache_file.unlink(missing_ok=True)  # Status der Favoriten neu pruefen
        return len(games), warnings

    def _walk(self, top):
        files, complete, stack = [], True, [top]
        while stack:
            rel = stack.pop()
            try:
                with os.scandir(self.fat(rel)) as entries:
                    for entry in entries:
                        child = f"{rel}/{entry.name}"
                        if entry.is_dir():
                            if entry.name.lower() not in SKIP_DIRS and not entry.name.startswith("."):
                                stack.append(child)
                        elif not SKIP_FILE.match(entry.name) and not entry.name.startswith("."):
                            files.append(child)
            except OSError:
                complete = False
        return sorted(files), complete

    def genre_of(self, system, stem, titles):
        """Genre aus der Genre-Datei, sonst aus den Best-of-Listen, sonst None."""
        title = titles.get(system, {}).get(short_name(stem))
        found = self.genres.of(system, title or stem)
        if found:
            return found
        for key in bestof.game_keys(stem, titles.get(system, {})):
            if (system, key) in self.listed_genres:
                return self.listed_genres[system, key]
        return None

    def search(self, query, system=None, limit=100, genre=None):
        """Suche nach Titel. Mit Genre und ohne Suchwort wird gestoebert: je Spiel nur
        die beste Fassung, ohne Hacks und Betas, nach Namen sortiert."""
        wanted = normalize(query)
        words = wanted.split()
        browsing = bool(genre) and not words
        hits = []
        titles = self.load_titles()
        for game in self.load_index()["games"]:
            if system and game["system"] != system:
                continue
            folder, _, filename = game["rel"].rpartition("/")
            stem = filename.rsplit(".", 1)[0]
            title = titles.get(game["system"], {}).get(short_name(stem))
            haystack = normalize(f"{stem} {title or ''}")
            if not all(w in haystack for w in words):
                continue
            if browsing and bestof.VARIANT.search(game["rel"]):
                continue
            if genre and self.genre_of(game["system"], stem, titles) != genre:
                continue
            name = shown_name(stem, title)
            hits.append({**game, "name": name, "file": stem, "folder": folder,
                         "score": self.score(game["rel"], wanted, name)})
        if browsing:
            hits = self._best_versions(hits)
        else:
            hits.sort(key=lambda h: (-h["score"], h["name"].lower(), h["rel"]))
        return {"total": len(hits), "hits": hits[:limit]}

    def _best_versions(self, hits):
        """Je Spiel nur die beste Fassung, nach Namen sortiert."""
        best = {}
        # Listennummern wie "002 " gehoeren nicht zum Titel.
        for hit in sorted(hits, key=lambda h: (bool(bestof.LATER_DISC.search(h["file"])), -h["score"],
                                               bool(NUMBERING.match(h["name"])), h["rel"])):
            hit["name"] = NUMBERING.sub("", hit["name"])
            first = best.setdefault((hit["system"], game_key(hit["name"])), hit)
            if not first.get("genre") and hit.get("genre"):  # eine andere Fassung kennt das Genre
                first["genre"] = hit["genre"]
        return sorted(best.values(), key=lambda h: (h["name"].lower(), h["rel"]))

    def _data_stamp(self):
        """Aendert sich beim Einlesen; danach sind die Zwischenspeicher veraltet."""
        stamp = []
        for path in (self.index_file, self.titles_file, self.data / launchbox.FILE):
            try:
                stamp.append(path.stat().st_mtime_ns)
            except OSError:
                stamp.append(None)
        return stamp

    def game_counts(self):
        """{System: Anzahl Spiele}, gezaehlt wie im Spielbrowser ohne "Alle Fassungen"."""
        stamp = self._data_stamp()
        cached = self.shelves.get("counts")
        if cached and cached[0] == stamp:
            return cached[1]
        titles = self.load_titles()
        keys = {}
        for game in self.load_index()["games"]:
            if bestof.VARIANT.search(game["rel"]):
                continue
            stem = game["rel"].rpartition("/")[2].rsplit(".", 1)[0]
            title = titles.get(game["system"], {}).get(short_name(stem))
            keys.setdefault(game["system"], set()).add(game_key(shown_name(stem, title)))
        counts = {system: len(found) for system, found in keys.items()}
        self.shelves["counts"] = (stamp, counts)
        return counts

    def _shelf(self, system, everything):
        """Alle Spiele eines Systems mit Genre; bleibt bis zum naechsten Einlesen im Speicher."""
        stamp = self._data_stamp()
        cached = self.shelves.get((system, everything))
        if cached and cached[0] == stamp:
            return cached[1]
        titles = self.load_titles()
        games = []
        for game in self.load_index()["games"]:
            if game["system"] != system or (not everything and bestof.VARIANT.search(game["rel"])):
                continue
            folder, _, filename = game["rel"].rpartition("/")
            stem = filename.rsplit(".", 1)[0]
            title = titles.get(system, {}).get(short_name(stem))
            name = shown_name(stem, title)
            games.append({**game, "name": name, "file": stem, "folder": folder, "score": self.score(game["rel"]),
                          "genre": self.genre_of(system, stem, titles), "search": normalize(f"{stem} {title or ''}")})
        if everything:
            games.sort(key=lambda g: (g["name"].lower(), g["rel"]))
        else:
            games = self._best_versions(games)
        self.shelves[system, everything] = (stamp, games)
        return games

    def browse(self, system, genre="", query="", everything=False, offset=0, limit=200):
        """Spielbrowser: alle Spiele eines Systems seitenweise, nach Namen sortiert. Ohne "everything"
        je Spiel nur die beste Fassung, ohne Hacks und Betas. genres: [[Name, Anzahl]] zum Suchwort."""
        if system not in self.systems:
            raise FavError(tr("System gibt es nicht: ", "Unknown system: ") + system)
        words = normalize(query).split()
        games = [g for g in self._shelf(system, everything) if all(w in g["search"] for w in words)]
        counts = {}
        for game in games:
            name = game["genre"] or NO_GENRE
            counts[name] = counts.get(name, 0) + 1
        if genre:
            games = [g for g in games if (g["genre"] or NO_GENRE) == genre]
        return {"total": len(games), "genres": [[n, counts[n]] for n in [*GENRES, NO_GENRE] if n in counts],
                "hits": [{k: v for k, v in g.items() if k not in ("search", "score")}
                         for g in games[offset:offset + limit]]}

    def best_of(self, system):
        titles = self.load_titles().get(system, {})
        return bestof.lookup(system, self.load_index()["games"], titles, self.score)

    def system_for(self, rel):
        ext = rel.rsplit(".", 1)[-1].lower()
        for game in self.load_index()["games"]:
            if game["rel"] == rel:
                return game["system"]
        for system, spec in self.systems.items():
            if any(rel.startswith(top + "/") for top in spec["roots"]) and ext in self.extensions(system):
                return system
        raise FavError(tr("Kein System für diese Datei bekannt: ", "No system known for this file: ") + rel)

    # ---------------------------------------------------------------- Anlegen

    def build_mgl(self, system, rel, entry=None):
        spec = self.systems[system]
        if ".." in rel.split("/"):
            raise FavError(tr("Ungültiger ROM-Pfad.", "Invalid ROM path."))
        source = self.fat(rel)
        if not source.is_file():
            raise FavError(tr("ROM nicht gefunden: ", "ROM not found: ") + rel)
        target = rel
        if rel.lower().endswith(".zip"):
            exts = self.extensions(system) - {"zip"}
            try:
                with zipfile.ZipFile(source) as archive:
                    inside = [n for n in archive.namelist() if n.rsplit(".", 1)[-1].lower() in exts]
            except (zipfile.BadZipFile, OSError) as error:
                raise FavError(tr("ZIP nicht lesbar: ", "Cannot read ZIP: ") + f"{rel} ({error})")
            if not inside:
                raise FavError(tr("Die ZIP enthält keine passende ROM: ", "The ZIP holds no matching ROM: ") + rel)
            if entry is None and len(inside) > 1:
                raise NeedsEntry(sorted(inside, key=lambda n: (-self.score(n), n.lower())))
            if entry is not None and entry not in inside:
                raise FavError(tr("Nicht in der ZIP: ", "Not in the ZIP: ") + entry)
            target = f"{rel}/{entry or inside[0]}"
        ext = target.rsplit(".", 1)[-1].lower()
        slot = next((s for s in spec["slots"] if ext in s["exts"]), None)
        if slot is None:
            raise FavError(tr(f".{ext} passt nicht zu {spec['label']}.", f".{ext} does not fit {spec['label']}."))
        lines = ["<mistergamedescription>", f"\t<rbf>{spec['rbf']}</rbf>"]
        if spec.get("setname"):
            lines.append(f"\t<setname>{spec['setname']}</setname>")
        path = html.escape(PATH_PREFIX + target, quote=False).replace('"', "&quot;")
        lines.append(f'\t<file delay="{slot["delay"]}" type="{slot["type"]}" index="{slot["index"]}" path="{path}"/>')
        lines.append("</mistergamedescription>")
        return "\n".join(lines) + "\n"

    def create(self, rel, folder="", name=None, system=None, entry=None, overwrite=False):
        self.require_online()
        system = system or self.system_for(rel)
        content = self.build_mgl(system, rel, entry)
        if not name:
            stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            name = self.load_titles().get(system, {}).get(stem.lower(), stem)
        name = safe_name(name)
        directory = self.folder_path(folder)
        if not directory.is_dir():
            raise FavError(tr("Ordner gibt es nicht: ", "No such folder: ") + folder)
        path = directory / f"{name}.mgl"
        if path.exists():
            if not overwrite:
                raise Exists(tr(f"„{name}“ gibt es dort schon.", f"“{name}” already exists there."))
            self._backup(path, self._stamp())
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return {"item": "/".join([*self.folder_parts(folder), path.name]),
                "tested": bool(self.systems[system].get("tested"))}

    # ---------------------------------------------------------------- Starten

    def _launch(self, card_path):
        """Datei auf der SD-Karte ueber MiSTer Remote starten (laedt den Core und das Spiel)."""
        self.post(f"{self.remote}/launch", {"path": "/media/fat/" + card_path})

    def start_favorite(self, item):
        """Einen vorhandenen Favoriten starten, also genau diese .mgl."""
        self.require_online()
        path = self.item_path(item)
        if not (path.is_file() and path.suffix.lower() == ".mgl"):
            raise FavError(tr("Kein Favorit: ", "Not a favorite: ") + item)
        self._launch(path.relative_to(self.root).as_posix())

    def start_game(self, rel, system=None, entry=None):
        """Ein Spiel aus der Sammlung starten, ohne es als Favorit anzulegen. Dazu entsteht
        dieselbe .mgl wie beim Anlegen, nur in einem eigenen Ordner und stets unter demselben Namen."""
        self.require_online()
        content = self.build_mgl(system or self.system_for(rel), rel, entry)
        folder = self.root / START_FOLDER
        folder.mkdir(exist_ok=True)
        (folder / "start.mgl").write_text(content, encoding="utf-8", newline="\n")
        self._launch(f"{START_FOLDER}/start.mgl")

    def mkdir(self, name, parent=""):
        self.require_online()
        name = safe_name(name)
        if not name.startswith("_"):
            name = "_" + name
        directory = self.folder_path(parent)
        if not directory.is_dir():
            raise FavError(tr("Ordner gibt es nicht: ", "No such folder: ") + parent)
        if (directory / name).exists():
            raise Exists(tr(f"Ordner „{name[1:]}“ gibt es schon.", f"Folder “{name[1:]}” already exists."))
        (directory / name).mkdir()
        return "/".join([*self.folder_parts(parent), name])

    # ---------------------------------------------------------------- Lesen

    def favorites(self, fresh=False):
        """Ordnerbaum mit Status. Der MiSTer antwortet ueber das Netz oft zaeh (Sekunden
        je Datei): deshalb parallel pruefen und Ergebnisse merken, bis sich die .mgl
        aendert, die ROMs neu eingelesen werden oder ein Tag vergangen ist."""
        self.require_online()
        files = []
        tree = self._tree("", files)
        cache = {} if fresh else self._load_cache()
        now = time.time()

        def check(found):
            item, path, stat = found
            stamp = [stat.st_mtime_ns, stat.st_size]
            known = cache.get(item["path"])
            if known and known["stamp"] == stamp and now - known["checked"] < 86400:
                info = known["info"]
            else:
                info = self.status(path)
            item.update(info)
            return item["path"], {"stamp": stamp, "checked": known["checked"] if known and known["info"] is info else now,
                                  "info": info}

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = dict(pool.map(check, files))
        # "gerade nicht lesbar" beim naechsten Mal neu versuchen
        self._save_cache({k: v for k, v in results.items() if v["info"]["status"] != "unknown"})
        return tree

    def _tree(self, folder, files):
        parts = self.folder_parts(folder)
        node = {"path": "/".join(parts), "name": parts[-1][1:] if parts else "@Favorites",
                "folders": [], "items": []}
        with os.scandir(self.folder_path(folder)) as scan:
            entries = sorted(scan, key=lambda e: e.name.lower())
        for entry in entries:
            child = "/".join([*parts, entry.name])
            if entry.is_dir() and entry.name.startswith("_") and len(parts) < 5:
                node["folders"].append(self._tree(child, files))
            elif entry.is_file() and entry.name.lower().endswith(".mgl"):
                item = {"path": child, "name": entry.name[:-4]}
                node["items"].append(item)
                files.append((item, Path(entry.path), entry.stat()))
        return node

    @property
    def cache_file(self):
        return self.data / "favorites-cache.json"

    def _load_cache(self):
        try:
            return json.loads(self.cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cache(self, cache):
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            temp = self.cache_file.with_name(f"favorites-cache.{threading.get_ident()}.tmp")
            temp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.cache_file)
        except OSError:
            pass  # nur ein Zwischenspeicher

    def system_of(self, rbf, setname, target):
        """System eines vorhandenen Favoriten, anhand von Core, setname und Dateiendung."""
        core = re.sub(r"_\d{8}$", "", rbf).lower()
        ext = target.rsplit(".", 1)[-1].lower()
        for system, spec in self.systems.items():
            if (spec["rbf"].lower() == core and spec.get("setname", "").lower() == setname.lower()
                    and any(ext in slot["exts"] for slot in spec["slots"])):
                return system
        return None

    def status(self, path):
        """ok | missing | unchecked (z.B. USB) | unknown (gerade nicht lesbar) | core
        Dazu System und ROM-Namen fuer das Cover."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {"status": "unknown", "target": ""}
        match = re.search(r'<file\b[^>]*?\bpath\s*=\s*"([^"]*)"', text, re.I)
        if not match:
            return {"status": "core", "target": ""}
        target = html.unescape(match.group(1))
        rbf = re.search(r"<rbf>\s*([^<]*?)\s*</rbf>", text, re.I)
        setname = re.search(r"<setname[^>]*>\s*([^<]*?)\s*</setname>", text, re.I)
        parts = target.split("/")
        names = [parts[-1].rsplit(".", 1)[0]]
        names += [p[:-4] for p in parts[:-1] if p.lower().endswith(".zip") and p[:-4] != names[0]]
        game = {"system": self.system_of(rbf.group(1) if rbf else "", setname.group(1) if setname else "", target),
                "roms": names}
        return {**game, **self._target_status(target)}

    def _target_status(self, target):
        absolute = "/" + re.sub(r"^(\.\./|/)+", "", target)
        if not absolute.startswith("/media/fat/"):
            return {"status": "unchecked", "target": target}
        rel = absolute[len("/media/fat/"):]
        result = {"target": rel}
        zipped = re.match(r"(.*?\.zip)/(.+)$", rel, re.I)
        file = self.fat(zipped.group(1) if zipped else rel)
        if not file.is_file():
            parts = rel.split("/")
            parent = self.fat("/".join(parts[:2])) if len(parts) > 2 else self.root
            return {**result, "status": "missing" if parent.is_dir() else "unknown"}
        if zipped:
            try:
                with zipfile.ZipFile(file) as archive:
                    names = {n.lower() for n in archive.namelist()}
            except (zipfile.BadZipFile, OSError):
                return {**result, "status": "unknown"}
            if zipped.group(2).lower() not in names:
                return {**result, "status": "missing"}
        return {**result, "status": "ok"}

    # ---------------------------------------------------------------- Aendern

    def _stamp(self):
        return datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def _backup(self, path, stamp):
        copy = self.data / "papierkorb" / stamp / path.relative_to(self.fav_root)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)

    def _inspect(self, directory):
        """Alle .mgl und Unterordner. Bricht ab, sobald etwas anderes darin liegt.
        Es wird nie rekursiv geloescht: 'cores' ist eine Verknuepfung auf alle Cores."""
        files, folders = [], [directory]
        with os.scandir(directory) as scan:
            entries = list(scan)  # Handle schliessen, sonst blockiert er das rmdir
        for entry in entries:
            if entry.is_dir() and entry.name.startswith("_") and not entry.is_symlink():
                sub_files, sub_folders = self._inspect(Path(entry.path))
                files += sub_files
                folders += sub_folders
            elif entry.is_file() and entry.name.lower().endswith(".mgl"):
                files.append(Path(entry.path))
            else:
                raise FavError(tr(f"„{directory.name}“ enthält „{entry.name}“, deshalb wird nichts gelöscht.",
                                  f"“{directory.name}” contains “{entry.name}”, so nothing is deleted."))
        return files, folders

    def delete(self, items):
        self.require_online()
        files, folders = [], []
        for item in items:  # erst alles pruefen, dann loeschen
            path = self.item_path(item)
            if path.is_file():
                files.append(path)
            elif path.is_dir():
                sub_files, sub_folders = self._inspect(path)
                files += sub_files
                folders += sub_folders
            else:
                raise FavError(tr("Gibt es nicht: ", "Does not exist: ") + item)
        stamp = self._stamp()
        files = list(dict.fromkeys(files))
        for path in files:
            self._backup(path, stamp)
        for path in files:
            path.unlink()
        for directory in sorted(set(folders), key=lambda p: len(p.parts), reverse=True):
            directory.rmdir()
        return {"files": len(files), "folders": len(set(folders)),
                "backup": str(self.data / "papierkorb" / stamp) if files else None}

    def rename(self, changes):
        """changes: [(Favorit oder Ordner, neuer Name)]. Erst alles pruefen, dann umbenennen.
        Die ROMs bleiben unberuehrt, nur der Menuetitel aendert sich."""
        self.require_online()
        plan, targets = [], set()
        for item, name in changes:
            source = self.item_path(item)
            if not source.exists():
                raise FavError(tr("Gibt es nicht: ", "Does not exist: ") + item)
            name = safe_name(name)
            if source.is_dir():
                name = name if name.startswith("_") else "_" + name
            else:
                name = safe_name(re.sub(r"\.mgl$", "", name, flags=re.I)) + ".mgl"
            destination = source.with_name(name)
            if name == source.name:
                continue
            key = str(destination).lower()
            # Nur Gross-/Kleinschreibung geaendert: das "vorhandene" Ziel ist die Quelle selbst.
            if key in targets or (destination.exists() and key != str(source).lower()):
                title = name.removesuffix(".mgl").lstrip("_")
                raise Exists(tr(f"„{title}“ gibt es dort schon.", f"“{title}” already exists there."))
            targets.add(key)
            plan.append((source, destination))
        # Tiefste zuerst, sonst zeigt ein Pfad nach dem Umbenennen des Ordners ins Leere.
        for source, destination in sorted(plan, key=lambda p: len(p[0].parts), reverse=True):
            if source.name.lower() != destination.name.lower():
                source.rename(destination)
                continue
            # Die SD-Karte lehnt reine Gross-/Kleinschreibung direkt ab: ueber Zwischennamen.
            temp = source.with_name(f"_umbenennen-{self._stamp()}{'.mgl' if source.is_file() else ''}")
            source.rename(temp)
            try:
                temp.rename(destination)
            except OSError:
                temp.rename(source)
                raise
        return len(plan)

    def move(self, items, target=""):
        self.require_online()
        directory = self.folder_path(target)
        if not directory.is_dir():
            raise FavError(tr("Ordner gibt es nicht: ", "No such folder: ") + target)
        plan = []
        for item in items:
            source = self.item_path(item)
            if not source.exists():
                raise FavError(tr("Gibt es nicht: ", "Does not exist: ") + item)
            destination = directory / source.name
            if destination == source:
                continue
            if source.is_dir() and (directory == source or source in directory.parents):
                raise FavError(tr("Ein Ordner kann nicht in sich selbst verschoben werden.",
                                  "A folder cannot be moved into itself."))
            if destination.exists() or destination in [d for _, d in plan]:
                raise Exists(tr(f"„{source.name}“ gibt es im Ziel schon.",
                                f"“{source.name}” already exists in the target folder."))
            plan.append((source, destination))
        for source, destination in plan:
            source.rename(destination)
        return len(plan)


# -------------------------------------------------------------------- CLI

def status_text(status):
    return {"ok": "OK", "missing": tr("FEHLT", "MISSING"), "unchecked": tr("nicht prüfbar", "not checkable"),
            "unknown": tr("gerade nicht lesbar", "unreadable now"), "core": tr("Core-Start", "core only")}[status]


def print_tree(node, only_problems=False, depth=0):
    pad = "  " * depth
    if not only_problems:
        print(f"{pad}[{node['path'] or '/'}]")
    for item in node["items"]:
        if only_problems and item["status"] in ("ok", "core"):
            continue
        print(f"{pad}  {status_text(item['status']):<8} {item['path']}  ->  {item['target']}")
    for folder in node["folders"]:
        print_tree(folder, only_problems, depth + 1)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    set_language(of_system())
    parser = argparse.ArgumentParser(description=tr("MiSTer-Favoriten verwalten", "Manage MiSTer favorites"))
    parser.add_argument("--root", help=tr("SD-Karte (Standard ", "SD card (default ") + DEFAULT_ROOT + ")")
    parser.add_argument("--data", help=tr("Ordner für Index und Papierkorb", "folder for index and recycle bin"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("scan", help=tr("ROM-Ordner neu einlesen", "read the ROM folders again"))
    p = sub.add_parser("search", help=tr("Spiel suchen, beste Fassung zuerst", "search, best version first"))
    p.add_argument("query")
    p.add_argument("--system")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--genre", choices=GENRES, help=tr("mit leerem Suchwort: alle Spiele des Genres", "with an empty query: all games of the genre"))
    p = sub.add_parser("bestof", help=tr("Best-of-Liste eines Systems mit den vorhandenen ROMs", "best-of list of a system with your ROMs"))
    p.add_argument("system", choices=sorted(bestof.LISTS))
    p = sub.add_parser("genres", help=tr("Genre-Dateien von GitHub neu laden", "download the genre files from GitHub"))
    p.add_argument("--launchbox", metavar="DB", help=tr("stattdessen Genres und Titel aus LaunchBox.Metadata.db uebernehmen",
                                                    "take genres and titles from LaunchBox.Metadata.db instead"))
    p = sub.add_parser("add", help=tr("Favoriten anlegen (ROM-Pfade aus 'search')", "create favorites (ROM paths from 'search')"))
    p.add_argument("rel", nargs="+")
    p.add_argument("--folder", default="", help=tr("Zielordner, z.B. _RPG", "target folder, e.g. _RPG"))
    p.add_argument("--name", help=tr("nur bei genau einem ROM", "only with exactly one ROM"))
    p.add_argument("--system")
    p.add_argument("--entry", help=tr("Datei innerhalb der ZIP", "file inside the ZIP"))
    p.add_argument("--overwrite", action="store_true")
    sub.add_parser("list", help=tr("Favoriten anzeigen", "show favorites"))
    sub.add_parser("check", help=tr("nur Favoriten mit Problemen anzeigen", "show broken favorites only"))
    p = sub.add_parser("start", help=tr("Favoriten oder ROM auf dem MiSTer starten (über MiSTer Remote)",
                                      "start a favorite or ROM on the MiSTer (via MiSTer Remote)"))
    p.add_argument("target", help=tr("Favorit (Zelda.mgl) oder, mit --rom, ein ROM-Pfad", "favorite (Zelda.mgl) or, with --rom, a ROM path"))
    p.add_argument("--rom", action="store_true")
    p.add_argument("--entry", help=tr("Datei innerhalb der ZIP", "file inside the ZIP"))
    p = sub.add_parser("mkdir", help=tr("Ordner anlegen", "create a folder"))
    p.add_argument("name")
    p.add_argument("--parent", default="")
    p = sub.add_parser("rename", help=tr("Favoriten oder Ordner umbenennen", "rename a favorite or folder"))
    p.add_argument("item")
    p.add_argument("name")
    p = sub.add_parser("move", help=tr("Favoriten oder Ordner verschieben", "move favorites or folders"))
    p.add_argument("items", nargs="+")
    p.add_argument("--to", default="")
    p = sub.add_parser("delete", help=tr("Favoriten oder Ordner löschen (Sicherung im Papierkorb)",
                                       "delete favorites or folders (a copy goes to the recycle folder)"))
    p.add_argument("items", nargs="+")
    p = sub.add_parser("covers", help=tr("alle Cover vorab laden", "download all covers in advance"))
    p.add_argument("--system")
    p = sub.add_parser("ui", help=tr("Weboberfläche starten", "start the web interface"))
    p.add_argument("--port", type=int, default=5055)
    p.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    mister = Mister(args.root, args.data)
    set_language(mister.language or of_system())

    try:
        if args.command == "ui":
            import server
            server.serve(mister, args.port, open_browser=not args.no_browser)
        elif args.command == "covers":
            from covers import Covers
            games = [g for g in mister.load_index()["games"] if args.system in (None, g["system"])]
            if not games:
                raise FavError(tr("Keine Spiele im Index, bitte zuerst 'scan' ausführen.",
                                  "No games in the index, please run 'scan' first."))
            done = Covers(mister.data, mister.systems, region=mister.region).preload(
                games, lambda text: print(text, flush=True))
            return 1 if done["failed"] else 0
        elif args.command == "scan":
            count, warnings = mister.scan(print)
            print(tr(f"{count} Spiele im Index.", f"{count} games in the index."), *warnings, sep="\n")
        elif args.command == "search":
            if not mister.load_index()["scanned"]:
                mister.scan()
            result = mister.search(args.query, args.system, args.limit, args.genre)
            scanned = mister.load_index()["scanned"]
            print(tr(f"{result['total']} Treffer (Index vom {scanned})", f"{result['total']} hits (index of {scanned})"))
            for hit in result["hits"]:
                title = f"   = {hit['name']}" if hit["name"] != hit["file"] else ""
                print(f"  [{hit['system']}] {hit['rel']}{title}")
        elif args.command == "bestof":
            listing = mister.best_of(args.system)
            print(listing["source"])
            for entry in listing["games"]:
                where = entry["hit"]["rel"] if entry["hit"] else tr("(nicht in der Sammlung)", "(not in your collection)")
                print(f"{entry['rank']:>3}. {entry['title']}  [{entry['genre']}]  {where}")
        elif args.command == "genres" and args.launchbox:
            try:
                counts = launchbox.save(args.launchbox, mister.data)
            except (sqlite3.Error, ValueError, KeyError) as error:
                raise FavError(tr("LaunchBox-Datenbank nicht lesbar: ", "Cannot read the LaunchBox database: ") + str(error))
            for system, count in counts.items():
                print(f"{mister.systems[system]['label']}: {count} " + tr("Spiele", "games"))
        elif args.command == "genres":
            mister.genres.fetch(print)
        elif args.command == "add":
            if args.name and len(args.rel) > 1:
                raise FavError(tr("--name geht nur mit genau einem ROM.", "--name works with exactly one ROM only."))
            failed = False
            for rel in args.rel:
                try:
                    made = mister.create(rel, args.folder, args.name, args.system, args.entry, args.overwrite)
                    note = "" if made["tested"] else tr("  (System noch nicht am MiSTer getestet)",
                                                        "  (system not yet tested on a MiSTer)")
                    print(tr("angelegt: ", "created: ") + made["item"] + note)
                except NeedsEntry as error:
                    failed = True
                    print(tr(f"FEHLER {rel}: {error} --entry mit einem davon:", f"ERROR {rel}: {error} --entry with one of:"),
                          *error.entries[:20], sep="\n  ")
                except FavError as error:
                    failed = True
                    print(tr("FEHLER", "ERROR") + f" {rel}: {error}")
            return 1 if failed else 0
        elif args.command in ("list", "check"):
            print_tree(mister.favorites(fresh=args.command == "check"), only_problems=args.command == "check")
        elif args.command == "start":
            if args.rom:
                try:
                    mister.start_game(args.target, entry=args.entry)
                except NeedsEntry as error:
                    raise FavError(f"{error} " + tr("--entry mit einem davon:", "--entry with one of:") + "\n  "
                                   + "\n  ".join(error.entries[:20]))
            else:
                mister.start_favorite(args.target)
            print(tr("Gestartet. Schau auf den Fernseher.", "Started. Look at your TV."))
        elif args.command == "mkdir":
            print(mister.mkdir(args.name, args.parent))
        elif args.command == "rename":
            print(f"{mister.rename([(args.item, args.name)])} " + tr("umbenannt.", "renamed."))
        elif args.command == "move":
            print(f"{mister.move(args.items, args.to)} " + tr("verschoben.", "moved."))
        elif args.command == "delete":
            done = mister.delete(args.items)
            print(tr(f"{done['files']} Favoriten und {done['folders']} Ordner gelöscht. Sicherung: {done['backup']}",
                     f"Deleted {done['files']} favorites and {done['folders']} folders. Backup: {done['backup']}"))
    except (FavError, OSError) as error:
        print(tr("FEHLER", "ERROR") + f": {explain(error, mister.root)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # Ueber den Modulnamen starten: server.py importiert "mister_fav" und wuerde
    # sonst eigene, nicht passende Fehlerklassen bekommen.
    import mister_fav
    sys.exit(mister_fav.main())
