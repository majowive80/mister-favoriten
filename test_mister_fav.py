"""Tests gegen eine nachgebildete SD-Karte in einem Temp-Ordner. Der MiSTer wird nicht angefasst.

Aufruf:  python -m unittest test_mister_fav
Nachbildung zum Ausprobieren der Oberfläche:  python test_mister_fav.py <zielordner>
"""
import errno
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import bestof
import covers
import genres
import lang
import launchbox
import mister_fav
import server
from mister_fav import Exists, FavError, Mister, NeedsEntry

ZELDA_DE = "cifs/snes/Romset 1/3 Deutsch/The Legend of Zelda - A Link to the Past (G).smc"


def build_card(root):
    def put(rel, content=b"x"):
        path = root.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def put_zip(rel, *names):
        path = put(rel)
        with zipfile.ZipFile(path, "w") as archive:
            for name in names:
                archive.writestr(name, "x")

    put(ZELDA_DE)
    put_zip("cifs/snes/1G1R/Legend of Zelda, The - A Link to the Past (USA).zip", "Zelda (USA).sfc")
    put_zip("cifs/snes/1G1R/Tom & Jerry (Europe).zip", "Tom & Jerry (Europe).sfc")
    put_zip("cifs/snes/1G1R/Super Metroid (Europe) (En,Fr,De).zip", "Super Metroid (Europe) (En,Fr,De).sfc")
    put_zip("cifs/snes/Sammlung.zip", "A (USA).sfc", "B (Europe).sfc")
    put("cifs/snes/boot.rom")
    put("games/SNES/mister-boot.sfc")
    put("cifs/NeoGeo-CD/3 Count Bout (World).chd")
    put("cifs/n64/Super Mario 64 (Europe).z64")
    put("cifs/NeoGeo/1G1R/kof98.neo")
    put("games/NeoGeo/romsets.xml",
        b'<romsets>\n<romset name="kof98" altname="The King of Fighters &apos;98" publisher="SNK" />\n</romsets>\n')
    put("_@Favorites/cores/SNES_20260603.rbf")
    put("_@Favorites/Kaputt.mgl", b'<mistergamedescription>\n<rbf>_Console/SNES</rbf>\n'
        b'<file delay="2" type="f" index="0" path="/media/fat/cifs/snes/weg/Kaputt.sfc"/>\n</mistergamedescription>\n')


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.card = Path(self.temp.name) / "sd"
        build_card(self.card)
        self.mister = Mister(self.card, Path(self.temp.name) / "data")
        self.mister.scan()

    def read(self, item):
        return (self.card / "_@Favorites" / item).read_text(encoding="utf-8")


class CoreTest(Base):
    def test_scan_skips_boot_files(self):
        rels = [g["rel"] for g in self.mister.load_index()["games"]]
        self.assertIn(ZELDA_DE, rels)
        self.assertFalse([r for r in rels if "boot" in r])

    def test_german_version_ranks_first(self):
        self.assertEqual(self.mister.search("zelda link past")["hits"][0]["rel"], ZELDA_DE)

    def test_create_plain_and_zip_with_ampersand(self):
        self.mister.create(ZELDA_DE)
        self.assertIn('delay="2" type="f" index="0" path="../../../../../media/fat/' + ZELDA_DE,
                      self.read("The Legend of Zelda - A Link to the Past (G).mgl"))
        self.mister.create("cifs/snes/1G1R/Tom & Jerry (Europe).zip")
        text = self.read("Tom & Jerry (Europe).mgl")
        self.assertIn("Tom &amp; Jerry (Europe).zip/Tom &amp; Jerry (Europe).sfc", text)
        statuses = {i["name"]: i["status"] for i in self.mister.favorites()["items"]}
        self.assertEqual(statuses["Tom & Jerry (Europe)"], "ok")
        self.assertEqual(statuses["Kaputt"], "missing")

    def test_cd_system(self):
        self.mister.create("cifs/NeoGeo-CD/3 Count Bout (World).chd")
        self.assertIn('delay="1" type="s" index="1"', self.read("3 Count Bout (World).mgl"))

    def test_ambiguous_zip_and_no_silent_overwrite(self):
        with self.assertRaises(NeedsEntry):
            self.mister.create("cifs/snes/Sammlung.zip")
        self.mister.create("cifs/snes/Sammlung.zip", entry="B (Europe).sfc", name="B")
        with self.assertRaises(Exists):
            self.mister.create(ZELDA_DE, name="B")
        self.mister.create(ZELDA_DE, name="B", overwrite=True)
        self.assertTrue(list(self.mister.data.glob("papierkorb/*/B.mgl")))

    def test_folders_move_delete(self):
        folder = self.mister.mkdir("Rollenspiele")
        self.assertEqual(folder, "_Rollenspiele")
        sub = self.mister.mkdir("Alt", folder)
        self.mister.create(ZELDA_DE, folder=sub, name="Zelda")
        self.mister.move(["Kaputt.mgl"], folder)
        self.assertEqual([i["name"] for i in self.mister.favorites()["folders"][0]["items"]], ["Kaputt"])
        done = self.mister.delete([folder, f"{folder}/Kaputt.mgl"])
        self.assertEqual((done["files"], done["folders"]), (2, 2))
        self.assertFalse((self.card / "_@Favorites" / "_Rollenspiele").exists())
        self.assertEqual(len(list(Path(done["backup"]).rglob("*.mgl"))), 2)

    def test_cores_are_never_touched(self):
        for bad in (["cores"], ["_../cores"], [""], ["cores/SNES_20260603.rbf"], ["../cifs"]):
            with self.assertRaises(FavError, msg=bad):
                self.mister.delete(bad)
        folder = self.mister.mkdir("Mit Cores")
        self.mister.create(ZELDA_DE, folder=folder)
        (self.card / "_@Favorites" / folder / "cores").mkdir()
        with self.assertRaises(FavError):
            self.mister.delete([folder])
        self.assertEqual(len(list((self.card / "_@Favorites" / folder).glob("*.mgl"))), 1)
        self.assertTrue((self.card / "_@Favorites/cores/SNES_20260603.rbf").exists())

    def test_unreadable_source_keeps_old_index(self):
        (self.card / "cifs").rename(self.card / "cifs-weg")
        count, warnings = self.mister.scan()
        self.assertGreater(count, 0)
        self.assertTrue(warnings)
        self.assertEqual(self.mister.favorites()["items"][0]["status"], "unknown")


