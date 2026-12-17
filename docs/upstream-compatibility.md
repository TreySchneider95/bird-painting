# Upstream investigation and feature compatibility

These findings come from reading the current sources and running the
published images (BirdNET-Go `20261122`, Fugleramme `1.1.0`). Nothing here is
assumed from documentation alone. Everything the controller relies on was
exercised end to end in the local Docker run described in
[testing.md](testing.md).

## The upstream projects

| | BirdNET-Go | Fugleramme | birdnet-go-remote-mic |
|---|---|---|---|
| Repository | github.com/tphakala/birdnet-go | github.com/arnegiacomo/fugleramme | github.com/tphakala/birdnet-go-remote-mic |
| Licence | CC BY-NC-SA 4.0 (personal, non-commercial use is fine) | MIT | Apache 2.0 |
| Image | `ghcr.io/tphakala/birdnet-go:<date tag>`, arm64 | `ghcr.io/arnegiacomo/fugleramme:<semver>`, arm64 | none: Go binaries for Linux arm64, arm and amd64 |
| Health | built-in `HEALTHCHECK` | built-in, `GET /health` | – |
| State | `/config/config.yaml`, `/data/birdnet.db`, clips | `/data` (settings, cache), runs as uid 1000 | – |
| Role here | Hears and identifies | Paints | Future outdoor mic (Pi Zero 2 W), Phase 2 |

### BirdNET-Go, what matters here

* **Audio input.** A sound card or `realtime.rtsp.streams` (types rtsp, http,
  hls, rtmp, udp). Local files are **not** accepted as a stream, and the old
  `file analysis` command has been removed. That is why the test rig plays
  recordings into an RTSP server rather than pointing BirdNET-Go at files.
* **Read API** (`/api/v2`). These endpoints are used:
  * `analytics/species/summary?start_date&end_date&limit`: whole local dates
    only. It returns scientific and common name, count, first and last heard,
    confidence and thumbnail.
  * `detections/recent?limit`: capped at 1000. Each row has RFC 3339
    timestamps and a `verified` flag (`false_positive` rows are excluded by
    the controller).
  * Also `health`, `ping`, `species/*`, `settings/locales`, `auth/login`.
* **No write API for detections.** Nothing creates detections from outside.
  This rules out injecting simulated detections without writing to its
  database directly, which the project brief forbids, so simulated
  detections live in the controller instead.
* **Detection filters.** `threshold` (0.8 here), the range filter (location
  and week of year; 75 species passed at the 41° N test location in December), and the
  false-positive filter. At level 2 (moderate) a species must be detected in
  3 of the overlapping 3-second windows. In testing this discarded several
  0.81–0.89 candidates from the sample soundscape, which is the intended
  behaviour for a quiet painting.
* **Sample audio.** The repository's `soundscape.wav` contains Black-capped
  Chickadee, House Finch, Blue Jay, Dark-eyed Junco and American Goldfinch.
  The test rig pins it to a commit.
* **Outbound calls by default.** It fetches weather from yr.no hourly (using
  the station location) and bird images from its image provider. Both can be
  turned off in its settings if wanted.

### Fugleramme, what matters here

* **Reads BirdNET-Go's `/api/v2` and nothing else.** The detector base URL may
  include a path (`base_url.rstrip("/") + "/api/v2"`). This is the extension
  point the controller uses.
* **Settings** are seeded by `FUGLERAMME_<FIELD>` environment variables only
  until the first Save in its admin page. After that the saved settings win.
* **Lookback** is a rolling number of hours (0.25–720), `-1` (since local
  midnight) or `0` (all time). There is **no calendar week**.
