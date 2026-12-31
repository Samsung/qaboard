"""Sends the calibration to the robots' configuration service: python qa/publish_profile.py calibration.yaml"""
import sys
import urllib.request
from pathlib import Path

# this service doesn't exist (RFC 2606's .example): the step fails, for the shot of a step that's allowed to
URL = 'https://robots.kitefin.example/api/calibrations/k3-camera'
urllib.request.urlopen(urllib.request.Request(URL, data=Path(sys.argv[1]).read_bytes(), method='PUT'), timeout=10)