class RenameTest(Base):
    def test_rename_favorite_and_folder(self):
        folder = self.mister.mkdir("Alt")
        self.mister.create(ZELDA_DE, folder=folder, name="Zelda (G)")
        before = self.read("_Alt/Zelda (G).mgl")
        self.assertEqual(self.mister.rename([(folder, "Rollenspiele"), (f"{folder}/Zelda (G).mgl", "Zelda")]), 2)
        self.assertEqual(self.read("_Rollenspiele/Zelda.mgl"), before)

    def test_rename_never_overwrites_and_keeps_cores(self):
        self.mister.create(ZELDA_DE, name="Zelda")
        for changes in ([("Zelda.mgl", "Kaputt")], [("Zelda.mgl", "Neu"), ("Kaputt.mgl", "neu")], [("cores", "x")]):
            with self.assertRaises(FavError, msg=changes):
                self.mister.rename(changes)
        self.assertEqual(sorted(i["name"] for i in self.mister.favorites()["items"]), ["Kaputt", "Zelda"])
        self.assertEqual(self.mister.rename([("Zelda.mgl", "ZELDA")]), 1)

    def test_favorite_knows_system_and_rom(self):
        self.mister.create("cifs/snes/1G1R/Tom & Jerry (Europe).zip", name="Anders")
        self.mister.create("cifs/NeoGeo-CD/3 Count Bout (World).chd")
        items = {i["name"]: i for i in self.mister.favorites()["items"]}
        self.assertEqual((items["Anders"]["system"], items["Anders"]["roms"]), ("snes", ["Tom & Jerry (Europe)"]))
        self.assertEqual(items["3 Count Bout (World)"]["system"], "neogeocd")


COVER_NAMES = ["Tom _ Jerry (Europe)", "Legend of Zelda, The - A Link to the Past (USA)",
               "Legend of Zelda, The - A Link to the Past (Germany)", "Chrono Trigger (USA)"]
IMAGE = covers.PNG + b"bild"


def fake_github(url):
    if "git/trees" in url:
        return json.dumps({"tree": [{"path": f"Named_Boxarts/{n}.png"} for n in COVER_NAMES]}).encode()
    if "Chrono" in url:
        return b"Tom _ Jerry (Europe).png"  # Verknuepfung im Repository
    return IMAGE


