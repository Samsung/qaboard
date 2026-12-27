"""
`qa api`: calls QA-Board's HTTP API with your sign-in, like `gh api` does GitHub's, so that scripts and coding agents
can do from the shell what people do in the web app: set up the server (admin pages), projects' settings (buckets,
access, gate)... The endpoints are described in the server's OpenAPI document (backend/backend/openapi.yaml), which
`--list` and `--describe` read from the server itself, so they match its version.

The token: $QABOARD_TOKEN when set, else the sign-in of `qa auth login --scope admin` when there is one, else your
sign-in (auth.api_token).
"""
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import click

METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
HTTP_METHODS = {m.lower() for m in METHODS}
# methods whose fields go in the query string, not in a JSON body
QUERY_METHODS = ('GET', 'DELETE')


def api_path(path: str, server_url: str) -> str:
  """The path under /api/v1, from "admin/settings", "/admin/settings", "/api/v1/admin/settings" or the server's URL"""
  path = path.strip()
  if '://' in path:
    parts, server = urlsplit(path), urlsplit(server_url)
    if (parts.scheme, parts.netloc) != (server.scheme, server.netloc):
      raise click.UsageError(f"{path} isn't on {server_url}: give a path, or use --server.")
    path = parts.path + (f"?{parts.query}" if parts.query else '')
  path = path.lstrip('/')
  if path.startswith('api/v1/'):
    path = path[len('api/v1/'):]
  return path


def parse_value(text: str) -> Any:
  """-F: JSON values (numbers, true/false/null, lists, objects), @file for a file's content, else the text itself"""
  if text.startswith('@'):
    source = text[1:]
    content = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')
    try:
      return json.loads(content)
    except ValueError:
      return content
  try:
    return json.loads(text)
  except ValueError:
    return text


def parse_fields(raw_fields, typed_fields) -> dict[str, Any]:
  fields: dict[str, Any] = {}
  for option, items, parse in (('-f', raw_fields, str), ('-F', typed_fields, parse_value)):
    for item in items:
      key, sep, value = item.partition('=')
      if not sep or not key:
        raise click.UsageError(f"{option} {item!r}: give key=value.")
      fields[key] = parse(value)
  return fields


def query_value(value: Any) -> str:
  if isinstance(value, bool):
    return 'true' if value else 'false'
  if isinstance(value, (dict, list)):
    return json.dumps(value)
  return '' if value is None else str(value)


def resolve_refs(node: Any, spec: dict[str, Any], seen: tuple[str, ...] = ()) -> Any:
  """The document's local $refs replaced by what they point to, once per branch (schemas may refer to themselves)"""
  if isinstance(node, dict):
    ref = node.get('$ref')
    if isinstance(ref, str) and ref.startswith('#/'):
      if ref in seen:
        return {"$ref": ref}
      target: Any = spec
      for part in ref[2:].split('/'):
        target = target.get(part, {}) if isinstance(target, dict) else {}
      return resolve_refs(target, spec, (*seen, ref))
    return {k: resolve_refs(v, spec, seen) for k, v in node.items()}
  if isinstance(node, list):
    return [resolve_refs(v, spec, seen) for v in node]
  return node


def operations(spec: dict[str, Any]):
  """(METHOD, path, operation) for each operation of the document"""
  for path, item in (spec.get('paths') or {}).items():
    for method, operation in item.items():
      if method in HTTP_METHODS and isinstance(operation, dict):
        yield method.upper(), path, operation


def matches(words: list[str], method: str, path: str, operation: dict[str, Any]) -> bool:
  text = ' '.join([method, path, operation.get('summary', ''), operation.get('operationId', ''), *operation.get('tags', [])]).lower()
  return all(w.lower() in text for w in words)


def fetch_spec(srv, token: str | None) -> dict[str, Any]:
  from .auth import request, fail, describe_failure
  import requests
  url = f"{srv.api_prefix}/openapi.json"
  try:
    r = request('GET', url, token)
  except requests.RequestException as e:
    from .credentials import describe_network_error
    fail(f"Could not reach QA-Board at {srv.url} ({describe_network_error(e)}). {srv.check_url()}")
  if not r.ok:
    fail(f"Could not get the API's description: {url} answered {describe_failure(r)}.",
         hint="Servers from before the API was described don't serve it: upgrade the server.")
  return r.json()


def print_answer(r, as_text: bool):
  if not r.content:
    return
  try:
    body = r.json()
  except ValueError:
    click.echo(r.text, nl=not r.text.endswith('\n'))
    return
  click.echo(json.dumps(body) if as_text else json.dumps(body, indent=2, ensure_ascii=False))


def refusal_hint(r, srv) -> str | None:
  from .credentials import json_body
  body = json_body(r)
  reason = body.get('reason') if isinstance(body, dict) else None
  if reason == 'missing_scope' and body.get('required') == 'admin':
    return f"Sign in with the \"admin\" scope (admins): `qa auth login --scope admin{'' if srv.where != '--server' else f' --server {srv.url}'}`."
  if reason == 'not_admin':
    return "Only the server's admins can do this."
  if reason == 'session_required':
    return "Tokens can't do this: do it in the web app."
  if r.status_code == 401:
    return f"Sign in: `{srv.login_command()}`."
  if r.status_code in (404, 405):
    return "`qa api --list <words>` lists the endpoints, `qa api --describe <path>` shows one."
  return None


@click.command(name='api', context_settings=dict(max_content_width=120))
@click.argument('path', required=False)
@click.option('-X', '--method', type=click.Choice(METHODS, case_sensitive=False), default=None,
              help="The HTTP method. Default: GET, or POST with fields or --input.")
