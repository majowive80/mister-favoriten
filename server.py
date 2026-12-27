"""Kleiner Webserver für die Oberfläche. Lauscht standardmäßig nur auf diesem PC;
auf dem NAS wird er mit MISTER_BIND=0.0.0.0 und MISTER_HOSTS=<Namen des NAS> freigegeben."""
import io
import json
import os
import re
import threading
import traceback
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import bestof
from covers import PNG, Covers
from genres import GENRES
from lang import language, of_browser, of_system, set_language, tr
from mister_fav import REGIONS, REGIONS_EN, Exists, FavError, NeedsEntry, check_mister, explain, normalize_address

HERE = Path(__file__).resolve().parent


class App:
    def __init__(self, mister, covers=None):
        self.mister = mister
        self.covers = covers or Covers(mister.data, mister.systems, region=mister.region)
        self.write_lock = threading.Lock()
        self.scan_state = {"running": False, "progress": "", "warnings": []}
        # Vorabladen aller Cover: idle -> checking -> ready (Rueckfrage) -> loading -> done/cancelled/error
        self.cover_lock = threading.Lock()
        self.cover_stop = threading.Event()
        self.cover_state = {"phase": "idle"}
        self.missing_covers = []

    def start_scan(self):
        if self.scan_state["running"]:
            return
        self.scan_state = {"running": True, "progress": "Start", "warnings": []}
        spoken = language()  # der Thread erbt die Sprache des Aufrufs nicht von selbst

        def work():
            set_language(spoken)
            try:
                _, warnings = self.mister.scan(lambda text: self.scan_state.update(progress=text))
            except Exception as error:  # im Hintergrund-Thread sonst unsichtbar
                warnings = [explain(error, self.mister.root)]
            self.scan_state = {"running": False, "progress": "", "warnings": warnings}

        threading.Thread(target=work, daemon=True).start()

    def settings(self, local):
        return {"mister": str(self.mister.root), "region": self.mister.region,
                "language": self.mister.language or "auto",
                "regions": [[key, tr(label, REGIONS_EN[key])] for key, label in REGIONS.items()],
                # Adresse aendern nur am Rechner selbst und wenn sie nicht vorgegeben ist
                "fixed": self.mister.fixed_root or not local}

    def test_mister(self, body, local):
        address = body.get("mister") if local and not self.mister.fixed_root else None
        root = Path(normalize_address(address)) if address is not None else self.mister.root
        return {"mister": str(root), **check_mister(root)}

    def save_settings(self, body, local):
        if self.scan_state["running"]:
            raise FavError(tr("Gerade wird eingelesen, bitte kurz warten.", "Reading ROMs right now, please wait."))
        rescan = self.mister.apply_settings(body.get("mister") if local else None, body.get("region"),
                                            body.get("language"))
        self.covers.set_region(self.mister.region)
        if rescan:
            self.cancel_covers()
            self.start_scan()
        return {"rescan": rescan}

    def cancel_covers(self):
        with self.cover_lock:
            self.cover_stop.set()
            running = self.cover_state["phase"] in ("checking", "loading")
            self.cover_state = {**self.cover_state, "phase": "cancelled"} if running else {"phase": "idle"}

    def cover_job(self, action):
        """action: plan (was fehlt?), load (laden), cancel. Antwort ist immer der Stand."""
        if action == "cancel":
            self.cancel_covers()
            return self.cover_state
        with self.cover_lock:
            phase = self.cover_state["phase"]
            if action == "plan" and phase not in ("checking", "loading"):
                work, state = self._plan_covers, {"phase": "checking"}
            elif action == "load" and phase == "ready":
                work, state = self._load_covers, {**self.cover_state, "phase": "loading", "done": 0, "failed": 0}
            else:
                return self.cover_state
            stop = self.cover_stop = threading.Event()
            self.cover_state = state
        spoken = language()

        def run():
            set_language(spoken)
            try:
                work(stop)
            except Exception as error:  # im Hintergrund-Thread sonst unsichtbar
                traceback.print_exc()
                self._cover_update(stop, phase="error", note=explain(error, self.mister.root))

        threading.Thread(target=run, daemon=True).start()
        return state

    def _cover_update(self, stop, **values):
        with self.cover_lock:
            if not stop.is_set():  # ein abgebrochener Lauf meldet nichts mehr
                self.cover_state = {**self.cover_state, **values}

    def _plan_covers(self, stop):
        notes = []
        missing, wanted = self.covers.missing(self.mister.load_index()["games"], notes.append, stop)
        have = [p.stat().st_size for p in self.covers.folder.glob("*/**/*.png")]
        average = sum(have) / len(have) if have else 330_000  # Schaetzwert, solange noch keine Bilder da sind
        if not stop.is_set():
            self.missing_covers = missing
        self._cover_update(stop, phase="ready", total=len(missing), wanted=wanted,
                           bytes=int(len(missing) * average), note="\n".join(notes))

    def _load_covers(self, stop):
        self.covers.load(self.missing_covers, lambda text: None,
                         lambda done, failed: self._cover_update(stop, done=done, failed=failed),
                         stop, pause=stop.wait)
        self._cover_update(stop, phase="done")

    def state(self):
        index = self.mister.load_index()
        counts = {}
        for game in index["games"]:
            counts[game["system"]] = counts.get(game["system"], 0) + 1
        games = self.mister.game_counts()
        return {"scanned": index["scanned"], "scan": self.scan_state, "genres": GENRES,
                "setup": self.mister.setup_needed(),
                "systems": [{"id": key, "label": spec["label"], "count": counts.get(key, 0),
                             "games": games.get(key, 0),
                             "picture": picture_url(key),
                             "tested": bool(spec.get("tested")), "bestof": key in bestof.LISTS,
                             # weitgehend vollstaendig nur mit Genre-Datei oder LaunchBox-Liste
                             "genres": self.mister.genres.available(key)}
                            for key, spec in self.mister.systems.items()]}

    def cover_index(self, system):
        """Welches Cover gehört zu welchem Spiel eines Systems? Damit lädt das Handy die Sammlung.
        entries: [[Dateiname ohne Endung, Kennung des Bildes]], bytes/files: Grösse der schon vorhandenen Bilder."""
        entries, sizes = [], {}
        for game in self.mister.load_index()["games"]:
            if game["system"] != system:
                continue
            stem = game["rel"].rpartition("/")[2].rsplit(".", 1)[0]
            found = self.covers.identify(system, [stem])
            if not found:
                continue
            entries.append([stem, found[0]])
            if found[0] not in sizes:
                try:
                    sizes[found[0]] = found[1].stat().st_size
                except OSError:
                    sizes[found[0]] = None  # noch nicht auf dem Server, wird beim ersten Abruf geladen
        have = [s for s in sizes.values() if s]
        return {"entries": entries, "images": len(sizes), "files": len(have), "bytes": sum(have)}

    def start(self, body):
        """Entweder {item: Favorit} oder {rel: ROM, system, entry}."""
        try:
            if "item" in body:
                self.mister.start_favorite(body["item"])
            else:
                self.mister.start_game(body["rel"], body.get("system"), body.get("entry"))
        except NeedsEntry as error:
            return {"ok": False, "error": str(error), "entries": error.entries}
        return {"ok": True}

    def create(self, body):
        results = []
        for item in body["items"]:
            try:
                made = self.mister.create(item["rel"], body.get("folder", ""), item.get("name"),
                                          item.get("system"), item.get("entry"), bool(item.get("overwrite")))
                results.append({"rel": item["rel"], "ok": True, **made})
            except NeedsEntry as error:
                results.append({"rel": item["rel"], "ok": False, "error": str(error), "entries": error.entries})
            except Exists as error:
                results.append({"rel": item["rel"], "ok": False, "error": str(error), "exists": True})
            except (FavError, OSError) as error:
                results.append({"rel": item["rel"], "ok": False, "error": explain(error, self.mister.root)})
        return {"results": results}


