# Roadmap and open decisions

## Phases

### Phase 0: Investigation ✅

Read the current BirdNET-Go, Fugleramme and birdnet-go-remote-mic sources and
ran their images. Findings and the feature matrix are in
[upstream-compatibility.md](upstream-compatibility.md). Outcome: no fork and
no custom renderer. One companion service covers calendar periods, archives
and simulation through BirdNET-Go's `/api/v2` contract, which Fugleramme
already uses.

### Phase 1: Compose environment ✅ trial-deployed on BarPi (17 Dec 2026), then removed

* `docker-compose.yml`: BirdNET-Go, Fugleramme and the painting-controller,
  with pinned tags, health checks, persistent `./data`, automatic restart, an
  internal network, `TZ=America/Chicago`, CPU limits, log rotation, no
  privileged containers and no secrets in Git.
* `deploy.sh`: preflight, init, up, down, status, logs, backup, upgrade,
  rollback and metrics.
* A trial deployment on BarPi (with the `--dev` test rig) passed every check
  without disturbing the existing apps. The before and after resource numbers
  are in [deployment.md](deployment.md). It was then removed completely
  (containers, images, build cache, folder).
* **Next deployment:** `git clone` / `git pull` into
  `~/Documents/projects/bird-painting`, production services only.

### Phase 1A: Proof of concept without hardware ✅ validated on BarPi

Run end to end on BarPi, with the Mac as the display:

* Real licensed recordings → RTSP → BirdNET-Go → Fugleramme. At production
  settings, cardinal (0.95), robin (1.00), junco (0.97) and goldfinch (1.00)
  were heard and painted. Three weak recordings were correctly not reported,
  the same ones that missed in the local run. Good recordings of those
  species score 0.96–0.99 (see [testing.md](testing.md)).
* Simulated detections and clock on an isolated channel and painter. The
  eight-step accelerated week passed with an archived 6-species painting, and
  BarPi's own clock was unchanged.
* Virtual e-ink frame on the Mac at `http://barpi:8092/display/`, showing
  Fugleramme's own 6-colour panel frames.

### Phase 2: Outdoor audio (hardware)

Two options, both supported by BirdNET-Go without changes:

| | A. Remote mic (planned) | B. USB mic on BarPi |
|---|---|---|
| Hardware | Pi Zero 2 W + USB or I²S mic, outdoors (weatherproof enclosure, power) | USB mic on a cable to the outside |
| Software | `birdnet-go-remote-mic` (Apache 2.0) serving `rtsp://micpi:8554/garden` | Uncomment `/dev/snd` in Compose; pick the card in BirdNET-Go |
| Change here | Add the stream in BirdNET-Go's settings; remove the test stream | One Compose line |
| Trade-off | Mic can sit where the birds are; Wi-Fi drops are handled by BirdNET-Go's reconnect back-off (seen working in tests) | Fewer moving parts, but BarPi's location decides what it hears |

Before buying, `birdnet-go-remote-mic` can be tried on BarPi or the Mac with
its `file:` device (it loops recordings over RTSP) to check its stream format
with BirdNET-Go. The test rig's mediamtx already proves the RTSP path itself.

Exit criteria: a week of real detections with a plausible species list. If
false positives get through, tune the threshold and false-positive filter.

### Phase 3: Weekly live painting and archive

