'Shared Tkinter styling without external dependencies.'
from i18n import tr
from safe_files import atomic_write_text
import json
import os
import re
import tkinter as tk
from tkinter import ttk

from runtime_paths import STATE_DIR

FILE_PATH = STATE_DIR / "theme.json"
LIGHT = {'background': '#F4F6F9',
 'panel': '#FFFFFF',
 'header': '#FFFFFF',
 'text': '#182230',
 'muted': '#64748B',
 'border': '#DCE2E9',
 'primary': '#2563EB',
 'primary_hover': '#1D4ED8',
 'primary_pressed': '#1E40AF',
 'light_blue': '#E8F0FE',
 'secondary_background': '#EEF2F7',
 'secondary_hover': '#E0E7EF',
 'disabled': '#E5E7EB',
 'disabled_text': '#9CA3AF',
 'success': '#15803D',
 'warning': '#B45309',
 'error': '#DC2626',
 'success_background': '#F0FDF4',
 'error_background': '#FEF2F2',
 'unavailable_background': '#FFFBEB',
 'log_background': '#FAFBFD',
 'log_text': '#334155',
 'major_grid': '#E2E8F0',
 'minor_grid': '#F1F5F9',
 'axes': '#94A3B8',
 'zero_line': '#CBD5E1',
 'marker': '#B45309',
 'navigation': '#182538',
 'navigation_text': '#E2E8F0',
 'navigation_active': '#294567',
 'white': '#FFFFFF'}
DARK = {'background': '#111827',
 'panel': '#1E293B',
 'header': '#182538',
 'text': '#F1F5F9',
 'muted': '#A8B6C8',
 'border': '#405168',
 'primary': '#2563EB',
 'primary_hover': '#1D4ED8',
 'primary_pressed': '#1E40AF',
 'light_blue': '#223D5C',
 'secondary_background': '#29394E',
 'secondary_hover': '#394B63',
 'disabled': '#253245',
 'disabled_text': '#8492A5',
 'success': '#69DB91',
 'warning': '#FBC275',
 'error': '#FCA5A5',
 'success_background': '#183B30',
 'error_background': '#492D38',
 'unavailable_background': '#453821',
 'log_background': '#101827',
 'log_text': '#D6E0ED',
 'major_grid': '#405168',
 'minor_grid': '#2B3B50',
 'axes': '#8492A5',
 'zero_line': '#61758F',
 'marker': '#FBC275',
 'navigation': '#0B1220',
 'navigation_text': '#E2E8F0',
 'navigation_active': '#294567',
 'white': '#FFFFFF'}
FONTS = {'title': ('Segoe UI', 18, 'bold'),
 'subtitle': ('Segoe UI', 10),
 'section': ('Segoe UI', 12, 'bold'),
 'label': ('Segoe UI', 10),
 'button': ('Segoe UI Semibold', 10),
 'info': ('Segoe UI', 9),
 'list': ('Segoe UI', 12),
 'log': ('Consolas', 10),
 'tick': ('Segoe UI', 9),
 'residual': ('Segoe UI', 12, 'bold')}
COLORS = dict(LIGHT)


def preference():
    try:
        stored_value = json.loads(FILE_PATH.read_text(encoding="utf-8")).get("theme")
    except (OSError, ValueError, AttributeError):
        stored_value = None
    return stored_value if stored_value in ("clair", "sombre", "systeme") else "systeme"


def effective_mode(mode):
    if mode != "systeme":
        return mode
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as lookup_key:
                return "clair" if winreg.QueryValueEx(lookup_key, "AppsUseLightTheme")[0] else "sombre"
        except OSError:
            pass
    return "clair"


def apply_palette(mode=None):
    COLORS.update(DARK if effective_mode(mode or preference()) == "sombre" else LIGHT)


def save_preference(mode):
    if mode not in ("clair", "sombre", "systeme"):
        raise ValueError("Thème inconnu")
    FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(FILE_PATH, json.dumps({"theme": mode}))


