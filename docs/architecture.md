# Architecture

The Living Bird Painting listens to the garden, identifies birds with
**BirdNET-Go**, and paints the ones it hears with **Fugleramme**. Each painting
covers a calendar period (by default a week starting Monday 00:00 local time).
At the end of the period the painting is archived and a new one starts from an
empty branch.

Both upstream applications run **unmodified, from their published images**.
The extra behaviour lives in one small companion service, the
**painting-controller**.

## The pieces

```mermaid
flowchart LR
  subgraph barpi["BarPi (Docker Compose project: bird-painting)"]
    direction LR
    bng["birdnet-go :8090<br/>(upstream, unmodified)"]
    fr["fugleramme :8091<br/>(upstream, unmodified)"]
    pc["painting-controller :8092<br/>(this repo)"]
  end
  mic(["outdoor mic<br/>(Phase 2)"]) -. RTSP .-> bng
  bng -- "/api/v2" --> pc
  pc -- "/live/api/v2 (this week)" --> fr
  fr -- "collage.png (archive)" --> pc
  pc -- "/display/" --> mac(["Mac browser<br/>virtual e-ink frame"])
  fr -- "/frame.png (ETag)" --> frame(["Pi Zero + 13.3&quot; e-ink panel<br/>(Phase 4)"])
```

| Service | Image | Port | Why it exists |
|---|---|---|---|
| `birdnet-go` | `ghcr.io/tphakala/birdnet-go` (pinned tag) | 8090 | Listens and identifies. Owns the real detection database. |
| `fugleramme` | `ghcr.io/arnegiacomo/fugleramme` (pinned tag) | 8091 | Paints the birds BirdNET-Go reports. Already serves e-ink-ready frames (`/frame.png`, `/frame.e6`). |
| `painting-controller` | built from `painting-controller/` | 8092 | Calendar periods, weekly archives, virtual display. Neither upstream does these (see [upstream-compatibility.md](upstream-compatibility.md)). |

The Phase 1A test rig (an RTSP server, a birdsong player and a simulated
clock with its own Fugleramme) proved the whole chain on BarPi and was then
removed. It is in the Git history (commit `3752f94`) if it is ever needed
again.

## How the controller extends Fugleramme without a fork

Fugleramme reads BirdNET-Go only through BirdNET-Go's HTTP API (`/api/v2`).
Its detector address may include a path: it calls
`<detector>/api/v2/analytics/species/summary` and `<detector>/api/v2/detections/recent`.
So the controller serves the same API shape under a path prefix:

```
http://painting-controller:8080/live/api/v2/...   real detections, clipped to the current period
```

* `analytics/species/summary` and `detections/recent` are answered from
  BirdNET-Go and clipped to the **current painting period**.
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
| `manual` | from one manual reset to the next | `POST /api/v1/live/reset` |
| `rolling` | the last `ROLLING_HOURS` | none (a sliding window like Fugleramme's own) |

Boundaries are computed from local **dates** in `TZ` (America/Chicago), so
daylight-saving changes are handled correctly. The week containing a DST
change is 167 or 169 hours long, and no birds are lost or counted twice.
Midnights that do not exist in some zones are covered by tests too.

A manual reset in a calendar mode archives what is there and starts a fresh
painting that runs to the **same** calendar boundary. A reset on Wednesday
gives an empty branch until Monday, then the normal weekly cycle continues.

## The weekly lifecycle

The controller runs a loop that ticks every 30 s. When the clock passes the
period's end:

1. **Settle**: wait 8 s so detections at the boundary are in BirdNET-Go's
   database and Fugleramme's last refresh has happened.
2. **Capture**: record the period's species list (with counts and first and
   last heard), and fetch Fugleramme's full-colour `/collage.png` as the
   archive image, along with its SHA-256.
3. **Store**: write the archive (`data/painting-controller/archives/live/<date>_<mode>_<id>.png`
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

Archives are listed at `GET /api/v1/live/history`, and each image is
served with an ETag at `/api/v1/live/history/<id>/image`.

## The virtual e-ink display

`http://<host>:8092/display/` lets a browser (the Mac) stand in for the frame
until the Pi Zero exists. It defaults to the 13.3" panel (1600 × 1200):

* It polls Fugleramme's panel image `/frame.png` (6-colour, panel-native,
  already dithered) or the full-colour `/collage.png`, through the controller,
  with `If-None-Match`. An unchanged painting costs a 304 and no redraw, the
  same contract a real frame uses.
* It reproduces a Spectra 6 panel: palette (ideal or muted), Floyd–Steinberg
  quantisation for the full-colour source, panel size presets, orientation,
  Fugleramme's rotation header, and an optional refresh flash.
* The last good image is kept in `localStorage`, so the display survives
  outages and reloads, just as a real frame holds its last image.

Keys: **F** fullscreen, **S** settings.

## Calendar weeks (the default) and the rolling alternative

The live painting is a **calendar week**: it starts empty on Monday 00:00
(America/Chicago), fills as birds are heard, and is archived when the next
week begins. Fugleramme reads the controller's `/live` facade with lookback
**All time** (`0`), so the controller's period alone decides what is painted.
The defaults in `.env.example` and `docker-compose.yml` set this up:

* `PERIOD_MODE=weekly`, `WEEK_START=monday`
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
  it has a plate for. The controller still counts and archives such species.
* **The archive image is the full-colour collage** at the moment of the
  boundary, not the 6-colour panel frame. The panel frame can be regenerated
  from it; the reverse is not possible.
