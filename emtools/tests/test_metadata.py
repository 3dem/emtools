# **************************************************************************
# *
# * Authors:     J.M. de la Rosa Trevin (delarosatrevin@gmail.com)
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
# **************************************************************************
import os
import unittest
import tempfile
import random
import time
import threading
import tempfile
from pprint import pprint
from datetime import datetime

from emtools.utils import Timer, Color, Pretty
from emtools.metadata import (StarFile, SqliteFile, EPU, StarMonitor, RelionStar,
                              Table, WarpXml)
from emtools.jobs import BatchManager
from emtools.tests import testpath

from .star_pipeline_tester import StarPipelineTester

# Try to load starfile library to launch some comparisons
try:
    import starfile
except:
    starfile = None

try:
    import emtable
except:
    emtable = None


class TestStarFile(unittest.TestCase):
    """
    Tests for StarFile class.
    """

    def _checkColumns(self, table, columnNames):
        for colName, col in zip(columnNames, table.getColumns()):
            self.assertEqual(colName, col.getName())

    def test_empty_table(self):
        """ A data block without columns (e.g. 'data_global' written for an
        empty table) has no rows and does not take the next table columns. """
        with tempfile.TemporaryDirectory() as tmp:
            fn = os.path.join(tmp, 'empty.star')
            with open(fn, 'w') as f:
                f.write("\ndata_global\n\ndata_TS_01\n\nloop_\n"
                        "_rlnA #1\n_rlnB #2\n1 2\n3 4\n")
            t = StarFile.getTableFromFile('global', fn)
            self.assertEqual(t.getColumnNames(), [])
            self.assertEqual(len(t), 0)
            with StarFile(fn) as sf:
                self.assertEqual(sf.getTableSize('global'), 0)
                self.assertEqual(sf.getTableSize('TS_01'), 2)
            t = StarFile.getTableFromFile('TS_01', fn)
            self.assertEqual(t.getColumnNames(), ['rlnA', 'rlnB'])
            self.assertEqual(len(t), 2)

    def test_read_movieStar(self):
        """
        Read a star file with several blocks
        """
        movieStar = testpath('metadata', 'movie_frameImage.star')
        if movieStar is None:
            return

        expectedTables = {
            'general': {
                'columns': ['rlnImageSizeX', 'rlnImageSizeY', 'rlnImageSizeZ',
                            'rlnMicrographMovieName', 'rlnMicrographBinning',
                            'rlnMicrographOriginalPixelSize',
                            'rlnMicrographDoseRate',
                            'rlnMicrographPreExposure',
                            'rlnVoltage',
                            'rlnMicrographStartFrame',
                            'rlnMotionModelVersion'],
                'size': 1,
            },
            'global_shift': {
                'columns': ['rlnMicrographFrameNumber',
                            'rlnMicrographShiftX',
                            'rlnMicrographShiftY'],
                'size': 24,
            },
            'local_motion_model': {
                'columns': ['rlnMotionModelCoeffsIdx', 'rlnMotionModelCoeff'],
                'size': 36,
            },
            'hot_pixels': {
                'columns': ['rlnCoordinateX',
                            'rlnCoordinateY'],
                'size': 219,
            },
            'local_shift': {
                'columns': ['rlnMicrographFrameNumber',
                            'rlnCoordinateX',
                            'rlnCoordinateY',
                            'rlnMicrographShiftX',
                            'rlnMicrographShiftY'],
                'size': 600,
            }
        }

        with StarFile(movieStar) as sf:
            # Read table in a different order as they appear in file
            # also before the getTableNames() call that create the offsets
            t1 = sf.getTable('local_shift')
            self.assertGreater(len(t1), 0)
            t2 = sf.getTable('general')
            self.assertGreater(len(t2), 0)

            self.assertEqual(set(sf.getTableNames()),
                             set(expectedTables.keys()))

            for tableName, tableInfo in expectedTables.items():
                colNames = tableInfo.get('columns', {})
                if colNames:
                    t = sf.getTable(tableName)
                    size = tableInfo['size']
                    self.assertEqual(t.size(), size)
                    self.assertEqual(sf.getTableSize(tableName), size)
                    rows = [r for r in sf.iterTable(tableName)]
                    for r1, r2 in zip(rows, t):
                        self.assertEqual(r1, r2)
                        
                    self.assertEqual(len(rows), size)
                    self._checkColumns(t, colNames)

    def test_getTableRow(self):
        movieStar = testpath('metadata', 'movie_frameImage.star')
        if movieStar is None:
            return

        with StarFile(movieStar) as sf:
            t1 = sf.getTable('global_shift')  # 600 rows
            for i in [0, 1, 2, 23]:
                row = sf.getTableRow('global_shift', i)
                self.assertEqual(row, t1[i])

            t2 = sf.getTable('general')  # 1 row
            row = sf.getTableRow('general', 0)
            self.assertEqual(row, t2[0])

    def test_read_particlesStar(self):
        partStar = testpath('metadata', 'particles_1k.star')
        if partStar is None:
            return

        with StarFile(partStar) as sf:
            ptable = sf.getTable('particles')
            self.assertEqual(len(ptable), 1000)
            otable = sf.getTable('optics')
            self.assertEqual(len(otable), 1)

        ftmp = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.star')
        print(f">>>> {ftmp.name}")

        def _enlarge(inputStar, n):
            """ Enlarge input star file. """
            lines = []
            with open(inputStar) as f:
                for line in f:
                    ftmp.write(line)
                    if 'GridSquare' in line:
                        lines.append(line)
                for i in range(n):
                    for line in lines:
                        ftmp.write(line)
            ftmp.seek(0)

        n = 1000
        nn = 1000 * (n + 1)
        _enlarge(partStar, n)

        ftmp.close()

        print(Color.cyan(f"Testing starfile with {nn} particles"))

        t = Timer()
        tmpStar = ftmp.name

        with StarFile(tmpStar) as sf:
            t.tic()
            otable = sf.getTable('optics')
            t.toc('Read optics:')

            t.tic()
            size = sf.getTableSize('particles')
            t.toc(f'Counted {size} particles:')
            self.assertEqual(size, nn)

            t.tic()
            ptable = sf.getTable('particles')
            t.toc(f'Read {len(ptable)} particles:')
            self.assertEqual(len(ptable), nn)

        if emtable:
            t.tic()
            table = emtable.Table(fileName=tmpStar, tableName='particles')
            t.toc("Read with 'emtable'")

        if starfile:
            t.tic()
            df = starfile.read(tmpStar)
            t.toc("Read with 'starfile'")

        os.unlink(ftmp.name)

    def test_read_jobstar(self):
        jobStar = testpath('metadata', 'relion5_job002_job.star')
        if jobStar is None:
            return

        expected_values = {
            'bfactor': '150',
            'bin_factor': '1',
            'do_dose_weighting': 'Yes',
            'do_queue': 'No',
            'dose_per_frame': '1.277',
            'eer_grouping': '32',
            'first_frame_sum': '1',
            'fn_defect': '',
            'fn_gain_ref': 'Movies/gain.mrc',
            'gain_flip': 'No flipping (0)'
        }

        def _checkValues(t):
            values = {row.rlnJobOptionVariable: row.rlnJobOptionValue for row in t}
            for k, v in expected_values.items():
                #print(f"{k} = {v}")
                self.assertEqual(v, values[k])

        expected_tables = ['job', 'joboptions_values']
        with StarFile(jobStar) as sf:
            print(f"Tables: {sf.getTableNames()}")
            self.assertEqual(expected_tables, sf.getTableNames())
            t1 = sf.getTable('joboptions_values', guessType=False)
            _checkValues(t1)

        # Test that we can write values
        # with empty string and spaces
        ftmp = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.star')
        print(f">>>> Writting to {ftmp.name}")

        with StarFile(ftmp) as sf:
            sf.writeTable('joboptions', t1)

        ftmp.close()

        with StarFile(ftmp.name) as sf:
            t2 = sf.getTable('joboptions', guessType=False)
            _checkValues(t2)

        os.unlink(ftmp.name)

    def __test_star_streaming(self, monitorFunc, inputStreaming=True):
        partStar = testpath('metadata', 'particles_1k.star')
        if partStar is None:
            return

        N = 1000

        with StarFile(partStar) as sf:
            ptable = sf.getTable('particles')
            self.assertEqual(len(ptable), N)
            otable = sf.getTable('optics')
            self.assertEqual(len(otable), 1)

        ftmp = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.star')
        print(f">>>> Using temporary file: {ftmp.name}")

        def _write_star_parts():
            with StarFile(ftmp) as sfOut:
                sfOut.writeTable('optics', otable)
                if inputStreaming:
                    sfOut.writeHeader('particles', ptable)
                    u = int(random.uniform(5, 10))
                    s = u * 10
                    w = 0
                    for i, row in enumerate(ptable):
                        if i == s:
                            print(f"{w} rows written.")
                            ftmp.flush()
                            time.sleep(3)
                            u = int(random.uniform(5, 10))
                            s = i + u * 10
                            w = 0
                        sfOut.writeRow(row)
                        w += 1
                else:
                    sfOut.writeTable('particles', ptable)
                    w = len(ptable)

                print(f"{w} rows written.")

        th = threading.Thread(target=_write_star_parts)
        print(">>> Starting thread...")
        th.start()

        monitor = StarMonitor(ftmp.name, 'particles',
                              lambda row: row.rlnImageId,
                              timeout=30)

        totalCount = monitorFunc(monitor)
        self.assertEqual(totalCount, N)

        print("<<< Waiting for thread")
        th.join()

        ftmp.close()

        # Check output is what we expect
        with StarFile(ftmp.name) as sf:
            ptable = sf.getTable('particles')
            self.assertEqual(len(ptable), N)
            otable = sf.getTable('optics')
            self.assertEqual(len(otable), 1)

        os.unlink(ftmp.name)

    def test_star_monitor(self):
        """ Basic test checking that we are able to monitor a streaming
        generated star file. The final count of rows should be the
        same as the input one.
        """
        def _monitor(monitor):
            totalRows = 0
            while not monitor.timedOut():
                newRows = monitor.update()
                n = len(newRows)
                totalRows += n
                print(f"New rows: {n}")
                print(f"Last update: {Pretty.datetime(monitor.lastUpdate)} "
                      f"Last check: {Pretty.datetime(monitor.lastCheck)} "
                      f"No activity: {Pretty.delta(monitor.lastCheck - monitor.lastUpdate)}")
                time.sleep(5)
            return totalRows

        self.__test_star_streaming(_monitor)

    def test_star_batchmanager(self):
        """ Testing the creating of batches from an input star monitor
        using different batch sizes.
        """

        def _filename(row):
            """ Helper to get unique name from a particle row. """
            pts, stack = row.rlnImageName.split('@')
            return stack.replace('.mrcs', f'_p{pts}.mrcs')

        def _batchmanager(monitor, batchSize):
            totalFiles = 0

            with tempfile.TemporaryDirectory() as tmp:
                print(f"Using dir: {tmp}")

                batchMgr = BatchManager(batchSize, monitor.newItems(), tmp,
                                        itemFileNameFunc=_filename)

                for batch in batchMgr.generate():
                    files = len(os.listdir(batch['path']))
                    print(f"Batch {batch['id']} -> {batch['path']}, files: {files}")
                    totalFiles += files

            return totalFiles

        self.__test_star_streaming(lambda m: _batchmanager(m, 128))
        self.__test_star_streaming(lambda m: _batchmanager(m, 200))

    def test_star_pipeline(self):
        def _pipeline(monitor):
            with tempfile.TemporaryDirectory() as tmp:
                print(f"Using dir: {tmp}")
                p = StarPipelineTester(monitor.fileName, tmp)
                p.run()
                return p.totalItems

        #self.__test_star_streaming(_pipeline, inputStreaming=True)
        self.__test_star_streaming(_pipeline, inputStreaming=False)

    def test_table_offsets_cache(self):
        ftmp = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.star')
        ftmp.write("""
# version 50001

data_general

_rlnTomoSubTomosAre2DStacks                       1

# version 50001

data_optics

loop_ 
_rlnOpticsGroup #1 
_rlnOpticsGroupName #2 
           1 opticsGroup1 
           2 opticsGroup2 

# version 50001

data_particles

loop_ 
_rlnTomoName #1 
_rlnTomoParticleId #2 
TS_01            1 
TS_01            2 
TS_02            3 
""")
        ftmp.close()

        with StarFile(ftmp.name) as sf:
            self.assertEqual(sf.getTableNames(), ['general', 'optics', 'particles'])
            self.assertEqual(set(sf._offsets),
                             {'data_general', 'data_optics', 'data_particles'})

            # Read out of order to exercise seeking from cached offsets
            self.assertEqual(len(sf.getTable('particles')), 3)
            self.assertEqual(sf.getTable('general')[0].rlnTomoSubTomosAre2DStacks, 1)
            self.assertEqual(sf.getTableSize('optics'), 2)
            self.assertEqual(sf.getTableInfo('particles').getColumnNames(),
                             ['rlnTomoName', 'rlnTomoParticleId'])
            self.assertIsNone(sf.getTable('missing'))

        os.unlink(ftmp.name)

    def test_scan_chunks(self):
        """ Table names and sizes are found scanning the file in chunks,
        the same as reading it line by line (input without a binary
        buffer), with tables split between chunks. """
        cases = {
            'no_last_newline': ('data_a\n\nloop_\n_x #1\n_y #2\n1 2\n3 4\n\n'
                                'data_b\n\n_z 5\n\ndata_c\nloop_\n_x\n1\n2\n3',
                                {'a': 2, 'b': 1, 'c': 3}),
            'spaces_line': ('data_a\nloop_\n_x\n1\n2\n   \t\n3\n', {'a': 2}),
            'crlf': ('data_a\r\nloop_\r\n_x\r\n1\r\n2\r\n\r\n'
                     'data_b\r\nloop_\r\n_y\r\n7\r\n', {'a': 2, 'b': 1}),
            'empty_table': ('data_a\nloop_\n_x\n\ndata_b\nloop_\n_y\n1\n2\n  ',
                            {'a': 0, 'b': 2}),
            'quotes': ('data_a\nloop_\n_x\n"a b" 1\n2\n', {'a': 2}),
        }
        chunkSize = StarFile.SCAN_CHUNK_SIZE
        try:
            for name, (content, sizes) in cases.items():
                with tempfile.TemporaryDirectory() as tmp:
                    fn = os.path.join(tmp, f'{name}.star')
                    with open(fn, 'w', newline='') as f:
                        f.write(content)
                    with open(fn) as f:  # Line by line
                        with StarFile(f, closeFile=False) as sf:
                            sf._binaryFile = lambda: None
                            expected = (sf.getTableNames(), dict(sf._offsets),
                                        {t: sf.getTableSize(t) for t in sizes})
                    self.assertEqual(expected[2], sizes, name)
                    for size in (1, 5, 64, 1024):
                        StarFile.SCAN_CHUNK_SIZE = size
                        with StarFile(fn) as sf:
                            result = (sf.getTableNames(), dict(sf._offsets),
                                      {t: sf.getTableSize(t) for t in sizes})
                            # Tables can be read after counting
                            for t, n in sizes.items():
                                self.assertEqual(len(sf.getTable(t) or []), n)
                        self.assertEqual(result, expected, f'{name}, chunk {size}')
                        with StarFile(fn) as sf:  # Without the names
                            self.assertEqual(
                                {t: sf.getTableSize(t) for t in sizes}, sizes)
        finally:
            StarFile.SCAN_CHUNK_SIZE = chunkSize


