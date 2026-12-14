# **************************************************************************
# *
# * Authors:  J. M. de la Rosa Trevin (delarosatrevin@gmail.com)
# *
# * This program is free software; you can redistribute it and/or modify
# * it under the terms of the GNU General Public License as published by
# * the Free Software Foundation; either version 3 of the License, or
# * (at your option) any later version.
# *
# * This program is distributed in the hope that it will be useful,
# * but WITHOUT ANY WARRANTY; without even the implied warranty of
# * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# * GNU General Public License for more details.
# *
# * You should have received a copy of the GNU General Public License
# * along with this program; if not, write to the Free Software
# * Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA
# * 02111-1307  USA
# *
# *  All comments concerning this program package may be sent to the
# *  e-mail address 'delarosatrevin@gmail.com'
# *
# **************************************************************************

import os
import unittest
import time
from pprint import pprint

from emtools.utils import Timer, System, Path


class TestTimer(unittest.TestCase):

    def test_basics(self):
        t = Timer()
        time.sleep(1)
        t.toc()

        with Timer('Time in context:'):
            time.sleep(2)


class TestSystem(unittest.TestCase):
    def test_funcs(self):
        # Specs
        specs = System.specs()
        self.assertTrue('GPUs' in specs)
        self.assertTrue('CPUs' in specs)
        self.assertGreater(specs['CPUs'], 0)
        print(">>> CPUs: ", specs['CPUs'])
        print(">>> GPUs: ", specs['GPUs'])

        # Hostname
        h = System.hostname()
        print(">>> Hostname: ", h)
        self.assertTrue(bool(h))


class TestResourceMonitor(unittest.TestCase):
    def test_load_series(self):
        import os
        import tempfile
        from emtools.utils import ResourceMonitor

        with tempfile.TemporaryDirectory() as tmp:
            csvFile = os.path.join(tmp, 'run01.csv')
            with open(csvFile, 'w') as f:
                f.write('time,cpu,rss_gb,read_mbs\n')
                for i in range(10):
                    f.write(f"{i * 2},{i * 10},{i / 10},{'' if i < 4 else 1}\n")
            # Buckets of 4, 4 and 2 rows
            data = ResourceMonitor.load_series(csvFile, max_points=3)
            self.assertEqual(data['samples'], 10)
            series = data['series']
            self.assertEqual(series['time'], [0, 8, 16])
            self.assertEqual(series['cpu'], [15, 55, 85])  # mean
            self.assertEqual(series['rss_gb'], [0.3, 0.7, 0.9])  # max
            self.assertEqual(series['read_mbs'], [None, 1, 1])
            self.assertEqual(data['last']['time'], '18')

            open(csvFile, 'w').close()
            data = ResourceMonitor.load_series(csvFile)
            self.assertEqual(data, {'samples': 0, 'series': {}, 'last': None})

    def test_snapshot(self):
        import os
        import psutil
        from emtools.utils import ResourceMonitor

        s = ResourceMonitor.snapshot(os.getpid(), dt=0.1)
        self.assertEqual(s['pid'], os.getpid())
        self.assertGreaterEqual(s['procs'], 1)
        self.assertGreater(s['rss_gb'], 0)
        # The command line must contain match
        self.assertIsNone(ResourceMonitor.snapshot(os.getpid(), match='no-such-job-xyz'))
        # Take match from the real command line: sys.argv[0] is rewritten
        # by 'python -m unittest' and differs from it on macOS framework
        # builds (.../Python.app/Contents/MacOS/Python -m unittest ...)
        match = psutil.Process(os.getpid()).cmdline()[-1]
        self.assertIsNotNone(ResourceMonitor.snapshot(os.getpid(), dt=0.1,
                                                      match=match))



class TestPathFiles(unittest.TestCase):
    """ Path methods to read/write files shared between processes. """

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix='emtools_path_')
        self.file = os.path.join(self.tmp, 'data.json')

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_atomic(self):
        import json
        Path.writeJsonAtomic(self.file, {'a': 1}, indent=2)
        with open(self.file) as f:
            self.assertEqual({'a': 1}, json.load(f))
        txt = os.path.join(self.tmp, 'notes.txt')
        Path.writeTextAtomic(txt, 'hello')
        with open(txt) as f:
            self.assertEqual('hello', f.read())
        # A failed write keeps the old file and leaves no temporary files
        with self.assertRaises(TypeError):
            Path.writeJsonAtomic(self.file, {'a': object()})
        with open(self.file) as f:
            self.assertEqual({'a': 1}, json.load(f))
        self.assertEqual(['data.json', 'notes.txt'], sorted(os.listdir(self.tmp)))

    def test_signature(self):
        self.assertIsNone(Path.signature(self.file))
        Path.writeTextAtomic(self.file, 'one')
        sig = Path.signature(self.file)
        self.assertEqual(sig, Path.signature(self.file))
        Path.writeTextAtomic(self.file, 'two!')  # replaced: new inode/size
        self.assertNotEqual(sig, Path.signature(self.file))

    def test_same_path(self):
        link = os.path.join(self.tmp, 'link')
        os.symlink(self.tmp, link)
        self.assertTrue(Path.samePath(link, self.tmp))
        self.assertFalse(Path.samePath(link, self.file))

    def test_read_consistent(self):
        Path.writeTextAtomic(self.file, '{"ok": true}')
        calls = []

        def _reader(path):
            # The file changes during the first read
            calls.append(path)
            if len(calls) == 1:
                Path.writeTextAtomic(path, '{"ok": true}  ')
                return 'stale'
            with open(path) as f:
                return f.read().strip()

        self.assertEqual('{"ok": true}', Path.readConsistent(self.file, _reader, delay=0.01))
        self.assertEqual(2, len(calls))

        def _failing(path):
            raise ValueError("bad file")

        with self.assertRaises(ValueError):
            Path.readConsistent(self.file, _failing, retries=2, delay=0.01)
        with self.assertRaises(FileNotFoundError):
            Path.readConsistent(self.file + '.missing', open)
