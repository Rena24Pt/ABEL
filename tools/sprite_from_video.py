"""Turn frames of a video of the character on a plain light background into a sprite strip.

    matte   cut the character out of every frame (background, enclosed pockets, corner watermark)
    cycle   find the frames that form one seamless loop
    strip   scale the chosen frames to the sprite size and write the strip

Needs numpy, pillow and scipy (run with: uv run --no-project --with numpy --with pillow --with scipy python ...).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

FOUR = ndimage.generate_binary_structure(2, 1)


def matte(rgb: np.ndarray, watermark: tuple[int, int, int, int] | None, footprint: np.ndarray | None = None) -> np.ndarray:
    """RGBA for one frame: the character kept, everything else transparent."""
    rgb = rgb.astype(np.int32)
    lum = rgb.mean(axis=2)
    spread = rgb.max(axis=2) - rgb.min(axis=2)
    border = np.concatenate([lum[0], lum[-1], lum[:, 0], lum[:, -1]])
    bg = float(np.median(border))
    like = (np.abs(lum - bg) <= 10) & (spread <= 10)  # looks like the plain background

    labels, count = ndimage.label(like, FOUR)
    touching = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    background = np.isin(labels, touching[touching > 0])
    # Pockets: background seen through a closed gap (arm and body, between the legs). Flat, the
    # background's colour, and not tiny.
    index = np.arange(1, count + 1)
    area = ndimage.sum(like, labels, index)
    mean = ndimage.mean(lum, labels, index)
    std = ndimage.standard_deviation(lum, labels, index)
    slices = ndimage.find_objects(labels)
    for i in index[(area >= 60) & (np.abs(mean - bg) <= 6) & (std <= 3.5)]:
        if i in touching:
            continue
        # A real gap is fenced by dark outlines. Soft grey shading on the suit can have the
        # background's colour too, but it fades into the suit with no outline around it.
        ys, xs = slices[i - 1]
        ys, xs = slice(max(ys.start - 2, 0), ys.stop + 2), slice(max(xs.start - 2, 0), xs.stop + 2)
        inside = labels[ys, xs] == i
        rim = ndimage.binary_dilation(inside, FOUR, iterations=2) & ~inside
        if (lum[ys, xs][rim] < 110).mean() >= 0.10:
            background[ys, xs] |= inside

    if watermark is not None:
        # A light mark printed over the background in one corner. Where it touches the character
        # (a shoe), its strokes would stay attached: inside the corner box, every light area that
        # reaches the background is background too. Light details enclosed by dark (the shine on a
        # shoe) do not reach it and stay.
        x0, y0, x1, y1 = watermark
        box = np.zeros_like(background)
        box[y0:y1, x0:x1] = True
        light = (lum > 150) & box & ~background
        marks, _ = ndimage.label(light | (background & box), FOUR)
        reached = np.unique(marks[background & box])
        background |= np.isin(marks, reached[reached > 0]) & light

    keep = ~background
    parts, n = ndimage.label(keep, FOUR)
    if n > 1:  # only the character: islands (the rest of the watermark, specks) go
        sizes = ndimage.sum(keep, parts, np.arange(1, n + 1))
        keep = parts == (1 + int(np.argmax(sizes)))
        background = ~keep

    alpha = np.where(keep, 255.0, 0.0)
    out = rgb.astype(np.float64)
    if watermark is not None and footprint is not None:
        # What is left of the mark on the character after subtracting it: pale strokes on a black
        # shoe. Under the mark's own footprint, anything light on the character becomes shoe black.
        x0, y0, x1, y1 = watermark
        stroke = keep[y0:y1, x0:x1] & footprint & (lum[y0:y1, x0:x1] > 45)
        out[y0:y1, x0:x1][stroke] = 18
    # Edge pixels are a mix of the dark outline and the background: keep the outline's share.
    near = keep
    for _ in range(2):
        ring = near & ndimage.binary_dilation(~near, FOUR) & (lum > 70) & (lum < bg - 10) & (spread <= 14)
        alpha[ring] = np.clip((bg - lum[ring]) / bg, 0, 1) * 255
        out[ring] = 0
        near = near & ~ring
    return np.dstack([out, alpha]).round().astype(np.uint8)


def load(folder: Path, numbers: list[int]) -> list[np.ndarray]:
    return [np.asarray(Image.open(folder / f"f{n:03d}.png").convert("RGBA")) for n in numbers]


def overlay_strength(paths: list[Path], box: tuple[int, int, int, int]) -> np.ndarray:
    """How strongly a fixed white mark covers each pixel of the corner box (0 = not at all).

    The mark is in the same place in every frame while the character moves, so the middle value
    of each pixel over time is "background plus mark". From that, each pixel's share of white.
    """
    x0, y0, x1, y1 = box
    stack = np.stack([np.asarray(Image.open(p).convert("L").crop((x0, y0, x1, y1))) for p in paths]).astype(np.float64)
    typical = np.median(stack, axis=0)
    bg = float(np.median(typical))
    strength = np.clip((typical - bg) / (255.0 - bg), 0, 0.9)
    strength[strength < 0.04] = 0
    return strength


def cmd_matte(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True, exist_ok=True)
    paths = sorted(args.frames.glob("f*.png"))
    strength = overlay_strength(paths, tuple(args.watermark)) if args.watermark else None
    for path in paths:
        rgb = np.asarray(Image.open(path).convert("RGB"))
        if strength is not None:
            # Take the mark's white back out: what is under it (background, or a shoe) shows again.
            x0, y0, x1, y1 = args.watermark
            part = rgb[y0:y1, x0:x1].astype(np.float64)
            part = (part - 255.0 * strength[..., None]) / (1.0 - strength[..., None])
            rgb = rgb.copy()
            rgb[y0:y1, x0:x1] = np.clip(part, 0, 255).round().astype(np.uint8)
        footprint = ndimage.binary_dilation(strength > 0, iterations=4) if strength is not None else None
        Image.fromarray(matte(rgb, tuple(args.watermark) if args.watermark else None, footprint)).save(args.out / path.name)
    print("matted", len(list(args.out.glob("f*.png"))), "frames")


def features(folder: Path) -> tuple[list[int], np.ndarray]:
    numbers = sorted(int(p.stem[1:]) for p in folder.glob("f*.png"))
    feats = []
    for n in numbers:
        im = Image.open(folder / f"f{n:03d}.png").convert("RGBA").resize((48, 84), Image.BOX)
        a = np.asarray(im).astype(np.float64)
        feats.append(np.concatenate([(a[..., :3].mean(axis=2) * a[..., 3] / 255).ravel(), a[..., 3].ravel()]))
    return numbers, np.array(feats)


def cmd_cycle(args: argparse.Namespace) -> None:
    numbers, f = features(args.matted)
    best = []
    for p in range(args.min_period, args.max_period + 1):
        for i, n in enumerate(numbers):
            if n < args.after or i + p >= len(numbers):
                continue
            best.append((float(np.abs(f[i] - f[i + p]).mean()), n, p))
    best.sort()
    typical = float(np.mean([np.abs(f[i] - f[i + 1]).mean() for i in range(len(f) - 1) if numbers[i] >= args.after]))
    print(f"a normal step between two frames differs by {typical:.2f}")
    for score, n, p in best[:12]:
        print(f"start f{n:03d}, {p} frames: frame start+{p} differs from start by {score:.2f}")


def bounds(alpha: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(alpha > 24)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def cmd_strip(args: argparse.Namespace) -> None:
    if args.count:
        numbers = [args.start + round(k * args.period / args.count) for k in range(args.count)]
    else:
        numbers = list(range(args.start, args.start + args.period, args.step))
    print("frames used:", numbers)
    frames = load(args.matted, numbers)
    boxes = [bounds(f[..., 3]) for f in frames]
    scale = args.scale
    left, right = min(b[0] for b in boxes), max(b[2] for b in boxes)
    bottom = max(b[3] for b in boxes)
    centre = (left + right) / 2  # one anchor for all frames: his bob and sway stay in the animation
    cell_w, cell_h = args.cell
    strip = Image.new("RGBA", (cell_w * len(frames), cell_h))
    for i, frame in enumerate(frames):
        h, w = frame.shape[:2]
        premult = frame.astype(np.float64)
        premult[..., :3] *= premult[..., 3:4] / 255  # scale colour and coverage together: no light fringe
        small = Image.fromarray(premult.round().astype(np.uint8), "RGBA").resize((round(w * scale), round(h * scale)), Image.LANCZOS)
        s = np.asarray(small).astype(np.float64)
        a = np.maximum(s[..., 3:4], 1e-6)
        s[..., :3] = np.clip(s[..., :3] * 255 / a, 0, 255)
        s[s[..., 3] < 3] = 0
        small = Image.fromarray(s.round().astype(np.uint8), "RGBA")
        x = round(cell_w / 2 - centre * scale)
        y = round(args.baseline - bottom * scale)
        strip.paste(small, (i * cell_w + x, y))
    widest = max((b[2] - b[0]) * scale for b in boxes)
    print(f"{len(frames)} frames, widest pose {widest:.0f} px of {cell_w}, tallest {max((b[3]-b[1]) * scale for b in boxes):.0f} px of {cell_h}")
    strip.save(args.out, optimize=True)
    print(json.dumps({"name": args.out.stem, "count": len(frames), "fps": args.fps, "cellWidth": cell_w, "cellHeight": cell_h,
                      "columns": len(frames), "rows": 1, "loop": True}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(required=True)
    m = sub.add_parser("matte"); m.add_argument("frames", type=Path); m.add_argument("out", type=Path)
    m.add_argument("--watermark", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1")); m.set_defaults(run=cmd_matte)
    c = sub.add_parser("cycle"); c.add_argument("matted", type=Path); c.add_argument("--after", type=int, default=0)
    c.add_argument("--min-period", type=int, default=12); c.add_argument("--max-period", type=int, default=70); c.set_defaults(run=cmd_cycle)
    s = sub.add_parser("strip"); s.add_argument("matted", type=Path); s.add_argument("out", type=Path)
    s.add_argument("--start", type=int, required=True); s.add_argument("--period", type=int, required=True)
    s.add_argument("--count", type=int, default=0, help="this many frames, evenly spread over the period")
    s.add_argument("--step", type=int, default=2); s.add_argument("--scale", type=float, required=True)
    s.add_argument("--cell", type=int, nargs=2, default=(240, 384)); s.add_argument("--baseline", type=float, required=True)
    s.add_argument("--fps", type=float, default=12); s.set_defaults(run=cmd_strip)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
