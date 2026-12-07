# AudioVideoSynchronizer

**Version 1.7.0** · Windows 10/11 (64-bit)

Replace the audio of a reference video with a synchronized audio track from another version of the same film. The application corrects timing offsets, progressive drift and supported internal cuts, then creates an MP4 with optional synchronized subtitles.

## Why I built this

I own two releases of the same film. The English edition looks great: sharp, high-resolution picture. The French edition is the one with the dub I actually want to watch, but its image lacks sharpness and its resolution is low.

For a long time I had to choose between the picture I liked and the language I wanted. That is why I wrote AudioVideoSynchronizer. It keeps the high-resolution picture from the English release and the audio from the French edition, lines them up and produces a single video where the voices match the action. Any offset, gradual drift or small internal cut between the two versions is measured and corrected automatically.

## Overview

![Main window of AudioVideoSynchronizer](docs/images/main.png)

*The main window: video selection, language options, analysis and export.*

## Features

- Automatic audio and dialogue alignment, with optional manual language selection.
- Local Whisper transcription and on-demand Marian translation models.
- NVIDIA CUDA acceleration or CPU processing.
- Preview clips and measured synchronization residuals before export.
- Optional volume normalization, input subtitle reuse for analysis, and selectable or burned-in output subtitles.
- Light, dark and system themes; six interface languages.

## Getting started

1. Download and extract the source ZIP into a writable folder.
2. Double-click `Launch.vbs`.
3. On the first run, choose **Optimized** to reuse compatible resources, or **Standalone** to prepare a local environment. Select GPU or CPU processing, then start setup.
4. Wait for setup to download and prepare the missing dependencies. The main window opens automatically.

No Python installation, AI model or media binary is bundled. Setup downloads public resources without an API key or account. An internet connection and several GB of free disk space are needed for a fresh setup. Existing compatible resources can be selected manually. Windows Script Host and PowerShell must be available. No administrator access or system-wide Python installation is required.

## Synchronize a video

1. Select the **reference video** (the picture to keep) and the **source video** (the audio to use).
2. Choose the output MP4 path. Leave each audio language on **Auto**, or select it manually.
3. Click **Analyze**. Confirm uncertain language detections and download any missing translation models when prompted.
4. Open **Review / Preview** to inspect the results and play the control clips. VLC is optional; the system player is used as a fallback.
5. Click **Create final video**.

![Review / Preview window of AudioVideoSynchronizer](docs/images/review-preview.png)

*Review / Preview: drift curve, measured residuals and control clips before final export.*

The reference picture is copied without re-encoding by default, provided its codec is compatible with MP4. Input files are not overwritten.

Final video subtitles default to **No subtitles**. Selectable subtitles may include the reference track, the aligned source track, or both (even for identical languages). Burned-in subtitles require video re-encoding and accept exactly one track; no selectable tracks are added in this mode. The choice is saved, and the original-language SRT files and analysis previews remain available regardless of export mode. Input subtitle reuse is a separate analysis option.

CLI (from a configured Python environment): `python src/aligner.py all --reference reference.mp4 --source source.mp4 --output result.mp4`, then run the same command with `finalize` instead of `all` after reviewing the previews. Run `python src/aligner.py --help` for all options. English command names and options are preferred; legacy French aliases remain accepted. Use `--subtitle-mode none|integrated|burned` and, for subtitle exports, `--subtitle-tracks reference|source|both` (both only in integrated mode). The legacy `--incruster-sous-titres` option still selects source burn-in.

## Languages and models

The interface follows the Windows display language by default (English fallback). Choose French, English, German, Spanish, Italian or Portuguese in **Settings**, apply the selection and restart the application.

Audio language selection is independent of the interface. Both audio languages default to Auto. An unresolved detection requires user input; no source or reference language is assumed. Whisper is multilingual. For different audio languages, the non-English dialogue is translated internally into English for comparison. Matching-language tracks need no translation model. The output audio and subtitles retain their original languages.

On-demand translation to English is available for French, German, Spanish, Italian, Portuguese, Dutch, Russian, Polish, Japanese, Chinese, Korean and Arabic. **AI models** lets you download, locate, remove local models or associate/dissociate compatible external models. External model files are never deleted by the manager.

## Local processing and troubleshooting

After setup and acquisition of the required models, synchronization can run offline. Working files and analysis results are saved in the output-specific `*_travail` folder. Keep it if you want to reuse an analysis. The application folder also stores local dependencies and preferences.

Use **Settings → Reconfigure dependencies** to repair missing resources. Expand the technical log for errors and progress details. Processing requires at least 60 seconds of usable audio and results depend on the similarity of the two cuts and their dialogue. Review the preview clips before export. One control clip is chosen in each third of the film, preferring dialogue when available. If no usable dialogue is detected in a third, a centered fallback is used.

## Source layout

- `src/aligner.py`: audio analysis, drift correction, subtitles and MP4 export.
- `src/app_ui.py`, `src/ui_theme.py`: Tkinter interface and styling.
- `src/model_manager.py`, `src/ct2_translation.py`: translation model setup and inference.
- `src/language_policy.py`: shared automatic-language and English-pivot policy.
- `bootstrap/`: Windows startup scripts and pinned dependency manifests.
- `src/locales/`: six interface catalogs and Windows startup messages. Keep existing message IDs unchanged when editing translations.

New installations store resources in `resources/` and setup state in `bootstrap/state/`. Existing `ressources/` and `bootstrap/etat/` directories are reused in place. Existing settings and project caches remain readable.

When upgrading an existing installation, close the application and extract the complete ZIP over the application directory. The launcher uses only `src/` for application code. Old root-level Python modules and the old `locales/` folder are no longer used; after confirming the upgrade, back them up outside the application folder if you want to remove the obsolete copies. Do not remove runtime directories or project files.

Runtime settings, work-folder names and their file formats are intentionally independent of the source file names. Some legacy French keys, status values, and diagnostic templates are retained for cache, settings and translation compatibility.

## Technical details and notices

- [How the synchronization algorithm works](docs/ALGORITHM.md)
- [Third-party components and licenses](THIRD_PARTY_NOTICES.md)

## License

The application uses the [MIT License](LICENSE). Dependencies and models retain their own licenses.
