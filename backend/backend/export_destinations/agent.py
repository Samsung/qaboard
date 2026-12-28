"""
Exports to a folder on a team's machine, written by its agent (`qa agent run --export-to NAME=FOLDER`): for servers
that can't write where people want their files (on-premises servers without a shared storage, a laptop's disk...).
The server doesn't write them: an agent claims them (backend/export_agents.py, the claim and what agents report).

- People choose one of the folders the project's agents advertise (`export_roots`, their NAMEs): the export names its
  agent and root, and the server chooses its folder in the root, <user>/<project>/<date>-<name>-<id>
  (exports.relative_folder). Export.path: "agent:<agent>:<root>/<folder>".
- Never deleted by QA-Board (`expires`: False): deleting an export that's done forgets it, its files stay on the
  team's machine. Deleting one that's still written stops it: its agent removes what it wrote when it next reports.
  It doesn't count in the server's storage (Export.bytes stays null; `agent_bytes` says).
- Waiting for its agent (`agent.state` in the record): "busy" (it runs batches: it takes the export when one ends),
  "offline" (not running), "missing_folder" (running, without that folder anymore), else "ready".
- Timeouts (expire_stale): queued for longer than agents.EXPIRE_AFTER while its agent can't take it (offline, or
  without the folder; busy agents aren't a reason), or running without a word for agents.SILENT_AFTER: failed.
"""
import datetime
from dataclasses import dataclass
from typing import ClassVar, Optional

from qaboard.conventions import EXPORT_ROOT_NAME, Reason

from . import Destination

KIND = 'agent'


def agent_info(project_id: str, name: Optional[str], root: Optional[str], folder: Optional[str] = None, agents_of: Optional[dict] = None) -> dict:
  """The export's agent, as people see it: {name, root, folder, online, busy, state} (see the module's docstring)"""
  from .. import agents
  if agents_of is None or project_id not in agents_of:
    found = agents.serving(project_id)
    if agents_of is not None:
      agents_of[project_id] = found
  else:
    found = agents_of[project_id]
  agent = next((a for a in found if a['name'] == name), None)
  online, busy = bool(agent and agent['online']), bool(agent and agent['online'] and agent['busy'])
  has_root = bool(agent and root in (agent.get('export_roots') or []))
  state = 'offline' if not online else 'missing_folder' if not has_root else 'busy' if busy else 'ready'
  return {"name": name, "root": root, "folder": folder, "online": online, "busy": busy, "state": state, "exists": agent is not None,
          "roots": (agent or {}).get('export_roots') or []}


def where(agent: Optional[str], root: Optional[str], folder: Optional[str]) -> str:
  """Where people find it: <root>/<folder> on <agent>"""
  return f"{root}/{folder} on {agent}"