class TestTable(unittest.TestCase):
    """Tests for Table.update and Table.filter."""

    @staticmethod
    def _sampleTable():
        t = Table(['rlnA', 'rlnB', 'rlnStatus'])
        t.addRowValues(1, 10, 'Scheduled')
        t.addRowValues(2, 20, 'Scheduled')
        t.addRowValues(3, 30, 'Finished')
        return t

    def test_update_constant(self):
        t = self._sampleTable()
        t.update('rlnB=100')
        self.assertEqual(t.size(), 3)
        for row in t:
            self.assertEqual(row.rlnB, 100)

    def test_update_from_column_expression(self):
        t = self._sampleTable()
        t.update('rlnB = rlnA * 10')
        self.assertEqual(t[0].rlnB, 10)
        self.assertEqual(t[1].rlnB, 20)
        self.assertEqual(t[2].rlnB, 30)

    def test_update_multiple_columns(self):
        t = self._sampleTable()
        t.update('rlnB = rlnA * 10, rlnStatus = "Updated"')
        self.assertEqual(t[0].rlnB, 10)
        self.assertEqual(t[0].rlnStatus, 'Updated')
        self.assertEqual(t[2].rlnB, 30)

    def test_update_later_assignments_see_earlier_updates(self):
        t = Table(['rlnA', 'rlnB', 'rlnC'])
        t.addRowValues(2, 0, 0)
        t.update('rlnB = rlnA * 10, rlnC = rlnB + 1')
        self.assertEqual(t[0].rlnB, 20)
        self.assertEqual(t[0].rlnC, 21)

    def test_update_whitespace_in_spec(self):
        t = self._sampleTable()
        t.update('  rlnB = rlnA * 10 ,  rlnStatus = "Updated"  ')
        self.assertEqual(t[1].rlnB, 20)
        self.assertEqual(t[1].rlnStatus, 'Updated')

    def test_update_returns_self(self):
        t = self._sampleTable()
        self.assertIs(t.update('rlnB=0'), t)

    def test_update_raises_on_invalid_spec(self):
        t = self._sampleTable()
        for spec in ['', 'rlnB', 'rlnB=1=2', 'rlnB==1']:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    t.update(spec)

    def test_update_raises_on_unknown_column(self):
        t = self._sampleTable()
        with self.assertRaisesRegex(ValueError, "not found"):
            t.update('missingCol=1')

    def test_filter_by_numeric_condition(self):
        t = self._sampleTable()
        t.filter('rlnA > 1')
        self.assertEqual(t.size(), 2)
        self.assertEqual([row.rlnA for row in t], [2, 3])

    def test_filter_by_string_condition(self):
        t = self._sampleTable()
        t.filter('rlnStatus == "Scheduled"')
        self.assertEqual(t.size(), 2)
        self.assertTrue(all(row.rlnStatus == 'Scheduled' for row in t))

    def test_filter_returns_self(self):
        t = self._sampleTable()
        self.assertIs(t.filter('rlnA > 0'), t)

    def test_filter_raises_on_empty_spec(self):
        t = self._sampleTable()
        with self.assertRaisesRegex(ValueError, "non-empty"):
            t.filter('   ')

    def test_filter_raises_on_bare_column_name(self):
        t = self._sampleTable()
        with self.assertRaisesRegex(ValueError, "column name only"):
            t.filter('rlnA')

    def test_update_then_filter_chaining(self):
        t = self._sampleTable()
        t.update('rlnB = rlnA * 10').filter('rlnB >= 20')
        self.assertEqual(t.size(), 2)
        self.assertEqual([row.rlnA for row in t], [2, 3])
        self.assertEqual([row.rlnB for row in t], [20, 30])


