"""Cover aus der Sammlung libretro-thumbnails (GitHub), lokal gespeichert.

Reihenfolge: Packungsbild, sonst Titelbildschirm, sonst Spielfoto. Geladen wird
bei Bedarf oder vorab fuer die ganze Sammlung (preload)."""
import http.client
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from urllib.parse import quote

import launchbox
from lang import tr

OWNER = "libretro-thumbnails"
LIST_URL = "https://api.github.com/repos/" + OWNER + "/{repo}/git/trees/HEAD?recursive=1"
TREE_URL = "https://api.github.com/repos/" + OWNER + "/{repo}/git/trees/{sha}"
IMAGE_URL = "https://raw.githubusercontent.com/" + OWNER + "/{repo}/HEAD/{folder}/{name}"
# Ordner in der Sammlung -> Unterordner auf diesem PC, in der Reihenfolge der Vorliebe
KINDS = {"Named_Boxarts": "", "Named_Titles": "_titles", "Named_Snaps": "_snaps"}
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"  # einzelne ".png" in der Sammlung sind in Wahrheit JPEGs
LIST_MAX_AGE = 30 * 24 * 3600
RETRY_AFTER = 600
REGIONS = {"germany": "germany", "g": "germany", "de": "germany", "europe": "europe", "e": "europe",
           "usa": "usa", "u": "usa", "japan": "japan", "j": "japan", "world": "world", "w": "world"}
FALLBACK_ORDER = ["europe", "world", "usa", "germany", "japan"]
ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7"}
# Nummern vor dem Titel: "001 ", "04. ", "12 - ", "1992-08-31 " und, nur vor Namen mit
# Regionsangabe, "19 " (eine einzelne Ziffer gehoert meist zum Titel: "3 Ninjas").
NUMBERING = re.compile(r"""^(?: \d{4}-\d\d-\d\d | 0\d{0,3}\.? | \d{1,4}\. | \d{1,4}\ -
                              | [1-9]\d{1,2}(?=\ .*\((?:USA|Europe|Japan|World|Germany)) )
                           [\s_]+ (?:-\s+)? (?=\S)""", re.VERBOSE)


# Zusaetze gepatchter und uebersetzter ROMs, die nicht zum Titel gehoeren
PATCHED = re.compile(r"""\s*(?:PAL[- ]to[- ]NTSC|NTSC[- ]to[- ]PAL)(?:\ Patched)?
    | \s*\(?\b(?:English\ )?(?:Patched|Translated)\b\)?
    | \s*\bSNES\ ROM\b | \s*-\ NicoBlog\b | \s*\((?:T-)?Eng[^)]*\)""", re.I | re.VERBOSE)


@lru_cache(maxsize=100_000)
def plain_name(name):
    """'Mystic_Ark_English_Translated' -> 'Mystic Ark', 'Terranigma PAL-to-NTSC Patched' -> 'Terranigma'."""
    if " " not in name:
        name = name.replace("_", " ")
    return PATCHED.sub("", name).strip() or name


