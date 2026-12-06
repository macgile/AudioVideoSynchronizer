'Tkinter interface for AudioVideoSynchronizer. Launch via Launch.vbs or run python src/app_ui.py from an already configured Python environment.'

from __future__ import annotations

import time
_STARTUP_BEGIN = time.perf_counter()

import ctypes
from safe_files import atomic_write_text, read_dictionary
from i18n import tr, interface_languages, language_preference, save_language
import json
from safe_files import normalize_interface_preferences, compatible_interface_preferences
import os
import queue
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, scrolledtext, ttk

_STAGES_STARTUP = []

def _measurement_startup(item_name: str) -> None:
    _STAGES_STARTUP.append(f"{time.perf_counter() - _STARTUP_BEGIN:.3f} s — {item_name}")

from aligner import (
    Cancelled,
    SyncConfig,
    UndeterminedLanguage,
    Pipeline,
    AUTO_LANGUAGE,
    DEFAULT_AUDIO_LANGUAGE,
    PIVOT_LANGUAGE,
    normalize_audio_language,
    CONFIDENCE_LANGUAGE_MIN,
    CONFIDENCE_LANGUAGE_CHECK,
    __version__,
    are_valid_previews,
    language_identity,
    supported_languages,
    models_required,
    normalize_language_code,
    find_translation_model,
    read_csv,
    read_json_dictionary,
    is_valid_export,
    find_cuda_dll,
    find_whisper_model,
    is_valid_whisper_model,
    find_vlc,
)

_measurement_startup("Import aligner terminé")
from project_state import subtitle_selection, available_subtitle_roles, effective_language
from runtime_paths import (APP_ROOT as APP, PATHS_FILE, STATE_DIR, WINDOW_FILE,
                           INTERFACE_SETTINGS, STARTUP_ERROR, STARTUP_DIAGNOSTICS)
VERSION = __version__

NAMES_CLIPS = (
    ("Début", "extrait_debut_film.mp4"),
    ("Milieu", "extrait_milieu_film.mp4"),
    ("Fin", "extrait_fin_film.mp4"),
)

# Fluent-inspired styles shared across both windows.
from ui_theme import (COLORS, FONTS, apply_palette, styles_shared,
                      preference, save_preference, recolor_widgets, center_dialogue,
                      dialogs, restore_window, remember_window, track_geometry)
messagebox = dialogs

MARGIN = 16
SPACING_PANELS = 8
SPACING_HORIZONTAL = 12
INTERIOR_PANEL = 9
SPACING_FIELDS = 6
SPACING_LINES = 3
SPACING_BUTTONS = 8
DIMENSIONS_MAIN_WINDOW = (1240, 800)
MINIMUM_PRIMARY = (1000, 640)
DIMENSIONS_PREVIEW = (1240, 780)
MINIMUM_PREVIEW = (1000, 650)


class _Rectangle(ctypes.Structure):
    'Win32 RECT structure used to read the work area excluding the taskbar.'

    _fields_ = (
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    )


def area_usable(root: tk.Misc) -> tuple[int, int]:
    'Return the Tk monitor work area without applying DPI scaling twice.'
    try:
        width_px_screen = max(1, int(root.winfo_screenwidth()))
        height_px_screen = max(1, int(root.winfo_screenheight()))
    except (AttributeError, tk.TclError):
        return 1920, 1040
    if os.name != "nt":
        return width_px_screen, max(240, height_px_screen - 40)
    try:
        area = _Rectangle()
        if not ctypes.windll.user32.SystemParametersInfoW(
            0x0030, 0, ctypes.byref(area), 0
        ):
            raise OSError("zone de travail indisponible")
        width_px_physical = max(1, int(ctypes.windll.user32.GetSystemMetrics(0)))
        height_px_physical = max(1, int(ctypes.windll.user32.GetSystemMetrics(1)))
        factor_x = width_px_screen / width_px_physical
        factor_y = height_px_screen / height_px_physical
        return (
            max(320, int((area.right - area.left) * factor_x)),
            max(240, int((area.bottom - area.top) * factor_y)),
        )
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return width_px_screen, max(240, height_px_screen - 40)


def minimize_console() -> None:
    'Minimize the Python console without affecting the Tk window.'
    if os.name != "nt" or sys.executable.lower().endswith("pythonw.exe"):
        return
    try:
        dialog_window = ctypes.windll.kernel32.GetConsoleWindow()
        if dialog_window:
            ctypes.windll.user32.ShowWindow(dialog_window, 6)  # SW_MINIMIZE
    except Exception:
        pass


def format_value_timer(seconds_elapsed: float) -> str:
    'Format a running timer as MM:SS or H:MM:SS.'
    total = max(0, int(seconds_elapsed))
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def format_value_duration(seconds_elapsed: float) -> str:
    'Format a duration for the log without modifying the report.'
    total = max(0, int(seconds_elapsed))
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min {seconds} s"
    if minutes:
        return f"{minutes} min {seconds} s"
    return f"{seconds} s"


def format_value_tolerance(tolerance: float) -> str:
    'Display the actual tolerance with the existing decimal formatting.'
    return f"{tolerance:.2f}".replace(".", ",")


def configure_styles(root: tk.Tk) -> ttk.Style:
    'Apply the shared styles to ttk widgets, using clam when available.'
    # Avoid enumerating all Windows fonts on startup.
    FONTS['button'] = ("Segoe UI", 10, "bold")
    style = styles_shared(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    # A Combobox popup is a Listbox and does not inherit the ttk font.
    root.option_add("*TCombobox*Listbox.font", FONTS['list'])
    root.configure(background=COLORS['background'])

    style.configure(
        ".",
        background=COLORS['background'],
        foreground=COLORS['text'],
        font=FONTS["label"],
        borderwidth=0,
    )
    style.configure("Fond.TFrame", background=COLORS['background'])
    style.configure("Blanc.TFrame", background=COLORS['panel'])
    style.configure(
        "EnTete.TFrame",
        background=COLORS['header'],
        borderwidth=1,
        relief="solid",
        bordercolor=COLORS['border'],
    )
    style.configure(
        "Carte.TFrame",
        background=COLORS['panel'],
        borderwidth=1,
        relief="solid",
        bordercolor=COLORS['border'],
        padding=INTERIOR_PANEL,
    )
    style.configure("TLabelframe.Label", background=COLORS['panel'],
                    foreground=COLORS['muted'], font=FONTS["section"])

    style.configure("Titre.TLabel", background=COLORS['header'],
                    foreground=COLORS['text'], font=FONTS['title'])
    style.configure("SousTitre.TLabel", background=COLORS['header'],
                    foreground=COLORS['muted'], font=FONTS['subtitle'])
    style.configure("Version.TLabel", background=COLORS['header'],
                    foreground=COLORS['muted'], font=FONTS["info"])
    style.configure("Section.TLabel", background=COLORS['panel'],
                    foreground=COLORS['text'], font=FONTS["section"])
    style.configure("Label.TLabel", background=COLORS['panel'],
                    foreground=COLORS['text'], font=FONTS["label"])
    style.configure("Info.TLabel", background=COLORS['panel'],
                    foreground=COLORS['muted'], font=FONTS["info"])
    for item_name, color, background_color in (
        ("Statut.TLabel", COLORS['muted'], COLORS['panel']),
        ("StatutEnCours.TLabel", COLORS['primary'], COLORS['panel']),
        ("StatutAttention.TLabel", COLORS['warning'], COLORS['panel']),
        ("StatutAnnule.TLabel", COLORS['warning'], COLORS['panel']),
        ("StatutErreur.TLabel", COLORS['error'], COLORS['panel']),
        ("StatutSucces.TLabel", COLORS['success'], COLORS['panel']),
        ("ResiduValide.TLabel", COLORS['success'], COLORS['success_background']),
        ("ResiduDepasse.TLabel", COLORS['error'], COLORS['error_background']),
        ("ResiduIndisponible.TLabel", COLORS['warning'],
         COLORS['unavailable_background']),
    ):
        font_family = FONTS['residual'] if item_name.startswith("Residu") else FONTS["label"]
        style.configure(item_name, background=background_color, foreground=color, font=font_family)

    for item_name, color, background_color in (
        ("DetectionValide.TLabel", COLORS['success'], COLORS['success_background']),
        ("DetectionVerifier.TLabel", COLORS['warning'],
         COLORS['unavailable_background']),
        ("DetectionInsuffisante.TLabel", COLORS['error'], COLORS['error_background']),
    ):
        style.configure(item_name, background=background_color, foreground=color, font=FONTS["info"])

    for item_name, background_color in (
        ("CarteValide.TLabel", COLORS['success_background']),
        ("CarteDepasse.TLabel", COLORS['error_background']),
        ("CarteIndisponible.TLabel", COLORS['unavailable_background']),
    ):
        style.configure(item_name, background=background_color, foreground=COLORS['muted'],
                        font=FONTS["label"])

    style.configure(
        "Bandeau.TFrame",
        background=COLORS['light_blue'],
        borderwidth=1,
        relief="solid",
        bordercolor=COLORS['border'],
    )
    style.configure("Bandeau.TLabel", background=COLORS['light_blue'],
                    foreground=COLORS['log_text'], font=FONTS["label"])

    style.configure(
        "Champ.TEntry",
        fieldbackground=COLORS['panel'],
        background=COLORS['panel'],
        foreground=COLORS['text'],
        bordercolor=COLORS['border'],
        lightcolor=COLORS['border'],
        darkcolor=COLORS['border'],
        padding=(8, 3),
        font=FONTS["label"],
        relief="flat",
    )
    style.map("Champ.TEntry", fieldbackground=[("readonly", COLORS['panel'])],
              bordercolor=[("focus", COLORS['primary'])])
    style.configure(
        "Champ.TCombobox",
        fieldbackground=COLORS['panel'],
        background=COLORS['panel'],
        foreground=COLORS['text'],
        arrowcolor=COLORS['muted'],
        bordercolor=COLORS['border'],
        focuscolor=COLORS['border'],
        padding=(8, 3),
        font=FONTS['list'],
    )
    style.map(
        "Champ.TCombobox",
        fieldbackground=[("disabled", COLORS['disabled']),
                         ("readonly", COLORS['panel'])],
        foreground=[("disabled", COLORS['disabled_text']),
                    ("readonly", COLORS['text'])],
        selectbackground=[("readonly", COLORS['panel'])],
        selectforeground=[("readonly", COLORS['text'])],
    )
    style.configure("Option.TCheckbutton", background=COLORS['panel'],
                    foreground=COLORS['text'], font=FONTS["label"],
                    indicatorcolor=COLORS['panel'], borderwidth=0)
    style.map("Option.TCheckbutton", background=[("active", COLORS['panel'])],
              indicatorcolor=[("selected", COLORS['primary']), ("!selected", COLORS['panel'])])

    style.configure("Option.TRadiobutton", background=COLORS['panel'],
                    foreground=COLORS['text'], font=FONTS["label"])
    style.map("Option.TRadiobutton", background=[("active", COLORS['panel'])],
              foreground=[("disabled", COLORS['disabled_text'])])

    def button_widget(item_name: str, background_color: str, message_text: str, hover: str, pressed: str, border: str) -> None:
        style.configure(
            item_name, background=background_color, foreground=message_text, font=FONTS['button'],
            padding=(10, 5), borderwidth=1, relief="flat", bordercolor=border,
            lightcolor=background_color, darkcolor=background_color, focuscolor=COLORS['primary'],
        )
        style.map(
            item_name,
            background=[("disabled", COLORS['disabled']), ("pressed", pressed),
                         ("active", hover)],
            lightcolor=[("disabled", COLORS['disabled']), ("pressed", pressed), ("active", hover)],
            darkcolor=[("disabled", COLORS['disabled']), ("pressed", pressed), ("active", hover)],
            foreground=[("disabled", COLORS['disabled_text'])],
            bordercolor=[("disabled", COLORS['disabled'])],
        )

    button_widget("TButton", COLORS['secondary_background'], COLORS['text'],
           COLORS['secondary_hover'], COLORS['secondary_hover'], COLORS['border'])
    button_widget("Secondaire.TButton", COLORS['secondary_background'], COLORS['text'],
           COLORS['secondary_hover'], COLORS['secondary_hover'], COLORS['border'])
    button_widget("Primaire.TButton", COLORS['primary'], COLORS['white'],
           COLORS['primary_hover'], COLORS['primary_pressed'], COLORS['primary'])
    button_widget("Annuler.TButton", COLORS['panel'], COLORS['error'],
           COLORS['secondary_background'], COLORS['secondary_hover'], COLORS['error'])

    style.configure(
        "Progression.Horizontal.TProgressbar",
        troughcolor=COLORS['major_grid'],
        background=COLORS['primary'],
        bordercolor=COLORS['border'],
        lightcolor=COLORS['primary'],
        darkcolor=COLORS['primary'],
        thickness=12,
        relief="flat",
    )
    style.configure("Vertical.TScrollbar", background=COLORS['secondary_background'],
                    troughcolor=COLORS['background'], bordercolor=COLORS['border'],
                    arrowcolor=COLORS['muted'], relief="flat")
    style.configure("Separateur.TFrame", background=COLORS['border'])
    style.configure("Resultat.TFrame", background=COLORS['panel'],
                    borderwidth=1, relief="solid", bordercolor=COLORS['border'])
    for item_name, background_color in (
        ("ResultatValide.TFrame", COLORS['success_background']),
        ("ResultatDepasse.TFrame", COLORS['error_background']),
        ("ResultatIndisponible.TFrame", COLORS['unavailable_background']),
    ):
        style.configure(item_name, background=background_color, borderwidth=1,
                        relief="solid", bordercolor=COLORS['border'])
    style.configure("Notification.TLabel", background=COLORS['header'],
                    foreground=COLORS['text'], font=FONTS["label"],
                    padding=(14, 8))
    return style


def draw_icon(drawing_canvas: tk.Canvas, item_name: str) -> None:
    'Draw the filmstrip and waveform or curve header icon on a canvas.'
    blue = COLORS['primary']
    gray = COLORS["axes"]
    if item_name == "film":
        drawing_canvas.create_rectangle(2, 7, 16, 29, outline=blue, width=1)
        for y in (10, 15, 20, 25):
            drawing_canvas.create_line(2, y, 5, y, fill=blue)
            drawing_canvas.create_line(13, y, 16, y, fill=blue)
        for x, height_px in ((18, 4), (21, 9), (24, 6), (27, 12), (30, 5)):
            drawing_canvas.create_line(x, 18 - height_px / 2, x, 18 + height_px / 2, fill=blue, width=2)
    else:
        drawing_canvas.create_line(2, 28, 30, 28, fill=gray, width=1)
        drawing_canvas.create_line(2, 26, 9, 17, 16, 21, 23, 7, 30, 11, fill=blue, width=2)
        for x, y in ((9, 17), (16, 21), (23, 7), (30, 11)):
            drawing_canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=blue, outline="")


