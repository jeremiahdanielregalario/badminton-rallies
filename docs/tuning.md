# Tuning

See also [How it works](how-it-works.md).

Re-running the rally rules on saved detections takes about a second, with no new video analysis:

```bash
badminton-rallies segment runs/<video> --pre 2 --post 2 --min-span 4
```

This rewrites `rallies.json`, so do it before any hand edits.

| Flag | Default | Raise it when | Lower it when |
|---|---|---|---|
| `--pre` | 1.5 s | you want more of the serve set-up | clips start too early |
| `--post` | 1.5 s | the landing gets cut off | clips linger after the point |
| `--max-gap` | 1.5 s | long rallies are split in two | a pass-back merges into the rally |
| `--min-span` | 2.5 s | pass-backs or warm-up taps sneak in | short points (serve faults, 2-shot kills) go missing |
| `--min-flight` | 1.0 s | noise produces fake rallies | real short rallies are dropped |
| `--max-span` | 90 s | a genuinely huge rally gets turned off | a warm-up slips through as a "rally" |

Flights less than 3 s apart always count as one rally, whatever the padding is, so raising `--pre` or `--post` never
glues two points together. If padded clips would overlap, they are split halfway.

## Camera angle

From behind the baseline, serves rise against the wall and `--pre 1.5` is enough. From the side, a far-side serve is
small and low and gets detected a shot late: use `--pre 3`. Check the first two or three starts by eye.

## Warm-ups

Minutes of non-stop hitting before the match are a warm-up, not a rally. Anything longer than `--max-span` is turned
off as a maybe. A shorter piece at the very start may still need turning off in the review page.

## Other courts in view

This is the hardest case: plain tracking kept over three quarters of the recording in one busy hall. A higher camera,
or one framed so only your court is in view, works much better than any setting. Otherwise, in order of accuracy:

1. **Cut by eye** (below).
2. **`players` mode**, if you're on a Mac.
3. **`segment --own-court`**: only shots that rise high or move fast in the picture start a rally, and the rest become
   maybes. It misses flat net rallies, and it depends on framing: from a corner angle it merged points. Compare it with
   the plain rules before choosing.

### Players mode

In a rally the near players stand wide and low, hold the racket up, lunge and swing. Between points they walk, stand
upright and bend for the shuttle. `badminton-rallies players runs/<video>` (after `analyze`) reads body poses with Apple
Vision, in about the length of the video, and turns that into a rally probability.

- The bundled model learned from one video: a low, centred camera behind the baseline. On parts of that video it hadn't
  seen, it got 81% of the time right. From a corner of another hall it was not usable.
- Typical errors: a player who holds a ready stance after the point reads as a rally, and a slow, upright rally reads as
  a pause.
- To train it for your hall, write `labels/<video>.json` (copy the format of the one in this repo) with `rally` and
  `pause` stretches in seconds, only where you're sure. Run `players` once for that video, then
  `badminton-rallies players-train`. It saves `models/players.json` in the current folder, which is then used instead of
  the bundled model. Training needs scikit-learn: install the tool with its `train` extra.

## Cutting by eye

The most accurate method, and the one the Claude Code skill uses.

1. `badminton-rallies sheet VIDEO` makes sheets of the whole match, 2 stills per second. A 14-minute match takes about a
   minute on an Apple silicon Mac.
2. List every serve and landing in a text file: `SERVE LANDING [in=T] [out=T] [note]`, one rally per line.
3. `badminton-rallies sheet VIDEO --list FILE` shows 8 stills around each one. Correct the times.
4. For unclear landings, look closer: `--start 4:07 --end 4:10 --fps 8 --width 600 --cols 4`, with `--crop` on the area
   that matters.
5. `badminton-rallies set runs/<video> FILE` writes the rally list. It also prints where the tracker saw a shuttle that
   your list doesn't cover. Check those stretches: most are pass-backs, but this is how missed points turn up.

What to look for:

- **Serve or pass-back?** Before a serve, all the players are set in their positions. In a pass-back, someone is walking or
  standing upright.
- **Quick scoops.** A player next to the landing can flick the shuttle straight back in under half a second. It looks like
  another shot, so check whether the other side catches it.
- **Someone crosses the lens near the end.** Look at the players once the view clears. The rally may still be going.
- **Someone blocks the lens just before the serve.** Set `in=` just after the first clear keyframe, because lossless starts
  snap back to the keyframe before `in`. To list keyframes:
  `ffprobe -v error -select_streams v:0 -skip_frame nokey -show_entries frame=pts_time -of csv=p=0 -read_intervals 430%440 VIDEO`
- **Serves that aren't returned** are still points. Keep them unless you don't want them.

## Render options

| Flag | Default | Notes |
|---|---|---|
| `--version` | `v1` | goes into the file names |
| `--quality` | `lossless` | see below |
| `--renders` | `renders/` beside `runs/` | where the reel and clips go |
| `--reel-only` | off | delete the per-rally clips after joining |

### Quality

- **`lossless` (default):** the original video and audio are copied untouched. The catch is that a clip can only start on a
  keyframe. Many cameras write one every second, so a clip may start up to 1 s early. It adds lead-in before the serve and
  never cuts any off. Ends stay exact.
- **`encode`:** exact starts. It re-encodes in the source's codec at 1.25× its bitrate and the audio as AAC 256 kbps, so it
  looks the same but takes longer.

## Why these defaults

- Gaps inside a real rally run up to about 1.5 s, when the shuttle passes in front of players. With 1.2 s, long rallies
  were split.
- There are usually more than 2 s between the landing and a pass-back, so a 1.5 s gap keeps pass-backs out of the endings.
- 1.5 s of `--post` shows the shuttle on the floor for about a second.
