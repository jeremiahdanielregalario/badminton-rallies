---
name: badminton-rallies
description: Cut a badminton recording into rallies, each from just before the serve to a moment after the shuttle lands, then join them into one reel in original quality. Use when the user asks to "cut my badminton video", "remove the dead time between rallies", "make a rallies reel", "split this game into points", or gives a recording of a badminton match to edit.
---

# Badminton rallies

What matters most is that every point is there, and that each clip starts before the serve and ends after the shuttle
lands. The tracker alone misses about 1 rally in 5, so use it as a cross-check and set the cuts by eye.

## Running the tool

Call it `RALLIES` below. Use the first of these that works:

1. `badminton-rallies`, if it's installed.
2. `uv run "$(cd "${CLAUDE_SKILL_DIR}" && pwd -P)/../../../run.py"`, from the copy this skill came with.
3. `uvx --from git+https://github.com/jeremiahdanielregalario/badminton-rallies badminton-rallies`, if only this file was copied.

It needs ffmpeg, and options 2 and 3 need [uv](https://docs.astral.sh/uv/). If either is missing, ask before installing it.

If there is a `CLAUDE.local.md` next to `run.py`, read it first: it holds this user's own preferences.

Outputs go into the current folder: `runs/<video>/` and `renders/`. Work from a folder the user is happy to have them in,
with free space for the reel and the clips (about the size of the video in total). Only read the recording: never modify,
move or delete it. `docs/tuning.md`, beside `run.py`, explains every flag.

## Steps

1. **Look first.** `RALLIES sheet VIDEO --every 30 --crop 0,0,1,1`, then read the sheet. Note:
   - **Is the camera fixed?** Panning breaks the tracker. Cutting by eye still works.
   - **Is there a warm-up?** Casual, non-stop hitting before the match isn't a rally.
   - **When do the players change ends?** Don't mistake the walk for play.
   - **Is the court in the middle of the picture?** Sheets show the middle half of the height. If the court is elsewhere,
     set `--crop x,y,w,h`.
2. **Analyze in the background:** `RALLIES analyze VIDEO`. On an Apple silicon Mac it takes about a third of the video's length.
3. **Read the whole match.** When `analyze` is done, `RALLIES sheet VIDEO` makes sheets at 2 stills per second. Read every
   sheet in order and list each point in a text file, one `SERVE LANDING` pair per line, such as `0:25.6 0:29.6`.
   - Before a serve, all the players are set and still. During a rally they stand wide and low, lunge and swing. After it
     they straighten up, lower their rackets, walk, or bend for the shuttle.
   - Hitting the shuttle back to the server is a pass-back, not a rally.
   - A serve that isn't returned is still a point: list it with the note `serve not returned`.
4. **Check every serve and landing up close.** `RALLIES sheet VIDEO --list FILE` gives 8 stills around each. Correct the times.
   For landings you still can't see, zoom in: `--start T --end T --fps 8 --width 600 --cols 4 --crop ...`. If the shuttle lands
   out of view, use the moment the players relax, and remember which ones those are.
5. **Write the cuts and cross-check them.** `RALLIES set runs/<video> FILE` pads each rally by 1.5 s on both sides. It also
   lists where the tracker saw a shuttle that your list doesn't cover. Look at each of those stretches, add any missed point,
   and run `set` again.
   - If someone blocks the lens just before a serve, add `in=T`. See "Cutting by eye" in `docs/tuning.md`.
6. **Render:** `RALLIES render runs/<video>/rallies.json`. The default copies the original quality. Because of that, clips can
   start up to a second early. Only use `--quality encode` if the user wants exact starts, and tell them it re-encodes.
7. **Verify the reel** before reporting:
   - `ffprobe` shows the same codec, size, rotation and frame rate as the source, and the length you expect.
   - `ffmpeg -v error -i REEL -map 0:v -map 0:a? -c copy -f null -` prints nothing.
   - There is one clip per rally. Check the first and last still of the clips you were unsure of.

**Quick version.** If the user only wants a rough cut, run `analyze`, check that a third to three quarters of the match was kept
(much more usually means a warm-up or other courts in view), and give them `runs/<video>/review.html` to fix in Safari or Chrome.
The page downloads an edited list and shows the command that renders it.

**Other courts in view.** The tracker can't tell whose shuttle it sees, so rely on cutting by eye. `players` mode (macOS only)
is experimental: see `docs/tuning.md`.

## Reporting

- Lead with the number of rallies, the reel's length, and that it's in original quality. Give the path: reels are often over 1 GB.
- List the endings you were least sure of with their times, plus serves that weren't returned and people crossing the lens.
- Say what you checked and what you didn't. Checking stills is not the same as watching the reel at full speed.
