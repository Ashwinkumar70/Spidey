"""Floating desktop Spidey orb and Windows system tray controller."""

import math
import threading
import tkinter as tk
from typing import Callable, Optional
import webbrowser

try:
    from PIL import Image, ImageDraw
    import pystray
except Exception:  # pragma: no cover
    Image = None
    ImageDraw = None
    pystray = None

STATE_COLORS = {
    'SLEEPING': ('#11182A', '#E11D48'),
    'WAKE_DETECTED': ('#1E1B4B', '#FF304F'),
    'LISTENING': ('#3B0764', '#FF304F'),
    'TRANSCRIBING': ('#1E293B', '#A855F7'),
    'THINKING': ('#1E1B4B', '#38BDF8'),
    'SPEAKING': ('#4C0519', '#FF304F'),
    'INTERRUPTED': ('#1E293B', '#94A3B8'),
    'ERROR': ('#450A0A', '#F59E0B'),
}


def _create_tray_image():
    if Image is None or ImageDraw is None:
        return None
    img = Image.new('RGBA', (64, 64), (15, 23, 42, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(17, 24, 42, 255), outline=(225, 29, 72, 255), width=4)
    draw.ellipse((20, 20, 44, 44), fill=(255, 48, 79, 255))
    return img


class FloatingOrbUI:
    """Lightweight draggable floating Spidey orb with system tray minimization."""

    def __init__(
        self,
        on_listen: Callable[[], None],
        on_interrupt: Callable[[], None],
        on_toggle_mute: Callable[[], bool],
        on_quit: Callable[[], None],
        web_url: str = 'http://127.0.0.1:8765',
    ):
        self.on_listen = on_listen
        self.on_interrupt = on_interrupt
        self.on_toggle_mute = on_toggle_mute
        self.on_quit = on_quit
        self.web_url = web_url

        self._state = 'SLEEPING'
        self._phase = 0.0
        self._root: Optional[tk.Tk] = None
        self._canvas: Optional[tk.Canvas] = None
        self._drag_x = 0
        self._drag_y = 0
        self._tray = None

    def set_state(self, state: str) -> None:
        self._state = state if state in STATE_COLORS else 'SLEEPING'

    def _build_menu(self, root: tk.Tk) -> tk.Menu:
        menu = tk.Menu(root, tearoff=0, bg='#11182A', fg='#F8FAFC')
        menu.add_command(label='Listen Now (Hey Spidey)', command=self.on_listen)
        menu.add_command(label='Stop / Interrupt', command=self.on_interrupt)
        menu.add_command(label='Toggle Mute', command=self.on_toggle_mute)
        menu.add_separator()
        menu.add_command(label='Open Web Chat', command=lambda: webbrowser.open(self.web_url))
        menu.add_command(label='Minimize to Tray', command=self.hide_orb)
        menu.add_separator()
        menu.add_command(label='Exit Spidey Voice', command=self.quit)
        return menu

    def show_orb(self) -> None:
        if self._root:
            self._root.after(0, self._root.deiconify)

    def hide_orb(self) -> None:
        if self._root:
            self._root.after(0, self._root.withdraw)

    def quit(self) -> None:
        if self._tray:
            try:
                self._tray.stop()
            except Exception:
                pass
        if self._root:
            try:
                self._root.after(0, self._root.destroy)
            except Exception:
                pass
        self.on_quit()

    def _start_tray(self) -> None:
        if pystray is None:
            return
        img = _create_tray_image()
        if img is None:
            return
        tray_menu = pystray.Menu(
            pystray.MenuItem('Show Floating Orb', lambda: self.show_orb()),
            pystray.MenuItem('Listen Now', lambda: self.on_listen()),
            pystray.MenuItem('Stop Speaking', lambda: self.on_interrupt()),
            pystray.MenuItem('Open Web Chat', lambda: webbrowser.open(self.web_url)),
            pystray.MenuItem('Exit', lambda: self.quit()),
        )
        self._tray = pystray.Icon('SpideyVoice', img, 'SPIDEY Voice Agent', tray_menu)
        threading.Thread(target=self._tray.run, daemon=True).start()

    def run(self) -> None:
        root = tk.Tk()
        self._root = root
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        try:
            root.attributes('-alpha', 0.94)
            root.wm_attributes('-transparentcolor', '#010101')
        except Exception:
            pass

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        root.geometry(f'72x72+{sw - 104}+{sh - 140}')
        root.configure(bg='#010101')

        canvas = tk.Canvas(root, width=72, height=72, bg='#010101', highlightthickness=0)
        canvas.pack(fill='both', expand=True)
        self._canvas = canvas
        menu = self._build_menu(root)

        def on_press(e):
            self._drag_x = e.x
            self._drag_y = e.y

        def on_drag(e):
            nx = root.winfo_x() + (e.x - self._drag_x)
            ny = root.winfo_y() + (e.y - self._drag_y)
            root.geometry(f'+{nx}+{ny}')

        def on_double_or_click(_e):
            if self._state in ('SPEAKING', 'LISTENING', 'THINKING'):
                self.on_interrupt()
            else:
                self.on_listen()

        canvas.bind('<ButtonPress-1>', on_press)
        canvas.bind('<B1-Motion>', on_drag)
        canvas.bind('<Double-Button-1>', on_double_or_click)
        canvas.bind('<Button-3>', lambda e: menu.tk_popup(e.x_root, e.y_root))

        self._start_tray()
        self._animate()
        root.mainloop()

    def _animate(self) -> None:
        if not self._canvas or not self._root:
            return
        self._phase += 0.16
        c = self._canvas
        c.delete('all')
        bg, accent = STATE_COLORS.get(self._state, STATE_COLORS['SLEEPING'])
        pulse = 2.5 * math.sin(self._phase) if self._state != 'SLEEPING' else 1.0 * math.sin(self._phase * 0.5)
        r_outer = 29 + pulse
        c.create_oval(36 - r_outer, 36 - r_outer, 36 + r_outer, 36 + r_outer, fill=bg, outline=accent, width=2.5)
        # Inner spider-emblem core
        c.create_polygon(36, 20, 43, 28, 36, 36, 29, 28, fill=accent, outline='')
        c.create_polygon(36, 35, 44, 42, 36, 52, 28, 42, fill='#0F172A', outline=accent, width=1.4)
        self._root.after(55, self._animate)
