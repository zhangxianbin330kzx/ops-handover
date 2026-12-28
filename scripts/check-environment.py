#!/usr/bin/env python3
"""Read-only checks: no installation, API requests, or business database writes."""
import importlib
from pathlib import Path
import socket
import sqlite3
import sys
import warnings

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EXPECTED = {
    'flask': '1.0.2', 'gunicorn': '20.0.4', 'werkzeug': '0.14.1',
    'jinja2': '2.10', 'markupsafe': '1.0', 'itsdangerous': '0.24',
    'click': '6.7', 'requests': '2.19.1', 'urllib3': '1.22',
    'chardet': '3.0.4', 'certifi': '2021.10.8', 'idna': '3.3',
    'setuptools': '40.2.0',
}
failures = []
versions = {}


def result(level, message):
    print('{} {}'.format(level, message))
    if level == 'FAIL':
        failures.append(message)


def blocked(*args, **kwargs):
    raise RuntimeError('project import attempted database or network access')


def same_version(actual, expected):
    # certifi reports 2021.10.08 while the distribution version is 2021.10.8.
    if actual == expected:
        return True
    left, right = actual.split('.'), expected.split('.')
    return (all(part.isdigit() for part in left + right) and
            tuple(map(int, left)) == tuple(map(int, right)))


print('Python {} / SQLite {}'.format(sys.version.split()[0], sqlite3.sqlite_version))
if sys.version_info < (3, 7):
    result('FAIL', 'Python 3.7 or newer is required to run this check.')
elif sys.version_info[:3] != (3, 7, 0):
    result('WARN', 'Python differs from the supplied 3.7.0 baseline; this is not target validation.')
else:
    result('OK', 'Python matches the supplied baseline.')

connection = None
try:
    connection = sqlite3.connect(':memory:')
    connection.execute('CREATE TABLE probe(id INTEGER PRIMARY KEY, value TEXT)')
    connection.execute("INSERT INTO probe VALUES(1,'before')")
    connection.execute("INSERT INTO probe VALUES(1,'after') ON CONFLICT(id) DO UPDATE SET value=excluded.value")
    if connection.execute('SELECT value FROM probe').fetchone()[0] != 'after':
        raise RuntimeError('UPSERT result mismatch')
    if sqlite3.sqlite_version_info < (3, 24, 0):
        raise RuntimeError('SQLite version too old')
    result('OK', 'SQLite >=3.24.0 and in-memory UPSERT work.')
except Exception as error:
    result('FAIL', 'SQLite UPSERT check failed ({})'.format(type(error).__name__))
finally:
    if connection is not None:
        connection.close()

for name, expected in EXPECTED.items():
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            module = importlib.import_module(name)
            version = getattr(module, '__version__', None)
            if version is None:
                try:
                    version = importlib.import_module('pkg_resources').get_distribution(name).version
                except Exception:
                    version = 'unknown'
            version = str(version)
        versions[name] = version
        result('OK' if same_version(version, expected) else 'WARN', '{} imported: {}; baseline {}'.format(name, version, expected))
        if caught:
            result('WARN', '{} emitted import warning(s): {}'.format(name, ', '.join(sorted({item.category.__name__ for item in caught}))))
    except Exception as error:
        result('FAIL', '{} import failed ({})'.format(name, type(error).__name__))

if versions.get('requests') == '2.19.1':
    try:
        idna_parts = tuple(int(part) for part in versions.get('idna', '').split('.')[:2])
    except ValueError:
        idna_parts = ()
    if not (2, 5) <= idna_parts < (2, 8):
        result('WARN', 'Requests 2.19.1 declares idna>=2.5,<2.8; installed idna is outside that range or unknown. No packages changed.')

if (ROOT / 'web' / 'dist' / 'index.html').is_file():
    result('OK', 'Precompiled frontend exists.')
else:
    result('FAIL', 'Missing web/dist/index.html.')

original_connect = sqlite3.connect
original_create_connection = socket.create_connection
original_socket_connect = socket.socket.connect
original_socket_connect_ex = socket.socket.connect_ex
original_socket_bind = socket.socket.bind
try:
    sqlite3.connect = blocked
    socket.create_connection = blocked
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.socket.bind = blocked
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        entry = importlib.import_module('backend.app.main')
        importlib.import_module('backend.reminder_worker')
        importlib.import_module('backend.collection_worker')
    if not callable(getattr(entry, 'create_app', None)):
        raise TypeError('application factory is not callable')
    result('OK', 'Web, reminder and collection worker modules import without database or network access; create_app was not called.')
    if caught:
        result('WARN', 'Project import emitted warning(s): {}'.format(', '.join(sorted({item.category.__name__ for item in caught}))))
except Exception as error:
    result('FAIL', 'Backend import check failed ({}); inspect imports without logging credentials.'.format(type(error).__name__))
finally:
    sqlite3.connect = original_connect
    socket.create_connection = original_create_connection
    socket.socket.connect = original_socket_connect
    socket.socket.connect_ex = original_socket_connect_ex
    socket.socket.bind = original_socket_bind

print('Check finished: {} failure(s). No service was started.'.format(len(failures)))
sys.exit(1 if failures else 0)
