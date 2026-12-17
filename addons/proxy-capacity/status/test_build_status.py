"""Offline fixture tests for the pinned YUV status program."""
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import types
import unittest

import build_status as b

HERE = Path(__file__).resolve().parent
ENTRY = HERE / '../../rootfs-graphics/mesa-yuv/defaults/entry.sh'
CANDIDATE = HERE / '../native/candidate.json'


def members(data):
    payload = {}
    pattern = r"^(?:cat|base64 -d|base64 --decode) > (\S+) <<'(\w+)'\n(.*?)^\2\n"
    for m in re.finditer(pattern, data.decode(), re.M | re.S):
        key, marker, value = m.groups()
        if key in payload:
            raise ValueError('duplicate_payload')
        value = value.encode() if marker == 'XENOID_FILE' else base64.b64decode(value)
        if key.endswith('.py'):
            compile(value, key, 'exec')
        payload[key] = value
    return payload


def load(data):
    mod = types.ModuleType('fixture')
    mod.__file__ = '/fixture/module.py'
    exec(compile(data, mod.__file__, 'exec'), vars(mod))
    return mod


class StatusBuilder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entry = ENTRY.read_bytes()
        release = json.loads(CANDIDATE.read_bytes())
        cls.pair = [release['native'], release['sdk']]
        cls.status = b.build_status(cls.entry, *cls.pair)
        cls.files = members(cls.status)

    def test_hashes(self):
        original = members(self.entry)
        self.assertEqual(len(original), 19)
        self.assertEqual(set(self.files), set(original))
        self.assertEqual({name for name, value in self.files.items() if value != original[name]},
                         {'install.py', 'preservation.py', 'public.py', 'ds.py', 'noble.py'})
        sums = re.findall(r'^([0-9a-f]{64})  (\S+)$', self.status.decode(), re.M)
        self.assertEqual(len(sums), 19)
        self.assertEqual({path: digest for digest, path in sums},
                         {k: b._sha(d) for k, d in self.files.items()})
        ds = load(self.files['ds.py'])
        public = load(self.files['public.py'])
        vk = load(self.files['install.py'])
        self.assertEqual(ds.PREVIOUS_PUBLIC, b._sha(self.files['public.py']))
        self.assertEqual(ds.PRIOR_INSTALLER, public.INSTALLER)
        self.assertEqual(ds.PRIOR_INSTALLER, b._sha(self.files['install.py']))
        for key, expected in vk.PINS.items():
            self.assertEqual(expected, b._sha(self.files[key]))

    def test_only_status(self):
        subprocess.run(['/bin/bash', '-n'], input=self.status, check=True)
        for args in ([], ['--install-only'], ['--recover-yuv-default'], ['--stage-yuv-default'],
                     ['--status-yuv-default', '--include-stopped-inheritors'], ['--select-yuv-default']):
            result = subprocess.run(['/bin/bash', '-s', '--', *args], input=self.status, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b'')

    def test_reject_drift(self):
        with self.assertRaises(ValueError):
            b.build_status(self.entry + b' ', *self.pair)
        for a, s in [(self.pair[0], b.PARENT_SDK), (b.PARENT_NATIVE, self.pair[1]), ('z', 'f')]:
            with self.assertRaises(ValueError):
                b.build_status(self.entry, a, s)

    def test_scope_size_and_identity(self):
        p = load(self.files['preservation.py'])
        for count in (0, 1, 32, 33, 124, 1000, 1001):
            ids = ['%064x' % i for i in range(count)]
            def command(argv, *, maximum):
                if argv[1] == 'ps':
                    out = '\n'.join(ids).encode()
                else:
                    self.assertEqual(argv[:3], ['docker', 'inspect', '--format'])
                    self.assertLessEqual(len(argv[4:]), 32)
                    out = '\n'.join(json.dumps(dict(id=i, mounts=[])) for i in argv[4:]).encode()
                self.assertLessEqual(len(out), maximum)
                return out
            p.command = command
            if count > 1000:
                with self.assertRaisesRegex(ValueError, 'owned_cid_set'):
                    p.inspect_owned()
            else:
                self.assertEqual([v['id'] for v in p.inspect_owned()], ids)
        p.command = lambda argv, **_: b'0'*64 if argv[1] == 'ps' else b''
        with self.assertRaisesRegex(ValueError, 'owned_inspect_chunk'):
            p.inspect_owned()

    def test_forward_receipts(self):
        p = load(self.files['preservation.py'])
        files = [{'path': 'src/%d' % i, 'mode': '0644', 'sha256': b._sha(b'x'), 'bytes': 1}
                 for i in range(128)]
        manifest = dict(files=files, rootfs_graphics_addon=dict(files[0], path='graphics.py'),
                        rootfs_graphics_host_memory_addon=dict(files[0], path='memory.py'))
        native = json.dumps(manifest).encode()
        p.NATIVE = b._sha(native)
        sdk = json.dumps(dict(path='script_host.py', nativeManifestSha256=p.NATIVE,
                              afterSha256=b._sha(b'x'), bytes=1)).encode()
        p.SDK = b._sha(sdk)
        pointers = {
            '.graphics-addon-overlay.json': dict(schema='dev.xenoid.manager-graphics-overlay/v1', nativeManifestSha256=p.NATIVE),
            '.sdk-compat-overlay.json': dict(schema='dev.xenoid.manager-sdk-compat-overlay/v1', manifestSha256=p.SDK),
            'journal.json': dict(manifest_sha256=p.NATIVE, complete=True, completed=[r['path'] for r in files]),
        }
        def read(path, limit):
            if path.name in pointers:
                data = json.dumps(pointers[path.name]).encode()
            else:
                data = {'manifest.json': sdk, 'native-manifest.json': native}.get(path.name, b'x')
            mode = 0o755 if path.name == 'script_host.py' else 0o600 if path.name.endswith('.json') else 0o644
            return data, dict(full9=[0, 0, mode], sha256=b._sha(data))
        p.read = read
        self.assertEqual(len(p.forward_sources()), 139)
        pointers['journal.json']['complete'] = False
        with self.assertRaisesRegex(ValueError, 'forward_native_journal'):
            p.forward_sources()
        pointers['.sdk-compat-overlay.json']['manifestSha256'] = 'mismatch'
        with self.assertRaisesRegex(ValueError, 'forward_sdk_pointer'):
            p.forward_sources()


if __name__ == '__main__':
    unittest.main()
