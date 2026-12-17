# Phase 1A: testing without hardware

This proves the whole idea before buying anything. **Real birdsong** goes into
the **real BirdNET-Go**, and **real Fugleramme** paintings appear on a
**virtual e-ink frame** in a browser on the Mac. Separately, a **simulated
clock and simulated detections** run a whole week, including the Monday
archive, in five minutes.

The two halves are independent:

| | Audio path (real) | Simulation path (isolated) |
|---|---|---|
| Input | Licensed recordings played by `birdsim` | `bp sim add …` / the controller API |
| Detector | BirdNET-Go, via RTSP | None: rows in the controller's own SQLite |
| Writes to | BirdNET-Go's **real** database (they are genuine detections of real recordings) | `data/painting-controller` only |
| Painting | `fugleramme` `:8091` (the live painting) | `fugleramme-sim` `:8093` |
| Clock | Real time | Simulated; the host clock is never changed |

> Played recordings become genuine detections in BirdNET-Go's database, just
> as a bird singing in the garden would. To keep those out of the real
> history, run the audio tests before the real mic is installed, or delete
> them afterwards in BirdNET-Go's UI. Simulated detections never go near
> BirdNET-Go.

## 1. Start the stack with the test rig

On BarPi (see [deployment.md](deployment.md) for the first install):

```bash
./deploy.sh up --dev
```

On the Mac, the CLI needs only Python 3 (standard library):

```bash
export BP_HOST=barpi          # or BarPi's Tailscale name
scripts/bp status
```

| Open on the Mac | What |
|---|---|
| `http://barpi:8092/display/?channel=sim` | Virtual e-ink frame, simulated painting |
| `http://barpi:8092/display/?channel=live` | Virtual e-ink frame, live painting (needs `LIVE_CHANNEL_ENABLED=true`; otherwise use `:8091`) |
| `http://barpi:8094` | Audio simulator UI: library, play, queue, heard / not heard |
| `http://barpi:8091` / `:8093` | Fugleramme's own kiosk view, live / simulated |
| `http://barpi:8090` | BirdNET-Go: watch detections arrive |

In the virtual frame, **F** toggles fullscreen and **S** opens the settings:
panel size, orientation, palette (ideal or muted Spectra 6), source (the
6-colour panel frame or the full-colour collage), poll interval and refresh
flash.

## 2. Real birdsong into BirdNET-Go

### Get recordings (once)

```bash
scripts/bp audio fetch                       # the whole catalog, 2 recordings per species (a few minutes)
scripts/bp audio fetch cardinal "blue jay"   # or just some
scripts/bp audio list
```

Sources, all with licences that allow this use and recorded per file in
`data/birdsim/sounds/<Scientific_name>/attribution.json`:

* **Wikimedia Commons** (default, no key): only public domain, CC0, CC BY
  and CC BY-SA audio. Most of it is xeno-canto field recordings mirrored
  there. Spoken pronunciations of bird names are excluded.
* **xeno-canto** (optional): set `XENO_CANTO_API_KEY` in `.env` for a larger
  choice of quality-rated recordings. This path is implemented to the v3 API
  but has not been exercised without a key.
* **BirdNET-Go's sample soundscape** (`soundscape`): five species in one
  recording.

No synthetic sounds are used: BirdNET is trained on real recordings and
should be tested with them.

### Play and verify

```bash
scripts/bp audio play cardinal --wait                     # 20 s of a cardinal; wait for BirdNET-Go's verdict
scripts/bp audio play "blue jay" --seconds 40 --wait
scripts/bp audio play robin --repeat 3 --gap 60           # three times, a minute apart
scripts/bp audio replay --wait                            # the last bird again (the next clip in its folder)
scripts/bp audio sequence cardinal robin "blue jay" chickadee --seconds 30 --wait
scripts/bp audio silence 120                              # a quiet gap
scripts/bp audio day --minutes 20                         # a compressed day: night owls, dawn chorus, quiet midday, dusk
scripts/bp audio week --minutes 6                         # Mon–Sun, regulars plus occasional visitors
scripts/bp audio status
scripts/bp audio stop                                     # stop and clear the queue
```

