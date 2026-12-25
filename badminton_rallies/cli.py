"""Cut a badminton recording into rallies: from the serve to a moment after the shuttle lands.

How it finds rallies
  1. Streams the video through ffmpeg at 30 fps, grey, long side 640 px (no temp video file).
  2. Finds small bright blobs that move between frames (the shuttle), after masking out
     large moving areas (players' bodies and rackets).
  3. RANSAC fits smooth ballistic curves through those blobs in half-second windows. A window
     with a curve supported by enough frames counts as "shuttle in flight".
  4. Flight time is merged into rallies (gaps up to --max-gap), short bursts are dropped
     (a shuttle tapped back to the server between points is short), and each rally is
     padded: --pre before the serve, --post after the last flight (the landing).

Usage
  badminton-rallies analyze VIDEO             find rallies -> runs/<video>/rallies.json + review.html
  badminton-rallies render  RALLIES.json      cut the clips and one reel into renders/
  badminton-rallies all     VIDEO             analyze + render, no review
  badminton-rallies segment RUN_DIR [flags]   re-run the rally rules on saved detections (seconds)
  badminton-rallies players RUN_DIR           rallies from how the players move (macOS); see players.py
  badminton-rallies sheet   VIDEO [flags]     timestamped contact sheets, for checking cuts by eye
  badminton-rallies set     RUN_DIR LIST.txt  replace the rallies with a list of serves and landings
  badminton-rallies players-train             fit a players model from your own labels/*.json

Outputs go to runs/ and renders/ in the current folder. The source video is only ever read.
"""
import argparse, json, math, os, re, shutil, subprocess, sys, time
from pathlib import Path
import numpy as np
from scipy import ndimage as ndi

from . import __version__


def find_tool(name):
    """$FFMPEG / $FFPROBE, then PATH, then Homebrew's folders (apps on a Mac often miss those)."""
    found = os.environ.get(name.upper()) or shutil.which(name)
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):
        found = found or shutil.which(name, path=d)
    return found or name


FFMPEG, FFPROBE = find_tool("ffmpeg"), find_tool("ffprobe")
MAC = sys.platform == "darwin"
HWACCEL = ["-hwaccel", "videotoolbox" if MAC else "auto"]   # ffmpeg falls back to software by itself
ANALYSIS_FPS = 30
JOIN_GAP = 3.0   # s between flights: closer than this is one rally, whatever the padding
# --own-court: a flight is surely on your court when it rises above OWN_HIGH_Y (analysis px from the
# top of a 640-px-tall frame) or moves faster than OWN_FAST px/frame. Shuttles on courts further
# away stay low and slow in the picture.
OWN_HIGH_Y, OWN_FAST = 220.0, 7.0
OWN_GAP = 5.0        # s: longest stretch inside one rally without a sure own-court shot
OWN_BEFORE = 4.0     # s of flight coverage kept before the first sure shot (the serve is low)
OWN_AFTER = 2.5      # s kept after the last sure shot (the last flat shot)
MAYBE_MIN = 3.0      # s: shorter leftovers between sure rallies aren't offered
LONG_SIDE = 640

DEFAULTS = dict(pre=1.5, post=1.5, max_gap=1.5, min_span=2.5, min_flight=1.0, max_span=90.0)


# ---------------------------------------------------------------- probe
def probe(video):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate:stream_side_data=rotation:format=duration",
                          "-of", "json", str(video)], capture_output=True, text=True, check=True)
    j = json.loads(out.stdout)
    s = j["streams"][0]
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    w, h = s["width"], s["height"]
    if abs(rot) % 180 == 90:
        w, h = h, w
    num, den = s["r_frame_rate"].split("/")
    return dict(width=w, height=h, rotation=rot, fps=float(num) / float(den),
                duration=float(j["format"]["duration"]))


def analysis_size(w, h):
    k = LONG_SIDE / max(w, h)
    return int(round(w * k / 2) * 2), int(round(h * k / 2) * 2)


def aspect_tag(w, h):
    g = math.gcd(w, h)
    a, b = w // g, h // g
    common = {(16, 9): "16x9", (9, 16): "9x16", (4, 3): "4x3", (3, 4): "3x4", (1, 1): "1x1"}
    return common.get((a, b), f"{a}x{b}")


