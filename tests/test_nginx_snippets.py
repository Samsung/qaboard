"""
The nginx snippets that check tokens fail closed (services/nginx/snippets). Here rather than in backend/tests: CI runs
those in the backend's image, which doesn't have the nginx configuration.
"""
import json
import re
import unittest
from pathlib import Path

SNIPPETS = Path(__file__).parent.parent / "services" / "nginx" / "snippets"
# backend/backend/uploads.py PROXY_CHECKED_HEADER: the backend's answer to the upload check
PROXY_CHECKED_HEADER = 'X-QABoard-Upload-Checked'


def server_blocks(text: str):
  """The text of each `server { ... }` of an nginx configuration, without its comments"""
  text = re.sub(r'#[^\n]*', '', text)
  for match in re.finditer(r'(^|[;{}\s])server\s*\{', text):
    depth, end = 0, match.end() - 1
    for end in range(match.end() - 1, len(text)):
      depth += {'{': 1, '}': -1}.get(text[end], 0)
      if depth == 0:
        break
    yield text[match.end():end]


class TestNginxSnippets(unittest.TestCase):
  def test_checks_refuse_without_their_server_snippet(self):
    """The checks nginx makes are locations of snippets/qaboard-files-server.conf: without it, they'd say yes to all"""
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    self.assertIn("set $qaboard_files_server_included 1;", server)
    checked = []
    for snippet in SNIPPETS.glob("*.conf"):
      text = snippet.read_text()
      for uri in re.findall(r'^\s*auth_request\s+(\S+);', text, re.M):
        if f"location = {uri} " in text:
          continue  # e.g. pgadmin.conf: its own check
        self.assertIn(f"location = {uri} ", server, (snippet.name, uri))
        self.assertIn("if ($qaboard_files_server_included != 1) {", text, snippet.name)
        checked.append(snippet.name)
    self.assertLessEqual({"qaboard-uploads-auth.conf", "qaboard-files-auth.conf", "qaboard-iiif-auth.conf", "qaboard-admins-only.conf"}, set(checked))

  def test_files_and_images_are_checked_by_default(self):
    """Private projects' files under /s/, and their images under /iiif/ (the image server reads the same files)"""
    root = SNIPPETS.parent.parent.parent
    for conf in (SNIPPETS.parent / "conf.d" / "qaboard.conf", root / "charts" / "qaboard" / "files" / "qaboard.conf"):
      text = conf.read_text()
      for location, snippet in (("location ^~ /s/ {", "include snippets/qaboard-files-auth.conf;"), ("location /iiif/ {", "include snippets/qaboard-iiif-auth.conf;")):
        block = text[text.index(location):text.index("\n  }", text.index(location))]
        self.assertIn(snippet, block, (conf, location))
    self.assertIn("restrictFiles: true", (root / "charts" / "qaboard" / "values.yaml").read_text())

  def test_the_image_server_gets_the_url_the_client_used(self):
    """Cantaloupe builds info.json's ids from X-Forwarded-*, and prefers X-Forwarded-Port to X-Forwarded-Host's port:
    not nginx's own port, which isn't the published one (e.g. 80 for 5151:80)"""
    root = SNIPPETS.parent.parent.parent
    forwarded = (SNIPPETS.parent / "conf.d" / "qaboard-forwarded.conf").read_text()
    self.assertIn("map $http_x_forwarded_host $qaboard_forwarded_host {", forwarded)
    self.assertIn("map $http_x_forwarded_proto $qaboard_forwarded_proto {", forwarded)
    for conf in (SNIPPETS.parent / "conf.d" / "qaboard.conf", root / "charts" / "qaboard" / "files" / "qaboard.conf"):
      text = conf.read_text()
      block = text[text.index("location /iiif/ {"):text.index("\n  }", text.index("location /iiif/ {"))]
      self.assertIn("proxy_set_header X-Forwarded-Proto $qaboard_forwarded_proto;", block, conf)
      self.assertIn("proxy_set_header X-Forwarded-Host $qaboard_forwarded_host;", block, conf)
      self.assertIn("proxy_set_header X-Forwarded-Port $http_x_forwarded_port;", block, conf)
      self.assertNotIn("$server_port", block, conf)

  def test_image_checks_are_cached_per_image_and_credentials(self):
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    check = server[server.index("location = /__qaboard/iiif-auth {"):]
    check = check[:check.index("\n}")]
    self.assertIn('uwsgi_cache_key "$qaboard_iiif_identifier|$http_authorization|$http_cookie";', check)
    files = (SNIPPETS.parent / "conf.d" / "qaboard-files.conf").read_text()
    regex = re.search(r'map \$request_uri \$qaboard_iiif_identifier \{[^}]*"~(\^/iiif/[^"]*)"', files).group(1)
    regex = regex.replace("(?<", "(?P<")
    self.assertEqual(re.match(regex, "/iiif/2/mnt%2Fa%2Fb.png/full/max/0/default.jpg").group("identifier"), "mnt%2Fa%2Fb.png")
    self.assertEqual(re.match(regex, "/iiif/3/mnt%2Fb.png?x=1").group("identifier"), "mnt%2Fb.png")

  def test_the_backend_knows_nginx_checked_the_token(self):
    """The backend's yes reaches the endpoints that receive files (uploads.unchecked_by_proxy)"""
    uploads_auth = (SNIPPETS / "qaboard-uploads-auth.conf").read_text()
    header = PROXY_CHECKED_HEADER.lower().replace('-', '_')
    self.assertIn(f"auth_request_set $qaboard_upload_checked $upstream_http_{header};", uploads_auth)
    self.assertIn("uwsgi_param QABOARD_UPLOAD_CHECKED $qaboard_upload_checked;", uploads_auth)

  def test_the_header_name_is_the_backends(self):
    uploads = Path(__file__).parent.parent / "backend" / "backend" / "uploads.py"
    self.assertIn(f"PROXY_CHECKED_HEADER = '{PROXY_CHECKED_HEADER}'", uploads.read_text())

  def test_files_being_received_arent_served(self):
    files = (SNIPPETS / "qaboard-files.conf").read_text()
    self.assertIn('if ($uri ~ "/\\.qaboard-upload-") {\n  return 404;', files)
    # before anything else can answer
    self.assertLess(files.index('qaboard-upload-'), files.index('include cors;'))
    uploads = Path(__file__).parent.parent / "backend" / "backend" / "uploads.py"
    self.assertIn("TEMPORARY_PREFIX = '.qaboard-upload-'", uploads.read_text())

  def test_files_are_served_with_nosniff(self):
    """add_header in an "if" drops the others: every block that sets the files' CSP sets nosniff too"""
    nginx = SNIPPETS.parent
    for text in ((nginx / "cors").read_text(), (SNIPPETS / "qaboard-files.conf").read_text()):
      self.assertEqual(text.count('$qaboard_files_csp always;'), text.count('add_header "X-Content-Type-Options" $qaboard_files_nosniff always;'))
    self.assertIn("map $uri $qaboard_files_nosniff {", (nginx / "conf.d" / "qaboard-files.conf").read_text())

  def test_xml_files_are_sandboxed(self):
    csp = (SNIPPETS.parent / "conf.d" / "qaboard-files.conf").read_text()
    pattern = re.findall(r'^\s*"(~\*\^on[^"]*)"', csp, re.M)
    # the storage's files ($qaboard_files_csp), and the same for the files proxied from projects' buckets
    # ($qaboard_object_csp: no path, $uri is the internal location's)
    self.assertEqual(len(pattern), 4)
    self.assertEqual([r'/s/' in regex for regex in pattern], [True, True, False, False])
    for regex in pattern:
      key = "on|iframe|/s/a/b|{}" if '/s/' in regex else "on|iframe|{}"
      for content_type in ("text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml", "text/xsl", "application/rss+xml", "text/xml; charset=utf-8"):
        self.assertTrue(re.search(regex[2:], key.format(content_type), re.I), (regex, content_type))
      for content_type in ("application/pdf", "image/png", "text/plain", "application/json"):
        self.assertFalse(re.search(regex[2:], key.format(content_type), re.I), (regex, content_type))

  def test_servers_that_serve_files_include_the_server_snippet(self):
    """snippets/qaboard-files.conf sends the storage's 404 to @qaboard_object, a location of the server snippet. nginx
    can't make that error_page depend on it: without the snippet, nginx -t passes and every missing file is a 500"""
    root = SNIPPETS.parent.parent.parent
    confs = [*(SNIPPETS.parent / "conf.d").glob("*.conf"), *root.glob("deployments/*/nginx/*.conf"), *root.glob("charts/qaboard/files/*.conf")]
    checked = 0
    for conf in confs:
      for server in server_blocks(conf.read_text()):
        if "include snippets/qaboard-files.conf;" in server:
          self.assertIn("include snippets/qaboard-files-server.conf;", server, conf)
          checked += 1
    self.assertGreaterEqual(checked, 4)

  def test_files_in_buckets_are_proxied_without_the_users_credentials(self):
    """Runs' files in their project's bucket (backend/buckets.py): the storage's 404 asks the backend, which checks who asks"""
    files = (SNIPPETS / "qaboard-files.conf").read_text()
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    self.assertIn("error_page 404 = @qaboard_object;", files)
    # the bucket's own errors get an error page too: we got there through one
    self.assertIn("recursive_error_pages on;", files)
    ask = server[server.index("location @qaboard_object {"):server.index("location = /__qaboard/object {")]
    self.assertIn("uwsgi_param PATH_INFO /api/v1/files/object;", ask)
    self.assertIn("uwsgi_param QABOARD_ORIGINAL_URI $request_uri;", ask)
    self.assertIn("uwsgi_param QABOARD_ORIGINAL_METHOD $request_method;", ask)
    # large downloads: the backend's 302 to the bucket reaches the browser (bucket_files.browser_redirect), and the
    # browser's Sec-Fetch-* headers reach the backend, which decides on them
    self.assertNotIn("uwsgi_intercept_errors", ask)
    self.assertNotIn("uwsgi_pass_request_headers off", ask)
    self.assertNotIn("uwsgi_hide_header Location", ask)
    proxy =server[server.index("location = /__qaboard/object {"):server.index("location @qaboard_object_missing {")]
    # only the backend's answer says where: clients can't reach the location, nor name a URL
    self.assertIn("internal;", proxy)
    self.assertIn("set $qaboard_object_url $upstream_http_x_qaboard_object_url;", proxy)
    self.assertIn("proxy_pass $qaboard_object_url;", proxy)
    # no cookie, no token to the bucket; its errors (bucket names, keys) and headers don't come back
    self.assertIn("proxy_pass_request_headers off;", proxy)
    self.assertIn("proxy_intercept_errors on;", proxy)
    # The bucket's answer never steers nginx: an X-Accel-Redirect from it would come back here with a URL of its
    # choice (the variable reads the latest upstream's header), and nginx would fetch internal addresses for it
    ignored = re.search(r'proxy_ignore_headers ([^;]+);', proxy).group(1).split()
    self.assertLessEqual({"X-Accel-Redirect", "Set-Cookie"}, set(ignored))
    # nor the browser: no redirect, no header that acts on our origin, and the type the backend said, not the bucket's
    intercepted = re.search(r'error_page ([\d ]+)= @qaboard_object_missing;', proxy).group(1).split()
    self.assertLessEqual({"301", "302", "303", "307", "308", "403", "404"}, set(intercepted))
    # its failures are a short 502 of ours, not its XML (which names the bucket and the key)
    self.assertRegex(proxy, r'error_page 500 501 502 503 504 = @qaboard_object_unavailable;')
    for header in ("Content-Type", "Location", "Refresh", "Clear-Site-Data", "Link", "X-Accel-Redirect"):
      self.assertIn(f"proxy_hide_header {header};", proxy)
    self.assertIn("proxy_hide_header Set-Cookie;", proxy)
    self.assertIn('add_header "X-Content-Type-Options" nosniff always;', proxy)
    self.assertIn('add_header "Content-Security-Policy" $qaboard_object_csp always;', proxy)
    # the same header and endpoint as the backend's
    api = (SNIPPETS.parent.parent.parent / "backend" / "backend" / "api" / "files.py").read_text()
    self.assertIn("OBJECT_REDIRECT = '/__qaboard/object'", api)
    self.assertIn("'X-QABoard-Object-URL': url", api)
    self.assertIn("resolver $resolvers", (SNIPPETS.parent / "configure.sh").read_text())


