# Contributing

Bug reports from other halls, cameras and computers are the most useful thing you can send.

## Reporting a bad cut

Open an issue with:

- the command you ran and what it printed
- your computer, and the video's size, frame rate and codec
- the camera position (behind the baseline, side-on, corner; high or low) and whether other courts are in view
- a few times where it went wrong, such as "4:28 is one rally but came out as two"

**Don't post footage or stills of other people without their permission.** The files in `runs/` contain the video's
folder path, so check for your name before attaching one.

## Changing the code

```bash
git clone https://github.com/jeremiahdanielregalario/badminton-rallies
cd badminton-rallies
uv run run.py --help
uv run --with numpy --with scipy --with pillow python -m unittest discover tests
```

The tests make their own small video, so no footage is needed. If you change a default, say in the pull request
which recordings you tried it on (angle, hall, length) and how many rallies it got right before and after.
