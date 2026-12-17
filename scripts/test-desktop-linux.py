"""Linux smoke test. Run only on a disposable Xvfb display and private D-Bus."""
import os
from contextlib import closing
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

import psutil
from Xlib import X, XK, display, protocol
from Xlib.ext import xtest

assert os.environ.get('TIMETRACE_PRIVATE_BUS_TEST') == '1'
root = Path(__file__).resolve().parents[1]
preview = os.environ.get('TIMETRACE_PREVIEW_EXE')
release = os.environ.get('TIMETRACE_RELEASE_EXE')
packaged = preview or release
exe = Path(packaged) if packaged else root / 'src-tauri/target/debug/timetrace'
title = 'TimeTrace Preview' if preview else 'TimeTrace'
server = display.Display()


def wait_for(check, seconds=12):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = check()
        if result:
            return result
        time.sleep(.1)
    raise AssertionError(check.__name__)


def visible():
    for w in server.screen().root.query_tree().children:
        try:
            if w.get_wm_name() == title and w.get_attributes().map_state == X.IsViewable:
                return w
        except Exception:
            continue


def close(w):
    w.send_event(protocol.event.ClientMessage(window=w, client_type=server.intern_atom('WM_PROTOCOLS'),
                 data=(32, [server.intern_atom('WM_DELETE_WINDOW'), X.CurrentTime, 0, 0, 0])))
    server.flush()


def quit_ui(w):
    w.set_input_focus(X.RevertToParent, X.CurrentTime)
    for event, key in [(X.KeyPress,'Control_L'), (X.KeyPress,'q'), (X.KeyRelease,'q'), (X.KeyRelease,'Control_L')]:
        xtest.fake_input(server, event, server.keysym_to_keycode(XK.string_to_keysym(key)))
    server.flush()


with tempfile.TemporaryDirectory() as temp:
    env = dict(os.environ, HOME=temp, PYTHONUSERBASE=str(Path.home()/".local"), TIMETRACE_DEV_PROFILE=temp, XDG_RUNTIME_DIR=temp, XDG_SESSION_TYPE='x11',
               XDG_CURRENT_DESKTOP='test', GDK_BACKEND='x11', WEBKIT_DISABLE_DMABUF_RENDERER='1',
               XDG_CONFIG_HOME=temp, XDG_CACHE_HOME=temp, XDG_DATA_HOME=temp, LIBGL_ALWAYS_SOFTWARE='1')
    env.pop('WAYLAND_DISPLAY', None)
    db = Path(temp)/('timetrace-preview/data.db' if preview else 'timetrace/data.db' if release else 'XDG_DATA_HOME/timetrace/data.db')
    def history():
        if not db.is_file():
            return []
        with closing(sqlite3.connect(db)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='presence_intervals'").fetchone():
                return []
            return conn.execute('SELECT id,start_ts,end_ts FROM presence_intervals ORDER BY id').fetchall()

    def workers():
        return [p.pid for p in psutil.Process(shell.pid).children() if (p.name() == 'timetrace-core' if packaged else 'timetrace.service' in p.cmdline())]

    shell = subprocess.Popen([exe,'--minimized'], env=env)
    try:
        wait_for(history)
        pid, = workers()
        assert not visible()
        before, = history()
        assert before[2] is None
        # Exercise the actual report and icon requests with synthetic records.
        now = before[1]
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO presence_intervals(state,start_ts,end_ts) VALUES('active',?,?)",
                         (now-10800000,now))
            for index, name in enumerate(('firefox', 'code', 'org.kde.konsole')):
                start = now - (3-index)*3600000
                conn.execute('INSERT INTO app_intervals(resource_class,start_ts,end_ts) VALUES(?,?,?)',
                             (name, start, start + 3600000))
        for n in range(2):
            subprocess.run([exe], env=env, check=True, timeout=8)
            win = wait_for(visible)
            time.sleep(2)
            assert workers() == [pid] and history()[0] == before and len(history()) == 2, (pid, workers(), before, history())
            print('Window', win.id, win.get_wm_class(), 'worker', pid, flush=True)
            if os.environ.get('TIMETRACE_CAPTURE'):
                dest = Path(os.environ['TIMETRACE_CAPTURE'])
                for width, height in ([(360,800), (768,1024), (680,480)] if n == 0 else [(1360,960)]):
                    win.configure(width=width, height=height)
                    server.sync()
                    time.sleep(.45)
                    target = dest.with_name(f'{dest.stem}-{width}.png') if n == 0 else dest
                    subprocess.run(['import','-window',str(win.id),target],check=True)
            if n == 0:
                close(win)
                wait_for(lambda: not visible())
                time.sleep(1)
                assert shell.poll() is None
                assert not any('WebKit' in p.name() for p in psutil.Process(shell.pid).children(recursive=True))
            else:
                quit_ui(win)
        assert shell.wait(timeout=8) == 0
        after = history()[0]
        assert after[:2] == before[:2] and after[2] > before[1]
        assert not psutil.pid_exists(pid)
        print('PASS: minimized, close/reopen, uninterrupted recording, exit', flush=True)
        shell = subprocess.Popen([exe,'--minimized'], env=env)
        wait_for(lambda: len(history()) == 3)
        shell.terminate()
        assert shell.wait(timeout=8) == 0
        assert history()[-1][2] is not None
        print('PASS: graceful termination')
    finally:
        if shell.poll() is None:
            shell.terminate()
            shell.wait(timeout=8)