class CoverTest(Base):
    def setUp(self):
        super().setUp()
        self.requests = []

        def fetch(url):
            self.requests.append(url)
            return fake_github(url)

        self.covers = covers.Covers(self.mister.data, self.mister.systems, fetch)

    def test_matching(self):
        self.assertEqual(covers.match(["Tom & Jerry (Europe)"], COVER_NAMES), COVER_NAMES[0])
        self.assertEqual(covers.match(["The Legend of Zelda - A Link to the Past (G)"], COVER_NAMES), COVER_NAMES[2])
        self.assertEqual(covers.match(["Chrono Trigger (U) [T+Ger2.00F]"], COVER_NAMES), "Chrono Trigger (USA)")
        self.assertIsNone(covers.match(["Unbekannt"], COVER_NAMES))

    def test_numbered_names(self):
        for prefix in ("001 ", "04. ", "12 - ", "1995-08-22 ", "19 "):
            self.assertEqual(covers.match([prefix + "Chrono Trigger (USA)"], COVER_NAMES), "Chrono Trigger (USA)", prefix)
        # Zahlen, die zum Titel gehoeren, bleiben stehen
        self.assertEqual(covers.match(["1942 (USA)"], ["1942 (USA)"]), "1942 (USA)")
        self.assertIsNone(covers.match(["3 Chrono Trigger (USA)"], COVER_NAMES))
        self.assertIsNone(covers.match(["19 Chrono Trigger"], COVER_NAMES))

    def test_other_spellings(self):
        names = ["Skyblazer (Europe)", "Double Dragon II - The Revenge (Japan)", "Ant Attack (USA)",
                 "Daimakaimura ~ Ghouls'n Ghosts (World)", "Sentinel (Europe)"]
        for rom, cover in [("Sky Blazer", names[0]), ("Double Dragon 2 - Revenge (J)", names[1]),
                           ("Ghouls'n Ghosts (USA)", names[3]), ("Sentinel The", names[4])]:
            self.assertEqual(covers.match([rom], names), cover, rom)
        self.assertIsNone(covers.match(["Bat Attack"], names))  # nur aehnlich reicht nicht

    def test_title_screen_if_there_is_no_box(self):
        def github(url):
            if "git/trees" in url:
                return json.dumps({"tree": [{"path": "Named_Boxarts/Chrono Trigger (USA).png"},
                                            {"path": "Named_Snaps/Nur Foto.png"},
                                            {"path": "Named_Titles/Nur Titel.png"},
                                            {"path": "Named_Snaps/Nur Titel.png"},
                                            {"path": "Named_Titles/Chrono Trigger (USA).png"}]}).encode()
            self.requests.append(url)
            return IMAGE

        loader = covers.Covers(self.mister.data, self.mister.systems, github)
        for name, folder in [("Chrono Trigger (USA)", "snes"), ("Nur Titel", "_titles"), ("Nur Foto", "_snaps")]:
            self.assertEqual(loader.path("snes", [name]).parent.name, folder, name)
        self.assertEqual([url.split("/")[-2] for url in self.requests], ["Named_Boxarts", "Named_Titles", "Named_Snaps"])

    def test_old_list_cache_is_renewed(self):
        cache = self.mister.data / "covers/_listen"
        cache.mkdir(parents=True)
        repo = self.mister.systems["snes"]["covers"]
        (cache / f"{repo}.json").write_text('["Alt"]', encoding="utf-8")
        self.assertIsNotNone(self.covers.path("snes", ["Chrono Trigger (USA)"]))
        self.assertIn("Named_Titles", json.loads((cache / f"{repo}.json").read_text(encoding="utf-8")))

    def test_neogeo_short_names(self):
        def github(url):
            if "git/trees" in url:
                return json.dumps({"tree": [{"path": "Named_Boxarts/King of Fighters '98, The.png"}]}).encode()
            return IMAGE

        hit = self.mister.search("king of fighters")["hits"][0]
        self.assertEqual((hit["name"], hit["file"]), ("The King of Fighters '98", "kof98"))
        loader = covers.Covers(self.mister.data, self.mister.systems, github)
        self.assertIsNotNone(loader.path("neogeo", ["kof98"]))
        made = self.mister.create(hit["rel"])
        self.assertEqual(made["item"], "The King of Fighters '98.mgl")

    def test_downloads_once_and_follows_links(self):
        first = self.covers.path("snes", ["Chrono Trigger (USA)"])
        self.assertEqual(first.read_bytes(), IMAGE)
        count = len(self.requests)
        self.assertEqual(self.covers.path("snes", ["Chrono Trigger (USA)"]), first)
        self.assertEqual(len(self.requests), count)
        self.assertIsNone(self.covers.path("snes", ["Unbekannt"]))
        self.assertIsNone(self.covers.path("gibtsnicht", ["Chrono Trigger (USA)"]))

    def test_preload(self):
        games = [{"system": "snes", "rel": "games/SNES/Chrono Trigger (USA).sfc"},
                 {"system": "snes", "rel": "cifs/snes/Tom & Jerry (Europe).zip"},
                 {"system": "snes", "rel": "games/SNES/Unbekannt.sfc"}]
        self.assertEqual(self.covers.preload(games, lambda text: None), {"wanted": 2, "loaded": 2, "failed": 0})
        self.assertEqual(self.covers.preload(games, lambda text: None)["loaded"], 0)

    def test_truncated_list(self):
        def large(url):
            if url.endswith("recursive=1"):
                return json.dumps({"truncated": True, "tree": []}).encode()
            if url.endswith("/HEAD"):
                return json.dumps({"tree": [{"path": "Named_Boxarts", "sha": "abc"}]}).encode()
            if url.endswith("/abc"):
                return json.dumps({"tree": [{"path": "Chrono Trigger (USA).png"}]}).encode()
            return IMAGE

        loader = covers.Covers(self.mister.data, self.mister.systems, large)
        self.assertIsNotNone(loader.path("snes", ["Chrono Trigger (USA)"]))

    def test_offline_is_not_an_error(self):
        def offline(url):
            raise OSError("offline")

        self.assertIsNone(covers.Covers(self.mister.data, self.mister.systems, offline).path("snes", ["x"]))


DAT = """game (
\tcomment "Super Metroid (USA)"
\tgenre "Action"
\trom ( crc 00000000 )
)

game (
\tcomment "Legend of Zelda, The - A Link to the Past (USA)"
\tgenre "Role-playing (RPG)"
\trom ( crc 00000001 )
)
"""


class NeoGeoCoverNamesTest(unittest.TestCase):
    NAMES = ["Samurai Shodown II _ Shin Samurai Spirits - Haohmaru jigokuhen (NGM-063)(NGH-063)",
             "The King of Fighters '98 - The Slugfest _ King of Fighters '98 - dream match never ends (NGM-2420)",
             "Mario _ Wario"]

    def test_first_title_finds_the_cover_only_for_neo_geo(self):
        neo = covers.Index(self.NAMES, alt_titles=True)
        self.assertEqual(covers.match(["Samurai Shodown II"], neo), self.NAMES[0])
        self.assertEqual(covers.match(["King of Fighters '98, The - The Slugfest"], neo), self.NAMES[1])
        # Bei anderen Systemen steht "_" fuer "&" oder "/": dort darf "Mario" nicht zu "Mario & Wario" werden.
        self.assertIsNone(covers.match(["Mario"], covers.Index(self.NAMES)))


class MainTitleCoverTest(unittest.TestCase):
    def test_main_title_finds_subtitled_cover_only_when_unambiguous(self):
        index = covers.Index(["Zool - Ninja of the Nth Dimension (Europe)", "Fire _ Ice - The Daring Adventures (Europe)",
                              "Zelda - A Link to the Past (USA)", "Zelda - Link's Awakening (USA)"])
        self.assertEqual(covers.match(["Zool"], index), "Zool - Ninja of the Nth Dimension (Europe)")
        self.assertEqual(covers.match(["Fire & Ice"], index), "Fire _ Ice - The Daring Adventures (Europe)")
        self.assertIsNone(covers.match(["Zelda"], index))

    def test_abbreviated_title_and_extra_discs(self):
        index = covers.Index(["CTR - Crash Team Racing (Europe)", "Snatcher - CD-ROMantic (Japan)",
                              "Snatcher - CD-ROMantic - Pilot Disk (Japan)"])
        self.assertEqual(covers.match(["Crash Team Racing"], index), "CTR - Crash Team Racing (Europe)")
        self.assertEqual(covers.match(["Snatcher"], index), "Snatcher - CD-ROMantic (Japan)")


