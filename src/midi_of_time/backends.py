"""MIDI of Time - emulator connection layer.

The MIDI engine produces emulator-neutral steps:
    {'buttons': ['A', 'ZL'], 'left_stick': [0, -0.52], 'frames': 12}
(Nintendo button names, stick values -1..1, durations in displayed game frames).

A Backend delivers those steps to one kind of emulator. To support another emulator later, add a class
with the same methods and put it in BACKENDS. Nothing in the engine or the arranger has to change.

VERIFIED configurations: Fritchii v5.8.4 (30 FPS) and Fritchii v6.1 (60 FPS) with the NX2 debug server (see COMPATIBILITY.md).
EXPERIMENTAL: Longshot (native PC build, Team MagicBean) through its control bridge, a Windows named pipe turned on with
HOS_CONTROL=midioftime in the profile's longshot_env.txt. Written against Longshot v4.0.0's docs and source; untested.
"""
import json, os, socket, threading, time

OOT_PROGRAM_ID = '0400486024DEC000'
# (emulator name, version) pairs tested end to end with real playback. Everything else is "untested".
VERIFIED = {('Fritchii', '5.8.4'), ('Fritchii', '6.1')}


class Info:
    """Result of probing a backend. state: 'offline' | 'incompatible' | 'untested' | 'verified'."""
    def __init__(self, state, message, emulator='', version='', fps=None, program_id=None, build='', *, access_denied=False):
        self.state, self.message, self.emulator, self.version = state, message, emulator, version
        self.fps, self.program_id, self.build = fps, program_id, build
        self.access_denied = access_denied

    @property
    def usable(self):
        return self.state in ('verified', 'untested')


class SequenceCall:
    """One running input sequence. wait() blocks until the game finished it; cancel() stops it (input is released)."""
    def __init__(self, sock, started):
        self.sock, self.started, self.cancelled = sock, started, False

    def wait(self, timeout):
        self.sock.settimeout(timeout)
        buf = b''
        try:
            while not buf.endswith(b'\n') and not self.cancelled:
                c = self.sock.recv(65536)
                if not c:
                    break
                buf += c
        finally:
            self.close()
        if self.cancelled:
            return None
        r = json.loads(buf or b'{}')
        if 'error' in r or 'result' not in r:
            raise BackendError(str(r.get('error', 'no reply from the emulator')))
        return r['result']

    def cancel(self):
        self.cancelled = True
        self.close()

    def close(self):
        s, self.sock = self.sock, None
        if s:
            for f in (lambda: s.shutdown(socket.SHUT_RDWR), s.close):
                try:
                    f()
                except OSError:
                    pass


class BackendError(RuntimeError):
    pass