Each argument is one bird: quote multi-word names. Names can be common
names, scientific names or catalog aliases (`cardinal`, `chickadee`,
`junco`, …).

`--wait` follows each recording until BirdNET-Go reports it, typically 10–30 s
after the song. It allows up to 90 s after the recording ends before calling it
"not detected", and lists whatever BirdNET-Go did hear instead.

**What to expect: the recording matters more than the pipeline.** In the
local test, the same 30 s clips were played at production settings
(threshold 0.8, moderate false-positive filter) and again with both relaxed
(threshold 0.3, filter off) to see their raw scores:

| Species | Recording | Best score | At production settings |
|---|---|---|---|
| Northern Cardinal | XC121457 | 0.94 | heard |
| American Robin | XC128490 | 1.00 | heard |
| Mourning Dove | XC128006 | 0.99 | heard (relaxed run) |
| Blue Jay | XC86756 | 0.96 | heard (relaxed run) |
| Black-capped Chickadee | XC132861 | 0.96 | heard (relaxed run) |
| Black-capped Chickadee | XC123506 | 0.73 | missed: below 0.8 |
| Dark-eyed Junco | XC254477 / XC254478 | 0.70 / 0.46 | missed: below 0.8 |
| Blue Jay | XC179708 | < 0.3 | missed |
| Mourning Dove | `Mourning_Dove.ogg` | < 0.3 | missed |

The audio path (Opus over RTSP) is not the limit: good recordings score
0.94–1.00 through it. Some downloaded recordings are simply weak or
atypical, and BirdNET-Go is right not to report them at 0.8. The mixed
sample soundscape is borderline: chickadee at 0.94 on one run, and on others
House Finch at 0.81–0.82 and chickadee at 0.89 discarded by the
false-positive filter (it wants 3 of 3 overlapping windows). The relaxed run
also showed why the filter is there: a spurious Eurasian Collared-Dove at
0.90 on the Mourning Dove clip.

