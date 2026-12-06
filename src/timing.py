"""Numerical timing calculations and shared correlation parameters."""
from __future__ import annotations

class _LazyNumpy:
    'Defer NumPy import until the first numerical operation.'
    def __getattr__(self, item_name):
        import numpy
        value = getattr(numpy, item_name)
        setattr(self, item_name, value)
        return value


np = _LazyNumpy()


ANALYSIS_SAMPLE_RATE = 8000
INTERVAL = 400           # 50 ms
DIALOG_WINDOW = 1200      # 60 s
JUMP = 200          # 10 s
OFFSET_MAX = 1800  # 90 s minimum to account for internal cuts
MARGIN_DRIFT = 30.0   # seconds added to the track duration difference
MAX_ANCHOR_DEVIATION = 8.0  # seconds allowed between an anchor and the correlation
DRIFT_GAP_MAX = 8.0  # seconds allowed between a point and the affine fit
CHECK_WINDOW = 400  # 20 seconds of 50 ms frames
CHECK_SEARCH = 60  # +/- 3 seconds around the expected position


# Use a wider, slower measurement when the short window lacks confidence.
CHECK_WINDOW_LONG = 1200  # 60 s
CHECK_SEARCH_LONG = 200  # +/- 10 s
CHECK_CONFIDENCE_FALLBACK = 0.30


def offset_max_frames(duration_ref: float, duration_src: float) -> int:
    'Search range in audio frames, expanded for unequal track lengths.'
    gap = abs(float(duration_ref) - float(duration_src))
    return max(OFFSET_MAX, int((gap + MARGIN_DRIFT) / (INTERVAL / ANALYSIS_SAMPLE_RATE)) + 1)


def interpolated_delay(curve: list[dict], time_point: float) -> float:
    'Interpolate the drift curve; an empty curve cannot supply an offset.'
    if not curve:
        raise RuntimeError("Courbe de dérive vide : relancez l'analyse audio.")
    time_tries = [float(p["temps"]) for p in curve]
    delays = [float(p["retard"]) for p in curve]
    return float(np.interp(time_point, time_tries, delays))