class NX2DebugServer:
    """Fritchii's NX2 debug server: TCP JSON lines on 127.0.0.1:6545, enabled with EDEN_NX2_DEBUG_SERVER."""
    id = 'nx2-debug-server'
    display = 'NX2 debug server (Fritchii)'
    launch_env = ('EDEN_NX2_DEBUG_SERVER', '127.0.0.1:6545')
    instrument = 'fritchii'         # engine.INSTRUMENTS profile (stick table, breath limit)
    max_steps = 1000

    def __init__(self, host='127.0.0.1', port=6545):
        self.host, self.port = host, port
        self._checked = None          # cached capability result for the current connection

    def _rpc(self, method, params, timeout):
        req = json.dumps({'id': int(time.time() * 1000) % 1000000, 'method': method, 'params': params}) + '\n'
        with socket.create_connection((self.host, self.port), timeout=timeout) as s:
            s.settimeout(timeout); s.sendall(req.encode())
            buf = b''
            while not buf.endswith(b'\n'):
                c = s.recv(65536)
                if not c:
                    break
                buf += c
        return json.loads(buf or b'{}')

    def probe(self):
        try:
            r = self._rpc('status', {}, 1.5)
        except (OSError, ValueError):
            self._checked = None
            return Info('offline', 'No emulator debug server is answering on this PC.')
        res = r.get('result') if isinstance(r, dict) else None
        if not isinstance(res, dict):
            self._checked = None
            return Info('incompatible', 'Something answered on the debug port, but not the expected debug server '
                                        '(no status). This emulator build is not supported.')
        build = str(res.get('build', '')).strip()
        emu, ver = parse_build(build)
        fps, pid = res.get('fps'), str(res.get('program_id') or '')
        if self._checked is None or self._checked[0] != build:
            self._checked = (build, self._has_input_sequence())
        if not self._checked[1]:
            return Info('incompatible', f'{build or "This emulator"} has a debug server but no input_sequence support, '
                                        'so Link cannot be played. Use the verified build (see COMPATIBILITY).',
                        emu, ver, fps, pid, build)
        if (emu, ver) in VERIFIED:
            state, msg = 'verified', f'{build}: verified.'
        else:
            state = 'untested'
            msg = (f'{build or "Unknown emulator build"}: not tested with MIDI of Time. It has the expected debug server, '
                   'so playback may work - please report results. Verified: Fritchii v5.8.4 and v6.1.')
        if pid and pid.upper() != OOT_PROGRAM_ID:
            msg += ' The running game does not look like the Ocarina of Time remake.'
        return Info(state, msg, emu, ver, fps, pid, build)

    def _has_input_sequence(self):
        """Ask for an empty sequence. A compatible server rejects it with its step-count message - no input is sent."""
        try:
            r = self._rpc('input_sequence', {'controller': 'player1', 'steps': []}, 1.5)
        except (OSError, ValueError):
            return False
        err = str(r.get('error', '')) if isinstance(r, dict) else ''
        return 'steps' in err and 'unknown method' not in err.lower()

    def start_sequence(self, steps, controller='player1'):
        if len(steps) > self.max_steps:
            raise BackendError(f'too many steps in one request ({len(steps)} > {self.max_steps})')
        req = json.dumps({'id': int(time.time() * 1000) % 1000000, 'method': 'input_sequence',
                          'params': {'controller': controller, 'steps': steps}}) + '\n'
        s = socket.create_connection((self.host, self.port), timeout=10)
        started = time.time()
        s.sendall(req.encode())
        return SequenceCall(s, started)

    def release(self):
        try:
            self._rpc('input_sequence', {'controller': 'player1',
                                         'steps': [{'buttons': [], 'left_stick': [0, 0], 'frames': 1}]}, 3)
        except (OSError, ValueError):
            pass


class _WinPipe:
    """A synchronous client end of a local Windows named pipe (stdlib ctypes only). Reads poll with PeekNamedPipe so a
    blocked read never holds the handle, and close() from another thread ends a pending read_line()."""
    def __init__(self, name, timeout):
        import ctypes, msvcrt
        from ctypes import wintypes
        self._ct, self._msvcrt = ctypes, msvcrt
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        k.CreateFileW.restype = wintypes.HANDLE
        k.PeekNamedPipe.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                    ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._k, self._buf, self._lock, self.closed = k, b'', threading.Lock(), False
        deadline = time.monotonic() + timeout
        while True:
            h = k.CreateFileW(name, 0xC0000000, 0, None, 3, 0, None)       # GENERIC_READ|WRITE, OPEN_EXISTING
            if h not in (None, ctypes.c_void_p(-1).value):
                break
            err = ctypes.get_last_error()
            if err != 231 or time.monotonic() >= deadline:                   # retry ERROR_PIPE_BUSY only
                raise ctypes.WinError(err, f'cannot open {name} (Windows error {err})')
            time.sleep(0.02)
        self._h = h
        self._f = os.fdopen(msvcrt.open_osfhandle(h, os.O_RDWR | getattr(os, 'O_BINARY', 0)), 'r+b', buffering=0)

    def write_line(self, obj):
        self._f.write((json.dumps(obj, separators=(',', ':')) + '\n').encode())

    def read_line(self, timeout):
        """Next JSON line, or None when the timeout passed or the pipe closed."""
        from ctypes import wintypes
        deadline = time.monotonic() + timeout
        avail = wintypes.DWORD(0)
        while b'\n' not in self._buf:
            if self.closed or time.monotonic() >= deadline:
                return None
            try:
                h = self._msvcrt.get_osfhandle(self._f.fileno())
            except (OSError, ValueError):
                return None
            if not self._k.PeekNamedPipe(h, None, 0, None, self._ct.byref(avail), None):
                return None                                                     # the other end closed
            if avail.value:
                self._buf += self._f.read(avail.value)
            else:
                time.sleep(0.004)
        line, self._buf = self._buf.split(b'\n', 1)
        return json.loads(line.decode('utf-8', 'replace'))

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self._f.close()
            except OSError:
                pass