class TestRelionPipeline(unittest.TestCase):
    """Tests for reading and writing Relion pipeline STAR files."""

    def test_job_counter(self):
        """ The job counter is kept when it is higher than the last job
        (e.g. the last jobs were deleted), the job ids are not reused. """
        from emtools.jobs import Workflow
        wf = Workflow()
        wf.registerJob('Import/job002', status='Succeeded', alias='None',
                       jobtype='test', jobindex=2)
        wf.jobNextIndex = 10
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = os.path.join(tmp, 'default_pipeline.star')
            RelionStar.workflow_to_pipeline(wf, pipeline)
            self.assertEqual(RelionStar.pipeline_to_workflow(pipeline).jobNextIndex, 10)

            # A counter lower than the jobs is not used
            wf.jobNextIndex = 1
            RelionStar.workflow_to_pipeline(wf, pipeline)
            self.assertEqual(RelionStar.pipeline_to_workflow(pipeline).jobNextIndex, 3)


class TestRelionStarTomo(unittest.TestCase):
    """Tests for Relion tomography STAR file validation helpers."""

    def _write_star(self, tables):
        ftmp = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.star')
        with StarFile(ftmp.name, 'w') as sf:
            for table_name, table in tables.items():
                sf.writeTable(table_name, table, timeStamp=False, singleRow=len(table) <= 1)
        ftmp.close()
        return ftmp.name

    def test_isTomoOptimisationSet(self):
        opt_star = self._write_star({
            'optimisation_set': Table.fromDict({
                'rlnTomoParticlesFile': 'particles.star',
                'rlnTomoTomogramsFile': 'tomograms.star',
            }),
        })
        wrong_table = self._write_star({
            'global': Table.fromDict({'rlnTomoName': 'tomo1'}),
        })
        missing_link = self._write_star({
            'optimisation_set': Table.fromDict({'rlnTomoTomogramsFile': 'tomograms.star'}),
        })

        self.assertTrue(RelionStar.isTomoOptimisationSet(opt_star))
        self.assertFalse(RelionStar.isTomoOptimisationSet(wrong_table))
        self.assertFalse(RelionStar.isTomoOptimisationSet(missing_link))
        self.assertFalse(RelionStar.isTomoOptimisationSet(__file__))

        row = RelionStar.readTomoOptimisationSet(opt_star)[0]
        self.assertEqual(row.rlnTomoParticlesFile, 'particles.star')

        for fn in (opt_star, wrong_table, missing_link):
            os.unlink(fn)

    def test_isTomoParticles(self):
        particles_star = self._write_star({
            'particles': Table.fromDict({
                'rlnTomoName': 'tomo1',
                'rlnCoordinateX': 1.0,
                'rlnCoordinateY': 2.0,
                'rlnCoordinateZ': 3.0,
            }),
        })
        centered_star = self._write_star({
            'particles': Table.fromDict({
                'rlnTomoName': 'tomo1',
                'rlnCenteredCoordinateXAngst': 10.0,
                'rlnCenteredCoordinateYAngst': 20.0,
                'rlnCenteredCoordinateZAngst': 30.0,
            }),
        })
        missing_coords = self._write_star({
            'particles': Table.fromDict({'rlnTomoName': 'tomo1'}),
        })

        self.assertTrue(RelionStar.isTomoParticles(particles_star))
        self.assertTrue(RelionStar.isTomoParticles(centered_star))
        self.assertFalse(RelionStar.isTomoParticles(missing_coords))

        table = RelionStar.readTomoParticles(particles_star)
        self.assertEqual(table[0].rlnTomoName, 'tomo1')

        for fn in (particles_star, centered_star, missing_coords):
            os.unlink(fn)


