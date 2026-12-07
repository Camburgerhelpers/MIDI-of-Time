#!/usr/bin/env python3
"""MIDI of Time - pick a MIDI, press PLAY, and Link plays it on his own Ocarina in the Ocarina of Time remake.

Talks to Longshot's local control bridge. Portable: settings, logs and
your Songs folder live next to the program; nothing is installed. Your MIDI files are only read.
"""
import argparse, bisect, json, os, queue, secrets, shutil, socket, subprocess, sys, tempfile, threading, time, traceback, types
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, font, messagebox

try:
    from . import engine as P, smart as S, remote as R, backends as B, padwatch as PW, handoff
    from . import __version__
except ImportError:                       # run as a plain script
    import engine as P, smart as S, remote as R, backends as B, padwatch as PW, handoff
    from __init__ import __version__

APP_NAME = 'MIDI of Time'
FROZEN = getattr(sys, 'frozen', False)
BASE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[2]
ASSETS = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / 'assets' if FROZEN else Path(__file__).resolve().parent / 'assets'


def _writable(d):
    try:
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=d):
            pass
        return True
    except OSError:
        return False


# Portable layout next to the program; falls back to %LOCALAPPDATA% if that folder is read-only (e.g. Program Files).
MIDI_DIR = BASE / 'Songs'
APP_DIR = BASE / 'data'
STATE_FILE = APP_DIR / 'settings.json'
LOG_FILE = APP_DIR / 'midi-of-time.log'
FPS = 60.0                      # updated from Longshot's game frame rate if available
CHUNK_MIN_FRAMES = 240          # send in pieces of at least ~8 s, always cut at a rest
NOWIN = 0x08000000 if os.name == 'nt' else 0   # CREATE_NO_WINDOW
BACKEND = B.LongshotBridge()


def initialize_storage():
    global MIDI_DIR, APP_DIR, STATE_FILE, LOG_FILE
    root = BASE if _writable(BASE / 'data') else Path(os.environ.get('LOCALAPPDATA', Path.home())) / APP_NAME
    MIDI_DIR, APP_DIR = root / 'Songs', root / 'data'
    STATE_FILE, LOG_FILE = APP_DIR / 'settings.json', APP_DIR / 'midi-of-time.log'
    APP_DIR.mkdir(parents=True, exist_ok=True); MIDI_DIR.mkdir(parents=True, exist_ok=True)


def log(msg):
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


def first_run_files():
    """Songs folder with a readme and an original demo song (generated, no copyrighted music)."""
    readme = MIDI_DIR / 'Put your MIDI files here.txt'
    if not readme.exists():
        try:
            readme.write_text('Copy .mid files into this folder and they appear under "My songs".\n'
                              'You can also play any MIDI with "Open a MIDI file..." or search a MIDI folder.\n', encoding='utf-8')
        except OSError:
            pass
    demo = MIDI_DIR / 'MIDI of Time - Demo.mid'
    if not demo.exists():
        try:
            demo.write_bytes(P.make_demo())
        except OSError:
            pass