def download(url, limit=80_000_000):
    # Bewusst ohne persoenliche Angaben im User-Agent.
    request = urllib.request.Request(url, headers={"User-Agent": "mister-favoriten/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read(limit + 1)
    except http.client.HTTPException as error:  # z.B. mitten in der Antwort abgebrochen
        raise OSError(f"Download abgebrochen: {error!r}") from error
    if len(data) > limit:
        raise OSError("Antwort zu groß")
    return data


def short_name(name):
    """Romset-Kuerzel wie beim Neo Geo: 'kof98' oder 'Super Sidekicks (ssideki)'."""
    inside = re.search(r"\(([a-z0-9]+)\)\s*$", name)
    return (inside.group(1) if inside else name).lower()


@lru_cache(maxsize=100_000)
def exact_key(name):
    """So benennt libretro die Dateien: einige Zeichen werden zu '_'."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", name).lower()


@lru_cache(maxsize=100_000)
def title_key(name):
    """Titel ohne Zusaetze und ohne Artikel: 'Legend of Zelda, The (USA)' == 'The Legend of Zelda'."""
    base = re.split(r"\s*[(\[]", name)[0].lower()
    base = re.sub(r"^(the|a) ", "", base)
    base = re.sub(r", (the|a)\b", "", base)
    return " ".join(re.sub(r"[^0-9a-z]+", " ", base).split())


@lru_cache(maxsize=100_000)
def loose_keys(name):
    """Fuer abweichende Schreibweisen: ohne Leerzeichen, Satzzeichen, 'and' und 'the',
    roemische Zahlen als Ziffern. Zweittitel ('A ~ B') zaehlen einzeln."""
    base = re.split(r"\s*[(\[]", name)[0]
    base = re.sub(r"_(19|20)\d\d_.*$", "", re.sub(r"^\d+_", "", base))  # 228_SkyShark_1988_Taito
    keys = []
    for part in [base, *(base.split(" ~ ") if " ~ " in base else [])]:
        plain = unicodedata.normalize("NFKD", part).encode("ascii", "ignore").decode().lower()
        words = re.sub(r"[^0-9a-z]+", " ", plain).split()
        key = "".join(ROMAN.get(w, w) for w in words if w not in ("and", "the"))
        if len(key) > 2 and key not in keys:
            keys.append(key)
    return tuple(keys)


def regions(name):
    found = set()
    for group in re.findall(r"\(([^)]*)\)", name.lower()):
        found |= {REGIONS[part.strip()] for part in group.split(",") if part.strip() in REGIONS}
    if "[t+ger" in name.lower():
        found.add("germany")
    return found


class Index:
    """Die Bildnamen eines Systems, einmal vorsortiert: sonst dauert jede Suche zu lange."""

    def __init__(self, cover_names, alt_titles=False, order=FALLBACK_ORDER):
        self.order = order  # welche Region, wenn keine zum ROM passt
        self.exact = {exact_key(c): c for c in cover_names}
        self.titles, self.loose, self.heads = {}, {}, {}
        for cover in cover_names:
            self.titles.setdefault(title_key(cover), []).append(cover)
            for key in loose_keys(cover):
                self.loose.setdefault(key, []).append(cover)
            # Titel mit Untertitel ("Zool - Ninja of the Nth Dimension") auch unter dem Haupttitel merken,
            # und Kuerzel-Titel ("CTR - Crash Team Racing") unter dem ausgeschriebenen Teil.
            if " - " in cover:
                parts = re.split(r"\s*[(\[]", cover)[0].split(" - ")
                for part in {parts[0], parts[-1]}:
                    for key in loose_keys(part):
                        self.heads.setdefault(key, []).append(cover)
            # Beim Neo Geo heissen die Bilder "Westtitel _ Japantitel (NGM-063)": auch unter dem ersten Titel auffindbar.
            head = cover.split(" _ ")[0] if alt_titles and " _ " in cover else None
            if head:
                self.titles.setdefault(title_key(head), []).append(cover)
                for key in loose_keys(head):
                    self.loose.setdefault(key, []).append(cover)


def match(rom_names, cover_names):
    """Passendstes Bild fuer ein ROM. rom_names: moegliche Namen, wichtigster zuerst."""
    index = cover_names if isinstance(cover_names, Index) else Index(cover_names)
    # Listennummern wie "001 " erst abschneiden, wenn der volle Name nichts ergibt.
    stripped = [NUMBERING.sub("", name) for name in rom_names]
    attempts = [rom_names] if stripped == list(rom_names) else [rom_names, stripped]
    for names in attempts:
        for name in names:
            if exact_key(name) in index.exact:
                return index.exact[exact_key(name)]
        for name in names:
            candidates = index.titles.get(title_key(name)) if title_key(name) else None
            if candidates:
                return _best(name, candidates, index.order)
    for names in attempts:
        for name in names:
            for key in loose_keys(name):
                if key in index.loose:
                    return _best(name, index.loose[key], index.order)
    # Zuletzt: nur der Haupttitel stimmt, aber nur wenn er eindeutig ist (nicht Zelda 1 oder 3).
    for names in attempts:
        for name in names:
            for key in loose_keys(name):
                found = index.heads.get(key)
                if not found:
                    continue
                # Eindeutig: ein Titel, oder einer, mit dem alle anderen beginnen (Snatcher / Snatcher - Pilot Disk).
                shortest = min((title_key(c) for c in found), key=len)
                if all(title_key(c) + " " == shortest + " " or title_key(c).startswith(shortest + " ") for c in found):
                    return _best(name, [c for c in found if title_key(c) == shortest], index.order)
    return None


def _best(name, candidates, fallback=FALLBACK_ORDER):
    own = regions(name)

    def rank(cover):
        theirs = regions(cover)
        order = min((fallback.index(r) for r in theirs), default=len(fallback))
        odd = bool(re.search(r"\((beta|proto|demo|sample|pirate|hack)", cover.lower()))
        return (odd, not own & theirs, order, len(cover), cover)

    return min(candidates, key=rank)


class Covers:
    def __init__(self, data, systems, fetch=download, region="germany"):
        self.order = FALLBACK_ORDER
        self.lists = {}
        self.set_region(region)
        self.folder = data / "covers"
        self.titles_file = data / "titles.json"
        self.systems = systems
        self.fetch = fetch
        self.failed = {}
        self.list_locks = {}
        self.titles = (None, {})
        self.alias_table = (None, {})
        self.slots = threading.Semaphore(4)

    def set_region(self, region):
        order = FALLBACK_ORDER
        if region in ("usa", "japan"):
            order = [region, "world", *(r for r in FALLBACK_ORDER if r not in (region, "world"))]
        if order != self.order:
            self.order = order
            self.lists = {}  # die Bildnamen neu sortieren

    def _titles(self, system):
        """Echte Titel zu Romset-Kuerzeln, beim Einlesen der ROMs gespeichert."""
        try:
            stamp = self.titles_file.stat().st_mtime_ns
            if stamp != self.titles[0]:
                self.titles = (stamp, json.loads(self.titles_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}
        return self.titles[1].get(system, {})

    def _aliases(self, system, names):
        """Andere Titel desselben Spiels laut LaunchBox (z. B. japanisch und englisch)."""
        data = self.folder.parent
        try:
            stamp = (data / launchbox.FILE).stat().st_mtime_ns
        except OSError:
            return []
        if stamp != self.alias_table[0]:
            self.alias_table = (stamp, {})
            self.alias_games = launchbox.load(data)
        table = self.alias_table[1]
        if system not in table:
            found = {}
            for entry in self.alias_games.get(system, []):
                for title in entry[1:]:
                    for key in loose_keys(title)[:1]:
                        # steht ein Titel bei zwei Spielen, hilft er nicht weiter
                        found[key] = None if key in found and found[key] != entry[1:] else entry[1:]
            table[system] = found
        for name in names:
            for key in loose_keys(plain_name(name))[:1]:
                if table[system].get(key):
                    return table[system][key]
        return []

    def _fetch_names(self, repo):
        """{Ordner der Sammlung: [Bildnamen]}"""
        try:
            tree = json.loads(self.fetch(LIST_URL.format(repo=quote(repo))))
        except OSError:
            tree = {"truncated": True, "tree": []}
        names = {kind: [] for kind in KINDS}
        for entry in tree["tree"]:
            kind, _, name = entry["path"].partition("/")
            if kind in names and name.endswith(".png"):
                names[kind].append(name[:-4])
        if tree.get("truncated"):  # sehr grosse Sammlungen: die Ordner einzeln abfragen
            root = json.loads(self.fetch(TREE_URL.format(repo=quote(repo), sha="HEAD")))
            for entry in root["tree"]:
                if entry["path"] in names:
                    part = json.loads(self.fetch(TREE_URL.format(repo=quote(repo), sha=quote(entry["sha"]))))
                    names[entry["path"]] = [e["path"][:-4] for e in part["tree"] if e["path"].endswith(".png")]
        return names

    def _index(self, repo):
        """[(Ordner, Index)] in der Reihenfolge der Vorliebe, oder None."""
        # Je System eine Sperre: eine grosse Liste soll die anderen nicht aufhalten.
        with self.list_locks.setdefault(repo, threading.Lock()):
            if repo in self.lists:
                return self.lists[repo]
            cache = self.folder / "_listen" / f"{repo}.json"
            try:
                stale = time.time() - cache.stat().st_mtime > LIST_MAX_AGE
                names = json.loads(cache.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stale, names = True, None
            if isinstance(names, list):  # altes Format: nur Packungsbilder
                stale, names = True, {"Named_Boxarts": names}
            if stale and time.time() - self.failed.get(repo, 0) > RETRY_AFTER:
                try:
                    names = self._fetch_names(repo)
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    cache.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
                except (OSError, ValueError, KeyError):
                    self.failed[repo] = time.time()  # z.B. offline oder GitHub-Limit
            if names is None:
                return None
            indexes = [(kind, Index(names.get(kind, []), repo == "SNK_-_Neo_Geo", self.order)) for kind in KINDS]
            if repo not in self.failed:
                self.lists[repo] = indexes
            return indexes

    def _image(self, repo, kind, name):
        """Bilddaten; GitHub liefert bei Verknuepfungen nur den Namen des Ziels."""
        for _ in range(3):
            data = self.fetch(IMAGE_URL.format(repo=quote(repo), folder=kind, name=quote(name)))
            if data.startswith((PNG, JPEG)):
                return data
            name = data.decode("utf-8", "replace").strip()
            if len(name) > 250 or "/" in name or "\\" in name or not name.endswith(".png"):
                break
        return None

    def _locate(self, system, rom_names):
        """(Sammlung, Ordner, Bildname, lokale Datei) zum ROM oder None."""
        spec = self.systems.get(system, {})
        if not spec.get("covers"):
            return None
        titles = self._titles(system)
        names = [*rom_names, *(titles[short_name(n)] for n in rom_names if short_name(n) in titles)]
        names += [p for p in map(plain_name, names) if p not in names]
        repos = [spec["covers"], *spec.get("more_covers", [])]
        # Erst unter den eigenen Namen suchen, nur ohne Treffer unter anderen Titeln des Spiels.
        for attempt in (names, None):
            attempt = attempt or self._aliases(system, names)
            if not attempt:
                continue
            for repo in repos:
                for kind, index in self._index(repo) or []:
                    cover = match(attempt, index)
                    if cover and "/" not in cover and "\\" not in cover:
                        filename = re.sub(r'[\\/:*?"<>|]', "_", cover) + ".png"
                        return repo, kind, cover, self.folder / system / KINDS[kind] / filename
        return None

    def identify(self, system, rom_names):
        """(Kennung, lokale Datei) des Covers zum ROM oder None. Verschiedene ROM-Fassungen
        teilen sich oft dasselbe Bild; dieselbe Kennung heisst: dasselbe Bild."""
        found = self._locate(system, rom_names)
        return (found[-1].relative_to(self.folder).as_posix(), found[-1]) if found else None

    def _store(self, repo, kind, cover, target):
        data = self._image(repo, kind, cover + ".png")
        if data is None:
            raise OSError("kein Bild")
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f"{target.name}.{threading.get_ident()}.tmp")
        temp.write_bytes(data)
        temp.replace(target)

    def path(self, system, rom_names):
        """Lokale Bilddatei zum ROM oder None."""
        found = self._locate(system, rom_names)
        if not found:
            return None
        target = found[-1]
        if target.is_file():
            return target
        if time.time() - self.failed.get(target, 0) <= RETRY_AFTER:
            return None
        with self.slots:
            try:
                self._store(*found)
            except OSError:
                self.failed[target] = time.time()
                return None
        return target

    def preload(self, games, report=print, workers=8, pause=time.sleep):
        """Alle fehlenden Bilder zu den Index-Eintraegen {system, rel} laden."""
        missing, wanted = self.missing(games, report)
        report(tr(f"{wanted} Bilder passen zur Sammlung, {len(missing)} fehlen noch.",
                  f"{wanted} pictures match your collection, {len(missing)} are missing."))
        return {"wanted": wanted, **self.load(missing, report, workers=workers, pause=pause)}

    def missing(self, games, report=print, stop=None):
        """(Fundstellen der noch fehlenden Bilder, Zahl aller passenden Bilder)"""
        wanted = {}
        for system in sorted({game["system"] for game in games}):
            repo = self.systems.get(system, {}).get("covers")
            if repo and (not self._index(repo) or repo in self.failed):
                report(tr(f"{system}: Bilderliste gerade nicht abrufbar, später erneut versuchen.",
                          f"{system}: the picture list is not available right now, try again later."))
        for game in games:
            if stop and stop.is_set():
                break
            stem = game["rel"].rpartition("/")[2].rsplit(".", 1)[0]
            found = self._locate(game["system"], [stem])
            if found:
                wanted[found[-1]] = found
        return [found for target, found in sorted(wanted.items()) if not target.is_file()], len(wanted)

    def load(self, missing, report=print, progress=None, stop=None, workers=8, pause=time.sleep):
        """Die Bilder laden. progress(fertig, fehlgeschlagen) nach jedem Bild; stop: Event zum Abbrechen."""
        def fetch_one(found):
            for attempt in range(5):
                if stop and stop.is_set():
                    return None
                try:
                    self._store(*found)
                    return True
                except urllib.error.HTTPError as error:
                    if error.code not in (403, 429, 500, 502, 503):
                        return False
                    wait = error.headers.get("Retry-After") if error.headers else None
                    pause(int(wait) if wait and wait.isdigit() else 30 * (attempt + 1))  # GitHub bremst
                except OSError:
                    pause(2)
            return False

        loaded = failed = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = [pool.submit(fetch_one, found) for found in missing]
            for done, job in enumerate(as_completed(jobs), 1):
                result = job.result()
                loaded += result is True
                failed += result is False
                if progress:
                    progress(loaded + failed, failed)
                if done % 500 == 0 or done == len(missing):
                    report(tr(f"{done} von {len(missing)} geladen, {failed} fehlgeschlagen",
                              f"{done} of {len(missing)} downloaded, {failed} failed"))
        return {"loaded": loaded, "failed": failed}