def styles_shared(root):
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    c = COLORS
    root.configure(background=c['background'])
    root.option_add("*TCombobox*Listbox.font", FONTS['list'])
    root.option_add("*TCombobox*Listbox.background", c['panel'])
    root.option_add("*TCombobox*Listbox.foreground", c['text'])
    style.configure(".", background=c['background'], foreground=c['text'], font=FONTS["label"])
    for item_name in ("TFrame", "TLabelframe", "TLabelframe.Label", "TRadiobutton", "TCheckbutton"):
        style.configure(item_name, background=c['background'], foreground=c['text'])
    for item_name in ("TEntry", "TCombobox", "Treeview"):
        style.configure(item_name, fieldbackground=c['panel'], background=c['panel'], foreground=c['text'], bordercolor=c['border'])
    style.map("TCombobox", fieldbackground=[("readonly", c['panel'])], foreground=[("readonly", c['text'])])
    style.configure("Section.TLabelframe", background=c['panel'], bordercolor=c['border'], relief="solid", borderwidth=1)
    style.configure("Section.TLabelframe.Label", background=c['panel'], foreground=c['text'], font=FONTS["section"])
    for item_name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(item_name, background=c['secondary_background'], troughcolor=c['background'], arrowcolor=c['muted'], bordercolor=c['border'], lightcolor=c['secondary_background'], darkcolor=c['secondary_background'])
    style.configure("Treeview", rowheight=28)
    style.configure("Treeview.Heading", background=c['secondary_background'], foreground=c['text'], font=FONTS['button'])
    style.map("Treeview", background=[("selected", c['navigation_active'])], foreground=[("selected", "#FFFFFF")])
    style.configure("TButton", padding=(10, 5), background=c['secondary_background'], foreground=c['text'], bordercolor=c['border'])
    style.map("TButton", background=[("disabled", c['disabled']), ("active", c['secondary_hover'])], foreground=[("disabled", c['disabled_text'])])
    style.configure("Horizontal.TProgressbar", background=c['primary'], troughcolor=c['secondary_background'], bordercolor=c['border'])
    return style


def recolor_widgets(widget, previous):
    'Recolor classic Tk widgets; ttk widgets follow their styles.'
    match_info = {v.lower(): COLORS[k] for k, v in previous.items() if k != 'white'}
    for option in ("background", "foreground", "highlightbackground", "highlightcolor", "activebackground", "activeforeground", "troughcolor", "insertbackground"):
        try:
            stored_value = str(widget.cget(option)).lower()
            if stored_value in match_info:
                widget.configure(**{option: match_info[stored_value]})
        except tk.TclError:
            pass
    if isinstance(widget, tk.Canvas):
        for item in widget.find_all():
            for option in ("fill", "outline"):
                try:
                    color = str(widget.itemcget(item, option)).lower()
                    if color in match_info:
                        widget.itemconfigure(item, **{option: match_info[color]})
                except tk.TclError:
                    pass
    for child in widget.winfo_children():
        recolor_widgets(child, previous)


def _monitor_work_area(host):
    'Return the Windows monitor work area or fall back to the Tk screen.'
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
            user = ctypes.windll.user32
            user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user.MonitorFromWindow.restype = wintypes.HANDLE
            user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
            user.GetMonitorInfoW.restype = wintypes.BOOL
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(info)
            if user.GetMonitorInfoW(user.MonitorFromWindow(host.winfo_id(), 2), ctypes.byref(info)):
                r = info.rcWork
                return r.left, r.top, r.right, r.bottom
        except (OSError, AttributeError, ValueError, tk.TclError):
            pass
    return 0, 0, host.winfo_screenwidth(), max(240, host.winfo_screenheight()-40)


def _position_visible(x, y, width_px, height_px, area):
    g, h, d, b = area
    return max(g, min(x, max(g,d-width_px-16))), max(h, min(y, max(h,b-height_px-36)))


def _geometry(width_px, height_px, x, y):
    # Explicit plus signs give absolute coordinates, including left of the primary display.
    return f"{width_px}x{height_px}+{x}+{y}"


def center_dialogue(dialog_window, parent):
    host = parent.winfo_toplevel()
    host.update_idletasks()
    dialog_window.update_idletasks()
    area = _monitor_work_area(host)
    g,h,d,b = area
    width_px = min(dialog_window.winfo_reqwidth(), max(200,d-g-24))
    height_px = min(dialog_window.winfo_reqheight(), max(150,b-h-60))
    if host.winfo_viewable():
        hx,hy = _coordinates_wm(host)
        x = hx + (host.winfo_width()-width_px)//2
        y = hy + (host.winfo_height()-height_px)//2
    else:
        x = g+(d-g-width_px)//2
        y = h+(b-h-height_px)//2
    x,y = _position_visible(x,y,width_px,height_px,area)
    dialog_window.geometry(_geometry(width_px,height_px,x,y))


def restore_window(root, file_path):
    'Restore the normal geometry and maximized state, never minimized.'
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
        l,h,x,y = (int(data[k]) for k in ("largeur","hauteur","x","y"))
    except (OSError, ValueError, TypeError, KeyError):
        return
    g,t,d,b = _monitor_work_area(root)
    minl,minh = root.minsize()
    l = min(max(minl,l), max(minl,d-g-24))
    h = min(max(minh,h), max(minh,b-t-60))
    # When the display arrangement changes, move the window into the visible area.
    x,y = _position_visible(x,y,l,h,(g,t,d,b))
    root.geometry(_geometry(l,h,x,y))
    root.update_idletasks()
    if data.get("maximise") is True:
        try:
            root.state("zoomed")
        except tk.TclError:
            try: root.attributes("-zoomed", True)
            except tk.TclError: pass


def _coordinates_wm(root):
    # Under X11, wm geometry gives the frame position and winfo_x/y the client position.
    m = re.fullmatch(r"\d+x\d+([+-]\d+)([+-]\d+)", root.geometry())
    if m and m[1].startswith("+") and m[2].startswith("+"):
        return int(m[1]), int(m[2])
    return root.winfo_x(), root.winfo_y()


