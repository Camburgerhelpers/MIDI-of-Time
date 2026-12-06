"""Local file-open requests on MIDI of Time's single-instance socket."""

import json
from pathlib import Path
from queue import Full
import socket
from threading import Thread
import time


ADDRESS = ('127.0.0.1', 6548)
HELLO = b'MIDI of Time open-midi/1\n'
MAX_REQUEST = 262144  # Enough for an extended-length Windows path encoded as JSON.


def midi_path(value):
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in ('.mid', '.midi', '.kar'):
        raise ValueError('Please select a MIDI file with a full path.')
    return path


def send_to_running(path):
    """Retry briefly while another instance is acquiring its listening socket."""
    request = json.dumps(str(path), ensure_ascii=False).encode('utf-8') + b'\n'
    if len(request) > MAX_REQUEST:
        raise ValueError('The MIDI file path is too long.')
    deadline = time.monotonic() + 1.5
    while True:
        try:
            connection = socket.create_connection(ADDRESS, timeout=0.5)
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.08)
    with connection, connection.makefile('rb') as response:
        if response.readline(len(HELLO) + 1) != HELLO:
            raise OSError('The process on the single-instance port does not support file handoffs.')
        connection.sendall(request)
        if response.readline(16) != b'OK\n':
            raise OSError('MIDI of Time did not accept the file request.')


def start_listener(guard, pending):
    def receive():
        while True:
            try:
                connection, _ = guard.accept()
            except OSError:
                return
            with connection:
                connection.settimeout(1)
                try:
                    connection.sendall(HELLO)
                    with connection.makefile('rb') as stream:
                        request = stream.readline(MAX_REQUEST + 1)
                    if not request.endswith(b'\n') or len(request) > MAX_REQUEST:
                        continue
                    path = midi_path(json.loads(request))
                    pending.put_nowait(path)
                    connection.sendall(b'OK\n')
                    connection.recv(1)  # Let the sender close first so the app can restart immediately.
                except (OSError, TypeError, ValueError, Full):
                    continue

    Thread(target=receive, name='midi-of-time-handoff', daemon=True).start()