* ~~Switch the live painting from rolling 7 days to the calendar week~~:
  the calendar week is the default from the first deployment (see
  [architecture.md](architecture.md#calendar-weeks-the-default-and-the-rolling-alternative)).
* Let the first real Monday archive happen and check it.
* A small gallery page for past weeks on the controller (the API already
  exists: `/api/v1/live/history`). Build it only if browsing archives turns out
  to be wanted.

### Phase 4: The physical frame (Pi Zero display)

The split is **processing on BarPi, display on a Raspberry Pi Zero**. BarPi
listens, identifies and paints; the Pi Zero only shows the finished picture.
Until the Pi Zero exists, the Mac's browser does the same job through
`http://barpi:8092/display/`.

The display contract is Fugleramme's `/frame.png`. It is already 6-colour,
already dithered for Spectra 6, sized for the panel (`PANEL_SIZE`), and served
with an ETag. A client needs no image processing:

1. Every few minutes, `GET http://barpi:8091/frame.png` with `If-None-Match`.
2. On `304`, do nothing. The panel keeps its image with no power and no
   refresh.
3. On `200`, push the image to the panel (rotated by the
   `Fugleramme-Rotation` header if set) and remember the ETag.
4. If BarPi is unreachable, keep the current picture.

The virtual display follows exactly these steps, so the behaviour seen on the
Mac carries over. **Fugleramme already ships this client:**
`examples/inky/` in its repository (`main.py`, `config.py`, `install.sh`) runs
on a Pi that does not run Fugleramme. It polls `/frame.png` with the ETag,
keeps the picture when the frame is unreachable, and forwards the panel's
buttons to `/press`. It targets Pimoroni's Inky Impression panels. So the Pi
Zero needs no code from this project, only that example installed and
pointed at `http://barpi:8091`.

1. Pick the panel. Use the virtual display's size presets to compare 7.3" and
   13.3" layouts on the Mac first.
2. Set `PANEL_SIZE` (or the panel size in Fugleramme's admin) to match.
3. Pi Zero: Raspberry Pi OS Lite, Wi-Fi with Tailscale (so `barpi` resolves),
   then Fugleramme's `examples/inky/install.sh`, with its frame URL set to
   `http://barpi:8091`.

(For ESP32-based frames instead of a Pi Zero, the community repository
`fugleramme/clients` already has firmware that uses `/frame.e6`.)

### Phase 5: Upstream contributions

Proposals to Fugleramme, in order of value (details in
[upstream-compatibility.md](upstream-compatibility.md#upstream-contribution-candidates)):
stable placement of birds already on the page, a calendar lookback option,
and a period/snapshot hook. Each would shrink the controller; none blocks
anything here.

## Decisions that need your input

Settled: **the look of the painting** is Fugleramme's own collage, filling
over a **calendar week** (empty on Monday 00:00, archived when the next week
begins), from the first deployment. A shared-branch scene was mocked up (17 Dec 2026,
[`mockups/branch/`](../mockups/branch/README.md)) and set aside: it would need
per-species artwork without perches and a plan for busy weeks.

1. ~~Station location~~: set in BarPi's `.env` (two decimals), not in Git.
2. **Where the test rig lives.** The production deployment on BarPi will
   not include the test rig. Testing can run on the Mac against a local copy
   of the stack (as in the first local run). Alternatively, the test rig can
   be split out of this repository.
3. ~~When the live painting becomes a calendar week~~: from the first
   deployment.
4. **Test audio in the real history.** Recordings played by the test rig
   become genuine detections in BirdNET-Go's database (tagged with source
   "Simulated garden"). Options: (a) accept it before the real mic exists and
   delete them in BirdNET-Go's UI later; (b) once the real mic is in, run a
   second BirdNET-Go for the test rig with its own data (about 260 MiB RAM
   more); (c) stop audio tests on BarPi once the mic is in and use the Mac for
   them.
5. **Microphone.** Remote Pi Zero 2 W mic (planned) or USB mic on BarPi?
6. **Panel for the Pi Zero.** 7.3" or 13.3" Spectra 6 (or another size
   Fugleramme supports). This sets `PANEL_SIZE`, the Pi Zero's driver and the
   hardware purchase.
7. **Fugleramme admin password.** Its admin page is open to the LAN and
   tailnet by default. Set `FUGLERAMME_ADMIN_PASSWORD` before the first start
   if that is not acceptable.
8. **Memory limits on BarPi.** They are ignored because the kernel has the
   memory cgroup disabled. Enabling it needs a `cmdline.txt` edit and a reboot
   of BarPi, which restarts the other apps. Leave as is (recommended; usage is
   small), or schedule it?
9. **BirdNET-Go's outbound calls.** Hourly weather from yr.no and bird images
   are on by default. Keep them, or turn them off in its settings?
10. **Archive retention.** Weekly archives are about 1.5 MB each (roughly
    80 MB a year). Keep everything (default), or prune after N weeks?
11. **Detection threshold.** 0.8 (Fugleramme's recommendation) favours a
    clean painting over catching every bird. Keep it, or lower it once real
    data shows what is being missed?
12. **Where this repository lives.** It is a local Git repository with nothing
    committed yet. Should it be pushed somewhere, such as a private GitHub
    repository, to deploy from?
