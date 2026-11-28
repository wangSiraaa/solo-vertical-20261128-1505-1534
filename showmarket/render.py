"""Receiver-side assembly of a short film from a :class:`Playlist`.

The playlist is the *material manifest*.  This module is the receiver: it
re-validates the manifest against the library (every clip exists, is in stock,
and dependency order holds) and then actually splices the segments into a short
animated film (GIF) with ImageMagick.  It also emits a JSON manifest alongside
the film so the shipment is auditable.

No ffmpeg is required; ImageMagick's ``convert`` is used to compose frames and
stitch them into an animated GIF, which is a genuine, playable short film.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .media import MediaLibrary, Playlist

ROLE_ACCENT = {
    "opening": "#7ef0c0",
    "main": "#ffd166",
    "credits": "#7aa2ff",
}
ACCENT_FALLBACK = "#7ef0c0"
BG = "#0b1020"
PANEL = "#131a30"
MUTED = "#9fb3d1"
DIM = "#55688a"

_FONT_CANDIDATES = {
    "sans": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ],
}


class RenderError(Exception):
    pass


def _font(kind: str) -> str:
    env = os.environ.get(f"SHOWMARKET_FONT_{kind.upper()}")
    if env and os.path.exists(env):
        return env
    for p in _FONT_CANDIDATES[kind]:
        if os.path.exists(p):
            return p
    raise RenderError(
        f"no {kind} font found; set SHOWMARKET_FONT_{kind.upper()} to a .ttf path"
    )


def _convert_bin() -> str:
    exe = shutil.which("convert")
    if not exe:
        raise RenderError("ImageMagick 'convert' not found on PATH")
    return exe


def _validate(library: MediaLibrary, playlist: Playlist) -> None:
    """Re-check the manifest is physically playable and dependency-ordered."""
    seen: set[str] = set()
    for entry in playlist.entries:
        seg = library.segments.get(entry.segment_id)
        if seg is None:
            raise RenderError(f"manifest references unknown segment {entry.segment_id!r}")
        clip = next((c for c in seg.clips if c.clip_id == entry.clip_id), None)
        if clip is None:
            raise RenderError(
                f"segment {entry.segment_id!r} has no clip {entry.clip_id!r}"
            )
        if not clip.stocked(playlist.coverage):
            raise RenderError(f"clip {entry.clip_id!r} is not in stock for shipment")
        if seg.depends_on is not None and seg.depends_on not in seen:
            raise RenderError(
                f"segment {entry.segment_id!r} is scheduled before its dependency "
                f"{seg.depends_on!r}"
            )
        seen.add(entry.segment_id)


def _render_frame(out_path: Path, **kw) -> None:
    sans = _font("sans")
    mono = _font("mono")
    W, H = 640, 360
    bar_x0, bar_x1, bar_y = 28, 612, 322
    progress = kw["progress"]
    accent = kw["accent"]
    filled = int(bar_x0 + (bar_x1 - bar_x0) * max(0.0, min(1.0, progress)))
    cmd = [
        _convert_bin(), "-size", f"{W}x{H}", f"xc:{BG}",
        "-fill", accent, "-draw", f"rectangle 0,0 {W},8",
        "-fill", PANEL, "-draw", f"roundrectangle 20,40 620,250 14,14",
        "-fill", "#1a2340", "-draw", f"rectangle {bar_x0},{bar_y} {bar_x1},{bar_y+10}",
        "-fill", accent, "-draw", f"rectangle {bar_x0},{bar_y} {filled},{bar_y+10}",
        "-fill", accent, "-draw", f"roundrectangle 528,20 616,44 10,10",
        "-font", mono, "-fill", BG, "-pointsize", "13", "-gravity", "NorthWest",
        "-annotate", "+538+26", kw["badge"],
        "-font", sans, "-fill", accent, "-pointsize", "15", "-annotate", "+44+62", kw["title"],
        "-font", sans, "-fill", "#ffffff", "-pointsize", "34", "-annotate", "+44+96", kw["subtitle"],
        "-font", mono, "-fill", MUTED, "-pointsize", "15", "-annotate", "+44+162", f"clip     {kw['clip_id']}",
        "-font", mono, "-fill", MUTED, "-pointsize", "15", "-annotate", "+44+186", f"content  {kw['content']}",
        "-font", mono, "-fill", DIM, "-pointsize", "15", "-annotate", "+44+210", f"role     {kw['role']}",
        "-font", mono, "-fill", DIM, "-pointsize", "13", "-gravity", "SouthEast",
        "-annotate", "+28+22", kw["footer"],
        str(out_path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RenderError(f"convert failed: {r.stderr.strip()}")


def _card(out_path: Path, *, headline: str, sub: str, accent: str, footer: str,
          lines: list[str]) -> None:
    sans = _font("sans")
    mono = _font("mono")
    W, H = 640, 360
    cmd = [
        _convert_bin(), "-size", f"{W}x{H}", f"xc:{BG}",
        "-fill", accent, "-draw", f"rectangle 0,0 {W},8",
        "-fill", PANEL, "-draw", f"roundrectangle 20,40 620,300 14,14",
        "-font", sans, "-fill", accent, "-pointsize", "16", "-gravity", "NorthWest",
        "-annotate", "+44+66", headline,
        "-font", sans, "-fill", "#ffffff", "-pointsize", "32", "-annotate", "+44+108", sub,
    ]
    y = 168
    for ln in lines:
        cmd += ["-font", mono, "-fill", MUTED, "-pointsize", "16",
                "-annotate", f"+44+{y}", ln]
        y += 26
    cmd += ["-font", mono, "-fill", DIM, "-pointsize", "13", "-gravity", "SouthEast",
            "-annotate", "+28+22", footer, str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RenderError(f"convert failed: {r.stderr.strip()}")


def render_film(
    library: MediaLibrary,
    playlist: Playlist,
    out_path: str | Path,
    *,
    title: str = "SHOW MARKET",
    subtitle: str = "",
    final_label: str = "",
    manifest_path: str | Path | None = None,
    frames_per_segment: int = 3,
    delay_cs: int = 28,
) -> dict:
    """Splice ``playlist`` into an animated GIF and write a JSON manifest.

    Returns the manifest dict.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _validate(library, playlist)

    work = out_path.parent / f".{out_path.stem}_frames"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    frames: list[Path] = []
    foot = f"showmarket · {playlist.mode}"
    if final_label:
        foot = f"{final_label} · {foot}"

    # title card
    tp = work / "f000.png"
    _card(
        tp,
        headline="SHOW MARKET · PLAYABLE MATERIAL",
        sub=title,
        accent=ACCENT_FALLBACK,
        footer=foot,
        lines=[
            f"mode      {playlist.mode}",
            f"segments  {len(playlist.entries)}",
            f"omitted   {len(playlist.omissions)}",
            (f"final     {final_label}" if final_label else "final     (still deciding)"),
        ],
    )
    frames.append(tp)

    n = len(playlist.entries)
    for i, entry in enumerate(playlist.entries):
        accent = ROLE_ACCENT.get(entry.role, ACCENT_FALLBACK)
        badge = f"{i + 1}/{n}"
        seg = library.segments[entry.segment_id]
        head = f"SEGMENT {i + 1:02d} · {seg.role.upper()}"
        if entry.substituted:
            head += "  (SUBSTITUTED)"
        for k in range(frames_per_segment):
            progress = (i + (k + 1) / frames_per_segment) / max(1, n)
            fp = work / f"f{len(frames):03d}.png"
            _render_frame(
                fp,
                accent=accent,
                badge=badge,
                title=head,
                subtitle=entry.segment_id,
                clip_id=entry.clip_id,
                content=entry.content,
                role=entry.role,
                progress=progress,
                footer=foot,
            )
            frames.append(fp)

    # end card
    ep = work / f"f{len(frames):03d}.png"
    omit_lines = [f"omit  {o.segment_id}: {o.reason}" for o in playlist.omissions] or [
        "all scheduled segments included"
    ]
    _card(
        ep,
        headline="END OF REEL",
        sub="end of short film",
        accent=ACCENT_FALLBACK,
        footer=foot,
        lines=[
            f"played    {len(playlist.entries)} segment(s)",
            *omit_lines[:4],
        ],
    )
    frames.append(ep)

    gif_cmd = [
        _convert_bin(), "-delay", str(delay_cs), "-loop", "0",
        *[str(f) for f in frames],
        str(out_path),
    ]
    r = subprocess.run(gif_cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RenderError(f"GIF assembly failed: {r.stderr.strip()}")

    manifest = playlist.as_dict()
    manifest["film"] = {
        "path": str(out_path),
        "frames": len(frames),
        "delay_cs": delay_cs,
        "title": title,
        "subtitle": subtitle,
        "final": final_label,
    }
    if manifest_path is not None:
        mp = Path(manifest_path)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    shutil.rmtree(work, ignore_errors=True)
    return manifest
