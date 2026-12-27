# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "pillow",
#   "numpy",
#   # "open_clip_torch", "torch": for real models, see README.md (the image installs them)
# ]
# ///
"""
The embeddings service of QA-Board's smart search (backend/backend/embeddings.py): images and texts in the same space,
with a CLIP-like model of open_clip. Three calls, all JSON:

    GET  /info                                   {"model": "ViT-B-32/laion2b_s34b_b79k", "dim": 512}
    POST /embed/images {"images": [base64 image]} {"embeddings": [[float] * dim]}
    POST /embed/texts  {"texts": [str]}           {"embeddings": [[float] * dim]}
    GET  /health                                 {"ok": true}

QABOARD_CLIP_MODEL picks the model, `<architecture>/<pretrained tag>` of open_clip (default ViT-B-32/laion2b_s34b_b79k),
or `hf-hub:<repo>` (e.g. hf-hub:timm/ViT-B-16-SigLIP), downloaded on first start into $HF_HOME. `toy/colors` is a model
without weights for tests and demos: colors and brightness only, texts by their color words.
QABOARD_EMBEDDINGS_DEVICE: cpu, cuda... (default: cuda when there is one). Port: QABOARD_EMBEDDINGS_PORT (8000).

Only the backend calls it: don't publish its port.
"""
import base64
import io
import json
import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from PIL import Image

logger = logging.getLogger("embeddings")

MAX_BODY_BYTES = 64 * 1024 ** 2
MAX_ITEMS = 256
MAX_TEXT_LENGTH = 1000


class ToyColors:
  """No weights: an image is its mean color, saturation and brightness; a text, the color words it names. For tests."""
  name = "toy/colors"
  WORDS = {
    "red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0), "cyan": (0, 1, 1),
    "magenta": (1, 0, 1), "purple": (0.5, 0, 1), "orange": (1, 0.5, 0), "white": (1, 1, 1), "gray": (0.5, 0.5, 0.5),
    "grey": (0.5, 0.5, 0.5), "black": (0, 0, 0), "dark": (0, 0, 0), "night": (0.05, 0.05, 0.15), "bright": (1, 1, 1),
    "sky": (0.4, 0.6, 1), "grass": (0.2, 0.7, 0.2),
  }
  dim = 4

  @staticmethod
  def vector(r: float, g: float, b: float) -> list:
    # brightness apart, so "dark" and "black" aren't the zero vector; a constant keeps every vector non-zero
    return [float(v) for v in (r - 0.5, g - 0.5, b - 0.5, (r + g + b) / 3 - 0.5 + 1e-3)]

  def images(self, images):
    return [self.vector(*(np.asarray(image.convert('RGB').resize((32, 32)), dtype=np.float32).reshape(-1, 3).mean(axis=0) / 255)) for image in images]

  def texts(self, texts):
    vectors = []
    for text in texts:
      # words without their punctuation: searches are captions ("a photo of red.", backend/embeddings.py)
      colors = [self.WORDS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in self.WORDS]
      vectors.append(self.vector(*np.mean(colors, axis=0)) if colors else [0.0, 0.0, 0.0, 1e-3])
    return vectors


class OpenClip:
  def __init__(self, spec: str, device: str):
    import torch
    import open_clip
    self.torch = torch
    self.device = device or ('cuda' if torch.cuda.is_available() else 'cpu')
    if spec.startswith('hf-hub:'):
      model, _, preprocess = open_clip.create_model_and_transforms(spec)
      self.tokenizer = open_clip.get_tokenizer(spec)
    else:
      architecture, _, pretrained = spec.partition('/')
      model, _, preprocess = open_clip.create_model_and_transforms(architecture, pretrained=pretrained or None)
      self.tokenizer = open_clip.get_tokenizer(architecture)
    self.model = model.to(self.device).eval()
    self.preprocess = preprocess
    self.name = spec
    with torch.no_grad():
      self.dim = int(self.model.encode_text(self.tokenizer(["a photo"]).to(self.device)).shape[-1])
    # one batch of images at a time: the GPU (or the CPU's threads) is shared anyway. Texts don't wait for it: someone
    # waits for their search, and the index job's batches of 16 images take seconds on CPUs (~9 s with ViT-L-14)
    self.images_lock = threading.Lock()
    self.texts_lock = threading.Lock()

  def images(self, images):
    batch = self.torch.stack([self.preprocess(image.convert('RGB')) for image in images]).to(self.device)
    with self.images_lock, self.torch.no_grad():
      return self.model.encode_image(batch).float().cpu().numpy().tolist()

  def texts(self, texts):
    tokens = self.tokenizer(texts).to(self.device)
    with self.texts_lock, self.torch.no_grad():
      return self.model.encode_text(tokens).float().cpu().numpy().tolist()


