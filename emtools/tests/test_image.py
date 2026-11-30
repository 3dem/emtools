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
from emtools.metadata import StarFile, SqliteFile, EPU, StarMonitor
from emtools.jobs import BatchManager
from emtools.tests import testpath
from emtools.image import Image

from .star_pipeline_tester import StarPipelineTester


class TestImage(unittest.TestCase):
    """
    Tests for Image class.
    """

    def test_dimensions(self):
        """
        Read a star file with several blocks
        """
        names = ['May08_03.05.02.bin.mrc',
                 'gain.mrc',
                 '20170629_00021_frameImage.tiff']
        dims = [(1240, 1200, 50),
                (3710, 3838),
                (3710, 3838, 24)]
        files = [testpath('movies', n) for n in names]

        if any(f is None for f in files):
            return

        for f, d in zip(files, dims):
            self.assertEqual(Image.get_dimensions(f), d)



class TestMicrographCache(unittest.TestCase):
    """ Cached micrograph thumbnails of a project (emt-image --thumbnails). """

    def _project(self, root):
        import numpy as np
        import mrcfile
        open(os.path.join(root, 'default_pipeline.star'), 'w').close()
        mics = []
        for i in range(3):
            rel = f'Preprocess/job002/Micrographs/mic_{i:03d}.mrc'
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            with mrcfile.new(os.path.join(root, rel)) as mrc:
                mrc.set_data(np.random.normal(size=(600, 1000)).astype(np.float32))
                mrc.voxel_size = 1.1
            mics.append(rel)
        # The CTF job lists the micrographs of job002, it does not own them
        for job, star in [('Preprocess/job002', 'micrographs.star'),
                          ('CtfFind/job003', 'micrographs_ctf.star')]:
            os.makedirs(os.path.join(root, job), exist_ok=True)
            with open(os.path.join(root, job, star), 'w') as f:
                f.write('data_micrographs\nloop_\n_rlnMicrographName #1\n')
                f.write(''.join(f'{m}\n' for m in mics))
        return mics

    def test_thumbnails(self):
        from emtools.image import Thumbnail

        with tempfile.TemporaryDirectory() as root:
            mics = self._project(root)
            mt, job = Thumbnail.MicrographCache.from_path(os.path.join(root, 'CtfFind', 'job003'))
            self.assertEqual(job, os.path.join('CtfFind', 'job003'))
            self.assertEqual(mt.micrographs(job), [])
            mt, job = Thumbnail.MicrographCache.from_path(root)
            self.assertIsNone(job)
            self.assertEqual(mt.micrographs(), mics)

            counts = mt.generate(mics, log=lambda m: None)
            self.assertEqual(counts['created'], 3)
            self.assertTrue(mt.path(mics[0]).endswith(
                os.path.join('.emhub', 'thumbnails', 'Preprocess', 'job002',
                             'Micrographs', 'mic_000_thumb.jpg')))
            data, info = mt.load(mics[0])
            self.assertTrue(data.startswith(b'\xff\xd8'))  # JPEG
            self.assertEqual(info['shape'], [1000, 600])
            self.assertAlmostEqual(info['scale'], 1000 / 768)
            self.assertAlmostEqual(info['pixel_size'], 1.1, places=5)

            # Outdated thumbnail (newer micrograph) is not valid
            t = os.path.getmtime(mt.path(mics[1]))
            os.utime(mt.mic_path(mics[1]), (t + 10, t + 10))
            self.assertIsNone(mt.load(mics[1]))
            self.assertEqual(mt.generate(mics, log=lambda m: None)['created'], 1)

            # Removed micrographs keep their (valid) thumbnails
            removable = mt.removable_mrc(mics)
            self.assertEqual(len(removable), 3)
            for path, _ in removable:
                os.remove(path)
            self.assertEqual(mt.get(mics[2])[1]['shape'], [1000, 600])
            self.assertEqual(mt.generate(mics, log=lambda m: None)['cached'], 3)
            self.assertIsNone(mt.path('/outside/project/mic.mrc'))
