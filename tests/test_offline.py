"""Offline tests for MIDI of Time (no emulator needed). Run: python tests/test_offline.py"""
import json, os, socket, struct, sys, tempfile, threading, time, types, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from midi_of_time import engine as P, smart as S, remote as R

ok = fail = 0
def check(name, cond, info=''):
    global ok, fail
    if cond: ok += 1; print(f'PASS  {name}')
    else: fail += 1; print(f'FAIL  {name}  {info}')

# 1. demo MIDI parses and arranges at 30 and 60 FPS
div, tempos, tracks = P.parse_midi(P.make_demo(), 'demo')
check('demo parses', len(tracks) == 1 and len(tracks[0]['notes']) == 54)
def arrange(fps):
    a = types.SimpleNamespace(tune='tuned', legato='auto', vibrato=0, vib_rate=5, bend_range=2, speed=1)
    t2s = P.tick_to_sec(div, tempos); tr = tracks[0]
    mel = [(t2s(s), t2s(c), t2s(e), p, ch) for s, c, e, p, ch in P.skyline(tr['notes'])]
    first = mel[0][0]; pitches, _ = S.phrase_fit(mel, 72, 88)
    notes = [(round((s - first) * fps), round((c - first) * fps), k + 1 < len(mel) and e >= mel[k + 1][0] - .02, q, ch)
             for k, ((s, c, e, _, ch), q) in enumerate(zip(mel, pitches))]
    bend = P.Curve([(t2s(t), c, v) for t, c, v in tr['bends']], 0); mod = P.Curve([(t2s(t), c, v) for t, c, v in tr['mods']], 0)
    return P.build_steps(notes, fps, a, bend, mod, lambda f: first + f / fps)
s30, st30, t30 = arrange(30); s60, st60, t60 = arrange(60)
check('30 FPS steps valid', all(1 <= x['frames'] <= 300 for x in s30) and t30 > 500)
check('60 FPS is twice the frames', abs(t60 / t30 - 2) < 0.02, f'{t30} vs {t60}')
valid = {'A', 'B', 'X', 'Y', 'L', 'R', 'ZL'}
check('only Ocarina buttons used', all(set(x['buttons']) <= valid for x in s30))
check('sticks in range', all(-1 <= x['left_stick'][1] <= 1 and x['left_stick'][0] == 0 for x in s30))
# breath: no held run longer than the breath limit
run = longest = 0
for x in s30:
    run = run + x['frames'] if x['buttons'] else 0; longest = max(longest, run)
check('no continuous hold beyond 6.3 s', longest <= 189, longest)

# 2. every MIDI pitch C5-E6 maps to a reachable fingering within 25 cents (tuned mode)
worst = 0
for m in range(72, 89):
    fb, fm, fc = P.choose_fingering(m * 100 + 24, m * 100 + 24, m * 100 + 24, None, False, True)
    y = P.cents_to_y(m * 100 + 24 - fc)
    i = min(range(len(P.CAL_Y) - 1), key=lambda k: abs(P.CAL_Y[k] - y))
    worst = max(worst, abs((m * 100 + 24 - fc) - (P.CAL_C[0] if y <= -1 else P.CAL_C[-1] if y >= 1 else (m * 100 + 24 - fc))))
check('all notes C5-E6 reachable', worst <= 25, worst)

# 3. smart follow on a two-part MIDI where the tune moves from part 1 to part 2
def vl(v):
    o = [v & 0x7f]; v >>= 7
    while v: o.insert(0, (v & 0x7f) | 0x80); v >>= 7
    return bytes(o)
def trk(name, evs):
    b = vl(0) + b'\xff\x03' + vl(len(name)) + name.encode(); last = 0
    for t, m in sorted(evs): b += vl(t - last) + m; last = t
    b += vl(0) + b'\xff\x2f\x00'; return b'MTrk' + struct.pack('>I', len(b)) + b
def notes(ch, ps, t0, step=240):
    ev = []; t = t0
    for p in ps: ev += [(t, bytes([0x90 | ch, p, 90])), (t + step - 10, bytes([0x80 | ch, p, 0]))]; t += step
    return ev
