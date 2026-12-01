"""
Read images as numpy arrays.

At SIRC we use the (internal) cde package, which also reads raw/hex formats.
Without it, we read common image formats with Pillow.
"""
import numpy as np

import logging

try:
  from cde.image import read_image, ImageType
except ImportError as e:
  # cde is installed but one of its dependencies isn't: say so, rather than reading raws with Pillow silently
  if e.name not in ('cde', 'cde.image'):
    logging.getLogger(__name__).warning("cde can't be imported (%s): images are read with Pillow, raw formats aren't", e)
  ImageType = None

  def read_image(image_path):
    from PIL import Image
    with Image.open(image_path) as image:
      return np.asarray(image), {"mode": image.mode}
