# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow"]
# ///
"""
Draws the photos of this example, and writes the labels that go with them, as COCO files: uv run make_photos.py
They are drawn, not taken: nobody's street, nobody's face.
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SIZE = (640, 400)
RED, BLUE, YELLOW, GRAY = (190, 50, 45), (45, 85, 180), (215, 170, 40), (92, 92, 96)

# name: (noise, [(label, x, y, w, h, color)], [flat areas: (label, x, y, w, h)])
PHOTOS = {
  "crossing": (6, [("car", 60, 210, 170, 80, RED), ("cyclist", 300, 180, 60, 110, YELLOW), ("person", 470, 170, 36, 110, GRAY)],
               [("road", 380, 320, 160, 60), ("sky", 40, 30, 200, 80)]),
  "alley": (14, [("person", 220, 160, 44, 130, BLUE)], [("wall", 380, 170, 180, 90)]),
  "park": (4, [("cyclist", 120, 190, 64, 104, RED), ("car", 400, 215, 160, 76, BLUE)], [("sky", 300, 20, 220, 90)]),
}


def draw(noise, objects, seed):
  image = Image.new("RGB", SIZE, (176, 184, 194))
  canvas = ImageDraw.Draw(image)
  canvas.rectangle((0, 140, *SIZE), fill=(138, 134, 130))
  canvas.rectangle((0, 280, *SIZE), fill=(74, 76, 80))
  for label, x, y, w, h, color in objects:
    canvas.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=12, fill=color)
  pixels = np.asarray(image) + np.random.default_rng(seed).normal(0, noise, (SIZE[1], SIZE[0], 1))
  return Image.fromarray(pixels.clip(0, 255).astype("uint8"))


def coco(boxes_of):
  labels = sorted({box[0] for boxes in boxes_of.values() for box in boxes})
  annotations = [(image, box) for image, boxes in enumerate(boxes_of.values(), 1) for box in boxes]
  return {
    "images": [{"id": i, "file_name": f"street/{name}.jpg", "width": SIZE[0], "height": SIZE[1]} for i, name in enumerate(boxes_of, 1)],
    "categories": [{"id": i, "name": label} for i, label in enumerate(labels, 1)],
    "annotations": [{"id": i, "image_id": image, "category_id": labels.index(label) + 1, "bbox": box} for i, (image, (label, *box)) in enumerate(annotations, 1)],
  }


for seed, (name, (noise, objects, _)) in enumerate(PHOTOS.items()):
  draw(noise, objects, seed).save(HERE / "photos/street" / f"{name}.jpg", quality=88)
for file, boxes_of in {
  "road-users": {name: [box[:5] for box in objects] for name, (_, objects, _) in PHOTOS.items()},
  "flat-areas": {name: areas for name, (_, _, areas) in PHOTOS.items()},
}.items():
  (HERE / "labels" / f"{file}.json").write_text(json.dumps(coco(boxes_of), indent=1) + "\n")