lead = notes(0, [74, 76, 77, 79, 81, 79, 77, 76] * 8, 0)                 # 0-16 s
lead2 = notes(1, [81, 83, 84, 86, 84, 83, 81, 79] * 8, 15360)            # 16-32 s, other part
pad = notes(2, [50] * 32, 0, 960)
mid = b'MThd' + struct.pack('>IHHh', 6, 1, 3, 480) + trk('Flute', lead) + trk('Violin', lead2) + trk('Bass pad', pad)
div2, tem2, tr2 = P.parse_midi(mid, 't'); t2s = P.tick_to_sec(div2, tem2)
line, segs = S.follow_melody(tr2, t2s, P.skyline, 0)
ks = [k for _, k in segs]
check('smart follows tune to the second part', ks[0] == 0 and 1 in ks and 2 not in ks, segs)

# 4. remote: PIN required, lockout after 5 wrong tries
class Fake:
    remote_q = __import__('queue').Queue()
    def remote_state(self): return {'status': 'ok'}
    def remote_songs(self): return {'rev': '1', 'all': [], 'fav': [], 'recent': []}
    def remote_search(self, q): return []
    def remote_call(self, n, d): return {'ok': True}
f = Fake(); port = 18999; R.serve(f, port, '123456')
def drain():
    while True:
        try: f.remote_q.get(timeout=0.1)()
        except Exception: pass
threading.Thread(target=drain, daemon=True).start()
def get(p):
    try: return urllib.request.urlopen(f'http://127.0.0.1:{port}{p}', timeout=3).status
    except urllib.error.HTTPError as e: return e.code
check('page served without PIN', get('/') == 200)
check('API refuses wrong PIN', get('/api/state?k=000000') == 403)
check('API accepts right PIN', get('/api/state?k=123456') == 200)
for _ in range(5): get('/api/state?k=999999')
check('locked out after repeated wrong PINs', get('/api/state?k=123456') == 403)

# 5. engine send() fails cleanly when no emulator is listening
try:
    P.HOST, P.PORT = '127.0.0.1', 1   # nothing listens here
    P.send([{'buttons': [], 'left_stick': [0, 0], 'frames': 1}], 2)
    check('no-emulator connection error raised', False)
except OSError:
    check('no-emulator connection error raised', True)


# 6. connection layer: compatibility verdicts against fake debug servers
from midi_of_time import backends as B
def fake_server(port, handler):
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); srv.bind(('127.0.0.1', port)); srv.listen(8)
    def loop():
        while True:
            c, _ = srv.accept(); line = b''
            while not line.endswith(b'\n'):
                d = c.recv(65536)
                if not d: break
                line += d
            try: c.sendall((json.dumps(handler(json.loads(line))) + '\n').encode())
            except Exception: pass
            c.close()
    threading.Thread(target=loop, daemon=True).start()
def fritchii(build):
    def h(req):
        if req['method'] == 'status':
            return {'id': req['id'], 'result': {'build': build, 'fps': 29.9, 'program_id': '0400486024DEC000'}}
        if req['method'] == 'input_sequence':
            n = len(req['params']['steps'])
            if not 1 <= n <= 1000: return {'id': req['id'], 'error': 'steps must be an array of 1 to 1000'}
            return {'id': req['id'], 'result': {'frames': sum(s['frames'] for s in req['params']['steps']), 'first_present': 1, 'elapsed_s': 0.1}}
        return {'id': req['id'], 'error': 'unknown method'}
    return h
cases = [(19101, fritchii('Fritchii v5.8.4 '), 'verified'), (19102, fritchii('Fritchii v6.0 '), 'untested'), (19106, fritchii('Fritchii v6.1 '), 'verified'),
         (19103, fritchii('Lichii build-177'), 'untested'),
         (19104, lambda r: {'id': r['id'], 'error': 'unknown method'}, 'incompatible'),
         (19105, lambda r: ({'id': r['id'], 'result': {'build': 'X 1.0'}} if r['method'] == 'status' else {'id': r['id'], 'error': 'unknown method'}), 'incompatible')]
for port, h, want in cases:
    fake_server(port, h)
for port, h, want in cases:
    info = B.NX2DebugServer(port=port).probe()
    check(f'backend verdict {want} (port {port})', info.state == want, f'{info.state}: {info.message}')
