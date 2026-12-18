"""Genres und weitere Titel aus der Spieledatenbank einer vorhandenen LaunchBox-Installation.

Gelesen wird nur (Metadata\\LaunchBox.Metadata.db). Herausgezogen wird je System eine
kleine Liste nach data\\launchbox.json; danach braucht die App die Datenbank nicht mehr."""
import json
import sqlite3
from pathlib import Path
from lang import tr

PLATFORMS = {
    "snes": ["Super Nintendo Entertainment System", "Nintendo Satellaview"],
    "n64": ["Nintendo 64"],
    "nes": ["Nintendo Entertainment System", "Nintendo Famicom Disk System"],
    "megadrive": ["Sega Genesis"],
    "megacd": ["Sega CD"],
    "32x": ["Sega 32X"],
    "sms": ["Sega Master System"],
    "gameboy": ["Nintendo Game Boy"],
    "gbc": ["Nintendo Game Boy Color"],
    "gba": ["Nintendo Game Boy Advance"],
    "psx": ["Sony Playstation"],
    "saturn": ["Sega Saturn"],
    "neogeo": ["SNK Neo Geo AES", "SNK Neo Geo MVS"],
    "neogeocd": ["SNK Neo Geo CD"],
    "tgfx16": ["NEC TurboGrafx-16", "PC Engine SuperGrafx"],
    "tgfx16cd": ["NEC TurboGrafx-CD"],
    "vectrex": ["GCE Vectrex"],
    "c64": ["Commodore 64"],
    "amiga500": ["Commodore Amiga"],
    "amigacd32": ["Commodore Amiga CD32"],
    "x68000": ["Sharp X68000"],
}
FILE = "launchbox.json"


def extract(database):
    """{System: [[Genre, Titel, weitere Titel …]]}; Genre ist die Angabe von LaunchBox, evtl. leer."""
    db = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        result = {}
        for system, platforms in PLATFORMS.items():
            marks = ",".join("?" * len(platforms))
            games = {key: [genres or "", name] for key, name, genres in db.execute(
                f"select DatabaseID, Name, Genres from Games where Platform in ({marks}) order by DatabaseID", platforms)}
            for key, name in db.execute(
                    "select a.DatabaseID, a.AlternateName from GameAlternateTitles a join Games g using (DatabaseID) "
                    f"where g.Platform in ({marks}) order by a.DatabaseID, a.AlternateName", platforms):
                if name not in games[key]:
                    games[key].append(name)
            if games:
                result[system] = list(games.values())
        return result
    finally:
        db.close()


def save(database, data):
    """Liest die Datenbank und legt die Liste ab. Liefert {System: Anzahl Spiele}."""
    games = extract(database)
    if not games:
        raise ValueError(tr("In dieser Datenbank stehen keine passenden Systeme.",
                            "This database holds no matching systems."))
    data.mkdir(parents=True, exist_ok=True)
    temp = data / (FILE + ".tmp")
    temp.write_text(json.dumps(games, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(data / FILE)
    return {system: len(entries) for system, entries in games.items()}


def load(data):
    try:
        return json.loads((data / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
