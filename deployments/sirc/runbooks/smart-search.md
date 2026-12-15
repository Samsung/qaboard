# Smart search at SIRC

The Inputs tab's smart search needs the `embeddings` service (generic page:
[Smart search](https://samsung.github.io/qaboard/docs/backend-admin/smart-search), `website/docs/backend-admin/smart-search.mdx`).
At SIRC its image is built like the others (`.gitlab-ci.yml`, `sirc.yml`'s `x-sirc-build-args`): pip and the
model's download go through webproxy and trust the SIRC CA (`CA_CERT_URL`).

## Turn it on
`production.env` and `staging.env` run the service (`COMPOSE_PROFILES=...,embeddings`) and point the backend to it
(`QABOARD_EMBEDDINGS_URL=http://embeddings:8000`). On first start the service downloads the default model (~600 MB)
into the `embedding_models` volume:
```bash
deployments/deploy.py deployments/sirc/production.env compose logs -f embeddings   # ends with "ViT-B-32/laion2b_s34b_b79k (512 dimensions) on port 8000"
```
The backend calls the service without webproxy (it ignores `HTTP(S)_PROXY` for it): `NO_PROXY` needn't list it.

**Then, right away, choose the projects** in Admin → Settings → Smart search → Projects (by default: every project,
~5M inputs at SIRC). E.g. `algo/*`, and `!<pattern>` for projects of generated images nobody searches. Only those
projects' inputs are indexed, kept in memory, and offered smart search. The same section turns smart search off
(the job stops, the memory is freed), without a deploy.

## Memory and pace
Each uWSGI process keeps the vectors of the chosen projects' inputs, ~550 bytes each: with 2 replicas × 8 processes,
1M chosen inputs take ~9 GB in all, 200k ~1.8 GB. The first smart search of each process loads them (~8 s for 1M).
The job indexes up to ~4,800 inputs an hour (Admin → Jobs → its schedule: `per_minute`, `minutes`): ~1 week for 1M.

## If the download fails
- `SSL: CERTIFICATE_VERIFY_FAILED`: the image wasn't built with `CA_CERT_URL` (check
  `docker compose run --rm --no-deps --entrypoint ls embeddings /usr/local/share/ca-certificates`), or a download
  went through Hugging Face's Xet client (`sirc.yml` sets `HF_HUB_DISABLE_XET=1`).
- webproxy refuses `huggingface.co` or `*.hf.co` (its "blocked" page, a 403): ask IT to allow them, or copy the
  model by hand.

## Copy the model by hand
The `embeddings` service mounts the data volume's shared storage read-only at `/models` (`sirc.yml`):
```yaml
volumes:
- /home/ispq/qaboard_data_prod/models:/models:ro
```
so a new model is a file copy there — no `docker` needed. `HF_HUB_OFFLINE=1` in `production.env` keeps the
service from calling Hugging Face (`sirc.yml` passes it to the service).

On a machine that reaches Hugging Face (through webproxy, with the SIRC CA: `wget http://itweb/downloads/sirc-ca.crt`),
download into an HF cache (`models/hub/...`, the layout `HF_HOME` expects):
```bash
SSL_CERT_FILE=$PWD/sirc-ca.crt HTTPS_PROXY=http://webproxy.transchip.com:8080 HF_HOME=./models HF_HUB_DISABLE_XET=1 \
  uvx --native-tls --from huggingface_hub hf download laion/CLIP-ViT-B-32-laion2B-s34B-b79K --include "open_clip_*"
```
At SIRC (December 2026) webproxy block-pages huggingface.co, and hf-mirror.com redirects back to it: the cache above
was downloaded from ModelScope instead (`modelscope.cn/models/AI-ModelScope/CLIP-ViT-B-32-laion2B-s34B-b79K`,
`.../resolve/master/<file>`, the safetensors is named `open_clip_model.safetensors` there).

Then copy the cache into the shared storage (from `qa`, streaming through `ispq-vdi` — arthurf's home is NFS-mounted
on `qa` but not there, and `qaboard_data_prod` is only writable by `ispq`):
```bash
ssh qatools01 'tar -C ~/qaboard/models -cf - hub' \
  | ssh ispq@ispq-vdi 'mkdir -p /home/ispq/qaboard_data_prod/models && tar -C /home/ispq/qaboard_data_prod/models -xf - && chmod -R a+rX /home/ispq/qaboard_data_prod/models'
```
Then deploy (or just `compose up -d embeddings` to pick up a new mount), and check it loads:
```bash
deployments/deploy.py deployments/sirc/production.env compose logs -f embeddings   # ends with "ViT-B-32/laion2b_s34b_b79k (512 dimensions) on port 8000"
```
