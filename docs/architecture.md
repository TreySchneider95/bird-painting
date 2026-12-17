# Architecture

The Living Bird Painting listens to the garden, identifies birds with
**BirdNET-Go**, and paints the ones it hears with **Fugleramme**. Each painting
covers a calendar period (by default a week starting Monday 00:00 local time).
At the end of the period the painting is archived and a new one starts from an
empty branch.

Both upstream applications run **unmodified, from their published images**.
The extra behaviour lives in one small companion service, the
**painting-controller**. It also isolates the simulated test data.

## The pieces

```mermaid
flowchart LR
  subgraph barpi["BarPi (Docker Compose project: bird-painting)"]
    direction LR
    bng["birdnet-go :8090<br/>(upstream, unmodified)"]
    fr["fugleramme :8091<br/>(upstream, unmodified)"]
    pc["painting-controller :8092<br/>(this repo)"]
    subgraph dev["profile: dev (Phase 1A test rig)"]
      mtx["mediamtx :8554<br/>(RTSP server)"]
      bs["birdsim :8094<br/>(real recordings → RTSP)"]
      frs["fugleramme-sim :8093<br/>(second, isolated instance)"]
    end
  end
  mic(["outdoor mic<br/>(Phase 2)"]) -. RTSP .-> bng
  bs -- Opus over RTSP --> mtx -- RTSP --> bng
  bng -- "/api/v2" --> pc
  pc -- "/live/api/v2 (this week)" --> fr
  pc -- "/sim/api/v2" --> frs
  fr -- "frame.png / collage.png" --> pc
  frs -- "frame.png / collage.png" --> pc
  pc -- "/display/" --> mac(["Mac browser<br/>virtual e-ink frame"])
  fr -- "/frame.png (ETag)" --> frame(["Pi Zero + e-ink panel<br/>(Phase 4)"])
```

| Service | Image | Port | Why it exists |
|---|---|---|---|
| `birdnet-go` | `ghcr.io/tphakala/birdnet-go` (pinned tag) | 8090 | Listens and identifies. Owns the real detection database. |
| `fugleramme` | `ghcr.io/arnegiacomo/fugleramme` (pinned tag) | 8091 | Paints the birds BirdNET-Go reports. Already serves e-ink-ready frames (`/frame.png`, `/frame.e6`). |
| `painting-controller` | built from `painting-controller/` | 8092 | Calendar periods, weekly archives, simulated detections and clock, virtual display. Neither upstream does these (see [upstream-compatibility.md](upstream-compatibility.md)). |
| `mediamtx` *(dev)* | `bluenviron/mediamtx` (pinned tag) | 8554 | RTSP server, so simulated audio enters BirdNET-Go the same way a networked mic will. |
| `birdsim` *(dev)* | built from `birdsim/` | 8094 | Plays licensed recordings of real birdsong into that RTSP stream and checks whether BirdNET-Go heard them. |
| `fugleramme-sim` *(dev)* | same Fugleramme image | 8093 | A second, separate Fugleramme that paints only simulated detections, so test birds never reach the real painting. |

Everything except the dev profile is what runs day to day. The dev profile is
the Phase 1A test rig. Start it with `./deploy.sh up --dev`, and stop it again
with a plain `./deploy.sh up`, which removes orphans.

## How the controller extends Fugleramme without a fork

Fugleramme reads BirdNET-Go only through BirdNET-Go's HTTP API (`/api/v2`).
Its detector address may include a path: it calls
`<detector>/api/v2/analytics/species/summary` and `<detector>/api/v2/detections/recent`.
So the controller serves the same API shape under a path prefix per
**channel**:

```
http://painting-controller:8080/live/api/v2/...   real detections, clipped to the current period
http://painting-controller:8080/sim/api/v2/...    simulated detections, simulated clock
```

* `analytics/species/summary` and `detections/recent` are answered from the
  channel's source and clipped to the channel's **current painting period**.
  Fugleramme points at the facade with lookback **0 (all time)**, so the
  period alone decides what is painted.
* `health` and `ping` are answered locally.
* Every other `/api/v2` call (species names, locales, dictionaries, login) is
  **passed through to BirdNET-Go unchanged**, so Fugleramme's names and
  translations keep working.

Neither upstream application needs a patch, and either can be upgraded
independently.

## Painting periods

| Mode | A painting covers | Boundary |
|---|---|---|
| `weekly` (default) | one calendar week | `WEEK_START` 00:00 local (default Monday) |
| `daily` / `monthly` / `yearly` | one calendar day / month / year | local midnight at the start |
| `all_time` | everything since the first period opened | none |
| `manual` | from one manual reset to the next | `POST /api/v1/<channel>/reset` |
| `rolling` | the last `ROLLING_HOURS` | none (a sliding window like Fugleramme's own) |

Boundaries are computed from local **dates** in `TZ` (America/Chicago), so
daylight-saving changes are handled correctly. The week containing a DST
change is 167 or 169 hours long, and no birds are lost or counted twice.
Midnights that do not exist in some zones are covered by tests too.

A manual reset in a calendar mode archives what is there and starts a fresh
painting that runs to the **same** calendar boundary. A reset on Wednesday
gives an empty branch until Monday, then the normal weekly cycle continues.

## The weekly lifecycle

Each channel runs a loop. The live channel ticks every 30 s; the sim channel
ticks every second because its clock can run fast. When the channel's clock
passes the period's end:

1. **Settle**: wait 8 s so detections at the boundary are in BirdNET-Go's
   database and Fugleramme's last refresh has happened.
2. **Capture**: record the period's species list (with counts and first and
   last heard), and fetch Fugleramme's full-colour `/collage.png` as the
   archive image, along with its SHA-256.