def load_model(spec: str, device: str = ''):
  if spec == ToyColors.name:
    return ToyColors()
  return OpenClip(spec, device)


def decode_image(data: str) -> Image.Image:
  image = Image.open(io.BytesIO(base64.b64decode(data, validate=True)))
  image.load()
  return image


def handler_for(model):
  class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def answer(self, status: int, body: dict):
      data = json.dumps(body).encode()
      self.send_response(status)
      self.send_header('Content-Type', 'application/json')
      self.send_header('Content-Length', str(len(data)))
      self.end_headers()
      self.wfile.write(data)

    def log_message(self, format, *args):
      logger.info("%s %s", self.address_string(), format % args)

    def do_GET(self):
      if self.path == '/info':
        return self.answer(200, {"model": model.name, "dim": model.dim})
      if self.path == '/health':
        return self.answer(200, {"ok": True})
      return self.answer(404, {"error": "GET /info or /health"})

    def do_POST(self):
      length = int(self.headers.get('Content-Length') or 0)
      if not 0 < length <= MAX_BODY_BYTES:
        return self.answer(413, {"error": f"The body is 1 to {MAX_BODY_BYTES} bytes"})
      try:
        body = json.loads(self.rfile.read(length))
      except ValueError:
        return self.answer(400, {"error": "Expected JSON"})
      key, embed = {'/embed/images': ('images', model.images), '/embed/texts': ('texts', model.texts)}.get(self.path, (None, None))
      if key is None:
        return self.answer(404, {"error": "POST /embed/images or /embed/texts"})
      items = body.get(key) if isinstance(body, dict) else None
      if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS or not all(isinstance(i, str) for i in items):
        return self.answer(400, {"error": f"Expected {{\"{key}\": [1 to {MAX_ITEMS} strings]}}"})
      try:
        if key == 'images':
          items = [decode_image(i) for i in items]
        else:
          items = [i[:MAX_TEXT_LENGTH] for i in items]
      except Exception as e:
        return self.answer(400, {"error": f"Can't read an image: {type(e).__name__}: {e}"[:300]})
      try:
        return self.answer(200, {"embeddings": embed(items)})
      except Exception as e:
        logger.exception("embedding failed")
        return self.answer(500, {"error": f"{type(e).__name__}: {e}"[:300]})

  return Handler


def port_of(value) -> int:
  """QABOARD_EMBEDDINGS_PORT, default 8000. Kubernetes sets <SERVICE>_PORT=tcp://<ip>:<port> in pods of namespaces
  with a Service named qaboard-embeddings: that isn't ours."""
  if not value or value.startswith('tcp://'):
    return 8000
  return int(value)


def main():
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
  spec = os.environ.get('QABOARD_CLIP_MODEL') or 'ViT-B-32/laion2b_s34b_b79k'
  logger.info("loading %s...", spec)
  model = load_model(spec, os.environ.get('QABOARD_EMBEDDINGS_DEVICE', ''))
  port = port_of(os.environ.get('QABOARD_EMBEDDINGS_PORT'))
  server = ThreadingHTTPServer(('0.0.0.0', port), handler_for(model))
  logger.info("%s (%s dimensions) on port %s", model.name, model.dim, port)
  server.serve_forever()


if __name__ == '__main__':
  main()
