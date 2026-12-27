"""
The embeddings service of smart search (services/embeddings/server.py), with its model without weights (`toy/colors`):
the three calls the backend makes (backend/backend/embeddings.py), and what it refuses.
"""
import base64
import importlib.util
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("embeddings_service", ROOT / "services" / "embeddings" / "server.py")
service = importlib.util.module_from_spec(spec)  # type: ignore
spec.loader.exec_module(service)  # type: ignore


def jpeg(color) -> str:
  out = io.BytesIO()
  Image.new('RGB', (40, 30), color).save(out, format='JPEG')
  return base64.b64encode(out.getvalue()).decode()


def cosine(a, b):
  dot = sum(x * y for x, y in zip(a, b))
  return dot / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)


class TestEmbeddingsService(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler_for(service.load_model('toy/colors')))
    threading.Thread(target=cls.server.serve_forever, daemon=True).start()
    cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

  @classmethod
  def tearDownClass(cls):
    cls.server.shutdown()
    cls.server.server_close()

  def call(self, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(self.url + path, data=data, method='POST' if data is not None else 'GET', headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
      with opener.open(request, timeout=10) as response:
        return response.status, json.load(response)
    except urllib.error.HTTPError as e:
      return e.code, json.load(e)

  def test_info(self):
    self.assertEqual(self.call('/info'), (200, {"model": "toy/colors", "dim": 4}))
    self.assertEqual(self.call('/health'), (200, {"ok": True}))

  def test_images_and_texts_in_one_space(self):
    status, images = self.call('/embed/images', {"images": [jpeg((220, 20, 20)), jpeg((20, 20, 220)), jpeg((8, 8, 20))]})
    self.assertEqual(status, 200)
    red, blue, night = images['embeddings']
    status, texts = self.call('/embed/texts', {"texts": ["red", "dark night", "nothing known"]})
    self.assertEqual(status, 200)
    red_text, night_text, unknown = texts['embeddings']
    self.assertGreater(cosine(red_text, red), cosine(red_text, blue))
    self.assertGreater(cosine(night_text, night), cosine(night_text, red))
    # never the zero vector: the backend normalizes them
    self.assertGreater(sum(abs(v) for v in unknown), 0)
    self.assertTrue(all(isinstance(v, float) for v in red))
    # words with their punctuation: the backend sends searches as captions ("a photo of red.")
    status, captions = self.call('/embed/texts', {"texts": ["a photo of red.", "red"]})
    self.assertEqual(captions['embeddings'][0], captions['embeddings'][1])

  def test_refusals(self):
    self.assertEqual(self.call('/embed/images', {"images": []})[0], 400)
    self.assertEqual(self.call('/embed/images', {"images": ["not base64!"]})[0], 400)
    self.assertEqual(self.call('/embed/images', {"images": [base64.b64encode(b'not an image').decode()]})[0], 400)
    self.assertEqual(self.call('/embed/texts', {"texts": [1]})[0], 400)
    self.assertEqual(self.call('/embed/texts', raw=b'{')[0], 400)
    self.assertEqual(self.call('/embed/other', {"texts": ["a"]})[0], 404)
    self.assertEqual(self.call('/other')[0], 404)


class TestTextsDontWaitForImages(unittest.TestCase):
  def test_a_search_is_answered_while_images_are_embedded(self):
    # OpenClip without open_clip: its model blocks on images until the text is embedded
    text_done, waited = threading.Event(), []
    result = MagicMock()
    result.float.return_value.cpu.return_value.numpy.return_value.tolist.return_value = [[1.0]]
    clip = service.OpenClip.__new__(service.OpenClip)
    clip.torch, clip.device, clip.tokenizer, clip.preprocess, clip.model = MagicMock(), 'cpu', MagicMock(), MagicMock(), MagicMock()
    clip.images_lock, clip.texts_lock = threading.Lock(), threading.Lock()
    started = threading.Event()
    def encode_image(batch):
      started.set()
      waited.append(text_done.wait(5))
      return result
    clip.model.encode_image.side_effect = encode_image
    clip.model.encode_text.return_value = result
    images = threading.Thread(target=lambda: clip.images([Image.new('RGB', (4, 4))]))
    images.start()
    self.assertTrue(started.wait(5))
    clip.texts(['a tree'])
    text_done.set()
    images.join()
    self.assertEqual(waited, [True])


if __name__ == '__main__':
  unittest.main()


class TestPort(unittest.TestCase):
  def test_kubernetes_service_links_are_not_a_port(self):
    # a Service named qaboard-embeddings gives its namespace's pods QABOARD_EMBEDDINGS_PORT=tcp://<ip>:<port>
    self.assertEqual(service.port_of('tcp://10.96.183.145:8000'), 8000)
    self.assertEqual(service.port_of(None), 8000)
    self.assertEqual(service.port_of('9000'), 9000)