check('backend verdict offline', B.NX2DebugServer(port=19199).probe().state == 'offline')
call = B.NX2DebugServer(port=19101).start_sequence([{'buttons': ['A'], 'left_stick': [0, 0], 'frames': 5}])
check('sequence round trip', call.wait(5)['frames'] == 5)
try:
    B.NX2DebugServer(port=19101).start_sequence([{'buttons': [], 'left_stick': [0, 0], 'frames': 1}] * 1001); check('step limit enforced', False)
except B.BackendError:
    check('step limit enforced', True)

# 9. controller kill switch and D-pad shortcuts (fake XInput)
from midi_of_time import padwatch as W
pad = {'v': (0x0004, 0, 0, 0, 0)}                 # D-pad left already held when the song starts
W._read = lambda: {0: pad['v']}
hits = []; w = W.Watch(hits.append); time.sleep(.05)
check('kill switch ignores a D-pad press held at start', w.ok and not hits)
pad['v'] = (0x0001 | 0x0002 | 0x1000 | 0x2000 | 0x0100 | 0x0200 | 0x0010, 255, 255, 30000, -30000); time.sleep(.06)
check('kill switch ignores up/down, face buttons, bumpers, triggers, sticks', not hits, hits)
pad['v'] = (0, 0, 0, 0, 0); time.sleep(.03); pad['v'] = (0x0008, 0, 0, 0, 0); time.sleep(.06)
check('kill switch trips on D-pad right', hits == ['D-pad left/right'], hits)
pad['v'] = (0, 0, 0, 0, 0); hits.clear(); w = W.Watch(hits.append); time.sleep(.03); pad['v'] = (0x0004, 0, 0, 0, 0); time.sleep(.06)
check('kill switch trips on D-pad left', hits == ['D-pad left/right'], hits)
keys = []; pad['v'] = (0, 0, 0, 0, 0); sc = W.Shortcuts(keys.append); time.sleep(.05)
for v in (0x0001, 0x0001, 0, 0x0002, 0, 0x0004): pad['v'] = (v, 0, 0, 0, 0); time.sleep(.05)
sc.stop(); check('D-pad shortcuts fire once per press', keys == ['up', 'down', 'left'], keys)
W._read = lambda: {}
check('no XInput controller: kill switch reports off', not W.Watch(lambda x: 0).ok)

# 10. resume continues from the paused note, not the start of the piece
import importlib.util as _iu, re as _re
_src = (ROOT / 'src' / 'midi_of_time' / 'app.py').read_text(encoding='utf-8')
_ns = {'CHUNK_MIN_FRAMES': 240, 'BACKEND': B.LongshotBridge()}
for _fn in ('resume_chunks', 'split_chunks'):
    exec(_re.search(r'^def %s\(.*?(?=^\S)' % _fn, _src, _re.S | _re.M).group(0), _ns)
_steps = [{'buttons': ['A'] if i % 2 == 0 else [], 'frames': 30} for i in range(40)]
_c = _ns['resume_chunks'](_steps, 605)
check('resume starts at the note playing when paused', _c[0][0] == 600 and _c[0][1][0] is _steps[20], _c[0][0])
check('resume keeps the rest of the song', sum(x['frames'] for _, part in _c for x in part) == 600)

# 11. smart breathing: never more than BREATH frames without a real (>= 4-frame) breath; timing unchanged
_a = types.SimpleNamespace(tune='tuned', legato='auto', vibrato=0, vib_rate=5, bend_range=2, speed=1)
_z = lambda ch, t: 0
for _name, _notes in (('staccato', [(i * 6, i * 6 + 5, False, 74 + (i % 5) * 2, 0) for i in range(150)]),
                      ('slur chain', [(i * 10, i * 10 + 10, True, 74 + (i % 4) * 3, 0) for i in range(90)]),
                      ('20 s note', [(0, 600, False, 81, 0)])):
    _steps, _st, _total = P.build_steps(_notes, 30, _a, _z, _z, lambda f: f / 30)
    _worst = _r = 0
    for _s in _steps:
        if not _s['buttons'] and _s['frames'] >= 4: _r = 0
        else: _r += _s['frames']; _worst = max(_worst, _r)
    check(f'breathing: {_name} never runs out of breath', _worst <= P.BREATH, _worst)
    check(f'breathing: {_name} keeps song timing', sum(_s['frames'] for _s in _steps) == _total and all(_s['frames'] > 0 for _s in _steps))