class TestNginxErrors(unittest.TestCase):
  """nginx's own errors (the backend doesn't answer) and the maintenance page: snippets/qaboard-errors.conf"""
  root = SNIPPETS.parent.parent.parent
  confs = (SNIPPETS.parent / "conf.d" / "qaboard.conf", root / "charts" / "qaboard" / "files" / "qaboard.conf")

  def test_servers_include_the_error_pages(self):
    for conf in self.confs:
      server = next(server_blocks(conf.read_text()))
      self.assertIn("include snippets/qaboard-errors.conf;", server, conf)
      # without the web app's files, the error page rather than an internal redirection cycle (500)
      self.assertIn("try_files $uri $uri/index.html $uri.html /index.html =503;", server, conf)

  def test_the_backends_own_errors_are_passed_on(self):
    """Its 503s say why (read-only mode, the database down): nginx only replaces the errors it makes itself"""
    for conf in self.confs:
      text = conf.read_text()
      api = text[text.index("location ^~ /api {"):text.index("\n  }", text.index("location ^~ /api {"))]
      self.assertNotIn("intercept_errors", api, conf)
    for snippet in ("qaboard-uploads-auth.conf", "qaboard-uploads-authorize.conf", "qaboard-errors.conf"):
      self.assertNotIn("intercept_errors", re.sub(r"#[^\n]*", "", (SNIPPETS / snippet).read_text()), snippet)

  def test_locations_with_their_own_error_pages_get_these_too(self):
    """error_page in a location replaces the server's: the API's locations that set some add it again"""
    page = "error_page 502 503 504 /__qaboard/errors/unavailable.$qaboard_error_type;"
    self.assertIn(page, (SNIPPETS / "qaboard-errors.conf").read_text())
    for snippet in ("qaboard-uploads-auth.conf", "qaboard-admins-only.conf"):
      self.assertIn(page, (SNIPPETS / snippet).read_text(), snippet)
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    refused = server[server.index("location @qaboard_upload_refused {"):]
    refused = refused[:refused.index("\n}")]
    self.assertIn(page, refused)
    # A 500 of the upload itself, after the check said yes (e.g. nginx couldn't write the body), stays a 500: asking
    # the check again would answer its 204, and the client would think the file was sent
    uploads = (SNIPPETS / "qaboard-uploads-auth.conf").read_text()
    self.assertIn("error_page 401 403 500 = @qaboard_upload_refused;", uploads)
    self.assertIn("auth_request_set $qaboard_upload_check_status $upstream_status;", uploads)
    self.assertIn("recursive_error_pages on;", uploads)
    self.assertRegex(refused, r'if \(\$qaboard_upload_check_status ~ "\^2"\) \{\s*return 500;')

  def test_programs_get_json_browsers_get_a_page(self):
    text = (SNIPPETS.parent / "conf.d" / "qaboard-errors.conf").read_text()
    rules = re.findall(r'^\s*"~(\*?)([^"]*)"\s+(\w+);', text, re.M)
    self.assertTrue(rules)

    def error_type(accept, uri):
      for flags, regex, value in rules:
        if re.search(regex, f"{accept}|{uri}", re.I if flags else 0):
          return value
      return "html"
    self.assertEqual(error_type("*/*", "/api/v1/output/7/files/log.txt"), "json")
    self.assertEqual(error_type("application/json, text/plain, */*", "/api/v1/commits?project=a"), "json")
    self.assertEqual(error_type("", "/api"), "json")
    self.assertEqual(error_type("*/*", "/webhook"), "json")
    self.assertEqual(error_type("application/json, text/event-stream", "/mcp"), "json")
    self.assertEqual(error_type("*/*", "/.well-known/oauth-authorization-server"), "json")
    self.assertEqual(error_type("text/html,application/xhtml+xml,*/*;q=0.8", "/api/v1/user/auth/oidc/callback?code=1"), "html")
    self.assertEqual(error_type("text/html", "/committish/a"), "html")
    self.assertEqual(error_type("*/*", "/apis"), "html")

  def test_the_json_answers(self):
    """The shape `qa` and the web app read (reason unavailable or maintenance), whichever the server-side include writes"""
    text = (SNIPPETS.parent / "errors" / "unavailable.json").read_text()
    maintenance = re.search(r'<!--# if expr="\$qaboard_maintenance" -->(.*?)<!--# else -->', text, re.S).group(1)
    unavailable = re.search(r'<!--# else -->(.*?)<!--# endif -->', text, re.S).group(1)
    include = '<!--# include virtual="/__qaboard/errors/message.json" stub="null" -->'
    self.assertIn(include, maintenance)
    self.assertIn('<!--# block name="null" -->null<!--# endblock -->', text)
    for message in ('null', '"Back at 14:00"\n'):
      answer = json.loads(maintenance.replace(include, message))
      self.assertEqual((answer["reason"], answer["retry_after"]), ("maintenance", 30))
      self.assertEqual(answer["message"], None if message == 'null' else "Back at 14:00")
    answer = json.loads(unavailable)
    self.assertEqual((answer["reason"], answer["retry_after"]), ("unavailable", 30))
    self.assertTrue(answer["error"])
    snippet = (SNIPPETS / "qaboard-errors.conf").read_text()
    self.assertIn("add_header Retry-After 30 always;", snippet)
    self.assertIn("alias /etc/qaboard/maintenance/message.json;", snippet)

  def test_the_maintenance_switch_is_where_the_tools_write_it(self):
    snippet = (SNIPPETS / "qaboard-errors.conf").read_text()
    self.assertIn("if (-f /etc/qaboard/maintenance/on) {", snippet)
    # the error pages are internal redirects, which come through the check again
    self.assertIn('if ($qaboard_maintenance_uri ~ "^on(?!/__qaboard/errors/)") {', snippet)
    self.assertIn('MAINTENANCE_DIR = "/etc/qaboard/maintenance"', (self.root / "deployments" / "deploy.py").read_text())
    self.assertIn("- maintenance:/etc/qaboard/maintenance\n", (self.root / "docker-compose.yml").read_text())
    proxy = (self.root / "charts" / "qaboard" / "templates" / "proxy.yaml").read_text()
    self.assertIn("{name: maintenance, mountPath: /etc/qaboard/maintenance, readOnly: true}", proxy)
    self.assertIn('"on": ""', proxy)
    self.assertIn("message.json: {{ toJson . | quote }}", proxy)
    # a change doesn't restart the proxy: kubelet updates the mounted folder
    checksum = re.search(r'checksum/nginx: ([^\n]*)', proxy).group(1)
    self.assertNotIn("maintenance", checksum)


if __name__ == '__main__':
  unittest.main()
