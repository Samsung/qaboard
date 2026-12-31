# Embeddings service

The model of QA-Board's smart search of inputs: images and texts in one space, with a CLIP-like model of
[OpenCLIP](https://github.com/mlfoundations/open_clip). The backend calls it (`QABOARD_EMBEDDINGS_URL`); nothing else
should reach it. Setup for admins: `website/docs/backend-admin/smart-search.mdx`. Design: `docs/design/smart-search.md`.

- `QABOARD_CLIP_MODEL`: `<architecture>/<pretrained>` or `hf-hub:<repo>`; default `ViT-B-32/laion2b_s34b_b79k`.
  `toy/colors` needs no weights (an image is its mean color): for development and tests.
- `QABOARD_EMBEDDINGS_DEVICE`: `cpu`, `cuda`... (default: `cuda` when there is one).
- `QABOARD_EMBEDDINGS_PORT` (8000). Models are cached in `$HF_HOME` (`/models`, a volume in compose).

Without Docker, for development (no download):
```bash
QABOARD_CLIP_MODEL=toy/colors QABOARD_EMBEDDINGS_PORT=8765 uv run services/embeddings/server.py
QABOARD_EMBEDDINGS_URL=http://127.0.0.1:8765 uv run tests/scripts/dev.py up
```
A real model without Docker: `uv run --with open_clip_torch --with torch services/embeddings/server.py`.

CI publishes the image as `<repository>:embeddings-<version>` (CPU-only PyTorch), used by docker-compose.yml's
`embeddings` profile and the Helm chart (`embeddings.enabled`, `charts/qaboard/templates/embeddings.yaml`).

Tests: `tests/test_embeddings_service.py` (the HTTP calls, with `toy/colors`); CI's `helm-e2e` job runs the image in
the chart with `toy/colors` and searches through the API (`.github/scripts/helm_e2e.py --smart-search`).