# 12. fast slurred runs (2026-11-18, Bloody Tears): every note is too short to lend a whole breath, so breaths must be
#     borrowed from several notes. Checked at 30 and 60 FPS (breath limits scale with the game's frame rate).
for _fps in (30, 60):
    _k = _fps // 30
    _fast = [(i * 4 * _k, i * 4 * _k + 4 * _k, True, 74 + (i % 5) * 2, 0) for i in range(600)]   # ~80 s of 0.13 s notes, no gaps
    _steps, _st, _total = P.build_steps(_fast, _fps, _a, _z, _z, lambda f: f / _fps)
    _br, _lim = max(4, round(4 * _fps / 30)), int(P.BREATH * _fps / 30)
    _worst = _r = 0
    for _s in _steps:
        if not _s['buttons'] and _s['frames'] >= _br: _r = 0
        else: _r += _s['frames']; _worst = max(_worst, _r)
    check(f'breathing: fast slur run at {_fps} FPS never runs out of breath', _worst <= _lim, f'{_worst} > {_lim} frames')
    check(f'breathing: fast slur run at {_fps} FPS keeps song timing', sum(_s['frames'] for _s in _steps) == _total and all(_s['frames'] > 0 for _s in _steps))

# 13. Longshot control bridge backend (offline, fake pipe answering as Longshot v4.0.0's host/control.c does)
from midi_of_time import backends as B

_bs, _tot = B.to_bridge_steps([{'buttons': ['A'], 'left_stick': [0, 0.5], 'frames': 10},
                               {'buttons': [], 'left_stick': [0, 0], 'frames': 2},
                               {'buttons': ['B', 'ZL'], 'left_stick': [0, -0.25], 'frames': 7}])
check('bridge steps: every step kept (rests as centred sticks), at counts from the start',
      _tot == 19 and [(x['at'], x['frames'], x.get('buttons')) for x in _bs] == [(0, 10, ['A']), (10, 2, None), (12, 7, ['B', 'ZL'])], _bs)
check('bridge steps: a rest presses nothing and centres the stick', 'buttons' not in _bs[1] and _bs[1]['lx'] == 0 and _bs[1]['ly'] == 0)
check('bridge steps: stick y kept as -1..1', _bs[0]['ly'] == 0.5 and _bs[2]['ly'] == -0.25)
_tail, _tt = B.to_bridge_steps([{'buttons': ['A'], 'left_stick': [0, 0], 'frames': 5}, {'buttons': [], 'left_stick': [0, 0], 'frames': 30}])
check('bridge steps: a trailing rest is part of the sequence (chunk timing)', max(x['at'] + x['frames'] for x in _tail) == _tt == 35)
check('bridge steps: back-to-back notes abut (slur, no gap)',
      [x['at'] for x in B.to_bridge_steps([{'buttons': ['A'], 'left_stick': [0, 0], 'frames': 5},
                                          {'buttons': ['A'], 'left_stick': [0, .3], 'frames': 5}])[0]] == [0, 5])
_bs60, _ = B.to_bridge_steps(s60)
check('bridge steps: demo at 60 FPS only uses names the bridge knows',
      all(set(x.get('buttons', [])) <= {'A', 'B', 'X', 'Y', 'L', 'R', 'ZL', 'ZR'} for x in _bs60))