class StartTest(Base):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.mister.post = lambda url, payload, **_: self.sent.append((url, payload))

    def test_start_favorite_sends_its_own_mgl(self):
        self.mister.mkdir("RPG")
        self.mister.create(ZELDA_DE, folder="_RPG", name="Zelda")
        self.mister.start_favorite("_RPG/Zelda.mgl")
        self.assertEqual(self.sent, [(self.mister.remote + "/launch", {"path": "/media/fat/_@Favorites/_RPG/Zelda.mgl"})])

    def test_start_game_uses_the_same_mgl_as_create(self):
        self.mister.start_game(ZELDA_DE)
        self.assertEqual(self.sent[0][1], {"path": "/media/fat/.mister-favoriten/start.mgl"})
        self.mister.create(ZELDA_DE, name="Z")
        self.assertEqual((self.card / ".mister-favoriten/start.mgl").read_text(encoding="utf-8"), self.read("Z.mgl"))
        self.assertFalse(list((self.card / "_@Favorites").glob("*start*")))

    def test_start_zip_needs_a_choice(self):
        with self.assertRaises(NeedsEntry):
            self.mister.start_game("cifs/snes/Sammlung.zip")
        self.assertEqual(self.sent, [])
        self.mister.start_game("cifs/snes/Sammlung.zip", entry="B (Europe).sfc")
        self.assertEqual(len(self.sent), 1)

    def test_start_refuses_anything_else(self):
        for bad in ("cores", "../cifs", "_@Favorites", "gibtsnicht.mgl", "cores/SNES_20260603.rbf"):
            with self.assertRaises(FavError, msg=bad):
                self.mister.start_favorite(bad)
        with self.assertRaises(FavError):
            self.mister.start_game("cifs/snes/../../x.sfc", "snes")
        self.assertEqual(self.sent, [])

    def test_remote_address_follows_the_card(self):
        self.assertTrue(Mister(r"\\geraet\sdcard", self.mister.data).remote.startswith("http://geraet:8182/"))
        self.assertTrue(Mister(self.card, self.mister.data).remote.startswith("http://mister:8182/"))

    def test_unreachable_remote_is_a_clear_error(self):
        self.mister.post = mister_fav.remote_post
        self.mister.remote = "http://127.0.0.1:9/api"  # dort lauscht niemand
        with self.assertRaisesRegex(FavError, "MiSTer Remote antwortet nicht"):
            self.mister.start_favorite("Kaputt.mgl")

    def test_over_http(self):
        app = server.App(self.mister, covers.Covers(self.mister.data, self.mister.systems, fake_github))
        httpd = server.Server(("127.0.0.1", 0), server.BaseHTTPRequestHandler)
        port = httpd.server_address[1]
        httpd.RequestHandlerClass = server.make_handler(app, port)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def call(body, headers={"X-Mister-Fav": "1"}):
            request = urllib.request.Request(f"http://127.0.0.1:{port}/api/start", data=json.dumps(body).encode(), headers=headers)
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status, json.loads(response.read())
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read())

        self.assertEqual(call({"item": "Kaputt.mgl"}), (200, {"ok": True}))
        self.assertEqual(sorted(call({"rel": "cifs/snes/Sammlung.zip", "system": "snes"})[1]["entries"]),
                         ["A (USA).sfc", "B (Europe).sfc"])
        self.assertEqual(call({"item": "Kaputt.mgl"}, headers={})[0], 403)
        self.assertEqual(call({"item": "cores"})[0], 400)
        self.assertEqual(len(self.sent), 1)


class GenreAndBestOfTest(Base):
    def setUp(self):
        super().setUp()
        folder = self.mister.data / "genres"
        folder.mkdir(parents=True)
        (folder / "Nintendo - Super Nintendo Entertainment System.dat").write_text(DAT, encoding="utf-8")

    def put(self, rel):
        path = self.card.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def test_categories(self):
        for original, wanted in [("Shoot'em Up", "Shooter"), ("Beat'em Up", "Beat 'em up"), ("Platform", "Jump 'n' Run"),
                                 ("Role-playing (RPG)", "Rollenspiel"), ("Compilation", "Sonstiges")]:
            self.assertEqual(genres.category(original), wanted, original)

    def test_browse_genre_shows_each_game_once(self):
        self.put("cifs/snes/Liste/002 Super Metroid (Europe).sfc")
        self.put("cifs/snes/Liste/Super Metroid (USA) (Hack).sfc")
        self.mister.scan()
        found = self.mister.search("", "snes", genre="Action")
        self.assertEqual([h["name"] for h in found["hits"]], ["Super Metroid (Europe) (En,Fr,De)"])
        # Mit Suchwort bleiben alle Fassungen sichtbar
        self.assertEqual(self.mister.search("metroid", "snes", genre="Action")["total"], 3)
        self.assertEqual(self.mister.search("zelda", genre="Rollenspiel")["total"], 2)
        self.assertEqual(self.mister.search("zelda", genre="Sport")["total"], 0)

    def test_genre_from_best_of_without_genre_file(self):
        found = self.mister.search("", "neogeo", genre="Kampfspiel")
        self.assertEqual([h["name"] for h in found["hits"]], ["The King of Fighters '98"])

    def test_best_of_picks_the_best_version(self):
        self.put("cifs/snes/4 Hacks/Super Metroid (Germany).sfc")
        self.mister.scan()
        entries = {e["title"]: e for e in self.mister.best_of("snes")["games"]}
        self.assertEqual(len(entries), 20)
        self.assertEqual(entries["The Legend of Zelda - A Link to the Past"]["hit"]["rel"], ZELDA_DE)
        self.assertIn("1G1R", entries["Super Metroid"]["hit"]["rel"])  # nicht die aus dem Hack-Ordner
        self.assertIsNone(entries["Chrono Trigger"]["hit"])
        neo = self.mister.best_of("neogeo")["games"]
        self.assertEqual([e["hit"]["file"] for e in neo if e["hit"]], ["kof98"])
        self.assertEqual(self.mister.best_of("gibtsnicht")["games"], [])

    def test_best_of_entry_becomes_favorite(self):
        hit = next(e["hit"] for e in self.mister.best_of("snes")["games"] if e["title"] == "Super Metroid")
        with self.assertRaises(FavError):
            self.mister.create("cifs/snes/gibtsnicht.sfc", name=hit["name"])
        self.assertEqual(self.mister.create(hit["rel"], name=hit["name"])["item"], "Super Metroid.mgl")

    def test_plus_distinguishes_titles(self):
        self.put("cifs/c64/International Karate (Side 1).prg")
        self.mister.scan()
        entries = {e["title"]: e["hit"] for e in self.mister.best_of("c64")["games"]}
        self.assertIsNone(entries["International Karate +"])

    def test_lists_are_complete(self):
        for system, listing in bestof.LISTS.items():
            self.assertIn(system, self.mister.systems)
            self.assertEqual(len(listing["games"]), 20, system)
            for entry in listing["games"]:
                self.assertIn(entry[1], genres.GENRES, entry)