# ---------------------------------------------------------------- detection
def detect_frames(frames, W, H, body_px=120, grow=3, log_every=0, total=0):
    """Small bright moving blobs (shuttle candidates) in a stream of grey frames.
    body_px: moving regions larger than this are bodies/rackets and get masked,
    grow: how far (in 4 px steps) the mask reaches past the body edge.
    Returns arrays (frame, y, x) and the frame count."""
    win = []
    F, Y, X = [], [], []
    i = 0
    t0 = time.time()
    for fr in frames:
        win.append(fr.astype(np.int16))
        if len(win) == 3:
            prev2, prev, cur = win
            a = prev - prev2
            b = prev - cur
            # middle frame brighter than both neighbours: a bright object passing through
            m = (a > 25) & (b > 25) & (prev > 110)
            if m.any():
                big = (np.abs(a) > 20) | (np.abs(b) > 20)
                lab, k = ndi.label(big)
                if k:
                    sizes = ndi.sum(big, lab, range(1, k + 1))
                    body = np.isin(lab, np.where(sizes > body_px)[0] + 1)
                    if grow:
                        body = ndi.binary_dilation(body[::4, ::4], iterations=grow)
                        body = body.repeat(4, 0).repeat(4, 1)[:H, :W]
                    m &= ~body
                lab2, k2 = ndi.label(m)
                if 0 < k2 <= 400:
                    for s, sz in zip(ndi.find_objects(lab2), ndi.sum(m, lab2, range(1, k2 + 1))):
                        hh = s[0].stop - s[0].start
                        ww = s[1].stop - s[1].start
                        if 2 <= sz <= 60 and hh <= 14 and ww <= 14:
                            F.append(i - 1)
                            Y.append((s[0].start + s[0].stop) / 2)
                            X.append((s[1].start + s[1].stop) / 2)
            win.pop(0)
        i += 1
        if log_every and i % log_every == 0:
            print(f"  {i / ANALYSIS_FPS:6.0f}s / {total:.0f}s analysed  ({time.time() - t0:.0f}s elapsed)",
                  flush=True)
    return np.array(F, np.int32), np.array(Y, np.float32), np.array(X, np.float32), i


def detect_stream(video, W, H, duration):
    cmd = [FFMPEG, "-v", "error", *HWACCEL, "-i", str(video), "-an",
           "-vf", f"fps={ANALYSIS_FPS},scale={W}:{H},format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 8)

    def frames():
        while True:
            buf = p.stdout.read(W * H)
            if len(buf) < W * H:
                return
            yield np.frombuffer(buf, np.uint8).reshape(H, W)

    out = detect_frames(frames(), W, H, log_every=ANALYSIS_FPS * 60, total=duration)
    p.stdout.close()
    if p.wait():
        sys.exit(f"ffmpeg stopped with an error while reading {video}.")
    return out


def flights(F, Y, X, nframes, win=15, step=5, iters=200, tol=3.0, min_inl=7, min_disp=30,
            max_per_frame=40, seed=0):
    """RANSAC: per half-second window, find a smooth quadratic-in-time path through blobs.
    Returns per-frame coverage (0/1) and a list of flight segments (t0, t1, peak_y, speed),
    speed being the median shuttle speed along the fit in analysis px/frame."""
    rng = np.random.default_rng(seed)
    cnt = np.bincount(F, minlength=nframes)
    keep = cnt[F] <= max_per_frame          # frames full of blobs = camera shake or flicker
    F, Y, X = F[keep], Y[keep], X[keep]
    cov = np.zeros(nframes, np.uint8)
    segs = []
    if len(F) < min_inl:
        return cov, segs
    for s in range(0, nframes - win, step):
        lo, hi = np.searchsorted(F, s), np.searchsorted(F, s + win)
        if hi - lo < min_inl:
            continue
        t = (F[lo:hi] - s).astype(np.float64)
        y, x = Y[lo:hi].astype(np.float64), X[lo:hi].astype(np.float64)
        n = len(t)
        idx = np.array([rng.choice(n, 3, replace=False) for _ in range(iters)])
        T = t[idx]
        ok = (T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])
        if not ok.any():
            continue
        idx, T = idx[ok], T[ok]
        V = np.stack([T ** 2, T, np.ones_like(T)], axis=2)
        cy = np.linalg.solve(V, y[idx][..., None])[..., 0]
        cx = np.linalg.solve(V, x[idx][..., None])[..., 0]
        B = np.stack([t ** 2, t, np.ones_like(t)], axis=1)              # n x 3
        ry = B @ cy.T - y[:, None]
        rx = B @ cx.T - x[:, None]
        inl = np.hypot(ry, rx) < tol                                    # n x iters
        # count distinct frames among inliers (one shuttle per frame)
        best_k, best = 0, None
        order = np.argsort(-inl.sum(0))[:10]
        for j in order:
            fr = np.unique(t[inl[:, j]])
            if len(fr) > best_k:
                best_k, best = len(fr), inl[:, j]
        if best_k >= min_inl:
            ti, yi, xi = t[best], y[best], x[best]
            if math.hypot(yi[-1] - yi[0], xi[-1] - xi[0]) >= min_disp:
                a, b = int(ti.min()) + s, int(ti.max()) + s
                cov[a:b + 1] = 1
                o = np.argsort(ti)
                sp = np.hypot(np.diff(yi[o]), np.diff(xi[o])) / np.maximum(np.diff(ti[o]), 1)
                segs.append((a / ANALYSIS_FPS, b / ANALYSIS_FPS, float(yi.min()), float(np.median(sp))))
    return cov, segs