@dataclass
class AgentFolder(Destination):
  """`folder`: in the agent's root `root`, chosen by the server (exports.relative_folder)"""
  project_id: str
  agent: str
  root: str
  folder: str
  kind: ClassVar[str] = KIND
  offer: ClassVar[str] = 'agent'
  made_by: ClassVar[str] = 'agent'
  label: ClassVar[str] = 'A team machine'

  @classmethod
  def of_request(cls, req, body):
    from ..exports import relative_folder
    from ..api.export_files import ExportError
    options = body.get('agent')
    if not isinstance(options, dict) or not isinstance(options.get('name'), str) or not isinstance(options.get('root'), str):
      raise ExportError("Which agent, and which of its folders? `agent`: {name, root}")
    name, root = options['name'].strip()[:200], options['root'].strip()
    if not name or not EXPORT_ROOT_NAME.match(root):
      raise ExportError("`agent`: {name, root}, the name of one of the agent's folders (qa agent run --export-to NAME=FOLDER)")
    folder = relative_folder(req.details.get('by') or 'unknown', req.project_id, req.details.get('name'), req.key)
    return cls(req.project_id, name, root, folder)

  def info(self) -> dict:
    return agent_info(self.project_id, self.agent, self.root, self.folder)

  def refusal(self):
    agent = self.info()
    if not agent['exists']:
      return (f"{self.project_id} has no agent named {self.agent}: export elsewhere, or ask the project's owners for one that writes exports.",
              Reason.NO_EXPORT_AGENT)
    if agent['state'] == 'offline':
      return (f"{self.agent} isn't running, so it can't take exports. Ask whoever runs it to start it again, or export elsewhere.",
              Reason.NO_EXPORT_AGENT)
    if agent['state'] == 'missing_folder':
      return (f"{self.agent} doesn't export to a folder named {self.root} (its folders: {', '.join(agent['roots']) or 'none'}).",
              Reason.NO_EXPORT_AGENT)
    return None

  def describe(self, plan) -> dict:
    agent = self.info()
    return {"agent": {k: agent[k] for k in ('name', 'root', 'folder', 'online', 'busy', 'state')}, "where": where(self.agent, self.root, self.folder)}

  def size(self, plan):
    """(what its files weigh, crops not counted; no limit: the agent fetches them one by one, without a deadline)"""
    return super().size(plan)

  def path(self, key):
    # (the folder has the export's key: unique)
    return f"agent:{self.agent}:{self.root}/{self.folder}"

  def row_data(self):
    return {"agent": self.agent, "root": self.root, "folder": self.folder}

  @staticmethod
  def what(export):
    data = export.data or {}
    return f"files in {data.get('root')} on {data.get('agent')}"

  @staticmethod
  def details(export):
    data = export.data or {}
    agent = {"name": data.get('agent'), "root": data.get('root'), "folder": data.get('folder')}
    if export.state == 'queued' and export.deleted_at is None:
      # what it waits for
      info = agent_info(export.project_id, data.get('agent'), data.get('root'), data.get('folder'))
      agent.update({k: info[k] for k in ('online', 'busy', 'state')})
    return {"agent": agent, "where": where(data.get('agent'), data.get('root'), data.get('folder'))}

  @staticmethod
  def links(export):
    data = export.data or {}
    return {"agent_path": data.get('agent_path'), "agent_bytes": data.get('agent_bytes')}

  @staticmethod
  def email(export, serialized):
    from ..notifications.batch_email import plural
    data = export.data or {}
    path = data.get('agent_path') or where(data.get('agent'), data.get('root'), data.get('folder'))
    return f"is on {data.get('agent')}: {path}", f"{plural(export.files or 0, 'file')} in {path}, on {data.get('agent')}."

  @staticmethod
  def discard(export):
    """Nothing on the server: its agent removes what it wrote when it learns (its next report). Its claim's token stops working"""
    from ..tokens import revoke_export_tokens
    revoke_export_tokens(export.id, "its export ended")

  @classmethod
  def delete(cls, export) -> Optional[str]:
    """Forgets it: its files stay on the team's machine, QA-Board doesn't reach them. Still written, its agent stops and removes them"""
    cls.discard(export)
    return None

  @staticmethod
  def expire_stale(now: datetime.datetime) -> int:
    """Fails the exports their agent can't take (EXPIRE_AFTER), and those it went silent on (SILENT_AFTER). Commits"""
    from .. import agents, export_jobs
    from ..export_agents import claim_of
    from ..models import Export
    failed = 0
    agents_of: dict = {}
    for export in Export.query.filter(Export.destination == KIND, Export.state.in_(export_jobs.ACTIVE), Export.deleted_at.is_(None)).all():
      data = export.data or {}
      name = data.get('agent')
      if export.state == 'queued':
        if export.created_at >= now - agents.EXPIRE_AFTER:
          continue
        info = agent_info(export.project_id, name, data.get('root'), agents_of=agents_of)
        minutes = int(agents.EXPIRE_AFTER.total_seconds() // 60)
        if info['state'] == 'offline':
          export_jobs.fail(export, f"{name} didn't take the export within {minutes} minutes: it isn't running. Export again once it's back.")
        elif info['state'] == 'missing_folder':
          export_jobs.fail(export, f"{name} doesn't export to {data.get('root')} anymore (its folders: {', '.join(info['roots']) or 'none'}). Export again, to one of them.")
        else:
          # online, and busy with batches: it takes it once one ends
          continue
        failed += 1
        continue
      try:
        reported = datetime.datetime.fromisoformat(claim_of(export).get('reported_at') or '')
      except ValueError:
        reported = export.updated_at
      if reported < now - agents.SILENT_AFTER:
        minutes = int(agents.SILENT_AFTER.total_seconds() // 60)
        export_jobs.fail(export, f"{name} said nothing for {minutes} minutes while it wrote the export: its machine stopped, or lost QA-Board. Export again.")
        failed += 1
    return failed
