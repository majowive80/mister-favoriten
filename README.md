# MiSTer Favorites

*[Deutsche Version](README.de.md)*

A web interface (and command line) for the game shortcuts (`.mgl` files) in the `_@Favorites` folder of a
[MiSTer FPGA](https://github.com/MiSTer-devel/Main_MiSTer): browse your ROM collection, create favorites, sort them into
folders, and start games on the MiSTer from your PC or phone. It runs on your PC or NAS, not on the MiSTer.

![Browsing by system, favorites on the right](docs/browse.jpg)

- **Browse** every system, or **search** the whole collection by title or **genre**, with the best version on top
- **Favorites**: create, rename, move and delete them, make folders, repair dead entries
- **Best of**: a top-20 list per system, one click adds a game to your favorites
- **List or tile view with cover art** (box art from [libretro-thumbnails](https://github.com/libretro-thumbnails))
- **Start** a game on the MiSTer
- **Phone-friendly**: touch layout, can be added to the home screen, covers can be stored on the phone
- **English and German**, eleven colour schemes, one of them animated (Aurora)
- Careful with your card: deleted favorites are copied to a recycle folder first, and nothing is written outside
  `_@Favorites` except one `.mister-favoriten/start.mgl` for the Start button
- Python standard library only, no packages to install

| Best-of lists | On the phone |
|---|---|
| ![Best-of list for the SNES](docs/best-of.jpg) | <img src="docs/phone.jpg" alt="Phone view" width="260"> |

## What you need

- A MiSTer FPGA in your home network, with **Samba** switched on
- **MiSTer Remote** on the MiSTer, only for the Start button
- A PC with **Python 3** (developed with 3.13), or a NAS or other Docker host
- Your own ROMs. This project contains none.

## 1. Prepare the MiSTer (once)

**Switch on Samba** ([MiSTer wiki](https://github.com/MiSTer-devel/Wiki_MiSTer/wiki/Samba)): in the MiSTer console or
over SSH run this and reboot.

```sh
mv /media/fat/linux/_samba.sh /media/fat/linux/samba.sh
```

With the SD card in your PC you can simply rename `linux/_samba.sh` to `samba.sh`. The default login is user `root`,
password `1`. Everybody knows that password, so keep the MiSTer inside your home network.

**Install MiSTer Remote** ([instructions](https://github.com/wizzomafizzo/mrext/blob/main/docs/remote.md)): copy
[remote.sh](https://github.com/wizzomafizzo/mrext/releases/latest/download/remote.sh) into the `Scripts` folder of the
SD card, run `remote` once from the MiSTer's Scripts menu and let it start automatically.

## 2. Install on Windows

1. Install [Python](https://www.python.org/downloads/). In the installer, tick **Add python.exe to PATH**.
2. On this GitHub page: **Code → Download ZIP**, then unzip it to a folder of your choice.
3. Open `\\mister\sdcard` once in the Explorer, log in and let Windows remember the login.
4. Double-click `Favoriten.cmd`. Windows may ask for confirmation because the file comes from the internet.

The browser opens <http://127.0.0.1:5055/>. The window that stays open is the app; close it to stop.

On the first start the page asks for the address of your MiSTer (with a connection test), your language and your
preferred region (German, Europe, USA, Japan). It then reads your ROM folders, which takes a few minutes for large
collections, and offers to download all covers in advance. Without that, each cover is downloaded when it is first
shown. Everything can be changed later under **Settings**.

### Linux and macOS

Mount the MiSTer's `sdcard` share and point the app to it:

```sh
python3 mister_fav.py --root /mnt/mister ui
```

On Linux this is what the Docker image does; running it directly on Linux or macOS is not tested.

## 3. Optional: run it on a NAS

So that your phone can use it while the PC is off. A `Dockerfile`, `docker-compose.example.yml` and `.env.example`
(addresses and password) are included; step by step for a Synology without SSH: [DEPLOYMENT.md](DEPLOYMENT.md).

## Security

The app has **no login**. Anyone who can reach it can create and delete favorites and start games. Started with
`Favoriten.cmd` it only answers on your own PC. On a NAS it answers everyone in your network: never forward its port
on your router.

## Using it

- **Updating:** download the ZIP again and copy its files over the old ones. Keep the `data` folder: it holds your
  settings, the ROM index, covers and the recycle folder.
- **New ROMs:** press **Rescan**.
- **Command line:**

```sh
python mister_fav.py --help
python mister_fav.py search "zelda" --system snes
python mister_fav.py start "Zelda.mgl"
python mister_fav.py covers          # download all covers that match your collection (several GB)
```

- **Genres from LaunchBox:** libretro-database has genres for some systems only. If LaunchBox (or an eXo pack) is
  installed, its game database can fill the gaps. It is only read; the extract goes to `data/launchbox.json`. Restart
  the app afterwards.

```powershell
python -B mister_fav.py genres --launchbox "D:\LaunchBox\Metadata\LaunchBox.Metadata.db"
```

## Which systems?

`systems.json` lists, for each system, the core (`rbf`), ROM folders, file types and load parameters. Tested on
real hardware: **SNES, N64, Neo Geo, Neo Geo CD, Mega Drive**. The others are not tested yet:

- NES, Master System, 32X, Mega-CD, Saturn, PlayStation, Game Boy, Game Boy Color, Game Boy Advance, Game Gear,
  SG-1000, PC Engine (also CD), WonderSwan (also Color), Pokémon Mini
- Atari 2600, 5200, 7800, Lynx and Jaguar, ColecoVision, Intellivision, Odyssey², Vectrex, CD-i
- C64, Amiga 500, Amiga CD32, X68000

The load parameters of the newer entries follow the system catalog of
[Zaparoo Core](https://github.com/ZaparooProject/zaparoo-core). If a system works for you, or does not, please open an
issue.

Not covered: **arcade games** (`.mra` files), **ROMs on USB drives** (only the SD card and what is mounted below it),
Saturn in ZIPs, Neo Geo ROM sets as ZIP, X68000 `.dim`, Amiga hard-disk images.

Your ROM folders are named differently, or you want another system? Put only the changes into `data/systems.json`;
entries there are merged over `systems.json` and survive updates. Then restart the app and rescan.

```json
{"megadrive": {"roots": ["games/MyMegaDriveFolder"]}}
```

If your ROMs live on a network share that the MiSTer mounts as `/media/fat/cifs` (cifs_mount.sh), the MiSTer looks in
`cifs/<core folder>` before `games/<core folder>`. Put BIOS and boot files (for example Neo Geo `uni-bios.rom`,
Saturn `boot.rom`) into the same share too, otherwise some cores show a black screen.

## Troubleshooting

| Problem | Check |
|---|---|
| "MiSTer not reachable" | Is the MiSTer on? Is Samba switched on? Can the Explorer open `\\mister\sdcard`? Try the IP address under Settings. |
| "MiSTer Remote does not answer" | Run `remote` from the Scripts menu; `http://<MiSTer IP>:8182` should open in a browser. |
| A system or games are missing | Are the folders named as in `systems.json`? See above. Then rescan. |
| `python` is not found | Install Python again and tick **Add python.exe to PATH**. |
| "Unknown host" | On a NAS: add the name you use to `NAS_NAMES` in `.env`. |

## Files

| File | Purpose |
|---|---|
| `mister_fav.py` | core and command line |
| `server.py`, `ui.html`, `style.css` | web interface |
| `lang.py` | English/German messages |
| `covers.py` | cover art matching and download |
| `genres.py`, `launchbox.py` | genres from the [libretro-database](https://github.com/libretro/libretro-database) and LaunchBox |
| `bestof.py`, `bestof.json` | Best-of lists with genre and source (editable) |
| `systems.json` | per-system load parameters |
| `mister.ttf`, `make_font.py` | the MiSTer menu font as a web font, built from `charrom.cpp` of [Main_MiSTer](https://github.com/MiSTer-devel/Main_MiSTer) (GPL-3.0), umlauts added |
| `systembilder/` | console photos; authors and licences in [QUELLEN.md](systembilder/QUELLEN.md) |
| `test_mister_fav.py` | tests against a simulated SD card: `python -B -m unittest test_mister_fav` |

The code comments are in German.

## Notes

- No ROMs, BIOS files or covers are included or distributed. Covers are downloaded on demand from libretro-thumbnails.
  The Best-of lists are compiled from public rankings or picked by an AI assistant (Claude); the source is stored per
  list. The screenshots show made-up example data.
- Not affiliated with the MiSTer project, libretro or any game publisher.

## License

GPL-3.0, see [LICENSE](LICENSE). `mister.ttf` is derived from GPL-3.0 code of Main_MiSTer. The console photos have their
own licences, see [QUELLEN.md](systembilder/QUELLEN.md).