class BrowseTest(Base):
    def put(self, rel):
        path = self.card.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def setUp(self):
        super().setUp()
        folder = self.mister.data / "genres"
        folder.mkdir(parents=True)
        (folder / "Nintendo - Super Nintendo Entertainment System.dat").write_text(DAT, encoding="utf-8")
        self.put("cifs/snes/Liste/002 Super Metroid (Europe).sfc")
        self.put("cifs/snes/Liste/Super Metroid (USA) (Hack).sfc")
        self.mister.scan()

    def names(self, **options):
        return [h["name"] for h in self.mister.browse("snes", **options)["hits"]]

    def test_each_game_once_sorted_by_name(self):
        names = self.names()
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertEqual(len([n for n in names if "Metroid" in n]), 1)
        self.assertEqual(len([n for n in self.names(everything=True) if "Metroid" in n]), 3)

    def test_counts_match_the_list(self):
        counts = self.mister.game_counts()
        for system in self.mister.systems:
            self.assertEqual(counts.get(system, 0), self.mister.browse(system)["total"], system)

    def test_genre_and_query(self):
        data = self.mister.browse("snes")
        self.assertEqual(sum(count for _, count in data["genres"]), data["total"])
        self.assertIn("Ohne Genre", dict(data["genres"]))
        self.assertEqual(self.names(genre="Action"), ["Super Metroid (Europe) (En,Fr,De)"])
        self.assertTrue(all(h["genre"] is None for h in self.mister.browse("snes", genre="Ohne Genre")["hits"]))
        self.assertEqual(self.mister.browse("snes", query="zelda")["total"], 1)
        self.assertEqual(self.mister.browse("snes", genre="Sport")["total"], 0)

    def test_pages(self):
        names = self.names()
        self.assertEqual(self.names(offset=1, limit=2), names[1:3])
        self.assertEqual(self.mister.browse("snes", limit=2)["total"], len(names))

    def test_new_scan_shows_new_games(self):
        before = self.mister.browse("snes")["total"]
        self.put("cifs/snes/Neu (Europe).sfc")
        self.mister.scan()
        self.assertEqual(self.mister.browse("snes")["total"], before + 1)

    def test_hits_can_be_started_and_unknown_systems_are_refused(self):
        sent = []
        self.mister.post = lambda url, payload, **_: sent.append(payload)
        hit = next(h for h in self.mister.browse("neogeo")["hits"])
        self.assertEqual(hit["name"], "The King of Fighters '98")
        self.mister.start_game(hit["rel"], hit["system"])
        self.assertEqual(len(sent), 1)
        with self.assertRaises(FavError):
            self.mister.browse("gibtsnicht")


class LaunchBoxTest(Base):
    def database(self):
        path = Path(self.temp.name) / "LaunchBox.Metadata.db"
        db = sqlite3.connect(path)
        db.execute("create table Games (DatabaseID integer primary key, Name text, Platform text, Genres text)")
        db.execute("create table GameAlternateTitles (AlternateName text, DatabaseID integer)")
        db.executemany("insert into Games values (?, ?, ?, ?)", [
            (1, "The King of Fighters '98", "SNK Neo Geo AES", "Fighting"),
            (2, "Geheimes Spiel", "Super Nintendo Entertainment System", "Racing"),
            (3, "Tom & Jerry", "Super Nintendo Entertainment System", "Platform"),
            (4, "Anderswo", "Sony Playstation 2", "Puzzle")])
        db.execute("insert into GameAlternateTitles values ('Himitsu no Game', 2)")
        db.commit()
        db.close()
        return path

    def test_genres_and_other_titles(self):
        self.assertEqual(launchbox.save(self.database(), self.mister.data), {"snes": 2, "neogeo": 1})
        self.assertEqual(self.mister.genres.of("snes", "Himitsu no Game (Japan)"), "Rennspiel")
        self.assertEqual(self.mister.genres.of("snes", "Geheimes Spiel PAL-to-NTSC Patched (Europe)"), "Rennspiel")
        self.assertEqual(self.mister.genres.of("neogeo", "The King of Fighters '98"), "Kampfspiel")
        self.assertIsNone(self.mister.genres.of("snes", "Anderswo"))

    def test_database_stays_untouched(self):
        path = self.database()
        before = path.read_bytes()
        launchbox.save(path, self.mister.data)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(sqlite3.Error):
            launchbox.save(Path(self.temp.name) / "gibtsnicht.db", self.mister.data)


