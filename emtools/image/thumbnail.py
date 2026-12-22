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

from doctest import OutputChecker
import io
import os
import glob
import json
import math
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import base64
import mrcfile
import tifffile

import PIL
from PIL import ImageFilter, ImageOps

from emtools.datatypes import STACK_2D, VOLUME

from emtools.utils import Path, Pretty


class Thumbnail:
    """ Create image thumbnails from different input types.
    Possible inputs:
        - PIL images
        - numpy arrays
        - MRC files
        - Other file formats that can be read with PIL
    """
    def __init__(self, **kwargs):
        self.max_size = kwargs.get('max_size', (512, 512))
        self.contrast_factor = kwargs.get('contrast_factor', None)
        self.gaussian_radius = kwargs.get('gaussian_radius', None)
        self.scale = 1.0
        self.output_format = kwargs.get('output_format', None)
        self.min_max = kwargs.get('min_max', None)
        self.std_threshold = kwargs.get('std_threshold', 0)

    def __format(self, pil_img):
        format = self.output_format

        if format:
            format_func = getattr(self, '_format_%s' % format, None)
            if format_func is None:
                raise Exception('Invalid output format: %s' % format)
            return format_func(pil_img)

        return pil_img

    def _format_base64(self, pil_img):
        img_io = io.BytesIO()
        pil_img.save(img_io, format='PNG')

        return base64.b64encode(img_io.getvalue()).decode("utf-8")

    def from_pil(self, pil_img):
        """ Convert a PIL image into Base64. """
        scale = 1.0
        w1, _ = pil_img.size
        if self.max_size is not None:
            pil_img.thumbnail(self.max_size)
            w2, _ = pil_img.size
            scale = w1 / w2

        self.scale = scale

        if self.contrast_factor is not None:
            pil_img = ImageOps.autocontrast(pil_img, cutoff=self.contrast_factor)

        if self.gaussian_radius is not None:
            pil_img = pil_img.filter(
                ImageFilter.GaussianBlur(radius=self.gaussian_radius))

        return self.__format(pil_img)

    def from_path(self, path):
        """ Read the image path as a PIL image and encode it as base64.
        """
        try:
            img = PIL.Image.open(path)
            encoded = self.from_pil(img)
            img.close()
        except:
            encoded = ''

        return encoded

    def from_array(self, imageArray):

        if self.min_max:
            iMin, iMax = self.min_max
            array = imageArray
        else:
            if self.std_threshold > 0:
                array = np.asarray(imageArray, dtype=np.float64)
                imean = array.mean()
                isd = array.std()
                isdTh = self.std_threshold * isd
                minTh = imean - isdTh
                maxTh = imean + isdTh
                array[array < minTh] = minTh
                array[array > maxTh] = maxTh
            else:
                array = imageArray

            iMax = array.max()
            iMin = array.min()

        im255 = ((array - iMin) / (iMax - iMin) * 255).astype(np.uint8)

        pil_img = PIL.Image.fromarray(im255)

        return self.from_pil(pil_img)

    def from_mrc(self, mrc_path):
        """ Convert real float32 mrc to base64.
        Convert to int8 first, then scale with Pillow.
        """
        mrc_img = mrcfile.open(mrc_path, permissive=True)

        if mrc_img.is_volume():
            imfloat = mrc_img.data[0, :, :]
        else:
            imfloat = mrc_img.data

        result = self.from_array(imfloat)
        mrc_img.close()

        return result

    @staticmethod
    def Micrograph(**kwargs):
        """ Shortcut method with presets for Micrograph thumbnail.
        All settings can be overwritten with kwargs.
        """
        defaults = {
            'output_format': 'base64',
            'max_size': (512, 512),
            'contrast_factor': 0.15,
            'std_threshold': 1
        }
        defaults.update(kwargs)
        return Thumbnail(**defaults)

    @staticmethod
    def Psd(**kwargs):
        """ Shortcut method with presets for PSD thumbnails.
        All settings can be overwritten with kwargs.
        """
        defaults = {
            'output_format': 'base64',
            'max_size': (128, 128),
            'contrast_factor': 1
        }
        defaults.update(kwargs)
        return Thumbnail(**defaults)

    @staticmethod
    def Tilt(**kwargs):
        """ Shortcut method with presets for the thumbnails of tilt images,
        that are low dose: use it on bin_array() of the tilt.
        All settings can be overwritten with kwargs.
        """
        defaults = {
            'output_format': None,
            'max_size': (512, 512),
            'contrast_factor': 0.5,
            'std_threshold': 2,
            'gaussian_radius': 1.0
        }
        defaults.update(kwargs)
        return Thumbnail(**defaults)

    @staticmethod
    def bin_array(array, size):
        """ Block-average a 2D array to about twice the given size, which
        removes most of the shot noise of a low dose image. """
        f = max(1, max(array.shape) // (2 * size))
        h, w = (array.shape[0] // f) * f, (array.shape[1] // f) * f
        binned = array[:h, :w].astype(np.float32)
        return binned.reshape(h // f, f, w // f, f).mean(axis=(1, 3))

    @staticmethod
    def _preview_stack_indices(n):
        """Return 4 frame indices: first, two equally spaced, last."""
        if n <= 1:
            return [0, 0, 0, 0]
        if n == 2:
            return [0, 0, 1, 1]
        if n == 3:
            return [0, 1, 1, 2]
        return [
            0,
            int(round((n - 1) / 3)),
            int(round(2 * (n - 1) / 3)),
            n - 1,
        ]

    @staticmethod
    def _array_to_uint8(array):
        i_min = array.min()
        i_max = array.max()
        if i_max == i_min:
            return np.zeros(array.shape, dtype=np.uint8)
        return ((array - i_min) / (i_max - i_min) * 255).astype(np.uint8)

    @staticmethod
    def _montage_grid(pil_images, cols, pad=2, bg_color=(255, 255, 255)):
        w, h = pil_images[0].size
        rows = (len(pil_images) + cols - 1) // cols
        canvas_w = cols * w + (cols + 1) * pad
        canvas_h = rows * h + (rows + 1) * pad
        montage = PIL.Image.new('RGB', (canvas_w, canvas_h), bg_color)

        for i, img in enumerate(pil_images):
            row, col = divmod(i, cols)
            x = pad + col * (w + pad)
            y = pad + row * (h + pad)
            if img.mode != 'RGB':
                img = img.convert('RGB')
            montage.paste(img, (x, y))

        return montage

    @staticmethod
    def _volume_slice_montage(data):
        im255 = Thumbnail._array_to_uint8(data)
        _, y, x = im255.shape
        z = im255.shape[0]

        ximg = PIL.Image.fromarray(im255[:, :, x // 2])
        yimg = PIL.Image.fromarray(im255[:, y // 2, :])
        zimg = PIL.Image.fromarray(im255[z // 2, :, :])

        xw, xh = ximg.size
        yw, yh = yimg.size
        pad = 2
        canvas_w = (xw + yw) + (3 * pad)
        canvas_h = (xh + yh) + (3 * pad)
        montage = PIL.Image.new('RGB', (canvas_w, canvas_h), (255, 255, 255))

        montage.paste(ximg.convert('RGB'), (pad, pad))
        montage.paste(zimg.convert('RGB'), (pad, xh + 2 * pad))
        montage.paste(yimg.convert('RGB'), (xw + 2 * pad, xh + 2 * pad))

        return montage

    @staticmethod
    def _stack_frame_montage(data):
        n = data.shape[0]
        im255 = Thumbnail._array_to_uint8(data)
        indices = Thumbnail._preview_stack_indices(n)
        images = [PIL.Image.fromarray(im255[i, :, :]) for i in indices]
        return Thumbnail._montage_grid(images, cols=2)

    @staticmethod
    def _mrc_is_stack(mrc, image_lower):
        if image_lower.endswith('.mrcs'):
            return True
        if len(mrc.data.shape) < 3:
            return False
        if mrc.is_volume():
            return False
        if mrc.is_image_stack():
            return True
        return True

    @staticmethod
    def Preview(imagePath, **kwargs):
        imageLower = imagePath.lower()
        thumb = Thumbnail.Micrograph(max_size=(256, 256))

        if not (Path.isImage(imagePath) or Path.isEmImage(imagePath)):
            raise Exception("Can not generate preview for: %s" % imagePath)

        if Path.isImage(imagePath):
            return thumb.from_path(imagePath)

        if imageLower.endswith('.mrc') or imageLower.endswith('.mrcs'):
            with mrcfile.open(imagePath, permissive=True) as mrc:
                data = mrc.data
                if len(data.shape) == 2:
                    return thumb.from_array(data)

                if len(data.shape) != 3:
                    raise Exception("Invalid dimensions: %s" % (data.shape,))

                preview_thumb = Thumbnail(
                    max_size=(256, 256), output_format='base64')

                if Thumbnail._mrc_is_stack(mrc, imageLower):
                    montage = Thumbnail._stack_frame_montage(data)
                else:
                    montage = Thumbnail._volume_slice_montage(data)

                return preview_thumb.from_pil(montage)

        raise Exception("Can not generate preview for: %s" % imagePath)

    # Cached micrograph thumbnails of a project, e.g. Thumbnail.MicrographCache(root)
    class MicrographCache:
        """
        Cached thumbnails of the micrographs of a (Relion-like) processing project.

        The thumbnail of a micrograph is stored in the project folder as::

            <root>/.emhub/thumbnails/<micrograph path without extension>_thumb.jpg

        (e.g. Preprocess/job002/Micrographs/mic_001.mrc ->
        .emhub/thumbnails/Preprocess/job002/Micrographs/mic_001_thumb.jpg), a JPEG
        whose comment is a JSON with:

        - scale: micrograph pixels per thumbnail pixel (to draw coordinates)
        - shape: [width, height] of the micrograph in pixels
        - pixel_size: of the micrograph in Å (from its header, None if unknown)

        The thumbnail is valid while it is newer than its micrograph, or if the
        micrograph was removed (the thumbnail is then all that is left of it).
        """
        FOLDER = os.path.join('.emhub', 'thumbnails')
        SUFFIX = '_thumb.jpg'
        MAX_SIZE = 768
        QUALITY = 85
        # STAR files with the micrographs of a job, and the column with them
        STAR_PATTERNS = ['micrographs*.star', 'corrected_micrographs.star']
        LABEL = 'rlnMicrographName'
        PROJECT_FILE = 'default_pipeline.star'

        def __init__(self, root, max_size=None, quality=None):
            self.root = os.path.abspath(root)
            self.max_size = max_size or self.MAX_SIZE
            self.quality = quality or self.QUALITY

        # ---------------------- Paths ---------------------------------------
        def mic_path(self, mic_path):
            """ Full path of a micrograph (relative to the project or absolute). """
            return os.path.normpath(os.path.join(self.root, mic_path))

        def _rel(self, mic_path):
            """ Path of the micrograph relative to the project root, None if it
            is outside the project. """
            rel = os.path.relpath(self.mic_path(mic_path), self.root)
            return None if rel == '..' or rel.startswith('..' + os.sep) else rel

        def path(self, mic_path):
            """ Thumbnail path of a micrograph, None if outside the project
            (not cached). """
            rel = self._rel(mic_path)
            if rel is None:
                return None
            return os.path.join(self.root, self.FOLDER,
                                os.path.splitext(rel)[0] + self.SUFFIX)

        # ---------------------- Thumbnails ----------------------------------
        # The JPEG comment (COM segment) is written and read here, since
        # Pillow only supports writing it from version 9.4
        @staticmethod
        def _add_comment(data, comment):
            """ JPEG bytes with a COM segment (comment bytes) after the SOI. """
            if data[:2] != b'\xff\xd8':
                raise Exception("Not a JPEG image")
            return (data[:2] + b'\xff\xfe' + (len(comment) + 2).to_bytes(2, 'big')
                    + comment + data[2:])

        @staticmethod
        def _comment(data):
            """ Bytes of the first COM segment of a JPEG, None if there is none. """
            i = 2
            while i + 4 <= len(data) and data[i] == 0xFF:
                marker = data[i + 1]
                if marker in (0xD9, 0xDA):  # end of image, start of scan
                    break
                size = int.from_bytes(data[i + 2:i + 4], 'big')
                if marker == 0xFE:
                    return data[i + 4:i + 2 + size]
                i += 2 + size
            return None

        @classmethod
        def _info(cls, data):
            """ Metadata (comment JSON) of a JPEG thumbnail, None if missing. """
            try:
                info = json.loads(cls._comment(data))
                return info if 'scale' in info else None
            except Exception:
                return None

        def load(self, mic_path):
            """ (jpeg bytes, info) of the cached thumbnail, None if there is no
            valid one (missing, older than its micrograph or without info). """
            thumb = self.path(mic_path)
            if not thumb or not os.path.exists(thumb):
                return None
            mic = self.mic_path(mic_path)
            if os.path.exists(mic) and os.path.getmtime(thumb) < os.path.getmtime(mic):
                return None
            with open(thumb, 'rb') as f:
                data = f.read()
            info = self._info(data)
            return (data, info) if info else None

        def create(self, mic_path, save=True, strict=False):
            """ Compute the thumbnail of a micrograph: (jpeg bytes, info).
            It is saved in the cache if possible (errors writing it are ignored,
            the thumbnail is then only returned, unless strict). """
            mic = self.mic_path(mic_path)
            with mrcfile.open(mic, permissive=True) as mrc:
                array = mrc.data[0] if mrc.data.ndim == 3 else mrc.data
                pixel_size = Image.mrc_pixel_size(mrc)
                ys, xs = array.shape
                thumb = self._thumbnail()
                img = thumb.from_array(array)

            info = {'scale': thumb.scale, 'shape': [xs, ys], 'pixel_size': pixel_size}
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=self.quality)
            data = self._add_comment(buf.getvalue(), json.dumps(info).encode())

            if save and (path := self.path(mic_path)):
                tmp = f'{path}.{os.getpid()}.tmp'
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(tmp, 'wb') as f:
                        f.write(data)
                    os.replace(tmp, path)  # atomic, readers never see half files
                    # Not older than its micrograph (e.g. clock skew between hosts)
                    if (micTime := os.path.getmtime(mic)) > os.path.getmtime(path):
                        os.utime(path, (micTime, micTime))
                except OSError:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    if strict:
                        raise
            return data, info

        def mtime(self, mic_path):
            """ Modification time of a micrograph or, if it was removed, of
            its thumbnail (not older than the micrograph). None if neither
            exists. """
            for path in [self.mic_path(mic_path), self.path(mic_path)]:
                if path and os.path.exists(path):
                    return os.path.getmtime(path)
            return None

        def _thumbnail(self):
            """ Thumbnail (PIL image output) used to create the cached ones. """
            return Thumbnail.Micrograph(max_size=(self.max_size, self.max_size),
                                        output_format=None)

        def get(self, mic_path, required=True):
            """ (jpeg bytes, info) of a micrograph thumbnail, from the cache or
            computed (and cached). If not required, None is returned when there
            is neither the micrograph nor a valid thumbnail (instead of failing
            to read the micrograph). """
            if cached := self.load(mic_path):
                return cached
            if not required and not os.path.exists(self.mic_path(mic_path)):
                return None
            return self.create(mic_path)

        # ---------------------- Project / jobs ------------------------------
        @classmethod
        def from_path(cls, path, **kwargs):
            """ (MicrographCache, job) for a project folder (job is None)
            or for a job folder inside a project (job relative to the root). """
            path = os.path.abspath(path)
            root = path
            while not os.path.exists(os.path.join(root, cls.PROJECT_FILE)):
                parent = os.path.dirname(root)
                if parent == root:
                    raise Exception(f"No project ({cls.PROJECT_FILE}) found for: {path}")
                root = parent
            job = None if root == path else os.path.relpath(path, root)
            return cls(root, **kwargs), job

        def images(self, job=None):
            """ Images (paths relative to the root) of a job, or of all the
            jobs of the project, from the LABEL column of their micrographs STAR
            files. Only the images inside the job folder are taken (the ones it
            produced, e.g. not the input micrographs listed by a CTF job). """
            from emtools.metadata import StarFile

            if job:
                jobs = [job]
            else:
                jobs = sorted(os.path.relpath(d, self.root)
                              for d in glob.glob(os.path.join(self.root, '*', 'job*'))
                              if os.path.isdir(d))
            mics = set()
            for j in jobs:
                prefix = j.rstrip(os.sep) + os.sep
                stars = set()
                for pattern in self.STAR_PATTERNS:
                    stars.update(glob.glob(os.path.join(self.root, j, pattern)))
                for star in sorted(stars):
                    with StarFile(star) as sf:
                        if 'micrographs' not in sf.getTableNames():
                            continue
                        for row in sf.iterTable('micrographs', guessType=False):
                            name = getattr(row, self.LABEL, None)
                            if name and (rel := self._rel(name)) and rel.startswith(prefix):
                                mics.add(rel)
            return sorted(mics)

        def micrographs(self, job=None):
            """ Micrographs of a job or of the project, see images(). """
            return self.images(job)

        def generate(self, mics, threads=4, log=print):
            """ Create the missing (or outdated) thumbnails of the micrographs.
            Return the counters: created, cached, missing (no micrograph nor
            thumbnail) and failed. """
            counts = {'created': 0, 'cached': 0, 'missing': 0, 'failed': 0}

            def _one(mic):
                if self.load(mic):
                    return 'cached'
                if not os.path.exists(self.mic_path(mic)):
                    return 'missing'
                try:
                    self.create(mic, strict=True)
                    if self.load(mic):
                        return 'created'
                    log(f"ERROR: {mic}: the saved thumbnail is not valid: "
                        f"{self.path(mic)}")
                    return 'failed'
                except Exception as e:
                    log(f"ERROR: {mic}: {e}")
                    return 'failed'

            with ThreadPoolExecutor(max_workers=max(1, threads)) as executor:
                for i, result in enumerate(executor.map(_one, mics), start=1):
                    counts[result] += 1
                    if i % 100 == 0 or i == len(mics):
                        log(f"  {i}/{len(mics)} {counts}")
            return counts

        def removable_mrc(self, mics):
            """ (path, size) of the micrographs that can be removed: their
            thumbnail is valid and made from them (same shape). """
            result = []
            for mic in mics:
                path = self.mic_path(mic)
                if not os.path.exists(path) or not (cached := self.load(mic)):
                    continue
                shape = list(Image.get_header(path).dims[:2])
                if cached[1].get('shape') == shape:
                    result.append((path, os.path.getsize(path)))
            return result

    # Cached CTF images (power spectra) of a project, e.g. Thumbnail.CtfCache(root)
    class CtfCache(MicrographCache):
        """
        Cached thumbnails of the CTF images (power spectra, rlnCtfImage of the
        micrographs STAR files) of a processing project, as MicrographCache::

            <root>/.emhub/thumbnails/<CTF image path without extension>_thumb.jpg

        (e.g. External/job002/CTFs/mic_001_ctf.mrc ->
        .emhub/thumbnails/External/job002/CTFs/mic_001_ctf_thumb.jpg). They are
        made with the PSD thumbnail settings, with the size shown in EMhub, so
        the CTF .mrc files of old projects can be removed.
        """
        LABEL = 'rlnCtfImage'
        MAX_SIZE = 256

        def mic_path(self, mic_path):
            """ Full path of a CTF image (without the Relion ':mrc' suffix). """
            if mic_path.endswith(':mrc'):
                mic_path = mic_path[:-4]
            return super().mic_path(mic_path)

        def _thumbnail(self):
            return Thumbnail.Psd(max_size=(self.max_size, self.max_size),
                                 output_format=None)


class ImageHeader(namedtuple('ImageHeader',
                             ['dims', 'shape', 'pixel_size', 'voxel_size',
                              'dtype', 'spacegroup'])):
    """ What the header of an image file says, read without the image data
    (see Image.get_header).

    Attributes:
        dims: (x, y, z) as written in the header, always three values
            (MRC: nx, ny, nz; TIFF: width, height, number of pages).
        shape: shape of the data array in numpy order, e.g. (z, y, x) for a
            volume or a stack and (y, x) for a single image.
        pixel_size: pixel size in Å (X axis), or None if the header has none.
        voxel_size: (x, y, z) in Å, or None unless the three are set.
        dtype: numpy dtype of the data (None if the MRC mode is unknown).
        spacegroup: MRC space group (0 for images and stacks, 1 or more for
            volumes), None for TIFF files.
    """
    __slots__ = ()


class Image:
    MRC_EXTS = ('.mrc', '.mrcs')
    TIFF_EXTS = ('.tif', '.tiff', '.eer', '.gain')

    @staticmethod
    def _angstroms(value):
        """ A size of an MRC header (float32) as a float, or None if it is
        not set (zero, negative or not a number). """
        try:
            # Shortest decimal of the float32: 1.35, not 1.350000023841858
            value = float(str(np.float32(value)))
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) and value > 0 else None

    @staticmethod
    def mrc_pixel_size(mrc):
        """ Pixel size (Å, X axis) of an open mrcfile, or None if its header
        does not have it. For a file that is not open, use get_header. """
        try:
            return Image._angstroms(mrc.voxel_size.x)
        except Exception:
            return None

    @staticmethod
    def get_header(imagePath, permissive=True, check_size=False):
        """ Read the header of an image file, and not its data, as an
        ImageHeader (dims, shape, pixel_size, voxel_size, dtype, spacegroup).

        TIFF-like files (.tif, .tiff, .eer, .gain) are read as TIFF and any
        other file as MRC (.mrc, .mrcs, .st, .rec, .map, ...).

        Args:
            imagePath: path of the image file.
            permissive: accept MRC files with a non-standard header.
            check_size: raise ValueError if an MRC file is shorter than its
                header says (truncated), as reading its data would do.
        """
        if imagePath.lower().endswith(Image.TIFF_EXTS):
            with tifffile.TiffFile(imagePath) as tif:
                page = tif.pages[0]
                x, y = int(page.imagewidth), int(page.imagelength)
                n = len(tif.pages)
                return ImageHeader((x, y, n), (n, y, x) if n > 1 else (y, x),
                                   None, None, page.dtype, None)

        with mrcfile.open(imagePath, header_only=True,
                          permissive=permissive) as mrc:
            h = mrc.header
            dims = (int(h.nx), int(h.ny), int(h.nz))
            shape = mrcfile.utils.data_shape_from_header(h)
            try:
                dtype = mrcfile.utils.data_dtype_from_header(h)
            except ValueError:  # unknown mode in a permissive read
                if check_size:
                    raise
                dtype = None
            if check_size:
                expected = (1024 + int(h.nsymbt)  # main + extended header
                            + dims[0] * dims[1] * dims[2] * dtype.itemsize)
                actual = os.path.getsize(imagePath)
                if actual < expected:
                    raise ValueError(f"MRC file is truncated: expected "
                                     f"{expected} bytes, found {actual}")
            vs = mrc.voxel_size
            voxel = tuple(Image._angstroms(v) for v in (vs.x, vs.y, vs.z))
            return ImageHeader(dims, shape, voxel[0],
                               voxel if all(voxel) else None,
                               dtype, int(h.ispg))

    @staticmethod
    def _mrc_data_type(header, image_lower):
        """ STACK_2D or VOLUME of a 3D MRC file, from its ImageHeader. """
        if image_lower.endswith('.mrcs'):
            return STACK_2D
        if len(header.shape) == 3:
            return STACK_2D if header.spacegroup == 0 else VOLUME
        return None

    @staticmethod
    def get_metadata(imagePath):
        """Return structured metadata for EM image files, or None."""
        imageLower = imagePath.lower()
        if imageLower.endswith(Image.MRC_EXTS):
            # Only the header is read; a truncated file is still an error
            header = Image.get_header(imagePath, permissive=False,
                                      check_size=True)
            dims = header.shape[::-1]
            if len(dims) == 2:
                x, y = dims
                return {
                    'info': f'{x} x {y}',
                }
            if len(dims) == 3:
                x, y, third = dims
                is_cube = x == y == third
                data_type = VOLUME if is_cube else Image._mrc_data_type(header, imageLower)
                if data_type == VOLUME:
                    return {
                        'dataType': data_type,
                        'info': f'{x} x {y} x {third}',
                    }
                return {
                    'dataType': STACK_2D,
                    'info': f'{x} x {y} x {third}',
                }
            return None

        if imageLower.endswith(Image.TIFF_EXTS):
            dims = Image.get_dimensions(imagePath)
            if len(dims) == 2:
                x, y = dims
                return {
                    'info': f'{x} x {y}',
                }
            if len(dims) == 3:
                x, y, n = dims
                return {
                    'dataType': STACK_2D,
                    'info': f'{x} x {y} x {n}',
                }
        return None

    @staticmethod
    def get_dimensions(imagePath):
        """ (x, y) of a single image or (x, y, n) of a stack or volume, from
        the header of an MRC or TIFF-like file. None for other files. """
        imageLower = imagePath.lower()
        if imageLower.endswith(Image.MRC_EXTS):
            # Check the file size, as reading the data would do, so a
            # truncated file is still reported as an error
            dims = Image.get_header(imagePath, permissive=False,
                                    check_size=True).dims
        elif imageLower.endswith(Image.TIFF_EXTS):
            dims = Image.get_header(imagePath).dims
        else:
            return None
        # Same as data.shape[::-1]: a single image is 2D
        return dims if dims[2] > 1 else dims[:2]

    @staticmethod
    def get_array(imagePath):
        imageLower = imagePath.lower()
        if imageLower.endswith('.mrc') or imageLower.endswith('.mrcs'):
            with mrcfile.open(imagePath) as mrc:
                return mrc.data
        elif (imageLower.endswith('.tif') or
              imageLower.endswith('.tiff') or
              imageLower.endswith('.eer') or
              imageLower.endswith('.gain')):
            with tifffile.TiffFile(imagePath) as tif:
                return tif.asarray()
        return None

    @staticmethod
    def _fourier_output_size(size, scale):
        """Return rounded output size for a given scale factor."""
        return max(1, int(round(size * scale)))

    @staticmethod
    def _fourier_axis_slices(in_size, out_size):
        """Return source/destination slices for DC-centered crop or pad.

        The DC component lives at in_size // 2 in the shifted spectrum, so the
        crop/pad is centered there rather than on the array geometric center.
        This keeps even and odd input/output sizes aligned correctly.
        """
        if out_size <= in_size:
            src_start = in_size // 2 - out_size // 2
            dst_start = 0
            length = out_size
        else:
            src_start = 0
            dst_start = out_size // 2 - in_size // 2
            length = in_size
        return src_start, dst_start, length

    @staticmethod
    def _is_volume(imagePath, array):
        """Return True when a 3D array should be treated as a volume."""
        if array.ndim != 3:
            return False

        if Path.exists(imagePath):
            metadata = Image.get_metadata(imagePath)
            if metadata and metadata.get('dataType') == VOLUME:
                return True

        z, y, x = array.shape
        return z == y == x

    @staticmethod
    def _fourier_rescale(image, scale):
        """Resize an n-D image by Fourier cropping or zero-padding."""
        shape = image.shape
        new_shape = tuple(Image._fourier_output_size(s, scale) for s in shape)

        if new_shape == shape:
            return np.array(image, copy=True)

        if not np.iscomplexobj(image):
            return Image._fourier_rescale_real(image, new_shape)

        spectrum = np.fft.fftshift(np.fft.fftn(image))
        resized = np.zeros(new_shape, dtype=spectrum.dtype)

        src_slices = []
        dst_slices = []
        for in_size, out_size in zip(shape, new_shape):
            src_start, dst_start, length = Image._fourier_axis_slices(
                in_size, out_size)
            src_slices.append(slice(src_start, src_start + length))
            dst_slices.append(slice(dst_start, dst_start + length))

        resized[tuple(dst_slices)] = spectrum[tuple(src_slices)]

        # Preserve average intensity when changing the number of pixels.
        amp = np.prod(new_shape) / np.prod(shape)
        result = np.real(np.fft.ifftn(np.fft.ifftshift(resized * amp)))

        if np.issubdtype(image.dtype, np.floating):
            return result.astype(image.dtype, copy=False)
        return result

    @staticmethod
    def _fourier_rescale_real(image, new_shape):
        """ _fourier_rescale of a real image with the half spectrum (rfftn),
        which needs about half the memory and time (e.g. for big maps). """
        shape = image.shape
        spectrum = np.fft.rfftn(image)
        # All axes but the last one are full: crop/pad them DC-centered
        axes = tuple(range(image.ndim - 1))
        spectrum = np.fft.fftshift(spectrum, axes=axes)
        half_shape = tuple(new_shape[:-1]) + (new_shape[-1] // 2 + 1,)
        resized = np.zeros(half_shape, dtype=spectrum.dtype)

        src_slices = []
        dst_slices = []
        for in_size, out_size in zip(shape[:-1], new_shape[:-1]):
            src_start, dst_start, length = Image._fourier_axis_slices(
                in_size, out_size)
            src_slices.append(slice(src_start, src_start + length))
            dst_slices.append(slice(dst_start, dst_start + length))
        # The last axis has the non-negative frequencies only
        length = min(shape[-1] // 2, new_shape[-1] // 2) + 1
        src_slices.append(slice(0, length))
        dst_slices.append(slice(0, length))

        resized[tuple(dst_slices)] = spectrum[tuple(src_slices)]
        del spectrum
        resized = np.fft.ifftshift(resized, axes=axes)

        # Preserve average intensity when changing the number of pixels.
        amp = np.prod(new_shape) / np.prod(shape)
        result = np.fft.irfftn(resized, s=new_shape) * amp

        if np.issubdtype(image.dtype, np.floating):
            return result.astype(image.dtype, copy=False)
        return result

    @staticmethod
    def fourier_crop(imagePath, scale):
        """Resize an image by Fourier cropping or padding.

        Args:
            imagePath: Path to a supported image file.
            scale: Output-size multiplier per axis (e.g. 0.5 halves the size).

        Returns:
            Rescaled numpy array with the same dimensionality as the input.
        """
        array = Image.get_array(imagePath)
        if array is None:
            raise ValueError("Unsupported image format: %s" % imagePath)
        if scale <= 0:
            raise ValueError("Scale must be positive, got: %s" % scale)

        if array.ndim == 2:
            return Image._fourier_rescale(array, scale)

        if array.ndim == 3:
            if Image._is_volume(imagePath, array):
                return Image._fourier_rescale(array, scale)

            return np.stack(
                [Image._fourier_rescale(array[i], scale)
                 for i in range(array.shape[0])],
                axis=0,
            )

        raise ValueError("Expected 2D or 3D image, got shape: %s" % (array.shape,))
