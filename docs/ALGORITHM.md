# Synchronization algorithm

The synchronization pipeline in `src/aligner.py` combines audio correlation with dialogue matching. It operates on the original media locally and estimates a time mapping from the source audio to the reference video.

## 1. Audio alignment

FFmpeg decodes both audio tracks. The engine compares their audio envelopes in 60-second windows, sampled at 50 ms intervals. The search covers at least ±90 seconds and expands with the difference in track duration. Correlation confidence and the gap between competing matches are used to reject ambiguous points. A local median smooths the resulting drift curve.

## 2. Language and dialogue

For automatic language detection, the engine examines 15 candidate positions using 30-second samples. Silero voice activity detection prioritizes three windows with at least 30% speech and falls back to a 10% threshold when necessary. Low-confidence language detections are rejected or require confirmation.

Whisper large-v3-turbo (through Faster-Whisper) provides timestamped dialogue. Suitable embedded subtitles can be reused when the option is enabled and their timing is validated. With different languages, Marian OPUS-MT models converted to CTranslate2 translate non-English dialogue into English for matching only. Matching-language tracks are compared directly.

Dialogue candidates are searched within ±2.5 seconds of the audio-derived prediction. Mutually best matches with a text similarity score of at least 0.45 become dialogue anchors.

## 3. Timing correction

The engine fits a linear drift model, rejecting isolated outliers. Persistent jumps in the drift curve may split it into multiple segments. Each segment has its own offset and speed factor. For a fitted mapping `t_source = offset + (1 + slope) × t_reference`, the correction factor is `v = 1 / (1 + slope)`.

FFmpeg trims, time-stretches and concatenates the source audio segments, inserting silence or padding when required. For each subtitle timestamp `s`, the matching segment applies the same mapping:

```text
t_reference = segment_start + initial_silence + v × (s - effective_source_start)
```

This keeps subtitles aligned with the corrected audio. Internal translations are not exported as subtitles.

## 4. Verification and output

The engine selects one control window in each third of the entire film (or explicitly requested time range), preferring usable dialogue in each third. If a third has no usable dialogue, it uses a centered fallback window. Preview clips and residual measurements share the same checkpoints; the detected dense-dialogue range is diagnostic only. Low-confidence measurements are flagged rather than presented as reliable. Preview clips allow a manual listening check.

Export remuxes the reference video and corrected AAC audio into MP4. By default no subtitle track is included and the video stream is copied. Selectable subtitles can include either or both original-language SRT tracks. Burn-in uses one selected track, no selectable subtitles and video re-encoding. Export-only preferences do not invalidate analysis caches. The output is written to a temporary file before publication. Cached results are reused only when their input identity and required artifacts remain compatible.

The pipeline entry point is `src/aligner.py`. The numerical model and audio correlation live in `src/timing.py`, dialogue matching in `src/dialogue_matching.py`, subtitle processing in `src/subtitle_tools.py`, cache validation in `src/project_state.py`, language policy in `src/language_policy.py`, and resource lookup in `src/media_resources.py`. `src/safe_files.py` centralizes transactional file I/O. The translation, model management, interface and setup modules remain independent.
