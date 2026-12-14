# Smart search at SIRC

The Inputs tab's smart search needs the `embeddings` service (generic page:
[Smart search](https://samsung.github.io/qaboard/docs/backend-admin/smart-search), `website/docs/backend-admin/smart-search.mdx`).
At SIRC its image is built like the others (`.gitlab-ci.yml`, `sirc.yml`'s `x-sirc-build-args`): pip and the
model's download go through webproxy and trust the SIRC CA (`CA_CERT_URL`).

## Turn it on
In `deployments/sirc/production.env`:
```bash
COMPOSE_PROFILES=mcp,embeddings
QABOARD_EMBEDDINGS_URL=http://embeddings:8000
```
Deploy. On first start the service downloads the default model (~600 MB) into the `embedding_models` volume:
```bash
deployments/deploy.py deployments/sirc/production.env compose logs -f embeddings   # ends with "ViT-B-32/laion2b_s34b_b79k (512 dimensions) on port 8000"
```
The backend calls the service without webproxy (it ignores `HTTP(S)_PROXY` for it): `NO_PROXY` needn't list it.

Memory: each uWSGI process keeps the vectors of all inputs, ~550 bytes each. With 2 replicas × 8 processes, 200k
indexed inputs take ~1.8 GB in all. The first smart search of each process loads them (~2 s for 200k).

## If the download fails
- `SSL: CERTIFICATE_VERIFY_FAILED`: the image wasn't built with `CA_CERT_URL` (check
  `docker compose run --rm --no-deps --entrypoint ls embeddings /usr/local/share/ca-certificates`), or a download
  went through Hugging Face's Xet client (`sirc.yml` sets `HF_HUB_DISABLE_XET=1`).
- webproxy refuses `huggingface.co` or `*.hf.co` (its "blocked" page, a 403): ask IT to allow them, or copy the
  model by hand.

## Copy the model by hand
On a machine that reaches Hugging Face (through webproxy, with the SIRC CA: `wget http://itweb/downloads/sirc-ca.crt`):
```bash
SSL_CERT_FILE=$PWD/sirc-ca.crt HTTPS_PROXY=http://webproxy.transchip.com:8080 HF_HOME=./models HF_HUB_DISABLE_XET=1 \
  uvx --native-tls --from huggingface_hub hf download laion/CLIP-ViT-B-32-laion2B-s34B-b79K --include "open_clip_*"
```
Then on `qa`, from the checkout, into the volume as the service's user:
```bash
tar -C models -c hub | deployments/deploy.py deployments/sirc/production.env compose run --rm -T --no-deps --entrypoint tar embeddings -C /models -x
```
and set `HF_HUB_OFFLINE=1` in `production.env` (sirc.yml passes it to the service), then deploy.
