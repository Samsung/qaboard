# Results

Written by `run.sh --write` on December 28, 2026. ✓ works, ≠ works otherwise than on AWS (below), – not applicable, ✗ fails.

| | MinIO | Silo | Garage | SeaweedFS | Ceph RGW | RustFS | VersityGW | moto |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Version | RELEASE.2025-10-15T17-29-55Z | RELEASE.2026-12-26T00-00-00Z | v2.6.0 | 4.59 | v20.2.6 | 1.1.0 | v1.12.0 | backend/uv.lock |
| Image, on disk | 233MB | 251MB | 99MB | 1.13GB | 2.12GB | 1.1GB | 125MB |  |
| Memory, after the checks | 195.9MiB | 119.2MiB | 18.72MiB | 312.4MiB | 594.5MiB | 188.2MiB | 72.53MiB |  |
| Admin → Storage → Test passes | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Test says what is wrong: secret, key, region, bucket | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| A file, with a signed URL | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Hostile: another size than signed | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: other bytes than the SHA-256 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: the checksum changed or left out | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: another key | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: another method | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: an expired URL | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Downloads: types, names, Range | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| HEAD, with and without Range | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Accents, %, #, ? in names | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| A backslash in a name | ✓ | ✓ | ✓ | ≠ | ✓ | ✓ | ✓ | ✓ |
| A file in parts | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Hostile: a part of another size, number, upload | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| Hostile: missing or wrong parts | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Parts under 5 MiB | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Completing twice | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Hostile: an upload under another key | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Unfinished uploads: listed, dropped | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 130 MiB, and part number 10,000 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Files the server sends (checksums) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Copies inside the storage (exports) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 1010 files: listed, deleted | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Space given back after deleting | ≠ | ✓ | ≠ | ✓ | ✓ | ✓ | ✓ | – |
| Credentials with the form's policy only | ✓ | ✓ | – | ✓ | ✓ | ✓ | ✓ | – |
| A role, with an external id | – | – | – | – | – | – | ✓ | – |
| Virtual-host addressing | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| Behind nginx, configured as the docs say | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| nginx that changes the Host | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| nginx's default body size | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| A proxy that hides the ETag | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Connect the project's buckets | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| qa batch: inputs from a bucket, files to one | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Logs move when runs end | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Files through nginx: same bytes, ranges | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Tiles from the image server | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Inputs: thumbnails, files, tiles | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| A large download straight from the bucket | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| start_run(), then resumed | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Artifacts: saved, fetched | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Export to the bucket | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Deleting runs deletes their files | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| A quota under parallel runs | ✓ |  |  |  |  |  |  |  |
| The docs' setup passes the Test |  | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |

## What each said

### MinIO RELEASE.2025-10-15T17-29-55Z

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ Test says what is wrong: secret, key, region, bucket: any region
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 SignatureDoesNotMatch
- ✓ Hostile: other bytes than the SHA-256: 400 XAmzContentChecksumMismatch
- ✓ Hostile: the checksum changed or left out: 400 AccessDenied, 403 SignatureDoesNotMatch
- ✓ Hostile: another key: 403 SignatureDoesNotMatch
- ✓ Hostile: another method: 400 AccessDenied, 403 SignatureDoesNotMatch
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 SignatureDoesNotMatch
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: refused (422): NoSuchUpload
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed for the whole bucket only, not by folder
- ✓ 130 MiB, and part number 10,000: 0.6 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 22.3 s, deleted in 0.7 s
- ≠ Space given back after deleting: gives it back within 5 minutes (delete_cleanup_interval) (200 of 200 MiB still there after 45 s)
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload
- ✓ A quota under parallel runs: 57 of 80 runs refused, 115 MiB stored with a limit of 100 MiB and 4 processes

