"""Contact sheets: grids of timestamped stills, for reading serves and landings by eye."""
import subprocess, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from .cli import FFMPEG, HWACCEL, fmt

BEFORE, ROW = 1.0, 8        # --list rows: start this long before the event, this many stills


def still_size(info, args):
    x, y, w, h = (float(v) for v in args.crop.split(","))
    crop = f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}"
    height = round(args.width * (info["height"] * h) / (info["width"] * w) / 2) * 2
    return crop, args.width // 2 * 2, max(2, height)


def grab(video, start, dur, fps, crop, w, h):
    """[(time, image)] every 1/fps s from start."""
    p = subprocess.Popen([FFMPEG, "-v", "error", *HWACCEL, "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
                          "-an", "-vf", f"fps={fps}:round=up:start_time=0,{crop},scale={w}:{h}", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    out = []
    while len(buf := p.stdout.read(w * h * 3)) == w * h * 3:
        t = start + len(out) / fps
        out.append((t, Image.frombytes("RGB", (w, h), buf)))
    p.stdout.close()
    if p.wait():
        sys.exit(f"ffmpeg failed reading {video} at {fmt(start)}.")
    return out


def stamp(im, text):
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default(size=max(11, im.width // 22))
    except TypeError:                       # Pillow before 10.1
        font = ImageFont.load_default()
    box = d.textbbox((3, 2), text, font=font)
    d.rectangle((0, 0, box[2] + 3, box[3] + 3), fill="black")
    d.text((3, 2), text, font=font, fill="yellow")
    return im


def save_grid(ims, cols, w, h, path):
    sheet = Image.new("RGB", (w * cols, h * -(-len(ims) // cols)))
    for i, im in enumerate(ims):
        if im:
            sheet.paste(im, (w * (i % cols), h * (i // cols)))
    sheet.save(path, quality=88)
    return path


def time_sheets(video, info, out, args):
    """The video (or --start to --end) at --fps, cols x rows stills per sheet."""
    fps = 1 / args.every if args.every else args.fps or 2.0
    end = min(args.end or info["duration"], info["duration"])
    crop, w, h = still_size(info, args)
    per = args.cols * args.rows
    parts = np.arange(args.start, end, per / fps)
    if fps <= 0.5:                          # stills far apart: jump to each instead of decoding it all
        times = np.arange(args.start, end, 1 / fps)
        with ThreadPoolExecutor(3) as pool:
            got = [g[0] for g in pool.map(lambda t: grab(video, t, 0.1, 10, crop, w, h), times) if g]
        ims = [stamp(im, fmt(t)) for t, im in got]
        return [save_grid(ims[k:k + per], args.cols, w, h, out / f"sheet-{fmt(got[k][0]).replace(':', 'm')}.jpg")
                for k in range(0, len(ims), per)]

    def one(t):
        ims = [stamp(im, fmt(x)) for x, im in grab(video, t, min(per / fps, end - t), fps, crop, w, h)[:per]]
        return save_grid(ims, args.cols, w, h, out / f"sheet-{fmt(t).replace(':', 'm')}.jpg") if ims else None

    with ThreadPoolExecutor(3) as pool:
        return [p for p in pool.map(one, parts) if p]


def check_sheets(video, info, rallies, out, args):
    """Two rows per rally: stills around its serve and around its landing."""
    fps = args.fps or 4.0
    crop, w, h = still_size(info, args)
    events = [(f"{i} {kind}", r[key]) for i, r in enumerate(rallies, 1)
              for kind, key in (("serve", "serve"), ("END", "last_flight"))]

    def row(ev):
        name, t = ev
        a = max(0.0, t - BEFORE)
        ims = [stamp(im, f"{name} {fmt(x)}") for x, im in grab(video, a, ROW / fps, fps, crop, w, h)[:ROW]]
        return ims + [None] * (ROW - len(ims))

    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(row, events))
    n = args.rows // 2 * 2 or 2             # keep a rally's two rows on one sheet
    return [save_grid(sum(rows[k:k + n], []), ROW, w, h, out / f"check-{k // 2 + 1:02d}.jpg")
            for k in range(0, len(rows), n)]