class TestEPU(unittest.TestCase):
    """ Tests for EPU class. """

    def test_read_acquisition(self):
        fn = 'FoilHole_5850127_Data_5798426_5798428_20221104_061329.xml'
        xml = testpath('metadata', fn)
        if xml is None:
            return

        acq = EPU.get_acquisition(xml)
        self.assertTrue(all(k in acq for k in ['camera', 'instrument',
                                               'magnification', 'pixelSize', 'voltage']))
        self.assertEqual(acq['instrument']['id'], '3788')

    def test_read_session_info(self):
        sessionPath = os.environ.get('EPU_TEST_SESSION', '')
        if not sessionPath or not os.path.exists(sessionPath):
            print(f"Please define {Color.warn('EPU_TEST_SESSION')} pointing to "
                  f"an existing data folder and run the test again.")
        else:
            print(f">>> Getting session info from: {Color.bold(sessionPath)}")
            session = EPU.get_session_info(sessionPath)
            pprint(session)


class TestWarpXml(unittest.TestCase):
    """ Tests for WarpXml, on minimal movie xml files. """

    @staticmethod
    def _grid(tag, values, width=1, height=1):
        depth = len(values) // (width * height)
        nodes = ''.join(
            f'<Node X="{i % width}" Y="{(i // width) % height}" '
            f'Z="{i // (width * height)}" Value="{v}" />'
            for i, v in enumerate(values))
        return (f'<{tag} Width="{width}" Height="{height}" Depth="{depth}">'
                f'{nodes}</{tag}>')

    def _write(self, nFrames, dose, xs, ys, attrs='CTFResolutionEstimate="4.8"', **kw):
        content = (
            f'<Movie {attrs}><OptionsMovement>'
            f'<Param Name="DosePerAngstromFrame" Value="{dose}" />'
            f'<Param Name="Dimensions" Value="4096,4096,{nFrames}" />'
            f'</OptionsMovement>'
            f'{self._grid("GridMovementX", xs, **kw)}'
            f'{self._grid("GridMovementY", ys, **kw)}</Movie>')
        fd, fn = tempfile.mkstemp(suffix='.xml')
        with os.fdopen(fd, 'w') as f:
            f.write(content)
        self.addCleanup(os.unlink, fn)
        return WarpXml(fn)

    def test_get(self):
        xml = self._write(3, 1.0, [0, 0, 0], [0, 0, 0])
        self.assertEqual(xml.get('Movie', '@CTFResolutionEstimate'), '4.8')
        self.assertIsNone(xml.get('Movie', '@Missing'))
        self.assertEqual(xml.get('Movie', 'Nope', 'Deeper', default=0), 0)

    def test_getGrid(self):
        # 2x1 spatial grid, 2 frames: layout is (Depth, Height, Width)
        xml = self._write(2, 1.0, [1, 2, 3, 4], [0, 0, 0, 0], width=2)
        grid = xml.getGrid('Movie', 'GridMovementX')
        self.assertEqual(grid.shape, (2, 1, 2))
        self.assertEqual(grid[1, 0, 0], 3)
        self.assertEqual(grid[0, 0, 1], 2)

    def test_movieMotion(self):
        # Steps of 5, 0 and 5 Å: the length of the path
        xml = self._write(4, 2.0, [0, 3, 3, 0], [0, 4, 4, 0])
        self.assertAlmostEqual(xml.getMovieMotion(), 10.0)

    def test_movieMotion_resampled(self):
        # 2 control points over 5 frames: straight line, same path length
        xml = self._write(5, 1.0, [0, 8], [0, 0])
        self.assertAlmostEqual(xml.getMovieMotion(), 8.0)

    def test_movieMotion_single_node(self):
        xml = self._write(1, 1.0, [0.5], [0.5])
        self.assertEqual(xml.getMovieMotion(), 0.0)


