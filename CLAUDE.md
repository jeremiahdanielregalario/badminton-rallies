# Badminton Rallies: working rules

Cuts badminton recordings into rally reels. The code is the `badminton_rallies/` package; `run.py` runs it without
installing. The `badminton-rallies` skill in `.claude/skills/` walks through cutting a video.

- Source recordings are only ever read. Never modify, move or delete them.
- Media and personal details never go into git. `runs/`, `renders/`, `notes/` and `CLAUDE.local.md` are ignored;
  check `git status` before committing.
- Run `python -m unittest discover tests` after changing code. It needs ffmpeg and takes about 10 seconds.
- Keep it working on macOS, Windows and Linux: no fixed paths, `encoding="utf-8"` when reading or writing text.
  `players` mode is the one macOS-only part.
- The version is in both `badminton_rallies/__init__.py` and `.claude-plugin/plugin.json`: change them together.
