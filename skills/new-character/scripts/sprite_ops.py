import math

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

CANVAS = 1024
PX = 6
OUTLINE = (10, 4, 3, 255)
ARC = (38, 20, 14, 255)
DARK = 90

Box = tuple[int, int, int, int]
Cell = tuple[int, int]


def _rgba(img: Image.Image) -> np.ndarray:
    return np.array(img.convert("RGBA"))


def _dark(a: np.ndarray) -> np.ndarray:
    return (a[..., :3].mean(axis=2) < DARK) & (a[..., 3] > 128)


def find_pupils(img: Image.Image) -> list[np.ndarray]:
    a = _rgba(img)
    rows = np.nonzero((a[..., 3] > 128).any(axis=1))[0]
    dark = _dark(a)
    dark[int(rows.min() + (rows.max() - rows.min()) * 0.6) + 1 :] = False
    lab, n = ndimage.label(dark)
    boxes = ndimage.find_objects(lab)
    areas = ndimage.sum(dark, lab, range(1, n + 1))
    silhouette = (a[..., 3] > 128).sum()
    blobs = []
    for i, (sl, area) in enumerate(zip(boxes, areas, strict=True), start=1):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if 100 <= area < 0.02 * silhouette and area / (h * w) > 0.55 and 0.4 < w / h < 2.5:
            cy, cx = ndimage.center_of_mass(lab == i)
            blobs.append((i, area, cx, cy, w, h))
    pairs = []
    for p, (i, ai, xi, yi, wi, hi) in enumerate(blobs):
        for j, aj, xj, yj, wj, hj in blobs[p + 1 :]:
            side_by_side = abs(xi - xj) > 1.5 * max(wi, wj)
            level = abs(yi - yj) <= max(hi, hj)
            if side_by_side and level and min(ai, aj) >= 0.5 * max(ai, aj):
                pairs.append((min(ai, aj), xi < xj, i, j))
    if not pairs:
        raise ValueError("no pair of compact dark blobs found for the pupils")
    _, i_is_left, i, j = max(pairs)
    left, right = (i, j) if i_is_left else (j, i)
    return [lab == left, lab == right]


def paste_changes(
    img: Image.Image, edit: Image.Image, box: Box, threshold: int = 60
) -> Image.Image:
    a, e = _rgba(img), _rgba(edit)
    x0, y0, x1, y1 = box
    changed = np.zeros(a.shape[:2], bool)
    changed[y0:y1, x0:x1] = (
        np.abs(a[y0:y1, x0:x1].astype(int) - e[y0:y1, x0:x1]).max(axis=2) > threshold
    )
    changed = ndimage.binary_opening(changed, iterations=2)
    changed = ndimage.binary_fill_holes(ndimage.binary_closing(changed, iterations=PX))
    changed = ndimage.binary_dilation(changed, iterations=PX)
    inside = np.zeros_like(changed)
    inside[y0:y1, x0:x1] = True
    changed &= inside
    a[changed] = e[changed]
    return Image.fromarray(a)


def blink(img: Image.Image) -> Image.Image:
    a = _rgba(img)
    pupils = find_pupils(img)
    keep = protect = _dark(a) & ~(pupils[0] | pupils[1])
    for pupil in pupils:
        cover = ndimage.binary_dilation(pupil, iterations=8) & ~keep & (a[..., 3] > 0)
        halo = ndimage.binary_dilation(pupil, iterations=16) & ~cover & ~keep & (a[..., 3] > 0)
        white = a[halo & (a[..., :3].mean(axis=2) > 190)][:, :3]
        if len(white):
            a[cover, :3] = np.median(white, axis=0).astype(np.uint8)
        ys, xs = np.nonzero(pupil)
        cy = (ys.min() + ys.max()) // 2 // PX * PX
        left, right = (xs.min() - PX) // PX * PX, (xs.max() + PX) // PX * PX
        for x in range(left, right, PX):
            edge = min(x - left, right - PX - x) < 2 * PX
            y = cy + (PX if edge else 0)
            free = ~protect[y : y + 2 * PX, x : x + PX]
            a[y : y + 2 * PX, x : x + PX][free] = ARC
    return Image.fromarray(a)


def bend_tail(
    img: Image.Image, tail: np.ndarray, pivot: tuple[int, int], angle: float
) -> Image.Image:
    a = _rgba(img)
    tail = np.asarray(tail, bool)
    h, w = tail.shape
    px, py = pivot
    yy, xx = np.mgrid[0:h, 0:w]
    dx, dy = xx - px, yy - py
    dist = np.hypot(dx, dy)
    reach = dist[tail].max()
    theta = math.radians(angle) * np.clip(dist / max(reach, 1e-9), 0, 1)
    sx = np.rint(px + dx * np.cos(theta) + dy * np.sin(theta)).astype(int)
    sy = np.rint(py - dx * np.sin(theta) + dy * np.cos(theta)).astype(int)
    inside = (sx >= 0) & (sx < w) & (sy >= 0) & (sy < h)
    sx, sy = np.where(inside, sx, 0), np.where(inside, sy, 0)
    bent = inside & tail[sy, sx]
    uncovered = tail & ~bent
    cx = np.nonzero(tail)[1]
    centre = (cx.min() + cx.max()) / 2
    body_side = xx > centre if px >= centre else xx < centre
    out = a.copy()
    out[uncovered] = 0
    solid = ~tail & (a[..., 3] > 0)
    if solid.any():
        _, (iy, ix) = ndimage.distance_transform_edt(~solid, return_indices=True)
        fill = uncovered & body_side
        out[fill] = a[iy[fill], ix[fill]]
    out[bent] = a[sy[bent], sx[bent]]
    return Image.fromarray(out)