def to_bridge_steps(steps):
    """Engine steps (sequential) -> Longshot sequence steps, each with its own 'at' counted from the sequence's first
    controller read, so back-to-back steps abut with no gap (slurs keep sounding).
    Rests are sent too, as centred-stick steps: the bridge replies when its last step ends, so a rest left out at the
    end of a chunk would make the next chunk start early. A centred stick never overrides the player's own stick
    (the larger deflection wins unless a sequence is exclusive)."""
    out, t = [], 0
    for s in steps:
        f = int(s['frames'])
        btn = list(s.get('buttons') or [])
        ls = s.get('left_stick') or [0, 0]
        rs = s.get('right_stick')
        o = {'at': t, 'frames': f, 'lx': round(float(ls[0]), 4), 'ly': round(float(ls[1]), 4)}
        if btn:
            o['buttons'] = btn
        if rs:
            o['rx'], o['ry'] = round(float(rs[0]), 4), round(float(rs[1]), 4)
        out.append(o)
        t += f
    return out, t


class BridgeCall:
    """One running Longshot sequence: wait() returns when the game reports it over; cancel() closes the pipe, which
    lets a waited-on input go (bridge rule), so Link stops at once."""
    def __init__(self, pipe, rid, started, total_frames):
        self.pipe, self.rid, self.started, self.total, self.cancelled = pipe, rid, started, total_frames, False

    def wait(self, timeout):
        deadline = time.monotonic() + timeout
        try:
            while not self.cancelled:
                msg = self.pipe.read_line(max(0.0, deadline - time.monotonic()))
                if msg is None:
                    if self.cancelled:
                        break
                    raise BackendError('no reply from Longshot (the game closed or the sequence timed out)')
                if msg.get('id') != self.rid or 'ok' not in msg:
                    continue                                                    # events / other replies
                if not msg.get('ok'):
                    if msg.get('error') == 'cancelled':
                        return None
                    raise BackendError(f"{msg.get('error')}: {msg.get('message', '')}")
                start, end = msg.get('start'), msg.get('end')
                return {'first_present': start, 'frames': (end - start) if isinstance(start, int) and isinstance(end, int)
                        else self.total, 'elapsed_s': round(time.time() - self.started, 3)}
        finally:
            self.close()
        return None

    def cancel(self):
        self.cancelled = True
        self.close()

    def close(self):
        if self.pipe:
            self.pipe.close()


class DelayCall:
    """A chunk with nothing to press (only rests): nothing is sent; wait() just lets its time pass."""
    def __init__(self, seconds):
        self.seconds, self.started, self.cancelled = seconds, time.time(), False

    def wait(self, timeout):
        end = self.started + min(self.seconds, timeout)
        while not self.cancelled and time.time() < end:
            time.sleep(0.02)
        return None if self.cancelled else {'first_present': None, 'frames': 0,
                                            'elapsed_s': round(time.time() - self.started, 3)}

    def cancel(self):
        self.cancelled = True


