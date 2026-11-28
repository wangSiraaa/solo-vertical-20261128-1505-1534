"""Synthetic audio content: deterministic, audibly distinct segments.

Each *segment* of a *volume* is a short tone whose pitch and amplitude depend
deterministically on (volume, segment index), so exported WAVs are easy to
tell apart by ear and by hash.  Bytes are fully reproducible from the seed.
"""
from __future__ import annotations

import hashlib
import io
import math
import struct
import wave
from dataclasses import dataclass

SAMPLE_RATE = 8000  # 8 kHz mono: tiny files, still perfectly playable.


@dataclass(frozen=True)
class SegmentSpec:
    volume_id: str
    index: int
    duration_s: float
    freq_hz: float
    amp: float

    @property
    def n_samples(self) -> int:
        return int(round(self.duration_s * SAMPLE_RATE))


def _segment_spec(volume_index: int, seg_index: int, duration_s: float) -> SegmentSpec:
    # distinct pitch per (volume, segment); stay in a comfortable 300–1200 Hz band
    base = 300 + 70 * volume_index
    freq = base + 55 * seg_index
    amp = 0.30 + 0.02 * (volume_index + seg_index) % 0.25
    return SegmentSpec(
        volume_id=f"V{volume_index + 1}",
        index=seg_index,
        duration_s=duration_s,
        freq_hz=float(freq),
        amp=float(min(amp, 0.55)),
    )


def render_pcm(spec: SegmentSpec) -> bytes:
    """Return 16-bit little-endian mono PCM for the segment."""
    n = spec.n_samples
    buf = bytearray(2 * n)
    w = 2.0 * math.pi * spec.freq_hz / SAMPLE_RATE
    # short 20 ms fade in/out so exports don't click
    fade = int(0.020 * SAMPLE_RATE)
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = max(0.0, (n - i) / fade)
        s = spec.amp * env * math.sin(w * i)
        v = int(max(-1.0, min(1.0, s)) * 32767)
        struct.pack_into("<h", buf, 2 * i, v)
    return bytes(buf)


def to_wav_bytes(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return bio.getvalue()


def render_wav(spec: SegmentSpec) -> bytes:
    return to_wav_bytes(render_pcm(spec))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Volume layout: segments are laid out sequentially on the tape.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Segment:
    volume_id: str
    index: int
    duration_s: float
    tape_offset_s: float   # tape position where the segment starts
    spec: SegmentSpec

    @property
    def tape_end_s(self) -> float:
        return self.tape_offset_s + self.duration_s


@dataclass(frozen=True)
class Volume:
    id: str
    title: str
    segments: tuple[Segment, ...]

    @property
    def tape_length_s(self) -> float:
        return self.segments[-1].tape_end_s if self.segments else 0.0


def build_volume(volume_index: int, title: str, n_segments: int,
                 duration_s: float = 6.0, gap_s: float = 1.0) -> Volume:
    segs = []
    offset = 0.0
    for j in range(n_segments):
        spec = _segment_spec(volume_index, j, duration_s)
        segs.append(Segment(
            volume_id=f"V{volume_index + 1}",
            index=j,
            duration_s=duration_s,
            tape_offset_s=offset,
            spec=spec,
        ))
        offset += duration_s + gap_s
    return Volume(id=f"V{volume_index + 1}", title=title, segments=tuple(segs))
