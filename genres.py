"""Genres aus der libretro-database (GitHub), lokal unter data/genres gespeichert.

Die Dateien nennen je Spiel den Namen und ein Genre. Zugeordnet wird ueber den
Titel, mit denselben Regeln wie bei den Covern."""
import json
import re
from urllib.parse import quote

import launchbox
from covers import Index, download, match, plain_name, short_name

URL = "https://raw.githubusercontent.com/libretro/libretro-database/HEAD/metadat/genre/{name}.dat"
FILES = {
    "nes": ["Nintendo - Nintendo Entertainment System", "Nintendo - Family Computer Disk System"],
    "snes": ["Nintendo - Super Nintendo Entertainment System"],
    "n64": ["Nintendo - Nintendo 64"],
    "gba": ["Nintendo - Game Boy Advance"],
    "megadrive": ["Sega - Mega Drive - Genesis"],
    "32x": ["Sega - 32X"],
    "sms": ["Sega - Master System - Mark III"],
    "tgfx16": ["NEC - PC Engine - TurboGrafx 16"],
    "tgfx16cd": ["NEC - PC Engine CD - TurboGrafx-CD"],
    "vectrex": ["GCE - Vectrex"],
}
# Stichwort im Originalgenre -> unsere Kategorie. Der erste Treffer gilt.
CATEGORIES = [
    ("Beat 'em up", ("beat", "brawl")),
    ("Kampfspiel", ("fight", "wrestl", "boxing", "martial")),
    ("Shooter", ("shoot", "shmup", "gun", "fps", "first person", "first-person")),
    ("Jump 'n' Run", ("platform", "jump")),
    ("Rollenspiel", ("rpg", "role")),
    ("Rennspiel", ("rac", "driv")),
    ("Sport", ("sport", "soccer", "football", "baseball", "basketball", "golf", "tennis", "hockey", "bowling",
               "billiard", "pool", "skat", "ski", "snowboard", "fishing", "hunting", "olympic", "volleyball")),
    ("Puzzle", ("puzzle", "logic")),
    ("Strategie", ("strateg", "tactic", "war game", "tower defense")),
    ("Simulation", ("simulat", "flight")),
    ("Adventure", ("adventure", "visual novel", "point and click")),
    ("Brett & Karten", ("board", "card", "casino", "mahjong", "gambl", "pachinko", "quiz", "trivia", "chess",
                        "shogi", "parlor", "table")),
    ("Action", ("action", "arcade", "maze", "pinball", "run and gun", "run & gun", "hack and slash")),
]
GENRES = [name for name, _ in CATEGORIES] + ["Sonstiges"]


def category(original):
    low = original.lower()
    for name, words in CATEGORIES:
        if any(re.search(rf"\b{re.escape(word)}", low) for word in words):
            return name
    return "Sonstiges"


def parse(text):
    """{Spielname: Originalgenre} aus einer .dat-Datei."""
    games = {}
    for block in re.split(r"^game \($", text, flags=re.M)[1:]:
        name = re.search(r'^\s*(?:comment|name) "(.*)"\s*$', block, re.M)
        genre = re.search(r'^\s*genre "(.*)"\s*$', block, re.M)
        if name and genre:
            games.setdefault(name.group(1), genre.group(1))
    return games


class Genres:
    def __init__(self, data):
        self.data = data
        self.folder = data / "genres"
        self.extra = {}  # Indexe aus der LaunchBox-Liste
        self.games = None
        self.indexes = {}
        self.known = {}

    def fetch(self, report=print, fetch=download):
        self.folder.mkdir(parents=True, exist_ok=True)
        for names in FILES.values():
            for name in names:
                content = fetch(URL.format(name=quote(name)), limit=3_000_000)
                (self.folder / f"{name}.dat").write_bytes(content)
                report(f"{name}: {len(content) // 1024} KB")
        self.reload()

    def _index(self, system):
        if system not in self.indexes:
            games = {}
            for name in FILES.get(system, []):
                try:
                    text = (self.folder / f"{name}.dat").read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for game, genre in parse(text).items():
                    games.setdefault(game, category(genre))
            self.indexes[system] = (Index(list(games)), games) if games else None
        return self.indexes[system]

    def _extra_index(self, system):
        """Zweite Quelle: die aus LaunchBox uebernommene Liste (data/launchbox.json)."""
        if system not in self.extra:
            if self.games is None:
                self.games = launchbox.load(self.data)
            games = {}
            for genre, *titles in self.games.get(system, []):
                if genre:
                    for title in titles:
                        games.setdefault(title, category(genre))
            self.extra[system] = (Index(list(games)), games) if games else None
        return self.extra[system]

    def reload(self):
        self.indexes.clear()
        self.extra.clear()
        self.known.clear()
        self.games = None

    def available(self, system):
        return self._index(system) is not None or self._extra_index(system) is not None

    def of(self, system, stem):
        """Genre zum Dateinamen oder None."""
        key = (system, stem)
        if key not in self.known:
            self.known[key] = None
            names = list(dict.fromkeys([stem, plain_name(stem)]))
            for found in (self._index(system), self._extra_index(system)):
                name = match(names, found[0]) if found else None
                if name:
                    self.known[key] = found[1][name]
                    break
        return self.known[key]