def find_everything():
    """Everything's command-line tool (es.exe), if installed - makes library search instant. Optional."""
    for c in (shutil.which('es'), shutil.which('es.exe')):
        if c:
            return c
    for d in (os.environ.get('ProgramFiles', r'C:\Program Files'), os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')):
        p = Path(d) / 'Everything' / 'es.exe'
        if p.is_file():
            return str(p)
    return None


# ------------------------------------------------------------------ state
SONG_COLUMNS = (
    ('name', 'File name', 255, 144, 'w'),
    ('folder', 'Folder', 150, 95, 'w'),
    ('size', 'Size', 86, 68, 'e'),
)
SONG_PANE_MIN = 355

DEFAULT_STATE = {'favorites': [], 'recent': [], 'library': '', 'remote': False,
                 'remote_port': 8765, 'sort': 'name', 'auto_next': False}


def load_state():
    try:
        s = json.loads(STATE_FILE.read_text(encoding='utf-8'))
        return {**DEFAULT_STATE, **s}
    except (OSError, ValueError):
        return dict(DEFAULT_STATE)


def save_state(s):
    try:
        STATE_FILE.write_text(json.dumps(s, indent=1), encoding='utf-8')
    except OSError as e:
        log(f'state save failed: {e}')


# ------------------------------------------------------------------ engine glue (no engine changes)
def analyze(path):
    data = Path(path).read_bytes()
    try:
        div, tempos, tracks = P.parse_midi(data, Path(path).name)
    except SystemExit as e:
        raise ValueError(str(e))
    rows = P.describe(tracks)
    if not rows:
        raise ValueError('This MIDI file has no notes.')
    side, defaults = Path(path).with_name(Path(path).stem + '.ocarina.json'), {}
    if side.is_file():
        try:
            defaults = json.loads(side.read_text())
        except ValueError:
            pass
    tagged = next((k for k, tr in enumerate(tracks) if tr['name'].strip().lower() == '[link]' and tr['notes']), None)
    try:
        auto = defaults.get('track')
        if not any(row[0] == auto for row in rows):
            auto = tagged if tagged is not None else P.auto_track(rows)
    except SystemExit:
        raise ValueError('This MIDI only has drums - nothing for Link to play.')
    return {'path': Path(path), 'div': div, 'tempos': tempos, 'tracks': tracks, 'rows': rows,
            'auto': auto, 'defaults': defaults, 'tagged': tagged}


@dataclass(frozen=True)
class MidiTimeline:
    """Map playback frames back to timestamps in the original MIDI."""
    start: float
    first_note: float
    duration: float
    seconds_per_frame: float

    def position(self, frame):
        return min(self.duration, self.first_note + frame * self.seconds_per_frame)


def arrange(song, o):
    """Prepare playback steps and their position on the full melody timeline."""
    tracks, t2s = song['tracks'], P.tick_to_sec(song['div'], song['tempos'])
    tn = o['track']
    tr = tracks[tn]
    a = types.SimpleNamespace(tune=o['tune'], legato=o['legato'], vibrato=o['vibrato'], vib_rate=5.0,
                              bend_range=2.0, speed=o['speed'])
    smart = o.get('mode') == 'smart'
    src = tracks if smart else [tr]
    bend = P.Curve([(t2s(t), ch, v) for x in src for t, ch, v in x['bends']], 0)
    mod = P.Curve([(t2s(t), ch, v) for x in src for t, ch, v in x['mods']], 0)
    segs = [(0.0, tn)]
    if smart:
        line, segs = S.follow_melody(tracks, t2s, P.skyline, tn)
        sky = P.skyline(line) if line else P.skyline(tr['notes'])
    else:
        sky = P.skyline(tr['notes'])
    fill = o.get('fill')
    if fill is not None and fill != tn and 0 <= fill < len(tracks):
        # add the second part's notes only where the main part is silent
        starts, ends, run = [n[0] for n in sky], [], 0
        for n in sky:
            run = max(run, n[2]); ends.append(run)
        extra = []
        for s, cut, e, p, ch in P.skyline(tracks[fill]['notes']):
            i = bisect.bisect_right(starts, s) - 1
            if i < 0 or ends[i] <= s:
                extra.append((s, e, p, ch))
        if extra:
            sky = P.skyline(sorted([(s, e, p, ch) for s, cut, e, p, ch in sky] + extra))
    mel = [(t2s(s), t2s(cut), t2s(e), p, ch) for s, cut, e, p, ch in sky]
    duration = max((note[1] for note in mel), default=0.0)
    start = max(0.0, o['start'])
    mel = [n for n in mel if n[0] >= start]
    if not mel:
        raise ValueError('No notes after that start point.')
    first = mel[0][0]
    if o['transpose'] is None:
        pitches, folded = S.phrase_fit(mel, 72, 88)          # whole phrases move by octaves
    else:
        shift, folded, pitches = P.fit_range([n[3] for n in mel], 72, 88, o['transpose'])
    notes = []
    for k, ((s, cut, e, _, ch), q) in enumerate(zip(mel, pitches)):
        nxt = mel[k + 1][0] if k + 1 < len(mel) else None
        notes.append((round((s - first) / a.speed * FPS), round((cut - first) / a.speed * FPS),
                      nxt is not None and e >= nxt - 0.02, q, ch))
    steps, st, total = P.build_steps(notes, FPS, a, bend, mod, lambda f: first + f / FPS * a.speed)
    n, warn = len(notes), []
    poly = 0 if smart else 1 - len(sky) / max(1, len(tr['notes']))
    if poly > 0.3:
        warn.append('This part has chords - Link plays the top note of each.')
    if folded / n > 0.15:
        warn.append(f'{folded / n:.0%} of the notes are outside Link\'s range and move by an octave, so some runs may jump.')
    if st['dropped']:
        warn.append(f'{st["dropped"]} notes are too fast for the game and are skipped.')
    if total / FPS > 480:
        warn.append(f'Long song ({total / FPS / 60:.0f} min).')
    seg_frames = [(max(0, round((t - first) / a.speed * FPS)), k) for t, k in segs]
    timeline = MidiTimeline(start, first, duration, a.speed / FPS)
    return steps, total, warn, seg_frames, timeline


def resume_chunks(steps, frame):
    """Chunks for resuming at `frame`: restart from the beginning of the note (or rest) playing at that moment."""
    t = 0
    for k, st in enumerate(steps):
        if t + st['frames'] > frame:
            return [(start + t, part) for start, part in split_chunks(steps[k:])]
        t += st['frames']
    return split_chunks(steps)


def split_chunks(steps):
    """Split at rests where possible and respect Longshot’s step limit."""
    out, cur, frames, start = [], [], 0, 0
    for s in steps:
        cur.append(s); frames += s['frames']
        if (not s['buttons'] and frames >= CHUNK_MIN_FRAMES) or len(cur) >= BACKEND.max_steps:
            out.append((start, cur)); start += frames; cur, frames = [], 0
    if cur:
        out.append((start, cur))
    return out


def release_all():
    BACKEND.release()


def friendly(err):
    e = str(err)
    if 'not connected' in e or 'player 1' in e.lower():
        return 'The game didn\'t accept the input. Make sure your controller is connected as Player 1.'
    if (isinstance(err, (ConnectionError, TimeoutError)) or 'refused' in e.lower() or 'no reply' in e.lower()
            or 'forcibly closed' in e.lower() or 'expecting value' in e.lower()):
        return 'Lost the connection to Longshot. Check that the game is running.'
    if 'steps must be' in e or 'unknown' in e.lower():
        return 'Longshot answered but did not accept the input. Check the Longshot version and the playback log.'
    return 'Something went wrong while playing. Details are in the log (Advanced).'


# ------------------------------------------------------------------ playback thread
class Playback(threading.Thread):
    def __init__(self, chunks, first_chunk, ui):
        super().__init__(daemon=True)
        self.chunks, self.i, self.ui = chunks, first_chunk, ui
        self.halt, self.call, self.chunk_t0, self.error = False, None, None, None
        self.watch = None
        self.trace = []   # (chunk index, planned start frame, frames, first_present, elapsed_s, wall_send)

    def position(self):
        if self.chunk_t0 is None or self.i >= len(self.chunks):
            return None
        start, part = self.chunks[self.i]
        span = sum(s['frames'] for s in part)
        return start + min(span, (time.time() - self.chunk_t0) * FPS)

    def run(self):
        try:
            if self.ui.state.get('pad_stop', True):
                self.watch = PW.Watch(self._pad_trip)
                log('controller kill switch: ' + ('on' if self.watch.ok else 'no XInput controller found, off'))
            while self.i < len(self.chunks) and not self.halt:
                start, part = self.chunks[self.i]
                span = sum(s['frames'] for s in part)
                self.call = BACKEND.start_sequence(part)
                self.chunk_t0 = self.call.started
                res = self.call.wait(span / FPS * 3 + 30)
                self.call = None
                if self.halt or res is None:
                    break
                self.trace.append((self.i, start, span, res.get('first_present'), res.get('elapsed_s'), self.chunk_t0))
                self.i += 1
        except Exception as e:  # noqa: BLE001 - reported to the user in plain words
            if not self.halt:
                self.error = e; log('playback error: ' + ''.join(traceback.format_exception(e)))
        finally:
            if self.watch:
                self.watch.stop()
            release_all()
            self.ui.after(0, self.ui.on_playback_end, self)

    def _pad_trip(self, what):
        log(f'controller kill switch: stopped because {what} was used')
        self.stop()

    def stop(self):
        self.halt = True
        c = self.call
        if c:
            c.cancel()


# ------------------------------------------------------------------ UI
BG, PANEL, INK, GOLD, DIM, GREEN, RED, AMBER = '#17140f', '#231e16', '#efe3c2', '#d4a72c', '#9c8f73', '#5fa35a', '#c4553f', '#e0a43a'


class App(tk.Tk):
    def __init__(self, incoming=None, initial_file=None):
        initialize_storage()
        P.set_instrument(BACKEND.instrument)
        super().__init__()
        self.title(f'{APP_NAME} {__version__}'); self.configure(bg=BG); self.geometry('1000x660'); self.minsize(900, 620)
        try:
            self.iconbitmap(default=str(ASSETS / 'ocarina-midi.ico'))
        except tk.TclError:
            pass
        self.state = load_state()
        layout = self.state.get('song_layout')
        layout = layout if isinstance(layout, dict) else {}
        window = layout.get('window')
        if isinstance(window, list) and len(window) == 2 and all(type(n) is int for n in window):
            width = max(900, min(window[0], self.winfo_screenwidth() - 16))
            height = max(620, min(window[1], self.winfo_screenheight() - 80))
            self.geometry(f'{width}x{height}')
        self.saved_song_divider = layout.get('divider')
        self.song_widths = layout.get('columns')
        self.song_widths = self.song_widths if isinstance(self.song_widths, dict) else {}
        self.auto_filename_width = layout.get('auto_filename') is not False
        self.column_drag = None
        self.song, self.opts, self.play, self.paused_at, self.prepared = None, None, None, None, None
        self.segs, self.items, self.want_play = [], [], None
        sort = self.state.get('sort')
        self.song_sort = None
        if sort in ('name', 'folder', 'size') and ('sort_descending' in self.state or sort == 'size'):
            self.song_sort = sort, self.state.get('sort_descending', sort == 'size')
        self.connected, self.view, self.sticky_until, self.compat, self.compat_said = False, 'all', 0, None, None
        self.library_hits = []
        self.incoming = incoming if incoming is not None else queue.Queue()
        self.handoff_pending, self.autoplay_job = None, None
        self.remote_q, self.total, self.pending = queue.Queue(), 0, None
        self.timeline, self.midi_position = None, 0.0
        self.seek_frame = None
        if not self.state.get('remote_pin'):
            self.state['remote_pin'] = f'{secrets.randbelow(1000000):06d}'; save_state(self.state)
        if initial_file is None:
            first_run_files()
        else:
            self.view = 'lib'  # Opening one file never lists or searches the library.
        self._style(); self._build(); self.refresh_list(); self.start_remote()
        if initial_file is not None:
            self.after_idle(self.receive_file, initial_file)
        self.after(100, self.drain_handoffs)
        self.pad = PW.Shortcuts(lambda k: self.after(0, self.pad_key, k))
        self.after(300, self.poll_status); self.after(100, self.tick); self.after(100, self.drain_remote)
        self.protocol('WM_DELETE_WINDOW', self.on_close)

    # ---------- look
    def _style(self):
        st = ttk.Style(self); st.theme_use('clam')
        st.configure('TProgressbar', troughcolor=PANEL, background=GOLD, bordercolor=PANEL, lightcolor=GOLD, darkcolor=GOLD)
        st.configure('TCombobox', fieldbackground=PANEL, background=PANEL, foreground=INK, arrowcolor=GOLD)
        st.map('TCombobox', fieldbackground=[('readonly', PANEL)], foreground=[('readonly', INK)],
               selectbackground=[('readonly', 'focus', GOLD), ('readonly', PANEL)],
               selectforeground=[('readonly', 'focus', BG), ('readonly', INK)])
        st.configure('Song.Treeview', background=PANEL, fieldbackground=PANEL, foreground=INK,
                     rowheight=27, font=('Segoe UI', 11), borderwidth=0)
        st.map('Song.Treeview', background=[('selected', GOLD)], foreground=[('selected', BG)])
        st.configure('Song.Treeview.Heading', background=BG, foreground=INK, font=('Segoe UI', 10, 'bold'))
        st.map('Song.Treeview.Heading', background=[('active', PANEL), ('pressed', PANEL)])
        self.option_add('*TCombobox*Listbox.background', PANEL); self.option_add('*TCombobox*Listbox.foreground', INK)

    def btn(self, parent, text, cmd, big=False, color=None):
        b = tk.Button(parent, text=text, command=cmd, bg=color or PANEL, fg=BG if color else INK, activebackground=GOLD,
                      activeforeground=BG, relief='flat', bd=0, cursor='hand2',
                      font=('Segoe UI', 22 if big else 11, 'bold' if big else 'normal'), padx=18, pady=10 if big else 5)
        return b

    def _build(self):
        top = tk.Frame(self, bg=BG); top.pack(fill='x', padx=18, pady=(14, 6))
        tk.Label(top, text=APP_NAME, bg=BG, fg=GOLD, font=('Georgia', 24, 'bold')).pack(side='left')
        self.status_dot = tk.Label(top, text='●', bg=BG, fg=DIM, font=('Segoe UI', 16)); self.status_dot.pack(side='right')
        self.status_lbl = tk.Label(top, text='Checking for Longshot…', bg=BG, fg=INK, font=('Segoe UI', 12))
        self.status_lbl.pack(side='right', padx=6)

        self.panes = tk.PanedWindow(self, orient='horizontal', bg=DIM, borderwidth=0,
                                    sashwidth=8, sashrelief='flat', sashcursor='sb_h_double_arrow')
        self.panes.pack(fill='both', expand=True, padx=18, pady=6)
        left = tk.Frame(self.panes, bg=BG)
        right = tk.Frame(self.panes, bg=PANEL)
        self.panes.add(left, width=550, minsize=SONG_PANE_MIN, stretch='always')
        self.panes.add(right, width=390, minsize=SONG_PANE_MIN, stretch='never')
        if type(self.saved_song_divider) is int:
            self.panes.bind('<Configure>', lambda _: self.after_idle(self.restore_song_divider))
        right.bind('<Configure>', self.on_resize_right)

        # library side
        srow = tk.Frame(left, bg=BG); srow.pack(fill='x')
        self.search = tk.StringVar(); self.search.trace_add('write', lambda *_: self.refresh_list())
        e = tk.Entry(srow, textvariable=self.search, bg=PANEL, fg=INK, insertbackground=INK, relief='flat',
                     font=('Segoe UI', 13)); e.pack(side='left', fill='x', expand=True, ipady=6)
        e.bind('<Return>', lambda _: self.search_library())
        self.btn(srow, 'Search MIDI folder', self.search_library).pack(side='left', padx=(8, 0))
        tabs = tk.Frame(left, bg=BG); tabs.pack(fill='x', pady=(8, 4))
        self.tab_btns = {}
        for key, label in (('all', 'My songs'), ('fav', '★ Favorites'), ('recent', 'Recent'), ('lib', 'Library results')):
            b = tk.Button(tabs, text=label, command=lambda k=key: self.set_view(k), relief='flat', bd=0, cursor='hand2',
                          font=('Segoe UI', 10), padx=10, pady=3)
            b.pack(side='left', padx=(0, 6)); self.tab_btns[key] = b
        lf = tk.Frame(left, bg=PANEL); lf.pack(fill='both', expand=True)
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.song_table = ttk.Treeview(lf, columns=('name', 'folder', 'size'), show='headings',
                                      selectmode='browse', style='Song.Treeview')
        self.song_table.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(lf, command=self.song_table.yview)
        horizontal = ttk.Scrollbar(lf, orient='horizontal', command=self.song_table.xview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self.song_table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        for key, _, default, minimum, anchor in SONG_COLUMNS:
            saved = self.song_widths.get(key)
            width = max(minimum, min(saved, 10000)) if type(saved) is int else default
            self.song_table.column(key, width=width, minwidth=minimum, stretch=False, anchor=anchor)
            self.song_table.heading(key, anchor=anchor, command=lambda column=key: self.sort_songs(column))
        self.song_table.bind('<Configure>', self.allocate_song_width)
        self.song_table.bind('<ButtonPress-1>', self.begin_column_drag)
        self.song_table.bind('<B1-Motion>', self.drag_column)
        self.song_table.bind('<ButtonRelease-1>', self.end_column_drag)
        self.song_table.bind('<<TreeviewSelect>>', lambda _: self.on_select())
        self.song_table.bind('<Double-Button-1>', self.double_click_song_table)
        brow = tk.Frame(left, bg=BG); brow.pack(fill='x', pady=(6, 0))
        self.fav_btn = self.btn(brow, '☆ Favorite', self.toggle_fav); self.fav_btn.pack(side='left')
        self.btn(brow, 'Open a MIDI file…', self.open_file).pack(side='left', padx=8)
        self.add_btn = self.btn(brow, 'Add to My songs', self.add_to_songs)

        # now-playing side
        self.title_lbl = tk.Label(right, text='Pick a song', bg=PANEL, fg=INK, font=('Georgia', 17, 'bold'),
                                  wraplength=380, justify='left'); self.title_lbl.pack(anchor='w', padx=18, pady=(18, 4))
        self.info_lbl = tk.Label(right, text='', bg=PANEL, fg=DIM, font=('Segoe UI', 10), wraplength=380, justify='left')
        self.info_lbl.pack(anchor='w', padx=18)
        self.warn_lbl = tk.Label(right, text='', bg=PANEL, fg=AMBER, font=('Segoe UI', 10), wraplength=380, justify='left')
        self.warn_lbl.pack(anchor='w', padx=18, pady=(6, 0))
        mrow = tk.Frame(right, bg=PANEL); mrow.pack(fill='x', padx=18, pady=(14, 0))
        self.mode_var = tk.StringVar(value='smart')
        for val, label in (('smart', 'Smart: follows the tune'), ('part', 'One part')):
            tk.Radiobutton(mrow, text=label, value=val, variable=self.mode_var, command=self.on_mode, bg=PANEL, fg=INK,
                           selectcolor=BG, activebackground=PANEL, activeforeground=GOLD, font=('Segoe UI', 10)
                           ).pack(side='left', padx=(0, 10))
        self.play_btn = self.btn(right, '▶  PLAY', self.on_play, big=True, color=GOLD)
        self.play_btn.pack(fill='x', padx=18, pady=(10, 8))
        row = tk.Frame(right, bg=PANEL); row.pack(fill='x', padx=18)
        self.pause_btn = self.btn(row, '❚❚  Pause', self.on_pause); self.pause_btn.pack(side='left', expand=True, fill='x')
        self.stop_btn = self.btn(row, '■  Stop', self.on_stop); self.stop_btn.pack(side='left', expand=True, fill='x', padx=(8, 0))
        self.progress = ttk.Progressbar(right, maximum=1000, cursor='hand2')
        self.progress.pack(fill='x', padx=18, pady=(14, 2))
        self.progress.bind('<Button-1>', self.on_seek)
        trow = tk.Frame(right, bg=PANEL); trow.pack(fill='x', padx=18)
        self.follow_lbl = tk.Label(trow, text='', bg=PANEL, fg=GOLD, font=('Segoe UI', 10)); self.follow_lbl.pack(side='left')
        self.time_lbl = tk.Label(trow, text='0:00 / 0:00', bg=PANEL, fg=DIM, font=('Segoe UI', 10))
        self.time_lbl.pack(side='right')
        self.auto_next = tk.BooleanVar(value=self.state.get('auto_next', False))
        tk.Checkbutton(right, text='Auto-play the next song', variable=self.auto_next,
                       command=lambda: (self.state.update(auto_next=self.auto_next.get()), save_state(self.state)),
                       bg=PANEL, fg=INK, selectcolor=BG, activebackground=PANEL, activeforeground=GOLD,
                       font=('Segoe UI', 10)).pack(anchor='w', padx=18, pady=(8, 0))
        self.msg_lbl = tk.Label(right, text='Before you press Play: take the Ocarina out.\nWhile a song plays: D-pad up = pause/resume, down = stop.',
                                bg=PANEL, fg=INK, font=('Segoe UI', 10), justify='left', wraplength=380)
        self.msg_lbl.pack(anchor='w', padx=18, pady=(14, 0))
        brow2 = tk.Frame(right, bg=PANEL); brow2.pack(side='bottom', fill='x', padx=18, pady=(4, 14))
        self.btn(brow2, 'Advanced…', self.open_advanced).pack(side='right')
        self.remote_lbl = tk.Label(right, text='', bg=PANEL, fg=DIM, font=('Segoe UI', 9), justify='left', anchor='w')
        self.remote_lbl.pack(side='bottom', fill='x', padx=18)
        self.update_buttons()

    # ---------- song table layout
    def restore_song_divider(self):
        position = self.saved_song_divider
        max_left = self.panes.winfo_width() - SONG_PANE_MIN - int(self.panes.cget('sashwidth'))
        if position is not None and max_left >= SONG_PANE_MIN:
            self.panes.sash_place(0, max(SONG_PANE_MIN, min(position, max_left)), 0)
            self.saved_song_divider = None
            self.panes.unbind('<Configure>')

    def allocate_song_width(self, event):
        if self.auto_filename_width and self.column_drag is None:
            other = sum(self.song_table.column(key, 'width') for key in ('folder', 'size'))
            width = max(SONG_COLUMNS[0][2], event.width - other - 2)
            self.song_table.column('name', width=width)

    def song_column_boundary(self, event):
        table = self.song_table
        if table.identify_region(event.x, event.y) == 'separator':
            return table.column(table.identify_column(event.x), 'id')
        return None

    def begin_column_drag(self, event):
        column = self.song_column_boundary(event)
        if column:
            self.column_drag = column, event.x_root, self.song_table.column(column, 'width')
            return 'break'

    def set_song_column_width(self, column, width):
        minimum = self.song_table.column(column, 'minwidth')
        self.song_table.column(column, width=max(minimum, min(width, 10000)))
        if column == 'name':
            self.auto_filename_width = False

    def drag_column(self, event):
        if self.column_drag is not None:
            column, start, width = self.column_drag
            if event.x_root != start:
                self.set_song_column_width(column, width + event.x_root - start)
            return 'break'

    def end_column_drag(self, event):
        if self.column_drag is not None:
            self.column_drag = None
            return 'break'

    def double_click_song_table(self, event):
        column = self.song_column_boundary(event)
        if column:
            self.column_drag = None
            table = self.song_table
            style = ttk.Style(self)
            row_font = font.Font(self, font=style.lookup('Song.Treeview', 'font'))
            header_font = font.Font(self, font=style.lookup('Song.Treeview.Heading', 'font'))
            header = header_font.measure(table.heading(column, 'text'))
            widest = max((row_font.measure(str(table.set(row, column))) for row in table.get_children()), default=0)
            self.set_song_column_width(column, max(header, widest) + 22)
            return 'break'
        self.play_selected_row(event)

    # ---------- song list
    def my_songs(self):
        try:
            return sorted((f for f in MIDI_DIR.iterdir() if f.suffix.lower() in ('.mid', '.midi', '.kar')),
                          key=lambda f: f.stem.lower())
        except OSError:
            return []

    def set_view(self, key):
        self.view = key; self.refresh_list()

    def sort_songs(self, column):
        descending = not self.song_sort[1] if self.song_sort and self.song_sort[0] == column else column == 'size'
        self.song_sort = column, descending
        self.state.update(sort=column, sort_descending=descending)
        save_state(self.state)
        self.refresh_list()

    def refresh_list(self):
        for k, b in self.tab_btns.items():
            b.configure(bg=GOLD if k == self.view else PANEL, fg=BG if k == self.view else INK)
        q = self.search.get().lower().strip()
        if self.view == 'all':
            files = self.my_songs()
        elif self.view == 'fav':
            files = [Path(p) for p in self.state['favorites'] if Path(p).is_file()]
        elif self.view == 'recent':
            files = [Path(p) for p in self.state['recent'] if Path(p).is_file()]
        else:
            files = self.library_hits
        if q and self.view != 'lib':
            files = [f for f in files if all(w in f.stem.lower() for w in q.split())]
        files = list(dict.fromkeys(files))
        sizes = {path: fsize(path) for path in files}
        if self.song_sort:
            column, descending = self.song_sort
            key = {'name': lambda path: path.name.casefold(),
                   'folder': lambda path: (path.parent.name.casefold(), path.name.casefold()),
                   'size': sizes.__getitem__}[column]
            files.sort(key=key, reverse=descending)
        for column, label, _, _, _ in SONG_COLUMNS:
            if self.song_sort and self.song_sort[0] == column:
                label += ' ▼' if self.song_sort[1] else ' ▲'
            self.song_table.heading(column, text=label)
        selected = self.selected_path()
        self.items = files
        self.song_table.delete(*self.song_table.get_children())
        favorites = set(self.state['favorites'])
        for path in files:
            size = sizes[path]
            name = ('★ ' if str(path) in favorites else '') + path.name
            self.song_table.insert('', 'end', iid=str(path),
                                   values=(name, path.parent.name, kb(size) if size >= 1024 else f'{size:,} B'))
        if selected in sizes:
            self.song_table.selection_set(str(selected))
            self.song_table.focus(str(selected))
            self.song_table.see(str(selected))
        if self.view == 'lib':
            self.add_btn.pack(side='left')
        else:
            self.add_btn.pack_forget()

    def search_library(self):
        q = self.search.get().strip()
        if not self.state.get('library') or not Path(self.state['library']).is_dir():
            d = filedialog.askdirectory(title='Choose the folder that holds your MIDI files')
            if not d:
                return
            self.state['library'] = d; save_state(self.state); self.lib_index = None
        if not q:
            self.say('Type part of a song name, then press Search MIDI folder.'); return
        self.say('Searching your MIDI folder…')
        threading.Thread(target=lambda: self.after(0, self.show_hits, *self.library_search(q)), daemon=True).start()

    def library_search(self, q, limit=300):
        """Returns (paths, error). Uses Everything if installed (instant), otherwise scans the folder once and caches it."""
        lib, words = self.state.get('library') or '', [w.lower() for w in q.split()]
        try:
            es = find_everything()
            if es:
                try:
                    search = subprocess.run([es, '-path', lib, '-n', str(limit), 'ext:mid;midi;kar', *q.split()],
                                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                                            creationflags=NOWIN, timeout=20)
                except (OSError, subprocess.TimeoutExpired):
                    search = None
                if search is not None and search.returncode == 0:
                    files = [Path(line.strip()) for line in search.stdout.splitlines() if line.strip()]
                    return self._dedupe(files, limit), None
            if getattr(self, 'lib_index', None) is None or self.lib_index[0] != lib:
                idx = []
                for dp, _, fn in os.walk(lib):
                    idx += [os.path.join(dp, f) for f in fn if f.lower().endswith(('.mid', '.midi', '.kar'))]
                self.lib_index = (lib, idx)
            hits = [Path(p) for p in self.lib_index[1] if all(w in Path(p).name.lower() for w in words)]
            return self._dedupe(hits, limit), None
        except Exception as e:  # noqa: BLE001
            log('library search failed: ' + repr(e))
            return [], 'Couldn\'t search that folder.'

    @staticmethod
    def _dedupe(files, limit):
        seen, out = set(), []
        for p in files:
            try:
                key = (p.name.lower(), p.stat().st_size)
            except OSError:
                continue
            if key not in seen:
                seen.add(key); out.append(p)
            if len(out) >= limit:
                break
        return out

    def show_hits(self, hits, err):
        self.library_hits = hits; self.view = 'lib'
        self.refresh_list()
        self.say(err or (f'{len(hits)} matching MIDI files in your library. Pick one to play it straight from there.'
                         if hits else 'Nothing in your library matched that.'))

    def selected_path(self):
        selected = self.song_table.selection()
        return Path(selected[0]) if selected else None

    def on_select(self):
        path = self.selected_path()
        if path and path != self.pending:
            self.load_song(path)

    def play_selected_row(self, event):
        if self.play or self.song_table.identify_region(event.x, event.y) != 'cell':
            return
        row = self.song_table.identify_row(event.y)
        if not row:
            return
        path = Path(row)
        if self.song and self.song['path'] == path:
            self.on_play()
        elif self.pending == path:
            self.want_play = path
        else:
            self.load_song(path, autoplay=True)

    def load_song(self, p, autoplay=False):
        if self.play:
            self.say('Stop the current song first, then pick the next one.'); return
        self.cancel_autoplay()
        self.pending = p
        if autoplay:
            self.want_play = p
        row = str(p)
        if self.song_table.exists(row):
            self.song_table.selection_set(row)
            self.song_table.focus(row)
            self.song_table.see(row)
        self.title_lbl.config(text=p.stem); self.info_lbl.config(text='Reading the song…'); self.warn_lbl.config(text='')
        self.song, self.prepared = None, None
        self.timeline = None
        self.paused_at = self.pause_frame = self.seek_frame = None
        self.set_progress(0)
        self.update_buttons()
        self.fav_btn.config(text='★ Favorite' if str(p) in self.state['favorites'] else '☆ Favorite')

        def work():
            try:
                song = analyze(p)
                defaults = song['defaults']
                opts = {'track': song['auto'], 'tune': defaults.get('tune', 'tuned'),
                        'legato': defaults.get('legato', 'auto'), 'vibrato': float(defaults.get('vibrato', 0.0)),
                        'speed': float(defaults.get('speed', 1.0)), 'transpose': defaults.get('transpose'),
                        'start': float(defaults.get('start', 0.0)), 'fill': defaults.get('fill'),
                        'mode': defaults.get('mode', 'part' if song['tagged'] is not None else 'smart')}
                arrangement = arrange(song, opts)
                self.after(0, self.song_ready, p, song, opts, arrangement, None)
            except Exception as e:  # noqa: BLE001
                log(f'analyze {p}: ' + ''.join(traceback.format_exception(e)))
                self.after(0, self.song_ready, p, None, None, None, e)
        threading.Thread(target=work, daemon=True).start()

    def song_ready(self, p, song, opts, arrangement, err):
        if self.pending != p:
            return
        if err:
            self.info_lbl.config(text=''); self.warn_lbl.config(text=f'This file can\'t be played: {err}' if isinstance(err, ValueError)
                                                                else 'This file can\'t be played (it may be damaged).')
            self.update_buttons(); return
        steps, total, warn, self.segs, self.timeline = arrangement
        self.seek_frame = None
        self.song, self.opts, self.prepared, self.paused_at, self.total = song, opts, (steps, total), None, total
        row = next((r for r in song['rows'] if r[0] == opts['track']), None)
        if opts.get('mode') == 'smart':
            n = len({k for _, k in self.segs})
            part = f'follows the tune across {n} part{"s" if n != 1 else ""}'
        else:
            part = f'melody from track {opts["track"]}' + (f' "{row[1]}"' if row and row[1] != '-' else '')
        self.mode_var.set(opts.get('mode', 'smart'))
        nr = len(song["rows"])
        self.info_lbl.config(text=f'{fmt(self.timeline.duration)}  ·  {part}  ·  {nr} part{"s" if nr != 1 else ""} in this MIDI')
        self.warn_lbl.config(text='\n'.join(warn))
        self.set_progress(self.timeline.start)
        self.follow_lbl.config(text='')
        self.update_buttons()
        if getattr(self, 'want_play', None) == p:
            self.want_play = None; self.schedule_autoplay(800, self.on_play)

    def cancel_autoplay(self):
        self.want_play = None
        if self.autoplay_job is not None:
            self.after_cancel(self.autoplay_job)
            self.autoplay_job = None

    def schedule_autoplay(self, delay, action):
        self.cancel_autoplay()

        def run():
            self.autoplay_job = None
            action()

        self.autoplay_job = self.after(delay, run)

    def reprepare(self, opts=None):
        if not self.song:
            return False
        opts = self.opts if opts is None else opts
        try:
            arrangement = arrange(self.song, opts)
        except Exception as e:  # noqa: BLE001
            self.warn_lbl.config(text=f'Those settings don\'t work for this song: {e}')
            return False
        self.song_ready(self.song['path'], self.song, opts, arrangement, None)
        return True

    # ---------- favorites / files
    def toggle_fav(self):
        p = self.selected_path() or (self.song and self.song['path'])
        if not p:
            return
        favs, k = self.state['favorites'], str(p)
        favs.remove(k) if k in favs else favs.append(k)
        save_state(self.state); self.refresh_list()
        self.fav_btn.config(text='★ Favorite' if k in favs else '☆ Favorite')

    def open_file(self):
        f = filedialog.askopenfilename(title='Open a MIDI file', initialdir=self.state['library'],
                                       filetypes=[('MIDI files', '*.mid *.midi *.kar')])
        if f:
            path = Path(f)
            self.library_hits = [path]; self.view = 'lib'; self.refresh_list()
            self.load_song(path)

    def drain_handoffs(self):
        if self.handoff_pending is None:
            try:
                path = self.incoming.get_nowait()
            except queue.Empty:
                pass
            else:
                self.receive_file(path)
        self.after(100, self.drain_handoffs)

    def receive_file(self, path):
        if self.wm_state() == 'iconic':
            self.deiconify()
        self.lift()
        self.focus_force()
        if not path.is_file():
            messagebox.showerror(APP_NAME, f'MIDI file not found:\n{path}', parent=self)
            return
        if (self.play or self.paused_at is not None) and not messagebox.askyesno(
                'Replace current song?', f'Stop the current song and load {path.name}?', parent=self):
            return
        self.cancel_autoplay()
        if self.play:
            self.handoff_pending = path
            self.play.pause_req = False
            self.on_stop()
        else:
            self.show_handoff_file(path)

    def show_handoff_file(self, path):
        self.paused_at = self.pause_frame = None
        self.view, self.library_hits = 'lib', [path]
        self.refresh_list()
        self.load_song(path, autoplay=False)
        self.update_buttons()

    def add_to_songs(self):
        p = self.selected_path()
        if not p:
            return
        dest = MIDI_DIR / p.name
        if dest.exists():
            self.say('That song is already in My songs.'); return
        try:
            import shutil
            shutil.copy2(p, dest)
            if self.song and self.song['path'] == p:
                (MIDI_DIR / (p.stem + '.ocarina.json')).write_text(json.dumps({'track': self.opts['track'],
                                                                                'mode': self.opts.get('mode', 'smart')}))
            self.say(f'Added "{p.stem}" to My songs (copied - your library is unchanged).')
        except OSError as e:
            log(f'add failed: {e}'); self.say('Couldn\'t copy that file.')

    # ---------- playback
    def on_play(self):
        if self.play or not self.prepared:
            return
        if not self.connected:
            if self.compat is not None and (self.compat.state == 'incompatible' or self.compat.access_denied):
                self.say(self.compat.message); return
            self.say('Start the game through Longshot with its control bridge enabled, then wait for the connection.'); return
        steps, total = self.prepared
        frame = self.seek_frame
        if frame is None and self.paused_at is not None:
            frame = self.pause_frame
        self.paused_at = self.pause_frame = self.seek_frame = None
        self.chunks = resume_chunks(steps, frame) if frame is not None else split_chunks(steps)
        self.total = total
        self.play = Playback(self.chunks, 0, self); self.play.start()
        p = str(self.song['path'])
        rec = [x for x in self.state['recent'] if x != p]; self.state['recent'] = [p] + rec[:19]; save_state(self.state)
        self.set_status('Playing', GOLD); self.say('Playing. D-pad up = pause, D-pad down = stop.'); self.update_buttons()

    def pad_key(self, key):
        """Controller shortcuts, only while a song is playing or paused (the Ocarina is out then).
        D-pad up = pause / resume, D-pad down = stop. They never START a song: tested 2026-11-15, D-pad up
        with the Ocarina put away sent the song into normal gameplay. D-pad left/right while paused means
        the player left the Ocarina, so the paused song is dropped and D-pad up can't resume it into gameplay."""
        if self.play:
            if key == 'up':
                self.on_pause()
            elif key == 'down':
                self.on_stop()
        elif self.seek_frame is not None:
            if key == 'up':
                self.say('Take out the Ocarina and press Play in the app to start from the chosen point.')
            elif key in ('down', 'left', 'right'):
                self.on_stop()
        elif self.paused_at is not None:
            if key == 'up':
                self.on_pause()
            elif key == 'down':
                self.on_stop()
            elif key in ('left', 'right'):
                self.paused_at = None
                self.set_progress(self.timeline.start)
                self.update_buttons()
                self.set_status('Checking for Longshot…', DIM)
                self.say('You left the Ocarina, so the paused song was dropped. Take it out and press Play.')

    def on_seek(self, event):
        if not self.prepared:
            return
        if self.play:
            self.say('Pause first, then click the bar to jump.')
            return
        self.cancel_autoplay()
        timeline = self.timeline
        fraction = min(1.0, max(0.0, event.x / max(1, self.progress.winfo_width())))
        position = fraction * timeline.duration
        frame = round((position - timeline.first_note) / timeline.seconds_per_frame)
        last_frame = max(0, round((timeline.duration - timeline.first_note) / timeline.seconds_per_frame) - 1)
        self.seek_frame = min(max(0, frame), last_frame, self.prepared[1] - 1)
        self.paused_at = self.pause_frame = None
        self.set_progress(timeline.position(self.seek_frame))
        self.update_buttons()
        self.say(f'Ready to play from {fmt(self.midi_position)}. Take out the Ocarina and press Play.')

    def on_pause(self):
        if self.play:
            self.pause_frame = self.play.position()
            self.play.pause_req = True
            self.play.stop()
        elif self.paused_at is not None:
            self.on_play()

    def on_stop(self):
        self.cancel_autoplay()
        if self.play:
            self.play.pause_req = False
            self.play.stop()
        self.paused_at = self.pause_frame = self.seek_frame = None
        if not self.play:
            release_all()
            self.set_progress(self.timeline.start if self.timeline else 0)
            self.set_status('Checking for Longshot…', DIM)
            self.update_buttons()
        self.say('Stopped. All buttons released.')

    def on_playback_end(self, pb):
        if pb is not self.play:
            return
        self.play = None
        try:
            self.write_playback_log(pb)
        except Exception as e:  # noqa: BLE001
            log(f'playback log failed: {e}')
        if self.handoff_pending is not None:
            path, self.handoff_pending = self.handoff_pending, None
            self.set_status('Checking for Longshot…', DIM)
            self.show_handoff_file(path)
            return
        if getattr(pb, 'pause_req', False) and not pb.error:
            self.paused_at = pb.i
            if self.pause_frame is not None:
                self.set_progress(self.timeline.position(self.pause_frame))
            self.set_status('Paused', AMBER); self.say('Paused. Press Resume or D-pad up to continue from the last phrase.')
        elif pb.error:
            self.set_status('Error', RED); self.say(friendly(pb.error))
        elif pb.watch and pb.watch.tripped:
            self.set_progress(self.timeline.start)
            self.set_status('Stopped', AMBER)
            self.say(f'Stopped: you used {pb.watch.tripped}. Take the Ocarina out again, then press Play.')
        elif pb.halt:
            self.set_progress(self.timeline.start)
            self.set_status('Longshot connected', GREEN)
        else:
            self.set_progress(self.timeline.duration)
            self.set_status('Finished', GREEN); self.say('Finished! Pick another song or press Play again.')
            if self.auto_next.get():
                self.schedule_autoplay(1500, self.play_next)
        self.update_buttons()

    def write_playback_log(self, pb):
        steps = self.prepared[0] if self.prepared else []
        lines = [f'Song: {self.song["path"]}', f'Mode: {self.opts.get("mode")}  main track {self.opts.get("track")}  '
                 f'fill {self.opts.get("fill")}  speed {self.opts.get("speed")}',
                 f'Length {fmt(self.total / FPS)}, {len(steps)} steps, {len(self.chunks)} pieces', '',
                 'PLANNED SILENCES of 0.4 s or more (these come from the music / arrangement):']
        f, breaths = 0, 0
        for s in steps:
            if not s['buttons'] and s['frames'] >= 12:
                lines.append(f'  at {fmt(f / FPS)} ({f / FPS:6.1f}s)  silent {s["frames"] / FPS:4.1f}s')
            elif not s['buttons'] and s['frames'] == 1:
                breaths += 1
            f += s['frames']
        lines += [f'  (plus {breaths} one-frame releases between notes / breaths - too short to hear as a stop)', '',
                  'PIECE BOUNDARIES (game frames lost between pieces; 0-2 is normal):']
        prev = None
        for i, start, span, fp, el, wall in pb.trace:
            if prev and fp is not None and prev[3] is not None:
                lost = fp - (prev[3] + prev[2])
                lines.append(f'  at {fmt(start / FPS)} ({start / FPS:6.1f}s)  lost {lost} frames ({lost / FPS * 1000:.0f} ms)'
                             + ('   <-- AUDIBLE GAP' if lost > 6 else ''))
            prev = (i, start, span, fp, el)
        for i, start, span, fp, el, wall in pb.trace:
            if el and span and el > span / FPS * 1.25:
                lines.append(f'  piece at {fmt(start / FPS)} ran slow: {span} frames took {el:.1f}s (game below 30 FPS?)')
        lines.append(f'Result: {"stopped by user" if pb.halt else "error: " + str(pb.error) if pb.error else "finished"}')
        out = APP_DIR / 'last-playback.txt'
        out.write_text('\n'.join(lines), encoding='utf-8')
        log(f'playback log written: {out}')

    def set_progress(self, position):
        duration = self.timeline.duration if self.timeline else 0.0
        self.midi_position = position
        self.progress['value'] = 1000 * position / duration if duration else 0
        self.time_lbl.config(text=f'{fmt(position)} / {fmt(duration)}')

    def tick(self):
        if self.play:
            pos = self.play.position()
            if pos is not None and self.total:
                self.set_progress(self.timeline.position(pos))
                k = next((k for f, k in reversed(self.segs) if f <= pos), self.segs[0][1] if self.segs else None)
                if k is not None and self.opts.get('mode') == 'smart':
                    nm = self.song['tracks'][k]['name'] or f'track {k}'
                    self.follow_lbl.config(text=f'Following: {nm[:26]}')
        self.after(150, self.tick)

    def update_buttons(self):
        playing, ready = self.play is not None, self.prepared is not None
        paused = self.paused_at is not None
        play_text = '▶  RESUME' if paused else '▶  PLAY'
        if self.seek_frame is not None:
            play_text = f'▶  PLAY FROM {fmt(self.midi_position)}'
        self.play_btn.config(state='normal' if ready and not playing else 'disabled', text=play_text)
        self.pause_btn.config(state='normal' if playing or paused else 'disabled',
                              text='▶  Resume' if paused else '❚❚  Pause')
        self.stop_btn.config(state='normal' if playing or paused or self.seek_frame is not None else 'disabled')

    # ---------- connection
    def poll_status(self):
        if self.play:
            self.after(2000, self.poll_status); return

        def work():
            try:
                info = BACKEND.probe()
            except Exception as e:                  # noqa: BLE001 - retry even if a probe raises unexpectedly
                log(f'connection probe failed: {e}')
                self.after(2500, self.poll_status)
                return
            issues = []
            if info.usable:
                try:
                    issues = BACKEND.preflight()        # read-only setup check (Longshot: note rows, Ocarina controls)
                except Exception as e:                  # noqa: BLE001 - a failed check must never block playing
                    log(f'setup check failed: {e}')
            self.after(0, self.status_result, info, issues)
        threading.Thread(target=work, daemon=True).start()

    def status_result(self, info, issues=()):
        self.after(2500, self.poll_status)
        self.connected, self.compat = info.usable, info
        issues = list(issues)
        if issues != getattr(self, 'setup_said', []):
            self.setup_said = issues
            for msg in issues:
                self.say('Setup: ' + msg); log('setup: ' + msg)
            if not issues and info.usable:
                log('setup: all checks passed')
        if info.usable and info.fps:
            self.set_game_fps(float(info.fps))
        if not self.play and self.paused_at is None and time.time() > self.sticky_until:
            if info.usable and issues:
                self.set_status(f'Connected: {info.build or "Longshot"} - fix setup ({len(issues)})', AMBER)
            elif info.state == 'verified':
                self.set_status('Longshot connected', GREEN)
            elif info.state == 'untested':
                self.set_status(f'Connected: {info.build or "Longshot"} (untested)', AMBER)
            elif info.state == 'incompatible':
                self.set_status('Incompatible Longshot bridge', RED)
            elif info.access_denied:
                self.set_status('Longshot bridge access denied', AMBER)
            else:
                self.set_status('Longshot bridge not connected', DIM)
            message = info.message if not info.usable or info.state == 'untested' else None
            if self.compat_said != message:
                self.compat_said = message
                if message:
                    self.say(message); log('connection status: ' + message)
    def set_game_fps(self, fps):
        global FPS
        new = 60.0 if fps > 45 else 30.0
        if new != FPS and not self.play:
            FPS = new; log(f'game frame rate mode: {new:.0f} FPS')
            if self.song:
                self.paused_at = None; self.reprepare()

    # ---------- advanced
    def open_advanced(self):
        w = tk.Toplevel(self); w.title('Advanced'); w.configure(bg=PANEL); w.geometry('560x600'); w.transient(self)
        def lab(t): tk.Label(w, text=t, bg=PANEL, fg=INK, font=('Segoe UI', 10)).pack(anchor='w', padx=16, pady=(10, 2))
        if self.song and not self.play:
            song, o = self.song, self.opts
            lab('Main part (Single part plays only this; Smart prefers it)')
            names = [f'{r[0]}: {r[1]}  ({r[2]} notes, {P.nn(r[3])}-{P.nn(r[4])})' + ('  drums' if r[7] else '') for r in self.song['rows']]
            trk = ttk.Combobox(w, values=names, state='readonly', width=60)
            trk.current(next(i for i, r in enumerate(self.song['rows']) if r[0] == o['track'])); trk.pack(anchor='w', padx=16)
            lab('Fill gaps from another part (when the main part is silent)')
            fills = ['None'] + names
            fil = ttk.Combobox(w, values=fills, state='readonly', width=60)
            fil.current(0 if o.get('fill') is None else 1 + next((i for i, r in enumerate(self.song['rows']) if r[0] == o['fill']), -1))
            fil.pack(anchor='w', padx=16)
            lab('Tuning'); tune = ttk.Combobox(w, values=['tuned', 'raw'], state='readonly'); tune.set(o['tune']); tune.pack(anchor='w', padx=16)
            lab('Slurs (legato)'); leg = ttk.Combobox(w, values=['auto', 'all', 'off'], state='readonly'); leg.set(o['legato']); leg.pack(anchor='w', padx=16)
            lab('Vibrato (cents, 0 = off)'); vib = tk.Scale(w, from_=0, to=60, orient='horizontal', bg=PANEL, fg=INK, highlightthickness=0, length=300); vib.set(o['vibrato']); vib.pack(anchor='w', padx=16)
            lab('Speed'); spd = tk.Scale(w, from_=0.5, to=2.0, resolution=0.05, orient='horizontal', bg=PANEL, fg=INK, highlightthickness=0, length=300); spd.set(o['speed']); spd.pack(anchor='w', padx=16)
            lab('Transpose (semitones, blank = automatic)'); tp = tk.Entry(w, bg=BG, fg=INK, insertbackground=INK, width=8)
            tp.insert(0, '' if o['transpose'] is None else str(o['transpose'])); tp.pack(anchor='w', padx=16)
            lab('Start at (seconds into the MIDI)'); stt = tk.Entry(w, bg=BG, fg=INK, insertbackground=INK, width=8); stt.insert(0, str(o['start'])); stt.pack(anchor='w', padx=16)

            def apply(save=False):
                if self.song is not song or self.play:
                    self.say('Stop playback and reopen Advanced for the selected song.')
                    return
                if save and song['path'].parent != MIDI_DIR:
                    self.say('Add the MIDI to My songs before saving defaults.')
                    return
                try:
                    pending = dict(self.opts, fill=None if fil.current() <= 0 else song['rows'][fil.current() - 1][0],
                                   track=song['rows'][trk.current()][0], tune=tune.get(), legato=leg.get(),
                                   vibrato=float(vib.get()), speed=float(spd.get()),
                                   transpose=int(tp.get()) if tp.get().strip() else None, start=float(stt.get() or 0))
                except ValueError:
                    self.say('Enter a whole number for transpose and seconds for the start point.')
                    return
                if not 0 <= pending['start'] < float('inf'):
                    self.say('Enter a finite start point of zero seconds or more.')
                    return
                if not self.reprepare(pending) or not save:
                    return
                destination = song['path'].with_suffix('.ocarina.json')
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=destination.parent,
                                                     suffix='.tmp', delete=False) as output:
                        temporary = Path(output.name)
                        json.dump(pending, output)
                    temporary.replace(destination)
                except OSError as exc:
                    log(f'song defaults save failed: {exc}')
                    self.say('Settings applied, but the song defaults could not be saved.')
                else:
                    self.say('Saved as this song\'s default.')
                finally:
                    if temporary is not None and temporary.exists():
                        try:
                            temporary.unlink()
                        except OSError as exc:
                            log(f'could not remove temporary song defaults: {exc}')
            r = tk.Frame(w, bg=PANEL); r.pack(fill='x', padx=16, pady=14)
            self.btn(r, 'Apply', apply, color=GOLD).pack(side='left')
            self.btn(r, 'Save as this song\'s default', lambda: apply(True)).pack(side='left', padx=8)
        else:
            tk.Label(w, text='Pick a song (and stop playback) to change how it plays.', bg=PANEL, fg=INK).pack(padx=16, pady=16)
        r2 = tk.Frame(w, bg=PANEL); r2.pack(side='bottom', fill='x', padx=16, pady=12)
        self.btn(r2, 'Open log folder', lambda: os.startfile(APP_DIR)).pack(side='left')
        self.btn(r2, 'Open Songs folder', lambda: os.startfile(MIDI_DIR)).pack(side='left', padx=8)
        self.btn(r2, 'Settings…', self.open_settings).pack(side='right')

    def open_settings(self):
        w = tk.Toplevel(self); w.title('Settings'); w.configure(bg=PANEL); w.geometry('620x235'); w.transient(self)
        tk.Label(w, text='Start the game through Longshot with its control bridge enabled.',
                 bg=PANEL, fg=DIM).pack(anchor='w', padx=16, pady=(12, 0))
        rows = {}

        def row(label, key, pick):
            tk.Label(w, text=label, bg=PANEL, fg=INK, font=('Segoe UI', 10)).pack(anchor='w', padx=16, pady=(12, 2))
            f = tk.Frame(w, bg=PANEL); f.pack(fill='x', padx=16)
            v = tk.StringVar(value=self.state.get(key, '')); rows[key] = v
            tk.Entry(f, textvariable=v, bg=BG, fg=INK, insertbackground=INK, relief='flat').pack(side='left', fill='x', expand=True, ipady=4)
            self.btn(f, 'Browse…', lambda: v.set(pick() or v.get())).pack(side='left', padx=(8, 0))
        row('Your MIDI folder (for "Search MIDI folder")', 'library', lambda: filedialog.askdirectory())
        rem = tk.BooleanVar(value=self.state.get('remote', False))
        tk.Checkbutton(w, text='Phone remote on this home network (restart MIDI of Time to apply)', variable=rem,
                       bg=PANEL, fg=INK, selectcolor=BG, activebackground=PANEL, activeforeground=GOLD).pack(anchor='w', padx=12, pady=(14, 0))
        pin_lbl = tk.Label(w, text=f'Remote PIN: {self.state["remote_pin"]}', bg=PANEL, fg=DIM); pin_lbl.pack(anchor='w', padx=16)

        def new_pin():
            self.state['remote_pin'] = f'{secrets.randbelow(1000000):06d}'; save_state(self.state)
            pin_lbl.config(text=f'Remote PIN: {self.state["remote_pin"]} (restart to apply)')

        def save():
            for k, v in rows.items():
                self.state[k] = v.get().strip()
            self.state['remote'] = bool(rem.get()); self.lib_index = None
            save_state(self.state); self.say('Settings saved.'); w.destroy()
        r = tk.Frame(w, bg=PANEL); r.pack(side='bottom', fill='x', padx=16, pady=14)
        self.btn(r, 'Save', save, color=GOLD).pack(side='left')
        self.btn(r, 'New PIN', new_pin).pack(side='left', padx=8)

    def on_mode(self):
        if self.song and not self.play and self.opts:
            if not self.reprepare(dict(self.opts, mode=self.mode_var.get())):
                self.mode_var.set(self.opts['mode'])

    def play_next(self):
        cur = self.song['path'] if self.song else None
        nxt = self.items.index(cur) + 1 if cur in self.items else 0
        if nxt >= len(self.items):
            self.say('That was the last song in the list.'); return
        if self.play:
            path = self.items[nxt]
            self.play.stop(); self.schedule_autoplay(400, lambda: self.load_song(path, autoplay=True)); return
        self.load_song(self.items[nxt], autoplay=True)

    # ---------- phone remote
    def start_remote(self):
        if not self.state.get('remote', False):
            self.remote_lbl.config(text='Phone remote: off (Advanced → Settings)'); return
        port, pin = int(self.state.get('remote_port', 8765)), self.state['remote_pin']
        try:
            R.serve(self, port, pin)
            ips = R.lan_addresses()
            self.remote_lbl.config(text=f'Phone remote: http://{ips[0] if ips else "this-pc"}:{port}   PIN {pin}')
            log(f'remote on port {port}')
        except OSError as e:
            log(f'remote failed: {e}'); self.remote_lbl.config(text='Phone remote unavailable (port in use)')

    def drain_remote(self):
        try:
            while True:
                self.remote_q.get_nowait()()
        except queue.Empty:
            pass
        self.after(100, self.drain_remote)

    def remote_state(self):
        colors = {GREEN: 'green', GOLD: 'gold', AMBER: 'amber', RED: 'red', DIM: 'dim'}
        favs = self.state['favorites']
        return {'status': self.status_lbl.cget('text'), 'color': colors.get(self.status_dot.cget('fg'), 'dim'),
                'title': self.title_lbl.cget('text'), 'info': self.info_lbl.cget('text'), 'warn': self.warn_lbl.cget('text'),
                'message': self.msg_lbl.cget('text'), 'following': self.follow_lbl.cget('text') if self.play else '',
                'pos': self.midi_position, 'total': self.timeline.duration if self.timeline else 0,
                'can_play': bool(self.prepared) and not self.play, 'resume': self.paused_at is not None,
                'mode': (self.opts or {}).get('mode', 'smart'), 'path': str(self.song['path']) if self.song else None,
                'songs_rev': f'{len(self.my_songs())}-{len(favs)}-{"|".join(self.state["recent"][:1])}'}

    def remote_songs(self):
        favs = self.state['favorites']
        item = lambda p: {'name': Path(p).stem, 'path': str(p), 'fav': str(p) in favs, 'size': fsize(p)}
        st = self.remote_state()
        return {'rev': st['songs_rev'], 'all': [item(p) for p in self.my_songs()],
                'fav': [item(p) for p in favs if Path(p).is_file()], 'recent': [item(p) for p in self.state['recent'] if Path(p).is_file()]}

    def remote_search(self, q):
        if not q.strip() or not self.state.get('library'):
            return []
        hits, _ = self.library_search(q, 200)
        return [{'name': p.stem, 'path': str(p), 'where': p.parent.name, 'size': fsize(p),
                 'fav': str(p) in self.state['favorites']} for p in hits]

    def remote_call(self, name, data):
        if name == 'select' and data.get('path') and Path(data['path']).is_file():
            p = Path(data['path'])
            if p.parent != MIDI_DIR and p not in self.items:
                self.library_hits = [p] + [h for h in self.library_hits if h != p]
            self.load_song(p)
        elif name == 'play':
            self.on_play()
        elif name == 'pause':
            self.on_pause()
        elif name == 'stop':
            self.on_stop()
        elif name == 'next':
            self.play_next()
        elif name == 'fav' and data.get('path'):
            k, favs = data['path'], self.state['favorites']
            favs.remove(k) if k in favs else favs.append(k)
            save_state(self.state); self.refresh_list()
            if self.song and str(self.song['path']) == k:
                self.fav_btn.config(text='★ Favorite' if k in favs else '☆ Favorite')
        elif name == 'mode' and data.get('mode') in ('smart', 'part'):
            self.mode_var.set(data['mode']); self.on_mode()
        return {'ok': True}

    def on_resize_right(self, e):
        w = max(200, e.width - 40)
        for lbl in (self.title_lbl, self.info_lbl, self.warn_lbl, self.msg_lbl):
            lbl.config(wraplength=w)

    # ---------- helpers
    def set_status(self, text, color):
        self.status_lbl.config(text=text); self.status_dot.config(fg=color)
        self.sticky_until = time.time() + 8 if text in ('Finished', 'Error') else 0

    def say(self, text):
        self.msg_lbl.config(text=text)

    def on_close(self):
        if self.play:
            self.play.stop(); time.sleep(0.2)
        release_all() if self.connected else None
        if self.winfo_width() >= 900 and self.winfo_height() >= 620:
            self.state['song_layout'] = {
                'window': [self.winfo_width(), self.winfo_height()],
                'divider': self.panes.sash_coord(0)[0],
                'columns': {key: self.song_table.column(key, 'width') for key, _, _, _, _ in SONG_COLUMNS},
                'auto_filename': self.auto_filename_width,
            }
            save_state(self.state)
        self.destroy()


_SIZES = {}


def fsize(p):
    k = str(p)
    if k not in _SIZES:
        try:
            _SIZES[k] = Path(p).stat().st_size
        except OSError:
            _SIZES[k] = 0
    return _SIZES[k]


def kb(n):
    return f'{n / 1024:.0f} KB' if n < 1024 * 1024 else f'{n / 1048576:.1f} MB'


def fmt(sec):
    sec = max(0, int(sec)); return f'{sec // 60}:{sec % 60:02d}'


def show_launcher_message(message, *, error=False):
    root = tk.Tk(); root.withdraw()
    try:
        (messagebox.showerror if error else messagebox.showinfo)(APP_NAME, message, parent=root)
    finally:
        root.destroy()


def main():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument('--open-midi', type=handoff.midi_path, metavar='PATH', help='Load a MIDI file without playing it')
    initial_file = parser.parse_args().open_midi
    with socket.socket() as guard:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            guard.bind(handoff.ADDRESS)
        except OSError:
            if initial_file is None:
                show_launcher_message(f'{APP_NAME} is already open or its local port is in use.')
                return
            try:
                handoff.send_to_running(initial_file)
            except (OSError, ValueError):
                show_launcher_message('Could not reach MIDI of Time. If an older copy is open, close it and try again.', error=True)
            return
        guard.listen(4)
        incoming = queue.Queue(maxsize=16)
        handoff.start_listener(guard, incoming)
        try:
            App(incoming, initial_file).mainloop()
        except Exception as e:  # noqa: BLE001
            log('crash: ' + ''.join(traceback.format_exception(e))); raise


if __name__ == '__main__':
    main()