def create_header(
    parent: tk.Misc,
    title_text: str,
    under_title: str,
    version: str,
    pictogram: str = "film",
) -> ttk.Frame:
    'Build the header shared by both windows.'
    frame_widget = ttk.Frame(parent, style="EnTete.TFrame",
                      padding=(INTERIOR_PANEL, 7))
    icon = tk.Canvas(frame_widget, width=32, height=32, background=COLORS['header'],
                      highlightthickness=0)
    draw_icon(icon, pictogram)
    icon.grid(row=0, column=0, rowspan=2, padx=(0, 12))
    ttk.Label(frame_widget, text=tr(title_text), style="Titre.TLabel").grid(row=0, column=1, sticky="w")
    ttk.Label(frame_widget, text=tr(under_title), style="SousTitre.TLabel").grid(
        row=1, column=1, sticky="w", pady=(3, 0))
    ttk.Label(frame_widget, text=tr(f"v{version}"), style="Version.TLabel").grid(
        row=0, column=2, rowspan=2, sticky="e")
    frame_widget.columnconfigure(1, weight=1)
    return frame_widget


def create_new_panel(parent: tk.Misc, title_text: str) -> tuple[ttk.Frame, ttk.Frame]:
    'Create a bordered panel with a title and inner content area.'
    frame_widget = ttk.Frame(parent, style="Carte.TFrame", padding=INTERIOR_PANEL)
    title_band = ttk.Frame(frame_widget, style="Blanc.TFrame")
    title_band.grid(row=0, column=0, sticky="w", pady=(0, 4))
    ttk.Label(title_band, text=tr(title_text), style="Section.TLabel").pack(side="left")
    file_contents = ttk.Frame(frame_widget, style="Blanc.TFrame")
    file_contents.grid(row=1, column=0, sticky="nsew")
    frame_widget.columnconfigure(0, weight=1)
    frame_widget.rowconfigure(1, weight=1)
    return frame_widget, file_contents


