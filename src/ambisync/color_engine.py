"""Anime and cinema spatial colour extraction, black-bar cropping, and grading."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ambisync.config import SyncSettings


@dataclass(frozen=True, slots=True)
class ColorFrameResult:
    """Processed keyboard colour targets for a single captured video frame."""

    ronin_grid: np.ndarray  # shape (6, 14, 3), uint8 RGB
    asus_zones: np.ndarray  # shape (8, 3), uint8 RGB
    crop_box: tuple[int, int, int, int]  # (top, bottom, left, right) in downscaled coords
    is_sustained_black: bool


def _downsample_for_analysis(frame_rgb: np.ndarray, target_w: int = 96, target_h: int = 54) -> np.ndarray:
    """Subsample large frames cleanly via strided slicing so analysis takes < 0.5 ms."""
    h, w = frame_rgb.shape[:2]
    step_y = max(1, h // target_h)
    step_x = max(1, w // target_w)
    return frame_rgb[::step_y, ::step_x, :3]


def detect_content_box(frame_rgb: np.ndarray, luma_threshold: int = 12) -> tuple[int, int, int, int]:
    """Detect non-black content bounds `(top, bottom, left, right)`, guarding all-black frames."""
    h, w = frame_rgb.shape[:2]
    if h < 4 or w < 4:
        return (0, h, 0, w)

    # Use max channel per pixel so saturated dark-red/blue scenes aren't misread as black bars.
    peak = frame_rgb.max(axis=2)
    row_active = np.percentile(peak, 90, axis=1) > luma_threshold
    col_active = np.percentile(peak, 90, axis=0) > luma_threshold

    ys = np.flatnonzero(row_active)
    xs = np.flatnonzero(col_active)
    if ys.size == 0 or xs.size == 0:
        return (0, h, 0, w)

    top, bottom = int(ys[0]), int(ys[-1]) + 1
    left, right = int(xs[0]), int(xs[-1]) + 1

    if (bottom - top) < max(4, h // 4) or (right - left) < max(4, w // 4):
        return (0, h, 0, w)
    return (top, bottom, left, right)


def _sample_grid(region_rgb: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Sample `(rows, cols, 3)` spatial zones using RMS-weighted colour energy."""
    h, w = region_rgb.shape[:2]
    row_edges = np.linspace(0, h, rows + 1, dtype=int)
    col_edges = np.linspace(0, w, cols + 1, dtype=int)

    out = np.empty((rows, cols, 3), dtype=np.float32)
    f = region_rgb.astype(np.float32)
    for r in range(rows):
        y0, y1 = row_edges[r], max(row_edges[r] + 1, row_edges[r + 1])
        for c in range(cols):
            x0, x1 = col_edges[c], max(col_edges[c] + 1, col_edges[c + 1])
            patch = f[y0:y1, x0:x1]
            # Blend mean and RMS so bright anime highlights stand out over dark backgrounds.
            mean_c = patch.mean(axis=(0, 1))
            rms_c = np.sqrt((patch * patch).mean(axis=(0, 1)))
            out[r, c] = 0.45 * mean_c + 0.55 * rms_c
    return out


def grade_colors(
    rgb: np.ndarray,
    vibrancy: float = 1.45,
    gamma: float = 0.85,
    brightness: float = 1.0,
    dark_floor: int = 8,
) -> np.ndarray:
    """Apply gamma lift, luma-preserving saturation boost, brightness, and ambient dark floor."""
    arr = np.clip(rgb.astype(np.float32) / 255.0, 0.0, 1.0)
    if gamma != 1.0:
        arr = np.power(arr, max(0.2, float(gamma)))

    if vibrancy != 1.0:
        luma = arr[..., 0:1] * 0.2126 + arr[..., 1:2] * 0.7152 + arr[..., 2:3] * 0.0722
        arr = luma + (arr - luma) * float(vibrancy)
        arr = np.clip(arr, 0.0, 1.0)

    scaled = arr * (255.0 * max(0.0, min(1.0, float(brightness))))
    if dark_floor > 0:
        floor = float(max(0, min(64, dark_floor)))
        floor_vec = np.array([floor * 0.75, floor * 0.8, floor], dtype=np.float32)
        scaled = np.maximum(scaled, floor_vec)

    return np.clip(np.rint(scaled), 0, 255).astype(np.uint8)


class ColorPipeline:
    """Stateful screen-to-keyboard colour processor with dual-rate temporal smoothing."""

    def __init__(self, sustained_black_threshold: int = 90) -> None:
        self._ronin_state: np.ndarray | None = None
        self._asus_state: np.ndarray | None = None
        self._black_streak: int = 0
        self._sustained_black_threshold = sustained_black_threshold

    def reset(self) -> None:
        """Clear temporal smoothing state and sustained-black streak."""
        self._ronin_state = None
        self._asus_state = None
        self._black_streak = 0

    @staticmethod
    def _blend(
        prev: np.ndarray | None,
        target: np.ndarray,
        base_alpha: float,
        cut_alpha: float,
    ) -> np.ndarray:
        t_f = target.astype(np.float32)
        if prev is None:
            return t_f
        delta = np.abs(t_f - prev).max(axis=-1, keepdims=True)
        mix = np.clip((delta - 25.0) / 55.0, 0.0, 1.0)
        alpha = base_alpha + (cut_alpha - base_alpha) * mix
        return prev + (t_f - prev) * alpha

    def process(self, frame_rgb: np.ndarray, settings: SyncSettings) -> ColorFrameResult:
        """Process an RGB screen frame into smoothed Ronin (6x14) and ASUS (8) colour targets."""
        small = _downsample_for_analysis(frame_rgb)
        if int(small.max()) <= 2:
            self._black_streak += 1
        else:
            self._black_streak = 0

        crop = detect_content_box(small) if settings.black_bar_crop else (0, small.shape[0], 0, small.shape[1])
        top, bottom, left, right = crop
        content = small[top:bottom, left:right]

        raw_ronin = _sample_grid(content, rows=6, cols=14)
        kb_asus = _sample_grid(content, rows=1, cols=4)[0]
        lb_start = min(max(0, content.shape[0] - 2), int(content.shape[0] * 0.35))
        lb_end = max(lb_start + 1, int(content.shape[0] * 0.88))
        lb_asus = _sample_grid(content[lb_start:lb_end, :], rows=1, cols=4)[0]
        raw_asus = np.concatenate([kb_asus, lb_asus], axis=0)

        graded_ronin = grade_colors(
            raw_ronin,
            vibrancy=settings.vibrancy,
            gamma=settings.gamma,
            brightness=settings.brightness,
            dark_floor=settings.dark_floor,
        )
        graded_asus = grade_colors(
            raw_asus,
            vibrancy=settings.vibrancy,
            gamma=settings.gamma,
            brightness=settings.brightness,
            dark_floor=settings.dark_floor,
        )

        base_a = max(0.02, min(1.0, float(settings.smoothness)))
        cut_a = max(base_a, min(1.0, float(settings.scene_cut_alpha)))
        self._ronin_state = self._blend(self._ronin_state, graded_ronin, base_a, cut_a)
        self._asus_state = self._blend(self._asus_state, graded_asus, base_a, cut_a)

        return ColorFrameResult(
            ronin_grid=np.clip(np.rint(self._ronin_state), 0, 255).astype(np.uint8),
            asus_zones=np.clip(np.rint(self._asus_state), 0, 255).astype(np.uint8),
            crop_box=crop,
            is_sustained_black=self._black_streak >= self._sustained_black_threshold,
        )