# ---------------------------------------------------------------- rally rules
def runs_of(cov, max_gap):
    """(first, last) frame of each stretch of coverage whose gaps are at most max_gap s."""
    on = np.flatnonzero(cov)
    runs = []
    if len(on):
        start = prev = on[0]
        for f in on[1:]:
            if f - prev > max_gap * ANALYSIS_FPS:
                runs.append((start, prev))
                start = f
            prev = f
        runs.append((start, prev))
    return runs


def own_court_runs(cov, segs, max_gap):
    """For cameras that see other courts being played: anchor rallies on shots that can only be on
    your court (high or fast in the picture), and offer the rest of the coverage as maybes."""
    fps = ANALYSIS_FPS
    own = np.zeros_like(cov)
    for t0, t1, ymin, speed in segs:
        if ymin < OWN_HIGH_Y or speed > OWN_FAST:
            own[int(round(t0 * fps)):int(round(t1 * fps)) + 1] = 1
    cover = runs_of(cov, max_gap)
    sure, unsure = [], []
    for a, b in runs_of(own, OWN_GAP):
        # extend along continuous coverage, at most OWN_BEFORE / OWN_AFTER
        ca = next((r[0] for r in cover if r[0] <= a <= r[1]), a)
        cb = next((r[1] for r in cover if r[0] <= b <= r[1]), b)
        sure.append((max(ca, a - int(OWN_BEFORE * fps)), min(cb, b + int(OWN_AFTER * fps))))
    # what's left of the coverage between sure rallies: a flat rally with no high or fast shot,
    # or someone else's shuttle. Offered as maybes so a missed rally is one click away.
    for a, b in cover:
        cur = a
        for s0, s1 in sorted(sure):
            if s1 < a or s0 > b:
                continue
            if s0 - cur >= MAYBE_MIN * fps:
                unsure.append((cur, s0 - 1))
            cur = max(cur, s1 + 1)
        if b - cur >= MAYBE_MIN * fps:
            unsure.append((cur, b))
    return sure, unsure