def fit_like(master: Image.Image, base: Image.Image, box: int) -> Image.Image:
    def clean(img: Image.Image) -> Image.Image:
        a = np.array(img.convert("RGBA").resize((CANVAS, CANVAS), Image.NEAREST))
        a[a[..., 3] < 128] = 0
        return Image.fromarray(a)

    x0, y0, x1, y1 = clean(base).getbbox()
    f = box / max(x1 - x0, y1 - y0)
    ox = (CANVAS - (x1 - x0) * f) / 2 - x0 * f
    oy = CANVAS - 10 - (y1 - y0) * f - y0 * f
    inv = (1 / f, 0, -ox / f, 0, 1 / f, -oy / f)
    return clean(master).transform((CANVAS, CANVAS), Image.AFFINE, inv, resample=Image.NEAREST)


def drift(
    sprite: Image.Image,
    width: int,
    path: tuple[tuple[float, float], tuple[float, float]],
    t: float,
    sway: float = 0,
    opacity: float = 1.0,
) -> Image.Image:
    (x0, y0), (x1, y1) = path
    h = round(sprite.height * width / sprite.width)
    x = x0 + (x1 - x0) * t + sway * math.sin(2 * math.pi * t * 1.5)
    y = y0 + (y1 - y0) * t
    piece = sprite.convert("RGBA").resize((width, h), Image.NEAREST)
    alpha = opacity * min(1.0, 4 * t, 2.5 * (1 - t))
    piece.putalpha(piece.getchannel("A").point(lambda v: int(v * alpha)))
    layer = Image.new("RGBA", (CANVAS, CANVAS))
    layer.alpha_composite(piece, (round(x - width / 2), round(y - h)))
    return layer


POP = (0.2, 0.46, 0.76, 0.94)


def pop_mix(frames: int) -> list[float]:
    grow, full, shrink, small = POP
    mix = []
    for i in range(frames):
        t = i / frames
        if t < grow or t >= small:
            mix.append(0.0)
        elif t < full:
            u = (t - grow) / (full - grow)
            mix.append(0.5 - 0.5 * math.cos(math.pi * u))
        elif t < shrink:
            mix.append(1 + 0.03 * math.sin(2 * math.pi * (t - full) / ((shrink - full) / 2)))
        else:
            u = (t - shrink) / (small - shrink)
            mix.append(1 - u * u * (3 - 2 * u))
    return mix


def outlined(
    draw: ImageDraw.ImageDraw,
    cells: set[Cell],
    x0: int,
    y0: int,
    fill: tuple[int, int, int, int],
    scale: int = PX,
) -> None:
    ring = {(cx + ox, cy + oy) for cx, cy in cells for ox in (-1, 0, 1) for oy in (-1, 0, 1)}
    for colour, group in ((OUTLINE, ring), (fill, cells)):
        for cx, cy in group:
            x, y = x0 + cx * scale, y0 + cy * scale
            draw.rectangle([x, y, x + scale - 1, y + scale - 1], fill=colour)


def fit(master: Image.Image, box: int = 800) -> Image.Image:
    return fit_like(master, master, box)


def shift(img: Image.Image, dy: int) -> Image.Image:
    return img.convert("RGBA").crop((0, dy, img.width, img.height + dy))


def place(symbol: Image.Image, width: float, centre: tuple[float, float]) -> Image.Image:
    w = max(1, round(width))
    h = max(1, round(symbol.height * w / symbol.width))
    layer = Image.new("RGBA", (CANVAS, CANVAS))
    layer.alpha_composite(
        symbol.resize((w, h), Image.Resampling.NEAREST),
        (round(centre[0] - w / 2), round(centre[1] - h / 2)),
    )
    return layer


GLYPHS = {
    "?": (".###.", "#...#", "....#", "..##.", "..#..", ".....", "..#.."),
    "!": ("..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."),
    "z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
}


def bubble(
    glyph: str,
    ink: tuple[int, int, int, int] = (200, 30, 30, 255),
    paper: tuple[int, int, int, int] = (250, 250, 245, 255),
    scale: int = PX,
) -> Image.Image:
    corners = {(0, 0), (8, 0), (0, 8), (8, 8)}
    body = {(x, y) for x in range(9) for y in range(9)} - corners
    tail = {(1, 9), (0, 10)}
    img = Image.new("RGBA", (11 * scale, 13 * scale))
    draw = ImageDraw.Draw(img)
    outlined(draw, body | tail, scale, scale, paper, scale)
    for y, row in enumerate(GLYPHS[glyph]):
        for x, cell in enumerate(row):
            if cell == "#":
                left, top = (x + 3) * scale, (y + 2) * scale
                draw.rectangle([left, top, left + scale - 1, top + scale - 1], fill=ink)
    return img
