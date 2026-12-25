"""Run with: python -m unittest discover tests   (needs ffmpeg; makes its own tiny video)."""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from badminton_rallies import cli, sheets

W, H, FPS, SECONDS = 640, 480, 30, 24
RALLIES = [(3.0, 8.0), (14.0, 20.0)]        # shuttle in the air


def run(*args):
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["badminton-rallies", *map(str, args)]), contextlib.redirect_stdout(out):
        cli.main()
    return out.getvalue()


def make_video(path):
    """A white dot flying back and forth in arcs over a dark court, plus a bar whose length is the time."""
    p = subprocess.Popen([cli.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", "sine=300", "-shortest", "-c:v", "libx264",
                          "-g", str(FPS), "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], stdin=subprocess.PIPE)
    for i in range(SECONDS * FPS):
        t = i / FPS
        f = np.full((H, W), 40, np.uint8)
        f[-20:, :int(W * t / SECONDS)] = 90
        for a, b in RALLIES:
            if a <= t < b:
                shot, u = divmod(t - a, 1.0)
                x = 60 + 500 * (u if shot % 2 == 0 else 1 - u)
                y = 300 - 800 * u * (1 - u)
                f[int(y):int(y) + 5, int(x):int(x) + 5] = 250
        p.stdin.write(f.tobytes())
    p.stdin.close()
    assert p.wait() == 0


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir, cls.cwd = Path(cls.tmp.name).resolve() / "my games", os.getcwd()
        cls.dir.mkdir(); os.chdir(cls.dir)
        cls.video = cls.dir / "match 1.mp4"
        make_video(cls.video)
        run("analyze", cls.video)
        cls.run_dir = cls.dir / "runs" / "match 1"
        cls.found = json.loads((cls.run_dir / "rallies.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.cwd); cls.tmp.cleanup()

    def test_finds_both_rallies(self):
        kept = [r for r in self.found["rallies"] if r["keep"]]
        self.assertEqual(len(kept), len(RALLIES))
        for r, (a, b) in zip(kept, RALLIES):
            self.assertAlmostEqual(r["serve"], a, delta=0.5)
            self.assertAlmostEqual(r["last_flight"], b, delta=0.5)

    def test_render_copies_the_stream(self):
        run("render", self.run_dir / "rallies.json", "--version", "t1")
        reel = self.dir / "renders" / "match 1-rallies-t1-4x3.mp4"
        self.assertEqual(len(list((self.dir / "renders" / "match 1-rallies-t1").glob("rally-*.mp4"))), 2)
        planned = sum(r["out"] - r["in"] for r in self.found["rallies"] if r["keep"])
        self.assertAlmostEqual(cli.probe(reel)["duration"], planned, delta=2.2)   # up to 1 s lead-in per clip
        self.assertEqual(cli.source_video_stream(reel)["codec_name"], "h264")

    def test_encode_keeps_exact_starts(self):
        run("render", self.run_dir / "rallies.json", "--version", "t2", "--quality", "encode", "--reel-only")
        planned = sum(r["out"] - r["in"] for r in self.found["rallies"] if r["keep"])
        self.assertAlmostEqual(cli.probe(self.dir / "renders" / "match 1-rallies-t2-4x3.mp4")["duration"], planned, delta=0.2)

    def test_stills_show_the_time_on_their_label(self):
        for start in (0.0, 5.3):
            for t, im in sheets.grab(self.video, start, 2, 4, "null", W, H):
                bar = (np.asarray(im)[-10, :, 1] > 65).sum() / W * SECONDS
                self.assertAlmostEqual(bar, t, delta=0.07)

    def test_sheets(self):
        lst = self.dir / "list.txt"
        lst.write_text("0:03 0:08\n0:14 0:20\n")
        self.assertEqual(run("sheet", self.video).count(".jpg"), 1)
        self.assertEqual(run("sheet", self.video, "--every", 2, "--cols", 3, "--rows", 2, "--crop", "0,0,1,1").count(".jpg"), 2)
        self.assertEqual(run("sheet", self.video, "--list", lst).count("check-"), 1)

    def test_set(self):
        lst = self.dir / "one.txt"
        lst.write_text("# my list\n0:14 0:20.5 in=0:13.2 serve not returned\n")
        with mock.patch.object(cli, "run_dir_for", lambda v: self.dir / "runs" / "copy"):
            run("analyze", self.video)
        out = run("set", self.dir / "runs" / "copy", lst)
        r, = json.loads((self.dir / "runs" / "copy" / "rallies.json").read_text(encoding="utf-8"))["rallies"]
        self.assertEqual((r["in"], r["out"], r["note"]), (13.2, 22.0, "serve not returned"))
        self.assertIn("The tracker also saw a shuttle here", out)      # the first rally was left out


class Rules(unittest.TestCase):
    def cover(self, *spans, dur=60):
        cov = np.zeros(dur * cli.ANALYSIS_FPS, np.uint8)
        for a, b in spans:
            cov[int(a * cli.ANALYSIS_FPS):int(b * cli.ANALYSIS_FPS)] = 1
        return cli.segment(cov, dur, **cli.DEFAULTS)

    def test_pass_back_is_a_maybe(self):
        r = self.cover((5, 12), (20, 21.2), (30, 36))
        self.assertEqual([x["keep"] for x in r], [True, False, True])

    def test_short_gap_joins_and_padding_never_overlaps(self):
        self.assertEqual(len(self.cover((5, 10), (12, 17))), 1)
        a, b = self.cover((5, 10), (13.2, 18))
        self.assertLessEqual(a["out"], b["in"])

    def test_bad_lists_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for text in ("", "0:10", "0:10 0:09", "0:10 0:15\n0:14 0:20", "ten 0:15"):
                p = Path(d) / "l.txt"; p.write_text(text)
                with self.assertRaises(SystemExit):
                    cli.read_list(p)


if __name__ == "__main__":
    unittest.main()