@click.option('-f', '--field', 'raw_fields', multiple=True, metavar='KEY=VALUE', help="A field, as text. Repeat it.")
@click.option('-F', '--typed-field', 'typed_fields', multiple=True, metavar='KEY=VALUE',
              help="A field as JSON: numbers, true, false, null, [lists], {objects}; @file for a file's content (- for stdin), else text.")
@click.option('--input', 'input_file', type=click.File('r'), default=None, help="The JSON body, from a file (- for stdin). Fields are added to it.")
@click.option('-H', '--header', 'headers', multiple=True, metavar='NAME:VALUE', help="An HTTP header. Repeat it.")
@click.option('-i', '--include', is_flag=True, help="Print the answer's status and headers, on stderr.")
@click.option('--compact', is_flag=True, help="Print JSON answers on one line.")
@click.option('--list', 'list_', is_flag=True, help="List the endpoints whose method, path, summary or tag has all the words of PATH, e.g. `qa api --list admin bucket`.")
@click.option('--describe', is_flag=True, help="Print the endpoints whose path is PATH, or that match its words: parameters, body and answers, as JSON.")
@click.option('--server', default=None, help="The QA-Board server. Default: the one qa sends results to.")
@click.argument('words', nargs=-1)
def api(path, method, raw_fields, typed_fields, input_file, headers, include, compact, list_, describe, server, words):
  """
  Call QA-Board's HTTP API with your sign-in, and print its answer. PATH is under /api/v1/.

  Fields go in the query string of GET and DELETE requests, else in a JSON body. Exits with 1 when the server
  answers an error (the answer is still printed on stdout).

  \b
  Examples:
    qa api --list admin                       # the admin endpoints
    qa api --describe /project/storage        # one endpoint: its parameters, body and answers
    qa api admin/settings                     # every server setting, with its value and where it comes from
    qa api admin/settings -F tokens.cli_idle_expiry_days=90 -F 'auth.allowed_email_domains=["example.com"]'
    qa api project/storage -f project=team/isp
    qa api -X DELETE admin/data-folders -f path=/mnt/datasets
    qa api project/storage --input bucket.json

  The admin endpoints need a token with the "admin" scope: `qa auth login --scope admin`
  (`qa api` uses it, other commands keep using your sign-in). Docs: https://samsung.github.io/qaboard/docs/http-api
  """
  from .auth import server_api, api_token, request, fail, describe_failure
  from .credentials import describe_network_error
  import requests
  srv = server_api(server)
  token, _ = api_token(srv.url)

  if list_ or describe:
    terms = [w for w in (path, *words) if w]
    spec = fetch_spec(srv, token)
    found = list(operations(spec))
    if describe:
      if not terms:
        raise click.UsageError("Which endpoint? e.g. `qa api --describe /admin/settings`.")
      wanted = '/' + api_path(terms[0], srv.url).split('?')[0] if len(terms) == 1 else None
      chosen = [o for o in found if wanted is not None and o[1].rstrip('/') == wanted.rstrip('/')] or [o for o in found if matches(terms, *o)]
      if not chosen:
        fail(f"No endpoint matches {' '.join(terms)!r}.", hint="`qa api --list` lists them.")
      described = [{"method": m, "path": p, **resolve_refs(o, spec)} for m, p, o in chosen]
      click.echo(json.dumps(described, indent=None if compact else 2, ensure_ascii=False))
      return
    chosen = [o for o in found if matches(terms, *o)]
    if not chosen:
      fail(f"No endpoint matches {' '.join(terms)!r}." if terms else "The server's API description lists no endpoints.")
    width = max(len(p) for _, p, _ in chosen)
    for m, p, o in chosen:
      click.echo(f"{m:<6} {p:<{width}}  {o.get('summary', '')}")
    return

  if words:
    raise click.UsageError(f"Unexpected arguments: {' '.join(words)}. Give fields with -f/-F.")
  if not path:
    raise click.UsageError("Which endpoint? e.g. `qa api admin/settings`, or `qa api --list`.")
  address = api_path(path, srv.url)
  try:
    fields = parse_fields(raw_fields, typed_fields)
  except OSError as e:
    raise click.UsageError(f"Can't read the file of a field: {e}")
  body: Any = None
  if input_file is not None:
    try:
      body = json.load(input_file)
    except ValueError as e:
      raise click.UsageError(f"--input isn't JSON: {e}")
  method = (method or ('POST' if fields or body is not None else 'GET')).upper()
  params = None
  if method in QUERY_METHODS and body is None:
    params = {k: query_value(v) for k, v in fields.items()} or None
  elif fields:
    if body is None:
      body = {}
    if not isinstance(body, dict):
      raise click.UsageError("Fields can only be added to a JSON object given with --input.")
    body = {**body, **fields}
  extra_headers = {}
  for header in headers:
    name, sep, value = header.partition(':')
    if not sep or not name.strip():
      raise click.UsageError(f"-H {header!r}: give NAME:VALUE.")
    extra_headers[name.strip()] = value.strip()

  url = f"{srv.api_prefix}/{address}"
  try:
    r = request(method, url, token, params=params, **({'json': body} if body is not None else {}), headers=extra_headers)
  except requests.RequestException as e:
    fail(f"Could not reach QA-Board at {srv.url} ({describe_network_error(e)}). {srv.check_url()}")
  if include:
    click.echo(f"HTTP {r.status_code} {r.reason}", err=True)
    for name, value in r.headers.items():
      click.echo(f"{name}: {value}", err=True)
    click.echo(err=True)
  print_answer(r, as_text=compact)
  if r.status_code >= 400:
    fail(f"{method} {url} answered {describe_failure(r)}", hint=refusal_hint(r, srv))
