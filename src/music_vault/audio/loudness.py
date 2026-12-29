"""EBU R128 loudness measurement, ReplayGain retargeting, linear baking plans, and export behavior hints."""

from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..domain.models import ExportProfile, LoudnessInfo

REPLAYGAIN_STANDARD_LUFS = -18.0
DEFAULT_BAKE_TARGET_LUFS = -14.0
DEFAULT_BAKE_TRUE_PEAK_DB = -1.5
MIN_LINEAR_GAIN_EPSILON_DB = 0.05
SILENCE_THRESHOLD_LUFS = -70.0
MP3_VALID_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)

_SUMMARY_I_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?|-?inf)\s*LUFS", re.IGNORECASE)
_SUMMARY_TRUE_PEAK_RE = re.compile(
    r"True\s+peak:\s*.*?Peak:\s*(-?\d+(?:\.\d+)?|-?inf)\s*dBFS",
    re.IGNORECASE | re.DOTALL,
)
_SUMMARY_ANY_PEAK_RE = re.compile(r"Peak:\s*(-?\d+(?:\.\d+)?|-?inf)\s*dBFS", re.IGNORECASE)


def _safe_float(raw: str) -> float:
    return float(raw.strip().lower())


def parse_ebur128_summary(stderr: str) -> tuple[float, float]:
    """Parse (integrated_lufs, true_peak_dbfs) from the Summary tail of ffmpeg ebur128 stderr."""
    idx = stderr.rfind("Summary:")
    tail = stderr[idx:] if idx >= 0 else stderr
    i_match = _SUMMARY_I_RE.search(tail)
    if not i_match:
        raise RuntimeError(f"Could not parse EBU R128 integrated loudness:\n{stderr[-800:]}")
    integrated_lufs = _safe_float(i_match.group(1))
    p_match = _SUMMARY_TRUE_PEAK_RE.search(tail) or _SUMMARY_ANY_PEAK_RE.search(tail)
    true_peak_dbfs = _safe_float(p_match.group(1)) if p_match else -1.0
    return integrated_lufs, true_peak_dbfs


def derive_loudness_info(
    integrated_lufs: float,
    true_peak_dbfs: float,
    reference_lufs: float = REPLAYGAIN_STANDARD_LUFS,
) -> LoudnessInfo:
    """Create a JSON-safe LoudnessInfo record with finite floats."""
    is_silence = not math.isfinite(integrated_lufs) or integrated_lufs < SILENCE_THRESHOLD_LUFS
    stored_lufs = round(integrated_lufs, 2) if math.isfinite(integrated_lufs) else -100.0
    if math.isfinite(true_peak_dbfs):
        stored_tp = round(true_peak_dbfs, 2)
        peak_linear = round(10.0 ** (true_peak_dbfs / 20.0), 6)
    else:
        stored_tp = -100.0
        peak_linear = 0.0

    gain_db = 0.0 if is_silence else round(reference_lufs - integrated_lufs, 2)
    return LoudnessInfo(
        integrated_lufs=stored_lufs,
        true_peak_dbfs=stored_tp,
        track_gain_db=gain_db,
        track_peak_linear=peak_linear,
        reference_lufs=round(reference_lufs, 2),
    )


def retarget_loudness_info(info: LoudnessInfo, reference_lufs: float) -> LoudnessInfo:
    """Recompute ReplayGain track gain for a new reference LUFS without re-measuring audio."""
    return derive_loudness_info(
        integrated_lufs=info.integrated_lufs,
        true_peak_dbfs=info.true_peak_dbfs,
        reference_lufs=reference_lufs,
    )


def measure_loudness_ebur128(
    file_path: Path,
    ffmpeg_exe: str,
    target_lufs: float = REPLAYGAIN_STANDARD_LUFS,
) -> LoudnessInfo:
    """Measure integrated loudness (LUFS) and true peak (dBTP/dBFS) via ffmpeg ebur128 filter."""
    proc = subprocess.run(
        [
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
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}):\n{proc.stderr[-1500:]}")
    integrated_lufs, true_peak_dbfs = parse_ebur128_summary(proc.stderr)
    return derive_loudness_info(integrated_lufs, true_peak_dbfs, reference_lufs=target_lufs)


@dataclass(frozen=True)
class LinearBakePlan:
    source_lufs: float
    source_true_peak_dbfs: float
    target_lufs: float
    true_peak_db: float
    desired_gain_db: float
    max_safe_gain_db: float
    applied_gain_db: float
    peak_limited: bool
    skipped_noop: bool

    def to_dict(self) -> dict[str, float | bool]:
        return {
            "source_lufs": self.source_lufs,
            "source_true_peak_dbfs": self.source_true_peak_dbfs,
            "target_lufs": self.target_lufs,
            "true_peak_db": self.true_peak_db,
            "desired_gain_db": self.desired_gain_db,
            "max_safe_gain_db": self.max_safe_gain_db,
            "applied_gain_db": self.applied_gain_db,
            "peak_limited": self.peak_limited,
            "skipped_noop": self.skipped_noop,
        }


