"""Exercise small screenshot encoding and the bounded host capture protocol."""
import base64
import importlib.util
import io
import json
from pathlib import Path
import shlex
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib


ROOT = Path(__file__).resolve().parents[1] / 'addons' / 'light-preview'


def load(name):
    spec = importlib.util.spec_from_file_location('light_' + name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


converter = load('preview_capture')
remote = load('preview_remote')
ROW = {'device_id': 3, 'container_id': 'a' * 64,
       'instance_id': '01234567-89ab-cdef-0123-456789abcdef', 'resource_tag': 'b' * 12}


def raw(width, height, fmt=3, pixel=b'\x11\x55\x99', colourspace=0):
    return struct.pack('<IIII', width, height, fmt, colourspace) + pixel * (width * height)


def decoded(png):
    assert png[:8] == remote.PNG_START
    offset, encoded = 8, bytearray()
    while offset < len(png):
        size = struct.unpack('>I', png[offset:offset + 4])[0]
        kind = png[offset + 4:offset + 8]
        body = png[offset + 8:offset + 8 + size]
        checksum = struct.unpack('>I', png[offset + 8 + size:offset + 12 + size])[0]
        assert checksum == zlib.crc32(kind + body)
        if kind == b'IHDR':
            width, height, depth, colour, _, _, _ = struct.unpack('>IIBBBBB', body)
            assert depth == 8
        elif kind == b'IDAT':
            encoded.extend(body)
        offset += size + 12
    assert offset == len(png)
    channels = {2: 3, 6: 4}[colour]
    pixels = zlib.decompress(encoded)
    stride = 1 + width * channels
    assert len(pixels) == height * stride
    assert all(pixels[y * stride] == 0 for y in range(height))
    return width, height, channels, b''.join(pixels[y * stride + 1:(y + 1) * stride]
                                           for y in range(height))


def frame(width=160, height=320):
    return converter.thumbnail(raw(width, height), max(width, height))[0]


def captured(row, png=None):
    png = frame() if png is None else png
    width, height = struct.unpack('>II', png[16:24])
    return {**row, 'capture_started_monotonic': 5, 'width': width, 'height': height,
            'png_base64': base64.b64encode(png).decode()}


class Converter(unittest.TestCase):
    def test_default_is_320_pixels_and_explicit_edge_is_respected(self):
        source = raw(1200, 600)
        png, info = converter.thumbnail(source)
        self.assertEqual(decoded(png)[:2], (320, 160))
        self.assertEqual((info['source_width'], info['source_height']), (1200, 600))
        self.assertEqual(decoded(converter.thumbnail(source, 480)[0])[:2], (480, 240))
        self.assertEqual(decoded(converter.thumbnail(source, 640)[0])[:2], (640, 320))

    def test_small_input_is_not_upscaled(self):
        png, _ = converter.thumbnail(raw(17, 7), 640)
        self.assertEqual(decoded(png)[:2], (17, 7))

    def test_all_supported_pixel_formats_keep_colour_and_alpha(self):
        cases = ((1, b'\x10\x20\x30\x40', b'\x10\x20\x30\x40'),
                 (2, b'\x10\x20\x30\x00', b'\x10\x20\x30\xff'),
                 (3, b'\x10\x20\x30', b'\x10\x20\x30'),
                 (4, b'\x00\xf8', b'\xff\x00\x00'),
                 (5, b'\x30\x20\x10\x40', b'\x10\x20\x30\x40'))
        for fmt, pixel, expected in cases:
            with self.subTest(fmt=fmt):
                png, _ = converter.thumbnail(raw(2, 1, fmt, pixel))
                self.assertEqual(decoded(png)[3], expected * 2)

    def test_downsample_uses_the_same_centred_source_pixels(self):
        width, height = 130, 65
        pixels = b''.join(bytes((x, y, (x + y) % 256))
                          for y in range(height) for x in range(width))
        source = struct.pack('<IIII', width, height, 3, 0) + pixels
        out_w, out_h, channels, result = decoded(converter.thumbnail(source, 64)[0])
        expected = b''.join(bytes((min(width - 1, ((2*x+1)*width)//(2*out_w)),
                                  min(height - 1, ((2*y+1)*height)//(2*out_h)),
                                  (min(width - 1, ((2*x+1)*width)//(2*out_w)) +
                                   min(height - 1, ((2*y+1)*height)//(2*out_h))) % 256))
                            for y in range(out_h) for x in range(out_w))
        self.assertEqual((out_w, out_h, channels), (64, 32, 3))
        self.assertEqual(result, expected)

    def test_colourspace_metadata_is_preserved(self):
        self.assertIn(b'sRGB', converter.thumbnail(raw(1, 1, colourspace=1))[0])
        self.assertNotIn(b'sRGB', converter.thumbnail(raw(1, 1))[0])

    def test_invalid_headers_payloads_and_edges_fail(self):
        cases = (b'', b'\0' * 15, raw(0, 1), struct.pack('<IIII', 1, 1, 99, 0),
                 raw(1, 1, colourspace=2), struct.pack('<IIII', 2**31, 2**31, 1, 0),
                 raw(1, 1)[:-1], raw(1, 1) + b'extra')
        for value in cases:
            with self.subTest(value=value[:16]), self.assertRaises(ValueError):
                converter.thumbnail(value)
        for edge in (True, False, None, 63, 641, 1.5, '320'):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                converter.thumbnail(raw(1, 1), edge)

    def test_read_raw_rejects_truncation_and_trailing_data(self):
        value = raw(5, 3)
        self.assertEqual(converter.read_raw(io.BytesIO(value)), value)
        for broken in (value[:-1], value + b'!', value[:12]):
            with self.subTest(size=len(broken)), self.assertRaises(ValueError):
                converter.read_raw(io.BytesIO(broken))

    def test_cli_default_and_explicit_edge(self):
        for args, shape in (([], (320, 160)), (['480'], (480, 240))):
            run = subprocess.run([sys.executable, '-B', str(ROOT/'preview_capture.py'), *args],
                                 input=raw(640, 320), capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(decoded(run.stdout)[:2], shape)
            self.assertEqual(json.loads(run.stderr)['width'], shape[0])
        for args in (['63'], ['641'], ['320.0'], ['320', '480']):
            run = subprocess.run([sys.executable, '-B', str(ROOT/'preview_capture.py'), *args],
                                 input=raw(2, 1), capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout, b'')
            self.assertNotIn(b'Traceback', run.stderr)


class Remote(unittest.TestCase):
    def request(self, **overrides):
        return {'devices': [dict(ROW)], 'converter': 'EXACT CONVERTER SOURCE', **overrides}

    def test_capture_passes_edge_as_argument_and_checks_identity_twice(self):
        png = frame()
        with patch.object(remote, 'identity', return_value=['same']) as identity, \
             patch.object(remote.subprocess, 'run', return_value=SimpleNamespace(
                 returncode=0, stdout=png)) as run:
            result = remote.capture(ROW, 'unchanged source', 320)
        self.assertEqual(identity.call_count, 2)
        self.assertEqual(base64.b64decode(result['png_base64']), png)
        pipeline = run.call_args.args[0][-1]
        self.assertEqual(shlex.split(pipeline.split(' | ', 1)[1]),
                         ['python3', '-c', 'unchanged source', '320'])
        self.assertEqual(run.call_args.args[0][:7],
                         ['timeout', '-s', 'KILL', '12', 'bash', '-o', 'pipefail'])

    def test_invalid_edge_is_rejected_before_io(self):
        for edge in (False, None, 63, 641, '320', 320.0):
            with self.subTest(edge=edge), patch.object(remote, 'identity') as observe:
                with self.assertRaises(ValueError):
                    remote.capture(ROW, 'source', edge)
                observe.assert_not_called()

    def test_unstable_runtime_and_malformed_png_are_errors(self):
        for png in (b'', remote.PNG_START + remote.PNG_END, frame(321, 100),
                    frame()[:-1], frame() + b'garbage', frame().replace(b'IHDR', b'FAKE', 1)):
            with self.subTest(size=len(png)), patch.object(remote, 'identity', return_value=['same']), \
                 patch.object(remote.subprocess, 'run', return_value=SimpleNamespace(
                     returncode=0, stdout=png)):
                result = remote.capture(ROW, 'source')
                self.assertIn('error', result)
                self.assertNotIn('png_base64', result)
        with patch.object(remote, 'identity', side_effect=[['first'], ['changed']]), \
             patch.object(remote.subprocess, 'run', return_value=SimpleNamespace(
                 returncode=0, stdout=frame())):
            self.assertIn('error', remote.capture(ROW, 'source'))

    def test_grid_default_is_serial_320_without_source_rewriting(self):
        workers = []
        class Pool:
            def __init__(self, *, max_workers): workers.append(max_workers)
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def map(self, fn, rows): return map(fn, rows)
        source = 'def thumbnail(raw, max_edge=480): pass'
        with patch.object(remote, 'ThreadPoolExecutor', Pool), \
             patch.object(remote, 'capture', side_effect=lambda row, converter, edge: captured(row)) as capture, \
             patch.object(remote.time, 'monotonic', return_value=10):
            result = remote.run(self.request(converter=source))
        self.assertEqual(workers, [1])
        self.assertEqual(capture.call_args.args, (ROW, source, 320))
        self.assertEqual(result['frames'][0]['capture_age_seconds'], 5)
        self.assertNotIn('capture_started_monotonic', result['frames'][0])

    def test_single_defaults_to_480_and_returns_png_bytes(self):
        png = frame(240, 480)
        with patch.object(remote, 'capture', side_effect=lambda row, converter, edge: captured(row, png)) as cap:
            self.assertEqual(remote.run(self.request(single_png=True)), png)
        self.assertEqual(cap.call_args.args[2], 480)
        with patch.object(remote, 'capture', side_effect=lambda row, converter, edge: captured(row)) as cap:
            remote.run(self.request(max_edge=320, single_png=True))
        self.assertEqual(cap.call_args.args[2], 320)

    def test_failed_grid_preserves_error_shape_and_failed_single_raises(self):
        failed = {**ROW, 'error': 'generic failure'}
        with patch.object(remote, 'capture', return_value=failed):
            self.assertEqual(remote.run(self.request()), {'frames': [failed]})
            with self.assertRaises(ValueError): remote.run(self.request(single_png=True))

    def test_invalid_request_never_captures(self):
        second = {**ROW, 'device_id': 4}
        requests = [None, [], {}, self.request(extra=True), self.request(devices=[]),
                    self.request(devices=[ROW, ROW]), self.request(devices=[ROW, second], single_png=True),
                    self.request(devices=[False]), self.request(devices=[{**ROW, 'device_id': True}]),
                    self.request(devices=[{**ROW, 'container_id': 'wrong'}]),
                    self.request(converter=b'not text'), self.request(converter='x'*32769)]
        requests += [self.request(max_edge=edge) for edge in (False, 63, 641, None, '320', 320.0)]
        requests += [self.request(single_png=mode) for mode in ('yes', 1, None)]
        with patch.object(remote, 'capture') as capture:
            for request in requests:
                with self.subTest(request=str(request)[:80]), self.assertRaises(ValueError):
                    remote.run(request)
            capture.assert_not_called()

    def test_main_single_success_is_binary_and_failure_is_generic(self):
        for fail in (False, True):
            out, err = io.BytesIO(), io.StringIO()
            output = io.TextIOWrapper(out, encoding='utf-8')
            request = io.BytesIO(json.dumps(self.request(single_png=True)).encode())
            effect = RuntimeError('/private/path secret details') if fail else None
            with patch.object(remote.sys, 'stdin', SimpleNamespace(buffer=request)), \
                 patch.object(remote.sys, 'stdout', output), patch.object(remote.sys, 'stderr', err), \
                 patch.object(remote, 'capture', side_effect=effect,
                              return_value=captured(ROW)):
                code = remote.main()
                output.flush()
                result = out.getvalue()
            self.assertEqual(code, int(fail))
            if fail:
                self.assertEqual(result, b'')
                self.assertEqual(json.loads(err.getvalue()), {'error': 'device_preview_capture_failed'})
                self.assertNotIn('private', err.getvalue())
                self.assertNotIn('Traceback', err.getvalue())
            else:
                self.assertEqual(result, frame())
                self.assertEqual(err.getvalue(), '')


if __name__ == '__main__':
    unittest.main()