def segment(cov, duration, pre, post, max_gap, min_span, min_flight, max_span, segs=None):
    fps = ANALYSIS_FPS
    unsure = []
    if segs is not None:
        runs, unsure = own_court_runs(cov, segs, max_gap)
    else:
        runs = runs_of(cov, max_gap)
    rallies, maybes = [], []
    for a, b in runs:
        span = (b - a) / fps
        active = cov[a:b + 1].sum() / fps
        r = dict(serve=round(a / fps, 2), last_flight=round(b / fps, 2),
                 span=round(span, 2), flight_time=round(float(active), 2))
        if span >= min_span and active >= min_flight:
            rallies.append(r)
        elif span >= 0.8:
            maybes.append(r)   # too short to trust: a pass-back, or a short point with a low shuttle
    for a, b in unsure:
        maybes.append(dict(serve=round(a / fps, 2), last_flight=round(b / fps, 2),
                           span=round((b - a) / fps, 2), flight_time=round(float(cov[a:b + 1].sum() / fps), 2),
                           note="no sure shot on your court: another court?"))
    # Short bursts are gone now (pass-backs, warm-up taps). Two real rallies less than JOIN_GAP
    # apart are one rally the detector lost track of (shuttle in front of a player), so join them.
    # This is independent of --pre/--post: more padding must not glue separate points together.
    merged = []
    for r in rallies:
        if merged and r["serve"] - merged[-1]["last_flight"] <= JOIN_GAP:
            m = merged[-1]
            m["flight_time"] = round(m["flight_time"] + r["flight_time"], 2)
            m["last_flight"] = r["last_flight"]
            m["span"] = round(m["last_flight"] - m["serve"], 2)
        else:
            merged.append(dict(r))
    for r in merged:
        r["keep"] = True
        if r["span"] > max_span:
            # Non-stop hitting for minutes is a warm-up knock-up, not a rally.
            r.update(keep=False, maybe=True, note="too long for a rally: warm-up?")
    # offer short bursts that sit clear of a kept rally as "maybe" entries, off by default
    for m in maybes:
        # own-court leftovers sit right against a rally by construction: only refuse real overlap
        gap = 0 if "note" in m else 1
        if all(m["last_flight"] + post * gap < r["serve"] - pre * gap
               or m["serve"] - pre * gap > r["last_flight"] + post * gap for r in merged):
            merged.append(dict(m, keep=False, maybe=True))
    merged.sort(key=lambda r: r["serve"])
    for i, r in enumerate(merged):
        r["id"] = i + 1
        r["in"] = round(max(0.0, r["serve"] - pre), 2)
        r["out"] = round(min(duration, r["last_flight"] + post), 2)
    # padding must not make kept neighbours overlap: split the gap between them
    kept = [r for r in merged if r["keep"]]
    for r0, r1 in zip(kept, kept[1:]):
        if r0["out"] > r1["in"]:
            mid = round((r0["last_flight"] + r1["serve"]) / 2, 2)
            r0["out"], r1["in"] = mid, mid
    return merged


# ---------------------------------------------------------------- commands
def run_dir_for(video):
    return Path.cwd() / "runs" / Path(video).stem


def renders_dir_for(rallies):
    """renders/ next to the runs/ folder the list came from, else in the current folder."""
    runs = rallies.parent.parent
    return (runs.parent if runs.name == "runs" else Path.cwd()) / "renders"


def cmd_analyze(args):
    video = Path(args.video).expanduser().resolve()
    out = Path(args.out).resolve() if args.out else run_dir_for(video)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    W, H = analysis_size(info["width"], info["height"])
    print(f"{video.name}: {info['width']}x{info['height']} {info['fps']:.0f} fps, "
          f"{info['duration']:.0f}s. Analysing at {W}x{H} {ANALYSIS_FPS} fps ...")
    t0 = time.time()
    F, Y, X, n = detect_stream(video, W, H, info["duration"])
    print(f"  detection done in {time.time() - t0:.0f}s, {len(F)} blobs. Fitting flights ...")
    cov, segs = flights(F, Y, X, n)
    np.savez_compressed(out / "analysis.npz", F=F, Y=Y, X=X, n=n, cov=cov,
                        segs=np.array(segs, np.float32).reshape(-1, 4))
    meta = dict(video=str(video), probe=info, analysis=dict(width=W, height=H, fps=ANALYSIS_FPS))
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    args.dir = str(out)
    cmd_segment(args)
    return out


