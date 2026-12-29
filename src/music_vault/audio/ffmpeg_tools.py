"""FFmpeg resolution, EBU R128 loudness measurement, and single-pass transcoding/baking."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.models import ExportProfile, LoudnessInfo

_SUMMARY_I_RE = re.compile(r"Summary:\s.*?I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", re.DOTALL)
_SUMMARY_PEAK_RE = re.compile(r"True peak:.*?Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", re.DOTALL)
_SAMPLE_PEAK_RE = re.compile(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")
_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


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
            "ffmpeg not found. Set ffmpeg_path in library.json, install ffmpeg on PATH, or keep imageio-ffmpeg installed."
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


def measure_loudness_ebur128(
    file_path: Path,
    ffmpeg_exe: str,
    target_lufs: float = -18.0,
) -> LoudnessInfo:
    """Measure integrated loudness (LUFS) and true peak (dBFS) via ffmpeg ebur128 filter."""
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-nostats",
        "-i",
        str(file_path),
        "-filter_complex",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    proc = _run_ffmpeg(cmd)
    stderr = proc.stderr

    i_match = _SUMMARY_I_RE.search(stderr)
    if not i_match:
        raise RuntimeError(f"Could not parse EBU R128 integrated loudness from ffmpeg output:\n{stderr[-800:]}")
    integrated_lufs = float(i_match.group(1))

    p_match = _SUMMARY_PEAK_RE.search(stderr) or _SAMPLE_PEAK_RE.search(stderr)
    true_peak_dbfs = float(p_match.group(1)) if p_match else -1.0

    # Clamp extreme silence values safely
    if not math.isfinite(integrated_lufs) or integrated_lufs < -70.0:
        gain_db = 0.0
    else:
        gain_db = round(target_lufs - integrated_lufs, 2)

    peak_linear = round(10.0 ** (true_peak_dbfs / 20.0), 6) if math.isfinite(true_peak_dbfs) else 1.0
    return LoudnessInfo(
        integrated_lufs=round(integrated_lufs, 2),
        true_peak_dbfs=round(true_peak_dbfs, 2),
        track_gain_db=gain_db,
        track_peak_linear=peak_linear,
        reference_lufs=target_lufs,
    )


def _codec_args(out_fmt: str, profile: ExportProfile) -> list[str]:
    if out_fmt == "mp3":
        return ["-vn", "-ar", str(profile.sample_rate), "-c:a", "libmp3lame", "-q:a", "0"]
    if out_fmt == "flac":
        return ["-vn", "-ar", str(profile.sample_rate), "-c:a", "flac"]
    raise ValueError(f"Unsupported output format: {out_fmt}")


def _transcode_2pass_loudnorm(
    src_local: Path,
    dst_local: Path,
    out_fmt: str,
    profile: ExportProfile,
    ffmpeg_exe: str,
) -> None:
    """Single-encode 2-pass EBU R128 loudnorm matching save-music parameters."""
    filter_pass1 = (
        f"loudnorm=I={profile.target_lufs}:TP={profile.true_peak_db}:LRA={profile.lra_target}:print_format=json"
    )
    pass1_cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-nostats",
        "-i",
        str(src_local),
        "-af",
        filter_pass1,
        "-f",
        "null",
        "-",
    ]
    proc1 = _run_ffmpeg(pass1_cmd)
    m = _LOUDNORM_JSON_RE.search(proc1.stderr)
    if not m:
        # Fallback to single-pass loudnorm if JSON measurement missing
        filter_pass2 = f"loudnorm=I={profile.target_lufs}:TP={profile.true_peak_db}:LRA={profile.lra_target}"
    else:
        stats = json.loads(m.group(0))
        filter_pass2 = (
            f"loudnorm=I={profile.target_lufs}:TP={profile.true_peak_db}:LRA={profile.lra_target}"
            f":measured_I={stats['input_i']}"
            f":measured_TP={stats['input_tp']}"
            f":measured_LRA={stats['input_lra']}"
            f":measured_thresh={stats['input_thresh']}"
            f":offset={stats['target_offset']}"
            ":linear=true"
        )

    pass2_cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-y",
        "-i",
        str(src_local),
        "-af",
        filter_pass2,
        *_codec_args(out_fmt, profile),
        str(dst_local),
    ]
    _run_ffmpeg(pass2_cmd)


def process_audio_to_local(
    src_path: Path,
    dst_local: Path,
    src_fmt: str,
    profile: ExportProfile,
    ffmpeg_exe: str,
) -> tuple[str, LoudnessInfo | None]:
    """Process audio from source into a local destination file.

    Stages through local temp directory to avoid heavy random I/O over SMB.
    Returns (output_format, measured_loudness_info_or_none).
    """
    out_fmt = src_fmt if profile.format == "passthrough" else "mp3"
    dst_local.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mv_stage_") as tmpdir:
        tmp_src = Path(tmpdir) / f"in.{src_fmt}"
        shutil.copy2(src_path, tmp_src)

        if profile.loudness == "bake":
            _transcode_2pass_loudnorm(tmp_src, dst_local, out_fmt, profile, ffmpeg_exe)
        elif out_fmt == src_fmt:
            # Passthrough or mp3 -> mp3 without bake: zero re-encoding
            shutil.copy2(tmp_src, dst_local)
        else:
            # FLAC -> MP3 V0 single-pass transcode
            cmd = [
                ffmpeg_exe,
                "-hide_banner",
                "-y",
                "-i",
                str(tmp_src),
                *_codec_args(out_fmt, profile),
                str(dst_local),
            ]
            _run_ffmpeg(cmd)

    loudness: LoudnessInfo | None = None
    if profile.loudness in ("replaygain", "bake"):
        loudness = measure_loudness_ebur128(dst_local, ffmpeg_exe, target_lufs=profile.target_lufs)
    return out_fmt, loudness
