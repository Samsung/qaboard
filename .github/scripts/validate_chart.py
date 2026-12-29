#!/usr/bin/env python3
"""
Renders the Helm chart with each values file, and validates the resources with kubeconform against their JSON schemas.
Usage: validate_chart.py --kubeconform ./kubeconform --cache FOLDER charts/qaboard VALUES...

kubeconform downloads the schemas from raw.githubusercontent.com, which now and then refuses some of them for a while:
those downloads are tried again, for about 2 minutes. An invalid resource is never validated again: it fails.
A schema that doesn't exist (404: the CRDs of Prometheus, CloudNativePG...) is not a failed download: its resources are skipped.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

# Seconds before each new try. kubeconform already tries each download 3 times, but without waiting when the 429 or 503 says
# Retry-After: 0, as GitHub's do
WAITS = (5, 15, 30, 60)
# How kubeconform 0.7.0 starts its errors when a download fails (pkg/loader/http.go), but for a 404
DOWNLOAD_ERRORS = ("failed downloading schema at ", "error while downloading schema at ", "failed parsing schema from ")


def failed_download(resource: dict) -> bool:
  return resource["status"] == "statusError" and resource["msg"].startswith(DOWNLOAD_ERRORS)


def validate(manifests: str, kubeconform, sleep=time.sleep) -> bool:
  """Whether the resources are valid. kubeconform(manifests): its answer in JSON, called again after failed downloads."""
  for wait in (*WAITS, None):
    answer = kubeconform(manifests)
    problems = answer.get("resources") or []
    for problem in problems:
      print(f"{problem['kind']} {problem['name']}: {problem['status'].removeprefix('status')}: {problem['msg']}")
    print("  ".join(f"{name}: {count}" for name, count in answer["summary"].items()), flush=True)
    if not problems or not all(map(failed_download, problems)):
      return not problems
    if wait is None:
      print("Could not download the schemas above: nothing says that the chart is wrong. Run the job again later.")
      return False
    print(f"Only downloads failed: trying again in {wait}s", flush=True)
    sleep(wait)
  raise AssertionError("unreachable")


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--kubeconform", default="kubeconform", help="the executable")
  parser.add_argument("--cache", type=Path, required=True, help="where the downloaded schemas are kept: what a new try doesn't ask again")
  parser.add_argument("chart")
  parser.add_argument("values", nargs="+")
  args = parser.parse_args()
  args.cache.mkdir(parents=True, exist_ok=True)

  def kubeconform(manifests: str) -> dict:
    command = [args.kubeconform, "-strict", "-summary", "-ignore-missing-schemas", "-output", "json", "-cache", str(args.cache)]
    process = subprocess.run(command, input=manifests, stdout=subprocess.PIPE, text=True)
    answer = json.loads(process.stdout)
    if process.returncode and not answer.get("resources"):
      raise SystemExit(f"kubeconform failed (exit code {process.returncode}) without saying why: {process.stdout}")
    return answer

  for values in args.values:
    print(f"--- {values}", flush=True)
    manifests = subprocess.run(["helm", "template", "qaboard", args.chart, "-f", values], check=True, stdout=subprocess.PIPE, text=True).stdout
    if not validate(manifests, kubeconform):
      return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