def cmd_segment(args):
    out = Path(args.dir).resolve()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    z = np.load(out / "analysis.npz")
    params = {k: getattr(args, k) for k in DEFAULTS}
    segs = None
    if args.own_court:
        segs = z["segs"]
        if segs.ndim != 2 or segs.shape[1] < 4:
            # analysed before flights recorded their speed: refit once and keep it (about a minute)
            print("Refitting flights to get shuttle speeds ...")
            _, segs = flights(z["F"], z["Y"], z["X"], int(z["n"]))
            segs = np.array(segs, np.float32).reshape(-1, 4)
            np.savez_compressed(out / "analysis.npz", **{**dict(z), "segs": segs})
    rallies = segment(z["cov"], meta["probe"]["duration"], **params, segs=segs)
    params["own_court"] = bool(args.own_court)
    doc = dict(video=meta["video"], probe=meta["probe"], params=params, rallies=rallies)
    (out / "rallies.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    write_review(out, doc, z["cov"])
    kept = [r for r in rallies if r["keep"]]
    tot = sum(r["out"] - r["in"] for r in kept)
    print(f"{len(kept)} rallies, {tot / 60:.1f} min of {meta['probe']['duration'] / 60:.1f} min kept; "
          f"{len(rallies) - len(kept)} short 'maybe' bursts left off.")
    for r in rallies:
        print(f"  #{r['id']:02d}  {fmt(r['in'])} - {fmt(r['out'])}  ({r['out'] - r['in']:4.1f}s, "
              f"flight {r['flight_time']:.1f}s){'' if r['keep'] else '  off: ' + r.get('note', 'maybe')}")
    print(f"Review page: {out / 'review.html'}")
    print(f"Rally list:  {out / 'rallies.json'}")


def cmd_players(args):
    import warnings
    from . import players as pl
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    out = Path(args.dir).resolve()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    info = meta["probe"]
    cov = np.load(out / "analysis.npz")["cov"]
    W, H = pl.pose_size(info["width"], info["height"])
    poses = out / "poses.jsonl"
    print(f"Body poses at {W}x{H}, {pl.POSE_FPS} fps (cached in {poses.name}) ...")
    pl.extract_poses(Path(meta["video"]), poses, W, H, info["duration"], FFMPEG)
    model_path = pl.model_path()
    F = pl.frame_features(poses, W, H)
    X, _ = pl.window_features(F, cov)
    np.savez_compressed(out / "players.npz", F=F, X=X)
    model = json.loads(model_path.read_text(encoding="utf-8"))
    print(f"Model: {model_path}")
    p = pl.predict(X, model)
    np.savez_compressed(out / "players.npz", F=F, X=X, p=p)
    rallies = pl.segment_players(p, cov, info["duration"], args.pre, args.post)
    params = dict(mode="players", pre=args.pre, post=args.post, model=model["trained_on"])
    doc = dict(video=meta["video"], probe=info, params=params, rallies=rallies)
    (out / "rallies.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    write_review(out, doc, cov)
    kept = [r for r in rallies if r["keep"]]
    tot = sum(r["out"] - r["in"] for r in kept)
    print(f"{len(kept)} rallies, {tot / 60:.1f} min of {info['duration'] / 60:.1f} min kept; "
          f"{len(rallies) - len(kept)} 'maybe' bursts left off.")
    for r in rallies:
        print(f"  #{r['id']:02d}  {fmt(r['in'])} - {fmt(r['out'])}  ({r['out'] - r['in']:4.1f}s, "
              f"score {r['score']:.2f}){'' if r['keep'] else '  off: ' + r.get('note', 'maybe')}")
    print(f"Review page: {out / 'review.html'}")


def cmd_players_train(args):
    import warnings
    from . import players as pl
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    pl.train(Path.cwd() / "runs")


def fmt(t):
    return f"{int(t // 60):02d}:{t % 60:05.2f}"


def cmd_render(args):
    src = Path(args.rallies).expanduser().resolve()
    doc = json.loads(src.read_text(encoding="utf-8"))
    video = doc["video"]
    info = doc["probe"]
    rallies = [r for r in doc["rallies"] if r.get("keep", True)]
    if not rallies:
        sys.exit("No rallies marked keep.")
    stem = Path(video).stem
    version = args.version
    aspect = aspect_tag(info["width"], info["height"])
    renders = Path(args.renders).expanduser().resolve() if args.renders else renders_dir_for(src)
    clip_dir = renders / f"{stem}-rallies-{version}"
    clip_dir.mkdir(parents=True, exist_ok=True)
    for old in clip_dir.glob("rally-*.mp4"):    # an earlier render of this version may have more clips
        old.unlink()
    src_v = source_video_stream(video)
    tag = ["-tag:v", "hvc1"] if src_v["codec_name"] == "hevc" else []
    if args.quality == "lossless":
        # Copy the original video and audio packets untouched. A clip can only start on a
        # keyframe, so each start moves back to the keyframe at or before the planned in-point.
        keys = keyframes(video)
        venc = ["-c:v", "copy", *tag]
        aenc = ["-c:a", "copy"]
        print(f"Lossless copy: {src_v['codec_name'].upper()} {int(src_v['bit_rate']) / 1e6:.0f} Mbps "
              f"kept as is; starts snap to keyframes (every ~{np.median(np.diff(keys)):.1f}s).")
    else:
        # Re-encode in the source codec at a bitrate above the source's: frame-exact starts,
        # looks the same as the original.
        rate = f"{max(1, round(int(src_v['bit_rate']) * 1.25 / 1e6))}M"
        hevc = src_v["codec_name"] == "hevc"
        codec = ("hevc_videotoolbox" if hevc else "h264_videotoolbox") if MAC else ("libx265" if hevc else "libx264")
        venc = ["-c:v", codec, "-b:v", rate, "-profile:v", "main" if hevc else "high", "-pix_fmt", "yuv420p", *tag]
        venc += ["-r", str(round(info["fps"]))]
        # Copied audio could only start at the keyframe before the cut, ahead of the picture.
        aenc = ["-c:a", "aac", "-b:a", "256k"]
        print(f"Re-encoding at {rate}bps ({src_v['codec_name'].upper()}), audio as AAC 256k.")
    clips = []
    prev_out = 0.0
    for k, r in enumerate(rallies, 1):
        dst = clip_dir / f"rally-{k:02d}.mp4"
        start = r["in"]
        if args.quality == "lossless":
            i = int(np.searchsorted(keys, start + 1e-3, side="right")) - 1
            start = float(keys[max(i, 0)])
            if start < prev_out:            # don't repeat the end of the previous clip
                later = keys[(keys >= prev_out) & (keys < r["out"])]
                start = float(later[0]) if len(later) else r["in"]
        dur = r["out"] - start
        cmd = [FFMPEG, "-v", "error", "-y", "-ss", f"{start:.6f}", "-i", video, "-t", f"{dur:.3f}",
               "-map", "0:v:0", "-map", "0:a:0?", *venc, *aenc,
               "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(dst)]
        note = f"  (starts {r['in'] - start:.2f}s early on a keyframe)" if r["in"] - start > 0.01 else ""
        print(f"  rally {k:02d}/{len(rallies)}  {fmt(start)} - {fmt(r['out'])}{note}", flush=True)
        subprocess.run(cmd, check=True)
        clips.append(dst)
        prev_out = r["out"]
    lst = clip_dir / "concat.txt"
    lst.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    reel = renders / f"{stem}-rallies-{version}-{aspect}.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", "-movflags", "+faststart", str(reel)], check=True)
    if args.reel_only:
        for c in clips:
            c.unlink()
        lst.unlink()
        clip_dir.rmdir()
    print(f"Reel:  {reel}")
    if not args.reel_only:
        print(f"Clips: {clip_dir}/")


def source_video_stream(video):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name,bit_rate", "-of", "json", str(video)],
                         capture_output=True, text=True, check=True)
    s = json.loads(out.stdout)["streams"][0]
    s.setdefault("bit_rate", "30000000")
    return s


