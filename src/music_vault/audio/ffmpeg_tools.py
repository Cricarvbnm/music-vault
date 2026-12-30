"""FFmpeg resolution and single-pass transcode / linear-gain / 2-pass loudnorm processing."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..domain.models import ExportProfile, LoudnessInfo
from .loudness import (
    REPLAYGAIN_STANDARD_LUFS,
    LinearBakePlan,
    compute_linear_bake_plan,
    measure_loudness_ebur128,
    resolve_effective_sample_rate,
    retarget_loudness_info,
)

__all__ = [
    "AudioProcessResult",
    "measure_loudness_ebur128",
    "process_audio_to_local",
    "resolve_ffmpeg",
    "resolve_output_format",
]

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)
_LOUDNORM_REQUIRED_KEYS = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")


@dataclass
class AudioProcessResult:
    out_fmt: str
    reencoded: bool
    source_loudness: LoudnessInfo | None = None
    export_loudness: LoudnessInfo | None = None
    bake_plan: LinearBakePlan | None = None


def resolve_ffmpeg(configured_path: str | None = None) -> str:
    """Resolve ffmpeg binary: explicit config -> PATH -> imageio-ffmpeg bundled exe."""
    if configured_path:
        p = Path(configured_path)
        if p.is_file():
            return str(p)
        found = shutil.which(configured_path)
        if found:
            return found
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError(
            "ffmpeg not found. Configure ffmpeg_path in Settings, install ffmpeg on PATH, or keep imageio-ffmpeg installed."
        ) from exc


def _run_ffmpeg(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}):\n{proc.stderr[-1500:]}")
    return proc


def _codec_args(out_fmt: str, sample_rate: int | None) -> list[str]:
    args: list[str] = ["-vn"]
    if sample_rate is not None:
        args.extend(["-ar", str(sample_rate)])
    if out_fmt == "mp3":
        args.extend(["-c:a", "libmp3lame", "-q:a", "0"])
        return args
    if out_fmt == "flac":
        args.extend(["-c:a", "flac"])
        return args
    raise ValueError(f"Unsupported output format: {out_fmt}")


def _transcode_plain(
    src_local: Path,
    dst_local: Path,
    out_fmt: str,
    sample_rate: int | None,
    ffmpeg_exe: str,
) -> None:
    _run_ffmpeg(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-i",
            str(src_local),
            *_codec_args(out_fmt, sample_rate),
            str(dst_local),
        ]
    )


def _transcode_linear_gain(
    src_local: Path,
    dst_local: Path,
    out_fmt: str,
    gain_db: float,
    sample_rate: int | None,
    ffmpeg_exe: str,
) -> None:
    _run_ffmpeg(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-i",
            str(src_local),
            "-af",
            f"volume={gain_db:.3f}dB:precision=double",
            *_codec_args(out_fmt, sample_rate),
            str(dst_local),
        ]
    )


def _parse_loudnorm_stats(stderr: str) -> dict[str, str] | None:
    m = _LOUDNORM_JSON_RE.search(stderr)
    if not m:
        return None
    try:
        stats = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    for key in _LOUDNORM_REQUIRED_KEYS:
        if key not in stats:
            return None
        try:
            val = float(stats[key])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
    return {k: str(stats[k]) for k in _LOUDNORM_REQUIRED_KEYS}


def _transcode_2pass_loudnorm(
    src_local: Path,
    dst_local: Path,
    out_fmt: str,
    profile: ExportProfile,
    fallback_source_loudness: LoudnessInfo | None,
    target_sample_rate: int,
    ffmpeg_exe: str,
) -> LinearBakePlan | None:
    """Single-encode 2-pass EBU R128 loudnorm with safe linear-gain fallback."""
    f1 = f"loudnorm=I={profile.target_lufs}:TP={profile.true_peak_db}:LRA={profile.lra_target}:print_format=json"
    proc1 = _run_ffmpeg(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-nostats",
            "-i",
            str(src_local),
            "-af",
            f1,
            "-f",
            "null",
            "-",
        ]
    )
    stats = _parse_loudnorm_stats(proc1.stderr)
    if stats is None:
        if fallback_source_loudness is not None:
            plan = compute_linear_bake_plan(
                fallback_source_loudness,
                target_lufs=profile.target_lufs,
                true_peak_db=profile.true_peak_db,
            )
            if plan.skipped_noop:
                _transcode_plain(src_local, dst_local, out_fmt, target_sample_rate, ffmpeg_exe)
            else:
                _transcode_linear_gain(
                    src_local, dst_local, out_fmt, plan.applied_gain_db, target_sample_rate, ffmpeg_exe
                )
            return plan
        _transcode_plain(src_local, dst_local, out_fmt, target_sample_rate, ffmpeg_exe)
        return None

    f2 = (
        f"loudnorm=I={profile.target_lufs}:TP={profile.true_peak_db}:LRA={profile.lra_target}"
        f":measured_I={stats['input_i']}"
        f":measured_TP={stats['input_tp']}"
        f":measured_LRA={stats['input_lra']}"
        f":measured_thresh={stats['input_thresh']}"
        f":offset={stats['target_offset']}"
        ":linear=true"
        f",aresample={target_sample_rate},asetnsamples=n=4096:p=0"
    )
    _run_ffmpeg(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-i",
            str(src_local),
            "-af",
            f2,
            *_codec_args(out_fmt, target_sample_rate),
            str(dst_local),
        ]
    )
    return None


def resolve_output_format(src_fmt: str, profile: ExportProfile) -> str:
    if profile.format in ("original", "passthrough"):
        return src_fmt
    if profile.format == "mp3-v0":
        return "mp3"
    if profile.format == "flac":
        return "flac"
    raise ValueError(f"Unsupported profile format: {profile.format}")


def process_audio_to_local(
    src_path: Path,
    dst_local: Path,
    src_fmt: str,
    profile: ExportProfile,
    ffmpeg_exe: str,
    *,
    cached_source_loudness: LoudnessInfo | None = None,
    src_sample_rate: int | None = None,
) -> AudioProcessResult:
    """Process audio from source into a local destination file without unnecessary re-encoding."""
    out_fmt = resolve_output_format(src_fmt, profile)
    dst_local.parent.mkdir(parents=True, exist_ok=True)

    allow_resample = profile.format != "original" or profile.loudness == "bake"
    needs_format_transcode = out_fmt != src_fmt
    effective_sr = (
        resolve_effective_sample_rate(src_sample_rate, out_fmt, profile.sample_rate)
        if allow_resample
        else None
    )
    needs_resample = (
        allow_resample
        and profile.sample_rate is not None
        and (src_sample_rate is None or effective_sr != src_sample_rate)
    )
    needs_mp3_sr_clamp = (
        out_fmt == "mp3"
        and src_sample_rate is not None
        and effective_sr is not None
        and effective_sr != src_sample_rate
    )
    codec_sr = effective_sr if (needs_resample or needs_mp3_sr_clamp) else None

    source_loudness: LoudnessInfo | None = None
    export_loudness: LoudnessInfo | None = None
    bake_plan: LinearBakePlan | None = None
    reencoded = False

    with tempfile.TemporaryDirectory(prefix="mv_stage_") as tmpdir:
        tmp_src = Path(tmpdir) / f"in.{src_fmt}"
        shutil.copy2(src_path, tmp_src)

        if profile.loudness in ("replaygain", "bake"):
            if cached_source_loudness is not None:
                source_loudness = retarget_loudness_info(cached_source_loudness, REPLAYGAIN_STANDARD_LUFS)
            else:
                source_loudness = measure_loudness_ebur128(
                    tmp_src, ffmpeg_exe, target_lufs=REPLAYGAIN_STANDARD_LUFS
                )

        if profile.loudness == "bake":
            if profile.bake_mode == "linear":
                assert source_loudness is not None
                bake_plan = compute_linear_bake_plan(
                    source_loudness,
                    target_lufs=profile.target_lufs,
                    true_peak_db=profile.true_peak_db,
                )
                if bake_plan.skipped_noop and not needs_format_transcode and not needs_resample:
                    shutil.copy2(tmp_src, dst_local)
                    reencoded = False
                elif bake_plan.skipped_noop:
                    _transcode_plain(tmp_src, dst_local, out_fmt, codec_sr, ffmpeg_exe)
                    reencoded = True
                else:
                    _transcode_linear_gain(
                        tmp_src, dst_local, out_fmt, bake_plan.applied_gain_db, codec_sr, ffmpeg_exe
                    )
                    reencoded = True
            else:
                loudnorm_sr = resolve_effective_sample_rate(
                    src_sample_rate or 44100,
                    out_fmt,
                    profile.sample_rate,
                )
                assert loudnorm_sr is not None
                bake_plan = _transcode_2pass_loudnorm(
                    tmp_src,
                    dst_local,
                    out_fmt,
                    profile,
                    fallback_source_loudness=source_loudness,
                    target_sample_rate=loudnorm_sr,
                    ffmpeg_exe=ffmpeg_exe,
                )
                reencoded = True
            export_loudness = None
        else:
            if not needs_format_transcode and not needs_resample:
                shutil.copy2(tmp_src, dst_local)
                reencoded = False
            else:
                _transcode_plain(tmp_src, dst_local, out_fmt, codec_sr, ffmpeg_exe)
                reencoded = True

            if profile.loudness == "replaygain":
                if reencoded:
                    export_loudness = measure_loudness_ebur128(
                        dst_local,
                        ffmpeg_exe,
                        target_lufs=profile.target_lufs,
                    )
                else:
                    assert source_loudness is not None
                    export_loudness = retarget_loudness_info(source_loudness, profile.target_lufs)

    return AudioProcessResult(
        out_fmt=out_fmt,
        reencoded=reencoded,
        source_loudness=source_loudness,
        export_loudness=export_loudness,
        bake_plan=bake_plan,
    )
