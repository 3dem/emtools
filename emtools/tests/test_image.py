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

    def _mrc(self, root, name, shape, voxel_size=None, stack=False):
        import numpy as np
        import mrcfile
        path = os.path.join(root, name)
        with mrcfile.new(path) as mrc:
            mrc.set_data(np.zeros(shape, dtype=np.float32))
            if stack:
                mrc.set_image_stack()
            if voxel_size:
                mrc.voxel_size = voxel_size
        return path

    def test_header(self):
        """ Dimensions and pixel size from the header, without the data. """
        import numpy as np
        import mrcfile
        import tifffile
        from emtools.image import ImageHeader, STACK_2D, VOLUME

        with tempfile.TemporaryDirectory() as root:
            # Volume: any extension that is not a TIFF one is read as MRC
            vol = self._mrc(root, 'vol.rec', (4, 6, 8), voxel_size=1.35)
            h = Image.get_header(vol)
            self.assertIsInstance(h, ImageHeader)
            self.assertEqual(h.dims, (8, 6, 4))
            self.assertEqual(h.shape, (4, 6, 8))
            # The float32 of the header, without its noise (1.3500000238...)
            self.assertEqual(h.pixel_size, 1.35)
            self.assertEqual(h.voxel_size, (1.35, 1.35, 1.35))
            self.assertEqual(h.dtype, np.float32)
            self.assertEqual(h.spacegroup, 1)
            with mrcfile.open(vol) as mrc:
                self.assertEqual(Image.mrc_pixel_size(mrc), 1.35)

            # Different size per axis, and a float32 value above 16 A
            vol = self._mrc(root, 'tomo.mrc', (4, 6, 8), voxel_size=(21.44, 10.0, 5.5))
            h = Image.get_header(vol)
            self.assertEqual(h.voxel_size, (21.44, 10.0, 5.5))
            self.assertEqual(h.pixel_size, 21.44)
            self.assertEqual(Image.get_dimensions(vol), (8, 6, 4))
            self.assertEqual(Image.get_metadata(vol),
                             {'dataType': VOLUME, 'info': '8 x 6 x 4'})

            # Single image without pixel size
            img = self._mrc(root, 'mic.mrc', (6, 8))
            h = Image.get_header(img)
            self.assertEqual(h.dims, (8, 6, 1))
            self.assertEqual(h.shape, (6, 8))
            self.assertIsNone(h.pixel_size)
            self.assertIsNone(h.voxel_size)
            self.assertEqual(Image.get_dimensions(img), (8, 6))
            self.assertEqual(Image.get_metadata(img), {'info': '8 x 6'})
            with mrcfile.open(img) as mrc:
                self.assertIsNone(Image.mrc_pixel_size(mrc))

            # Stack of images: by its space group, or by the .mrcs extension
            stack = self._mrc(root, 'stack.mrc', (4, 6, 8), voxel_size=1.1, stack=True)
            h = Image.get_header(stack)
            self.assertEqual((h.dims, h.shape, h.spacegroup), ((8, 6, 4), (4, 6, 8), 0))
            self.assertEqual(Image.get_metadata(stack),
                             {'dataType': STACK_2D, 'info': '8 x 6 x 4'})
            classes = self._mrc(root, 'classes.mrcs', (4, 6, 8))
            self.assertEqual(Image.get_metadata(classes)['dataType'], STACK_2D)
            cube = self._mrc(root, 'cube.mrc', (8, 8, 8), stack=True)
            self.assertEqual(Image.get_metadata(cube)['dataType'], VOLUME)

            # Truncated file: the header is still read, unless it is checked
            with open(vol, 'r+b') as f:
                f.truncate(os.path.getsize(vol) - 16)
            self.assertEqual(Image.get_header(vol).dims, (8, 6, 4))
            for func in (lambda: Image.get_header(vol, check_size=True),
                         lambda: Image.get_dimensions(vol),
                         lambda: Image.get_metadata(vol)):
                with self.assertRaises(ValueError):
                    func()

            # TIFF: one or several pages, no pixel size
            tif = os.path.join(root, 'movie.tiff')
            tifffile.imwrite(tif, np.zeros((3, 6, 8), dtype=np.uint8),
                             photometric='minisblack')
            h = Image.get_header(tif)
            self.assertEqual((h.dims, h.shape), ((8, 6, 3), (3, 6, 8)))
            self.assertIsNone(h.pixel_size)
            self.assertIsNone(h.spacegroup)
            self.assertEqual(Image.get_dimensions(tif), (8, 6, 3))
            tifffile.imwrite(tif, np.zeros((6, 8), dtype=np.uint8))
            self.assertEqual(Image.get_header(tif).shape, (6, 8))
            self.assertEqual(Image.get_dimensions(tif), (8, 6))

            self.assertIsNone(Image.get_dimensions(os.path.join(root, 'notes.txt')))

    def test_movie_dims(self):
        from emtools.metadata.misc import TomoFiles

        with tempfile.TemporaryDirectory() as root:
            movie = self._mrc(root, 'TS_1_001_0.0.mrc', (5, 6, 8))
            self.assertEqual(TomoFiles.movieDims(movie), (8, 6, 5))
            self.assertIsNone(TomoFiles.movieDims(os.path.join(root, 'missing.mrc')))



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

    def test_ctf_thumbnails(self):
        import numpy as np
        import mrcfile
        from emtools.image import Thumbnail

        with tempfile.TemporaryDirectory() as root:
            mics = self._project(root)
            # emwrap preprocessing: CTF images (ctffind output, 1 x 512 x 512)
            # in the job folder, plus a Relion-like ':mrc' suffix one
            job = 'Preprocess/job002'
            ctfs = [f'{job}/CTFs/mic_{i:03d}_ctf.mrc' for i in range(3)]
            for ctf in ctfs:
                os.makedirs(os.path.dirname(os.path.join(root, ctf)), exist_ok=True)
                with mrcfile.new(os.path.join(root, ctf)) as mrc:
                    mrc.set_data(np.random.normal(size=(1, 512, 512)).astype(np.float32))
            with open(os.path.join(root, job, 'micrographs.star'), 'w') as f:
                f.write('data_micrographs\nloop_\n_rlnMicrographName #1\n'
                        '_rlnCtfImage #2\n')
                f.write(''.join(f'{m} {c + (":mrc" if i == 2 else "")}\n'
                                for i, (m, c) in enumerate(zip(mics, ctfs))))

            ct = Thumbnail.CtfCache(root)
            self.assertEqual(ct.images(), ctfs)
            self.assertEqual(Thumbnail.MicrographCache(root).images(), mics)
            self.assertIsNone(ct.get(f'{job}/CTFs/missing_ctf.mrc', required=False))

            counts = ct.generate(ctfs, log=lambda m: None)
            self.assertEqual(counts['created'], 3)
            self.assertTrue(ct.path(ctfs[0]).endswith(
                os.path.join('.emhub', 'thumbnails', 'Preprocess', 'job002',
                             'CTFs', 'mic_000_ctf_thumb.jpg')))
            data, info = ct.load(ctfs[2] + ':mrc')
            self.assertTrue(data.startswith(b'\xff\xd8'))  # JPEG
            self.assertEqual(info['shape'], [512, 512])
            self.assertAlmostEqual(info['scale'], 2)

            removable = ct.removable_mrc(ctfs)
            self.assertEqual(len(removable), 3)
            for path, _ in removable:
                os.remove(path)
            self.assertEqual(ct.get(ctfs[1], required=False)[1]['shape'], [512, 512])
            self.assertEqual(ct.generate(ctfs, log=lambda m: None)['cached'], 3)
            # Micrograph thumbnails are not mixed with the CTF ones
            self.assertEqual(Thumbnail.MicrographCache(root).generate(
                mics, log=lambda m: None)['created'], 3)
