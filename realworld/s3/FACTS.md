# What we learnt running QA-Board on real S3 servers
December 28, 2026. Each fact says how we know it. Versions: `providers.py`; every check's answer: [RESULTS.md](RESULTS.md).

## moto and real servers
- **moto takes everything a hostile client sends**: a wrong secret, another size, other bytes than the SHA-256, another key,
  an expired URL. All seven servers refuse them and keep nothing. (`run.sh --moto`; RESULTS.md, the column *moto*)
- **What the servers answer to the same mistake differs**: a changed signature is *SignatureDoesNotMatch* on five, *AccessDenied:
  Forbidden: Invalid signature* on Garage, *AccessDenied* with an empty message on Ceph. Bytes that don't match the SHA-256:
  *BadDigest*, or *XAmzContentChecksumMismatch* (MinIO, Silo), or *InvalidDigest* (Garage). (`checks.py` wrong-content,
  wrong-settings)

## Bugs of ours it found (all fixed)
- **Ceph v20 kept files that didn't match their SHA-256.** It ignores `x-amz-checksum-sha256` when `x-amz-sdk-checksum-algorithm`
  doesn't come with it: a PUT of other bytes answers 200, with or without a presigned URL, and no checksum is stored. With
  both headers: 400 *BadDigest*. boto3 sends the first one alone when `put_object` is given `ChecksumSHA256` and no
  `ChecksumAlgorithm`. Fixed in Ceph v21 (we checked v21.2.2: refused); the backports to v19 and v20 are still to do
  (<https://tracker.ceph.com/issues/71183>, #71682, #71683). (Ceph v20.2.6)
- **Assuming a role failed on a server that checks signatures**: `boto3.client('sts', config=Config(signature_version='s3v4'))`
  signs with `X-Amz-Content-SHA256: UNSIGNED-PAYLOAD`, which is S3's own. VersityGW's STS answers *SignatureDoesNotMatch*,
  and takes the default `v4`. (Not tried on AWS.)
- **A bucket connected a second ago wasn't known to the other server processes**, for up to 30 s: `qa batch` failed with "No bucket
  of inputs connected", at random. For inputs of a new project, up to 5 minutes. One process, as in the tests, never shows it.
- **A quota let 3.5 times its limit through**: 345 to 365 MiB for a limit of 100 MiB, 80 runs of 5 MiB, 16 at a time, 4 processes. Now
  110 to 120 MiB. (`load.py`)
- **The connection test blamed the policy for a wrong secret**, on every server: all it looked at was the 403.

## Uploads in parts
- **MinIO and Silo don't list unfinished uploads by folder.** `ListMultipartUploads` with `Prefix=runs/1/` is empty, with the whole
  key it finds that key's, with no prefix all the bucket's, until the server restarts: then none, though `ListParts` still
  finds the parts by upload id. They drop them after 24 h (`mc admin config get local api`: `stale_uploads_expiry=24h`).
  The five others list them by folder.
- **Completing twice**: SeaweedFS, Ceph, RustFS and VersityGW say it worked again; MinIO, Silo and Garage say *NoSuchUpload*. The file stays
  whole on all. Completing an upload under another key fails on all (on Ceph with a 500, *InternalError*).
- **Parts under 5 MiB**: refused when completing (*EntityTooSmall*) by all but Garage, which takes them.
- ETags of parts are their MD5 on all seven, with their default settings.
- `s3:prefix` isn't a condition key of `s3:ListBucketMultipartUploads` on AWS, so a policy can't limit it to a folder:
  <https://servicereference.us-east-1.amazonaws.com/v1/s3/s3.json>, AWS's own list, read by a script.

## Policies and roles
- The policy our form shows works as it is on MinIO, Silo, SeaweedFS, Ceph (a user of an account), RustFS and VersityGW (with its IAM
  service), and stops at its folder: reading, writing, deleting and listing outside are *AccessDenied*. Garage has no policies.
  (`checks.py` policy)
- MinIO, Silo and RustFS share MinIO's admin API (`mc admin user add`). RustFS has no IAM API: *NotImplemented, unknown service 'iam' in
  credential scope*. SeaweedFS, Ceph and VersityGW take `aws iam`; SeaweedFS only with `-s3.iam.readOnly=false`.
- **VersityGW checks `sts:ExternalId`** in a role's trust policy: the right one gets credentials, another one or none is refused.
  **Ceph refuses all three**, right one included, and accepts all three without the condition. So roles with an external id don't
  work on Ceph v20.2.6. Our form offers roles for Amazon S3 only.

## Names, regions, deletes
- Accents (composed or not), `%`, `%2F`, `#`, `?`, `+`, `&`, `;`, `:` and `@` in names work on all, also through our nginx.
- SeaweedFS makes a folder of a backslash: `back\slash.txt` is listed as `back/slash.txt`.
- SeaweedFS creates the bucket it's asked to write to, when the credentials may write everywhere: a mistyped name isn't an error.
- A wrong region is an error on Garage (*AuthorizationHeaderMalformed*) and VersityGW (*AuthorizationQueryParametersError*); the others take any.
- HEAD with a `Range` answers 206 on six, 200 with the whole size on Garage. Cantaloupe works with both.
- **When deleted files leave the disk** (200 MiB, `RW_SPACE_SECONDS=1200 run.sh --only space`): RustFS and VersityGW at once;
  MinIO and Silo from 1 s to 280 s (`delete_cleanup_interval=5m`); Garage 613 s; SeaweedFS when its volumes are compacted (asked with
  `volume.vacuum`: 1 to 34 s); Ceph when its collector runs (2 h by default, `rgw_gc_obj_min_wait`; asked with
  `radosgw-admin gc process --include-all`: seconds).

## The web app
- The commit page of runs kept on Garage shows their PNGs and a 3000x2000 TIFF through the image server, also for an input
  named `nuit étoilée (night) #1.png`: 28 requests to `/iiif/`, 6 to `/s/`, all answered, none to the storage. Looked at once,
  by hand, with Chromium (`RW_WEBAPP=<webapp/build> run.sh garage --keep`): `run.sh` checks the same URLs, not the page.

## A proxy in front
- nginx's defaults break S3 twice: it sends its upstream's name as `Host`, and refuses bodies over 1 MB. `proxy_set_header Host
  $host` isn't enough on another port than 443 or 80: `$host` has no port, the signature has it. `$http_host` works. (`proxies.py`)

## Getting them
- **MinIO is over**: its repository says it's no longer maintained. `docker pull minio/minio`: *repository does not exist or may require
  'docker login'*. `quay.io/minio/minio`: 401. `https://dl.min.io/server/minio/release/`: *410 Gone*, "archived and no longer
  maintained [...] This applies to all community releases". Its last release, 2025-10-15, came as source only: we use the
  image `coollabsio/minio` builds. `pgsty/minio`, a maintained fork, became `pgsty/silo` in August 2026, with `mcli` for `mc`.
- **LocalStack** (2026.12.2) doesn't start without an account: *License activation failed*, exit code 55. So it isn't here.
- **Garage v2.6.0 stops on machines without IPv6** with the configuration of its quick start (`[::]:3901`): *Address family not supported
  by protocol*, then a panic in `src/net/netapp.rs`. `0.0.0.0` works.
- Ceph runs in one container: a monitor, an OSD on a file and a gateway, up in 15 to 20 s (`providers.py` CEPH_SH). `rgw_gc_*` have to
  be lowered to see space come back.
- Start until the first file is written: under 1 s for MinIO, Silo, Garage, RustFS and VersityGW, 11 s SeaweedFS, 18 s Ceph.
- The image server's Dockerfile builds in about a minute, 680 MB. Its first image takes a few seconds, Java starting.