def points_curve(work_dir: Path) -> list[tuple[float, float, float]]:
    'Load time, measurement and model points from courbe_finale.csv for plotting.'
    try:
        file_lines = read_csv(work_dir / "courbe_finale.csv")
    except (OSError, ValueError):
        return []
    points: list[tuple[float, float, float]] = []
    for text_line in file_lines:
        try:
            points.append((
                float(text_line["temps"]),
                float(text_line["retard_mesure"]),
                float(text_line["retard_modele"]),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return points


def read_residuals(work_dir: Path) -> list[dict[str, object]]:
    'Read the three existing residuals without recalculating or inventing values.'
    try:
        file_lines = read_csv(work_dir / "residus.csv")
    except (OSError, ValueError):
        return []
    outcomes: list[dict[str, object]] = []
    for text_line in file_lines:
        time_point: float | None = None
        try:
            time_point = float(text_line.get("temps", 0))
        except (TypeError, ValueError):
            pass
        unmeasurable = str(text_line.get("remarque", "")).lower().startswith("non mesurable")
        stored_value: float | None = None
        if not unmeasurable:
            try:
                stored_value = float(text_line["residu"])
            except (KeyError, TypeError, ValueError):
                unmeasurable = True
        outcomes.append({
            "temps": time_point,
            "instant": format_value_timer(time_point) if time_point is not None else "--:--",
            "valeur": stored_value,
            "non_mesurable": unmeasurable,
        })
    return outcomes


def format_residuals(work_dir: Path) -> str:
    'Summarize the three measured residuals without re-running analysis.'
    payload = read_residuals(work_dir)
    if not payload:
        return "Résidus : non mesurés."
    chunks = []
    for datum in payload:
        message_text = ("non mesurable" if datum["non_mesurable"]
                 else f"{datum['valeur']:+.2f} s")
        chunks.append(f"{datum['instant']} : {message_text}")
    return "Résidus — " + " | ".join(chunks)


class Application(tk.Frame):
    'Main window for selecting inputs, processing, and reviewing previews.'

    def __init__(self, root: tk.Tk) -> None:
        'Build the UI, load preferences and center the window.'
        apply_palette()
        super().__init__(root, background=COLORS['background'], borderwidth=0, highlightthickness=0)
        configure_styles(root)
        _measurement_startup("Styles configurés")
        self.root = root
        root.title(tr("ui.audio_video_synchronization"))
        width_px, height_px = self._dimensions_initial(*DIMENSIONS_MAIN_WINDOW)
        self.root.geometry(self._arrange_centered(width_px, height_px))
        root.minsize(*self._dimensions_minimum(*MINIMUM_PRIMARY))

        self.file: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.current_step_name = ""
        self.last_step_name = "Prêt."
        self.start_pos_processing: float | None = None
        self.after_event_timer: float | None = None
        self.timer_after_event: int | None = None
        self.log_message: scrolledtext.ScrolledText | None = None
        self.notification: tk.Toplevel | None = None
        self.preview: ttk.Frame | None = None
        self.manager = None
        self.pages = {}
        self.active_page = "synchronisation"
        self.preview_buttons_clips = []
        self.preview_button_widget_export = None
        self.preview_drawing_canvas: tk.Canvas | None = None
        self.preview_explanation: ttk.Label | None = None
        self.preview_residuals_cards: list[dict[str, ttk.Label]] = []
        self.preview_button_widget_final: ttk.Button | None = None
        self.button_widget_final: ttk.Button | None = None
        self.text_label_models: ttk.Label | None = None
        self.buttons: dict[str, ttk.Button] = {}
        self.clips_valid = False
        self.output_valid = False
        self._update_detection = False
        self._loading = True
        self._detections_displayed = {}
        self._fields_editable = []
        self._id_file = None
        self._save_operation_id = None
        self._closing_requested = False
        self._timer_id: str | None = None
        self.labels_detection: dict[str, ttk.Label] = {}
        self.lists_languages: dict[str, ttk.Combobox] = {}
        self._lock_confirmation = threading.Lock()
        self.confirmations_pending: set[threading.Event] = set()

        self.ref = tk.StringVar()
        self.src = tk.StringVar()
        self.output = tk.StringVar()
        self.model = tk.StringVar()
        self.language_ref = tk.StringVar(value=DEFAULT_AUDIO_LANGUAGE)
        self.language_src = tk.StringVar(value=DEFAULT_AUDIO_LANGUAGE)
        self.check_picture = tk.BooleanVar(value=False)
        self.subtitle_mode = tk.StringVar(value="none")
        self.subtitle_reference = tk.BooleanVar(value=False)
        self.subtitle_source = tk.BooleanVar(value=False)
        self.subtitle_choices = {}
        self.subtitle_mode_buttons = {}
        self._subtitle_available = None
        self.normalize_volume = tk.BooleanVar(value=False)
        self.use_subtitles_embedded = tk.BooleanVar(value=False)
        self.timer = tk.StringVar(value="00:00")
        self.percentage = tk.StringVar(value="0 %")

        self._build_widgets()
        _measurement_startup("Widgets construits")
        self.root.update_idletasks()
        _measurement_startup("Disposition calculée")
        # Grow the window when high-DPI fonts would otherwise clip the log.
        width_px, height_px = self._dimensions_initial(
            max(DIMENSIONS_MAIN_WINDOW[0], self.winfo_reqwidth()),
            max(DIMENSIONS_MAIN_WINDOW[1], self.winfo_reqheight() + 45))
        self.root.geometry(self._arrange_centered(width_px, height_px))
        track_geometry(self.root)
        restore_window(self.root, WINDOW_FILE)
        self._load()
        _measurement_startup("Préférences chargées")
        # Setup is authoritative; old preferences may point to a resource
        # that was moved, deleted or replaced with an external path.
        model = find_whisper_model()
        self.model.set(str(model) if model else "")
        _measurement_startup("Recherche du modèle terminée")
        self._loading = False
        self._on_fields_changed()  # Also validate cached output.
        _measurement_startup("Vérification initiale du cache terminée")

        for variable in (
            self.ref, self.src, self.output, self.language_ref, self.language_src,
            self.check_picture, self.normalize_volume,
            self.use_subtitles_embedded,
        ):
            variable.trace_add("write", self._on_fields_changed)
        root.protocol("WM_DELETE_WINDOW", self._dismiss)
        self._id_file = self.after(100, self._process_file)

    def _build_widgets(self) -> None:
        'Lay out the input fields, options and main-window buttons.'
        width_px_navigation = max(160, min(230, max(tkfont.Font(font=FONTS['button']).measure(tr(item_name))
                    for item_name in ("Synchronisation", "Contrôle / Aperçu", "Modèles IA", "Paramètres", "À propos")) + 36))
        navigation = tk.Frame(self, background=COLORS["navigation"], width=width_px_navigation)
        navigation.pack(side="left", fill="y")
        navigation.pack_propagate(False)
        tk.Label(navigation, text=tr("ui.synchronizer"), font=("Segoe UI", 14, "bold"),
                 bg=COLORS["navigation"], fg=COLORS['navigation_text']).pack(anchor="w", padx=12, pady=(20, 2))
        tk.Label(navigation, text=tr("ui.audio_video"), font=("Segoe UI", 9),
                 bg=COLORS["navigation"], fg=COLORS['navigation_text']).pack(anchor="w", padx=12, pady=(0, 24))
        self.navigation_buttons = []
        self.navigation_pages = {}
        for lookup_key, item_name, action in (("synchronisation", "Synchronisation", lambda: self._show_page("synchronisation")),
                            ("apercu", "Contrôle / Aperçu", self._open_in_preview),
                            ("modeles", "Modèles IA", self._open_in_manager_models),
                            ("parametres", "Paramètres", self._open_settings),
                            ("apropos", "À propos", self._open_about)):
            button_widget = tk.Button(navigation, text=tr(item_name), command=action, anchor="w", padx=12, pady=10,
                               relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                               bg=COLORS['navigation_active'] if item_name == "Synchronisation" else COLORS["navigation"],
                               fg=COLORS['navigation_text'], activebackground=COLORS['navigation_active'],
                               activeforeground=COLORS['white'], font=FONTS['button'])
            button_widget.pack(fill="x", padx=7, pady=2)
            self.navigation_buttons.append(button_widget)
            self.navigation_pages[lookup_key] = button_widget
        tk.Label(navigation, text=tr(f"Version {VERSION}"), bg=COLORS["navigation"],
                 fg=COLORS['navigation_text'], font=FONTS["info"]).pack(side="bottom", anchor="w", padx=12, pady=12)
        self.indicator_resources = tk.Label(navigation, text="", wraplength=width_px_navigation - 25, justify="left",
                    bg=COLORS["navigation"], fg=COLORS['navigation_text'], font=FONTS["info"])
        self.indicator_resources.pack(side="bottom", anchor="w", padx=12, pady=6)
        self.spacing_pages = ttk.Frame(self, style="Fond.TFrame")
        self.spacing_pages.pack(side="left", fill="both", expand=True)
        self.spacing_pages.rowconfigure(0, weight=1)
        self.spacing_pages.columnconfigure(0, weight=1)
        spacing = self._create_new_page("synchronisation")
        spacing.grid(row=0, column=0, sticky="nsew")
        header = create_header(
            spacing,
            "Synchronisation audio / vidéo",
            "Remplacez la piste audio d'une vidéo par une piste traduite et synchronisée.",
            VERSION,
            "film",
        )
        header.pack(fill="x", pady=(0, SPACING_PANELS))
        # All panels share one vertical flow.
        # Enable scrolling only when the available height is insufficient.
        scrolling = ttk.Frame(spacing, style="Fond.TFrame")
        scrolling.pack(fill="both", expand=True)
        drawing_canvas = tk.Canvas(scrolling, bg=COLORS['background'], highlightthickness=0, height=600, width=740)
        progress_bar = ttk.Scrollbar(scrolling, orient="vertical", command=drawing_canvas.yview)
        drawing_canvas.pack(side="left", fill="both", expand=True)
        drawing_canvas.configure(yscrollcommand=progress_bar.set)
        primary = ttk.Frame(drawing_canvas, style="Fond.TFrame")
        interior = drawing_canvas.create_window((0, 0), window=primary, anchor="nw")
        primary.columnconfigure(0, weight=1, uniform="moities")
        primary.columnconfigure(1, weight=1, uniform="moities")
        self.drawing_canvas_synchronization = drawing_canvas
        self.sync_bar = progress_bar
        def fit_scrolling(event=None):
            # Let the open log occupy spare height without displacing other panels.
            # Keep the main flow scrollable on smaller screens.
            height_px_required = primary.winfo_reqheight()
            height_px_visible = drawing_canvas.winfo_height()
            overflow = height_px_required > height_px_visible
            height_px = max(height_px_required, height_px_visible) if getattr(self, 'log_message_visible', False) else height_px_required
            if int(float(drawing_canvas.itemcget(interior, "height"))) != height_px:
                drawing_canvas.itemconfigure(interior, height=height_px)
            drawing_canvas.configure(scrollregion=(0, 0, drawing_canvas.winfo_width(), height_px))
            if overflow and not progress_bar.winfo_manager():
                progress_bar.pack(side="right", fill="y", before=drawing_canvas)
            elif not overflow:
                if progress_bar.winfo_manager():
                    progress_bar.pack_forget()
                drawing_canvas.yview_moveto(0)
        self._fit_scrolling_synchronization = fit_scrolling
        primary.bind("<Configure>", fit_scrolling)
        def fit_width_px(event):
            drawing_canvas.itemconfigure(interior, width=event.width)
            fit_scrolling()
        drawing_canvas.bind("<Configure>", fit_width_px)
        def mouse_wheel(e):
            # Never intercept scrolling inside the log or lists.
            if isinstance(e.widget, (ttk.Combobox, tk.Text, tk.Scrollbar, ttk.Scrollbar)):
                return
            if progress_bar.winfo_ismapped() and (str(e.widget).startswith(str(primary)) or e.widget == drawing_canvas):
                delta = -1 if getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0 else 1
                drawing_canvas.yview_scroll(delta, "units")
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind(sequence, mouse_wheel, add="+")

        self.panels_videos = []
        for column_name, (title_text, under_title, variable, language_code, role) in enumerate((
                ("Vidéo de référence", "Image à conserver", self.ref, self.language_ref, "ref"),
                ("Vidéo source", "Audio à synchroniser", self.src, self.language_src, "src"))):
            panel, area = create_new_panel(primary, title_text)
            panel.grid(row=1, column=column_name, sticky="nsew", padx=(0, 4) if column_name == 0 else (4, 0), pady=(0, SPACING_PANELS))
            self.panels_videos.append(panel)
            area.columnconfigure(0, weight=1)
            ttk.Label(area, text=tr(under_title), style="Info.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
            fields = ttk.Entry(area, textvariable=variable, width=15, style="Champ.TEntry")
            fields.grid(row=1, column=0, sticky="ew", pady=(6, 8))
            button_widget = ttk.Button(area, text=tr("ui.browse"), command=lambda v=variable: self._choose(v, True))
            button_widget.grid(row=1, column=1, padx=(6, 0), pady=(6, 8))
            self._fields_editable.extend((fields, button_widget))
            ttk.Label(area, text=tr("ui.audio_track_language"), style="Label.TLabel").grid(row=2, column=0, columnspan=2, sticky="w")
            items_list = ttk.Combobox(area, textvariable=language_code, values=supported_languages(), state="readonly",
                                 width=10, style="Champ.TCombobox", font=FONTS['list'], exportselection=False, cursor="arrow")
            items_list.grid(row=3, column=0, sticky="ew", pady=(4, 0))
            self.lists_languages[role] = items_list
            # Tk selects the whole text after a choice even in readonly mode.
            def clear_state_selection(event: tk.Event) -> None:
                event.widget.selection_clear()
            def block_selection(event: tk.Event) -> str:
                event.widget.selection_clear()
                return "break"
            items_list.bind("<<ComboboxSelected>>", clear_state_selection, add="+")
            items_list.bind("<FocusOut>", clear_state_selection, add="+")
            for sequence in (
                "<<SelectAll>>", "<<SelectPrevChar>>", "<<SelectNextChar>>",
                "<<SelectPrevWord>>", "<<SelectNextWord>>", "<<SelectLineStart>>",
                "<<SelectLineEnd>>", "<<Paste>>", "<<PasteSelection>>", "<<Cut>>",
                "<B1-Motion>", "<Button-2>", "<B2-Motion>", "<ButtonRelease-2>",
                "<MouseWheel>", "<Button-4>", "<Button-5>",
            ):
                items_list.bind(sequence, block_selection)
            text_label = ttk.Label(area, text="", style="Info.TLabel", wraplength=300, justify="left")
            text_label.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0))
            self.labels_detection[role] = text_label

        panel_output, output_zone = create_new_panel(primary, "Fichier final")
        panel_output.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, SPACING_PANELS))
        output_zone.columnconfigure(0, weight=1)
        fields = ttk.Entry(output_zone, textvariable=self.output, width=20, style="Champ.TEntry")
        fields.grid(row=0, column=0, sticky="ew")
        button_widget = ttk.Button(output_zone, text=tr("ui.browse"), command=lambda: self._choose(self.output, False))
        button_widget.grid(row=0, column=1, padx=(8, 0))
        self._fields_editable.extend((fields, button_widget))
        panel_options, options_zone = create_new_panel(primary, "Options de traitement")
        panel_options.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, SPACING_PANELS))

        processing_row = ttk.Frame(options_zone, style="Blanc.TFrame")
        processing_row.grid(row=0, column=0, sticky="w")
        for label, variable in (("Vérifier l'image", self.check_picture),
                                ("Normaliser le volume", self.normalize_volume)):
            button = ttk.Checkbutton(processing_row, text=tr(label), variable=variable,
                                     style="Option.TCheckbutton")
            button.pack(side="left", padx=(0, 20))
            self._fields_editable.append(button)
        reuse = ttk.Checkbutton(options_zone, text=tr("ui.reuse_input_subtitles"),
                                variable=self.use_subtitles_embedded, style="Option.TCheckbutton")
        reuse.grid(row=1, column=0, sticky="w", pady=(SPACING_LINES, 0))
        self._fields_editable.append(reuse)

        panel_subtitles, subtitle_zone = create_new_panel(primary, "ui.final_subtitles")
        panel_subtitles.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, SPACING_PANELS))
        ttk.Label(subtitle_zone, text=tr("ui.subtitle_mode_label"), style="Label.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12))
        modes = ttk.Frame(subtitle_zone, style="Blanc.TFrame")
        modes.grid(row=0, column=1, sticky="w")
        for mode, label in (("none", "ui.subtitle_mode_none"), ("integrated", "ui.subtitle_mode_integrated"),
                            ("burned", "ui.subtitle_mode_burned")):
            button = ttk.Radiobutton(modes, text=tr(label), value=mode, variable=self.subtitle_mode,
                                     style="Option.TRadiobutton", command=self._subtitle_changed)
            button.pack(side="left", padx=(0, 16))
            self._fields_editable.append(button)
            self.subtitle_mode_buttons[mode] = button
        ttk.Label(subtitle_zone, text=tr("ui.subtitle_languages_label"), style="Label.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=(4, 0))
        languages_row = ttk.Frame(subtitle_zone, style="Blanc.TFrame")
        languages_row.grid(row=1, column=1, sticky="w", pady=(4, 0))
        for role, variable in (("reference", self.subtitle_reference), ("source", self.subtitle_source)):
            button = ttk.Checkbutton(languages_row, text=tr("ui.subtitle_" + role), variable=variable,
                                     style="Option.TCheckbutton", command=lambda r=role: self._subtitle_changed(r))
            button.pack(side="left", padx=(0, 16))
            self.subtitle_choices[role] = button

        panel_model, model_zone = create_new_panel(primary, "Modèles nécessaires à cette synchronisation")
        panel_model.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(0, SPACING_PANELS))
        model_zone.columnconfigure(0, weight=1)
        self.text_label_models = ttk.Label(model_zone, text="", style="Info.TLabel", wraplength=640, justify="left")
        self.text_label_models.grid(row=0, column=0, sticky="ew")
        model_zone.bind("<Configure>", lambda e: self.text_label_models.configure(wraplength=max(100, e.width - 4)))
        self._refresh_text_label_models()
        def adapt(e):
            narrow = e.width < 630
            self.panels_videos[0].grid_configure(columnspan=2 if narrow else 1, padx=(0,0) if narrow else (0,4))
            self.panels_videos[1].grid_configure(row=2 if narrow else 1, column=0 if narrow else 1,
                columnspan=2 if narrow else 1, padx=(0,0) if narrow else (4,0))
        drawing_canvas.bind("<Configure>", adapt, add="+")

        panel_processing, actions_zone = create_new_panel(primary, "Traitement")
        panel_processing.grid(row=7, column=0, columnspan=2, sticky="ew",
                                pady=(0, SPACING_PANELS))
        actions_zone.columnconfigure(0, weight=1)
        actions_primary = ttk.Frame(actions_zone, style="Blanc.TFrame")
        actions_primary.grid(row=0, column=0, sticky="ew")
        for column_name, (message_text, cmdline, style_button_widget) in enumerate((
            ("Analyser", self._begin, "Primaire.TButton"),
            ("Contrôle / aperçu", self._open_in_preview, "Secondaire.TButton"),
            ("Créer la vidéo finale", self._finalize, "Secondaire.TButton"),
        )):
            actions_primary.columnconfigure(column_name, weight=1, uniform="actions")
            button_widget = ttk.Button(actions_primary, text=tr(message_text), style=style_button_widget, command=cmdline)
            button_widget.grid(row=0, column=column_name, sticky="ew", padx=(0 if column_name == 0 else 4, 0 if column_name == 2 else 4))
            if message_text == "Créer la vidéo finale":
                self.button_widget_final = button_widget
            self.buttons[message_text] = button_widget

        actions_secondary = ttk.Frame(actions_zone, style="Blanc.TFrame")
        actions_secondary.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        actions_secondary.columnconfigure(2, weight=1)
        for column_name, message_text, cmdline, style_button_widget in (
            (0, "Nouveau projet", self._fresh, "Secondaire.TButton"),
            (1, "Ouvrir le dossier de travail", self._open_in_dir, "Secondaire.TButton"),
            (3, "Annuler", self._cancel, "Annuler.TButton"),
            (4, "Quitter", self._dismiss, "Secondaire.TButton"),
        ):
            button_widget = ttk.Button(actions_secondary, text=tr(message_text), style=style_button_widget, command=cmdline)
            button_widget.grid(row=0, column=column_name, sticky="ew", padx=(0 if column_name in (0, 3) else 6, 0))
            self.buttons[message_text] = button_widget

        tracking = ttk.Frame(actions_zone, style="Blanc.TFrame")
        tracking.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        tracking.columnconfigure(0, weight=1)
        self.progress_bar = ttk.Progressbar(
            tracking, mode="determinate", style="Progression.Horizontal.TProgressbar")
        self.progress_bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(tracking, textvariable=self.percentage, style="Info.TLabel",
                  width=6).grid(row=0, column=1, padx=(SPACING_BUTTONS, 0))
        ttk.Label(tracking, textvariable=self.timer, style="Info.TLabel",
                  width=8).grid(row=0, column=2, padx=(SPACING_BUTTONS, 0))
        self.status_code = ttk.Label(tracking, text=tr("ui.ready"), style="Statut.TLabel")
        self.status_code.grid(row=1, column=0, columnspan=3, sticky="w",
                         pady=(SPACING_LINES // 2, 0))

        panel_log_message, log_message_zone = create_new_panel(primary, "Journal technique")
        panel_log_message.grid(row=8, column=0, columnspan=2, sticky="nsew")
        self.panel_log_message = panel_log_message
        self.log_message_zone = log_message_zone
        self.log_message_visible = False
        self.button_widget_log_message = ttk.Button(panel_log_message, text=tr("ui.show_log"), command=self._toggle_log_message)
        self.button_widget_log_message.grid(row=0, column=1, sticky="e")
        log_message_zone.grid_configure(columnspan=2)
        self.primary = primary
        log_message_zone.columnconfigure(0, weight=1)
        log_message_zone.rowconfigure(0, weight=1)
        self.log_message = scrolledtext.ScrolledText(
            log_message_zone, height=1, width=40, wrap="word", state="disabled",
            font=FONTS['log'], foreground=COLORS['log_text'],
            background=COLORS['log_background'], borderwidth=0, relief="flat",
            highlightthickness=1, highlightbackground=COLORS['border'],
            highlightcolor=COLORS['border'], padx=8, pady=6,
        )
        self.log_message.grid(row=0, column=0, sticky="nsew")
        self.log_message.vbar.configure(
            background=COLORS['secondary_background'],
            troughcolor=COLORS['background'],
            activebackground=COLORS['secondary_hover'],
            relief="flat", borderwidth=0,
        )
        for tag, color in (
            ("info", COLORS['log_text']),
            ("succes", COLORS['success']),
            ("avertissement", COLORS['warning']),
            ("erreur", COLORS['error']),
            ("etape", COLORS['primary']),
        ):
            self.log_message.tag_configure(tag, foreground=color)
        self.log_message.tag_configure("etape", font=("Consolas", 10, "bold"))
        # Reduce vertical margins so all panels fit at normal size
        # without sacrificing control readability.
        for panel in (*self.panels_videos, panel_output, panel_options, panel_subtitles,
                        panel_model, panel_processing, panel_log_message):
            panel.configure(padding=(INTERIOR_PANEL, 7))
        self.pack(fill="both", expand=True)
        self.log_message_zone.grid_remove()

    def _toggle_log_message(self):
        # Use only the available client area for the log.
        # Preserve window size, position and normal or maximized state.
        self.log_message_visible = not self.log_message_visible
        self.primary.rowconfigure(8, weight=1 if self.log_message_visible else 0)
        if self.log_message_visible:
            self.log_message_zone.grid()
        else:
            self.log_message_zone.grid_remove()
        self.button_widget_log_message.configure(text=tr("Masquer le journal" if self.log_message_visible else "Afficher le journal"))
        self.root.update_idletasks()
        self._fit_scrolling_synchronization()
        if self.log_message_visible:
            self.log_message.see("end")
            # If the minimum height does not fit, keep the log accessible
            # through the main scrollbar rather than growing the window.
            def show_bottom():
                if self.log_message_visible and self.sync_bar.winfo_ismapped():
                    self.drawing_canvas_synchronization.yview_moveto(1)
            self.after_idle(show_bottom)

    def _create_new_page(self, item_name):
        page = ttk.Frame(self.spacing_pages, style="Fond.TFrame", padding=(12, 10))
        self.pages[item_name] = page
        return page

    def _manager_busy(self):
        return self.manager is not None and self.manager.busy

    def _show_page(self, item_name):
        if self._manager_busy() and item_name != "modeles":
            return
        if self.busy and item_name != "synchronisation":
            return
        if item_name not in self.pages:
            return
        for page in self.pages.values():
            page.grid_remove()
        self.pages[item_name].grid(row=0, column=0, sticky="nsew")
        self.active_page = item_name
        self._update_navigation()

    def _update_navigation(self):
        for item_name, button_widget in self.navigation_pages.items():
            active = item_name == self.active_page
            blocked = ((self.busy and item_name != "synchronisation") or
                      (self._manager_busy() and item_name != "modeles"))
            button_widget.configure(bg=COLORS['navigation_active'] if active else COLORS["navigation"],
                             state="disabled" if blocked else "normal",
                             disabledforeground="#8796AA")

    def _open_about(self):
        if self.busy or self._manager_busy():
            return
        if "apropos" not in self.pages:
            frame_widget = self._create_new_page("apropos")
            create_header(frame_widget, "À propos", "Synchroniseur audio / vidéo", VERSION, "film").pack(fill="x")
            panel, area = create_new_panel(frame_widget, "Distribution légère portable")
            panel.pack(fill="x", pady=12)
            ttk.Label(area, text=tr(f"Version {VERSION}\nTkinter · Whisper · CTranslate2 · FFmpeg\nAnglais : langue pivot entre langues différentes."), justify="left").pack(anchor="w")
            ttk.Label(area, text=tr("ui.documentation_and_licenses_readme_md_and_third"), wraplength=560).pack(anchor="w", pady=12)
        self._show_page("apropos")

    def _open_settings(self):
        if self.busy or self._manager_busy():
            return
        if "parametres" not in self.pages:
            dialog_window = self._create_new_page("parametres")
            create_header(dialog_window, "Paramètres", "Apparence et dépendances", VERSION, "film").pack(fill="x")
            # Scroll the content if screen space is limited.
            container = ttk.Frame(dialog_window, style="Fond.TFrame")
            container.pack(fill="both", expand=True)
            drawing_canvas = tk.Canvas(container, bg=COLORS['background'], highlightthickness=0)
            progress_bar = ttk.Scrollbar(container, orient="vertical", command=drawing_canvas.yview)
            progress_bar.pack(side="right", fill="y")
            drawing_canvas.pack(side="left", fill="both", expand=True)
            drawing_canvas.configure(yscrollcommand=progress_bar.set)
            frame_widget = ttk.Frame(drawing_canvas, padding=12)
            interior = drawing_canvas.create_window((0, 0), window=frame_widget, anchor="nw")
            frame_widget.bind("<Configure>", lambda _: drawing_canvas.configure(scrollregion=drawing_canvas.bbox("all")))
            drawing_canvas.bind("<Configure>", lambda e: drawing_canvas.itemconfigure(interior, width=e.width))
            panel, area = create_new_panel(frame_widget, "Apparence")
            panel.pack(fill="x", pady=(0, 12))
            self.choice_theme = tk.StringVar(value=preference())
            for item_name, stored_value in (("Clair", "clair"), ("Sombre", "sombre"), ("Système", "systeme")):
                ttk.Radiobutton(area, text=tr(item_name), value=stored_value, variable=self.choice_theme).pack(anchor="w", pady=3)
            ttk.Button(area, text=tr("ui.apply_theme"), command=self._apply_theme, style="Primaire.TButton").pack(anchor="w", pady=8)
            panel, area = create_new_panel(frame_widget, "Langue de l’interface")
            panel.pack(fill="x", pady=(0, 12))
            names = dict(interface_languages())
            names["auto"] = tr("ui.automatic_system_language")
            self._languages_interface_codes = list(names)
            self.choice_language_interface = ttk.Combobox(area, state="readonly",
                values=list(names.values()), width=35, font=FONTS['list'], exportselection=False)
            self.choice_language_interface.current(self._languages_interface_codes.index(language_preference()))
            self.choice_language_interface.pack(anchor="w", fill="x", pady=(0, 5))
            ttk.Label(area, text=tr("ui.the_interface_language_is_independent_of_the"),
                      wraplength=500, justify="left").pack(anchor="w", pady=3)
            ttk.Button(area, text=tr("ui.apply_language"), command=self._apply_language,
                       style="Primaire.TButton").pack(anchor="w", pady=(3, 5))
            ttk.Label(area, text=tr("ui.applied_on_next_launch"), style="Info.TLabel").pack(anchor="w")
            panel, area = create_new_panel(frame_widget, "Dépendances et accélération")
            panel.pack(fill="x", pady=(0, 12))
            self.details_dependencies = ttk.Label(area, wraplength=530, justify="left")
            self.details_dependencies.pack(anchor="w", pady=8, fill="x")
            area.bind("<Configure>", lambda e: self.details_dependencies.configure(wraplength=max(200,e.width-12)))
            ttk.Button(area, text=tr("ui.reconfigure_dependencies"), command=self._reconfigure_dependencies).pack(anchor="w", pady=4)
            panel, area = create_new_panel(frame_widget, "Fenêtre")
            panel.pack(fill="x")
            ttk.Label(area, text=tr("ui.window_size_position_and_maximized_state_are"), wraplength=530, justify="left").pack(anchor="w")
        file_paths = read_json_dictionary(PATHS_FILE)
        prefs = read_json_dictionary(STATE_DIR / "preferences.json")
        self.details_dependencies.configure(text=tr("Python : " + sys.executable + "\nWhisper : " + (self.model.get() or tr("ui.not_detected")) +
                  "\nAccélération configurée : " + str(prefs.get("acceleration", "gpu (repli CPU)")) +
                  "\n" + "\n".join(f"{k} : {v}" for k,v in file_paths.items() if isinstance(v,str))))
        self._show_page("parametres")

    def _apply_language(self):
        'Keep the current pages intact and apply the language after restarting.'
        if self.busy or self._manager_busy():
            return
        index = self.choice_language_interface.current()
        if index < 0:
            return
        try:
            save_language(self._languages_interface_codes[index])
        except (OSError, ValueError) as failure:
            messagebox.showerror("Langue de l’interface", f"Impossible de sauvegarder la langue : {failure}", parent=self.root)
            return
        messagebox.showinfo("Langue de l’interface", "La langue sera appliquée après fermeture et réouverture de l’application.", parent=self.root)

    def _apply_theme(self):
        try:
            save_preference(self.choice_theme.get())
            previous = dict(COLORS)
            apply_palette(self.choice_theme.get())
            configure_styles(self.root)
            recolor_widgets(self.root, previous)
            for tag, lookup_key in (("info", "journal_texte"), ("succes", "succes"), ("avertissement", "avertissement"), ("erreur", "erreur"), ("etape", "primaire")):
                self.log_message.tag_configure(tag, foreground=COLORS[lookup_key])
            if self.manager is not None:
                self.manager._styles()
                self.manager._update_table_colors()
            self._update_navigation()
            self._refresh_preview()
        except OSError as failure:
            messagebox.showerror("Thème", str(failure), parent=self.root)

    def _reconfigure_dependencies(self):
        if self.busy or self._manager_busy():
            return
        if self._save_operation_id is not None:
            self._save_state()
        remember_window(self.root, WINDOW_FILE)
        try:
            process_handle = subprocess.Popen([sys.executable, str(APP / "bootstrap" / "setup_runtime.py"), "--configurer",
                     "--parent-interface", str(os.getpid())],
                     cwd=str(APP))
        except OSError as failure:
            messagebox.showerror("Configuration", str(failure), parent=self.root)
            return
        self.root.withdraw()
        def wait_for():
            outcome = process_handle.poll()
            if outcome is None:
                self.after(200, wait_for)
            elif outcome == 0:
                self._dismiss()  # Setup will open the new window.
            else:
                show_main_window(self.root, activate=True)
        wait_for()

    def _capture_settings(self, *, search_cuda: bool = True) -> SyncConfig:
        'Snapshot the configuration before starting the background thread.'
        if not self.ref.get().strip() or not self.src.get().strip() or not self.output.get().strip():
            raise ValueError("Renseignez la vidéo référence, la vidéo source et le fichier de sortie.")
        for role, file_path in (("référence", self.ref.get()), ("source", self.src.get())):
            if not Path(file_path).is_file():
                raise ValueError(f"Vidéo {role} introuvable : {file_path}")
        model = Path(self.model.get()) if self.model.get() else None
        if not is_valid_whisper_model(model):
            model = find_whisper_model()
            self.model.set(str(model) if model else "")
        return SyncConfig(
            video_ref=Path(self.ref.get()),
            video_src=Path(self.src.get()),
            output=Path(self.output.get()),
            language_ref=self.language_ref.get() or DEFAULT_AUDIO_LANGUAGE,
            language_src=self.language_src.get() or DEFAULT_AUDIO_LANGUAGE,
            model_whisper=model,
            dll_cuda=find_cuda_dll() if search_cuda else None,
            check_picture=bool(self.check_picture.get()),
            subtitle_mode=self.subtitle_mode.get(),
            subtitle_roles=self._subtitle_roles(),
            normalize_volume=bool(self.normalize_volume.get()),
            use_subtitles_embedded=bool(self.use_subtitles_embedded.get()),
        )

    def _load(self) -> None:
        'Restore the last paths without touching the pipeline.'
        file_path = INTERFACE_SETTINGS
        if not file_path.is_file():
            return
        params = normalize_interface_preferences(read_dictionary(file_path))
        self.ref.set(str(params.get("reference", "")))
        self.src.set(str(params.get("source", "")))
        self.output.set(str(params.get("output", "")))
        self.model.set(str(params.get("model", "")))
        self.language_ref.set(normalize_audio_language(params.get("reference_language")))
        self.language_src.set(normalize_audio_language(params.get("source_language")))
        self.check_picture.set(bool(params.get("check_picture", False)))
        mode = params.get("subtitle_mode", "burned" if params.get("burn_in_subtitles", False) else "none")
        roles = params.get("subtitle_roles", ())
        self._set_subtitle_selection(mode, roles if isinstance(roles, (list, tuple)) else ())
        self.normalize_volume.set(bool(params.get("normalize_volume", False)))
        self.use_subtitles_embedded.set(bool(params.get("use_embedded_subtitles", False)))

    def _cancel_save_operation_delayed(self) -> None:
        if self._save_operation_id is not None:
            self.after_cancel(self._save_operation_id)
            self._save_operation_id = None

    def _save_state(self) -> None:
        'Save interface preferences.'
        self._cancel_save_operation_delayed()
        if self._loading:
            return
        params = {
            "reference": self.ref.get(),
            "source": self.src.get(),
            "output": self.output.get(),
            "model": self.model.get(),
            "reference_language": self.language_ref.get(),
            "source_language": self.language_src.get(),
            "check_picture": self.check_picture.get(),
            "burn_in_subtitles": self.subtitle_mode.get() == "burned",
            "subtitle_mode": self.subtitle_mode.get(),
            "subtitle_roles": list(self._subtitle_roles()),
            "normalize_volume": self.normalize_volume.get(),
            "use_embedded_subtitles": self.use_subtitles_embedded.get(),
        }
        try:
            atomic_write_text(INTERFACE_SETTINGS,
                json.dumps(compatible_interface_preferences(params), ensure_ascii=False, indent=2))
        except OSError as failure:
            self.status_code.configure(
                text=tr(f"Paramètres non sauvegardés : {failure}"),
                style="StatutErreur.TLabel",
            )

    def _subtitle_roles(self):
        return tuple(role for role, variable in (("source", self.subtitle_source),
                     ("reference", self.subtitle_reference)) if variable.get())

    def _set_subtitle_selection(self, mode, roles, available=None, preferred=None):
        mode, roles = subtitle_selection(mode, roles, available, preferred)
        self.subtitle_mode.set(mode)
        self.subtitle_source.set("source" in roles)
        self.subtitle_reference.set("reference" in roles)

    def _subtitle_changed(self, role=None):
        # In burned mode selecting either checkbox replaces the other.
        roles = self._subtitle_roles()
        if role is not None and (self.subtitle_mode.get() == "burned" or not roles):
            roles = (role,)
        self._set_subtitle_selection(self.subtitle_mode.get(), roles, available=self._subtitle_available)
        self._on_fields_changed()

    def _refresh_subtitle_choices(self):
        available = None
        languages = {}
        if self.clips_valid:
            try:
                settings = self._capture_settings(search_cuda=False)
                detection = read_json_dictionary(settings.work_directory / "langues_detectees.json")
                available = available_subtitle_roles(settings.work_directory)
                languages = {role: effective_language(settings, short, detection)
                             for role, short in (("reference", "ref"), ("source", "src"))}
            except (ValueError, OSError):
                pass
        self._subtitle_available = available
        before = (self.subtitle_mode.get(), self._subtitle_roles())
        if available is not None:
            # Never silently replace a requested language with the other one.
            if before[0] != "none" and not any(role in available for role in before[1]):
                self._set_subtitle_selection("none", ())
            else:
                self._set_subtitle_selection(*before, available=available)
        after = (self.subtitle_mode.get(), self._subtitle_roles())
        if before != after:
            self.output_valid = False
            self._cancel_save_operation_delayed()
            self._save_operation_id = self.after(250, self._save_state)
        for mode, button in self.subtitle_mode_buttons.items():
            enabled = not self.busy and (mode == "none" or available is None or bool(available))
            button.configure(state="normal" if enabled else "disabled")
        for role, button in self.subtitle_choices.items():
            code = languages.get(role, AUTO_LANGUAGE)
            label = tr("ui.subtitle_" + role)
            if code != AUTO_LANGUAGE:
                label = f"{label} ({language_identity(code)[1]})"
            if available is not None and role not in available:
                label += " — " + tr("ui.subtitle_track_unavailable")
            enabled = not self.busy and after[0] != "none" and (available is None or role in available)
            button.configure(text=label, state="normal" if enabled else "disabled")

    def _on_fields_changed(self, *args: object) -> None:
        'On a change, save settings and reassess cache validity.'
        if self._loading or self._update_detection:
            return
        # Avoid writing on every keystroke. Recheck button state immediately
        # and delay only the settings write.
        self._cancel_save_operation_delayed()
        self._save_operation_id = self.after(250, self._save_state)
        if not self.busy:
            self._check_cache()

    def _set_value_progression(self, stored_value: float) -> None:
        'Show progress and percentage without modifying the engine.'
        stored_value = max(0.0, min(100.0, float(stored_value)))
        self.progress_bar["value"] = stored_value
        self.percentage.set(f"{stored_value:.0f} %")

    def _fresh(self) -> None:
        'Reset the fields and remove saved interface preferences.'
        if self.busy:
            return
        self._cancel_save_operation_delayed()
        self._loading = True
        for variable in (self.ref, self.src, self.output, self.model):
            variable.set("")
        self.language_ref.set(DEFAULT_AUDIO_LANGUAGE)
        self.language_src.set(DEFAULT_AUDIO_LANGUAGE)
        self._set_subtitle_selection("none", ())
        for variable in (self.check_picture, self.normalize_volume, self.use_subtitles_embedded):
            variable.set(False)
        self._loading = False
        try:
            (INTERFACE_SETTINGS).unlink(missing_ok=True)
        except OSError as failure:
            messagebox.showwarning("Paramètres", f"Impossible de supprimer les anciennes préférences : {failure}", parent=self.root)
        self.clips_valid = False
        self.output_valid = False
        self._clear_state_detections()
        self._stop_timer()
        self.timer.set("00:00")
        self._set_value_progression(0)
        self._clear_state_log_message()
        self.status_code.configure(text=tr("ui.ready"), style="Statut.TLabel")
        self._dismiss_preview()
        self._activate_buttons()
        self._refresh_text_label_models()

    def _normalization_unchanged(self, settings: SyncConfig) -> bool:
        'Check whether normalization matches the cached corrected audio.'
        try:
            params = json.loads(
                (settings.work_directory / "parametres.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            params = {}
        if not isinstance(params, dict):
            params = {}
        return bool(params.get("normalisation", False)) == bool(self.normalize_volume.get())

    def _check_cache(self) -> None:
        'Refresh button states while keeping caches with matching audio settings.'
        self.clips_valid = False
        self.output_valid = False
        try:
            settings = self._capture_settings(search_cuda=False)
            unchanged = self._normalization_unchanged(settings)
            self.clips_valid = are_valid_previews(settings) and unchanged
            self.output_valid = is_valid_export(settings) and unchanged
        except (ValueError, OSError):
            pass
        self._show_detections_cache()
        self._activate_buttons()
        self._refresh_text_label_models()
        if self.active_page == "apercu":
            self._refresh_preview()

    def _show_detection(self, role: str, code: str, confidence: float) -> None:
        'Show the detected language and reliability under its selector.'
        text_label = self.labels_detection.get(role)
        if text_label is None:
            return
        code = str(code or "").strip().lower()
        if not code or code == AUTO_LANGUAGE:
            text_label.configure(text="", style="Info.TLabel")
            return
        try:
            stored_value = max(0.0, min(1.0, float(confidence or 0.0)))
        except (ValueError, TypeError):
            text_label.configure(text=tr("ui.confidence_unavailable"), style="Info.TLabel")
            self._detections_displayed.pop(role, None)
            return
        percentage = round(stored_value * 100)
        item_name = language_identity(code)[1]
        if stored_value < CONFIDENCE_LANGUAGE_MIN:
            message_text = f"{item_name} — Confiance : {percentage} % — Choix manuel obligatoire"
            style = "DetectionInsuffisante.TLabel"
        elif stored_value < CONFIDENCE_LANGUAGE_CHECK:
            message_text = f"{item_name} — Confiance : {percentage} % — À vérifier"
            style = "DetectionVerifier.TLabel"
        else:
            message_text = f"{item_name} — Confiance : {percentage} % — Acceptée"
            style = "DetectionValide.TLabel"
        text_label.configure(text=tr(message_text), style=style)
        if stored_value >= CONFIDENCE_LANGUAGE_CHECK:
            self._detections_displayed[role] = code
        else:
            self._detections_displayed.pop(role, None)
        self._refresh_text_label_models()

    def _clear_state_detections(self) -> None:
        'Clear indicators before running new language detection.'
        self._detections_displayed.clear()
        for role, variable in (("ref", self.language_ref), ("src", self.language_src)):
            self.labels_detection[role].configure(
                text=tr("" if variable.get() == AUTO_LANGUAGE else "Sélection manuelle"),
                style="Info.TLabel")

    def _show_detections_cache(self) -> None:
        'Restore the latest language detections from a valid cache.'
        self._clear_state_detections()
        # Do not show previous confidence when the engine cannot validate
        # the associated results for the current inputs.
        if not (self.clips_valid or self.output_valid):
            return
        try:
            settings = self._capture_settings(search_cuda=False)
        except (ValueError, OSError):
            return
        payload = read_json_dictionary(
            settings.work_directory / "langues_detectees.json"
        )
        for role, variable in (("ref", self.language_ref), ("src", self.language_src)):
            if variable.get() != AUTO_LANGUAGE:
                continue
            input_entry = payload.get(role, {})
            if not isinstance(input_entry, dict):
                continue
            code = str(input_entry.get("code", ""))
            if not code or code == AUTO_LANGUAGE:
                self._show_detection(role, "", 0.0)
            else:
                self._show_detection(role, code, input_entry.get("probabilite", 0.0))

    def _request_user_confirmation(self, roles: list[dict]) -> bool:
        'Wait in the background thread for an answer from the user.'
        response: dict[str, bool] = {"valeur": False}
        ui_event = threading.Event()
        with self._lock_confirmation:
            if self.cancel.is_set():
                return False
            self.confirmations_pending.add(ui_event)
        self.file.put(("confirmation", (roles, response, ui_event)))
        ui_event.wait()
        with self._lock_confirmation:
            self.confirmations_pending.discard(ui_event)
        return response["valeur"]

    def _request_user_model(self, requirements: list[dict]) -> bool:
        'Offer to install missing translation models and prepare those approved.'
        try:
            import model_manager as gm
        except Exception as failure:
            self.file.put(("journal", "Gestionnaire des modèles indisponible : "
                          + str(failure)))
            return False
        statuses = {entry["code"]: entry for entry in gm.model_language_status()}
        for code in dict.fromkeys(entry["code"] for entry in requirements):
            if gm.model_directory(code) is not None:
                continue
            status_info = statuses.get(code, {})
            byte_size = int(status_info.get("taille_archive") or 0)
            available = status_info.get("etat") == "à installer" and bool(status_info.get("url") and byte_size and status_info.get("etag"))
            ui_event = threading.Event()
            response = {"action": "annuler"}
            with self._lock_confirmation:
                if self.cancel.is_set():
                    return False
                self.confirmations_pending.add(ui_event)
            self.file.put(("modele_requis", ((code, byte_size, available), response, ui_event)))
            ui_event.wait()
            with self._lock_confirmation:
                self.confirmations_pending.discard(ui_event)
            if self.cancel.is_set() or response["action"] == "annuler":
                return False
            try:
                if response["action"] == "externe":
                    directory_path = Path(response["file_path"])
                    gm.verify_resource(directory_path)
                    gm.save_path_external(code, directory_path)
                elif available:
                    def progress_callback(display_name, byte_count, total, reused):
                        self.file.put(("progression", (f"Modèle {code}→{PIVOT_LANGUAGE} — {display_name} : {gm.readable_size(byte_count)} / {gm.readable_size(total)}", None)))
                    gm.install(code, progress_callback=progress_callback, cancellation=self.cancel)
                else:
                    return False
            except gm.Cancelled:
                return False
            except Exception as failure:
                raise RuntimeError(f"Modèle {code}→{PIVOT_LANGUAGE} : {failure}") from failure
            self.file.put(("modeles", None))
        return all(gm.model_directory(entry["code"]) is not None for entry in requirements)

    def _choice_model_missing(self, code, byte_size, available):
        from tkinter import filedialog
        import model_manager as gm
        dialog_window = tk.Toplevel(self.root)
        dialog_window.withdraw()
        dialog_window.title(tr("ui.translation_model_required"))
        dialog_window.transient(self.root)
        frame_widget = ttk.Frame(dialog_window, padding=20)
        frame_widget.pack(fill="both", expand=True)
        ttk.Label(frame_widget, text=tr(f"{language_identity(code)[1]} → anglais"), font=FONTS['title']).pack(anchor="w")
        message_text = ("Archive publique : " + gm.readable_size(byte_size) + " (conversion locale ensuite)." if available else "Aucune archive validée pour cette langue. Choisissez un modèle CT2 compatible.")
        ttk.Label(frame_widget, text=tr(message_text + "\nL’analyse reprendra après validation du modèle."), wraplength=430, justify="left").pack(anchor="w", pady=12)
        response = {"action": "annuler"}
        def choose():
            directory_path = gm.browse_dir(dialog_window, code)
            if directory_path and messagebox.askyesno("Confirmer la paire", f"Ce modèle traduit-il bien {code} vers anglais ?", parent=dialog_window):
                response.update(action="externe", file_path=str(directory_path))
                dialog_window.destroy()
        def download():
            response["action"] = "telecharger"
            dialog_window.destroy()
        ttk.Button(frame_widget, text=tr("ui.download_and_prepare"), style="Primaire.TButton", command=download, state="normal" if available else "disabled").pack(fill="x", pady=3)
        ttk.Button(frame_widget, text=tr("ui.choose_an_existing_model"), command=choose).pack(fill="x", pady=3)
        ttk.Button(frame_widget, text=tr("ui.cancel"), command=dialog_window.destroy).pack(fill="x", pady=3)
        center_dialogue(dialog_window, self.root)
        dialog_window.deiconify()
        dialog_window.wait_visibility()
        dialog_window.grab_set()
        dialog_window.focus_set()
        self.root.wait_window(dialog_window)
        return response

    def _release_confirmations(self) -> None:
        'Wake background threads that are waiting for user input.'
        with self._lock_confirmation:
            events = list(self.confirmations_pending)
            self.confirmations_pending.clear()
        for ui_event in events:
            ui_event.set()

    def _activate_buttons(self) -> None:
        'Update button availability without changing the pipeline.'
        ready = bool(self.clips_valid and not self.busy)
        statuses = {
            "Nouveau projet": "disabled" if self.busy else "normal",
            "Analyser": "disabled" if self.busy else "normal",
            "Contrôle / aperçu": "normal" if ready else "disabled",
            "Créer la vidéo finale": "normal" if ready else "disabled",
            "Ouvrir le dossier de travail": "normal" if ready else "disabled",
            "Annuler": "normal" if self.busy else "disabled",
            "Quitter": "normal",
        }
        for message_text, button_widget in self.buttons.items():
            button_widget.configure(state=statuses.get(message_text, "disabled"))
        for fields in self._fields_editable:
            fields.configure(state="disabled" if self.busy else "normal")
        self._refresh_subtitle_choices()
        self._update_navigation()
        # Keep pipeline settings fixed during processing.
        for items_list in self.lists_languages.values():
            items_list.configure(state="disabled" if self.busy else "readonly")
            items_list.selection_clear()
        if self.preview_button_widget_final is not None and self.preview_button_widget_final.winfo_exists():
            output_ok = bool(self.output_valid and not self.busy)
            self.preview_button_widget_final.configure(state="normal" if output_ok else "disabled")
        for button_widget in self.preview_buttons_clips:
            if button_widget.winfo_exists():
                button_widget.configure(state="normal" if ready else "disabled")
        if self.preview_button_widget_export is not None:
            self.preview_button_widget_export.configure(state="normal" if ready else "disabled")

    def _clear_state_log_message(self) -> None:
        'Clear the log displayed in the main window.'
        if self.log_message is None:
            return
        try:
            self.log_message.configure(state="normal")
            self.log_message.delete("1.0", "end")
            self.log_message.configure(state="disabled")
        except tk.TclError:
            pass

    def _log_message(self, message: object) -> None:
        'Append a log entry, applying color only to its visual presentation.'
        if self.log_message is None:
            return
        message_text = str(message)
        bottom_edge = message_text.lower()
        if bottom_edge.startswith("===") or bottom_edge.startswith("étape "):
            tag = "etape"
        elif any(single_word in bottom_edge for single_word in ("erreur", "échec", "introuvable", "refus")):
            tag = "erreur"
        elif any(single_word in bottom_edge for single_word in ("annulé", "avertissement", "peu fiable")):
            tag = "avertissement"
        elif any(single_word in bottom_edge for single_word in ("terminé", "réussi", "validé")):
            tag = "succes"
        else:
            tag = "info"
        try:
            self.log_message.configure(state="normal")
            self.log_message.insert("end", tr(message_text) + "\n", tag)
            self.log_message.see("end")
            self.log_message.configure(state="disabled")
        except tk.TclError:
            pass

    def _choose(self, variable: tk.StringVar, video_file: bool) -> None:
        'Open a local file picker.'
        from tkinter import filedialog
        types = [(tr("ui.videos"), "*.mp4 *.mkv *.avi *.mov *.m4v"), (tr("ui.all_files"), "*")]
        file_path = filedialog.asksaveasfilename(parent=self.root, filetypes=types) if not video_file else filedialog.askopenfilename(parent=self.root, filetypes=types)
        if file_path:
            variable.set(file_path)

    def _refresh_text_label_models(self) -> None:
        if self.text_label_models is None:
            return
        model = self.model.get()
        # The path was found at startup. Do not scan the Hugging Face cache
        # on each keystroke in a file field.
        whisper = "Whisper : disponible" if is_valid_whisper_model(model) else "Whisper : à vérifier"
        prefs = read_json_dictionary(STATE_DIR / "preferences.json")
        if prefs.get("acceleration") != "cpu" and not hasattr(self, '_cuda_available'):
            self._cuda_available = bool(find_cuda_dll())
        accel = "CPU configuré" if prefs.get("acceleration") == "cpu" else "CUDA : DLL détectées" if self._cuda_available else "CPU / repli"
        self.indicator_resources.configure(text=tr(whisper + "\n" + accel))
        languages = [normalize_language_code(v.get()) for v in (self.language_ref, self.language_src)]
        for i, role in enumerate(("ref", "src")):
            if languages[i] == AUTO_LANGUAGE:
                languages[i] = self._detections_displayed.get(role, AUTO_LANGUAGE)
        if AUTO_LANGUAGE in languages or not all(languages):
            message_text = "Modèles Marian déterminés après identification et confirmation des deux langues."
        elif languages[0] == languages[1]:
            message_text = "Même langue : comparaison directe, aucun modèle Marian requis."
        else:
            file_lines = [f"Marian {code.upper()} → {PIVOT_LANGUAGE.upper()} : " + ("disponible" if find_translation_model(code) else "à préparer") for code in models_required(*languages)]
            message_text = "  •  ".join(tr(text_line) for text_line in file_lines) + " — " + tr("ui.comparison_in_english")
        self.text_label_models.configure(text=tr(whisper + "\n" + message_text))

    def _open_in_manager_models(self) -> None:
        if self.busy:
            return
        try:
            if self.manager is None:
                import model_manager as gm
                page = self._create_new_page("modeles")
                self.manager = gm.ModelManager(self.root, embedded=page,
                    on_change=self._update_status_info_models)
            else:
                self.manager._refresh()
            self._show_page("modeles")
        except Exception as failure:
            messagebox.showerror("Modèles de traduction", str(failure), parent=self.root)

    def _update_status_info_models(self):
        self._refresh_text_label_models()
        self._update_navigation()

    def _open_in_dir(self) -> None:
        'Open the output work directory if it exists.'
        try:
            settings = self._capture_settings()
        except (ValueError, OSError) as failure:
            messagebox.showerror("Paramètres", str(failure), parent=self.root)
            return
        directory_path = settings.work_directory
        directory_path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(directory_path))
        else:
            subprocess.Popen(["xdg-open", str(directory_path)])

    def _begin(self) -> None:
        'Start complete analysis without blocking Tkinter.'
        if self.busy or self._manager_busy():
            return
        try:
            settings = self._capture_settings()
        except (ValueError, OSError) as failure:
            messagebox.showerror("Paramètres", str(failure), parent=self.root)
            return
        self._prepare_processing("1. Analyser")
        def action():
            pipeline = Pipeline(
                settings,
                log_message=lambda message: self.file.put(("journal", message)),
                progress_callback=lambda message_text, percentage: self.file.put(
                    ("progression", (message_text, percentage))),
                cancel=self.cancel,
                detection=lambda role, code, confidence: self.file.put(
                    ("detection", (role, code, confidence))),
                confirmation=self._request_user_confirmation,
                model_required=self._request_user_model,
            )
            pipeline.all_items()
        try:
            threading.Thread(target=self._run_worker,
                             args=(settings, None, "1. Analyser", action),
                             daemon=True).start()
        except (RuntimeError, OSError) as failure:
            self.after_event_timer = time.monotonic()
            self._finish("err", (settings, str(failure)))

    def _finalize(self) -> None:
        'Generate the final MP4 after preview validation.'
        if self.busy or self._manager_busy() or not self.clips_valid:
            return
        try:
            settings = self._capture_settings()
        except (ValueError, OSError) as failure:
            messagebox.showerror("Paramètres", str(failure), parent=self.root)
            return
        self._prepare_processing("Fichier final")
        def action():
            pipeline = Pipeline(
                settings,
                log_message=lambda message: self.file.put(("journal", message)),
                progress_callback=lambda message_text, percentage: self.file.put(
                    ("progression", (message_text, percentage))),
                cancel=self.cancel,
                detection=lambda role, code, confidence: self.file.put(
                    ("detection", (role, code, confidence))),
            )
            pipeline.export_video()
        try:
            threading.Thread(target=self._run_worker,
                             args=(settings, None, "Fichier final", action),
                             daemon=True).start()
        except (RuntimeError, OSError) as failure:
            self.after_event_timer = time.monotonic()
            self._finish("err", (settings, str(failure)))

    def _prepare_processing(self, step_name: str) -> None:
        'Set up progress, timing and buttons before processing.'
        self._show_page("synchronisation")
        self.busy = True
        self.current_step_name = step_name
        self.cancel.clear()
        self.start_pos_processing = time.monotonic()
        self.after_event_timer = None
        self.timer_after_event = None
        self.timer.set("00:00")
        self._set_value_progression(0)
        self._clear_state_log_message()
        self._log_message(f"=== {tr(step_name)} ===")
        self.status_code.configure(text=tr(f"{step_name} — démarrage…"), style="StatutEnCours.TLabel")
        self.clips_valid = False
        self.output_valid = False
        self._clear_state_detections()
        self._activate_buttons()
        self._refresh_text_label_models()
        self._tick_timer()

    def _run_worker(
        self,
        settings: SyncConfig,
        pipeline: Pipeline | None,
        step_name: str,
        action: object,
    ) -> None:
        'Run a pipeline stage and queue its result.'
        try:
            action()  # type: ignore[operator]
        except Cancelled:
            message = ("annule", settings)
        except UndeterminedLanguage as failure:
            message_text = f"{failure}. Choisissez la langue dans la liste, puis relancez l'analyse."
            message = ("err", (settings, message_text))
        except Exception as failure:
            detail = str(failure)
            if isinstance(failure, subprocess.CalledProcessError) and failure.stderr:
                raw = failure.stderr
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                detail += "\n" + str(raw).strip()[-2000:]
            message = ("err", (settings, detail))
        else:
            message = ("ok", settings)
        finally:
            # Record the time before publishing: the main thread may read
            # the message on its next queue pass.
            self.after_event_timer = time.monotonic()
        self.file.put(message)

    def _process_file(self) -> None:
        'Consume background messages on the main Tkinter thread.'
        try:
            while True:
                kind, message = self.file.get_nowait()
                if kind == "progression":
                    message_text, percentage = message
                    if message_text:
                        self.last_step_name = message_text
                    if percentage is not None:
                        self._set_value_progression(float(percentage))
                    self.status_code.configure(
                        text=tr(self.current_step_name) + " — " + tr(self.last_step_name),
                        style="StatutEnCours.TLabel",
                    )
                elif kind == "journal":
                    self._log_message(message)
                    if not self.last_step_name:
                        self.status_code.configure(text=tr(str(message)), style="Statut.TLabel")
                elif kind == "detection":
                    role, code, confidence = message
                    if self._update_detection:
                        continue
                    # Detection is not manual selection. Leave Auto in the selector
                    # and show the effective language underneath it.
                    variable = self.language_ref if role == "ref" else self.language_src
                    if variable.get() == AUTO_LANGUAGE:
                        self._show_detection(role, code, confidence)
                elif kind == "confirmation":
                    roles, response, ui_event = message
                    uncertain = [
                        role for role in roles
                        if CONFIDENCE_LANGUAGE_MIN <= role["confiance"] < CONFIDENCE_LANGUAGE_CHECK
                    ]
                    try:
                        if uncertain and not self.cancel.is_set():
                            file_lines = "\n".join(
                                f"  {language_identity(role['code'])[1]} — "
                                f"Confiance : {round(role['confiance'] * 100)} %"
                                for role in uncertain
                            )
                            response["valeur"] = messagebox.askyesno(
                                "Langues à vérifier",
                                "La détection automatique est incertaine :\n"
                                f"{file_lines}\n\n"
                                "La transcription complète est suspendue.\n"
                                "Continuer avec ces langues ?\n\n"
                                "Répondez « Non » pour choisir la langue dans la liste, "
                                "puis relancez l'analyse.", parent=self.root
                            )
                        else:
                            response["valeur"] = True
                        if response["valeur"]:
                            for role in roles:
                                self._detections_displayed[role["role"]] = role["code"]
                            self._refresh_text_label_models()
                    finally:
                        ui_event.set()
                elif kind == "modele_requis":
                    details, response, ui_event = message
                    try:
                        if not self.cancel.is_set():
                            response.update(self._choice_model_missing(*details))
                    finally:
                        ui_event.set()
                elif kind == "modeles":
                    self._refresh_text_label_models()
                elif kind in ("ok", "annule", "err"):
                    self._finish(kind, message)
                    if self._closing_requested:
                        return
        except queue.Empty:
            pass
        except Exception as failure:
            if self.busy:
                self.cancel.set()
            self._release_confirmations()
            self._log_message(f"Erreur de suivi : {failure}")
            self.status_code.configure(text=tr(f"Erreur de suivi : {failure}"), style="StatutErreur.TLabel")
        if self.winfo_exists():
            self._id_file = self.after(120, self._process_file)

    def _finish(self, kind: str, message: object) -> None:
        'Show the stage result and refresh button availability.'
        self.busy = False
        self.cancel.clear()
        self._stop_timer()
        if self._closing_requested:
            self._dismiss()
            return
        settings = message if kind != "err" else message[0]  # type: ignore[index]
        if kind == "ok":
            self._set_value_progression(100)
            self.status_code.configure(
                text=tr(f"{self.current_step_name} — terminé en {format_value_duration(self.timer_after_event or 0)}"),
                style="StatutSucces.TLabel",
            )
            try:
                self.clips_valid = are_valid_previews(settings)
                self.output_valid = is_valid_export(settings)
            except OSError:
                self.clips_valid = False
                self.output_valid = False
            self._log_message(
                f"{self.current_step_name} terminé en {format_value_duration(self.timer_after_event or 0)}")
            self._notify(f"{self.current_step_name} terminé")

        elif kind == "annule":
            self._set_value_progression(0)
            self.status_code.configure(text=tr(f"{self.current_step_name} — annulé"),
                                  style="StatutAnnule.TLabel")
            self.timer_after_event = None
            self._log_message(f"{self.current_step_name} annulé")
            self._notify("Traitement annulé")
        else:
            message_text = str(message[1])  # type: ignore[index]
            self._set_value_progression(0)
            self.status_code.configure(text=tr(self.current_step_name) + " — " + tr(message_text),
                                  style="StatutErreur.TLabel")
            self._log_message(f"Erreur : {message_text}")
            self._notify(f"Erreur : {message_text[:120]}")
            try:
                messagebox.showerror(
                    f"{self.current_step_name or 'Traitement'} interrompu",
                    message_text, parent=self.root)
            except tk.TclError:
                pass
        export_interrupted = kind != "ok" and self.current_step_name == "Fichier final"
        self.current_step_name = ""
        self.last_step_name = ""
        if export_interrupted:
            self._check_cache()
        self._activate_buttons()
        if self.preview is not None and self.preview.winfo_exists():
            self._refresh_preview()

    def _tick_timer(self) -> None:
        'Refresh the timer on the Tkinter thread only.'
        if self.start_pos_processing is None:
            return
        self.timer.set(format_value_timer(time.monotonic() - self.start_pos_processing))
        self._timer_id = self.after(500, self._tick_timer)

    def _stop_timer(self) -> None:
        'Stop the timer and display the total duration once.'
        if self._timer_id is not None:
            try:
                self.after_cancel(self._timer_id)
            except (ValueError, tk.TclError):
                pass
            self._timer_id = None
        if self.start_pos_processing is not None and self.after_event_timer is not None:
            duration_seconds = self.after_event_timer - self.start_pos_processing
            self.timer.set(format_value_timer(duration_seconds))
            self.timer_after_event = int(round(duration_seconds))

    def _notify(self, message_text: str) -> None:
        'Show a temporary notification above the main window.'
        try:
            if self.notification is not None and self.notification.winfo_exists():
                self.notification.destroy()
            dialog_window = tk.Toplevel(self.root)
            dialog_window.overrideredirect(True)
            dialog_window.transient(self.root)
            dialog_window.configure(background=COLORS['header'])
            ttk.Label(dialog_window, text=tr(message_text), style="Notification.TLabel").pack()
            dialog_window.update_idletasks()
            width_px = dialog_window.winfo_width()
            x = self.root.winfo_rootx() + self.root.winfo_width() - width_px - 20
            y = self.root.winfo_rooty() + self.root.winfo_height() - 70
            dialog_window.geometry(f"+{max(0, x)}+{max(0, y)}")
            self.notification = dialog_window
            dialog_window.after(6000, dialog_window.destroy)
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        'Request cancellation of the current operation.'
        if self.busy:
            self.cancel.set()
            self._release_confirmations()

    def _dismiss(self) -> None:
        'Wait for cancellation before destroying the window.'
        if self.busy:
            if not self._closing_requested and messagebox.askyesno("Quitter", "Annuler le traitement puis fermer l'application ?", parent=self.root):
                self._closing_requested = True
                self._cancel()
                self.status_code.configure(text=tr("ui.cancellation_requested_closing_after_processing_stops"), style="StatutAttention.TLabel")
            return
        if self._manager_busy():
            messagebox.showinfo("Modèles IA", "Une opération est en cours. Annulez-la et attendez son arrêt avant de quitter.", parent=self.root)
            self._show_page("modeles")
            return
        if self._save_operation_id is not None:
            self._save_state()
        remember_window(self.root, WINDOW_FILE)
        if self._id_file is not None:
            self.after_cancel(self._id_file)
        if self.manager is not None:
            self.manager._stop_tracking()
        self._dismiss_preview()
        if self.notification is not None and self.notification.winfo_exists():
            self.notification.destroy()
        self.cancel.set()
        self._release_confirmations()
        self._stop_timer()
        self.root.destroy()

    def _limits_screen(self) -> tuple[int, int]:
        'Return logical dimensions bounded by the work area.'
        try:
            screen_width_px = max(320, int(self.root.winfo_screenwidth()))
            screen_height_px = max(240, int(self.root.winfo_screenheight()))
        except (AttributeError, tk.TclError):
            screen_width_px, screen_height_px = 1920, 1080
        work_width_px, work_height_px = area_usable(self.root)
        return min(screen_width_px, work_width_px), min(screen_height_px, work_height_px)

    def _dimensions_initial(self, width_px: int, height_px: int) -> tuple[int, int]:
        'Fit initial geometry to the work area at any Windows display scale.'
        limit_width_px, limit_height_px = self._limits_screen()
        return (
            max(320, min(width_px, limit_width_px - 2 * MARGIN)),
            max(240, min(height_px, limit_height_px - 2 * MARGIN - 40)),
        )

    def _dimensions_minimum(self, width_px: int, height_px: int) -> tuple[int, int]:
        'Keep the minimum size below the initial viewable geometry.'
        initial = self._dimensions_initial(width_px, height_px)
        return min(width_px, initial[0]), min(height_px, initial[1])

    def _arrange_centered(self, width_px: int, height_px: int) -> str:
        'Center a window within the work area with positive offsets.'
        limit_width_px, limit_height_px = self._limits_screen()
        x = max(0, (limit_width_px - width_px) // 2)
        y = max(0, (limit_height_px - height_px) // 2)
        return f"{width_px}x{height_px}+{x}+{y}"

    def _open_in_preview(self) -> None:
        'Show the review page in the main window without taking an input grab.'
        if self.busy or self._manager_busy():
            return
        if self.preview is None:
            self._build_preview()
        self._show_page("apercu")
        self._refresh_preview()

    def _build_preview(self):
        dialog_window = self._create_new_page("apercu")
        self.preview = dialog_window
        header = create_header(
            dialog_window,
            "Aperçu et contrôle de la synchronisation",
            "Vérifiez la correction de la dérive audio et consultez les extraits de contrôle.",
            VERSION,
            "courbe",
        )
        header.grid(row=0, column=0, sticky="ew", padx=MARGIN, pady=(MARGIN, SPACING_PANELS))

        banner = ttk.Frame(dialog_window, style="Bandeau.TFrame",
                            padding=(INTERIOR_PANEL, 6))
        banner.grid(row=1, column=0, sticky="ew", padx=MARGIN, pady=(0, SPACING_PANELS))
        self.preview_explanation = ttk.Label(
            banner, style="Bandeau.TLabel", justify="left",
            wraplength=650,
        )
        self.preview_explanation.pack(fill="x")


        panel_chart, zone_chart = create_new_panel(dialog_window, "Courbe de dérive")
        panel_chart.grid(row=2, column=0, sticky="nsew", padx=MARGIN,
                               pady=(0, SPACING_PANELS))
        dialog_window.columnconfigure(0, weight=1)
        dialog_window.rowconfigure(2, weight=1)
        zone_chart.columnconfigure(0, weight=1)
        zone_chart.rowconfigure(0, weight=1)
        drawing_canvas = tk.Canvas(
            zone_chart, width=100, height=100, background=COLORS['panel'], highlightthickness=0,
            highlightbackground=COLORS['border'],
        )
        drawing_canvas.grid(row=0, column=0, sticky="nsew")
        self.preview_drawing_canvas = drawing_canvas
        drawing_canvas.bind("<Configure>", lambda _: self._redraw_preview_current())
        banner.bind("<Configure>", lambda e: self.preview_explanation.configure(wraplength=max(220, e.width - 24)))

        panel_residuals, zone_residuals = create_new_panel(dialog_window, "Résidus après correction")
        panel_residuals.grid(row=3, column=0, sticky="ew", padx=MARGIN, pady=(0, SPACING_PANELS))
        for column_name in range(3):
            zone_residuals.columnconfigure(column_name, weight=1, uniform="residus")
        zone_residuals.rowconfigure(0, minsize=46)
        self.preview_residuals_cards = []
        for index, (title_text, _) in enumerate(NAMES_CLIPS):
            card = ttk.Frame(zone_residuals, style="Resultat.TFrame",
                              padding=(8, 4))
            card.grid(row=0, column=index, sticky="nsew",
                       padx=(0, SPACING_PANELS if index < 2 else 0))
            display_name = ttk.Label(card, text=tr(title_text), style="CarteIndisponible.TLabel")
            display_name.grid(row=0, column=0, sticky="w")
            instant = ttk.Label(card, text=tr("--:--"), style="CarteIndisponible.TLabel")
            instant.grid(row=1, column=0, sticky="w")
            stored_value = ttk.Label(card, text=tr("ui.not_measured"), style="ResiduIndisponible.TLabel")
            stored_value.grid(row=0, column=1, rowspan=2, sticky="e")
            card.columnconfigure(0, weight=1)
            self.preview_residuals_cards.append(
                {"cadre": card, "titre": display_name, "instant": instant, "valeur": stored_value})

        actions = ttk.Frame(dialog_window, style="Fond.TFrame", padding=(MARGIN, SPACING_PANELS))
        actions.grid(row=4, column=0, sticky="ew")
        for column_name in range(3):
            actions.columnconfigure(column_name, weight=1)
        self.preview_buttons_clips = []
        for column_name, (title_text, item_name) in enumerate(NAMES_CLIPS):
            button_widget = ttk.Button(actions, text=tr(f"Extrait {title_text.lower()}"), style="Secondaire.TButton",
                command=lambda n=item_name: self._read_clip_current(n))
            button_widget.grid(row=0, column=column_name, sticky="ew", padx=3, pady=3)
            self.preview_buttons_clips.append(button_widget)
        self.preview_button_widget_final = ttk.Button(actions, text=tr("ui.play_final_file"), style="Secondaire.TButton",
            command=self._read_final_current)
        self.preview_button_widget_final.grid(row=1, column=0, sticky="ew", padx=3, pady=3)
        ttk.Button(actions, text=tr("ui.back_to_synchronization"), command=lambda: self._show_page("synchronisation")).grid(row=1, column=1, sticky="ew", padx=3, pady=3)
        self.preview_button_widget_export = ttk.Button(actions, text=tr("ui.create_final_file"), style="Primaire.TButton", command=self._finalize)
        self.preview_button_widget_export.grid(row=1, column=2, sticky="ew", padx=3, pady=3)

    def _redraw_preview_current(self):
        if self.preview_drawing_canvas is None or self.active_page != "apercu":
            return
        if not self.clips_valid or self.busy:
            self.preview_drawing_canvas.delete("all")
            self.preview_drawing_canvas.create_text(max(10,self.preview_drawing_canvas.winfo_width()//2), max(10,self.preview_drawing_canvas.winfo_height()//2),
                text=tr("ui.no_valid_analysis_for_this_project"), fill=COLORS['muted'], font=FONTS["label"])
            return
        try:
            self._redraw_preview(self._capture_settings())
        except (ValueError, OSError):
            pass

    def _read_clip_current(self, item_name):
        if self.clips_valid and not self.busy:
            self._read_clip(self._capture_settings(), item_name)

    def _read_final_current(self):
        if self.output_valid and not self.busy:
            self._read_file_final(self._capture_settings())

    def _dismiss_preview(self) -> None:
        'Return to synchronization without destroying the review page.'
        if self.active_page == "apercu":
            self._show_page("synchronisation")
        if self.preview is not None:
            self._refresh_preview()

    def _tolerance(self, settings: SyncConfig) -> float:
        'Read the saved tolerance without changing it.'
        try:
            parameters = json.loads(
                (settings.work_directory / "parametres.json").read_text(encoding="utf-8"))
            return float(parameters.get("tolerance_residu", 0.30))
        except (OSError, ValueError, TypeError):
            return 0.30

    @staticmethod
    def _text_explanation_preview(tolerance: float) -> str:
        'Explain the preview without repeating the plot legend.'
        return (
            "Écart mesuré : dérive avant correction. Modèle : correction calculée. "
            "Résidus : écarts après correction.\n"
            f"Lecture seule — Tolérance : ±{format_value_tolerance(tolerance)} s"
        )

    def _redraw_preview(self, settings: SyncConfig) -> None:
        'Redraw the curve after a canvas resize.'
        if self.preview_drawing_canvas is None or not self.preview_drawing_canvas.winfo_exists():
            return
        self._draw_curve(
            self.preview_drawing_canvas,
            settings.work_directory,
            self._tolerance(settings),
        )

    def _refresh_preview(self) -> None:
        'Redraw the drift curve and residuals without measuring again.'
        if self.preview is None or not self.preview.winfo_exists():
            return
        if not self.clips_valid or self.busy:
            if self.preview_explanation is not None:
                self.preview_explanation.configure(text=tr("ui.run_a_valid_analysis_to_display_the"))
            for card in self.preview_residuals_cards:
                card["cadre"].configure(style="ResultatIndisponible.TFrame")
                card["titre"].configure(style="CarteIndisponible.TLabel")
                card["instant"].configure(text=tr("--:--"), style="CarteIndisponible.TLabel")
                card["valeur"].configure(text=tr("ui.not_measured"), style="ResiduIndisponible.TLabel")
            self._redraw_preview_current()
            self._activate_buttons()
            return
        try:
            settings = self._capture_settings()
        except (ValueError, OSError):
            return
        work_dir = settings.work_directory
        tolerance = self._tolerance(settings)
        if (self.preview_explanation is not None
                and self.preview_explanation.winfo_exists()):
            self.preview_explanation.configure(
                text=tr(self._text_explanation_preview(tolerance)))
        if self.preview_drawing_canvas is not None:
            self._draw_curve(self.preview_drawing_canvas, work_dir, tolerance)
        payload = read_residuals(work_dir)
        for index, card in enumerate(self.preview_residuals_cards):
            if not card["cadre"].winfo_exists():
                continue
            style_card = "ResultatIndisponible.TFrame"
            style_value = "ResiduIndisponible.TLabel"
            text_value = "non mesuré"
            text_instant = "--:--"
            if index < len(payload):
                datum = payload[index]
                text_instant = str(datum["instant"])
                if not datum["non_mesurable"] and datum["valeur"] is not None:
                    stored_value = float(datum["valeur"])
                    if abs(stored_value) <= tolerance:
                        style_card = "ResultatValide.TFrame"
                        style_value = "ResiduValide.TLabel"
                    else:
                        style_card = "ResultatDepasse.TFrame"
                        style_value = "ResiduDepasse.TLabel"
                    text_value = f"{stored_value * 1000:+.0f} ms"
                else:
                    text_value = "non mesurable"
            style_display_name = style_card.replace("Resultat", "Carte").replace(
                ".TFrame", ".TLabel")
            card["instant"].configure(text=tr(text_instant), style=style_display_name)
            card["titre"].configure(style=style_display_name)
            card["valeur"].configure(text=tr(text_value), style=style_value)
            card["cadre"].configure(style=style_card)
        self._activate_buttons()

    def _read_clip(self, settings: SyncConfig, item_name: str) -> None:
        'Play an existing preview in VLC or the system player.'
        file_path = settings.work_directory / item_name
        if not file_path.is_file():
            messagebox.showinfo("Aperçu", f"Extrait indisponible : {item_name}", parent=self.root)
            return
        self._read_file(file_path)

    def _read_file_final(self, settings: SyncConfig) -> None:
        'Play the final MP4 if it still matches the analyzed inputs.'
        if not self.output_valid or not is_valid_export(settings):
            messagebox.showinfo("Aperçu", "Le fichier final n'est pas disponible.", parent=self.root)
            return
        self._read_file(settings.output)

    def _read_file(self, file_path: Path) -> None:
        'Open a video in VLC or in the default video player.'
        vlc = find_vlc()
        try:
            if vlc is not None:
                subprocess.Popen([str(vlc), str(file_path)])
            elif os.name == "nt":
                os.startfile(str(file_path))
            else:
                subprocess.Popen(["xdg-open", str(file_path)])
        except OSError as failure:
            messagebox.showerror("Lecture", str(failure), parent=self.root)

    @staticmethod
    def _draw_curve(drawing_canvas: tk.Canvas, work_dir: Path, tolerance: float) -> None:
        'Plot the drift curve and its markers without modifying the cache.'
        # Calling update_idletasks() here would trigger another Configure event
        # and draw the curve twice.
        drawing_canvas.delete("all")
        width_px = max(100, drawing_canvas.winfo_width())
        height_px = max(100, drawing_canvas.winfo_height())
        left_side, right_side = 76, 24
        top_edge, bottom_edge = 28, 76
        x0, x1 = left_side, width_px - right_side
        y0, y1 = top_edge, height_px - bottom_edge
        if x1 <= x0 or y1 <= y0:
            return

        points = points_curve(work_dir)
        duration_seconds = max((p[0] for p in points), default=600.0)
        duration_seconds = max(60.0, duration_seconds)
        values = [0.0, tolerance, -tolerance]
        for time_point, measurement, model in points:
            values.extend((measurement, model))
        vmin, vmax = min(values), max(values)
        gap = max(0.2, (vmax - vmin) * 0.10)
        vmin -= gap
        vmax += gap

        def xy(time_point: float, stored_value: float) -> tuple[float, float]:
            x = x0 + (max(0.0, min(duration_seconds, time_point)) / duration_seconds) * (x1 - x0)
            y = y1 - ((stored_value - vmin) / (vmax - vmin)) * (y1 - y0)
            return x, y

        # Draw the tolerance band, secondary and primary grids, then the zero line.
        _, y_bottom = xy(0.0, tolerance)
        _, y_top = xy(0.0, -tolerance)
        drawing_canvas.create_rectangle(x0, y_top, x1, y_bottom,
                                 fill=COLORS['light_blue'], outline="")

        # Leave at least 22 pixels between ticks to avoid overlaps
        # even at the minimum window size.
        target_goal = max(4, min(12, int((y1 - y0) // 22)))
        interval_raw = (vmax - vmin) / target_goal
        power = 1.0
        while power * 10 <= interval_raw:
            power *= 10
        while power > interval_raw:
            power /= 10
        interval_y = power
        for multiple in (1, 2, 2.5, 5):
            if multiple * power <= interval_raw:
                interval_y = multiple * power
        if (vmax - vmin) / interval_y > target_goal + 1:
            interval_y *= 2
        stored_value = vmin + interval_y / 2
        while stored_value < vmax:
            drawing_canvas.create_line(x0, xy(0.0, stored_value)[1], x1, xy(0.0, stored_value)[1],
                                fill=COLORS['minor_grid'], width=1)
            stored_value += interval_y
        decimals = 0 if interval_y >= 1 else (1 if interval_y >= 0.1 else 2)
        stored_value = interval_y * (int(vmin / interval_y) + 1)
        while stored_value <= vmax + interval_y * 1e-6:
            y = xy(0.0, stored_value)[1]
            displayed = 0.0 if abs(stored_value) < interval_y * 1e-6 else stored_value
            message_text = "0" if displayed == 0.0 else f"{displayed:+.{decimals}f}"
            drawing_canvas.create_line(x0, y, x1, y, fill=COLORS['major_grid'], width=1)
            drawing_canvas.create_text(
                x0 - 8, y, text=tr(message_text), anchor="e",
                fill=COLORS['muted'], font=FONTS['tick'],
            )
            stored_value += interval_y

        interval_x = 60
        for candidate_item in (60, 120, 300, 600, 900, 1800, 3600, 7200):
            if duration_seconds / candidate_item <= max(2, min(9, (x1 - x0) // 85)):
                interval_x = candidate_item
                break
        time_point = interval_x / 2
        while time_point < duration_seconds:
            x = xy(time_point, 0.0)[0]
            drawing_canvas.create_line(x, y0, x, y1, fill=COLORS['minor_grid'], width=1)
            time_point += interval_x
        time_point = 0.0
        while time_point <= duration_seconds:
            x = xy(time_point, 0.0)[0]
            drawing_canvas.create_line(x, y0, x, y1, fill=COLORS['major_grid'], width=1)
            drawing_canvas.create_text(
                x, y1 + 6, text=tr(f"{int(time_point // 60)} min"), anchor="n",
                fill=COLORS['muted'], font=FONTS['tick'],
            )
            time_point += interval_x
        if vmin <= 0.0 <= vmax:
            y_zero = xy(0.0, 0.0)[1]
            drawing_canvas.create_line(x0, y_zero, x1, y_zero,
                                fill=COLORS['zero_line'], width=1.5)

        try:
            discontinuities = json.loads(
                (work_dir / "parametres.json").read_text(encoding="utf-8")).get("ruptures", [])
        except (OSError, ValueError, AttributeError):
            discontinuities = []
        for discontinuity in discontinuities:
            try:
                x = xy(float(discontinuity), 0.0)[0]
            except (TypeError, ValueError):
                continue
            drawing_canvas.create_line(x, y0, x, y1, fill=COLORS['marker'],
                                dash=(3, 3), width=1)

        # Draw all CSV points without smoothing or transforming them.
        if len(points) >= 2:
            coordinates_measurement = [v for p in points for v in xy(p[0], p[1])]
            coordinates_model = [v for p in points for v in xy(p[0], p[2])]
            drawing_canvas.create_line(*coordinates_measurement, fill=COLORS['primary'], width=1.5)
            drawing_canvas.create_line(*coordinates_model, fill=COLORS['error'], width=1.5)

        elif points:
            for stored_value, color in ((points[0][1], COLORS['primary']),
                                    (points[0][2], COLORS['error'])):
                x, y = xy(points[0][0], stored_value)
                drawing_canvas.create_oval(x-2, y-2, x+2, y+2, fill=color, outline="")

        try:
            residuals = read_csv(work_dir / "residus.csv")
        except (OSError, ValueError):
            residuals = []
        letters = ("D", "M", "F")
        for index, text_line in enumerate(residuals[:3]):
            try:
                time_point = float(text_line["temps"])
                x = xy(time_point, 0.0)[0]
            except (KeyError, TypeError, ValueError):
                continue
            title_text = NAMES_CLIPS[index][0] if index < len(NAMES_CLIPS) else letters[index]
            drawing_canvas.create_line(x, y1, x, y1 - 30, fill=COLORS['marker'],
                                dash=(3, 3), width=1)
            drawing_canvas.create_oval(x - 3, y1 - 30, x + 3, y1 - 24,
                                fill=COLORS['marker'], outline=COLORS['panel'])

            def text_shifted(y_text: float, file_contents: str) -> None:
                'Place a marker label on its right, using the left when space is limited.'
                item = drawing_canvas.create_text(
                    x + 8, y_text, text=tr(file_contents), anchor="nw",
                    fill=COLORS['marker'], font=FONTS['tick'],
                )
                box = drawing_canvas.bbox(item)
                if box is not None and box[2] > x1:
                    drawing_canvas.coords(item, x - 8, y_text)
                    drawing_canvas.itemconfigure(item, anchor="ne")

            text_shifted(y1 + 26, title_text)
            text_shifted(y1 + 44, format_value_timer(time_point))

        drawing_canvas.create_line(x0, y0, x0, y1, fill=COLORS["axes"], width=1)
        drawing_canvas.create_line(x0, y1, x1, y1, fill=COLORS["axes"], width=1)
        drawing_canvas.create_text(
            (x0 + x1) / 2, height_px - 2, text=tr("ui.video_time_min"), anchor="s",
            fill=COLORS['muted'], font=FONTS['tick'],
        )
        drawing_canvas.create_text(
            14, (y0 + y1) / 2, text=tr("ui.audio_drift_s"), anchor="center", angle=90,
            fill=COLORS['muted'], font=FONTS['tick'],
        )

        # Show tooltips for actual CSV measurements.
        def hover(ui_event):
            drawing_canvas.delete("survol")
            if not points or not (x0 <= ui_event.x <= x1 and y0 <= ui_event.y <= y1):
                return
            instant = (ui_event.x-x0)/(x1-x0)*duration_seconds
            t, measurement, model = min(points, key=lambda p: abs(p[0]-instant))
            x, y = xy(t, measurement)
            drawing_canvas.create_oval(x-4,y-4,x+4,y+4, outline=COLORS['primary'], width=2, tags="survol")
            message_text = f"{format_value_timer(t)}  |  Mesuré {measurement:+.3f} s  |  Modèle {model:+.3f} s"
            item = drawing_canvas.create_text(min(x1-4,max(x0+4,ui_event.x)), y0+7, anchor="nw", text=tr(message_text), fill=COLORS['text'], font=FONTS["info"], tags="survol")
            box = drawing_canvas.bbox(item)
            if box and box[2] > x1:
                drawing_canvas.move(item, x1-box[2]-4, 0)
                box = drawing_canvas.bbox(item)
            if box:
                background_color = drawing_canvas.create_rectangle(box[0]-3,box[1]-2,box[2]+3,box[3]+2, fill=COLORS['panel'], outline=COLORS['border'], tags="survol")
                drawing_canvas.tag_lower(background_color, item)
        drawing_canvas.bind("<Motion>", hover)
        drawing_canvas.bind("<Leave>", lambda _: drawing_canvas.delete("survol"))

        # Place the compact legend in the top margin.
        drawing_canvas.create_line(x0, 12, x0 + 18, 12, fill=COLORS['primary'], width=1.5)
        drawing_canvas.create_text(x0 + 24, 12, text=tr("ui.measured_offset"), anchor="w",
                            fill=COLORS['text'], font=FONTS["info"])
        x_legend = x0 + 145
        drawing_canvas.create_line(x_legend, 12, x_legend + 18, 12,
                            fill=COLORS['error'], width=1.5)
        drawing_canvas.create_text(x_legend + 24, 12, text=tr("ui.calculated_correction"), anchor="w",
                            fill=COLORS['text'], font=FONTS["info"])


def wait_for_old_interface() -> None:
    'After reconfiguration, let the old instance exit before initializing Tk.'
    if os.name != "nt":
        return
    try:
        pid = int(os.environ.pop("SYNCHRO_PARENT_INTERFACE", "0"))
        if pid <= 0 or pid == os.getpid():
            return
        from ctypes import wintypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if handle:
            try:
                kernel.WaitForSingleObject(handle, 5000)
            finally:
                kernel.CloseHandle(handle)
    except (ValueError, OSError, AttributeError, ctypes.ArgumentError):
        pass


def show_main_window(root: tk.Tk, activate: bool = False) -> None:
    'Restore a minimized window without changing its normal size.'
    try:
        if root.state() in ("iconic", "withdrawn"):
            root.deiconify()
        root.update_idletasks()
        if os.name == "nt" and activate:
            from ctypes import wintypes
            user = ctypes.windll.user32
            user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
            user.GetAncestor.restype = wintypes.HWND
            for item_name in ("IsIconic", "IsWindowVisible", "SetForegroundWindow"):
                callable_fn = getattr(user, item_name)
                callable_fn.argtypes = (wintypes.HWND,)
                callable_fn.restype = wintypes.BOOL
            user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
            user.ShowWindow.restype = wintypes.BOOL
            hwnd = user.GetAncestor(root.winfo_id(), 2) or root.winfo_id()  # GA_ROOT
            if user.IsIconic(hwnd):
                user.ShowWindow(hwnd, 9)  # SW_RESTORE
            elif not user.IsWindowVisible(hwnd):
                user.ShowWindow(hwnd, 5)  # SW_SHOW preserves window geometry.
            root.lift()
            user.SetForegroundWindow(hwnd)  # Windows may deny foreground activation.
        else:
            root.lift()
    except (tk.TclError, OSError, AttributeError, ctypes.ArgumentError):
        pass


def main() -> int:
    'Start the main window, report startup errors and enter the event loop.'
    creation_interface = os.environ.pop("SYNCHRO_CREATION_INTERFACE", "")
    measurements_startup = os.environ.pop("SYNCHRO_MESURES_AMORCAGE", "")
    after_event_configuration = os.environ.pop("SYNCHRO_APRES_CONFIGURATION", "0") == "1"
    handoff = os.environ.pop("SYNCHRO_RELAIS_FENETRE", "")
    if not handoff:
        wait_for_old_interface()
    minimize_console()
    root = tk.Tk()
    _measurement_startup("Racine Tk créée")
    try:
        application = Application(root)
    except Exception as failure:
        try:
            (STARTUP_ERROR).write_text(
                traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        messagebox.showerror(
            "Erreur au démarrage",
            f"L'interface n'a pas pu démarrer :\n{failure}\n\n"
            f"Détail : {STARTUP_ERROR}", parent=root,
        )
        root.destroy()
        return 1
    def record_first_display():
        _measurement_startup("Premier passage dans la boucle graphique")
        try:
            file_lines = list(_STAGES_STARTUP)
            if measurements_startup:
                file_lines.insert(0, measurements_startup)
            try:
                if creation_interface:
                    elapsed = (time.perf_counter() - float(creation_interface)) * 1000
                    file_lines.append(f"Processus graphique jusqu’à la boucle Tk : {elapsed:.1f} ms")
            except ValueError:
                pass
            (STARTUP_DIAGNOSTICS).write_text("\n".join(file_lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    def confirm_display():
        if handoff:
            # The active setup window transfers focus itself.
            # Do not request competing foreground activation here.
            if root.state() in ("iconic", "withdrawn"):
                root.deiconify()
            root.update_idletasks()
            try:
                hwnd = 0
                if os.name == "nt":
                    from ctypes import wintypes
                    user = ctypes.windll.user32
                    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
                    user.GetAncestor.restype = wintypes.HWND
                    hwnd = user.GetAncestor(root.winfo_id(), 2) or root.winfo_id()
                source_file = Path(handoff)
                temporary = source_file.with_suffix(".tmp")
                temporary.write_text(json.dumps({"pid": os.getpid(), "hwnd": hwnd, "etat": root.state()}), encoding="utf-8")
                temporary.replace(source_file)
            except (OSError, tk.TclError, AttributeError, ctypes.ArgumentError):
                pass
        else:
            show_main_window(root, activate=after_event_configuration)
    if handoff:
        root.after(100, confirm_display)
    else:
        root.after_idle(confirm_display)
    if after_event_configuration and not handoff:
        # Windows may apply the initial window state after the first display.
        root.after(250, lambda: show_main_window(root, activate=True))
    root.after(0, record_first_display)
    application.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