### Silo RELEASE.2026-12-26T00-00-00Z

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ Test says what is wrong: secret, key, region, bucket: any region
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 SignatureDoesNotMatch
- ✓ Hostile: other bytes than the SHA-256: 400 XAmzContentChecksumMismatch
- ✓ Hostile: the checksum changed or left out: 400 AccessDenied, 403 SignatureDoesNotMatch
- ✓ Hostile: another key: 403 SignatureDoesNotMatch
- ✓ Hostile: another method: 400 AccessDenied, 403 SignatureDoesNotMatch
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 SignatureDoesNotMatch
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: refused (422): NoSuchUpload
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed for the whole bucket only, not by folder
- ✓ 130 MiB, and part number 10,000: 0.9 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 22.9 s, deleted in 0.8 s
- ✓ Space given back after deleting: in 1 s
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ The docs' setup passes the Test: website/snippets/s3/minio.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### Garage v2.6.0

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 AccessDenied
- ✓ Hostile: other bytes than the SHA-256: 400 InvalidDigest
- ✓ Hostile: the checksum changed or left out: 400 InvalidRequest, 403 AccessDenied
- ✓ Hostile: another key: 403 AccessDenied
- ✓ Hostile: another method: 400 InvalidRequest, 403 AccessDenied
- ✓ Hostile: an expired URL: 400 InvalidRequest
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 200
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 AccessDenied
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: accepted
- ✓ Completing twice: refused (422): NoSuchUpload
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 1.6 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 23.1 s, deleted in 1.2 s
- ≠ Space given back after deleting: gives it back about 10 minutes later (201 of 201 MiB still there after 45 s)
- – Credentials with the form's policy only: no policies: a key reads or writes whole buckets
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ The docs' setup passes the Test: website/snippets/s3/garage.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### SeaweedFS 4.59

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ Test says what is wrong: secret, key, region, bucket: any region, makes the bucket it's asked for
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 SignatureDoesNotMatch
- ✓ Hostile: other bytes than the SHA-256: 400 BadDigest
- ✓ Hostile: the checksum changed or left out: 403 SignatureDoesNotMatch
- ✓ Hostile: another key: 403 SignatureDoesNotMatch
- ✓ Hostile: another method: 403 SignatureDoesNotMatch
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ≠ A backslash in a name: makes a folder of it: back/slash.txt (listed as back/slash.txt)
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 SignatureDoesNotMatch
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: accepted again
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 0.7 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 15.9 s, deleted in 0.8 s
- ✓ Space given back after deleting: when asked, in 4 s
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ The docs' setup passes the Test: website/snippets/s3/seaweedfs.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### Ceph RGW v20.2.6

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ Test says what is wrong: secret, key, region, bucket: any region
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 AccessDenied
- ✓ Hostile: other bytes than the SHA-256: 400 BadDigest
- ✓ Hostile: the checksum changed or left out: 403 AccessDenied
- ✓ Hostile: another key: 403 AccessDenied
- ✓ Hostile: another method: 403 AccessDenied
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 AccessDenied
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: InvalidPart
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: accepted again
- ✓ Hostile: an upload under another key: InternalError
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 1.0 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 17.1 s, deleted in 1.6 s
- ✓ Space given back after deleting: when asked, in 1 s
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ The docs' setup passes the Test: website/snippets/s3/ceph.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### RustFS 1.1.0

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ Test says what is wrong: secret, key, region, bucket: any region
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 SignatureDoesNotMatch
- ✓ Hostile: other bytes than the SHA-256: 400 BadDigest
- ✓ Hostile: the checksum changed or left out: 403 SignatureDoesNotMatch
- ✓ Hostile: another key: 403 SignatureDoesNotMatch
- ✓ Hostile: another method: 403 SignatureDoesNotMatch
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 SignatureDoesNotMatch
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: accepted again
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 0.9 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 17.5 s, deleted in 2.0 s
- ✓ Space given back after deleting: in 1 s
- – A role, with an external id: the form offers roles for Amazon S3 only
- ✓ The docs' setup passes the Test: website/snippets/s3/rustfs.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### VersityGW v1.12.0

- ✓ Admin → Storage → Test passes: 6 steps
- ✓ A file, with a signed URL: also empty files
- ✓ Hostile: another size than signed: 403 SignatureDoesNotMatch
- ✓ Hostile: other bytes than the SHA-256: 400 BadDigest
- ✓ Hostile: the checksum changed or left out: 403 SignatureDoesNotMatch
- ✓ Hostile: another key: 403 SignatureDoesNotMatch
- ✓ Hostile: another method: 403 SignatureDoesNotMatch
- ✓ Hostile: an expired URL: 403 AccessDenied
- ✓ Downloads: types, names, Range: types, names, ranges, 404, 416
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✓ Hostile: a part of another size, number, upload: 403 SignatureDoesNotMatch
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: accepted again
- ✓ Hostile: an upload under another key: NoSuchUpload
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 0.5 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 16.0 s, deleted in 0.7 s
- ✓ Space given back after deleting: in 0 s
- ✓ A role, with an external id: another project's external id: AccessDenied
- ✓ The docs' setup passes the Test: website/snippets/s3/versitygw.sh
- ✓ nginx that changes the Host: the Test names the setting
- ✓ nginx's default body size: `qa` names the setting
- ✓ A proxy that hides the ETag: `qa` says so
- ✓ Connect the project's buckets: runs, artifacts, exports; inputs
- ✓ qa batch: inputs from a bucket, files to one: 2 runs
- ✓ Files through nginx: same bytes, ranges: 17 files
- ✓ Tiles from the image server: 2 images, regions identical to the files
- ✓ Inputs: thumbnails, files, tiles: thumbnails, files, tiles
- ✓ A large download straight from the bucket: 130 MB
- ✓ start_run(), then resumed: also resumed
- ✓ Export to the bucket: 5 files
- ✓ Deleting runs deletes their files: 25 files, 1 unfinished upload

### moto backend/uv.lock

- ✓ Admin → Storage → Test passes: 6 steps
- ✗ Test says what is wrong: secret, key, region, bucket: a wrong secret passes the test
- ✓ A file, with a signed URL: also empty files
- ✗ Hostile: another size than signed: 999 bytes: accepted (200)
- ✗ Hostile: other bytes than the SHA-256: other bytes: accepted (200)
- ✗ Hostile: the checksum changed or left out: another checksum in the header: accepted (200)
- ✗ Hostile: another key: another key: accepted (200)
- ✗ Hostile: another method: [200, 204, 403]
- ✗ Hostile: an expired URL: an expired URL: accepted (200)
- ✗ Downloads: types, names, Range: a missing file: 403 SignatureDoesNotMatch
- ✓ HEAD, with and without Range: with Range: 206
- ✓ Accents, %, #, ? in names: 11 names
- ✓ A file in parts: ETags are the parts' MD5
- ✗ Hostile: a part of another size, number, upload: a bigger part: accepted
- ✓ Hostile: missing or wrong parts: a wrong ETag: InvalidPart, a part left out: by its size
- ✓ Parts under 5 MiB: refused: EntityTooSmall
- ✓ Completing twice: accepted again
- ✓ Hostile: an upload under another key: 404
- ✓ Unfinished uploads: listed, dropped: listed by folder
- ✓ 130 MiB, and part number 10,000: 2.1 s
- ✓ Files the server sends (checksums): also in parts
- ✓ 1010 files: listed, deleted: sent in 15.2 s, deleted in 0.6 s
- – Space given back after deleting: in memory
- – Credentials with the form's policy only: checks no policy
- – A role, with an external id: the form offers roles for Amazon S3 only
- – Virtual-host addressing: not set up here
