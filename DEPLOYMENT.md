# Running MiSTer Favorites on a NAS (Synology)

*[Deutsche Version](DEPLOYMENT.de.md)*

The app runs around the clock without your PC being on. You open it from your phone, tablet or PC at
`http://<nas-name>:5055`. This guide needs no SSH: only File Station and Container Manager.

```
Phone / PC ──HTTP:5055──▶ NAS: container "mister-favoriten" ──SMB──▶ MiSTer: SD card (\\mister\sdcard)
                                      │
                                      └──HTTP:8182──▶ MiSTer Remote (Start button)
```

## Good to know

- **Home network only.** Do not forward the port on your router. The app has **no login**: anyone on your Wi-Fi can
  create and delete favorites and start games. Use a guest network for visitors.
- **The MiSTer must be on when the project starts**, because its SD card is mounted at that moment. Otherwise the
  start fails with `error while mounting volume`: switch the MiSTer on, wait a moment, start the project. This also
  applies after a restart of the NAS.
- **While it is running**, the MiSTer must be on whenever you view or change favorites. Search and Best of also work
  without it.
- **Covers on the phone** are stored in the browser (menu → Settings → Save covers on this device). Because the address is `http://`, the browser
  cannot turn the page into an offline app; the page needs the NAS, the pictures do not. An offline version
  (service worker) is not built in yet; it would need HTTPS (see the end).

## Step 0 — Prerequisites

- **Container Manager** installed (Package Center).
- The MiSTer's Samba password: the one Windows asks for when you open `\\mister\sdcard` (user `root` by default).
- A fixed IP for the MiSTer (router: always assign the same address), here `192.168.1.20`.

## Step 1 — Copy the files to the NAS

Put the project folder on the NAS, for example in `\\<nas>\docker\mister-favoriten`. From a PC (PowerShell):

```powershell
robocopy <project folder> \\<nas>\docker\mister-favoriten /E /XD __pycache__ .git /XF *.cmd test_mister_fav.py docker-compose.yml .env
```

If you already have a `data` folder (ROM index and covers, several GB), copy it too. Without it the app starts, reads all
ROMs again and downloads each cover when it is first shown.

Then, **in that folder**, copy `docker-compose.example.yml` to `docker-compose.yml` and `.env.example` to `.env`
(the files must be directly in it, not in a sub-folder).

## Step 2 — Enter addresses and password in .env

File Station → right-click `.env` → *Open with Text Editor*. Set three values:

- `NAS_NAMES`: the names/addresses under which you will open the app (NAS name and IP).
- `MISTER_IP`: the IP address of your MiSTer.
- `MISTER_PASSWORD`: the MiSTer's Samba password. Put it in single quotes if it contains a `$`; it must not contain
  a comma.

`.env` then contains a password. It is git-ignored; never publish it. `docker-compose.yml` stays unchanged.

## Step 3 — Create the project

1. **Container Manager → Project → Create**
2. Project name `mister-favoriten`
3. Path: select the folder `docker/mister-favoriten`
4. Source: **Use existing docker-compose.yml**
5. Next → skip the web portal settings → **Done**

The first build takes a minute or two. The log ends with `Container mister-favoriten Started`.

## Step 4 — Test

Open `http://<nas-name>:5055` on the PC: the number of games shows at the top and your favorites from the MiSTer on
the right. Then try it on the phone (Wi-Fi). To install it as an app: Android Chrome menu ⋮ → *Add to Home screen*;
iPhone Safari: Share → *Add to Home Screen*.

## Updates

The source code is mounted via `./:/app:ro`. An update is:

1. Copy the changed files into the folder on the NAS (overwrite).
2. **Container Manager → Project → mister-favoriten → Action → Restart.**

A rebuild is only needed when the `Dockerfile` changes: raise the number in `image: mister-favoriten:1`, otherwise
Compose keeps the old image. The `data` folder is never touched.

## Backup

Only `data` matters: `index.json` (ROM index), `covers` (can be downloaded again) and the recycle folder (copies of
deleted favorites).

## Troubleshooting

**`error while mounting volume` or `mount error` / the container does not start.** Mounting the MiSTer's SD card failed. Check: MiSTer on?
Password correct? `operation not supported` means the SMB version does not fit: the template sets `vers=2.1` in the
`o:` line, `vers=3.0` is the alternative. After any change to `o:` also rename the volume (e.g. `mister-sd2`, in both
places), or Docker keeps the old options, then recreate the project. If that does not help, mount the MiSTer share in DSM instead (*File Station → Tools → Connection → Remote
Connection → CIFS folder*) and use the mounted path as `- /volume1/…:/mister` under `volumes:` (delete the `mister-sd`
entries).

**"Unknown host" in the browser.** You opened the app under a name that is not in `NAS_NAMES`. Add it to `.env` and recreate the project.

**"Access denied" / favorites cannot be created.** The `sdcard` share is read-only on the MiSTer or the password is
wrong. Try the same from a PC.

**The Start button says "MiSTer Remote does not answer".** The service on port 8182 is not running or the IP is wrong.
Try `http://<mister-ip>:8182` in a browser.

**"Rescan" takes long.** Normal: the NAS reads all ROM folders through the MiSTer's SD card (several minutes for large
collections). Afterwards search is instant.

**PC and NAS at the same time.** Possible. Both work on the same SD card but keep separate data (index, covers,
recycle folder). Using one of them is enough.

## Later: HTTPS for the phone

With HTTPS (DSM: Control Panel → Login Portal → Advanced → Reverse Proxy, target `localhost:5055`, one certificate) a
browser can keep the app fully offline. This is not built in yet.