def keyframes(video):
    """Timestamps (s) of every video keyframe, read from the packet index (no decoding)."""
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "packet=pts_time,flags", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, check=True)
    ks = [float(t) for t, f in (ln.split(",", 1) for ln in out.stdout.splitlines() if "," in ln)
          if "K" in f and t != "N/A"]
    return np.array(sorted(ks))


def cmd_all(args):
    out = cmd_analyze(args)
    args.rallies = str(out / "rallies.json")
    cmd_render(args)


# ---------------------------------------------------------------- serves and landings set by eye
def clock(t):
    """'7:15.8' or '435.8' -> seconds."""
    s = 0.0
    for part in str(t).split(":"):
        s = s * 60 + float(part)
    return s


def read_list(path):
    """One rally per line: SERVE LANDING [in=T] [out=T] [note]. Times are m:ss.s or seconds;
    blank lines and # comments are skipped. in=/out= replace the padded cut points."""
    rallies = []
    for n, line in enumerate(Path(path).expanduser().read_text(encoding="utf-8").splitlines(), 1):
        words = line.split("#")[0].split()
        if not words:
            continue
        try:
            r = dict(serve=clock(words[0]), last_flight=clock(words[1]))
            while len(words) > 2 and re.match(r"(in|out)=", words[2]):
                k, v = words.pop(2).split("=")
                r[k] = clock(v)
        except (IndexError, ValueError):
            sys.exit(f"{path}, line {n}: expected 'SERVE LANDING [in=T] [out=T] [note]', got: {line.strip()}")
        r["note"] = " ".join(words[2:]) or "set by eye"
        if r["last_flight"] <= r["serve"]:
            sys.exit(f"{path}, line {n}: the landing isn't after the serve: {line.strip()}")
        if rallies and r["serve"] <= rallies[-1]["last_flight"]:
            sys.exit(f"{path}, line {n}: this serve is before the previous landing: {line.strip()}")
        rallies.append(r)
    if not rallies:
        sys.exit(f"{path}: no rallies in it.")
    return rallies


