"""The API's description and docs page, on the real app"""
import re

import pytest
from werkzeug.exceptions import NotFound, MethodNotAllowed

from .test_jobs import storage  # noqa: F401 (fixture)


HTTP_METHODS = {'get', 'post', 'put', 'patch', 'delete'}


def test_documented_operations_reach_their_endpoint(app):
  """Each path of openapi.yaml, with placeholder values, is routed for its methods (not to another endpoint's catch-all)"""
  from backend.api.openapi import load_spec
  adapter = app.url_map.bind('localhost')
  spec = load_spec()
  wrong = []
  for path, operations in spec['paths'].items():
    # ids are integers in the routes (<int:...>): {output_id}, {input_id}, {collection_id}...
    url = '/api/v1' + re.sub(r'\{\w+_id\}', '1', path.replace('{branch}', 'main').replace('{commit}', '7622c337'))
    for method in set(operations) & HTTP_METHODS:
      try:
        endpoint, _ = adapter.match(url, method=method.upper())
      except (NotFound, MethodNotAllowed) as e:
        wrong.append(f"{method.upper()} {url}: {type(e).__name__}")
        continue
      if endpoint in ('api_docs', 'openapi_json'):
        wrong.append(f"{method.upper()} {url}: {endpoint}")
  assert not wrong, wrong


@pytest.mark.parametrize('url', ['/api/v1/openapi.json', '/api/v1/docs/', '/api/v1/docs/swagger-ui.css'])
def test_public_when_sign_in_is_required(client, monkeypatch, url):
  monkeypatch.setenv('QABOARD_LOGIN_REQUIRED', '1')
  response = client.get(url)
  assert response.status_code == 200, response.get_data(as_text=True)[:200]


def test_docs_redirects_to_the_page(client):
  response = client.get('/api/v1/docs')
  assert response.status_code == 301
  assert response.headers['Location'].endswith('docs/')


def test_the_document_describes_this_server(client):
  spec = client.get('/api/v1/openapi.json').get_json()
  assert spec['openapi'].startswith('3.1')
  assert spec['servers'][0]['url'] == '/api/v1'
  assert spec['components']['securitySchemes']['bearerAuth']['scheme'] == 'bearer'


def differences(schema, answer):
  """What an answer has that its schema doesn't allow: types, nulls, required fields"""
  from openapi_schema_validator import OAS31Validator
  from backend.api.openapi import load_spec
  spec = load_spec()
  assert schema in spec['components']['schemas'], schema
  validator = OAS31Validator({"$ref": f"#/components/schemas/{schema}", "components": spec['components']})
  return [f"{schema}.{'.'.join(map(str, e.absolute_path))}: {e.message[:200]}" for e in validator.iter_errors(answer)]


