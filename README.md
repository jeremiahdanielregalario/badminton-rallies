# Badminton Rallies

Turns a full badminton recording into a reel of just the rallies. Each clip runs from just before the
serve to a moment after the shuttle lands. A typical doubles match loses about half its length: 14
minutes of recording became an 8-minute reel.

- **Original quality.** The reel is copied straight out of your video, not re-encoded.
- **Private.** The tool runs on your computer, uploads nothing and only reads your recording.
- **Two ways to use it:** ask [Claude Code](https://claude.com/claude-code) to cut your video, or run the
  commands yourself.

## How accurate is it?

The automatic tracker gives you a good first cut, not a finished one. On five doubles matches that were also
cut by eye (285 rallies), it missed about 1 rally in 5 or marked it only as a "maybe". Those were mostly
short points and serves that weren't returned. So there are two ways to finish the job:

- **Review page:** watch the cuts in your browser, then drop, trim or add rallies.
- **Claude Code skill:** Claude makes timestamped stills of the match, finds each serve and landing by eye, and
  writes the list. This is slower but gives much better cuts. It needs a Claude plan or API account, and the
  stills Claude looks at are sent to Anthropic like anything else you show it.

## Install

You need [ffmpeg](https://ffmpeg.org) and [uv](https://docs.astral.sh/uv/getting-started/installation/):

| | |
|---|---|
| macOS | `brew install ffmpeg uv` |
| Windows | `winget install Gyan.FFmpeg astral-sh.uv` |
| Linux | `sudo apt install ffmpeg`, then install uv from its site |

### As a Claude Code skill

In Claude Code:

```
/plugin install badminton-rallies --marketplace jeremiahdanielregalario/badminton-rallies
```

(If Claude Code doesn't recognise that, update it first.) Then ask: *"Cut my badminton video ~/Movies/match.mp4 into rallies."*

### As a command

```bash
uv tool install git+https://github.com/jeremiahdanielregalario/badminton-rallies
```

`pipx install git+https://...` works too. To run it without installing, clone the repo and use
`uv run run.py` in place of `badminton-rallies`.

> The `rallycut` package on PyPI is a different project.

## Use it from the command line

```bash
badminton-rallies analyze match.mp4                 # find the rallies
```

Open `runs/match/review.html` in Safari or Chrome, fix the cuts, and click **Download edited rallies.json**.
The page shows the exact command to run next, which looks like this:

```bash
badminton-rallies render ~/Downloads/match-rallies.json
```

The reel and one clip per rally land in `renders/`. To skip the review, run `badminton-rallies all match.mp4`.

On an Apple silicon Mac, analyzing takes about a third of the video's length and rendering takes seconds.

### Cutting by eye

For the best cuts, make contact sheets and list the points yourself:

```bash
badminton-rallies sheet match.mp4                    # the whole match, 2 stills per second
badminton-rallies sheet match.mp4 --list points.txt  # 8 stills around every serve and landing
badminton-rallies set runs/match points.txt          # use your list, and show what it may have missed
badminton-rallies render runs/match/rallies.json
```

`points.txt` has one rally per line, serve then landing:

```
0:25.6 0:29.6
0:37.4 0:38.5   serve not returned
7:16.2 7:21.2   in=7:15.9 someone blocked the lens before the serve
```

`badminton-rallies COMMAND --help` lists every option, and [docs/tuning.md](docs/tuning.md) says when to use them.

## Filming tips

- **Keep the camera still.** Panning or zooming breaks the tracking.
- **Frame only your court if you can.** Other games in the background confuse the tracker the most.
- **Go high and behind the baseline.** Serves are hard to see from a low or side-on camera.
- **Avoid a bright white background.** The shuttle has to stand out from the wall.

## What works where

| | macOS | Windows, Linux |
|---|---|---|
| Analyze, review, sheets, render | yes | yes (tested automatically on a small made-up video) |
| `players` mode, for halls with other courts in view | yes, experimental | no: it uses Apple's body-pose detector |

So far it has only been used on real matches filmed on one camera (1440×1920, 60 fps HEVC), on a Mac. It hasn't
been tried on tennis, squash or other racket sports. If it fails on your video, please
[open an issue](https://github.com/jeremiahdanielregalario/badminton-rallies/issues).

## More

- [How it works](docs/how-it-works.md)
- [Tuning](docs/tuning.md)
- [Contributing](CONTRIBUTING.md)

[MIT licence](LICENSE).
