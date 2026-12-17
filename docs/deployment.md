# Deployment on BarPi

Everything runs as one Docker Compose project named `bird-painting`. It uses
its own network and its own ports (8090–8094 and 8554). It never touches the
other applications on BarPi:

| Already on BarPi (left alone) | Port |
|---|---|
| Smart Taps frontend | 8080 |
| Smart Taps backend | 127.0.0.1:8001 |
| OPPD Rates API | 8082 |
| Portainer Agent | 9001 |

`deploy.sh` only ever runs `docker compose -p bird-painting …`, so `down`,
`upgrade` and `rollback` cannot stop or change another project's containers.
Portainer will show the project's containers; leave them to `deploy.sh`.

GymPi is not used.

## Requirements

* Raspberry Pi 5 (arm64), Raspberry Pi OS / Debian 13, Docker with the
  Compose v2 plugin. BarPi has Docker 29.10.2 and Compose v5.8.1.
* About 4 GB of disk for images. BirdNET-Go's audio clips grow over time;
  its own retention policy (usage-based by default) keeps that bounded.
* The station's latitude and longitude, for BirdNET-Go's range filter.

## First install

```bash
# from the Mac: copy the checkout (no .git, data or .env) into BarPi's projects folder
rsync -a --exclude .git --exclude data --exclude .env --exclude backups ./ barpi:Documents/projects/bird-painting/
ssh barpi
cd ~/Documents/projects/bird-painting
./deploy.sh preflight     # arch, docker, compose, ports 8090-8094/8554 free, RAM, disk
./deploy.sh init          # creates .env (mode 600) with your uid/gid
nano .env                 # set BIRDNET_LATITUDE / BIRDNET_LONGITUDE (2 decimals), PUBLIC_HOST
./deploy.sh init          # seeds data/birdnet-go/config/config.yaml once
./deploy.sh up            # production services only
```

`up` builds the controller image, starts the services, waits for every health
check and prints the URLs:

| URL | What |
|---|---|
| `http://barpi:8090` | BirdNET-Go (detections, settings, live audio) |
| `http://barpi:8091` | Fugleramme: the painting (kiosk); `/admin` for settings |
| `http://barpi:8092` | Painting controller: links, API docs at `/docs` |
| `http://barpi:8092/display/` | Virtual e-ink frame |

To include the Phase 1A test rig (mediamtx, birdsim, fugleramme-sim), use
`./deploy.sh up --dev`. A later plain `./deploy.sh up` removes it again
(`--remove-orphans`). The rig's recordings stay in `data/birdsim`.

### What is configured where

| Setting | Where | Notes |
|---|---|---|
| Image versions, ports, timezone, location seed, period mode | `.env` | git-ignored, mode 600 |
| BirdNET-Go everything else | its web UI (`:8090` → Settings) | Seeded once from `config/birdnet-go/config.yaml.template`; `init` never overwrites it |
| Fugleramme | its admin page (`:8091/admin`) | `FUGLERAMME_*` in `.env` seed only a fresh install; after the first Save the admin page wins |
| Controller | `.env`, then `./deploy.sh up` | Stateless apart from `data/painting-controller` |

Before the real mic arrives, BirdNET-Go's seeded config lists the test rig's
RTSP stream (`rtsp://mediamtx:8554/birdsim`). Without `--dev` that stream is
absent, so BirdNET-Go logs reconnection attempts (with a back-off). That is
harmless. Replace or remove the stream in BirdNET-Go's settings once the
Phase 2 mic is in place.

### Credentials

Nothing secret is committed. `.env` (location, optional Fugleramme admin
password, optional xeno-canto key) is git-ignored and created with mode 600.
Backups copy it with mode 600 too. BirdNET-Go's own login (if you turn it on)
lives in its config under `data/`, which is also git-ignored.

### Security posture

* No container is privileged, none mounts the Docker socket, and none gets
  `/dev/snd` (the line is present but commented out for a future USB mic).
* Fugleramme, the controller and birdsim run as your uid and gid (`PUID`
  and `PGID`). BirdNET-Go's image starts as root only to create its user,
  then runs as `BIRDNET_UID`/`BIRDNET_GID` (set to the same uid).
* All ports are reachable from the LAN and tailnet, the same as the existing
  apps. Fugleramme's admin page is open unless `FUGLERAMME_ADMIN_PASSWORD`
  is set (a decision for you; see [roadmap.md](roadmap.md)).
* Default outbound traffic: BirdNET-Go fetches weather (yr.no) and bird
  images, Fugleramme loads nothing external, and birdsim downloads
  recordings only when asked to.

## Resources

### BarPi baseline before this project (read-only checks)

| | Value |
|---|---|
| Board | Raspberry Pi 5 Model B Rev 1.1, 4 cores, 8 GB |
| RAM | 7.9 GiB total, ≈ 6.7 GiB available, swap unused |
| Disk | 117 GB SD card, 100 GB free (12 % used) |
| CPU | 35.5 % (2 s sample), load 2.98 / 2.08 / 1.05 |
| Temperature | 40.6–48.5 °C |

### Measured on BarPi: before and after (17 Dec 2026)

Two 5-minute windows sampled every 30 s with `scripts/monitor.sh`: the first
before anything was started, the second with the whole stack plus the test
rig running while birdsim streamed recordings into BirdNET-Go.