def test_answers_are_what_is_documented(client, storage):
  """
  The answers the web app is made of have the types of their schemas, and their `required` fields. The web app's own types
  are generated from them (tests/scripts/api_types.py)
  """
  from .test_jobs import World
  from backend.api.openapi import load_spec
  from backend.models import Output
  metrics = {"available_metrics": {"psnr": {"label": "PSNR", "smaller_is_better": False, "target": 30, "suffix": " dB"}}, "main_metrics": ["psnr"]}
  world = World(storage)
  world.project('group/repo', data={"qatools_config": {"project": {"name": "group/repo", "reference_branch": "main"}}, "qatools_metrics": metrics,
                                    "git": {"path_with_namespace": "group/repo", "default_branch": "main"}})
  reference = world.batch('group/repo', hexsha='b' * 40, branch='main')
  saved = world.run(reference, deleted=False, files=True, size=10)
  new = world.batch('group/repo', hexsha='a' * 40, branch='feature')
  # what runs have at their ends, and in the middle
  runs = [world.run(new, deleted=False, files=True, size=10), world.run(new, deleted=False, pending=True), world.run(new)]
  done = world.db.get(Output, runs[0].id)
  done.metrics = {"psnr": 28.5, "is_failed": False, "note": "dark"}
  done.missed = [{"metric": "psnr", "value": 28.5, "target": 30, "smaller_is_better": False}]
  done.configurations = ["base", {"isp": {"gain": 4}}]
  # on a collection's crop
  annotation = {"id": "abcdefghijklmnop", "set": "review/flare", "project": "group", "labels": ["flare", "sky"], "version": 2,
                "region": {"type": "bbox", "x": 1, "y": 2, "w": 30, "h": 40, "image_width": 640, "image_height": 480}}
  done.data = {**(done.data or {}), "annotations": [annotation, {"id": "bcdefghijklmnopq"}]}
  # what clients may not know
  unknown = world.batch('group/repo', hexsha='c' * 40, label='@alice| tuning', branch='')
  world.run(unknown, deleted=False)
  commit = unknown.ci_commit
  commit.message = commit.committer_name = commit.branch = commit.authored_datetime = None
  unknown.data = {"type": "local"}
  world.commit()

  def get(url):
    response = client.get(f'/api/v1{url}')
    assert response.status_code == 200, (url, response.get_data(as_text=True)[:300])
    return response.get_json()
  assert client.get('/api/v1/commits?project=group/repo&with_outputs=true&limit=10').headers['X-Has-More'] == 'false'
  commits = get('/commits?project=group/repo&with_outputs=true&limit=10&from=2000-01-01T00:00:00.000Z')
  commit = next(c for c in commits if c['id'] == 'a' * 40)
  assert len(commits) >= 2, commits
  assert set(commit['batches']['default']['outputs']) == {str(run.id) for run in runs}
  comparison = get(f'/commit/{"a" * 8}/compare?project=group/repo&reference=main')
  assert comparison['reference']['id'] == 'b' * 40 and comparison['reference']['type'] == 'branch'
  assert comparison['status'] != 'complete', "a run is still pending"
  # those are never left out, whatever `required` says
  schemas = load_spec()['components']['schemas']
  assert set(schemas['Comparison']['properties']) <= set(comparison)
  assert set(schemas['ComparedCommit']['properties']) <= set(comparison['commit'])
  assert 'artifacts' in get(f'/commit/{"a" * 8}?project=group/repo')
  # without the pending and failed runs: complete
  assert get(f'/commit/{"b" * 8}/compare?project=group/repo&reference={"b" * 8}')['status'] == 'complete'
  assert get(f'/output/{runs[0].id}')['data']['annotations'][0] == annotation
  answers = [
    *(('Commit', c) for c in commits), *(('Commit', c) for c in get('/commits?project=group/repo&limit=10')),
    *(('CommitWithRuns', get(f'/commit/{id * 8}?project=group/repo')) for id in 'abc'),
    ('Run', get(f'/output/{runs[0].id}')),
    ('Comparison', comparison), ('ComparedCommit', comparison['commit']), ('ComparedCommit', comparison['reference']),
    *(('BatchWithCommit', b) for b in get('/batches?project=group/repo&limit=10')),
    *(('ProjectSummary', p) for p in get('/projects?summary=true').values()),
    ('ProjectData', get('/project?project=group/repo')),
    ('Me', get('/user/me/')),
  ]
  found = [difference for schema, answer in answers for difference in differences(schema, answer)]
  assert not found, "\n".join(sorted(set(found)))
  assert get(f'/output/{saved.id}/manifest') == {"image.png": {"st_size": 10}}


def test_the_types_of_regions():
  """What a region is, by its `type`: for annotations, and for collections' members, which say where theirs came from"""
  box, time = {"x": 1, "y": 2, "w": 3, "h": 4}, {"type": "interval", "start": 1.5, "end": 4.0}
  said = {"annotation": {"id": "a" * 16, "labels": ["horn"], "version": 1}}
  for region in (box, {**box, "type": "bbox", "image_width": 10, "image_height": 10}, time, {**time, **box}):
    assert differences('AnnotationRegion', region) == differences('Region', {**region, **said}) == [], region
  for region in ({"type": "interval", "start": 1.5}, {"x": 1}, {**box, "type": "polygon"}, {**time, "start": "1"}):
    assert differences('AnnotationRegion', region) and differences('Region', region), region
