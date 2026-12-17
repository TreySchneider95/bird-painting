# Shared-branch mock-up

> **Set aside on 17 Dec 2026.** The painting stays with Fugleramme's own
> collage. This folder is kept as a record of what was tried and why.

A quick look at one idea: on Monday morning there is an empty branch, and each
new species that week lands on it in a fixed spot that it keeps until the week
is archived. Today's newcomer is starred in the key at the foot of the page.

This is a hand-placed mock-up, not a renderer. The positions, erasures and
anchor points for each bird were read off grid sheets by eye.

| File | What it is |
|---|---|
| `overview.png` | Monday morning, Wednesday and Sunday, side by side in full colour and dithered to a 7.3" panel's 6 colours (with Fugleramme's own `render.dither`) |
| `compose.py` | The script that made them (it renders all eight frames, Monday morning to Sunday) |

## Why it was set aside

* Every cut-out comes with its own perch painted in, so each species would
  need an edited version without it (roughly 15–30 minutes each, for the
  60–120 species a year here).
* One branch holds about 12 birds comfortably; a busy May week has 30 or more.
* Cherry blossoms at bird scale look oversized; a better-suited branch would
  have to be chosen or made.
* At 800 × 480 the smallest birds turn to speckle.

## How it was made

- **Art.** All of it comes from Fugleramme 1.1.0's `classic` artwork (CC BY-SA 4.0).
  - The branch is its `perches/cherry-branch` (Köhler's *Medizinal-Pflanzen*, plate 36), rotated 24°.
  - The birds are its cut-outs from Audubon (cardinal, junco, nuthatch), Hines (chickadee), Vieillot (blue jay), von Wright (house sparrow) and Gould (robin).
  - Each bird's own twig was masked out where it stuck past its feet.
- **Paper.** Paper, halo retoning and feathering come from Fugleramme's `render.paper`, called inside its image. Nothing was copied out of it.
- **Running it again** (fonts are macOS Georgia Italic and Arial Unicode, mounted in):

  ```bash
  docker run --rm -e FONT_DIR=/fonts -v <fonts>:/fonts:ro -v <artwork/classic>:/art:ro \
    -v "$PWD/mockups/branch":/scripts:ro -v <out>:/w --entrypoint python \
    ghcr.io/arnegiacomo/fugleramme:1.1.0 -I /scripts/compose.py /art /w/colour   # add --panel for the flat panel paper
  ```

## Attribution

The images here are derivatives of Fugleramme's `classic` artwork, so they are
offered under the same licence,
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). That artwork
is a set of digital restorations of public-domain 19th-century plates. The
sources are:

- **Cherry branch**: Köhler's Medizinal-Pflanzen, plate 36 (Biodiversity Heritage Library, via Wikimedia Commons)
- **Northern Cardinal, Dark-eyed Junco, White-breasted Nuthatch**: John James Audubon, *Birds of America* (plates 159, "Snow Bird", 152)
- **Black-capped Chickadee**: Hines, via Wikimedia Commons
- **Blue Jay**: Vieillot, *Iconographia Zoologica*, Special Collections, University of Amsterdam
- **House Sparrow**: the von Wright brothers, *Svenska Fåglar* (rawpixel edition)
- **American Robin**: John Gould, *Birds of Europe* ("Migratory Ouzel")

Fugleramme itself ([arnegiacomo/fugleramme](https://github.com/arnegiacomo/fugleramme)) is MIT-licensed.