def compute_linear_bake_plan(
    source: LoudnessInfo,
    target_lufs: float,
    true_peak_db: float,
) -> LinearBakePlan:
    """Compute a peak-safe pure linear gain adjustment that never compresses dynamics."""
    if not math.isfinite(source.integrated_lufs) or source.integrated_lufs < SILENCE_THRESHOLD_LUFS:
        return LinearBakePlan(
            source_lufs=source.integrated_lufs,
            source_true_peak_dbfs=source.true_peak_dbfs,
            target_lufs=round(target_lufs, 2),
            true_peak_db=round(true_peak_db, 2),
            desired_gain_db=0.0,
            max_safe_gain_db=0.0,
            applied_gain_db=0.0,
            peak_limited=False,
            skipped_noop=True,
        )

    desired = target_lufs - source.integrated_lufs
    max_safe = true_peak_db - source.true_peak_dbfs
    applied = min(desired, max_safe)
    peak_limited = max_safe < (desired - 1e-6)
    skipped_noop = abs(applied) < MIN_LINEAR_GAIN_EPSILON_DB
    return LinearBakePlan(
        source_lufs=round(source.integrated_lufs, 2),
        source_true_peak_dbfs=round(source.true_peak_dbfs, 2),
        target_lufs=round(target_lufs, 2),
        true_peak_db=round(true_peak_db, 2),
        desired_gain_db=round(desired, 2),
        max_safe_gain_db=round(max_safe, 2),
        applied_gain_db=round(applied, 2),
        peak_limited=peak_limited,
        skipped_noop=skipped_noop,
    )


def _safe_mp3_sample_rate(sr: int) -> int:
    if sr in MP3_VALID_SAMPLE_RATES:
        return sr
    if sr > 48000:
        return 44100 if sr % 44100 == 0 else 48000
    return min(MP3_VALID_SAMPLE_RATES, key=lambda cand: abs(cand - sr))


def resolve_effective_sample_rate(
    src_sample_rate: int | None,
    out_fmt: str,
    configured_sample_rate: int | None,
) -> int | None:
    """Resolve the effective output sample rate, preserving source rate when unset."""
    if configured_sample_rate is not None:
        return _safe_mp3_sample_rate(configured_sample_rate) if out_fmt == "mp3" else configured_sample_rate
    if out_fmt == "mp3" and src_sample_rate is not None and src_sample_rate not in MP3_VALID_SAMPLE_RATES:
        return _safe_mp3_sample_rate(src_sample_rate)
    return src_sample_rate


@dataclass(frozen=True)
class ExportBehaviorSummary:
    will_reencode: Literal["never", "conditional", "always"]
    summary: str
    warnings: list[str]


def describe_export_behavior(profile: ExportProfile) -> ExportBehaviorSummary:
    """Describe in plain Chinese whether audio will be copied or re-encoded, plus non-intrusive warnings."""
    warnings: list[str] = []

    if profile.loudness == "replaygain" and abs(profile.target_lufs - REPLAYGAIN_STANDARD_LUFS) > 1e-6:
        warnings.append(
            f"提示：绝大多数播放器会忽略 REPLAYGAIN_REFERENCE_LOUDNESS 并默认按 {REPLAYGAIN_STANDARD_LUFS:.0f} LUFS 解析增益，"
            f"改为 {profile.target_lufs:.1f} LUFS 可能无效或导致与其他曲库音量不一致。"
        )
    if profile.format == "original" and profile.loudness == "bake":
        warnings.append("提示：烘焙响度必须重编码，若源文件本身是 MP3，会产生二次有损压缩。")
    if profile.loudness == "bake" and profile.format == "mp3-v0" and profile.true_peak_db > -1.0:
        warnings.append("提示：MP3 编码可能带来帧间真峰值过冲，建议防削波余量设为 -1.5 dBTP 或更低。")

    if profile.loudness == "bake":
        will_reencode: Literal["never", "conditional", "always"] = "always"
        bake_desc = "纯线性防爆音调整" if profile.bake_mode == "linear" else "两遍 loudnorm 动态压限"
        fmt_desc = "原格式" if profile.format == "original" else ("MP3 V0" if profile.format == "mp3-v0" else "FLAC")
        sr_desc = "跟随原采样率" if profile.sample_rate is None else f"{profile.sample_rate / 1000:g} kHz"
        summary = f"将按 {fmt_desc}（{sr_desc}）重编码并执行{bake_desc}至 {profile.target_lufs:.1f} LUFS（峰值上限 {profile.true_peak_db:.1f} dBTP），不写入 ReplayGain 标签。"
        return ExportBehaviorSummary(will_reencode=will_reencode, summary=summary, warnings=warnings)

    if profile.format == "original":
        will_reencode = "never"
        loud_desc = "仅写入 ReplayGain 2.0 无损标签" if profile.loudness == "replaygain" else "不处理响度"
        summary = f"不重编码音频，直接复制原音频流并写入元数据（{loud_desc}）。"
        return ExportBehaviorSummary(will_reencode=will_reencode, summary=summary, warnings=warnings)

    will_reencode = "conditional"
    fmt_desc = "MP3 V0" if profile.format == "mp3-v0" else "FLAC"
    loud_desc = "并写入 ReplayGain 2.0 无损标签" if profile.loudness == "replaygain" else ""
    sr_desc = (
        "跟随原采样率"
        if profile.sample_rate is None
        else f"固定 {profile.sample_rate / 1000:g} kHz"
    )
    summary = (
        f"源文件已是目标格式且采样率匹配时直接复制流（不重编码）；否则转码为 {fmt_desc}（{sr_desc}）{loud_desc}。"
    )
    return ExportBehaviorSummary(will_reencode=will_reencode, summary=summary, warnings=warnings)