So when a bird is missed, `scripts/bp audio replay --wait` (it plays the
species' *next* recording) is the first thing to try, and
`scripts/bp audio fetch <bird> --per-species 4` gives it more to choose from.
To see BirdNET-Go's reasoning, look for `pending detection`, `approving` and
`discarding` lines:

```bash
./deploy.sh logs birdnet-go | grep -E 'pending detection|approving|discarding'
```

### Range filter

BirdNET-Go only reports species plausible at the configured location and
week of the year (75 species at the 41° N test location in mid-December). A summer migrant
played in December will be discarded by design, not by a fault. Pick
residents and winter birds for winter tests, or relax `rangefilter.threshold`
in BirdNET-Go's settings while testing.

## 3. Simulated detections

Simulated detections go to the controller's own store and appear only on the
simulated painting (`:8093`, or `display/?channel=sim`).

```bash
scripts/bp sim add cardinal                         # one detection now
scripts/bp sim add robin "blue jay" --at -2h         # two birds, two hours ago (simulated time)
scripts/bp sim add cardinal --count 5 --spacing 10m  # repeats: still one cardinal on the painting
scripts/bp sim add "snowy owl"                      # a rare visitor
scripts/bp sim add "harris's sparrow"               # no artwork: counted and archived, not painted
scripts/bp sim add cardinal --at 2026-12-21T07:15:00-06:00
scripts/bp sim populate --species 10                # a plausible week so far (rarity-weighted)
scripts/bp sim populate --no-rare --seed 4          # reproducible, common birds only
scripts/bp sim painting                             # what the current painting contains
```

Each `add` reports whether the bird is new to the painting, already on it,
outside the current period, in the simulated future (it appears when the
clock gets there), or without artwork.

### The simulated clock

```bash
scripts/bp sim clock                        # simulated now, speed, period end
scripts/bp sim clock --advance 1d           # jump forward (s, m, h, d, w)
scripts/bp sim clock --next-boundary        # just past the end of this painting's period
scripts/bp sim clock --preset fast-week     # a week in 5 minutes  (×2016)
scripts/bp sim clock --preset fast-day      # a day in 2 minutes   (×720)
scripts/bp sim clock --speed 60             # any speed
scripts/bp sim clock --preset realtime      # back to ×1
scripts/bp sim clock --set 2027-01-04T00:00:00-06:00
```

The clock lives in the controller's database. The host's clock, BirdNET-Go
and the live painting are unaffected.

## 4. The accelerated weekly lifecycle

```bash
scripts/bp sim fast-week
```

This runs the brief's eight steps against the running containers and checks
each one. Watch `display/?channel=sim` while it runs.

| Step | What happens | Checked |
|---|---|---|
| 0 | Simulation wiped; clock set to the coming Monday 00:00; week = 5 min | Clock and period end |
| 1 | The week starts | Painting empty (empty branch) |
| 2 | A Northern Cardinal is detected | Fugleramme re-renders; the cardinal is on the page |
| 3 | An American Robin | Re-render |
| 4 | The cardinal again | Still one cardinal (2 detections), two species |
| 5 | Four more species | Re-render; six species |
| 6 | The clock passes Monday 00:00 | Simulated now is in the next week |
| 7 | The finished week is archived | Archive with 6 species and an image |
| 8 | The new week begins | Painting empty; frame no longer shows the cardinal |

Result of the local run (Docker on an M2, the same images as BarPi):

```
0. ✓ simulated now 2026-12-21T00:00:00-06:00, week ends 2026-12-28T00:00:00-06:00
1. ✓ Week of Mon 21 Dec 2026: (empty branch)
2. ✓ the sim painting redrew after the cardinal · ✓ the cardinal is on the sim painting
3. ✓ the sim painting redrew after the robin
4. ✓ still one cardinal (2 detections), two species
5. ✓ the sim painting redrew after four more birds · ✓ 6 species
6. ✓ simulated now 2026-12-28T00:00:04-06:00
7. ✓ archived 'Week of Mon 21 Dec 2026' with 6 species · ✓ image: /api/v1/sim/history/1/image
8. ✓ Week of Mon 28 Dec 2026: (empty branch) · ✓ the sim painting is back to an empty branch
✓ the weekly lifecycle works end to end
```

The archived image is Fugleramme's 1800 × 1080 full-colour collage of that
week.

```bash
scripts/bp sim history                      # archived weeks with image links
```

## 5. Resetting

| Command | Effect |
|---|---|
| `scripts/bp sim reset` | Archive the current simulated painting now and start a fresh one (to the same calendar boundary) |
| `scripts/bp sim wipe` | Delete all simulated detections, sim archives and the sim clock. Nothing else is touched |
| `scripts/bp audio stop` | Stop playback and clear the queue |
| `./deploy.sh up` (without `--dev`) | Remove the test rig's containers; recordings stay in `data/birdsim` |
| `rm -rf data/fugleramme-sim data/birdsim` | Forget the sim painter's settings and the downloaded recordings (with the rig stopped) |

`POST /api/v1/live/reset` (or the same for `sim`) resets a painting through
the API. The live painting's archives and BirdNET-Go's history are never
touched by any of the `sim` commands.

## 6. Automated tests

These need no Docker and no network. Python 3.13+ is required:

```bash
cd painting-controller && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q
cd birdsim && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q
```

* Controller (38 tests): period boundaries including daylight-saving weeks
  (167 h / 169 h) and skipped midnights; the eight lifecycle steps; restarts,
  long downtime, detector outages postponing the archive, missing images,
  crash idempotency, manual and rolling resets, and the clock never jumping.
  Also the facade against a fake BirdNET-Go: calendar clipping, partial days,
  false positives, minimum confidence, passthrough with ETags, login
  redirects, and real-time versus simulated-time stamps.
* birdsim (9 tests): licence filtering, library, scenarios, verification.
