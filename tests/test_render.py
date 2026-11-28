import shutil
import tempfile
import unittest
from pathlib import Path

from showmarket.events import EventLog
from showmarket.media import MediaLibrary, deliver, make_order
from showmarket.outcomes import ATOMS, UNIVERSE, project

_HAVE_CONVERT = shutil.which("convert") is not None
_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
_HAVE_FONT = Path(_FONT).exists()


def tiny_library():
    lib = MediaLibrary()
    lib.add_segment("open", role="opening")
    lib.add_clip("open", "open_A1", "opening/a1", project(UNIVERSE, "A", 1))
    lib.add_clip("open", "open_A0", "opening/a0", project(UNIVERSE, "A", 0))
    lib.add_segment("main", role="main", depends_on="open")
    for a, b in ATOMS:
        lib.add_clip("main", f"main_A{a}B{b}", f"feature/a{a}b{b}", frozenset({(a, b)}))
    return lib


@unittest.skipUnless(_HAVE_CONVERT and _HAVE_FONT, "needs ImageMagick + DejaVu font")
class TestRender(unittest.TestCase):
    def test_render_produces_gif_and_manifest(self):
        from showmarket.render import render_film

        lib = tiny_library()
        ev = EventLog()
        ev.resolve((1, 1))
        pl = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "reel.gif"
            man = Path(d) / "reel.json"
            manifest = render_film(
                lib, pl, out, manifest_path=man, final_label="A1B1",
                frames_per_segment=1,
            )
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 1000)
            # GIF magic
            self.assertEqual(out.read_bytes()[:6], b"GIF89a")
            self.assertTrue(man.exists())
            self.assertEqual([e["segment"] for e in manifest["entries"]],
                             ["open", "main"])
            self.assertTrue(manifest["playable"])

    def test_render_rejects_missing_clip(self):
        from showmarket.render import RenderError, render_film

        lib = tiny_library()
        ev = EventLog()
        ev.resolve((1, 1))
        pl = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        # Corrupt the manifest to point at a non-existent clip.
        pl.entries[0].clip_id = "ghost"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RenderError):
                render_film(lib, pl, Path(d) / "x.gif")

    def test_render_rejects_out_of_stock(self):
        from showmarket.render import RenderError, render_film

        lib = tiny_library()
        ev = EventLog()
        ev.resolve((1, 1))
        pl = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        lib.set_stock("main_A1B1", False)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RenderError):
                render_film(lib, pl, Path(d) / "x.gif")

    def test_render_rejects_dependency_violation(self):
        from showmarket.render import RenderError, render_film

        lib = tiny_library()
        ev = EventLog()
        ev.resolve((1, 1))
        pl = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        # Put main before open in the manifest.
        pl.entries.reverse()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RenderError):
                render_film(lib, pl, Path(d) / "x.gif")


if __name__ == "__main__":
    unittest.main()
