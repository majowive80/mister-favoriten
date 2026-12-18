"""Best-of-Listen (bestof.json) den vorhandenen ROMs zuordnen."""
import json
import re
from pathlib import Path

from covers import NUMBERING, loose_keys, short_name
from lang import tr

LISTS = json.loads((Path(__file__).resolve().parent / "bestof.json").read_text(encoding="utf-8"))
# Fassungen, die man nicht meint, wenn man "das Spiel" sucht
VARIANT = re.compile(r"""\((hack|beta|proto|demo|sample|pirate)|\[(h|b\d|a\d|o\d|f\d|p\d|t\d|t-|t\+(?!ger))
                         |virtual\ console|(^|/)[^/]*(hacks|betas|prototypes|translations|color\ enhancements)[^/]*/""",
                     re.IGNORECASE | re.VERBOSE)
LATER_DISC = re.compile(r"\((disc|disk|side) ?([2-9]|b)\b", re.IGNORECASE)


def keys_of(name):
    # "+" unterscheidet Titel: "International Karate +" ist nicht "International Karate"
    return loose_keys(name.replace("+", " plus "))


def entry_keys(entry):
    """Alle Vergleichsschluessel eines Listeneintrags: Titel und Zweitnamen."""
    title, _, *aliases = entry
    return [key for name in (title, *aliases) for key in keys_of(name) or (name.lower(),)]


def game_keys(stem, titles):
    keys = list(keys_of(NUMBERING.sub("", stem)))
    short = short_name(stem)
    if short in titles:  # Neo Geo: Dateiname ist nur ein Kuerzel
        keys += [short, *keys_of(titles[short])]
    return keys


def genre_table():
    """{(System, Schluessel): Genre} - hilft bei Systemen ohne Genre-Datei."""
    table = {}
    for system, listing in LISTS.items():
        for entry in listing["games"]:
            for key in entry_keys(entry):
                table.setdefault((system, key), entry[1])
    return table


def lookup(system, games, titles, score):
    """Die Liste eines Systems, je Eintrag mit der besten vorhandenen Fassung (oder None)."""
    listing = LISTS.get(system)
    if not listing:
        return {"source": "", "url": None, "games": []}
    owned = {}
    for game in games:
        if game["system"] == system:
            stem = game["rel"].rpartition("/")[2].rsplit(".", 1)[0]
            for key in game_keys(stem, titles):
                owned.setdefault(key, []).append((game["rel"], stem))

    def preference(found):
        rel, stem = found
        return (bool(VARIANT.search(rel)), bool(LATER_DISC.search(stem)), -score(rel), len(stem), rel)

    result = []
    for rank, entry in enumerate(listing["games"], 1):
        title, genre = entry[:2]
        found = [item for key in entry_keys(entry) for item in owned.get(key, [])]
        hit = None
        if found:
            rel, stem = min(found, key=preference)
            hit = {"system": system, "rel": rel, "file": stem, "folder": rel.rpartition("/")[0], "name": title}
        result.append({"rank": rank, "title": title, "genre": genre, "hit": hit})
    return {"source": tr(listing["source"], listing.get("source_en", listing["source"])), "url": listing["url"],
            "games": result}