class MoreCoverTest(Base):
    def covers_with(self, lists):
        found = covers.Covers(self.mister.data, self.mister.systems, fake_github)
        found._index = lambda repo: [("Named_Boxarts", covers.Index(lists.get(repo, [])))]
        return found

    def test_patched_names(self):
        for name, wanted in [("Mystic_Ark_English_Translated", "Mystic Ark"),
                             ("Putty Squad PAL-to-NTSC Patched (Europe) v2", "Putty Squad (Europe) v2"),
                             ("Terranigma", "Terranigma")]:
            self.assertEqual(covers.plain_name(name), wanted)

    def test_second_collection_and_other_title(self):
        found = self.covers_with({"Nintendo_-_Family_Computer_Disk_System": ["Nazo no Spiel (Japan)"],
                                  "Nintendo_-_Super_Nintendo_Entertainment_System": ["Himitsu no Game (Japan)"]})
        self.assertEqual(found.identify("nes", ["Nazo no Spiel (Japan)"])[0], "nes/Nazo no Spiel (Japan).png")
        self.assertIsNone(found.identify("snes", ["Geheimes Spiel"]))
        (self.mister.data / launchbox.FILE).write_text(json.dumps({"snes": [["", "Geheimes Spiel", "Himitsu no Game"]]}))
        self.assertEqual(found.identify("snes", ["Geheimes Spiel"])[0], "snes/Himitsu no Game (Japan).png")


class SettingsTest(Base):
    def fresh(self, name="neu"):
        return Mister(data=Path(self.temp.name) / name)

    def test_address_forms(self):
        for given, wanted in (("mister", r"\\mister\sdcard"), (" 192.168.1.20 ", r"\\192.168.1.20\sdcard"),
                              ("//mister/sdcard/", r"\\mister\sdcard"), ("\\\\mister", r"\\mister\sdcard"),
                              ("http://mister:8182/", r"\\mister\sdcard"), ("E:", "E:\\")):
            self.assertEqual(mister_fav.normalize_address(given), wanted, given)
        self.assertRaises(FavError, mister_fav.normalize_address, "  ")

    def test_region_changes_the_preferred_version(self):
        names = ["Spiel (USA).sfc", "Spiel (Europe).sfc", "Spiel (Japan).sfc", "Spiel (G).sfc"]
        best = {region: max(names, key=lambda n: mister_fav.score(n, region=region)) for region in mister_fav.REGIONS}
        self.assertEqual(best, {"germany": "Spiel (G).sfc", "europe": "Spiel (Europe).sfc",
                                "usa": "Spiel (USA).sfc", "japan": "Spiel (Japan).sfc"})
        self.assertEqual(mister_fav.score("Spiel (USA, Europe).sfc", region="usa"), 50)

    @unittest.skipIf("MISTER_ROOT" in os.environ, "Adresse ist vorgegeben")
    def test_first_start_saves_only_a_reachable_card(self):
        mister = self.fresh()
        self.assertTrue(mister.setup_needed())
        self.assertRaises(FavError, mister.apply_settings, str(Path(self.temp.name) / "gibtsnicht"), "usa")
        self.assertFalse((mister.data / "settings.json").exists())
        shutil.rmtree(self.card / "_@Favorites")
        self.assertTrue(mister.apply_settings(str(self.card), "usa"))
        again = self.fresh()
        self.assertEqual((again.root, again.region, again.setup_needed()), (self.card, "usa", False))
        again.require_online()  # auf einer frischen Karte entsteht der Favoritenordner
        self.assertTrue((self.card / "_@Favorites").is_dir())

    def test_given_root_stays(self):
        self.assertFalse(self.mister.setup_needed())
        self.assertFalse(self.mister.apply_settings("anderswo", "japan"))
        self.assertEqual((self.mister.root, self.mister.region), (self.card, "japan"))

    def test_cover_job(self):
        app = server.App(self.mister, covers.Covers(self.mister.data, self.mister.systems, fake_github))

        def finished(action):
            app.cover_job(action)
            for _ in range(200):
                if app.cover_state["phase"] not in ("checking", "loading"):
                    break
                time.sleep(0.05)
            return app.cover_state

        planned = finished("plan")
        self.assertEqual(planned["phase"], "ready")
        self.assertGreater(planned["total"], 0)
        done = finished("load")
        self.assertEqual((done["phase"], done["done"], done["failed"]), ("done", planned["total"], 0))
        self.assertEqual(finished("plan")["total"], 0)
        self.assertEqual(app.cover_job("cancel"), {"phase": "idle"})

    def test_cancelled_load_fetches_nothing(self):
        found = covers.Covers(self.mister.data, self.mister.systems, fake_github)
        missing, _ = found.missing(self.mister.load_index()["games"], lambda text: None)
        stop = threading.Event()
        stop.set()
        self.assertEqual(found.load(missing, lambda text: None, stop=stop), {"loaded": 0, "failed": 0})