class _FakePipe:
    """Answers status and sequence like the bridge; records what was sent."""
    sent = []
    def __init__(self, state='play', fps=59.9, version='v4.0.0', fail=None):
        self.out, self.closed, self.state, self.fps, self.version, self.fail = [], False, state, fps, version, fail
    def write_line(self, obj):
        _FakePipe.sent.append(obj)
        if obj['cmd'] == 'status':
            self.out.append({'id': obj['id'], 'ok': True, 'frame': 5000, 'protocol': 1, 'fps': self.fps,
                             'state': self.state, 'version': self.version})
        elif obj['cmd'] == 'sequence':
            if self.fail:
                self.out.append({'id': obj['id'], 'ok': False, 'frame': 5001, 'error': self.fail, 'message': 'x'})
            else:
                n = max(x['at'] + x['frames'] for x in obj['steps'])
                self.out.append({'event': 'present', 'frame': 5002})            # an event line must be skipped
                self.out.append({'id': obj['id'], 'ok': True, 'frame': 5001 + n, 'start': 5001, 'end': 5001 + n})
        elif obj['cmd'] == 'release':
            self.out.append({'id': obj['id'], 'ok': True, 'frame': 5000, 'released': 0, 'all': False})
    def read_line(self, timeout):
        return None if self.closed or not self.out else self.out.pop(0)
    def close(self):
        self.closed = True

_lb = B.LongshotBridge(opener=lambda t: _FakePipe())
_info = _lb.probe()
check('longshot probe: usable, untested until verified', _info.usable and _info.state == 'untested' and _info.emulator == 'Longshot'
      and _info.version == '4.0.0', vars(_info))
_lb_menu = B.LongshotBridge(opener=lambda t: _FakePipe(state='menu', fps=120))
check('longshot probe: menu fps (uncapped) is not taken as the game rate', _lb_menu.probe().fps is None)
_call = _lb.start_sequence(s60[:200])
_res = _call.wait(5)
check('longshot sequence: reply mapped to first_present/frames',
      _res and _res['first_present'] == 5001 and _res['frames'] == sum(x['frames'] for x in s60[:200]) and
      _FakePipe.sent[-1]['cmd'] == 'sequence' and _FakePipe.sent[-1]['units'] == 'frames', _res)
check('longshot sequence: request under the 64 KB line limit',
      len(json.dumps(_FakePipe.sent[-1], separators=(',', ':'))) < 60000)
_toomany = [{'buttons': ['A'], 'left_stick': [0, 0], 'frames': 2}, {'buttons': [], 'left_stick': [0, 0], 'frames': 1}] * 250
try:
    _lb.start_sequence(_toomany); check('longshot: refuses more than 240 inputs', False)
except B.BackendError:
    check('longshot: refuses more than 240 inputs', True)
_rest = _lb.start_sequence([{'buttons': [], 'left_stick': [0, 0], 'frames': 6}])
check('longshot: a rest-only chunk is still timed by the game', _rest.wait(2)['frames'] == 6)
try:
    B.LongshotBridge(opener=lambda t: _FakePipe(fail='busy')).start_sequence(s60[:50]).wait(2)
    check('longshot: bridge errors surface as BackendError', False)
except B.BackendError:
    check('longshot: bridge errors surface as BackendError', True)
_c = B.LongshotBridge(opener=lambda t: _FakePipe()).start_sequence(s60[:50]); _c.cancel()
check('longshot: cancel closes the pipe (bridge lets the input go)', _c.pipe.closed and _c.wait(1) is None)
_nx = B.NX2DebugServer(port=1)   # nothing listens: offline, so detect() falls through to the next backend
_saved = B.BACKENDS[:]
B.BACKENDS[:] = [_nx, _lb]
_b, _i = B.detect()
check('detect: picks Longshot when only Longshot answers', _b is _lb and _i.emulator == 'Longshot')
B.BACKENDS[:] = _saved

