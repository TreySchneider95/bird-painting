# Living Bird Painting

A painting that fills with the birds heard in the garden. **BirdNET-Go**
listens and identifies; **Fugleramme** paints. Each week starts on Monday with
an empty branch, fills with birds as they are heard (as Fugleramme's own
collage of plates), and is archived when the next week begins. Processing runs
on BarPi; the display is a Raspberry Pi Zero driving a 13.3" colour e-ink
panel. Until that exists, a browser on the Mac stands in for it.

Both upstream applications run unmodified from their published images. One
small companion service, the **painting-controller**, adds calendar weeks and
weekly archives.

```
outdoor mic ─RTSP─▶ BirdNET-Go :8090 ──/api/v2──▶ painting-controller :8092
                                                            │ /live: this calendar week, archives
                                                            ▼
                                                    Fugleramme :8091 ──frame.png──▶ Pi Zero + 13.3" e-ink
                                                                                     (until then: :8092/display/ on the Mac)
```

## Status

| Phase | State |
|---|---|
| 0. Upstream investigation | ✅ [upstream-compatibility.md](docs/upstream-compatibility.md) |
| 1. Docker Compose environment for BarPi | ✅ trial-deployed on BarPi, measured, then removed; to be deployed with `git pull` |
| 1A. Proof of concept without hardware | ✅ validated end to end on BarPi; the test rig was then removed from the repository |
| 2. Outdoor mic · 4. 13.3" frame · 5. Upstream PRs | planned ([roadmap.md](docs/roadmap.md)) |
| 3. Weekly live painting | ✅ the default; first real archive once the mic is in |

## Quick start (on BarPi)

```bash
cd ~/Documents/projects && git clone https://github.com/TreySchneider95/bird-painting.git
cd bird-painting
./deploy.sh preflight              # read-only host checks, incl. free ports
./deploy.sh init                   # creates .env; set BIRDNET_LATITUDE/LONGITUDE, run again
./deploy.sh up
```

Then open `http://barpi:8092/display/` on the Mac for the virtual 13.3" frame.
BirdNET-Go starts with no audio source; add the outdoor mic's stream in its
settings when it exists (see [deployment.md](docs/deployment.md)).

## Documentation

| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How it fits together, periods, archives, virtual display |
| [docs/upstream-compatibility.md](docs/upstream-compatibility.md) | What BirdNET-Go and Fugleramme provide; the feature matrix; upstream candidates |
| [docs/deployment.md](docs/deployment.md) | Install, configuration, resources, backups, upgrades and rollback |
| [docs/roadmap.md](docs/roadmap.md) | Phases and the decisions that need your input |

## Repository layout

```
docker-compose.yml        birdnet-go, fugleramme, painting-controller
.env.example              settings template (.env itself is git-ignored)
deploy.sh                 preflight / init / up / down / backup / upgrade / rollback / metrics
config/                   BirdNET-Go config seed
painting-controller/      FastAPI companion service + tests
scripts/monitor.sh        resource sampling on BarPi
mockups/branch/           a set-aside idea (all birds on one branch), kept as a record
```

## Tests

```bash
cd painting-controller && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q
```

They cover calendar boundaries (including DST weeks), the weekly lifecycle and
archive, restarts, outages and the BirdNET-Go-shaped API Fugleramme reads, on a
controllable clock and a fake BirdNET-Go.

## Licences and attribution

* BirdNET-Go is CC BY-NC-SA 4.0 (non-commercial). This is a personal,
  non-commercial project. Fugleramme is MIT, and birdnet-go-remote-mic is
  Apache 2.0.
* The images in `mockups/branch/` are derived from Fugleramme's CC BY-SA 4.0
  artwork; see that folder's README.
