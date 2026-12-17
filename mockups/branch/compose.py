"""Mock-up: one cherry branch, birds land in fixed spots as the week goes on.

Usage: compose.py <artwork/classic> <out dir> [--debug] [--panel]
Run inside the Fugleramme image to use its paper and halo handling
(render.paper): textured paper for the full-colour page, its flat panel paper
with --panel (for reducing to the panel's 6 colours afterwards).
Coordinates for each bird are in the artwork's own pixels (read off a grid).
"""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ART, OUT = Path(sys.argv[1]), Path(sys.argv[2])
DEBUG = "--debug" in sys.argv
PANEL = "--panel" in sys.argv
FONTS = Path(os.environ.get("FONT_DIR", "/System/Library/Fonts/Supplemental"))
W, H = 1600, 960  # 2x the 7.3" Spectra 6 panel (800 x 480)
try:
    from fugleramme.render.paper import PAD, PANEL_PAPER, TARGET_PAPER, paper_texture, process_sprite
except ImportError:
    process_sprite = None
    PAPER = (241, 236, 224)
else:
    PAPER = PANEL_PAPER if PANEL else TARGET_PAPER
PX_PER_CM = 13.5  # bird length on the page
# The twig's top edge, traced by hand off the grid; the search looks near it.
TWIG = [(0, 470), (170, 525), (300, 600), (470, 680), (600, 700), (700, 722), (800, 745), (900, 765),
        (1000, 777), (1100, 792), (1200, 810), (1300, 830), (1400, 855), (1500, 885), (1600, 915)]

# The branch: cherry, turned so it runs across the page.
BRANCH = dict(file="perches/cherry-branch.webp", angle=24, width=1.04, dy=-125)


@dataclass
class Bird:
    key: str
    common: str
    file: str
    anchor: tuple[int, int]  # where the feet grip, artwork pixels
    length_cm: float
    slot_x: int  # where on the branch, page pixels
    arrives: int  # 0 = Monday ... 6 = Sunday
    erase: list[list[tuple[int, int]]] = field(default_factory=list)  # own perch to remove
    tilt: float = 0.0  # degrees, counter-clockwise, to match the branch
    flip: bool = False
    drop: int = 0  # nudge down onto the twig, page pixels
    hang: bool = False  # hangs under the branch instead of standing on it


BIRDS = [
    Bird("cardinal", "Northern Cardinal", "birds/cardinalis-cardinalis.webp", (185, 805), 22, 965, 0,
         erase=[[(80, 740), (140, 740), (140, 860), (80, 860)], [(232, 760), (300, 760), (300, 815), (232, 830)]],
         tilt=-12),
    Bird("chickadee", "Black-capped Chickadee", "birds/poecile-atricapillus.webp", (372, 330), 13, 150, 1,
         erase=[[(100, 300), (330, 300), (330, 589), (100, 589)], [(330, 345), (594, 345), (594, 589), (330, 589)],
                [(360, 0), (420, 0), (420, 110), (360, 110)]],
         tilt=-25, drop=4),
    Bird("junco", "Dark-eyed Junco", "birds/junco-hyemalis.webp", (560, 615), 15, 1225, 2,
         erase=[[(700, 640), (900, 640), (900, 736), (700, 736)]], tilt=8, drop=6),
    Bird("jay", "Blue Jay", "birds/cyanocitta-cristata-2.webp", (860, 645), 28, 720, 3,
         erase=[[(600, 655), (1000, 655), (1000, 792), (600, 792)]],
         tilt=-6, flip=True, drop=-22),
    Bird("sparrow", "House Sparrow", "birds/passer-domesticus.webp", (235, 625), 16, 1395, 4,
         erase=[[(150, 650), (340, 650), (340, 752), (150, 752)]], tilt=-14, drop=6),
    Bird("robin", "American Robin", "birds/turdus-migratorius.webp", (310, 690), 25, 330, 5,
         erase=[[(0, 700), (819, 700), (819, 1200), (0, 1200)], [(0, 540), (288, 540), (288, 700), (0, 700)], [(470, 60), (819, 60), (819, 470), (580, 470), (470, 300)]],
         tilt=6, drop=4),
    Bird("nuthatch", "White-breasted Nuthatch", "birds/sitta-carolinensis.webp", (930, 655), 14, 560, 6,
         erase=[[(0, 590), (470, 600), (470, 720), (0, 720)], [(1060, 600), (1200, 600), (1200, 720), (1060, 720)]],
         tilt=-12, hang=True),
]

