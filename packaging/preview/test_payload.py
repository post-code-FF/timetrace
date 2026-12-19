"""Check an unpacked preview under a disposable profile only."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
lib = root / 'usr/lib/timetrace-preview'
core = lib / 'timetrace-core'
assert core.is_file() and os.access(core, os.X_OK)
assert not any('pyside' in p.name.lower() or 'shiboken' in p.name.lower() for p in lib.rglob('*'))
assert (root/'usr/share/applications/timetrace-preview.desktop').is_file()
launcher = root/'usr/bin/timetrace-preview'
assert launcher.resolve() == lib/'timetrace-preview'
if root == Path('/'):
    assert (root/'usr/bin/timetrace').resolve() != launcher.resolve()
else:
    assert not (root/'usr/bin/timetrace').exists()
with tempfile.TemporaryDirectory() as home:
    home = Path(home)
    env = dict(HOME=str(home), PATH='/usr/bin:/bin', LANG='C.UTF-8', XDG_CURRENT_DESKTOP='test',
               XDG_CONFIG_HOME=str(home/'cfg'), XDG_DATA_HOME=str(home/'data'),
               TIMETRACE_SHELL=str(lib/'timetrace-preview'))
    old = home/'data/timetrace/data.db'
    old.parent.mkdir(parents=True)
    old.write_bytes(b'old time tracker')
    methods = [('status',{}), ('settings',{'autostart':True}), ('catalog',{}),
               ('summary',dict(startMs=0,endMs=100,tz='Asia/Barnaul')),
               ('summary',dict(view='list',startMs=0,endMs=100,tz='UTC', gameMode='screen')),
               ('summary',dict(view='list',startMs=0,endMs=100,tz='UTC',preset='all',
                               gameMode='runtime',category='games'))]
    stream = ''.join(json.dumps(dict(id=i,v=1,method=m,params=p))+'\n' for i,(m,p) in enumerate(methods))
    out = subprocess.run([core],env=env,input=stream,text=True,capture_output=True,timeout=30)
    assert out.returncode == 0, out.stderr
    replies = {r['id']:r for r in map(json.loads,out.stdout.splitlines()) if 'id' in r}
    assert replies[0]['result']['recording'] and replies[1]['result']['autostart'], replies
    assert replies[2]['result']['apps'] == [] and replies[3]['result']['appsMs'] == 0, replies
    assert replies[4]['result']['apps'] == replies[5]['result']['apps'] == [], replies
    startup = home/'cfg/autostart/timetrace-preview.desktop'
    assert 'timetrace-preview --minimized' in startup.read_text()
    assert not (startup.parent/'timetrace.desktop').exists()
    assert old.read_bytes() == b'old time tracker'
    db = home/'data/timetrace-preview/data.db'
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
        assert conn.execute('select count(end_ts) from presence_intervals').fetchone() == (1,)
    assert subprocess.check_output([lib/'timetrace-preview','--version'],env=env,text=True).strip().endswith('1.1.0-preview.1')
print('OK: isolated profile, service, reports, desktop launcher and exit')
