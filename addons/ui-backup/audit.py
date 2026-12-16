"""Inspect a Fleet UI backup against a trusted inventory, outside the worker.

Only --preserve creates files. Nothing in this program updates the operational
baseline, acknowledges pending work or changes an Android setting.
"""
import argparse
import base64
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STATE = Path('/var/lib/xenoid-fleet/ui-preferences')
HISTORY = STATE.with_name('ui-preferences-history-v1')
LIMIT = 1024 * 1024
UI = 'dev.xenoid.ui-preferences-baseline/v1'
NATIVE = 'dev.xenoid.native-location-baseline/v1'
SNAPSHOT = 'dev.xenoid.ui-preferences-snapshot/v1'
ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
HEX = re.compile('[0-9a-f]{64}')
LOCALE = re.compile(r'[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?(?:-(?:[a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*')


def require(ok):
    if not ok:
        raise ValueError('invalid_document')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    require(type(raw) is bytes and len(raw) <= LIMIT)
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    require(isinstance(obj, dict))
    encode(obj)  # Reject non-finite numbers and unpaired Unicode surrogates.
    return obj


def check_binding(value):
    require(isinstance(value, dict) and set(value) == {'instance_id', 'resource_tag', 'container_id'})
    require(ID.fullmatch(value['instance_id']) and re.fullmatch('[a-f0-9]{12}', value['resource_tag'])
            and HEX.fullmatch(value['container_id']))


def record(raw, schema, field):
    value = decode(raw)
    require(set(value) == {'schema', 'captured_at', 'binding', field, field + '_sha256'})
    require(value['schema'] == schema)
    check_binding(value['binding'])
    stamp = value['captured_at']
    require(isinstance(stamp, str) and datetime.datetime.fromisoformat(
        stamp[:-1] + '+00:00' if stamp.endswith('Z') else stamp).tzinfo is not None)
    return value


def check_snapshot(snap):
    require(isinstance(snap, dict) and snap.get('schema') == SNAPSHOT)
    require(set(snap) == {'schema', 'user_id', 'values', 'settings', 'properties'})
    require(type(snap['user_id']) is int and snap['user_id'] == 0)
    values = snap['values']
    require(isinstance(values, dict) and set(values) == {'locales', 'timezone', 'night_mode', 'font_scale'})
    locales = values['locales']
    require(isinstance(locales, list) and 1 <= len(locales) <= 8 and
            len(set(locales)) == len(locales) and all(LOCALE.fullmatch(x) for x in locales))
    zone = values['timezone']
    require(isinstance(zone, str) and len(zone) <= 100 and
            (zone == 'UTC' or re.fullmatch(r'(?:[A-Za-z][A-Za-z0-9_+-]*/)+[A-Za-z][A-Za-z0-9_+-]*', zone)))
    ZoneInfo(zone)
    font = values['font_scale']
    require(type(font) in (float, int) and math.isfinite(font) and 0 < font <= 10)
    require(type(values['night_mode']) is int and values['night_mode'] in range(4))
    settings = snap['settings']
    require(isinstance(settings, dict) and set(settings) == {'system', 'global'})
    for group, fields in (('system', {'system_locales', 'font_scale', 'time_12_24', 'date_format'}),
                          ('global', {'auto_time_zone', 'xenoid_qa_ui_preferences_v1'})):
        row = settings[group]
        require(isinstance(row, dict) and set(row) == fields)
        require(all(v is None or isinstance(v, str) for v in row.values()))
    props = snap['properties']
    require(isinstance(props, dict) and set(props) == {'locale', 'timezone'} and
            all(isinstance(v, str) for v in props.values()))