STAR_FONT = ImageFont.truetype(str(FONTS / "Arial Unicode.ttf"), 26)
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def branch_layer():
    im = Image.open(ART / BRANCH["file"]).convert("RGBA").rotate(BRANCH["angle"], expand=True, resample=Image.BICUBIC)
    im = im.crop(im.getbbox())
    s = W * BRANCH["width"] / im.width
    im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    at = ((W - im.width) // 2, H - im.height + BRANCH["dy"])
    layer.paste(im, at, im)
    return layer, im, at


def place(page, sprite, at):
    """Paste a cut-out; inside the Fugleramme image its halo is retoned to the
    page's paper and feathered, exactly as Fugleramme does for its own birds."""
    if process_sprite is None:
        page.paste(sprite, at, sprite)
        return
    corner = (at[0] - PAD, at[1] - PAD)
    proc = process_sprite(sprite, corner, target=PAPER, textured=not PANEL)
    page.paste(proc, corner, proc)


def woody(p):
    r, g, b, a = p
    return a > 200 and 45 <= r <= 175 and 40 <= g <= 160 and b < 95 and r - b > 30 and g - b > 15 and g - r < 22


def traced(x):
    for (x0, y0), (x1, y1) in zip(TWIG, TWIG[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) + BRANCH['dy'] - 40  # traced at dy=40
    return TWIG[-1][1] + BRANCH['dy'] - 40


def perch_y(layer, x, top=True):
    """The twig at x: the bark-coloured run nearest the traced line. Its top
    for a bird standing on it, its middle for one hanging under it."""
    px = layer.load()
    guess = traced(x)
    runs, start = [], None
    for y in range(int(guess) - 45, min(H, int(guess) + 60)):
        if woody(px[x, y]):
            start = y if start is None else start
        elif start is not None:
            runs.append((start, y)); start = None
    runs = [r for r in runs if r[1] - r[0] >= 4]
    if not runs:
        return int(guess)
    a, b = min(runs, key=lambda r: abs(r[0] - guess))
    return a if top else (a + b) // 2


def bird_sprite(b: Bird):
    im = Image.open(ART / b.file).convert("RGBA")
    # Remove the bird's own perch outside its feet, with a soft edge.
    if b.erase:
        mask = Image.new("L", im.size, 255)
        d = ImageDraw.Draw(mask)
        for poly in b.erase:
            d.polygon(poly, fill=0)
        mask = mask.filter(ImageFilter.GaussianBlur(6))
        alpha = Image.composite(im.getchannel("A"), Image.new("L", im.size, 0), mask)
        im.putalpha(alpha)
    ax, ay = b.anchor
    if b.flip:
        im = im.transpose(Image.FLIP_LEFT_RIGHT); ax = im.width - ax
    # Track the anchor through the rotation with a marker channel.
    marker = Image.new("L", im.size, 0); ImageDraw.Draw(marker).ellipse([ax - 3, ay - 3, ax + 3, ay + 3], fill=255)
    im = im.rotate(b.tilt, expand=True, resample=Image.BICUBIC)
    marker = marker.rotate(b.tilt, expand=True)
    box = im.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
    im, marker = im.crop(box), marker.crop(box)
    s = b.length_cm * PX_PER_CM / max(im.size)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    marker = marker.resize(im.size)
    mb = marker.getbbox()
    anchor = ((mb[0] + mb[2]) // 2, (mb[1] + mb[3]) // 2)
    return im, anchor


def scene(day: int, branch, sprites, slots, label_font, title_font):
    if process_sprite is not None and not PANEL:
        page = paper_texture(W, H).convert("RGB")
    else:
        page = Image.new("RGB", (W, H), PAPER)
    branch_layer_, branch_im, branch_at = branch
    place(page, branch_im, branch_at)
    d = ImageDraw.Draw(page)
    here = [b for b in BIRDS if b.arrives <= day]
    for b in sorted(here, key=lambda b: -b.length_cm):  # big birds behind small ones
        im, (ax, ay) = sprites[b.key]
        x, y = slots[b.key]
        place(page, im, (x - ax, y - ay + b.drop))
    d = ImageDraw.Draw(page)
    # A caption along the foot, like a plate's key: who arrived on which day.
    parts = [(f"{DAYS[b.arrives][:3]} ", b.common, b.arrives == day) for b in sorted(here, key=lambda b: b.arrives)]
    widths = [d.textlength(dd, font=label_font) + d.textlength(n, font=label_font) + (30 if new else 0) for dd, n, new in parts]
    gap = 34
    lines, line, used = [], [], 0
    for part, w in zip(parts, widths):  # wrap the key onto as many lines as it needs
        if line and used + gap + w > W - 120:
            lines.append(line); line, used = [], 0
        line.append((part, w)); used += (gap if len(line) > 1 else 0) + w
    if line:
        lines.append(line)
    for row, line in enumerate(lines):
        y = H - 40 - 36 * (len(lines) - row)
        x = (W - (sum(w for _, w in line) + gap * (len(line) - 1))) / 2
        for (dd, n, new), w in line:
            d.text((x, y), dd, font=label_font, fill=(140, 130, 115))
            d.text((x + d.textlength(dd, font=label_font), y), n, font=label_font, fill=(40, 40, 40))
            if new:
                d.text((x + w - 24, y - 4), "★", font=STAR_FONT, fill=(40, 40, 40))
            x += w + gap
    count = len(here)
    when = "Monday morning" if day < 0 else DAYS[day]
    title = f"Week of 21 December · {when} · " + ("an empty branch" if not count else f"{count} bird{'s' * (count != 1)}")
    d.text((40, 30), title, font=title_font, fill=(60, 60, 60))
    if DEBUG:
        for b in here:
            x, y = slots[b.key]
            d.ellipse([x - 5, y - 5, x + 5, y + 5], outline=(255, 0, 0), width=2)
    return page


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    branch = branch_layer()
    slots = {}
    for b in BIRDS:
        y = perch_y(branch[0], b.slot_x, top=not b.hang)
        print(f"{b.key:10} slot x={b.slot_x} perch y={y}")
        slots[b.key] = (b.slot_x, y)
    sprites = {b.key: bird_sprite(b) for b in BIRDS}
    label_font = ImageFont.truetype(str(FONTS / "Georgia Italic.ttf"), 23)
    title_font = ImageFont.truetype(str(FONTS / "Georgia Italic.ttf"), 30)
    scene(-1, branch, sprites, slots, label_font, title_font).save(OUT / "day0-monday-start.png")
    for day in range(7):
        scene(day, branch, sprites, slots, label_font, title_font).save(OUT / f"day{day + 1}-{DAYS[day].lower()}.png")


main()