def find_discontinuities(
    time_point: np.ndarray, delays: np.ndarray, min_points: int = 20, gain_min: float = 8.0
) -> list[float]:
    'Detect persistent jumps in drift while ignoring local spikes.'
    outcome: list[float] = []
    dialog_window = min_points

    def divide(start_pos: int, end_pos: int) -> None:
        if end_pos - start_pos < 2 * dialog_window:
            return
        candidate_windows: list[tuple[float, int, float]] = []
        for i in range(start_pos + dialog_window, end_pos - dialog_window + 1):
            prior = float(np.median(delays[max(start_pos, i - dialog_window):i]))
            after_event = float(np.median(delays[i:min(end_pos, i + dialog_window)]))
            candidate_windows.append((abs(after_event - prior), i, after_event))
        candidate_windows.sort(reverse=True)
        for gain, i, after_event_local in candidate_windows:
            if gain < gain_min:
                break
            after_event_global = float(np.median(delays[i:end_pos]))
            tolerance = max(5.0, 0.25 * gain)
            if abs(after_event_global - after_event_local) > tolerance:
                continue
            outcome.append(float((time_point[i - 1] + time_point[i]) / 2.0))
            divide(start_pos, i)
            divide(i, end_pos)
            return

    divide(0, len(time_point))

    # Coarse detection can be one or two minutes away from the cut.
    # Refine each point by fitting two local lines to the measurements,
    # while retaining a distinct jump.
    affine_segments: list[float] = []
    for discontinuity in outcome:
        i0 = int(np.argmin(np.abs(time_point - discontinuity)))
        best: tuple[float, int] | None = None
        for i in range(max(dialog_window // 2, i0 - dialog_window),
                       min(len(time_point) - dialog_window // 2, i0 + dialog_window + 1)):
            x_prior = time_point[max(0, i - dialog_window):i]
            y_prior = delays[max(0, i - dialog_window):i]
            x_after_event = time_point[i:min(len(time_point), i + dialog_window)]
            y_after_event = delays[i:min(len(time_point), i + dialog_window)]
            if len(y_prior) < 10 or len(y_after_event) < 10:
                continue
            gain = abs(float(np.median(y_after_event)) - float(np.median(y_prior)))
            if gain < gain_min:
                continue
            failure = 0.0
            for x, y in ((x_prior, y_prior), (x_after_event, y_after_event)):
                p = np.polyfit(x, y, 1)
                failure += float(np.sum((y - np.polyval(p, x)) ** 2))
            if best is None or failure < best[0]:
                best = (failure, i)
        if best is not None:
            i = best[1]
            affine_segments.append(float((time_point[i - 1] + time_point[i]) / 2.0))
        else:
            affine_segments.append(discontinuity)
    return sorted(affine_segments)


def speed_from_slope(slope: float) -> float:
    'Convert the measured slope into a source playback speed.'
    return float(1.0 / (1.0 + slope))


def source_time(start_pos_ref: float, origin: float, speed: float) -> float:
    'Return the source time that maps to the reference start after correction.'
    return float(origin + start_pos_ref / speed)


def fit_drift(
    time_point: np.ndarray, delays: np.ndarray, cutoff: float = DRIFT_GAP_MAX
) -> tuple[tuple[float, float], int]:
    'Fit a line after rejecting isolated points from the drift curve.'
    x = np.asarray(time_point, dtype=float)
    y = np.asarray(delays, dtype=float)
    if len(x) < 2:
        return (0.0, float(y[0] if len(y) else 0.0)), 0
    selected_items = np.ones(len(x), dtype=bool)
    slope, origin = np.polyfit(x, y, 1)
    for _ in range(4):
        differences = np.abs(y - (slope * x + origin))
        new = differences <= cutoff
        if new.sum() < max(5, len(x) // 10):
            break
        if np.array_equal(new, selected_items):
            break
        selected_items = new
        slope, origin = np.polyfit(x[selected_items], y[selected_items], 1)
    return (float(slope), float(origin)), int((~selected_items).sum())


def blend_anchors(curve, anchors, emit_message):
    """Merge audio measurements and consistent dialogue anchors in their original order."""
    points = [(float(p["temps"]), float(p["retard"])) for p in curve]
    for a in anchors:
        t, d = float(a["temps_ref"]), float(a["delta"])
        nearby = [r for time_point, r in points if abs(time_point - t) < 4]
        if nearby:
            reference = float(np.median(nearby))
            # An incorrect dialogue match must not pull the fit far
            # from the audio measurement.
            # Consistent anchors retain their 50 percent weight.
            if abs(d - reference) > MAX_ANCHOR_DEVIATION:
                emit_message(
                    f"  ancre écartée à {t:.0f} s : {d:+.2f} s contre "
                    f"{reference:+.2f} s (corrélation)."
                )
                continue
            points = [
                (time_point, 0.5 * r + 0.5 * d if abs(time_point - t) < 4 else r)
                for time_point, r in points
            ]
        else:
            points.append((t, d))
    points.sort()
    time_point = np.array([p[0] for p in points])
    delays = np.array([p[1] for p in points])
    return time_point, delays


def build_segment(start_pos, end_pos, p, o, v):
    """Use exactly the same segment fields and rounding for both fit paths."""
    start_pos_src = source_time(start_pos, o, v)
    return {
        "debut_ref": round(float(start_pos), 3),
        "fin_ref": round(float(end_pos), 3),
        "debut_src": round(start_pos_src, 3),
        "debut_src_effectif": round(max(0.0, start_pos_src), 3),
        "pre_silence": round(max(0.0, -start_pos_src) * v, 3),
        "fin_src": round(source_time(end_pos, o, v), 3),
        "retard_initial": round(float(o), 4),
        "pente": round(float(p), 8),
        "vitesse": round(float(v), 8),
    }


def fit_timing_segments(time_point, delays, movie, points_discontinuity, gain_discontinuity):
    """Fit the original piecewise affine model, with the original global fallback."""
    # A source can omit a scene rather than drift steadily.
    # Keep only persistent level changes whose medians differ
    # substantially on either side of the split.
    # Discard isolated spikes.
    discontinuities = find_discontinuities(
        time_point, delays,
        min_points=points_discontinuity, gain_min=gain_discontinuity,
    )

    points_rejected = 0
    boundaries = [0.0] + discontinuities + [movie]
    segments: list[dict] = []
    for start_pos, end_pos in zip(boundaries[:-1], boundaries[1:]):
        mask = (time_point >= start_pos) if end_pos == movie else ((time_point >= start_pos) & (time_point < end_pos))
        if int(mask.sum()) < 5:
            segments = []
            break
        (p, o), rejected = fit_drift(time_point[mask], delays[mask])
        points_rejected += rejected
        v = speed_from_slope(p)
        if v <= 0.5 or v >= 2.0:
            segments = []
            break
        segments.append(build_segment(start_pos, end_pos, p, o, v))
    if not segments:
        discontinuities = []
        (p, o), rejected = fit_drift(time_point, delays)
        points_rejected += rejected
        v = speed_from_slope(p)
        segments = [build_segment(0.0, movie, p, o, v)]
    return segments, discontinuities, points_rejected


def correlate_audio(a: np.ndarray, b: np.ndarray, max_frames: int, report_progress) -> list[dict]:
    """Measure offsets using the original correlation and scoring rules."""
    n = min(len(a), len(b))
    # Derive each source-window norm from cumulative sums.
    # This computes correlations at 50 ms resolution without copying
    # or normalizing millions of samples for each point.
    cumulative = np.concatenate(([0.0], np.cumsum(b, dtype=np.float64)))
    cumulative_squares = np.concatenate(([0.0], np.cumsum(b * b, dtype=np.float64)))
    start_pos_windows = np.arange(len(b) - DIALOG_WINDOW + 1)
    window_ends = start_pos_windows + DIALOG_WINDOW
    averages = (cumulative[window_ends] - cumulative[start_pos_windows]) / DIALOG_WINDOW
    variances = (cumulative_squares[window_ends] - cumulative_squares[start_pos_windows]) \
        - DIALOG_WINDOW * averages * averages
    norms_b = np.sqrt(np.maximum(variances, 0.0)).astype(np.float32)
    windows_b = np.lib.stride_tricks.sliding_window_view(b, DIALOG_WINDOW)
    drift = list(range(0, n - DIALOG_WINDOW + 1, JUMP))
    points: list[dict] = []
    for i, start_pos in enumerate(drift):
        report_progress(percentage=7 + 13 * (i + 1) / max(1, len(drift)))
        aa = a[start_pos:start_pos + DIALOG_WINDOW].astype(np.float32, copy=True)
        aa -= aa.mean()
        norm_a = float(np.linalg.norm(aa))
        if norm_a == 0:
            continue
        aa /= norm_a

        # Compare the reference against all available source offsets.
        # The full correlation previously stopped at +/- one window.
        start_points = np.arange(start_pos - max_frames, start_pos + max_frames + 1)
        valid = (start_points >= 0) & (start_points + DIALOG_WINDOW <= len(b))
        start_points = start_points[valid]
        if start_points.size == 0:
            continue
        block = windows_b[start_points].astype(np.float32, copy=False)
        scores = (block @ aa) / np.maximum(norms_b[start_points], 1e-12)

        order = np.argsort(scores)[::-1]
        i_best = int(order[0])
        offset = int(start_points[i_best]) - start_pos
        best = float(scores[i_best])
        other_index = next(
            (int(j) for j in order
             if abs(int(start_points[j]) - start_pos - offset) > 10),
            i_best,
        )
        other_item = float(scores[other_index])
        points.append({
            "temps": round((start_pos + DIALOG_WINDOW / 2) * INTERVAL / ANALYSIS_SAMPLE_RATE, 2),
            "retard": round(offset * INTERVAL / ANALYSIS_SAMPLE_RATE, 3),
            "confiance": round(best, 4),
            "marge": round(best - other_item, 4),
        })
    return points