class TestSqliteFile(unittest.TestCase):
    """
    Tests for StarFile class.
    """
    BASIC_TABLES = ['Properties', 'Classes', 'sqlite_sequence', 'Objects']

    def _checkColumns(self, table, columnNames):
        for colName, col in zip(columnNames, table.getColumns()):
            self.assertEqual(colName, col.getName())

    def test_readMovies(self):
        movieSqlite = testpath('metadata', 'scipion', 'movies.sqlite')
        if movieSqlite is None:
            return

        with SqliteFile(movieSqlite) as sf:
            self.assertEqual(sf.getTableNames(), self.BASIC_TABLES)

            self.assertEqual(sf.getTableSize('Objects'), 3775)

            props = [row for row in sf.iterTable('Properties')]
            self.assertEqual(len(props), 22)

            # Retrieve only 10 items starting from the beginning
            props2 = [row for row in sf.iterTable('Properties', limit=10)]
            self.assertEqual(len(props2), 10)

            # Retrieve all items starting from item 10th
            props3 = [row for row in sf.iterTable('Properties', start=9)]
            self.assertEqual(len(props3), len(props) - 9)
            self.assertEqual(props[9], props3[0])

    def test_getTableRow(self):
        movieSqlite = testpath('metadata', 'scipion', 'movies.sqlite')
        if movieSqlite is None:
            return

        with SqliteFile(movieSqlite) as sf:
            t1 = [row for row in sf.iterTable('Objects')]
            for i in [0, 1, 2, 3774]:
                row = sf.getTableRow('Objects', i)
                self.assertEqual(row, t1[i])

            t2 = [row for row in sf.iterTable('Properties')]
            for i in [0, 1, 20, 21]:
                row = sf.getTableRow('Properties', i)
                self.assertEqual(row, t2[i])

    def test_readParticles(self):
        t = Timer()

        partSqlite = testpath('metadata', 'scipion', 'particles.sqlite')
        if partSqlite is None:
            return

        with SqliteFile(partSqlite) as sf:
            self.assertEqual(sf.getTableNames(), self.BASIC_TABLES)

            t.tic()
            self.assertEqual(sf.getTableSize('Objects'), 130987)
            t.toc("Size of particles")

            rows = [r for r in sf.iterTable('Classes')]
            self.assertEqual(len(rows), 45)