def inspect_pair(ui_bytes, country_bytes, expected):
    """Classify a write-once pair. A historical copy is never a live match."""
    try:
        check_binding(expected)
        ui = record(ui_bytes, UI, 'snapshot')
        if digest(encode(ui['snapshot'])) != ui['snapshot_sha256']:
            return 'checksum_failed'
        check_snapshot(ui['snapshot'])
        old = ui['binding']
        if country_bytes is not None:
            native = record(country_bytes, NATIVE, 'country')
            country = native['country']
            require(re.fullmatch('[A-Z]{2}', country))
            if digest(encode({'binding': native['binding'], 'country': country})) != native['country_sha256']:
                return 'checksum_failed'
            if native['binding'] != old:
                return 'pair_conflict'
        if any(old[k] != expected[k] for k in ('instance_id', 'resource_tag')):
            return 'different_device'
        return 'current' if old == expected else 'previous_container'
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, ZoneInfoNotFoundError):
        return 'invalid_document'


def private(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(kind and info.st_uid == os.geteuid() and not info.st_mode & 0o077 and
            path.resolve(strict=True) == path)
    return info


def read_private(path, limit=LIMIT):
    before = private(path)
    require(before.st_size <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as src:
        require(os.path.samestat(before, os.fstat(src.fileno())))
        raw = src.read(limit + 1)
    after = private(path)
    require(os.path.samestat(before, after) and len(raw) == before.st_size
            and before.st_ctime_ns == after.st_ctime_ns)
    return raw


def read_pair(state, key):
    private(state, directory=True)
    ui = read_private(state / (key + '.baseline.json'))
    country_path = state / (key + '.native-location-baseline.json')
    country = read_private(country_path) if os.path.lexists(country_path) else None
    return ui, country


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def archive(history, pair):
    """Store the exact input bytes together, separate from the operational directory."""
    history.mkdir(mode=0o700, exist_ok=True)
    require(stat.S_IMODE(private(history, directory=True).st_mode) == 0o700)
    sync_dir(history.parent)
    raw = encode({'schema': 'dev.xenoid.ui-archive/v1',
                  'ui': base64.b64encode(pair[0]).decode('ascii'),
                  'country': None if pair[1] is None else base64.b64encode(pair[1]).decode('ascii')}) + b'\n'
    path = history / (digest(raw) + '.json')
    created = False
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=history, prefix='.saving-') as tmp:
            tmp.write(raw)
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o400)
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
                created = True
            except FileExistsError:
                pass
    sync_dir(history)
    require(stat.S_IMODE(private(path).st_mode) == 0o400)
    require(read_private(path, 3 * LIMIT) == raw)
    return 'created' if created else 'verified'


def inspect_device(expected, *, state=STATE, history=HISTORY, preserve=False):
    check_binding(expected)
    key = expected['instance_id']
    pair = read_pair(state, key)
    status = inspect_pair(*pair, expected)
    out = {'status': status, 'archive': 'none'}
    if status == 'previous_container' and preserve:
        require(state.resolve() != history.resolve() and state.resolve() not in history.resolve().parents)
        require(read_pair(state, key) == pair)
        out['archive'] = archive(history, pair)
    require(read_pair(state, key) == pair)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--preserve', action='store_true', help='archive intact previous-container backups only')
    args = parser.parse_args()
    inventory = decode(sys.stdin.buffer.read(LIMIT + 1))
    require(1 <= len(inventory) <= 1024)
    for slot, binding in inventory.items():
        require(re.fullmatch('[1-9][0-9]{0,8}', slot))
        check_binding(binding)
    require(len({i['instance_id'] for i in inventory.values()}) == len(inventory))
    report = {}
    for slot, binding in inventory.items():
        try:
            report[slot] = inspect_device(binding, preserve=args.preserve)
        except (OSError, ValueError, RuntimeError):
            report[slot] = {'status': 'unavailable_or_changed', 'archive': 'none'}
    print(json.dumps(report, sort_keys=True))
    return int(any(item['status'] != 'current' for item in report.values()))


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, TypeError, OSError, KeyError, RecursionError, RuntimeError, OverflowError):
        raise SystemExit('Inventory or backup input failed validation') from None
