"""What the validation of the Helm chart tries again (.github/scripts/validate_chart.py): failed downloads of schemas, nothing else"""
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("validate_chart", ROOT / ".github" / "scripts" / "validate_chart.py")
validate_chart = importlib.util.module_from_spec(spec)  # type: ignore
spec.loader.exec_module(validate_chart)  # type: ignore

URL = "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/master/master-standalone-strict/secret-v1.json"
# as kubeconform 0.7.0 says them
DOWNLOAD = {"kind": "Secret", "name": "a", "status": "statusError", "msg": f'failed downloading schema at {URL}: Get "{URL}": GET {URL} giving up after 3 attempt(s)'}
HTTP_403 = {"kind": "Secret", "name": "a", "status": "statusError", "msg": f"error while downloading schema at {URL} - received HTTP status 403"}
INVALID = {"kind": "Service", "name": "b", "status": "statusInvalid", "msg": "problem validating schema. Check JSON formatting: ..."}
NOT_YAML = {"kind": "", "name": "", "status": "statusError", "msg": "error unmarshalling resource: error converting YAML to JSON"}


class TestValidate(unittest.TestCase):
  def validate(self, *answers):
    """(valid, tries, seconds waited) when kubeconform finds these problems, one list per try, the last one for ever"""
    tries, waited = [], []

    def kubeconform(manifests):
      problems = answers[min(len(tries), len(answers) - 1)]
      tries.append(manifests)
      return {"resources": problems, "summary": {"valid": 1, "invalid": 0, "errors": len(problems or []), "skipped": 0}}
    with contextlib.redirect_stdout(io.StringIO()):
      valid = validate_chart.validate("kind: Secret", kubeconform, sleep=waited.append)
    return valid, len(tries), sum(waited)

  def test_valid(self):
    self.assertEqual(self.validate([]), (True, 1, 0))
    self.assertEqual(self.validate(None), (True, 1, 0))

  def test_a_failed_download_is_tried_again(self):
    self.assertEqual(self.validate([DOWNLOAD, HTTP_403], [DOWNLOAD], []), (True, 3, 20))

  def test_invalid_fails_at_once(self):
    self.assertEqual(self.validate([INVALID], []), (False, 1, 0))
    self.assertEqual(self.validate([NOT_YAML], []), (False, 1, 0))
    self.assertEqual(self.validate([DOWNLOAD, INVALID], []), (False, 1, 0))
    # its schema came with the second try
    self.assertEqual(self.validate([DOWNLOAD], [INVALID], []), (False, 2, 5))

  def test_downloads_that_never_work_fail(self):
    self.assertEqual(self.validate([DOWNLOAD]), (False, 5, 110))


if __name__ == "__main__":
  unittest.main()
