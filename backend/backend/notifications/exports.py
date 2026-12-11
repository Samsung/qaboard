"""
The email who asked for an export made later gets when it's ready, or failed (backend/export_jobs.py notify):
templates/export_ready.html and .txt.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape


_environment = Environment(
  loader=FileSystemLoader(Path(__file__).parent / 'templates'),
  autoescape=select_autoescape(['html']),
  trim_blocks=True,
  lstrip_blocks=True,
)


def export_email_content(export, serialized: dict, page_url: str) -> dict:
  """
  What the email says: `serialized` is export_jobs.serialize's answer, `page_url` the export in Storage usage. The
  subject names the project and the export; its destination says where it is (export_destinations: `email`)
  """
  from ..quotas import public_url
  from ..settings import setting, DEFAULT_APP_NAME
  from ..export_destinations import destination_class
  from ..export_jobs import quoted
  app_name = (setting('web.app_name') or '').strip() or DEFAULT_APP_NAME
  cls = destination_class(export.destination)
  name = (export.data or {}).get('name')
  ready = export.state == 'done'
  what = f"Your export {quoted(name)}" if name else "Your export"
  if ready:
    ending, summary = cls.email(export, serialized)
    headline = f"{what} {ending}"
  else:
    headline = f"{what} failed"
    summary = f"QA-Board couldn't make it ({cls.what(export)})."
  commit_url = f"{public_url()}/{export.project_id}/commit/{export.hexsha}" if export.project_id and export.hexsha else None
  return {
    "subject": f"[{export.project_id}] {headline}" if export.project_id else headline,
    "headline": headline,
    "summary": summary,
    "message": export.message,
    "ready": ready,
    "filename": serialized.get('filename') or 'the zip',
    "download_url": f"{public_url()}{serialized['download_url']}" if serialized.get('download_url') else None,
    "bucket_url": serialized.get('bucket_url'),
    "sync_command": serialized.get('sync_command'),
    "console_url": serialized.get('console_url'),
    "page_url": page_url,
    "expires": f"{export.expires_at:%A %B %-d, %H:%M} UTC" if export.expires_at and ready else None,
    "project": export.project_id or '',
    "commit_url": commit_url,
    "app_name": app_name,
  }


def render_export_email(export, serialized: dict, page_url: str):
  """(subject, html, text)"""
  context = export_email_content(export, serialized, page_url)
  html = _environment.get_template('export_ready.html').render(**context)
  text = _environment.get_template('export_ready.txt').render(**context)
  return context['subject'], html, text