* **Frames for e-ink panels already exist:**
  * `/frame.png`: 6-colour, dithered, panel-native size (enabled by the
    "external panel" setting and its size, e.g. 7.3").
  * `/frame.e6`: raw packed pixels for Seeed EE02 (13.3"), EE04 (7.3") and
    Bigme 7.5" panels, with a 20-byte header and a CRC.
  * `/collage.png`: full colour. It uses ETags and answers 304 when
    unchanged, keeps serving the last page during a detector outage, and
    returns 503 only if it has never rendered.
  * `/state` (a change token), `/info` (the birds on the page) and `/press`
    (a button on the frame).
  * Firmware for ESP32-based frames lives in the community repository
    `fugleramme/clients`.
* **An empty window paints an empty branch** (from its `perches/` artwork).
  This is the "week starts empty" picture, so no custom renderer is needed.
* **A species without a plate is omitted** from the painting.
* **The collage is repacked** whenever the species set changes, so there is no
  persistent placement.
* **Caching.** It re-reads the detector at most every few seconds, holds a
  rendered page while the newest detection is unchanged, and never polls
  faster than its configured `poll_seconds`.

## Feature compatibility matrix

**Legend.** ✅ native: works as shipped. ⚙️ configuration: an upstream setting
or environment variable. 🧩 companion: done by `painting-controller` or
`birdsim` through upstream's documented API. ⬆️ upstream candidate: would
need an upstream change. ❌ not available.

| Requirement | BirdNET-Go | Fugleramme | How it is met here |
|---|---|---|---|
| Identify birds from outdoor audio | ✅ | – | BirdNET-Go, RTSP input |
| Networked outdoor mic | ✅ RTSP streams | – | ⚙️ `realtime.rtsp.streams`; Phase 2 mic via birdnet-go-remote-mic |
| Local species list for the location and season | ✅ range filter | – | ⚙️ latitude and longitude seeded from `.env` |
| Paint the detected birds | – | ✅ | Fugleramme |
| Each bird once, however often it is heard | – | ✅ groups by species | Verified in the fast-week test (step 4) |
| Empty branch when nothing is heard | – | ✅ `perches/` | Verified at the start of each simulated week |
| Rolling "last 7 days" painting | – | ✅ lookback 168 h | ⚙️ available; not the default |
| **Calendar week, Monday 00:00 boundary** | ❌ (date filters only) | ❌ (rolling hours only) | 🧩 controller facade `/live`, lookback 0 (the default) |
| Daily / monthly / yearly / manual periods | ❌ | ❌ (daily via `-1` only) | 🧩 `PERIOD_MODE` |
| **Archive each finished week** | ❌ | ❌ | 🧩 controller (species list + `/collage.png`) |
| Browse past weeks | ❌ | ❌ | 🧩 `GET /api/v1/<channel>/history` (a gallery UI is Phase 3) |
| **Simulated detections, kept out of the real database** | ❌ no write API | – | 🧩 controller `sim` channel and its own SQLite |
| **Simulated clock, host clock untouched** | ❌ | ❌ | 🧩 controller `SimClock` and rebasing |
| Feed real recorded birdsong to the detector | ⚙️ RTSP stream | – | 🧩 `birdsim` → mediamtx → BirdNET-Go |
| Verify that a recording was heard | ✅ `detections/recent` | – | 🧩 `birdsim` verifier, `bp audio play --wait` |
| 6-colour image for a Spectra 6 panel | – | ✅ `/frame.png` | Used as is |
| Raw panel buffer for ESP32 frames | – | ✅ `/frame.e6` | Used as is (Phase 4) |
| Refresh only when the painting changed | – | ✅ ETag / `/state` | Used as is, by the virtual display too |
| Keep the last image during an outage | – | ✅ | Plus `localStorage` in the virtual display |
| Virtual e-ink display on the Mac | – | ✅ kiosk at `/` (full colour) | 🧩 `/display/` adds the panel palette, size and rotation |
| Species without artwork | – | ✅ omitted gracefully | Counted and archived by the controller |
| **Stable bird placement across the week** | – | ❌ repacks on change | ⬆️ upstream candidate (below) |
| Birds sharing one branch | – | ❌ plates collage once birds arrive | Decided against (17 Dec 2026): Fugleramme's collage is the look. Mock-up in [`mockups/branch/`](../mockups/branch/README.md) |
| Health checks | ✅ | ✅ | ⚙️ plus controller and birdsim checks in Compose |
| Pinned versions, upgrade and rollback | ✅ date tags | ✅ semver tags | ⚙️ `.env` tags; `deploy.sh upgrade` and `rollback` |

## What was deliberately *not* built

* **No fork of either application.** Everything above works through
  published images, documented settings and the `/api/v2` contract.
* **No custom renderer.** Fugleramme already paints, dithers for Spectra 6
  and serves panel-native frames. The virtual display only previews what a
  panel would show. A shared-branch scene (every bird on one branch) was
  mocked up and set aside: each cut-out carries its own perch, so it would
  need per-species art work, and the collage already tells the week's story.
* **No writes to BirdNET-Go's database.** Simulated data has its own store.
* **No separate e-ink protocol.** `/frame.png` and `/frame.e6` with ETags
  already are one.

## Upstream contribution candidates

These would remove the remaining gaps. Each is worth proposing upstream
rather than maintaining locally.

1. **Fugleramme: stable placement.** Keep the positions of birds already
   on the page and place only newcomers in the free space (or a seeded,
   deterministic layout per period). Today the whole page is repacked.
2. **Fugleramme: calendar lookback.** Add "since `<weekday>` 00:00" (and
   "since the 1st") as lookback options. With that, the `/live` facade would
   no longer be needed on the real data path. Archiving would still need the
   controller, or a small hook in Fugleramme.
3. **Fugleramme: a period or archive hook.** An endpoint or setting to
   snapshot the page at a boundary would let the controller drop its
   boundary logic for the live channel.

Until any of these land, the controller covers them without touching
upstream code, and each can be removed independently if it does.