3. **Store**: write the archive (`data/painting-controller/archives/<channel>/<date>_<mode>_<id>.png`
   plus a row in the controller's SQLite).
4. **Open** the period that contains *now*. Fugleramme's next poll sees an
   empty window and draws its empty branch.

Failure behaviour:

* **Idempotent per period.** A crash between steps re-runs the archive once;
  it never makes duplicates.
* **Detector outage.** If BirdNET-Go cannot be read at the boundary, the
  boundary is postponed until it can, so the species list is never empty
  because of an outage.
* **No image.** If Fugleramme cannot render, the archive keeps the species
  list and records `image_error`.
* **Downtime across several boundaries.** The finished period is archived
  once and the period containing now is opened; the weeks in between, when
  nothing ran, are skipped with a warning.

Archives are listed at `GET /api/v1/<channel>/history`, and each image is
served with an ETag at `/api/v1/<channel>/history/<id>/image`.

## Simulated detections and the simulated clock

The `sim` channel never touches BirdNET-Go's database or the host clock.

* **Detections** are rows in the controller's own SQLite
  (`data/painting-controller/controller.db`, table `sim_detections`), added
  through `POST /api/v1/sim/detections` or `bp sim add`.
* **The clock** is `anchor_sim + (real_now − anchor_real) × speed`, persisted in
  the same database. It can be set, advanced (forward only), sped up (up to
  ×1,000,000) or reset. Changing speed re-anchors it, so simulated time never
  jumps. `fast-week` runs a week in 5 minutes.
* **Rebasing.** Fugleramme judges "new" and "recent" against its own wall
  clock, so as rows go out through `/sim/api/v2` their timestamps are shifted
  by the clock's lead. A detection three simulated hours old is presented as
  three real hours old. The controller's own API and archives keep
  **simulated** time, so they agree with period labels such as
  "Week of Mon 21 Dec 2026".
* **A separate painter.** `fugleramme-sim` has its own `/data` and reads only
  `/sim`. Wiping the simulation (`bp sim wipe`) deletes simulated detections,
  sim archives and the sim clock, and nothing else.

## The virtual e-ink display

`http://<host>:8092/display/` lets a browser (the Mac) stand in for the frame:

* It polls Fugleramme's panel image `/frame.png` (6-colour, panel-native,
  already dithered) or the full-colour `/collage.png`, through the controller,
  with `If-None-Match`. An unchanged painting costs a 304 and no redraw, the
  same contract a real frame uses.
* It reproduces a Spectra 6 panel: palette (ideal or muted), Floyd–Steinberg
  quantisation for the full-colour source, panel size presets, orientation,
  Fugleramme's rotation header, and an optional refresh flash.
* The last good image is kept in `localStorage`, so the display survives
  outages and reloads, just as a real frame holds its last image.

Keys: **F** fullscreen, **S** settings. `?channel=sim` or `?channel=live`
picks the painting.

## Calendar weeks (the default) and the rolling alternative

The live painting is a **calendar week**: it starts empty on Monday 00:00
(America/Chicago), fills as birds are heard, and is archived when the next
week begins. Fugleramme reads the controller's `/live` facade with lookback
**All time** (`0`), so the controller's period alone decides what is painted.
The defaults in `.env.example` and `docker-compose.yml` set this up:

* `LIVE_CHANNEL_ENABLED=true`, `PERIOD_MODE=weekly`, `WEEK_START=monday`
* `FUGLERAMME_DETECTOR_URL=http://painting-controller:8080/live`,
  `FUGLERAMME_LOOKBACK_HOURS=0`, collage mode
* `PERCH_REGIONS=north-america`: an empty week starts on Fugleramme's jack
  pine bough rather than a perch from another continent

Check it with `GET http://barpi:8092/api/v1/live/painting`, which shows the
current week and its birds.

`PERIOD_MODE` can also be `daily`, `monthly`, `yearly`, `all_time`, `manual`
or `rolling` (see the table above). Change it in `.env`, then
`./deploy.sh up`.

### Rolling window instead of calendar weeks

To have Fugleramme read BirdNET-Go directly with a sliding 7 days (no Monday
reset, no archives), set its **detector URL** to `http://birdnet-go:8080` and
**lookback** to **Last week** in its admin page (`http://barpi:8091/admin`),
then Save. Set them back to `http://painting-controller:8080/live` and
**All time** to return. The `FUGLERAMME_*` variables in `.env` only seed a
fresh install; after the first Save, the admin page wins. No data is lost
either way, because the controller never writes to BirdNET-Go's database.

## Known limitations (from upstream behaviour, by design not patched)

* **Placement is not persistent.** Fugleramme repacks the whole collage when
  the species set changes, so a bird can move when another arrives. Stable
  or incremental placement would need a change in Fugleramme; it is listed
  as an upstream contribution candidate in
  [upstream-compatibility.md](upstream-compatibility.md).
* **The painting depends on the controller.** Fugleramme reads detections
  through `/live`, so while the controller is down the page is not updated
  (the panel keeps showing its last frame). Compose restarts it, and
  Fugleramme starts only once the controller reports healthy.
* **Species without artwork are left out.** Fugleramme paints only species
  it has a plate for. Harris's Sparrow is in the catalog to exercise this.
  The controller still counts and archives such species.
* **The archive image is the full-colour collage** at the moment of the
  boundary, not the 6-colour panel frame. The panel frame can be regenerated
  from it; the reverse is not possible.
