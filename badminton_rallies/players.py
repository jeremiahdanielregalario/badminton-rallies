"""Rally vs pause from how the players move (`badminton-rallies players`).

During a rally the near players stand wide and low, hold the racket up, lunge, swing and move fast.
Between points they walk, stand upright with the racket down and bend to pick up the shuttle. Apple
Vision's body-pose detector (poses.swift) gives 19 joints per person per frame. From the two
biggest people (the near pair) this module takes six numbers per frame, averages them over 1, 3 and 6 s
windows, adds the shuttle coverage from `analyze`, and a logistic regression turns that into a rally
probability. The bundled model is players.json next to this file. `badminton-rallies players-train` fits
one to your own hall from labels/*.json and saves models/players.json, which is then used instead.

Needs macOS (Vision) and swiftc. Pose extraction runs at about real time on Apple silicon; it is
cached in runs/<stem>/poses.jsonl.
"""
import json, shutil, subprocess, sys, time
from pathlib import Path
import numpy as np
from scipy.ndimage import uniform_filter1d, maximum_filter1d, minimum_filter1d

HERE = Path(__file__).resolve().parent
TOOL_SRC = HERE / "poses.swift"
TOOL_BIN = Path.home() / "Library" / "Caches" / "badminton-rallies" / "poses"
POSE_FPS = 30
POSE_LONG = 960            # pose frames: long side in px (Vision needs players to be big enough)
WINDOWS = (1, 3, 6)        # s
STATS = ("mean", "max", "min", "std")
BASE = ("wrist", "knee", "wide", "bend", "hipv", "npeople", "swing", "cov")
# rally probability -> rallies: smooth, then hysteresis
SMOOTH = 1.0               # s
ON, OFF = 0.5, 0.3         # a rally starts above ON and ends below OFF
JOIN = 2.0                 # s: rallies closer than this are one
MIN_LEN = 3.0              # s: shorter bursts become maybes
MAYBE_PEAK = 0.3           # bursts that peak above this (but never reach ON) are offered as maybes

J = {n: i for i, n in enumerate(
    "nose leye reye lear rear neck lsh rsh lel rel lwr rwr root lhip rhip lkn rkn lank rank".split())}


# ---------------------------------------------------------------- poses
def pose_size(w, h):
    s = POSE_LONG / max(w, h)
    return int(round(w * s / 2)) * 2, int(round(h * s / 2)) * 2


def ensure_tool():
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        sys.exit("players mode needs macOS with Apple's command line tools (xcode-select --install). "
                 "Elsewhere, use `segment` or check the cuts by eye with `sheet` and `set`.")
    if not TOOL_BIN.exists() or TOOL_BIN.stat().st_mtime < TOOL_SRC.stat().st_mtime:
        TOOL_BIN.parent.mkdir(parents=True, exist_ok=True)
        print("Compiling poses.swift ...")
        subprocess.run(["swiftc", "-O", str(TOOL_SRC), "-o", str(TOOL_BIN)], check=True)
    return TOOL_BIN


