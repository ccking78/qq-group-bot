"""Synthetic runtime for the disposable systemd/Docker lab; no QQ/model networking."""
import hashlib
import os
from pathlib import Path
import signal
import time
from types import SimpleNamespace

from .group import Journal
from .operations import RuntimeStatus, latch_pause, pause_state
from .state import exclusive_state


def main():
    if os.environ.get('QQ_LAB_ONLY') != 'synthetic-disposable-runner':
        raise SystemExit(4)
    directory = Path('/var/lib/qq-pilot')
    stop = False
    def stopped(signum, frame):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, stopped)
    signal.signal(signal.SIGINT, stopped)
    hashed = lambda name: hashlib.sha256(('synthetic-lab:' + name).encode()).hexdigest()
    with exclusive_state(directory):
        if pause_state(directory):
            raise SystemExit(4)
        journal = Journal(directory / 'events.sqlite3')
        if journal.uncertain():
            latch_pause(directory, 'uncertain_send')
            raise SystemExit(4)
        reason = journal.claim(hashed('event'), hashed('question'), hashed('room'), hashed('member'))
        if reason is None:
            journal.mark(hashed('event'), 'submitted')
        elif reason != 'duplicate':
            raise SystemExit(5)
        core = SimpleNamespace(active=True, busy=False)
        recorder = RuntimeStatus(directory)
        recorder.connected = True
        while not stop:
            if (directory / 'lab-uncertain').exists() and not journal.uncertain():
                if journal.claim(hashed('pending'), hashed('question'), hashed('room'), hashed('other-member')) is not None:
                    raise SystemExit(6)
                journal.mark(hashed('pending'), 'uncertain')
                latch_pause(directory, 'uncertain_send')
                core.active = False
            recorder.publish(core)
            time.sleep(0.5)
        recorder.connected = False
        core.active = False
        recorder.publish(core)


if __name__ == '__main__':
    main()
