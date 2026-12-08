"""Restore desk: schedule drives, swap tapes, read sequentially, limited buffer.

The desk learns (only after the content is truly renewed) the number of tape
drives, where each wanted segment sits on the tape, and two auditors' requests
(segment + deadline).  It must:

  * move tapes between drives (换卷 / load / swap),
  * read sequentially through the tape (顺读), or fast-wind to a position,
  * hold extracted audio in a *limited* temp store until pickup,
  * export each picked-up segment as a real, playable WAV.

All times are seconds from t=0.  Distances on tape are real seconds of audio;
fast-wind runs at `wind_mult`x real time.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .audio import Volume, render_wav, digest


@dataclass(frozen=True)
class Request:
    id: str
    auditor: str
    volume_id: str
    seg_index: int
    deadline_s: float


@dataclass
class Drive:
    id: str
    loaded: Optional[str] = None      # volume id currently mounted
    head_s: float = 0.0               # tape head position (seconds)
    free_s: float = 0.0               # when the drive becomes free


@dataclass
class ReadOp:
    request_id: str
    drive_id: str
    volume_id: str
    seg_index: int
    method: str                       # "seq" | "wind"
    load_s: float
    read_s: float
    start_s: float
    finish_s: float
    deadline_s: float
    seg_duration_s: float

    @property
    def on_time(self) -> bool:
        return self.finish_s <= self.deadline_s


@dataclass
class DeskResult:
    ops: list[ReadOp]
    buffer_peak_s: float
    buffer_capacity_s: float
    buffer_overflow_intervals: list[tuple[float, float, float]]
    exported: dict[str, str]          # request_id -> path
    missed: list[ReadOp] = field(default_factory=list)

    @property
    def all_on_time(self) -> bool:
        return all(op.on_time for op in self.ops)

    @property
    def feasible(self) -> bool:
        return self.all_on_time and not self.buffer_overflow_intervals


class RestoreDesk:
    def __init__(self, volumes: dict[str, Volume], num_drives: int,
                 load_time_s: float = 8.0, swap_time_s: float = 12.0,
                 wind_mult: float = 20.0, buffer_capacity_s: float = 30.0):
        self.volumes = volumes
        self.drives = [Drive(f"D{i+1}") for i in range(num_drives)]
        self.load_time_s = load_time_s
        self.swap_time_s = swap_time_s
        self.wind_mult = wind_mult
        self.buffer_capacity_s = buffer_capacity_s

    # -- cost model ------------------------------------------------------
    def _plan_read(self, drive: Drive, req: Request):
        vol = self.volumes[req.volume_id]
        seg = vol.segments[req.seg_index]
        load_s = 0.0
        head = drive.head_s
        if drive.loaded != req.volume_id:
            load_s = self.load_time_s if drive.loaded is None else self.swap_time_s
            head = 0.0
        dist = seg.tape_offset_s - head
        if dist >= 0:
            seq = dist + seg.duration_s                    # read through (顺读)
            wind = dist / self.wind_mult + seg.duration_s  # fast-wind then play
            if seq <= wind:
                read_s, method = seq, "seq"
            else:
                read_s, method = wind, "wind"
        else:
            # need to rewind first
            read_s = abs(dist) / self.wind_mult + seg.duration_s
            method = "wind"
        return load_s, read_s, method, seg

    def schedule(self, requests: list[Request]) -> list[ReadOp]:
        """Greedy earliest-finish assignment, processed in deadline order.

        Drives are reset for every call so repeated schedules are independent
        (the desk is stateless between planning runs).
        """
        self.drives = [Drive(f"D{i+1}") for i in range(len(self.drives))]
        ops: list[ReadOp] = []
        for req in sorted(requests, key=lambda r: (r.deadline_s, r.id)):
            best = None  # (finish_s, drive, load, read, method, seg)
            for drv in self.drives:
                load_s, read_s, method, seg = self._plan_read(drv, req)
                finish = drv.free_s + load_s + read_s
                if best is None or finish < best[0]:
                    best = (finish, drv, load_s, read_s, method, seg)
            finish, drv, load_s, read_s, method, seg = best
            start = drv.free_s
            # update drive state
            if drv.loaded != req.volume_id:
                drv.loaded = req.volume_id
            drv.head_s = seg.tape_end_s
            drv.free_s = finish
            ops.append(ReadOp(
                request_id=req.id, drive_id=drv.id, volume_id=req.volume_id,
                seg_index=req.seg_index, method=method, load_s=load_s,
                read_s=read_s, start_s=start, finish_s=finish,
                deadline_s=req.deadline_s, seg_duration_s=seg.duration_s,
            ))
        return ops

    # -- buffer pressure -------------------------------------------------
    def buffer_profile(self, ops: list[ReadOp]) -> tuple[float, list[tuple[float, float, float]]]:
        """Each extracted segment occupies the temp store from finish_s until
        its deadline (pickup).  Return peak occupancy and overflow intervals."""
        events = []  # (time, delta)
        for op in ops:
            events.append((op.finish_s, +op.seg_duration_s))
            events.append((op.deadline_s, -op.seg_duration_s))
        events.sort(key=lambda e: (e[0], e[1]))  # release before acquire at equal t
        cur = 0.0
        peak = 0.0
        overflow: list[tuple[float, float, float]] = []
        open_at = None
        for t, d in events:
            cur += d
            if cur > self.buffer_capacity_s + 1e-9 and open_at is None:
                open_at = t
            if cur <= self.buffer_capacity_s + 1e-9 and open_at is not None:
                overflow.append((open_at, t, cur))
                open_at = None
            peak = max(peak, cur)
        if open_at is not None:
            overflow.append((open_at, float("inf"), cur))
        return peak, overflow

    # -- run + export ----------------------------------------------------
    def run(self, requests: list[Request], out_dir: str | Path) -> DeskResult:
        ops = self.schedule(requests)
        peak, overflow = self.buffer_profile(ops)
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        exported: dict[str, str] = {}
        missed: list[ReadOp] = []
        for op in ops:
            if not op.on_time:
                missed.append(op)
                continue
            vol = self.volumes[op.volume_id]
            seg = vol.segments[op.seg_index]
            wav = render_wav(seg.spec)
            fname = f"{op.request_id}_{op.volume_id}_s{op.seg_index}.wav"
            path = out / fname
            path.write_bytes(wav)
            exported[op.request_id] = str(path)
        return DeskResult(ops=ops, buffer_peak_s=peak,
                          buffer_capacity_s=self.buffer_capacity_s,
                          buffer_overflow_intervals=overflow,
                          exported=exported, missed=missed)

    @staticmethod
    def export_digest(path: str | Path) -> str:
        return digest(Path(path).read_bytes())