def remember_window(root, file_path):
    'Save window geometry atomically without persisting the minimized state.'
    try:
        state = root.state()
        if state in ("iconic", "withdrawn"):
            return
        maximise = state == "zoomed"
        if not maximise and os.name != "nt":
            try: maximise = bool(root.attributes("-zoomed"))
            except tk.TclError: pass
        normal = getattr(root, '_normal_geometry', None)
        if maximise and normal:
            l,h,x,y = normal
        else:
            l,h = root.winfo_width(),root.winfo_height()
            x,y = _coordinates_wm(root)
        if l < 100 or h < 100:
            return
        file_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(file_path, json.dumps(dict(width_px=l, height_px=h, x=x, y=y, maximise=maximise)))
    except (OSError, tk.TclError):
        pass


def track_geometry(root):
    def record(e):
        if e.widget is not root or root.state() != "normal":
            return
        if os.name != "nt":
            try:
                if root.attributes("-zoomed"): return
            except tk.TclError: pass
        if e.width > 100 and e.height > 100:
            root._normal_geometry = (e.width,e.height,*_coordinates_wm(root))
    root.bind("<Configure>", record, add="+")


class CenteredDialogs:
    'Display themed dialogs compatible with the standard messagebox API.'
    def _show(self, title_text, message, parent=None, question=False, kind="info"):
        from tkinter import messagebox as native
        title_text, message = tr(str(title_text)), tr(str(message))
        if parent is None:
            parent = tk._default_root
        if parent is None:
            method = native.askyesno if question else getattr(native, "show"+kind)
            return method(title_text,message)
        host = parent.winfo_toplevel()
        if not host.winfo_viewable():
            method = native.askyesno if question else getattr(native, "show"+kind)
            return method(title_text,message,parent=host)
        focus = host.focus_get()
        grab = host.grab_current()
        dialog_window = tk.Toplevel(host)
        dialog_window.withdraw()
        dialog_window.title(title_text)
        dialog_window.transient(host)
        dialog_window.configure(bg=COLORS['background'])
        area = ttk.Frame(dialog_window, padding=18)
        area.pack(fill="both", expand=True)
        g,t,d,b = _monitor_work_area(host)
        width_px = max(220,min(500,d-g-90))
        color = COLORS['error' if kind=="error" else 'warning' if kind=="warning" else 'text']
        tk.Label(area,text=title_text, bg=COLORS['background'],fg=color,font=FONTS["section"],wraplength=width_px,justify="left").pack(anchor="w", pady=(0,12))
        message_text = str(message)
        if len(message_text)>700 or message_text.count("\n")>12:
            from tkinter import scrolledtext
            file_contents = scrolledtext.ScrolledText(area, width=55, height=max(4,min(14,(b-t-190)//24)), wrap="word", bg=COLORS['panel'],fg=COLORS['text'],font=FONTS["label"])
            file_contents.insert("1.0",message_text); file_contents.configure(state="disabled")
            file_contents.pack(fill="both",expand=True)
        else:
            ttk.Label(area,text=message_text,wraplength=width_px,justify="left").pack(anchor="w",fill="x",pady=(0,8))
        outcome = {"valeur":False if question else "ok"}
        def finish(stored_value):
            outcome["valeur"]=stored_value
            dialog_window.destroy()
        buttons=ttk.Frame(area);buttons.pack(anchor="e",pady=(12,0))
        if question:
            ttk.Button(buttons,text=tr("ui.yes"),command=lambda:finish(True)).pack(side="left",padx=4)
            fallback=ttk.Button(buttons,text=tr("ui.no"),command=lambda:finish(False));fallback.pack(side="left",padx=4)
        else:
            fallback=ttk.Button(buttons,text=tr("ui.ok"),command=lambda:finish("ok"));fallback.pack(side="left")
        dialog_window.protocol("WM_DELETE_WINDOW",lambda:finish(False if question else "ok"))
        dialog_window.bind("<Escape>",lambda _:finish(False if question else "ok"))
        center_dialogue(dialog_window,host)
        dialog_window.deiconify()
        dialog_window.wait_visibility()
        dialog_window.grab_set()
        fallback.focus_set()
        try:
            host.wait_window(dialog_window)
        finally:
            try:
                if grab is not None and grab.winfo_exists(): grab.grab_set()
                if focus is not None and focus.winfo_exists(): focus.focus_set()
            except tk.TclError: pass
        return outcome["valeur"]
    def showinfo(self,title,message,parent=None): return self._show(title,message,parent)
    def showwarning(self,title,message,parent=None): return self._show(title,message,parent,kind="warning")
    def showerror(self,title,message,parent=None): return self._show(title,message,parent,kind="error")
    def askyesno(self,title,message,parent=None): return self._show(title,message,parent,question=True)


dialogs = CenteredDialogs()
