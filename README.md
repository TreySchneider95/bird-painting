# Living Bird Painting

A painting that fills with the birds heard in the garden. **BirdNET-Go**
listens and identifies; **Fugleramme** paints. Each week starts on Monday with
an empty branch, fills with birds as they are heard (as Fugleramme's own
collage of plates), and is archived when the next week begins. Processing runs on BarPi; the display will be a
Raspberry Pi Zero driving a colour e-ink panel. Until that exists, a browser
on the Mac stands in for it.

Both upstream applications run unmodified from their published images. One
small companion service, the **painting-controller**, adds calendar weeks,
weekly archives, and an isolated simulation (simulated detections and a
simulated clock) for testing.

```
outdoor mic ─RTSP─▶ BirdNET-Go :8090 ──/api/v2──▶ painting-controller :8092
                                                            │ /live: this calendar week, archives
                                                            ▼
                                                    Fugleramme :8091 ──frame.png──▶ Pi Zero + e-ink

         test rig (--dev): birdsim :8094 ─▶ mediamtx :8554 ─▶ BirdNET-Go
                           simulated detections ─▶ /sim ─▶ fugleramme-sim :8093
                           virtual e-ink frame: :8092/display/
```

## Status

| Phase | State |
|---|---|
| 0. Upstream investigation | ✅ [upstream-compatibility.md](docs/upstream-compatibility.md) |
| 1. Docker Compose environment for BarPi | ✅ trial-deployed on BarPi, measured, then removed; to be deployed with `git pull` |
| 1A. Proof of concept without hardware | ✅ validated end to end on BarPi, Mac as the display ([testing.md](docs/testing.md)) |
| 2. Outdoor mic · 3. Weekly live painting · 4. Frame · 5. Upstream PRs | planned ([roadmap.md](docs/roadmap.md)) |

## Quick start (on BarPi)

```bash
./deploy.sh preflight              # read-only host checks, incl. free ports
./deploy.sh init                   # creates .env; set BIRDNET_LATITUDE/LONGITUDE, run again
./deploy.sh up --dev               # with the test rig; plain `up` for production only
```

Then, from the Mac:

```bash
export BP_HOST=barpi
scripts/bp status
scripts/bp audio fetch             # licensed real recordings, once
scripts/bp audio play cardinal --wait
scripts/bp sim fast-week           # the whole weekly lifecycle in ~5 minutes
open http://barpi:8092/display/?channel=sim
```

## Documentation

| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How it fits together, periods, archives, simulation, virtual display |
| [docs/upstream-compatibility.md](docs/upstream-compatibility.md) | What BirdNET-Go and Fugleramme provide; the feature matrix; upstream candidates |
| [docs/deployment.md](docs/deployment.md) | Install, configuration, resources, backups, upgrades and rollback |
| [docs/testing.md](docs/testing.md) | Phase 1A: audio simulation, simulated detections, fast week, resetting |
| [docs/roadmap.md](docs/roadmap.md) | Phases and the decisions that need your input |

## Repository layout

```
docker-compose.yml        all services; the test rig is the `dev` profile
.env.example              settings template (.env itself is git-ignored)
deploy.sh                 preflight / init / up / down / backup / upgrade / rollback / metrics
config/                   BirdNET-Go config seed, mediamtx config
catalog/species.json      species used by the simulator and controller (rarity, artwork)
painting-controller/      FastAPI companion service + tests
birdsim/                  bird audio simulator (real recordings → RTSP) + tests
scripts/bp                CLI for the Mac (Python standard library only)
scripts/monitor.sh        resource sampling on BarPi
```

## Licences and attribution

* BirdNET-Go is CC BY-NC-SA 4.0 (non-commercial). This is a personal,
  non-commercial project. Fugleramme is MIT, birdnet-go-remote-mic is
  Apache 2.0, and MediaMTX is MIT.
* Test recordings are downloaded on demand, never committed. Each one's
  source, author and licence (public domain, CC0, CC BY or CC BY-SA from
  Wikimedia Commons, or as stated by xeno-canto) is stored next to it in
  `attribution.json`.
