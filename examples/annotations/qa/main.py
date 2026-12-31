"""
run(context) does one of two things, depending on what the batch gives it:
- a region of the photo (one_run_per: annotation): denoise it, and measure the noise left there;
- the whole photo: find the objects, and compare them with those people marked, if any.
"""
import json

import numpy as np
from PIL import Image, ImageFilter, ImageOps


def run(context):
  # Regions are in the pixels of the photo as shown: phones' photos need to be turned upright
  image = ImageOps.exif_transpose(Image.open(context.input_path)).convert("RGB")
  if context.annotation:
    return measure_noise(context, image)
  return score_detector(context, image)


def measure_noise(context, image):
  x, y, w, h = (context.annotation["region"][key] for key in "xywh")
  image = image.crop((x, y, x + w, y + h))
  result = image.filter(ImageFilter.GaussianBlur(context.params.get("strength", 1)))   # your algorithm
  result.save(context.output_dir / "denoised.png")
  return {"noise": round(float(np.asarray(result.convert("L")).std()), 3)}


def score_detector(context, image):
  found = detect(image)
  if context.annotations is None:   # the batch has no `annotations`
    log_boxes(context, image, found)
    return {"found": len(found)}
  log_boxes(context, image, with_groups(found, context.annotations))
  truth = [a["region"] for a in context.annotations]
  missed = [t for t in truth if not any(iou(t, box) > 0.5 for box in found)]
  false_alarms = [box for box in found if not any(iou(t, box) > 0.5 for t in truth)]
  return {"found": len(found), "missed": len(missed), "false_alarms": len(false_alarms)}


def iou(a, b):
  """How much two boxes overlap, from 0 to 1"""
  w = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
  h = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
  shared = max(w, 0) * max(h, 0)
  return shared / (a["w"] * a["h"] + b["w"] * b["h"] - shared)


def detect(image):
  """A toy detector: what's colorful is an object. It can't see people in gray. Yours goes here."""
  pixels = np.asarray(image.filter(ImageFilter.GaussianBlur(2))).astype(int)
  colorful = pixels.max(axis=2) - pixels.min(axis=2) > 60
  columns = np.flatnonzero(np.diff(np.pad(colorful.sum(axis=0) > 5, 1).astype(int)))
  boxes = []
  for left, right in zip(columns[::2], columns[1::2]):
    rows = np.flatnonzero(colorful[:, left:right].any(axis=1))
    boxes.append({"x": int(left), "y": int(rows[0]), "w": int(right - left), "h": int(rows[-1] - rows[0] + 1), "label": "object"})
  return boxes


def log_boxes(context, image, boxes):
  """For the web app: the photo, with these boxes over it"""
  image.save(context.output_dir / "photo.jpg")
  line = {"_step": 0, "key": "detections", "kind": "image", "index": 0, "path": "photo.jpg",
          "width": image.width, "height": image.height, "boxes": boxes}
  (context.output_dir / "media.jsonl").write_text(json.dumps(line) + "\n")


def with_groups(boxes, annotations):
  """Each group is a layer in the web app: people can keep only what's wrong"""
  def is_same(box, annotation):
    return iou(box, annotation["region"]) > 0.5
  def group_of(box):
    return "found" if any(is_same(box, a) for a in annotations) else "false alarm"
  def missed(annotation):
    box = {key: annotation["region"][key] for key in "xywh"}
    return {**box, "label": ", ".join(annotation["labels"]), "group": "missed"}
  return [
    *({**box, "group": group_of(box)} for box in boxes),
    *(missed(a) for a in annotations if not any(is_same(box, a) for box in boxes)),
  ]