class LanguageTest(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(lang.set_language, "de")

    def test_messages_in_both_languages(self):
        lang.set_language("en")
        self.assertRaisesRegex(FavError, "ROM not found", self.mister.build_mgl, "snes", "games/SNES/weg.sfc")
        self.assertIn("by ", self.mister.best_of("snes")["source"])
        lang.set_language("de")
        self.assertRaisesRegex(FavError, "ROM nicht gefunden", self.mister.build_mgl, "snes", "games/SNES/weg.sfc")

    def test_server_follows_browser_and_setting(self):
        app = server.App(self.mister, covers.Covers(self.mister.data, self.mister.systems, fake_github))
        httpd = server.Server(("127.0.0.1", 0), server.make_handler(app, 0))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def get(path, spoken):
            request = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}{path}",
                                             headers={"Accept-Language": spoken} if spoken else {})
            try:
                with urllib.request.urlopen(request) as response:
                    return response.read().decode()
            except urllib.error.HTTPError as error:
                return error.read().decode()

        self.assertIn('<html lang="en">', get("/", "en-US,en;q=0.9"))
        self.assertIn('<html lang="de">', get("/", "de-DE"))
        self.assertIn('<html lang="de">', get("/", None))
        self.assertIn("Not found", get("/gibtsnicht", "fr"))
        self.mister.apply_settings(language="de")
        self.assertIn('<html lang="de">', get("/", "en-US"))
        self.mister.apply_settings(language="auto")
        self.assertIsNone(self.mister.language)
        self.assertRaises(FavError, self.mister.apply_settings, language="xx")

    def test_two_systems_share_a_folder(self):
        folder = self.card / "games" / "SMS"
        folder.mkdir(parents=True)
        for name in ("Alex Kidd (Europe).sms", "Sonic (Europe).gg", "Beide.zip"):
            (folder / name).write_bytes(b"x")
        self.mister.scan()
        found = sorted((g["system"], g["rel"].rpartition("/")[2]) for g in self.mister.load_index()["games"]
                       if g["rel"].startswith("games/SMS/"))
        self.assertEqual(found, [("gamegear", "Sonic (Europe).gg"), ("sms", "Alex Kidd (Europe).sms"), ("sms", "Beide.zip")])
        content = self.mister.build_mgl("gamegear", "games/SMS/Sonic (Europe).gg")
        self.assertIn("<setname>GameGear</setname>", content)


class ServerTest(Base):
    def setUp(self):
        super().setUp()
        app = server.App(self.mister, covers.Covers(self.mister.data, self.mister.systems, fake_github))
        self.httpd = server.Server(("127.0.0.1", 0), server.BaseHTTPRequestHandler)
        port = self.httpd.server_address[1]
        self.httpd.RequestHandlerClass = server.make_handler(app, port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{port}"

    def call(self, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data,
                                         headers={"X-Mister-Fav": "1"} if headers is None else headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_roundtrip(self):
        status, page = self.call("/")
        self.assertEqual(status, 200)
        self.assertTrue(re.search(b"MiSTer-Favoriten", page))
        status, data = self.call("/api/create", {"items": [{"rel": ZELDA_DE, "name": "Z"}]})
        self.assertTrue(json.loads(data)["results"][0]["ok"])
        self.assertIn(b'"Z.mgl"', self.call("/api/favorites")[1])
        self.assertEqual(self.call("/api/delete", {"items": ["Z.mgl"]})[0], 200)

    def test_cover_and_rename(self):
        self.assertEqual(self.call("/api/cover?system=snes&rom=Tom%20%26%20Jerry%20%28Europe%29"), (200, IMAGE))
        self.assertEqual(self.call("/api/cover?system=snes&rom=Unbekannt")[0], 404)
        self.assertEqual(self.call("/api/rename", {"changes": [{"item": "Kaputt.mgl", "name": "Heil"}]})[0], 200)
        self.assertTrue((self.card / "_@Favorites/Heil.mgl").exists())

    def test_page_with_style_and_font(self):
        page = self.call("/")[1]
        self.assertIn(b'href="/style.css"', page)
        self.assertIn(b"/mister.ttf", self.call("/style.css")[1])
        self.assertEqual(self.call("/mister.ttf")[1][:4], b"\x00\x01\x00\x00")

    def test_best_of_and_genre_search(self):
        status, data = self.call("/api/bestof?system=snes")
        self.assertEqual((status, len(json.loads(data)["games"])), (200, 20))
        self.assertIn(b"Kampfspiel", self.call("/api/state")[1])
        status, data = self.call("/api/search?q=&system=neogeo&genre=Kampfspiel&limit=5")
        self.assertEqual(json.loads(data)["total"], 1)

    def test_browse(self):
        status, data = self.call("/api/browse?system=snes&limit=2")
        data = json.loads(data)
        self.assertEqual((status, len(data["hits"])), (200, 2))
        self.assertGreater(data["total"], 2)
        self.assertEqual(self.call("/api/browse?system=gibtsnicht")[0], 400)

    def test_system_pictures(self):
        state = json.loads(self.call("/api/state")[1])
        for system in state["systems"]:  # jedes mitgelieferte System hat ein Foto
            self.assertRegex(system["picture"] or "", rf"^/systembilder/{system['id']}\?\d+$")
            self.assertEqual(self.call(system["picture"])[0], 200, system["id"])
        self.assertEqual(self.call("/systembilder/nes")[1][:4], b"\x89PNG")
        self.assertEqual(self.call("/systembilder/snes")[1][:2], b"\xff\xd8")
        for bad in ("/systembilder/gibtsnicht", "/systembilder/../server.py", "/systembilder/snes.png"):
            self.assertEqual(self.call(bad)[0], 404, bad)

    def test_phone_app_files(self):
        self.assertEqual(self.call("/healthz")[0], 200)
        status, manifest = self.call("/manifest.json")
        self.assertEqual((status, json.loads(manifest)["display"]), (200, "standalone"))
        for icon in ("/icon-192.png", "/icon-512.png"):
            self.assertEqual(self.call(icon)[1][:4], b"\x89PNG")
        self.assertIn(b"viewport-fit=cover", self.call("/")[1])

    def test_cover_zip(self):
        items = [{"system": "snes", "roms": ["Tom & Jerry (Europe)"], "name": "Tom / Jerry"},
                 {"system": "snes", "roms": ["Tom & Jerry (Europe)"], "name": "Tom / Jerry"},
                 {"system": "snes", "roms": ["Unbekannt"], "name": "Ohne Bild"}]
        status, data = self.call("/api/covers-zip", {"items": items})
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:  # doppelte Namen werden nummeriert, Sonderzeichen ersetzt
            self.assertEqual(sorted(archive.namelist()), ["Tom _ Jerry (2).png", "Tom _ Jerry.png"])
            self.assertEqual(archive.read("Tom _ Jerry.png"), IMAGE)
        self.assertEqual(self.call("/api/covers-zip", {"items": items[2:]})[0], 404)
        self.assertEqual(self.call("/api/covers-zip", {"items": items * 200})[0], 400)
        self.assertEqual(self.call("/api/covers-zip", {"items": items}, headers={})[0], 403)

    def test_cover_index_lists_one_image_per_cover(self):
        status, data = self.call("/api/cover-index?system=snes")
        index = json.loads(data)
        self.assertEqual(status, 200)
        stems = {stem: image for stem, image in index["entries"]}
        self.assertIn("Tom & Jerry (Europe)", stems)
        self.assertLessEqual(index["images"], len(index["entries"]))
        self.assertEqual(index["images"], len(set(stems.values())))
        self.assertEqual(json.loads(self.call("/api/cover-index?system=gibtsnicht")[1])["entries"], [])

    def test_nas_names_are_opt_in(self):
        app = server.App(self.mister, covers.Covers(self.mister.data, self.mister.systems, fake_github))
        nas = server.Server(("127.0.0.1", 0), server.make_handler(app, 5055, ["my-nas", "192.168.1.10"]))
        threading.Thread(target=nas.serve_forever, daemon=True).start()
        self.addCleanup(nas.server_close)
        self.addCleanup(nas.shutdown)

        def status(host, base):
            request = urllib.request.Request(f"http://127.0.0.1:{base.server_address[1]}/healthz", headers={"Host": host})
            try:
                return urllib.request.urlopen(request).status
            except urllib.error.HTTPError as error:
                return error.code

        self.assertEqual([status(h, nas) for h in ("my-nas:5055", "My-NAS", "192.168.1.10:8088", "evil.example:5055")],
                         [200, 200, 200, 403])
        self.assertEqual(self.call("/healthz", headers={"Host": "my-nas:5055"})[0], 403)  # ohne Freigabe bleibt es zu

    def test_settings_over_http(self):
        status, data = self.call("/api/settings")
        self.assertEqual((status, json.loads(data)["region"]), (200, "germany"))
        self.assertFalse(json.loads(self.call("/api/state")[1])["setup"])
        self.assertTrue(json.loads(self.call("/api/settings/test", {"mister": "egal"})[1])["ok"])
        self.assertEqual(self.call("/api/settings", {"region": "mars"})[0], 400)
        status, data = self.call("/api/settings", {"region": "usa"})
        self.assertEqual((status, json.loads(data)["rescan"], self.mister.region), (200, False, "usa"))
        self.assertEqual(json.loads(self.call("/api/covers")[1]), {"phase": "idle"})
        self.assertEqual(self.call("/api/covers", {"action": "plan"}, headers={})[0], 403)

    def test_foreign_requests_are_rejected(self):
        self.assertEqual(self.call("/api/delete", {"items": ["Kaputt.mgl"]}, headers={})[0], 403)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertTrue((self.card / "_@Favorites/Kaputt.mgl").exists())


class StartedFromCommandLineTest(Base):
    """Wie im echten Betrieb: 'mister_fav.py ui' als eigener Prozess."""

    def test_existing_favorite_is_reported_not_crashed(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).with_name("mister_fav.py")), "--root", str(self.card),
             "--data", str(self.mister.data), "ui", "--no-browser", "--port", str(port)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        process.stdout.readline()  # Startmeldung: der Port ist jetzt offen
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/create", headers={"X-Mister-Fav": "1"},
            data=json.dumps({"items": [{"rel": ZELDA_DE, "name": "Kaputt"}]}).encode())
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertTrue(json.loads(response.read())["results"][0]["exists"])


