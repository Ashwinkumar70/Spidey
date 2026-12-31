"""Floating desktop Spidey orb and Windows system tray controller."""

import math
import time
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
        audio_sources=None,
    ):
        self.on_listen = on_listen
        self.on_interrupt = on_interrupt
        self.on_toggle_mute = on_toggle_mute
        self.on_quit = on_quit
        self.web_url = web_url

        self._state = 'SLEEPING'
        self.audio_sources = audio_sources
        self._height = 0.0
        self._last_mode = None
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
        root.geometry(f'264x68+{max(0, sw - 296)}+{max(0, sh - 144)}')
        root.configure(bg='#010101')

        canvas = tk.Canvas(root, width=264, height=68, bg='#010101', highlightthickness=0)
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

        self._build_wave()
        self._start_tray()
        self._animate()
        root.mainloop()

    def _build_wave(self):
        c = self._canvas
        for width, color in [(66, '#414b62'), (64, '#101522')]:
            c.create_line(34, 34, 230, 34, width=width, fill=color, capstyle=tk.ROUND)
        # Spider emblem, with mirrored legs.
        c.create_oval(14, 15, 52, 53, fill='#301a2b', outline='#60253d')
        for side in (-1, 1):
            for y, end in [(27, 22), (31, 28), (36, 40), (41, 46)]:
                c.create_line(33 + side*3, 34, 33 + side*9, y, 33 + side*11, end,
                              fill='#ff5476', width=2, joinstyle=tk.ROUND)
        c.create_oval(30, 26, 36, 32, fill='#ff5476', outline='')
        c.create_oval(28, 32, 38, 43, fill='#ff5476', outline='')
        c.create_text(62, 23, text='S P I D E Y', anchor='w', fill='#aab5ce',
                      font=('Segoe UI', -10, 'bold'))
        self._label = c.create_text(62, 42, anchor='w', fill='#ffffff',
                                    font=('Segoe UI', -14, 'bold'))
        self._bars = [c.create_line(x, 33, x, 35, width=3, capstyle=tk.ROUND)
                      for x in range(146, 247, 5)]

    def _meter(self, now):
        state = self._state
        speaking = state in ('SPEAKING', 'WAKE_DETECTED')
        if not self.audio_sources:
            return state, 0.0
        mic, tts = self.audio_sources
        if speaking:
            stamp, rms = tts.level
        elif state in ('SLEEPING', 'LISTENING'):
            if mic.is_muted():
                return 'MUTED', 0.0
            stamp, rms = mic.level
        else:
            return state, 0.0
        if now - stamp > .22:
            return state, 0.0
        # Compress the amplitude range so quiet syllables remain visible.
        floor, span = (.003, .19) if speaking else (.002, .055)
        return state, min(1.0, math.sqrt(max(0.0, rms - floor) / span))

    def _animate(self) -> None:
        if not self._canvas or not self._root:
            return
        c = self._canvas
        now = time.monotonic()
        mode, target = self._meter(now)
        thinking = mode in ('TRANSCRIBING', 'THINKING')
        changed = mode != self._last_mode
        if changed:
            self._last_mode = mode
            self._height = 0.0
            label = {'SLEEPING': 'Ready', 'WAKE_DETECTED': 'Speaking',
                     'TRANSCRIBING': 'Processing'}.get(mode, mode.title())
            c.itemconfigure(self._label, text=label)
            palette = ('#ff517c', '#ff9867') if mode in ('WAKE_DETECTED','SPEAKING') else (
                ('#9383ff', '#e2a4ff') if thinking else ('#598aff', '#48ebfa'))
            if mode in ('MUTED', 'ERROR', 'INTERRUPTED'):
                palette = ('#7886a3', '#abb5cb')
            for i, bar in enumerate(self._bars):
                t = i / (len(self._bars)-1)
                rgb = [round(int(palette[0][j:j+2],16)*(1-t) + int(palette[1][j:j+2],16)*t)
                       for j in (1,3,5)]
                c.itemconfigure(bar, fill='#%02x%02x%02x' % tuple(rgb))
        previous = self._height
        self._height += (target - previous) * (.65 if target > previous else .23)
        if self._height < .01:
            self._height = 0.0
        if changed or thinking or previous or self._height:
            for i, bar in enumerate(self._bars):
                x = 146 + i*5
                envelope = .25 + .75 * math.sin(math.pi*i/(len(self._bars)-1))
                if thinking:
                    amplitude = 6 * (.5 + .5 * math.sin(now*6 - i*.45))**3
                else:
                    wave = .62 + .25*math.sin(now*12 - i*.83) + .13*math.cos(now*19 + i*1.6)
                    amplitude = 22 * self._height * wave
                h = 1 + round(envelope * amplitude)
                c.coords(bar, x, 34-h, x, 34+h)
        self._root.after(32 if thinking or self._height else 75, self._animate)
