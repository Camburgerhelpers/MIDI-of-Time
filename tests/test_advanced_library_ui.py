"""Desktop widget regressions. Run with Tcl/Tk: python tests/test_advanced_library_ui.py."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from midi_of_time import app as A


def midi_fixture(notes=12):
    tracks = []
    for channel, name in enumerate((b'[Link]', b'Melody', b'Fill')):
        events = bytearray(b'\0\xff\x03' + bytes([len(name)]) + name)
        for _ in range(notes):
            pitch = 74 + channel * 2
            events += bytes([0, 0x90 | channel, pitch, 80, 96, 0x80 | channel, pitch, 0])
        events += b'\0\xff\x2f\0'
        tracks.append(b'MTrk' + struct.pack('>I', len(events)) + events)
    return b'MThd' + struct.pack('>IHHH', 6, 1, len(tracks), 96) + b''.join(tracks)


class DesktopWidgets(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='mot-widget-test-')))
        self.songs = root / 'Songs'
        self.data = root / 'data'
        self.songs.mkdir()
        self.data.mkdir()
        self.song = self.songs / 'Fixture.mid'
        self.song.write_bytes(midi_fixture())
        for name, value in (('MIDI_DIR', self.songs), ('APP_DIR', self.data),
                            ('STATE_FILE', self.data / 'settings.json'), ('LOG_FILE', self.data / 'app.log')):
            self.enterContext(patch.object(A, name, value))
        self.enterContext(patch.object(A, 'initialize_storage'))
        self.enterContext(patch.object(A.App, 'poll_status'))
        self.enterContext(patch.object(A.PW, 'Shortcuts'))
        self.app = A.App()
        self.app.withdraw()
        self.addCleanup(self.close_app)

    def close_app(self):
        for pending in self.app.tk.call('after', 'info'):
            self.app.after_cancel(pending)
        self.app.destroy()

    def load(self, path):
        with patch.object(A.threading, 'Thread', side_effect=lambda *, target, daemon: SimpleNamespace(start=target)):
            self.app.load_song(path)
            self.app.update()
        self.assertIsNotNone(self.app.song)

    def advanced(self):
        self.app.open_advanced()
        dialog = next(w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel))
        boxes = [w for w in dialog.winfo_children() if isinstance(w, ttk.Combobox)]
        scales = [w for w in dialog.winfo_children() if isinstance(w, tk.Scale)]
        entries = [w for w in dialog.winfo_children() if type(w) is tk.Entry]
        buttons = {w.cget('text'): w for frame in dialog.winfo_children() if isinstance(frame, tk.Frame)
                   for w in frame.winfo_children() if isinstance(w, tk.Button)}
        return dialog, boxes, scales, entries, buttons

    def set_advanced(self, boxes, scales, entries):
        for box, index in zip(boxes, (1, 3, 1, 2), strict=True):
            box.current(index)
            box.event_generate('<<ComboboxSelected>>')
            box.event_generate('<FocusOut>')
            box.selection_clear()
        for scale, value in zip(scales, (24, 1.35), strict=True):
            scale.set(value)
        for entry, value in zip(entries, ('-2', '1.5'), strict=True):
            entry.delete(0, 'end')
            entry.insert(0, value)
        self.app.update()
        self.assertEqual([box.current() for box in boxes], [1, 3, 1, 2])
        self.assertEqual([box.get() for box in boxes[2:]], ['raw', 'off'])
        self.assertEqual([scale.get() for scale in scales], [24, 1.35])
        self.assertEqual([entry.get() for entry in entries], ['-2', '1.5'])
        return {'track': 1, 'fill': 2, 'tune': 'raw', 'legato': 'off',
                'vibrato': 24.0, 'speed': 1.35, 'transpose': -2, 'start': 1.5, 'mode': 'part'}

    def test_pending_values_and_apply(self):
        self.load(self.song)
        old = self.app.opts.copy()
        _, boxes, scales, entries, buttons = self.advanced()
        style = ttk.Style(self.app)
        for focus in ('focus', '!focus'):
            state = ('readonly', focus)
            self.assertEqual(style.lookup('TCombobox', 'fieldbackground', state), A.PANEL)
            self.assertEqual(style.lookup('TCombobox', 'foreground', state), A.INK)
        self.assertEqual(style.lookup('TCombobox', 'selectforeground', ('readonly', '!focus')), A.INK)
        expected = self.set_advanced(boxes, scales, entries)
        self.assertEqual(old, self.app.opts)
        buttons['Apply'].invoke()
        self.assertEqual(self.app.opts, expected)
        self.assertFalse(self.song.with_suffix('.ocarina.json').exists())

    def test_save_independently_and_restore_all_fields(self):
        self.load(self.song)
        dialog, boxes, scales, entries, buttons = self.advanced()
        expected = self.set_advanced(boxes, scales, entries)
        buttons["Save as this song's default"].invoke()
        sidecar = self.song.with_suffix('.ocarina.json')
        self.assertEqual(json.loads(sidecar.read_text()), expected)
        self.assertEqual(self.app.opts, expected)
        dialog.destroy()
        self.load(self.song)
        self.assertEqual(self.app.opts, expected)
        dialog, boxes, scales, entries, _ = self.advanced()
        self.assertEqual([box.current() for box in boxes], [1, 3, 1, 2])
        self.assertEqual([scale.get() for scale in scales], [24, 1.35])
        self.assertEqual([entry.get() for entry in entries], ['-2', '1.5'])
        dialog.destroy()

    def test_invalid_apply_does_not_commit_any_pending_field(self):
        self.load(self.song)
        _, boxes, scales, entries, buttons = self.advanced()
        previous = self.app.opts.copy()
        self.set_advanced(boxes, scales, entries)
        entries[1].delete(0, 'end')
        entries[1].insert(0, 'nan')
        buttons['Apply'].invoke()
        self.assertEqual(self.app.opts, previous)

    def test_library_table_sorts_real_columns_and_keeps_path_identity(self):
        alpha = self.songs.parent / 'Alpha'
        zulu = self.songs.parent / 'Zulu'
        alpha.mkdir()
        zulu.mkdir()
        small = alpha / 'Same name.mid'
        large = zulu / 'Same name.mid'
        another = alpha / 'Another.mid'
        small.write_bytes(midi_fixture(10))
        large.write_bytes(midi_fixture(32))
        another.write_bytes(midi_fixture(16))
        table = self.app.song_table
        with patch.object(A.os, 'walk', side_effect=AssertionError('table must not scan a library')):
            self.app.show_hits([large, small, another], None)
            self.assertEqual(table.item(str(small), 'values'),
                             (small.name, alpha.name, f'{small.stat().st_size:,} B'))
            self.assertEqual(table.item(str(large), 'values')[:2], (large.name, zulu.name))
            self.assertTrue(table.cget('xscrollcommand'))
            self.assertTrue(table.cget('yscrollcommand'))
            for column in ('name', 'folder', 'size'):
                self.assertTrue(table.heading(column, 'command'))
            with patch.object(self.app, 'load_song') as load:
                table.selection_set(str(small))
                self.app.on_select()
                load.assert_called_once_with(small)
            self.load(small)
            table.tk.call(table.heading('size', 'command'))
            self.assertEqual(self.app.items, [large, another, small])
            self.assertEqual(self.app.selected_path(), small)
            table.tk.call(table.heading('size', 'command'))
            self.assertEqual(self.app.items, [small, another, large])
            table.tk.call(table.heading('folder', 'command'))
            self.assertEqual(self.app.items, [another, small, large])
            table.tk.call(table.heading('name', 'command'))
            self.assertEqual(self.app.items[0], another)
            self.app.toggle_fav()
            self.assertTrue(table.item(str(small), 'values')[0].startswith('★ '))
            self.app.set_view('fav')
            self.assertEqual(self.app.items, [small])
            self.app.state['recent'] = [str(large)]
            self.app.set_view('recent')
            self.assertEqual(self.app.items, [large])
            self.app.search.set('unmatched')
            self.assertEqual(self.app.items, [])
        style = ttk.Style(self.app)
        self.assertEqual(style.lookup('Song.Treeview', 'background', ('selected', '!focus')), A.GOLD)
        self.assertEqual(style.lookup('Song.Treeview', 'foreground', ('selected', '!focus')), A.BG)


    def test_song_pane_can_widen_without_enlarging_playback(self):
        self.app.attributes('-alpha', 0.0)
        self.app.geometry('1000x660')
        self.app.deiconify()
        self.app.update()
        panes = self.app.panes
        left, right = (self.app.nametowidget(str(pane)) for pane in panes.panes())
        initial_left, initial_right = left.winfo_width(), right.winfo_width()
        self.assertGreater(initial_left, 355)
        self.app.geometry('1250x660')
        self.app.update()
        self.assertGreaterEqual(left.winfo_width() - initial_left, 240)
        self.assertLessEqual(abs(right.winfo_width() - initial_right), 2)
        x, y = panes.sash_coord(0)
        self.assertEqual(panes.identify(x + 3, y + 20), (0, 'sash'))
        panes.sash_place(0, x + 24, y)
        self.app.update()
        self.assertGreaterEqual(panes.sash_coord(0)[0] - x, 20)
        self.assertGreaterEqual(right.winfo_width(), 355)

    def test_portable_layout_restores_window_divider_and_widths(self):
        def show_layout():
            self.app.attributes('-alpha', 0.0)
            self.app.deiconify()
            self.app.update_idletasks()
            self.app.update()
            return {
                'window': [self.app.winfo_width(), self.app.winfo_height()],
                'divider': self.app.panes.sash_coord(0)[0],
                'columns': {key: self.app.song_table.column(key, 'width') for key in ('name', 'folder', 'size')},
                'auto_filename': self.app.auto_filename_width,
            }

        self.app.geometry('1175x705')
        show_layout()
        for column, width in (('name', 493), ('folder', 173), ('size', 79)):
            self.app.set_song_column_width(column, width)
        self.app.panes.sash_place(0, 514, 0)
        expected = show_layout()
        for pending in self.app.tk.call('after', 'info'):
            self.app.after_cancel(pending)
        self.app.on_close()
        self.assertEqual(json.loads(A.STATE_FILE.read_text())['song_layout'], expected)
        self.app = A.App()
        self.assertEqual(show_layout(), expected)


    def test_double_click_plays_the_row_and_ignores_headers(self):
        self.load(self.song)
        table = self.app.song_table
        event = SimpleNamespace(x=12, y=32)
        with (patch.object(table, 'identify_row', return_value=str(self.song)),
              patch.object(table, 'identify_region', return_value='heading') as region,
              patch.object(self.app, 'on_play') as play):
            self.app.play_selected_row(event)
            play.assert_not_called()
            region.return_value = 'cell'
            self.app.play_selected_row(event)
            play.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)