class ExplainTest(unittest.TestCase):
    """Meldungen ohne Fachchinesisch."""

    def setUp(self):
        lang.set_language("de")

    def test_network_error_on_the_card(self):
        error = OSError(errno.EHOSTUNREACH, "Host is down", "/mister/_@Favorites")
        text = mister_fav.explain(error, "/mister")
        self.assertIn("MiSTer ist nicht erreichbar", text)
        self.assertNotIn("Errno", text)

    def test_missing_file_names_only_the_file(self):
        error = OSError(errno.ENOENT, "No such file", "/mister/_@Favorites/Weg.mgl")
        self.assertTrue(mister_fav.explain(error, "/mister").startswith("„Weg.mgl“ gibt es nicht mehr."))

    def test_card_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            mister = Mister(Path(folder) / "weg", Path(folder) / "data")
            self.assertRaisesRegex(FavError, "MiSTer ist nicht erreichbar", mister.require_online)


class BiosTest(unittest.TestCase):
    def test_bios_files_are_no_games(self):
        for rel in ("games/NES/fds/[BIOS] Twin Famicom (Japan).zip",
                    "games/SNES/Set/Game Genie BIOS.zip",
                    "games/SNES/Set/Tri-Star Super 8 BIOS (NES-SNES Adapter).zip",
                    "games/MegaDrive/Set/BIOS/Mega-CD 1 EU (Region Free) l_oliveira.bin",
                    "games/MegaDrive/Sega CD - All Official BIOS/CDX.md"):
            self.assertTrue(mister_fav.is_bios(rel), rel)

    def test_games_stay(self):
        for rel in ("games/SNES/Set/Poi Poi Ninja World + ST BIOS (ST) [h1].sfc",
                    "games/SNES/Biosphere (Europe).sfc",
                    "games/SNES/Super Metroid (Europe).sfc"):
            self.assertFalse(mister_fav.is_bios(rel), rel)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        build_card(Path(sys.argv[1]))
        print("Nachbildung angelegt:", sys.argv[1])
    else:
        unittest.main()
