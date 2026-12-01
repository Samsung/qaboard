"""
Where storage quotas will be enforced: the one place every byte a run stores is admitted, before it is received.
Nothing is limited yet. Design: docs/design/bring-your-own-bucket.md ("Quotas").

Both ways a file reaches a run pass here with its exact size, known before the first byte:
- PUT /api/v1/output/<id>/files/<path>: the server's own storage (Content-Length, checked by save_file)
- POST /api/v1/output/<id>/upload-plan: the project's bucket (the size is signed in the URL: the storage refuses another)
- a commit's artifacts, the same two ways (api/commit_artifacts.py: PUT .../artifacts/files/<path>, POST .../artifacts/upload-plan)
`where` says who pays: quotas on the server's storage protect the operator, quotas on a bucket are the project's own
choice. Clients show refusals as they are and stop sending the run's files (qaboard.conventions.Reason.QUOTA_EXCEEDED).
"""
from typing import NamedTuple, Optional


class Refusal(NamedTuple):
  message: str
  # what was exceeded, for programs: {"scope": "project" | "user" | "group", "id": ..., "limit": bytes, "used": bytes}
  details: dict


def admit(project_id: str, user_name: Optional[str], size: int, where: str) -> Optional[Refusal]:
  """
  None if `size` more bytes can be stored for a run of the project sent by `user_name`, in `where` ("server" or
  "bucket"), else why not. Called for every file: must not query per call once it limits (keep usage in memory, per
  process, refreshed from storage_usage).
  """
  return None
