# How it works

See also [Tuning](tuning.md).

## Why not audio

A camera's microphone barely picks up the hits, and neighbouring courts add hits of their own. So the detector
watches the shuttle instead.

## Steps

1. **Stream frames.** ffmpeg decodes at 30 fps, in grey, with the long side at 640 px, straight into Python. No
   temporary video is written.
2. **Find shuttle candidates.** A pixel counts if it is brighter than in both the previous and the next frame: a small
   bright object passing through. Large moving areas (players, rackets) are masked out, plus a margin around them.
3. **Fit flights.** In every half-second window, RANSAC looks for a smooth curve through those blobs, supported by at
   least 7 frames. A window with a curve means the shuttle is in flight.
4. **Group into rallies.** Flights merge into one rally when the gaps are at most `--max-gap`. Bursts shorter than
   `--min-span` are set aside as **maybes** (`keep: false`). They are usually the shuttle being tapped back to the
   server, sometimes a short point with a low shuttle.
5. **Pad.** Each rally gets `--pre` seconds before the serve and `--post` seconds after the last flight (the landing).
6. **Review, then render.** The edited list goes to `render`, which copies each clip out of the source and joins them.
   See [Quality](tuning.md#quality).

`set` skips steps 3 to 5 and uses serves and landings you list yourself.

## Files it writes

Everything goes into the folder you run it from.

- `runs/<video>/rallies.json`: each entry has `in`/`out` (the cut), `serve` and `last_flight` (what was detected or
  listed), `flight_time`, `keep`, and `maybe` for the bursts that were set aside.
- `runs/<video>/review.html`: video, timeline and rally list. Keys: Space play/pause, ←/→ ±0.5 s, N/P next/previous
  rally, I/O set in/out at the playhead, X keep/drop, Enter play rally.
- `runs/<video>/sheets/`: contact sheets.
- `renders/<video>-rallies-<version>-<aspect>.mp4`: the reel.
- `renders/<video>-rallies-<version>/rally-NN.mp4`: one clip per rally.

## Players mode (macOS, experimental)

`badminton-rallies players runs/<video>` tells rallies from pauses by how the near players move, for halls where other
courts are in view. See [Tuning](tuning.md#players-mode) and `badminton_rallies/players.py`.

## Limits

- It needs a fixed camera. Panning or zooming produces false flights.
- A shuttle in front of a player's body is masked, so flat exchanges get less coverage. Short, flat points can end up
  among the maybes, and a pass-back right before a serve can make a clip start a few seconds early.
- The shuttle has to stand out: a white shuttle against a bright white wall detects poorly.
- It can't tell whose shuttle it sees when other courts are in view.
