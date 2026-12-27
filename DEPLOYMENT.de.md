# MiSTer-Favoriten auf dem Synology-NAS

*[English version](DEPLOYMENT.md)*

Die App läuft dort rund um die Uhr, ohne dass der PC an sein muss. Du erreichst sie vom Handy, Tablet und PC
unter **http://mein-nas:5055** (oder `http://192.168.1.10:5055`). Einrichtung ohne SSH, über File Station und Container Manager.

```
Handy / PC ──HTTP:5055──▶ NAS: Container "mister-favoriten" ──SMB──▶ MiSTer: SD-Karte (\\mister\sdcard)
                                      │
                                      └──HTTP:8182──▶ MiSTer Remote (Starten-Knopf)
```

## Was du wissen solltest

- **Nur im Heimnetz.** Es gibt keine Portfreigabe im Router. Die App hat **keine Anmeldung**: Wer in deinem WLAN
  ist, kann Favoriten anlegen, löschen und Spiele am MiSTer starten. Für ein Heimnetz ist das üblich; bei
  Gästen das Gastnetz des Routers benutzen.
- **Zum Starten des Projekts muss der MiSTer an sein**, weil dabei seine SD-Karte eingebunden wird. Sonst bricht es
  mit `error while mounting volume` ab: MiSTer einschalten, kurz warten, Projekt starten. Das gilt auch nach einem
  Neustart des NAS.
- **Im laufenden Betrieb** muss der MiSTer an sein, sobald du Favoriten ansiehst oder änderst. Suche und Best of
  laufen auch ohne ihn.
- **Cover auf dem Handy** werden im Browser gespeichert (Menü → Einstellungen → Cover auf diesem Gerät speichern). Weil die Adresse `http://` ist, kann der
  Browser keine Offline-App daraus machen: die Seite selbst braucht also eine Verbindung zum NAS, die Bilder
  nicht mehr. Mit HTTPS (siehe ganz unten) ginge mehr.

## Schritt 0 — Voraussetzungen

- **Container Manager** im Paket-Zentrum installiert.
- Das Samba-Kennwort des MiSTer. Es ist dasselbe, das Windows beim Verbinden von `\\mister\sdcard` abfragt
  (Benutzer `root`).
- Der MiSTer sollte im Router **immer dieselbe IP** bekommen. In dieser Anleitung steht beispielhaft
  `192.168.1.20` für den MiSTer und `192.168.1.10` für das NAS; setze deine Adressen ein.

## Schritt 1 — Dateien auf das NAS

Der Projektordner gehört auf das NAS, zum Beispiel nach
`\\192.168.1.10\docker\mister-favoriten`. Per robocopy (PowerShell, Pfade anpassen):

```
robocopy <Projektordner> \\192.168.1.10\docker\mister-favoriten /E /XD __pycache__ .git /XF *.cmd test_mister_fav.py docker-compose.yml .env
```

Wer die App schon am PC benutzt hat, kann den Ordner `data` mitkopieren (mit vielen Covern mehrere GB, das dauert).
Ohne `data` startet die App auch, liest dann aber alle ROMs neu ein und lädt jedes Cover beim ersten Anzeigen
aus dem Netz.

Dann `docker-compose.example.yml` auf dem NAS nach `docker-compose.yml` kopieren und `.env.example` nach `.env`. Ergebnis:
`docker\mister-favoriten` enthält `Dockerfile`, `docker-compose.yml`, `server.py`, `ui.html` usw. **direkt**, nicht in einem weiteren Unterordner.

## Schritt 2 — Adressen und Kennwort eintragen

Die Datei `.env` auf dem NAS öffnen (File Station → Rechtsklick → *Öffnen mit Text-Editor*) und drei Werte setzen:

- `NAS_NAMES`: unter welchen Namen und Adressen du die App aufrufst (Name und IP des NAS).
- `MISTER_IP`: die IP-Adresse des MiSTer.
- `MISTER_PASSWORD`: das Samba-Kennwort des MiSTer. Enthält es ein `$`, in einfache Anführungszeichen setzen;
  ein Komma darf es nicht enthalten.

`.env` enthält damit ein Kennwort und darf nie veröffentlicht werden. `docker-compose.yml` bleibt unverändert.

## Schritt 3 — Projekt anlegen