# 14. Longshot setup check (read-only): Ocarina controls row and bound note rows
_toml_clean = '[lines]\npad_a = 0\nkey_a = "69,0"\npad_note_l = -1\nkey_note_l = "0,0"\npad_note_r = -1\nkey_note_r = "0,0"\n'
_toml_bound = _toml_clean.replace('pad_note_r = -1', 'pad_note_r = 5') + 'key_note_x = "88,0"\n'
check('note rows: unbound file is clean', B.bound_note_rows(_toml_clean) == [])
check('note rows: a pad or key binding is found', B.bound_note_rows(_toml_bound) == ['r', 'x'], B.bound_note_rows(_toml_bound))
check('note rows: absent lines count as unbound', B.bound_note_rows('[system/graphics]\nfoo = 1\n') == [])
_prof = Path(tempfile.mkdtemp()) / 'profiles' / 'default'
(_prof / 'settings').mkdir(parents=True); (_prof / 'saves' / 'save' / 'u1').mkdir(parents=True)
class _SetupPipe(_FakePipe):
    def __init__(self, ocarina=0, toml=_toml_clean, cap='60', custom='45 FPS', **kw):
        super().__init__(**kw); self.ocarina, self.cap, self.custom = ocarina, cap, custom
        (_prof / 'settings' / 'settings.toml').write_text(toml)
    def write_line(self, obj):
        if obj['cmd'] == 'option_get' and 'name' not in obj:
            self.out.append({'id': obj['id'], 'ok': True, 'frame': 1, 'options': [
                {'key': 'ocarina_controls', 'name': 'Ocarina controls', 'value': self.ocarina},
                {'key': 'fps_cap', 'name': 'Game frame rate cap', 'value': 7, 'text': self.cap},
                {'key': 'fps_cap_custom', 'name': 'Custom frame rate cap', 'value': 45, 'text': self.custom}]})
        elif obj['cmd'] == 'option_get':
            self.out.append({'id': obj['id'], 'ok': True, 'frame': 1, 'option': {'key': 'ocarina_controls',
                             'value': self.ocarina, 'text': ['Switch 2', 'N64 / GameCube'][self.ocarina]}})
        elif obj['cmd'] == 'saves':
            self.out.append({'id': obj['id'], 'ok': True, 'frame': 1, 'path': str(_prof / 'saves' / 'save' / 'u1')})
        else:
            super().write_line(obj)
check('setup check: good setup has no issues', B.LongshotBridge(opener=lambda t: _SetupPipe()).preflight() == [])
_iss = B.LongshotBridge(opener=lambda t: _SetupPipe(ocarina=1, toml=_toml_bound)).preflight()
check('setup check: N64 ocarina controls and bound rows are both reported',
      len(_iss) == 2 and 'Switch 2' in _iss[0] and 'Ocarina note (R)' in _iss[1] and 'Ocarina note (X)' in _iss[1], _iss)
check('frame cap: 60 read from the Game frame rate cap row', B.LongshotBridge(opener=lambda t: _SetupPipe()).frame_cap() == 60)
check('frame cap: Uncapped reads 0, Custom reads its own row',
      B.LongshotBridge(opener=lambda t: _SetupPipe(cap='Uncapped')).frame_cap() == 0 and
      B.LongshotBridge(opener=lambda t: _SetupPipe(cap='Custom', custom='45 FPS')).frame_cap() == 45)
_iss = B.LongshotBridge(opener=lambda t: _SetupPipe(cap='120')).preflight()
check('setup check: a 120 cap is reported', len(_iss) == 1 and 'Game frame rate cap is 120' in _iss[0], _iss)
_iss = B.LongshotBridge(opener=lambda t: _SetupPipe(cap='Uncapped')).preflight()
check('setup check: Uncapped is reported', len(_iss) == 1 and 'Uncapped' in _iss[0], _iss)
check('setup check: a 30 cap is fine', B.LongshotBridge(opener=lambda t: _SetupPipe(cap='30')).preflight() == [])
_slow = B.LongshotBridge(opener=lambda t: _SetupPipe(fps=6.9))
check('timing: a hitch right after a load (6.9 fps) still gives 60 from the cap', _slow.probe().fps == 60.0 and _slow.fps == 60.0)
_c30 = B.LongshotBridge(opener=lambda t: _SetupPipe(cap='30', fps=58))
check('timing: the cap wins over the measured rate', _c30.probe().fps == 30.0)
_nocap = B.LongshotBridge(opener=lambda t: _FakePipe(fps=6.9))
check('timing: no cap readable and an implausible rate: no rate claimed', _nocap.probe().fps is None and _nocap.fps == 60.0)
class _NoSetupPipe(_FakePipe):
    def write_line(self, obj):
        if obj['cmd'] in ('option_get', 'saves'):
            self.out.append({'id': obj['id'], 'ok': False, 'frame': 1, 'error': 'unavailable', 'message': 'x'})
        else:
            super().write_line(obj)