MAX_ZIP_COVERS = 400
# Dateien, die die Oberfläche als Handy-App braucht: (Pfad, Datei, Typ)
STATIC = {
    "/": ("ui.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/manifest.json": ("manifest.json", "application/manifest+json"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}


PICTURES = HERE / "systembilder"  # Konsolenfotos, Quellen in systembilder/QUELLEN.md


def system_picture(system):
    for suffix, kind in ((".png", "image/png"), (".jpg", "image/jpeg")):
        path = PICTURES / (system + suffix)
        if path.is_file():
            return path, kind
    return None


def picture_url(system):
    """Adresse mit Stand des Bilds, damit der Browser ein ausgetauschtes Foto nicht aus dem Zwischenspeicher nimmt."""
    picture = system_picture(system)
    return f"/systembilder/{system}?{int(picture[0].stat().st_mtime)}" if picture else None


def zip_covers(app, items):
    """ZIP mit den Covern zu [{system, roms, name}]; Titel ohne Bild fehlen einfach."""
    if len(items) > MAX_ZIP_COVERS:
        raise ValueError("zu viele Cover")
    buffer, used, added = io.BytesIO(), set(), 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:  # PNGs sind schon komprimiert
        for item in items:
            image = app.covers.path(str(item["system"]), [str(r) for r in item["roms"]][:3])
            if not image:
                continue
            data = image.read_bytes()
            stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(item.get("name") or image.stem)).strip(" .")[:120] or "Cover"
            suffix = ".png" if data.startswith(PNG) else ".jpg"
            name, number = stem + suffix, 2
            while name.lower() in used:
                name, number = f"{stem} ({number}){suffix}", number + 1
            used.add(name.lower())
            archive.writestr(name, data)
            added += 1
    return buffer.getvalue(), added


def make_handler(app, port, extra_hosts=()):
    # Nur bekannte Namen zulassen (DNS-Rebinding); der Port ist egal, weil Docker ihn umlegen kann.
    names = {"127.0.0.1", "localhost", *(h.strip().lower() for h in extra_hosts if h.strip())}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, payload, status=200, content_type="application/json; charset=utf-8", cache="no-store"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def run(self, action):
            set_language(app.mister.language or of_browser(self.headers.get("Accept-Language")))
            # Fremde Hostnamen abweisen (DNS-Rebinding).
            host = (self.headers.get("Host") or "").lower()
            if (host.rpartition(":")[0] or host) not in names:
                return self.reply({"error": tr("Unbekannter Host", "Unknown host")}, 403)
            try:
                action()
            except (FavError, OSError) as error:
                self.reply({"error": explain(error, app.mister.root)}, 400)
            except (KeyError, ValueError, TypeError):
                self.reply({"error": tr("Ungültige Anfrage. Bitte die Seite neu laden.", "Invalid request. Please reload the page.")}, 400)
            except Exception as error:  # sonst bricht die Verbindung ohne Antwort ab
                traceback.print_exc()
                self.reply({"error": tr("Interner Fehler: ", "Internal error: ") + str(error)}, 500)

        def local(self):
            return self.client_address[0] in ("127.0.0.1", "::1")

        def do_GET(self):
            self.run(self.get)

        def do_POST(self):
            self.run(self.post)

        def get(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                content = (HERE / name).read_bytes()
                if name == "ui.html" and language() == "en":  # die Seite uebersetzt sich danach selbst
                    content = content.replace(b'<html lang="de">', b'<html lang="en">', 1)
                # Icons und Manifest ändern sich kaum, Oberfläche und Stil sollen immer frisch sein.
                self.reply(content, content_type=kind,
                           cache="max-age=86400" if name.startswith(("icon", "manifest")) else "no-store")
            elif url.path == "/systembilder/QUELLEN.md":
                self.reply((PICTURES / "QUELLEN.md").read_bytes(), content_type="text/plain; charset=utf-8")
            elif url.path.startswith("/systembilder/"):
                # Nur bekannte Systemnamen, damit sich keine anderen Dateien abrufen lassen.
                name = url.path.removeprefix("/systembilder/")
                picture = system_picture(name) if name in app.mister.systems else None
                if picture:
                    self.reply(picture[0].read_bytes(), content_type=picture[1], cache="max-age=86400")
                else:
                    self.reply({"error": tr("Kein Bild", "No picture")}, 404)
            elif url.path == "/healthz":
                self.reply({"ok": True})
            elif url.path == "/mister.ttf":
                self.reply((HERE / "mister.ttf").read_bytes(), content_type="font/ttf", cache="max-age=86400")
            elif url.path == "/api/state":
                self.reply(app.state())
            elif url.path == "/api/settings":
                self.reply(app.settings(self.local()))
            elif url.path == "/api/covers":
                self.reply(app.cover_state)
            elif url.path == "/api/search":
                limit = min(max(int(query.get("limit", 100)), 1), 2000)
                self.reply(app.mister.search(query.get("q", ""), query.get("system") or None, limit,
                                             query.get("genre") or None))
            elif url.path == "/api/browse":
                offset = max(int(query.get("offset", 0)), 0)
                limit = min(max(int(query.get("limit", 200)), 1), 500)
                self.reply(app.mister.browse(query.get("system", ""), query.get("genre", ""), query.get("q", ""),
                                             query.get("all") == "1", offset, limit))
            elif url.path == "/api/bestof":
                self.reply(app.mister.best_of(query.get("system", "")))
            elif url.path == "/api/favorites":
                self.reply(app.mister.favorites())
            elif url.path == "/api/cover-index":
                self.reply(app.cover_index(query.get("system", "")))
            elif url.path == "/api/cover":
                names = parse_qs(url.query).get("rom", [])[:3]
                image = app.covers.path(query.get("system", ""), names)
                if image:
                    data = image.read_bytes()
                    kind = "image/png" if data.startswith(PNG) else "image/jpeg"
                    # Eine Woche im Browser behalten: auf dem Handy spart das Datenvolumen und Zeit.
                    self.reply(data, content_type=kind, cache="max-age=604800")
                else:
                    self.reply({"error": tr("Kein Cover", "No cover")}, 404)
            else:
                self.reply({"error": tr("Nicht gefunden", "Not found")}, 404)

        def post(self):
            # Eigener Header: fremde Webseiten können ihn nicht ohne Freigabe senden.
            if self.headers.get("X-Mister-Fav") != "1":
                return self.reply({"error": tr("Nicht erlaubt", "Not allowed")}, 403)
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            path = urlparse(self.path).path
            if path == "/api/scan":
                app.start_scan()
                return self.reply({})
            if path == "/api/covers-zip":  # schreibt nichts, darf also neben anderen Aktionen laufen
                data, added = zip_covers(app, body["items"])
                if not added:
                    return self.reply({"error": tr("Zu diesen Titeln gibt es keine Cover.",
                                                   "There are no covers for these titles.")}, 404)
                return self.reply(data, content_type="application/zip")
            if path == "/api/settings/test":  # liest nur, kann bei falscher Adresse aber dauern
                return self.reply(app.test_mister(body, self.local()))
            if path == "/api/covers":
                return self.reply(app.cover_job(body["action"]))
            with app.write_lock:
                if path == "/api/settings":
                    self.reply(app.save_settings(body, self.local()))
                elif path == "/api/create":
                    self.reply(app.create(body))
                elif path == "/api/start":
                    self.reply(app.start(body))
                elif path == "/api/mkdir":
                    self.reply({"folder": app.mister.mkdir(body["name"], body.get("parent", ""))})
                elif path == "/api/rename":
                    changes = [(c["item"], c["name"]) for c in body["changes"]]
                    self.reply({"renamed": app.mister.rename(changes)})
                elif path == "/api/delete":
                    self.reply(app.mister.delete(body["items"]))
                elif path == "/api/move":
                    self.reply({"moved": app.mister.move(body["items"], body.get("target", ""))})
                else:
                    self.reply({"error": tr("Nicht gefunden", "Not found")}, 404)

    return Handler


class Server(ThreadingHTTPServer):
    # Unter Windows duerfte sonst ein zweiter Server denselben Port belegen.
    allow_reuse_address = False


def serve(mister, port=5055, open_browser=True, bind=None, hosts=None):
    bind = bind or os.environ.get("MISTER_BIND") or "127.0.0.1"
    hosts = hosts if hosts is not None else os.environ.get("MISTER_HOSTS", "").split(",")
    url = f"http://127.0.0.1:{port}/"
    app = App(mister)
    set_language(mister.language or of_system())
    try:
        httpd = Server((bind, port), make_handler(app, port, hosts))
    except OSError:
        print(tr(f"Port {port} ist belegt, die Oberfläche läuft vermutlich schon: {url}",
                 f"Port {port} is in use, the interface is probably running already: {url}"))
        if open_browser:
            webbrowser.open(url)
        return
    if not mister.load_index()["scanned"] and not mister.setup_needed():
        app.start_scan()
    names = ", ".join(h for h in hosts if h.strip())
    print(tr(f"MiSTer-Favoriten: {url}   (Beenden mit Strg+C)", f"MiSTer Favorites: {url}   (stop with Ctrl+C)")
          + (tr(f"   erreichbar über {bind}, erlaubte Namen: {names}", f"   listening on {bind}, allowed names: {names}")
             if bind != "127.0.0.1" else ""), flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        app.cover_stop.set()  # sonst laedt das Beenden erst noch alle Cover fertig
