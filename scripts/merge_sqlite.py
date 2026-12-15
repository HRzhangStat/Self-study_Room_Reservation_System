"""Merge three stopped, checkpointed SQLite backup copies into a new file."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def merge(sources, output):
    output = Path(output).resolve()
    sources = [Path(path).resolve(strict=True) for path in sources]
    if len(set([*sources, output])) != 4:
        raise ValueError('需要三个不同的源库和独立的目标路径')
    if output.exists():
        raise FileExistsError(f'目标已存在，未写入：{output}')
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory) / 'merged.sqlite3'
        with closing(sqlite3.connect(stage, uri=True)) as db:
            for idx, (source, marker) in enumerate(zip(sources, ('rooms', 'alembic_version', 'c_alembic_version'))):
                alias = f'src{idx}'
                db.execute(f'ATTACH DATABASE ? AS {alias}', (source.as_uri() + '?mode=ro',))
                tables = db.execute(f"SELECT name, sql FROM {alias}.sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
                if marker not in dict(tables):
                    raise ValueError(f'{source.name} 缺少 {marker}')
                if db.execute(f'PRAGMA {alias}.integrity_check').fetchall() != [('ok',)]:
                    raise ValueError(f'{source.name} 完整性检查失败')
                if idx == 0:
                    version, = db.execute(f'PRAGMA {alias}.user_version').fetchone()
                    db.execute(f'PRAGMA user_version={version}')
                for name, ddl in tables:
                    ident = quoted(name)
                    db.execute(ddl)
                    db.execute(f'INSERT INTO main.{ident} SELECT * FROM {alias}.{ident}')
                    before = db.execute(f'SELECT COUNT(*) FROM {alias}.{ident}').fetchone()[0]
                    after = db.execute(f'SELECT COUNT(*) FROM main.{ident}').fetchone()[0]
                    if before != after or db.execute(f'SELECT * FROM {alias}.{ident} EXCEPT SELECT * FROM main.{ident} LIMIT 1').fetchone():
                        raise ValueError(f'{name} 数据对账失败')
                    print(f'{source.name} {name}: {before} -> {after}')
                if db.execute(f"SELECT 1 FROM {alias}.sqlite_schema WHERE name='sqlite_sequence'").fetchone():
                    for name, seq in db.execute(f'SELECT name, seq FROM {alias}.sqlite_sequence'):
                        db.execute('DELETE FROM main.sqlite_sequence WHERE name=?', (name,))
                        db.execute('INSERT INTO main.sqlite_sequence VALUES (?,?)', (name, seq))
                for ddl, in db.execute(f"SELECT sql FROM {alias}.sqlite_schema WHERE type IN ('index','view','trigger') AND sql IS NOT NULL ORDER BY type"):
                    db.execute(ddl)
            if db.execute('PRAGMA main.foreign_key_check').fetchone() or db.execute('PRAGMA main.integrity_check').fetchall() != [('ok',)]:
                raise ValueError('目标库外键或完整性检查失败')
            db.commit()
        os.link(stage, output)  # Atomic publication without replacing an existing database.


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs=3, metavar='BACKUP')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    merge(args.sources, args.output)