def extract_poses(video, out_path, W, H, duration, ffmpeg):
    """Write one JSON line per frame at POSE_FPS. Resumes a partial file (a crash or Ctrl-C)."""
    tool = ensure_tool()
    want = int(duration * POSE_FPS) - POSE_FPS // 2
    have = sum(1 for _ in open(out_path)) if out_path.exists() else 0
    t0 = time.time()
    for attempt in range(5):
        if have >= want:
            break
        start = have / POSE_FPS
        print(f"  poses from {start:.0f}s of {duration:.0f}s ...")
        with open(out_path, "a") as f:
            ff = subprocess.Popen([ffmpeg, "-v", "error", "-hwaccel", "videotoolbox", "-ss", f"{start:.3f}",
                                   "-i", str(video), "-vf", f"fps={POSE_FPS},scale={W}:{H}",
                                   "-pix_fmt", "bgra", "-f", "rawvideo", "-"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            pr = subprocess.run([str(tool), str(W), str(H)], stdin=ff.stdout, stdout=f)
            ff.stdout.close(); ff.wait()
        new = sum(1 for _ in open(out_path))
        if new == have:
            if have and pr.returncode == 0 and ff.returncode == 0:
                break                       # end of the video: its other streams can run a little longer
            raise RuntimeError(f"pose tool made no progress at {start:.0f}s (exit {pr.returncode})")
        have = new
    print(f"  {have} pose frames in {time.time() - t0:.0f}s")
    return have


# ---------------------------------------------------------------- features
def _angle(a, b, c):
    v1, v2 = a - b, c - b
    n = np.linalg.norm(v1) * np.linalg.norm(v2)
    return float(np.degrees(np.arccos(np.clip(v1 @ v2 / n, -1, 1)))) if n else np.nan


def _people(line, W, H):
    """The two biggest fully visible people: body height (shoulder to ankle) and posture numbers."""
    min_h = 60 * POSE_LONG / 960
    out = []
    for p in json.loads(line)["p"]:
        p = np.array(p, float); xy = p[:, :2] * [W, H]; c = p[:, 2]
        if min(c[J[k]] for k in ("lsh", "rsh", "lhip", "rhip", "lank", "rank")) < .25:
            continue
        sh = (xy[J["lsh"]] + xy[J["rsh"]]) / 2
        hip = (xy[J["lhip"]] + xy[J["rhip"]]) / 2
        h = (xy[J["lank"]][1] + xy[J["rank"]][1]) / 2 - sh[1]
        if h < min_h:
            continue
        wr = [(hip[1] - xy[J[w]][1]) / h for w in ("lwr", "rwr") if c[J[w]] > .3]
        kn = [_angle(xy[J[a]], xy[J[b]], xy[J[d]])
              for a, b, d in (("lhip", "lkn", "lank"), ("rhip", "rkn", "rank")) if c[J[b]] > .3]
        out.append(dict(h=h, hip=hip, xy=xy, c=c,
                        wrist=max(wr) if wr else np.nan,             # racket hand above the hip
                        knee=min(kn) if kn else np.nan,              # bent knees
                        wide=abs(xy[J["lank"]][0] - xy[J["rank"]][0]) / h,   # wide stance
                        bend=(hip[1] - sh[1]) / h))                  # torso length on screen
    out.sort(key=lambda q: -q["h"])
    return out[:2]


def frame_features(poses_path, W, H, fps=POSE_FPS):
    """Per frame: wrist, knee, wide, bend, hip speed, people, wrist swing speed (NaN where unseen)."""
    near = 80 * POSE_LONG / 960
    frames = [_people(l, W, H) for l in open(poses_path)]
    F = np.full((len(frames), 7), np.nan)
    for i, ps in enumerate(frames):
        F[i, 5] = len(ps)
        if not ps:
            continue
        F[i, :4] = [np.nanmax([p[k] for p in ps]) if k != "knee" and k != "bend" else
                    np.nanmin([p[k] for p in ps]) for k in ("wrist", "knee", "wide", "bend")]
        if i == 0 or not frames[i - 1]:
            continue
        hipv, swing = [], [0.0]
        for p in ps:
            q = min(frames[i - 1], key=lambda q: np.abs(q["hip"] - p["hip"]).sum())
            if np.abs(q["hip"] - p["hip"]).sum() > near:
                continue
            hipv.append(np.linalg.norm(q["hip"] - p["hip"]) / p["h"] * fps)
            for w in ("lwr", "rwr"):
                if p["c"][J[w]] > .3 and q["c"][J[w]] > .3:
                    d = (p["xy"][J[w]] - p["hip"]) - (q["xy"][J[w]] - q["hip"])
                    swing.append(np.linalg.norm(d) / p["h"] * fps)
        F[i, 4] = max(hipv) if hipv else np.nan
        F[i, 6] = max(swing)
    return F


def _fill(x):
    x = x.copy(); bad = np.isnan(x)
    if bad.all():
        return np.zeros_like(x)
    idx = np.where(~bad, np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    x = x[idx]
    x[np.isnan(x)] = np.nanmedian(x)
    return x


def window_features(F, cov, fps=POSE_FPS):
    n = min(len(F), len(cov))
    base = dict(wrist=_fill(F[:n, 0]), knee=_fill(F[:n, 1]), wide=_fill(F[:n, 2]), bend=_fill(F[:n, 3]),
                hipv=np.clip(_fill(F[:n, 4]), 0, 5), npeople=_fill(F[:n, 5]),
                swing=np.clip(np.nan_to_num(F[:n, 6]), 0, 30), cov=np.asarray(cov[:n], float))
    cols, names = [], []
    for k in BASE:
        v = base[k]
        for w in WINDOWS:
            L = int(w * fps)
            mean = uniform_filter1d(v, L)
            sd = np.sqrt(np.maximum(uniform_filter1d(v * v, L) - mean ** 2, 0))
            cols += [mean, maximum_filter1d(v, L), minimum_filter1d(v, L), sd]
            names += [f"{k}_{w}s_{s}" for s in STATS]
    return np.stack(cols, 1), names


# ---------------------------------------------------------------- model
def model_path():
    own = Path.cwd() / "models" / "players.json"
    return own if own.exists() else HERE / "players.json"


def predict(X, model):
    z = (X - np.array(model["mean"])) / np.array(model["scale"])
    return 1 / (1 + np.exp(-(z @ np.array(model["coef"]) + model["intercept"])))


def label_mask(n, rally, pause, fps=POSE_FPS):
    y = np.full(n, -1); t = np.arange(n) / fps
    for a, b in rally:
        y[(t >= a) & (t < b)] = 1
    for a, b in pause:
        y[(t >= a) & (t < b)] = 0
    return y


def train(runs_dir):
    """Fit the model on every labels/*.json whose run has features cached. Needs scikit-learn."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    Xs, ys, used = [], [], []
    for lab in sorted((Path.cwd() / "labels").glob("*.json")):
        L = json.loads(lab.read_text())
        feat = runs_dir / L["stem"] / "players.npz"
        if not feat.exists():
            print(f"  skip {lab.name}: run `badminton-rallies players runs/{L['stem']}` first")
            continue
        z = np.load(feat)
        X = z["X"]; y = label_mask(len(X), L["rally"], L["pause"])
        keep = (y >= 0) & (np.arange(len(X)) % 3 == 0)   # every 3rd frame: neighbours are near-copies
        Xs.append(X[keep]); ys.append(y[keep]); used.append(L["stem"])
    if not Xs:
        raise SystemExit("No labelled runs with features: nothing to train on.")
    X, y = np.concatenate(Xs), np.concatenate(ys)
    sc = StandardScaler().fit(X)
    lr = LogisticRegression(C=0.1, max_iter=3000).fit(sc.transform(X), y)
    model = dict(trained_on=used, samples=int(len(y)), rally_share=round(float(y.mean()), 3),
                 features=window_features(np.zeros((1, 7)), np.zeros(1))[1],
                 mean=sc.mean_.tolist(), scale=sc.scale_.tolist(),
                 coef=lr.coef_[0].tolist(), intercept=float(lr.intercept_[0]))
    dst = Path.cwd() / "models" / "players.json"
    dst.parent.mkdir(exist_ok=True)
    dst.write_text(json.dumps(model, indent=1), encoding="utf-8")
    print(f"Trained on {', '.join(used)}: {len(y)} samples, {y.mean():.0%} rally. Saved {dst}")
    return model


# ---------------------------------------------------------------- rallies
def runs_from_prob(p, fps=POSE_FPS):
    """Hysteresis on the smoothed probability -> (rallies, maybes) as (start_s, end_s, mean_p)."""
    ps = uniform_filter1d(p, max(1, int(SMOOTH * fps)))
    segs, on, a = [], False, 0
    for i, v in enumerate(ps):
        if not on and v > ON:
            on, a = True, i
        elif on and v < OFF:
            on = False; segs.append([a, i])
    if on:
        segs.append([a, len(ps)])
    merged = []
    for s in segs:
        if merged and (s[0] - merged[-1][1]) / fps < JOIN:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    rallies = [(a / fps, b / fps, float(ps[a:b].mean())) for a, b in merged if (b - a) / fps >= MIN_LEN]
    short = [(a / fps, b / fps, float(ps[a:b].mean())) for a, b in merged if (b - a) / fps < MIN_LEN]
    # near misses: bursts above MAYBE_PEAK that never reached ON
    lo = ps > MAYBE_PEAK
    edges = np.flatnonzero(np.diff(np.r_[0, lo.astype(int), 0]))
    for a, b in zip(edges[::2], edges[1::2]):
        if ps[a:b].max() <= ON and (b - a) / fps >= 1.5:
            short.append((a / fps, b / fps, float(ps[a:b].mean())))
    return rallies, sorted(short)


def segment_players(p, cov, duration, pre, post):
    rallies, maybes = runs_from_prob(p)
    fps = POSE_FPS
    out = []
    for a, b, s in rallies:
        out.append(dict(serve=round(a, 2), last_flight=round(b, 2), span=round(b - a, 2),
                        flight_time=round(float(cov[int(a * fps):int(b * fps)].sum() / fps), 2),
                        score=round(s, 2), keep=True))
    for a, b, s in maybes:
        if all(b + post < r["serve"] - pre or a - pre > r["last_flight"] + post for r in out):
            out.append(dict(serve=round(a, 2), last_flight=round(b, 2), span=round(b - a, 2),
                            flight_time=round(float(cov[int(a * fps):int(b * fps)].sum() / fps), 2),
                            score=round(s, 2), keep=False, maybe=True,
                            note="short or half-active burst: a short point?"))
    out.sort(key=lambda r: r["serve"])
    for i, r in enumerate(out):
        r["id"] = i + 1
        r["in"] = round(max(0.0, r["serve"] - pre), 2)
        r["out"] = round(min(duration, r["last_flight"] + post), 2)
    kept = [r for r in out if r["keep"]]
    for r0, r1 in zip(kept, kept[1:]):
        if r0["out"] > r1["in"]:
            mid = round((r0["last_flight"] + r1["serve"]) / 2, 2)
            r0["out"], r1["in"] = mid, mid
    return out