| | Before | After (`up --dev`) | Change |
|---|---|---|---|
| CPU, whole machine (mean / max) | 36.6 % / 43.5 % | 51.5 % / 62.8 % | +15 points ≈ 0.6 of a core |
| Load average (5 min) | 3.0 | 4.5 | +1.5 |
| RAM available | 6,676 MiB | 6,031 MiB | −645 MiB |
| Swap used | 0 | 0 | – |
| CPU temperature (mean) | 52.5 °C | 56.0 °C | +3.5 °C |
| Disk used | 12 % | 15 % | +3.8 GB images, 0.26 GB data |

* **BirdNET-Go** takes about 130 ms per inference on the Pi 5 (52 ms on an
  M2) and runs about 1.1 inferences a second (a 3 s window every 0.8 s), so it
  keeps up with real time with lots of margin. `docker stats` showed it at
  about 22 % of a core; the rest of the increase is ffmpeg decoding the
  stream, birdsim and mediamtx (the test rig), and Fugleramme rendering.
* Fugleramme and the controller are idle between changes.
* `docker stats` cannot show per-container memory on BarPi (see below), so
  the RAM figure is the host's. Locally on an M2 the containers were
  BirdNET-Go 262 MiB, birdsim 65, fugleramme-sim 56, fugleramme 49,
  controller 42 and mediamtx 27 MiB.
* The baseline load of 3.0 at 37 % CPU shows the existing apps already keep
  some processes waiting (I/O rather than CPU). Nothing got close to
  saturating the four cores.

Raw samples are in `data/metrics-before.csv` and `data/metrics-after.csv` on
BarPi. To repeat:

```bash
./deploy.sh metrics                                          # one snapshot
./deploy.sh metrics --every 60 --for 3600 > data/metrics.csv  # an hour of samples
./deploy.sh metrics --summary data/metrics.csv                # min / mean / max
```

### Memory limits are not enforced on BarPi

BarPi's kernel command line contains `cgroup_disable=memory` (the Raspberry Pi
OS default), so Docker reports "No memory limit support" and **ignores
`mem_limit`**. CPU limits still apply. The memory limits stay in the Compose
file as documentation and take effect on any host that has the memory
cgroup. Enabling it on BarPi means editing `/boot/firmware/cmdline.txt` and
rebooting, which restarts the other applications. That is not done here; it is
listed as a decision in [roadmap.md](roadmap.md).

## Day-to-day operations

```bash
./deploy.sh status            # containers and health
./deploy.sh logs              # all services; or: ./deploy.sh logs birdnet-go
./deploy.sh down              # stop this project only
./deploy.sh up                # start / apply .env changes
```

BirdNET-Go also writes detailed per-module logs inside its container at
`/data/logs/*.log`. They live in a 128 MB tmpfs, so they don't wear the SD
card, and are lost on restart. Container stdout logs rotate at 3 × 10 MB per
service.

## Backups

```bash
./deploy.sh backup            # backups/<timestamp>/data.tgz and env
```

Backup briefly stops BirdNET-Go and the controller (a few seconds without
listening) so their SQLite files are consistent. It then archives all of
`./data` except `data/birdsim` (downloadable test recordings) and copies
`.env`. `backups/` is git-ignored. Copy it off the Pi (for example
`rsync -a barpi:Documents/projects/bird-painting/backups/ …`) to survive an SD card failure.

What is in `./data`:

| Path | Contents |
|---|---|
| `data/birdnet-go/config` | BirdNET-Go settings |
| `data/birdnet-go/data` | **Real detections** (`birdnet.db`) and audio clips |
| `data/fugleramme` | Fugleramme settings and render cache |
| `data/painting-controller` | Periods, **weekly archives** (PNG + species), simulated data |
| `data/fugleramme-sim`, `data/birdsim` | Test rig only |

## Upgrades

Versions are pinned in `.env`: `BIRDNET_GO_TAG` (date tags, for example
`20261122`), `FUGLERAMME_TAG` (semver) and `MEDIAMTX_TAG`. To upgrade:

1. Read the release notes (BirdNET-Go: GitHub releases; Fugleramme: its
   CHANGELOG). Pay attention to changes to `/api/v2/analytics/species/summary`,
   `/api/v2/detections/recent` or Fugleramme's detector settings, because
   those are the contract the controller relies on.
2. Edit the tag(s) in `.env`.
3. Run `./deploy.sh upgrade`. It makes a `pre-upgrade-<timestamp>` backup,
   pulls the new tags, restarts, waits for health checks and prints the
   rollback command.
4. Check the painting and `curl http://barpi:8092/api/v1/live/painting`
   (if the live channel is enabled).

The controller's tests (`painting-controller/tests/test_facade.py`) contain
the BirdNET-Go response shapes it expects. If an upstream release changes
them, update the fake there first.

## Rollback

```bash
ls backups/
./deploy.sh rollback                      # the latest backup
./deploy.sh rollback pre-upgrade-20270104-101500
```

Rollback asks for confirmation, stops the project, moves the current `./data`
aside to `data.before-rollback-<timestamp>` (nothing is deleted), restores
the backup's data and `.env` (so the old image tags come back too), and starts
again. Test recordings are carried over. Once you are happy, delete the
`data.before-rollback-*` folder yourself.

## Removing the project

```bash
./deploy.sh down
docker image rm bird-painting/painting-controller:local bird-painting/birdsim:local
# optional: the upstream images and ./data
```

Nothing outside the checkout and Docker's image store is created.
