"""Fresh epoch validation through an already-owned guest procfs mount."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from test_ui_reader_batch import BOOT, CID, NATIVE, stat, ui


class ProcTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        manager = Mock()
        manager._proc_start_time.side_effect = lambda row: int(row.rsplit(')', 1)[1].split()[19])
        reader = self.reader = ui.PersistentUiReader(manager, CID, None, None, threading.Event(), defer_start=True)
        reader.root = Path(tmp.name) / 'root'
        reader.pidns = 'pid:[1122]'
        reader.binding = dict(pid=44, pid_start=76, image='img', instance='qa', tag='x', epoch=NATIVE)
        reader._runtime_binding = Mock(return_value={k: v for k, v in reader.binding.items() if k != 'epoch'})
        self.proc = reader.root / 'proc'
        self.boot = self.proc / 'sys/kernel/random/boot_id'
        self.boot.parent.mkdir(parents=True)
        self.boot.write_text(BOOT + '\n')
        self.process(1, 'init', 76)
        self.process(123, 'system_server', 456)
        self.process(854, 'other', 999)
        info = self.proc.stat()
        reader._proc_mount = info.st_dev, info.st_ino

    def process(self, pid, name, start):
        path = self.proc / str(pid)
        (path / 'ns').mkdir(parents=True)
        (path / 'ns/pid').symlink_to(self.reader.pidns)
        (path / 'comm').write_text(name + '\n')
        (path / 'cmdline').write_bytes(name.encode() + b'\x00')
        (path / 'stat').write_text(stat(pid, start).replace('system_server', name))

    def test_native_digest_and_fresh_reads_on_both_sides_of_navigation(self):
        r = self.reader
        r.started = True
        r._helper = Mock()
        r.pipe = Mock(closed=False)
        r.pipe.navigation.return_value = b'{"schema":"xenoid.nav-node-proof/v1"}'
        with patch.object(r, '_proc_epoch', wraps=r._proc_epoch) as sample:
            r.navigation(r.manager, 0, None)
            self.assertEqual(sample.call_count, 2)
        self.assertEqual(r._runtime_binding.call_count, 2)
        self.assertEqual(r._helper.call_count, 2)
        r.manager._rootd_output.assert_not_called()
        self.boot.write_text('f' * 8 + BOOT[8:])
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            r._verify()

    def test_init_namespace_or_start_time_change_is_fatal(self):
        path = self.proc / '1/ns/pid'
        path.unlink()
        path.symlink_to('pid:[9988]')
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()
        path.unlink()
        path.symlink_to(self.reader.pidns)
        (self.proc / '1/stat').write_text(stat(1, 77))
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()

    def test_ambiguous_names_and_wrong_executable_never_fall_back(self):
        (self.proc / '123/cmdline').write_bytes(b'system_server_helper\x00')
        with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable'):
            self.reader._verify()
        (self.proc / '123/cmdline').write_bytes(b'system_server\x00')
        self.process(234, 'system_server', 567)
        with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable'):
            self.reader._verify()
        self.reader.manager._rootd_output.assert_not_called()

    def test_mount_or_runtime_change_fails_before_read(self):
        self.reader._runtime_binding.return_value['pid'] = 68
        with patch.object(self.reader, '_proc_epoch') as read:
            with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
                self.reader._verify()
            read.assert_not_called()
        self.reader._runtime_binding.return_value['pid'] = 44
        self.reader._proc_mount = (0, 0)
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()

    def test_replacement_during_probe_and_symlink_are_rejected(self):
        real_read = os.read
        def restart(fd, size):
            data = real_read(fd, size)
            if data.startswith(b'123 (system_server)'):
                (self.proc / '123/stat').write_text(stat(123, 457))
            return data
        with patch.object(ui.os, 'read', side_effect=restart):
            with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable'):
                self.reader._verify()
        self.boot.unlink()
        self.boot.symlink_to(self.proc / '123/stat')
        with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable'):
            self.reader._verify()
        self.reader.manager._rootd_output.assert_not_called()

    def test_stopping_and_timeout_during_scan_abort_without_a_second_probe(self):
        for stop in (False, True):
            self.reader.stopping.clear()
            now = [100]
            real_listdir = os.listdir
            def expire(fd):
                if stop:
                    self.reader.stopping.set()
                else:
                    now[0] = 106
                return real_listdir(fd)
            with patch.object(ui.time, 'monotonic', side_effect=lambda: now[0]), \
                    patch.object(ui.os, 'listdir', side_effect=expire) as ls:
                with self.assertRaisesRegex(ui.UiReaderError, 'stopping' if stop else 'epoch_unreadable'):
                    self.reader._verify()
                ls.assert_called_once()
        self.reader.manager._rootd_output.assert_not_called()

    def test_qualification_requires_real_proc_mount_and_native_match(self):
        r = self.reader
        r._proc_mount = None
        r._qualify_proc_mount()
        self.assertIsNone(r._proc_mount)
        mount = r.root.parent / 'mountinfo'
        mount.write_text('34 30 0:7 / /proc rw - proc proc rw\n')
        meta = Mock(st_mode=0o40755, st_dev=os.makedev(0, 7), st_ino=1)
        with patch.object(Path, 'lstat', return_value=meta), patch.object(r, '_proc_epoch') as sample:
            sample.return_value = '0' * 64
            with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
                r._qualify_proc_mount()
            self.assertIsNone(r._proc_mount)
            sample.return_value = NATIVE
            r._qualify_proc_mount()
            self.assertEqual(r._proc_mount, (meta.st_dev, 1))