class LongshotBridge:
    """Longshot's control bridge (host/control.c): newline JSON on a local named pipe, protocol 1.
    Turned on per profile with HOS_CONTROL=<name> in longshot_env.txt next to profile.json; the builder serves it."""
    id = 'longshot-bridge'
    display = 'Longshot control bridge'
    pipe_name = 'midioftime'
    launch_env = None              # Longshot is started from its own launcher; the switch lives in longshot_env.txt
    instrument = 'longshot'         # engine.INSTRUMENTS profile (stick table, breath limit)
    max_steps = 240                # the bridge queues at most 256 inputs in all (CTL_INPUTS)
    max_line = 60000               # request lines are capped at 64 KB

    def __init__(self, name=None, opener=None):
        name = name or os.environ.get('MOT_LONGSHOT_PIPE') or self.pipe_name
        self.path = name if name.startswith('\\\\.\\pipe\\') else '\\\\.\\pipe\\' + name
        self._real = opener is None
        self._open = opener or (lambda timeout: _WinPipe(self.path, timeout))
        self._id = 0
        self.fps = 60.0

    def _next_id(self):
        self._id += 1
        return self._id

    def _request(self, cmd, timeout, **args):
        p = self._open(min(timeout, 2.0))
        try:
            rid = self._next_id()
            p.write_line(dict({'id': rid, 'cmd': cmd}, **args))
            deadline = time.monotonic() + timeout
            while True:
                msg = p.read_line(max(0.0, deadline - time.monotonic()))
                if msg is None:
                    raise BackendError('no reply from Longshot')
                if msg.get('id') == rid and 'ok' in msg:
                    return msg
        finally:
            p.close()

    def probe(self):
        if os.name != 'nt' and self._real:
            return Info('offline', 'Longshot\'s control bridge is a Windows named pipe.')
        try:
            r = self._request('status', 1.5)
        except PermissionError as e:
            return Info('offline', f'Windows denied access to the Longshot control bridge: {e}. '
                        'Check that Longshot and MIDI of Time run under the same Windows account and elevation level.',
                        access_denied=True)
        except (OSError, ValueError, BackendError):
            return Info('offline', 'Longshot is not answering (is HOS_CONTROL=midioftime in longshot_env.txt?).')
        if not r.get('ok') or r.get('protocol') != 1:
            return Info('incompatible', f"Longshot answered, but not with control-bridge protocol 1 "
                                        f"(protocol {r.get('protocol')!r}). This Longshot version is not supported yet.")
        ver = str(r.get('version') or '').strip()
        _, num = parse_build('Longshot ' + ver)
        # Timing comes from the game's frame rate cap (Graphics > Game frame rate cap). The measured rate is only a
        # fallback: it is the last second's average, so a load or a hitch reads far low (6.9 fps seen right after a
        # load on 2026-12-06), and menus run uncapped.
        cap = self.frame_cap()
        measured = r.get('fps') if r.get('state') == 'play' and not r.get('stalled') else None
        if cap in (30, 60):
            self.fps = float(cap)
            fps = self.fps
        elif isinstance(measured, (int, float)) and measured >= 20:
            self.fps = 60.0 if measured > 45 else 30.0
            fps = self.fps
        else:
            fps = None
        build = f'Longshot {ver}'.strip()
        if ('Longshot', num) in VERIFIED:
            state, msg = 'verified', f'{build}: verified.'
        else:
            state, msg = 'untested', (f'{build}: experimental support (control bridge). Playback should work - please '
                                      'report results.')
        if r.get('state') != 'play':
            msg += ' Load your save and take out the Ocarina before pressing Play.'
        return Info(state, msg, 'Longshot', num, fps, None, f'Longshot v{num}' if num else build)

    def start_sequence(self, steps, controller='player1'):
        bsteps, total = to_bridge_steps(steps)
        if len(bsteps) > self.max_steps:
            raise BackendError(f'too many inputs in one request ({len(bsteps)} > {self.max_steps})')
        if not bsteps:
            return DelayCall(0)
        rid = self._next_id()
        req = {'id': rid, 'cmd': 'sequence', 'steps': bsteps, 'units': 'frames',
               'timeout': round(30 + total / 10.0, 1)}
        if len(json.dumps(req, separators=(',', ':'))) > self.max_line:
            raise BackendError('request too large for the bridge (64 KB line limit)')
        p = self._open(5.0)
        started = time.time()
        p.write_line(req)
        return BridgeCall(p, rid, started, total)

    def release(self):
        try:
            self._request('release', 3, all=False)
        except (OSError, ValueError, BackendError):
            pass

    # ---- setup check (read-only: no input is sent) ----
    NOTE_ROWS = ('l', 'r', 'a', 'y', 'x')
    _ROW_NAMES = {'l': 'Ocarina note (L)', 'r': 'Ocarina note (R)', 'a': 'Ocarina note (A)',
                  'y': 'Ocarina note (Y)', 'x': 'Ocarina note (X)'}

    def frame_cap(self, max_age=30.0):
        """The game's frame rate cap as a number (30, 60, ...), 0 for Uncapped, None when it cannot be read.
        Read from the 'Game frame rate cap' row (and 'Custom frame rate cap' when that is chosen). Cached."""
        now = time.monotonic()
        cached = getattr(self, '_cap', None)
        if cached and now - cached[0] < max_age:
            return cached[1]
        cap = None
        try:
            r = self._request('option_get', 6)
            rows = r.get('options') if r.get('ok') else None
            if isinstance(rows, list):
                by_name = {str(o.get('name', '')).strip().lower(): o for o in rows if isinstance(o, dict)}
                row = by_name.get('game frame rate cap')
                text = str((row or {}).get('text') or '')
                if text.lower().startswith('custom'):
                    text = str((by_name.get('custom frame rate cap') or {}).get('text') or '')
                if row is not None:
                    digits = ''.join(ch for ch in text.split()[0] if ch.isdigit()) if text.split() else ''
                    cap = int(digits) if digits else 0          # 0: Uncapped
        except (OSError, ValueError, BackendError):
            cap = None
        self._cap = (now, cap)
        return cap

    def preflight(self, max_age=30.0):
        """Longshot settings that would stop the app's notes, as plain-language fixes (empty list: all good).
        Cached for max_age seconds. Checks:
          - Controls > Ocarina controls must be Switch 2 (N64 / GameCube drops the note buttons the app sends);
          - the five Ocarina note rows must be unbound: a bound row removes that game button from all input,
            the app's included (host/nn_hid.c oc_pad_word, Longshot v4.0.0).
        The game's own Options > Swap Ocarina-Playing Controls = Classic cannot be read here (it is in the game's
        save); the app's setup text asks for it."""
        now = time.monotonic()
        cached = getattr(self, '_pf', None)
        if cached and now - cached[0] < max_age:
            return cached[1]
        issues = []
        try:
            r = self._request('option_get', 6, name='ocarina_controls')
            opt = r.get('option') if r.get('ok') else None
            if isinstance(opt, dict) and opt.get('value') not in (0, None):
                issues.append('Longshot menu (F1) > Controls > Ocarina controls is set to '
                              f"{opt.get('text') or 'N64 / GameCube'}. Set it to Switch 2.")
        except (OSError, ValueError, BackendError):
            pass
        cap = self.frame_cap(max_age)
        if cap is not None and cap not in (30, 60):
            issues.append(f'Longshot menu (F1) > Graphics > Game frame rate cap is {cap or "Uncapped"}. Set it to 60 (the '
                          'default): MIDI of Time times notes in game frames at 30 or 60 FPS.')
        bound = self._bound_note_rows()
        if bound:
            issues.append('Longshot menu (F1) > Controls > Controller: set '
                          + ', '.join(self._ROW_NAMES[k] for k in bound)
                          + ' to None (both columns). A bound note row blocks the notes MIDI of Time plays.')
        self._pf = (now, issues)
        return issues

    def _bound_note_rows(self):
        """Note rows with a pad button or a key, read from the profile's settings.toml (found through 'saves')."""
        try:
            r = self._request('saves', 6)
        except (OSError, ValueError, BackendError):
            return []
        path = r.get('path') if r.get('ok') else None
        if not path:
            return []
        from pathlib import Path
        p = Path(path)
        # .../profiles/<id>/saves/save/<user> -> .../profiles/<id>/settings/settings.toml
        cands = [q / 'settings' / 'settings.toml' for q in list(p.parents)[:4]]
        toml = next((c for c in cands if c.is_file()), None)
        if not toml:
            return []
        return bound_note_rows(toml.read_text(encoding='utf-8', errors='replace'))