check('setup check: unavailable answers never block (no issues claimed)',
      B.LongshotBridge(opener=lambda t: _NoSetupPipe()).preflight() == [])

# 15. Instrument profiles (measured 2026-12-06): Longshot's linear stick and shorter breath
from midi_of_time import engine as _E
check('instrument: Fritchii is the default profile', _E.INSTRUMENT == 'fritchii' and _E.cents_to_y(88) == 0.5)
check('instrument: switching to Longshot reports a change', _E.set_instrument('longshot') is True)
check('instrument: Longshot stick is linear (+100c -> y 0.5, -100c -> -0.5)', _E.cents_to_y(100) == 0.5 and _E.cents_to_y(-100) == -0.5)
check('instrument: Longshot breath limit 5.6 s (sound dies at 6.05 s)', abs(_E.BREATH_S - 5.6) < 1e-9)
check('instrument: same profile again is no change', _E.set_instrument('longshot') is False)
check('instrument: unknown profile is ignored', _E.set_instrument('nope') is False and _E.INSTRUMENT == 'longshot')
_E.set_instrument('fritchii')
check('instrument: back to Fritchii restores its table', _E.cents_to_y(88) == 0.5 and abs(_E.BREATH_S - 6.3) < 1e-9)
check('instrument: backends name their profile', B.LongshotBridge.instrument == 'longshot' and B.NX2DebugServer.instrument == 'fritchii')

# 16. The shipped desktop app binds only the Longshot bridge and keeps safe defaults.
from midi_of_time import app as A
check('desktop: Longshot is the sole playback backend', isinstance(A.BACKEND, B.LongshotBridge))
check('desktop: launch fields are absent from first-run defaults', not {'emulator', 'game'} & A.DEFAULT_STATE.keys())
check('desktop: phone remote and autoplay default to off', not A.DEFAULT_STATE['remote'] and not A.DEFAULT_STATE['auto_next'])
chunks = A.split_chunks([{'buttons': ['A'], 'frames': 1}] * 251)
check('desktop: dense phrases obey the Longshot sequence limit', [len(steps) for _, steps in chunks] == [240, 11])

# A stale Everything installation must not hide files from the built-in search.
from unittest.mock import patch
with tempfile.TemporaryDirectory() as temp:
    midi = Path(temp) / 'Only fixture.kar'
    midi.write_bytes(P.make_demo())
    shell = types.SimpleNamespace(state={'library': temp}, _dedupe=A.App._dedupe)
    with patch.object(A, 'find_everything', return_value='es.exe'), patch.object(A.subprocess, 'run') as run:
        run.return_value = types.SimpleNamespace(returncode=8, stdout='')
        check('search: Everything IPC failure falls back to local MIDI files',
              A.App.library_search(shell, 'only fixture') == ([midi], None))
        run.side_effect = A.subprocess.TimeoutExpired('es.exe', 20)
        check('search: Everything timeout falls back to local MIDI files',
              A.App.library_search(shell, 'only fixture') == ([midi], None))
        run.side_effect = None
        run.return_value = types.SimpleNamespace(returncode=0, stdout='')
        check('search: successful zero hits are not replaced by a full scan',
              A.App.library_search(shell, 'only fixture') == ([], None))

# Start at uses timestamps in the full MIDI while playback stays frame-relative.
timeline_song = {
    'div': 480, 'tempos': [(0, 500000)],
    'tracks': [{'notes': [(0, 960, 74, 0), (29760, 58560, 77, 0)], 'bends': [], 'mods': []}],
}
timeline_opts = {'track': 0, 'tune': 'tuned', 'legato': 'auto', 'vibrato': 0, 'speed': 1,
                 'transpose': None, 'start': 0, 'mode': 'part'}
full = A.arrange(timeline_song, timeline_opts)[-1]
_, frames, _, _, seek = A.arrange(timeline_song, dict(timeline_opts, start=30))
check('timeline: Start at keeps the full track duration and the requested seek point',
      full.duration == seek.duration == 61 and seek.start == 30 and seek.first_note == 31)
check('timeline: frame zero plays the next note and completion reaches the full duration',
      seek.position(0) == 31 and seek.position(frames) == 61 and seek.position(frames + 100) == 61)
