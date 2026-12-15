from contextlib import closing
from pathlib import Path
import socket
import sqlite3
import subprocess

import pytest

from scripts.merge_sqlite import merge
from scripts.system import SERVICE, environment, initialize, migrate, python_path, start


def test_restore_and_start(tmp_path):
    old = tmp_path / 'old'
    old.mkdir()
    sources = [old / f'm{i}.sqlite3' for i in (1, 2, 3)]
    sources[0].touch()
    migrate(environment(old))
    with closing(sqlite3.connect(sources[0])) as db:
        db.create_function('current_actor', 0, lambda: 'system')
        db.execute("INSERT INTO rooms VALUES (17,'教室','A',8,22,1)")
        db.execute("INSERT INTO seats VALUES (17,17,'A1',0,1)")
        db.commit()
    with closing(sqlite3.connect(sources[1])) as db:
        db.execute("INSERT INTO room_locks VALUES ('17','2026-01-01')")
        db.commit()
    with closing(sqlite3.connect(sources[2])) as db:
        db.execute("INSERT INTO c_users VALUES ('17','admin','A','unused','admin',1)")
        db.commit()
    originals = [p.read_bytes() for p in sources]
    new = tmp_path / 'new'
    ports = []
    for _ in range(3):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            ports.append(sock.getsockname()[1])
    env = environment(new, ports)
    output = Path(env['M1_DB'])
    assert env['M2_DATABASE_URL'] == env['M3_DATABASE_URL'] == 'sqlite:///' + output.as_posix()
    merge(sources, output)
    before = output.read_bytes()
    with pytest.raises(FileExistsError):
        merge(sources, output)
    assert output.read_bytes() == before
    initialize(env)
    migrate(env)
    subprocess.run([str(python_path('.venv-m2')), '-m', 'alembic', 'check'],
                   env=env, cwd=SERVICE, check=True)
    with closing(sqlite3.connect(output)) as db:
        assert db.execute('SELECT room_id FROM seats WHERE id=17').fetchone() == (17,)
        assert db.execute('SELECT room_id FROM room_locks').fetchone() == ('17',)
        assert db.execute('SELECT id FROM c_users').fetchone() == ('17',)
    start(env, new, ports, check=True)
    assert originals == [p.read_bytes() for p in sources]
    with closing(sqlite3.connect(sources[1])) as db:
        db.execute('CREATE TABLE rooms(id INTEGER PRIMARY KEY)')
    with pytest.raises(sqlite3.OperationalError):
        merge(sources, new / 'conflict.sqlite3')
    assert not (new / 'conflict.sqlite3').exists()