def bound_note_rows(settings_toml):
    """Which Ocarina note rows (l r a y x) are bound in a Longshot settings.toml: pad_note_<k> other than -1, or
    key_note_<k> other than "0,0". Absent lines are unbound (defaults)."""
    vals = {}
    for line in settings_toml.splitlines():
        line = line.split('#', 1)[0].strip()
        if '=' in line:
            k, v = (s.strip() for s in line.split('=', 1))
            if k.startswith(('pad_note_', 'key_note_')):
                vals[k] = v.strip('"\'')
    out = []
    for k in LongshotBridge.NOTE_ROWS:
        pad, key = vals.get(f'pad_note_{k}', '-1'), vals.get(f'key_note_{k}', '0,0')
        if pad not in ('-1', '') or key not in ('0,0', ''):
            out.append(k)
    return out


def parse_build(build):
    """'Fritchii v5.8.4 ' -> ('Fritchii', '5.8.4')."""
    parts = build.replace('-', ' ').split()
    name = parts[0] if parts else ''
    ver = next((p.lstrip('vV') for p in parts[1:] if p.lstrip('vV')[:1].isdigit()), '')
    return name, ver


BACKENDS = [NX2DebugServer(), LongshotBridge()]


def detect():
    """Return the first answering backend, or the most informative failed probe."""
    first = None
    for b in BACKENDS:
        info = b.probe()
        if info.state != 'offline':
            return b, info
        if first is None or (info.access_denied and not first[1].access_denied):
            first = b, info
    return first