_, fast_frames, _, _, fast = A.arrange(timeline_song, dict(timeline_opts, start=30, speed=2))
check('timeline: speed changes playback frames without changing MIDI timestamps',
      fast.duration == 61 and fast_frames < frames and fast.position(fast_frames) == 61 and fast.position(60) == 33)
labels = []
class TimelineLabel:
    def config(self, *, text):
        labels.append(text)
timeline_ui = types.SimpleNamespace(timeline=seek, progress={}, time_lbl=TimelineLabel())
A.App.set_progress(timeline_ui, seek.start)
check('timeline: seek updates both the display and the proportional bar',
      labels[-1] == '0:30 / 1:01' and abs(timeline_ui.progress['value'] - 1000 * 30 / 61) < .01)
A.App.set_progress(timeline_ui, seek.position(600))
check('timeline: playback elapsed frames map to the original MIDI position',
      labels[-1] == '0:41 / 1:01' and timeline_ui.midi_position == 41)

# Click-to-jump shares resume_chunks without treating a click as a paused performance.
class TestControl(dict):
    def config(self, **values):
        self.update(values)

    def winfo_width(self):
        return 610

class SeekPlayer:
    on_seek = A.App.on_seek
    update_buttons = A.App.update_buttons
    set_progress = A.App.set_progress
    on_stop = A.App.on_stop
    pad_key = A.App.pad_key
    on_play = A.App.on_play

    def __init__(self):
        self.timeline = seek
        self.prepared = ([{'buttons': ['A'], 'frames': 60}, {'buttons': ['B'], 'frames': 1740}], 1800)
        self.play = self.seek_frame = self.paused_at = self.pause_frame = None
        self.play_btn, self.pause_btn, self.stop_btn = (TestControl() for _ in range(3))
        self.progress, self.time_lbl = TestControl(), TestControl()
        self.song, self.state = {'path': 'fixture.mid'}, {'recent': []}
        self.connected = True
        self.events = []

    def say(self, message):
        self.events.append(message)

    def cancel_autoplay(self):
        self.events.append('cancel autoplay')

    def on_pause(self):
        self.events.append('pause')

    def set_status(self, *args):
        pass

player = SeekPlayer()
player.on_seek(types.SimpleNamespace(x=325))
check('seek: clicking selects an original MIDI timestamp without starting playback',
      player.seek_frame == 90 and player.play is None and player.play_btn['text'] == '▶  PLAY FROM 0:32')
check('seek: Pause is disabled and Stop is enabled for a queued jump',
      player.pause_btn['state'] == 'disabled' and player.stop_btn['state'] == 'normal')
player.pad_key('up')
check('seek: D-pad up cannot start playback from a jump',
      player.play is None and player.seek_frame == 90 and 'press Play' in player.events[-1] and 'pause' not in player.events)
player.paused_at, player.pause_frame = 0, 900
player.on_seek(types.SimpleNamespace(x=330))
check('seek: clicking while paused replaces the resume point with a manual jump',
      player.paused_at is None and player.pause_frame is None and player.seek_frame == 120)
with patch.object(A, 'Playback') as playback, patch.object(A, 'save_state'):
    player.on_play()
    check('seek: pressing Play starts at the earlier note boundary with resume_chunks',
          playback.call_args.args[0][0][0] == 60 and player.seek_frame is None)
    player.on_seek(types.SimpleNamespace(x=600))
    check('seek: clicking during playback only prompts for pause',
          player.events[-1].startswith('Pause first') and player.seek_frame is None)
player.play = None
player.on_seek(types.SimpleNamespace(x=0))
check('seek: clicking before Advanced Start at clamps to the first prepared frame', player.seek_frame == 0)
player.on_seek(types.SimpleNamespace(x=610))
check('seek: clicking the end selects the last source frame, not the tail padding', player.seek_frame == 1799)
with patch.object(A, 'release_all'):
    player.on_stop()
check('seek: Stop clears the jump and restores the configured start',
      player.seek_frame is None and player.time_lbl['text'] == '0:30 / 1:01' and player.play_btn['text'] == '▶  PLAY')

print(f'\n{ok} passed, {fail} failed')
sys.exit(1 if fail else 0)