1. **Container Manager → Projekt → Erstellen**
2. Projektname: `mister-favoriten`
3. Pfad: den Ordner `docker/mister-favoriten` **auswählen**
4. Quelle: **Vorhandene docker-compose.yml verwenden**
5. Weiter → Web-Portal-Einstellungen **überspringen** → **Fertig**

Der erste Bau dauert ein, zwei Minuten (Python-Abbild laden). Am Ende steht im Protokoll
`Container mister-favoriten Started`.

## Schritt 4 — Testen

Im Browser des PCs `http://mein-nas:5055` öffnen. Oben müssen die Spielezahl und unten rechts die Favoriten
vom MiSTer erscheinen. Dann der Test vom Handy: WLAN, `http://mein-nas:5055`.

**Als App auf den Startbildschirm:** Android Chrome: Menü ⋮ → *Zum Startbildschirm hinzufügen*. iPhone Safari:
Teilen → *Zum Home-Bildschirm*. Das Symbol ist der Pixel-Controller.

## Updates

Der Quelltext ist per `./:/app:ro` eingehängt. Ein Update ist:

1. Geänderte Dateien in den Ordner auf dem NAS kopieren (überschreiben).
2. **Container Manager → Projekt → mister-favoriten → Aktion → Neustart.**

Neu bauen ist nur nötig, wenn sich `Dockerfile` ändert. Dann in `docker-compose.yml` bei `image:` das Datum
hochsetzen (`mister-favoriten:1` → `mister-favoriten:2`), sonst nimmt Compose das alte Abbild. Der Ordner `data` bleibt dabei unangetastet.

## Sicherung

Wichtig ist nur `data`: `index.json` (ROM-Index), `covers` (lässt sich notfalls neu aus dem Netz laden) und
`papierkorb` (Kopien gelöschter Favoriten). Hyper Backup auf den Projektordner genügt.

## Fehlersuche

**`error while mounting volume` oder `mount error` / der Container startet nicht.** Das Einhängen der MiSTer-Karte schlägt fehl.
Prüfen: MiSTer an? Kennwort richtig? Bei `operation not supported` passt die SMB-Version nicht: In der Vorlage steht in der Zeile `o:` schon
`vers=2.1`; alternativ `vers=3.0`. Nach jeder Änderung an `o:` auch das Laufwerk umbenennen (z. B. `mister-sd2`, an beiden Stellen), sonst behält Docker die alten Einstellungen. Dann das Projekt neu erstellen. Hilft auch das nicht,
den MiSTer-Ordner stattdessen in DSM einhängen: *File Station → Extras → Remote-Verbindung → CIFS-Ordner* und
den eingehängten Pfad in `docker-compose.yml` als `- /volume1/…:/mister` bei `volumes:` eintragen (die Einträge
`mister-sd` und `volumes:` unten dann löschen).

**„Unbekannter Host“ im Browser.** Du rufst die App unter einem Namen auf, der in `NAS_NAMES` fehlt. Den Namen in
`.env` ergänzen und das Projekt neu erstellen.

**„Zugriff verweigert“ oder Favoriten lassen sich nicht anlegen.** Die Freigabe `sdcard` ist am MiSTer schreibgeschützt
oder das Kennwort stimmt nicht. Am PC dasselbe versuchen (`\\mister\sdcard`).

**Starten-Knopf meldet „MiSTer Remote antwortet nicht“.** Der Dienst auf Port 8182 läuft nicht, oder die IP stimmt
nicht. Im Browser `http://192.168.1.20:8182` ausprobieren.

**„Neu einlesen“ dauert lange.** Das ist normal: Das NAS liest alle ROM-Ordner über die SD-Karte des MiSTer
(bei großen Sammlungen einige Minuten). Danach ist die Suche sofort da.

**Beide Fassungen (PC und NAS) gleichzeitig.** Möglich. Beide arbeiten auf derselben SD-Karte, haben aber getrennte
Daten (Index, Cover, Papierkorb). Es reicht, eine zu benutzen.

## Später: HTTPS für das Handy

Mit HTTPS (Systemsteuerung → Anmeldeportal → Erweitert → Reverse Proxy, Ziel `localhost:5055`, ein
Zertifikat) könnte der Browser die App ganz offline vorhalten. Dieser Offline-Teil ist noch nicht eingebaut.
