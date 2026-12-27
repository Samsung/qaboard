"""
People's pages (/~alice, backend/api/people.py): their card, the projects they work on, and who matches their commits
(mine.strict_identity_of). Filtered like the lists: to the projects the caller can read.
"""
from .test_ingest import PROJECT
from .test_mine import commit
from .test_public_ids import setting  # noqa: F401 (fixture)


def test_their_card(make_user, logged_in, client):
  make_user('alice', email='alice@example.com', profile={"title": "Algorithm engineer", "phone": "+1 555"})
  bob = logged_in('bob')
  card = bob.get('/api/v1/people/alice').get_json()
  assert (card['user_name'], card['full_name'], card['has_account'], card['is_me']) == ('alice', 'Alice', True, False)
  # what they do, not how to call them, and never their email
  assert card['profile'] == {"title": "Algorithm engineer"}
  assert 'email' not in card and 'alice@example.com' not in str(card)
  assert card['links'] == {"storage": False, "activity": True, "admin": False}
  # by public id, case-insensitive user names
  assert bob.get(f"/api/v1/people/{card['public_id']}").get_json()['user_name'] == 'alice'
  assert bob.get('/api/v1/people/ALICE').get_json()['user_name'] == 'alice'
  assert bob.get('/api/v1/people/bob').get_json()['is_me'] is True
  assert bob.get('/api/v1/people/bob').get_json()['links']['storage'] is True
  # signed out: no
  assert client.get('/api/v1/people/alice').status_code == 401


def test_nobody_and_sign_ups(make_user, logged_in, client):
  bob = logged_in('bob')
  assert bob.get('/api/v1/people/nobody').status_code == 404
  # integer ids would enumerate accounts
  assert bob.get('/api/v1/people/1').status_code == 404
  make_user('eve', status='pending')
  assert bob.get('/api/v1/people/eve').status_code == 404
  # people without an account who sent runs: their runs
  commit(client, 'a' * 40, label='@jdoe| try', user='jdoe')
  card = bob.get('/api/v1/people/jdoe').get_json()
  assert (card['user_name'], card['has_account']) == ('jdoe', False)
  assert bob.get('/api/v1/people/jdoe/projects').get_json()['projects'][0]['batches'] == 1


def test_their_projects(make_user, logged_in, client, monkeypatch):
  make_user('alice', email='alice@example.com')
  commit(client, 'a' * 40, label='@alice| try', user='alice')                                       # she ran it
  commit(client, 'b' * 40, committer='Alice', email='alice@example.com', job_type='ci', user='qaboard')  # she wrote it
  commit(client, 'c' * 40, committer='Bob', email='bob@example.com', job_type='ci', user='qaboard')
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root, carol = logged_in('root'), logged_in('carol')
  answer = carol.get('/api/v1/people/alice/projects').get_json()
  assert answer['days'] == 365
  [row] = answer['projects']
  assert {k: row[k] for k in ('project', 'batches', 'ci_batches', 'commits')} == {"project": PROJECT, "batches": 1, "ci_batches": 0, "commits": 1}
  assert row['last_activity'].endswith('Z')
  assert carol.get('/api/v1/people/alice/projects', query_string={"days": "x"}).status_code == 400

  # a project carol can't read: not even counted
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  assert carol.get('/api/v1/people/alice/projects').get_json()['projects'] == []
  assert len(root.get('/api/v1/people/alice/projects').get_json()['projects']) == 1
  assert root.get('/api/v1/people/alice').get_json()['links']['admin'] is True


def test_typed_emails_count_unless_someone_else_has_them(make_user, logged_in, client):
  """Anyone can type a colleague's email as one of their git emails: on others' pages, it counts only when uncontested"""
  make_user('alice', email='alice@example.com')
  mallory = logged_in('mallory')
  carol = logged_in('carol')
  commit(client, 'a' * 40, committer='Alice', email='alice@example.com', job_type='ci', user='qaboard')
  commit(client, 'b' * 40, committer='Mallory', email='m@home.org', job_type='ci', user='qaboard')
  commit(client, 'd' * 40, committer='Mallory', job_type='ci', user='qaboard')   # an old commit, by name only

  mallory.post('/api/v1/user/preferences', json={"preferences": {"git_emails": ["ALICE@example.com", "m@home.org"]}})
  def projects(who):
    return carol.get(f'/api/v1/people/{who}/projects').get_json()['projects']
  # alice's email is alice's: it counts for her, not for mallory, whose home email counts
  assert [r['commits'] for r in projects('alice')] == [1]
  assert [r['commits'] for r in projects('mallory')] == [1]
  # the same for the project page's lists of someone's commits
  from .test_mine import commits
  assert set(commits(carol, scope='mine', user='mallory')) == {'b'}
  # mallory's own list of "mine" still has all she claims, her name's commit too
  assert set(commits(mallory, scope='mine')) == {'a', 'b', 'd'}
  counts = carol.get('/api/v1/commit-counts', query_string={"project": PROJECT, "user": "mallory", "from": "2026-09-01T00:00:00.000Z", "to": "2026-10-30T00:00:00.000Z"}).get_json()
  assert counts['mine'] == 1


def test_project_service_accounts(make_user, logged_in, client, monkeypatch):
  """A project's bots are shown to those who read the project only"""
  make_user('ci-bot', kind='service', owner_type='project', owner_id=PROJECT, login_type='SERVICE')
  commit(client, 'a' * 40, job_type='ci', user='qaboard')
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  root, carol = logged_in('root'), logged_in('carol')
  assert carol.get('/api/v1/people/ci-bot').get_json()['owner'] == {"type": "project", "project": PROJECT}
  assert root.post('/api/v1/project/access/visibility', json={"project": PROJECT, "visibility": "private"}).status_code == 200
  assert carol.get('/api/v1/people/ci-bot').status_code == 404


def test_new_projects_dont_start_with_a_tilde(client):
  from .test_ingest import output_payload
  response = client.post('/api/v1/output/', json={**output_payload(), "project": "~alice/repo"})
  assert response.status_code in (400, 403), response.get_data(as_text=True)


def test_servers_of_several_organizations(make_user, logged_in, setting, monkeypatch):
  """users.directory "shared": only people who share a project or a group with you have a page for you"""
  setting('QABOARD_USERS_DIRECTORY', 'shared')
  make_user('alice')
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  bob, root = logged_in('bob'), logged_in('root')
  assert bob.get('/api/v1/people/alice').status_code == 404
  assert bob.get('/api/v1/people/alice/projects').status_code == 404
  assert bob.get('/api/v1/people/bob').status_code == 200
  assert root.get('/api/v1/people/alice').status_code == 200