def cmd_set(args):
    out = Path(args.dir).resolve()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    cov = np.load(out / "analysis.npz")["cov"]
    dur = meta["probe"]["duration"]
    rallies = read_list(args.list)
    if rallies[-1]["last_flight"] > dur:
        sys.exit(f"The last landing ({fmt(rallies[-1]['last_flight'])}) is after the video ends ({fmt(dur)}).")
    fixed = [{k for k in ("in", "out") if k in r} for r in rallies]
    for i, r in enumerate(rallies, 1):
        a, b = r["serve"], r["last_flight"]
        r.update(id=i, span=round(b - a, 2), keep=True,
                 flight_time=round(float(cov[int(a * ANALYSIS_FPS):int(b * ANALYSIS_FPS) + 1].sum() / ANALYSIS_FPS), 2))
        r.setdefault("in", round(max(0.0, a - args.pre), 2))
        r.setdefault("out", round(min(dur, b + args.post), 2))
        if not r["in"] <= a < b <= r["out"]:
            sys.exit(f"Rally {i}: in= must be before the serve and out= after the landing.")
    for (r0, f0), (r1, f1) in zip(zip(rallies, fixed), list(zip(rallies, fixed))[1:]):
        if r0["out"] > r1["in"]:            # move the padding, never a cut point given by hand
            mid = round((r0["last_flight"] + r1["serve"]) / 2, 2)
            if "in" in f1 and "out" in f0:
                sys.exit(f"Rallies {r0['id']} and {r1['id']} overlap: check their out= and in=.")
            if "in" in f1:
                r0["out"] = r1["in"]
            elif "out" in f0:
                r1["in"] = r0["out"]
            else:
                r0["out"], r1["in"] = mid, mid
    doc = dict(video=meta["video"], probe=meta["probe"],
               params=dict(mode="by eye", pre=args.pre, post=args.post), rallies=rallies)
    (out / "rallies.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    write_review(out, doc, cov)
    print(f"{len(rallies)} rallies, {sum(r['out'] - r['in'] for r in rallies) / 60:.1f} min of {dur / 60:.1f} min kept.")
    extra = [(a / ANALYSIS_FPS, b / ANALYSIS_FPS) for a, b in runs_of(cov, DEFAULTS["max_gap"])]
    extra = [(a, b) for a, b in extra if b - a >= 0.8
             and not any(a < r["last_flight"] + 1 and b > r["serve"] - 1 for r in rallies)]
    if extra:
        print(f"The tracker also saw a shuttle here. Usually pass-backs, but check none is a missed rally:")
        print("  " + "  ".join(f"{fmt(a)}-{fmt(b)}" for a, b in extra))
    print(f"Review page: {out / 'review.html'}")
    print(f"Rally list:  {out / 'rallies.json'}")


def cmd_sheet(args):
    from . import sheets
    video = Path(args.video).expanduser().resolve()
    info = probe(video)
    out = Path(args.out).expanduser().resolve() if args.out else run_dir_for(video) / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    if args.list:
        paths = sheets.check_sheets(video, info, read_list(args.list), out, args)
    else:
        paths = sheets.time_sheets(video, info, out, args)
    print("\n".join(str(p) for p in paths))


# ---------------------------------------------------------------- review page
def command_name():
    """What to type to run this tool again: the installed command, or this copy's run.py."""
    me = Path(sys.argv[0]).resolve()
    return f'"{sys.executable}" "{me}"' if me.name == "run.py" else "badminton-rallies"


def write_review(out, doc, cov):
    tpl = (Path(__file__).parent / "review_template.html").read_text(encoding="utf-8")
    # coverage per 0.5 s for the timeline strip
    step = ANALYSIS_FPS // 2
    strip = [round(float(cov[i:i + step].mean()), 2) for i in range(0, len(cov), step)]
    data = dict(doc, coverage=strip, coverage_step=0.5,
                video_url=Path(doc["video"]).resolve().as_uri(), built=time.time(),
                render_cmd=[command_name(), str(renders_dir_for(Path(out) / "rallies.json"))])
    html = tpl.replace("/*__DATA__*/null", json.dumps(data).replace("</", "<\\/"))
    (out / "review.html").write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- cli
def main():
    ap = argparse.ArgumentParser(prog="badminton-rallies", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def rules(p):
        p.add_argument("--pre", type=float, default=DEFAULTS["pre"], help="seconds kept before the serve")
        p.add_argument("--post", type=float, default=DEFAULTS["post"], help="seconds kept after the landing")
        p.add_argument("--max-gap", type=float, default=DEFAULTS["max_gap"],
                       help="longest gap in shuttle flight inside one rally (s)")
        p.add_argument("--min-span", type=float, default=DEFAULTS["min_span"],
                       help="drop rallies shorter than this, serve to landing (s)")
        p.add_argument("--min-flight", type=float, default=DEFAULTS["min_flight"],
                       help="drop rallies with less tracked flight than this (s)")
        p.add_argument("--own-court", action="store_true",
                       help="other courts are in shot: keep only rallies with a shot that must be on "
                            "yours (high or fast in the picture); the rest become maybes")
        p.add_argument("--max-span", type=float, default=DEFAULTS["max_span"],
                       help="longer than this (s) is a warm-up knock-up, left off as a maybe")

    def rend(p):
        p.add_argument("--version", default="v1", help="goes into the file names, so versions sit side by side")
        p.add_argument("--renders", help="folder for the reel and clips (default: renders/ beside runs/)")
        p.add_argument("--quality", choices=["lossless", "encode"], default="lossless",
                       help="lossless: copy the original video/audio untouched, starts snap to "
                            "keyframes (default). encode: frame-exact starts, re-encoded in the "
                            "source codec at 1.25x its bitrate")
        p.add_argument("--reel-only", action="store_true", help="keep only the joined reel")

    p = sub.add_parser("analyze"); p.add_argument("video"); p.add_argument("--out"); rules(p)
    p.set_defaults(fn=cmd_analyze)
    p = sub.add_parser("segment"); p.add_argument("dir"); rules(p); p.set_defaults(fn=cmd_segment)
    p = sub.add_parser("render"); p.add_argument("rallies"); rend(p); p.set_defaults(fn=cmd_render)
    p = sub.add_parser("all"); p.add_argument("video"); p.add_argument("--out"); rules(p); rend(p)
    p.set_defaults(fn=cmd_all)
    p = sub.add_parser("players", help="rallies from body pose (after analyze)"); p.add_argument("dir")
    p.add_argument("--pre", type=float, default=1.0, help="seconds kept before the players get going")
    p.add_argument("--post", type=float, default=1.0, help="seconds kept after they stop")
    p.set_defaults(fn=cmd_players)
    p = sub.add_parser("players-train", help="fit models/players.json from labels/*.json (needs scikit-learn)")
    p.set_defaults(fn=cmd_players_train)
    p = sub.add_parser("set", help="replace the rallies with serves and landings you list")
    p.add_argument("dir"); p.add_argument("list", help="text file, one 'SERVE LANDING [in=T] [out=T] [note]' per line")
    p.add_argument("--pre", type=float, default=DEFAULTS["pre"], help="seconds kept before the serve")
    p.add_argument("--post", type=float, default=DEFAULTS["post"], help="seconds kept after the landing")
    p.set_defaults(fn=cmd_set)
    p = sub.add_parser("sheet", help="timestamped contact sheets for checking by eye"); p.add_argument("video")
    p.add_argument("--fps", type=float, help="stills per second (default 2, or 4 with --list)")
    p.add_argument("--every", type=float, help="one still every N seconds, instead of --fps")
    p.add_argument("--start", type=clock, default=0.0, help="from here (m:ss or s)")
    p.add_argument("--end", type=clock, help="to here (m:ss or s)")
    p.add_argument("--list", help="serve/landing list: one row of stills around each serve and each landing")
    p.add_argument("--crop", default="0,0.25,1,0.5", help="part of the picture as x,y,w,h fractions "
                   "(default: the middle half of the height; 0,0,1,1 for all of it)")
    p.add_argument("--width", type=int, default=300, help="width of one still in px")
    p.add_argument("--cols", type=int, default=8); p.add_argument("--rows", type=int, default=6)
    p.add_argument("--out", help="folder for the sheets (default: runs/<video>/sheets)")
    p.set_defaults(fn=cmd_sheet)
    a = ap.parse_args()
    if not shutil.which(FFMPEG) or not shutil.which(FFPROBE):
        sys.exit("ffmpeg and ffprobe are needed: `brew install ffmpeg` (macOS), `sudo apt install ffmpeg` "
                 "(Debian/Ubuntu) or `winget install Gyan.FFmpeg` (Windows).")
    for k in ("video", "dir", "rallies", "list"):
        if getattr(a, k, None) and not Path(getattr(a, k)).expanduser().exists():
            sys.exit(f"Not found: {getattr(a, k)}")
    a.fn(a)


if __name__ == "__main__":
    main()
