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
import argparse
import mrcfile
import numpy as np

from .thumbnail import Image, Thumbnail



def show2D(inputFile, **kwargs):
    import matplotlib.pyplot as plt
    size = kwargs.get('size', 512)
    print("size: ", size)
    thumb = Thumbnail(max_size=(size, size), contrast_factor=0.15, std_threshold=1)
    array = Image.get_array(inputFile)
    plt.imshow(thumb.from_array(array), cmap='gray')
    plt.axis('off')  # Optional: Turn off axis labels and ticks
    plt.show()


def fourier_crop(inputFile, scale):
    array = Image.get_array(inputFile)
    return Image.fourier_crop(inputFile, scale)


def save_array(array, outputFile):
    if outputFile.endswith('.mrc'):
        with mrcfile.new(outputFile, overwrite=True) as mrc:
            mrc.set_data(array)
    elif outputFile.endswith('.png'):
        thumb = Thumbnail(max_size=None, contrast_factor=0.15)#, std_threshold=1)
        pil_img = thumb.from_array(array)
        pil_img.save(outputFile)
    else:
        raise ValueError(f"Unsupported file type: {outputFile}")
    return outputFile


def compare_images(inputFile1, inputFile2):
    array1 = Image.get_array(inputFile1)
    array2 = Image.get_array(inputFile2)
    return np.array_equal(array1, array2)



def thumbnails(path, threads=4, remove_mrc=False, force=False, ctf=False):
    """ Create the cached micrograph thumbnails (or CTF images thumbnails,
    if ctf) of a project (all its jobs) or of a single job, and optionally
    remove the .mrc files that have a valid thumbnail. """
    from emtools.utils import Pretty

    cacheClass = Thumbnail.CtfCache if ctf else Thumbnail.MicrographCache
    name = 'CTF images' if ctf else 'Micrographs'
    mt, job = cacheClass.from_path(path)
    print(f"Project: {mt.root}" + (f", job: {job}" if job else ''))
    mics = mt.images(job)
    print(f"{name}: {len(mics)}, thumbnails in {os.path.join(mt.root, mt.FOLDER)}")
    counts = mt.generate(mics, threads=threads)
    print(f"Thumbnails: {counts}")

    if remove_mrc:
        removable = mt.removable_mrc(mics)
        total = sum(size for _, size in removable)
        print(f"{name} .mrc with a valid thumbnail: {len(removable)} "
              f"({Pretty.size(total)})")
        if not force:
            print("Dry run, nothing removed. Use --force to remove them.")
            return
        for fn, _ in removable:
            os.remove(fn)
        print(f"Removed {len(removable)} {name.lower()} ({Pretty.size(total)})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('path', metavar="IMAGE_PATH",
                   help="Image path (or project/job folder with --thumbnails)")
    p.add_argument('--show', '-s', action='store_true',
                   help="Show the image")
    p.add_argument('--max-size', '-m', type=int, default=512,
                   help="Size of the image")
    p.add_argument('--bin', '-b', type=float, default=None,
                  help="Bin factor for the image, using Fourier cropping. Bin 1 means no cropping, bin 2 means half the original size, etc.")
    p.add_argument('--output', '-o', type=str, default=None,
                  help="Output file name")
    p.add_argument('--compare', '-c', 
                  help="Compare the image with another image.")
    g = p.add_argument_group('Micrograph thumbnails')
    g.add_argument('--thumbnails', '-t', action='store_true',
                   help="Create the micrograph thumbnails of a project (all the "
                        "jobs with micrographs) or of a job folder, in "
                        "<project>/.emhub/thumbnails")
    g.add_argument('--ctf', action='store_true',
                   help="With --thumbnails, use the CTF images (rlnCtfImage, "
                        "power spectra) instead of the micrographs")
    g.add_argument('--threads', '-j', type=int, default=4,
                   help="Threads to create the thumbnails")
    g.add_argument('--remove-mrc', action='store_true',
                   help="Remove the micrographs (or CTF images) .mrc files that "
                        "have a valid thumbnail (dry run, use --force to remove them)")
    g.add_argument('--force', '-f', action='store_true',
                   help="Really remove the .mrc files with --remove-mrc")
    args = p.parse_args()

    if args.thumbnails:
        thumbnails(args.path, threads=args.threads, ctf=args.ctf,
                   remove_mrc=args.remove_mrc, force=args.force)
    elif args.show:
        show2D(args.path, size=args.max_size)
    elif args.bin:
        if args.bin > 1:
            scale = 1 / args.bin
            array = fourier_crop(args.path, scale)
            if args.output:
                save_array(array, args.output)
        else:
            print("Bin factor must be greater than 1")
    elif args.compare:
        if compare_images(args.path, args.compare):
            print("Images are the same")
        else:
            print("Images are different")
    else:
        print(Image.get_dimensions(args.path))


if __name__ == '__main__':
    main()
