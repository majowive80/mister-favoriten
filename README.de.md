# MiSTer-Favoriten

*[English version](README.md)*

Weboberfläche (und Kommandozeile) für die Spiele-Verknüpfungen (`.mgl`) in `_@Favorites` eines
[MiSTer FPGA](https://github.com/MiSTer-devel/Main_MiSTer): die ROM-Sammlung durchstöbern, Favoriten anlegen und in
Ordner sortieren, Spiele vom PC oder Handy am MiSTer starten. Die App läuft auf deinem PC oder NAS, nicht auf dem MiSTer.

![Spielbrowser mit Favoriten](docs/browse.jpg)

- **Spielbrowser** je System und **Suche** nach Titel oder Genre, die beste Fassung steht oben
- **Favoriten** anlegen, umbenennen, verschieben, löschen, tote Einträge reparieren
- **Best of**: je System 20 Titel
- **Liste oder Kacheln mit Covern**
- **Starten** am MiSTer
- **Handytauglich**, Cover lassen sich auf dem Handy speichern
- **Deutsch und Englisch**, elf Farbschemata, davon eines animiert (Aurora)
- Nur Python-Standardbibliothek

| Best of | Am Handy |
|---|---|
| ![Best-of-Liste](docs/best-of.jpg) | <img src="docs/phone.jpg" alt="Handyansicht" width="260"> |

## Was du brauchst

- MiSTer FPGA im Heimnetz mit eingeschaltetem **Samba**
- **MiSTer Remote** auf dem MiSTer, nur für „Starten“
- PC mit **Python 3** (entwickelt mit 3.13), oder NAS bzw. anderer Docker-Rechner
- eigene ROMs, hier sind keine enthalten

## 1. MiSTer vorbereiten (einmal)

**Samba einschalten** ([MiSTer-Wiki](https://github.com/MiSTer-devel/Wiki_MiSTer/wiki/Samba)): in der MiSTer-Konsole
oder per SSH ausführen und neu starten.

```sh
mv /media/fat/linux/_samba.sh /media/fat/linux/samba.sh
```

Mit der SD-Karte im PC reicht es, `linux/_samba.sh` in `samba.sh` umzubenennen. Anmeldung ab Werk: Benutzer `root`,
Kennwort `1`. Das kennt jeder, der MiSTer gehört also nur ins Heimnetz.

**MiSTer Remote installieren** ([Anleitung](https://github.com/wizzomafizzo/mrext/blob/main/docs/remote.md)):
[remote.sh](https://github.com/wizzomafizzo/mrext/releases/latest/download/remote.sh) in den Ordner `Scripts` der
SD-Karte kopieren, einmal `remote` aus dem Scripts-Menü ausführen und den automatischen Start erlauben.

## 2. Installation unter Windows

1. [Python](https://www.python.org/downloads/) installieren, dabei **Add python.exe to PATH** ankreuzen.
2. Auf der GitHub-Seite **Code → Download ZIP**, entpacken.
3. `\\mister\sdcard` einmal im Explorer öffnen, anmelden und die Anmeldung speichern.
4. Doppelklick auf `Favoriten.cmd`. Windows fragt eventuell nach, weil die Datei aus dem Internet stammt.

Der Browser öffnet <http://127.0.0.1:5055/>. Das offene Fenster ist die App; Schließen beendet sie.

Beim ersten Start fragt die Seite nach der Adresse des MiSTer (mit „Verbindung testen“), der Sprache und der
bevorzugten Fassung (Deutsch, Europa, USA, Japan). Dann liest sie die ROM-Ordner ein (bei großen Sammlungen einige
Minuten) und bietet an, alle Cover vorab zu laden. Alles lässt sich später unter **Einstellungen** ändern.

Unter Linux oder macOS die Freigabe `sdcard` einhängen und `python3 mister_fav.py --root <Pfad> ui` aufrufen (direkt
dort nicht getestet; das Docker-Abbild läuft so unter Linux).

## 3. Wahlweise: auf dem NAS

Damit das Handy die App auch ohne PC erreicht: `Dockerfile`, `docker-compose.example.yml` und `.env.example`
(Adressen und Kennwort). Schritt für Schritt: [DEPLOYMENT.de.md](DEPLOYMENT.de.md).

## Sicherheit

Die App hat **keine Anmeldung**. Mit `Favoriten.cmd` antwortet sie nur auf dem eigenen PC, auf dem NAS jedem in deinem
Netz. Nie den Port im Router freigeben.

## Benutzen

- **Aktualisieren:** ZIP neu laden und die Dateien über die alten kopieren. Den Ordner `data` behalten
  (Einstellungen, ROM-Index, Cover, Papierkorb).
- **Neue ROMs:** „Neu einlesen“.
- **Kommandozeile:** `python mister_fav.py --help`; alle Cover vorab: `python mister_fav.py covers` (mehrere GB).
- **Genres aus LaunchBox:** `python -B mister_fav.py genres --launchbox "D:\LaunchBox\Metadata\LaunchBox.Metadata.db"`
  (wird nur gelesen), danach die App neu starten.

## Systeme

Am Gerät geprüft: **SNES, N64, Neo Geo, Neo Geo CD, Mega Drive**. Alle anderen in `systems.json` sind noch
ungetestet; die Ladeparameter der neueren folgen dem Systemkatalog von
[Zaparoo Core](https://github.com/ZaparooProject/zaparoo-core).

Nicht abgedeckt: **Arcade-Spiele** (`.mra`), **ROMs auf USB-Laufwerken**, Saturn in ZIPs, Neo-Geo-ROMsets als ZIP,
X68000 `.dim`, Amiga-Festplattenabbilder.

Heißen deine Ordner anders oder fehlt ein System, gehören nur die Abweichungen nach `data\systems.json`; danach neu
starten und neu einlesen:

```json
{"megadrive": {"roots": ["games/MeinMegaDriveOrdner"]}}
```

## Hinweise

- Es sind keine ROMs, BIOS-Dateien oder Cover enthalten. Cover lädt die App bei Bedarf von
  [libretro-thumbnails](https://github.com/libretro-thumbnails). Die Best-of-Listen stammen aus öffentlichen
  Ranglisten oder sind von einem KI-Assistenten (Claude) zusammengestellt; die Quelle steht je Liste dabei. Die
  Bildschirmfotos zeigen erfundene Beispieldaten.
- Kein offizielles Projekt von MiSTer, libretro oder einem Spieleverlag.
- Tests: `python -B -m unittest test_mister_fav`

## Lizenz

GPL-3.0, siehe [LICENSE](LICENSE). `mister.ttf` ist aus GPL-3.0-Code von Main_MiSTer abgeleitet. Die Konsolenfotos haben
eigene Lizenzen, siehe [QUELLEN.md](systembilder/QUELLEN.md).
