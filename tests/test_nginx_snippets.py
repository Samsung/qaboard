"""
The nginx snippets that check tokens fail closed (services/nginx/snippets). Here rather than in backend/tests: CI runs
those in the backend's image, which doesn't have the nginx configuration.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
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

  def test_the_charts_pages_have_the_app_headers(self):
    """The chart's configuration has a copy of snippets/qaboard-app-headers.conf for the web app's pages"""
    headers = re.findall(r'^add_header .*;$', (SNIPPETS / "qaboard-app-headers.conf").read_text(), re.M)
    self.assertEqual(len(headers), 5)
    text = (SNIPPETS.parent.parent.parent / "charts" / "qaboard" / "files" / "qaboard.conf").read_text()
    block = text[text.index("location / {"):text.index("\n  }", text.index("location / {"))]
    for header in headers:
      self.assertIn(header, block)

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
    self.assertEqual(re.match(regex, "/iiif/2/mnt%2Fb.png/info.json").group("identifier"), "mnt%2Fb.png")
    # the image server resolves these: the URL may read another image than its first part's, it is checked alone
    for url in ("/iiif/2/mnt%2Fpublic.png/../mnt%2Fprivate.png/info.json", "/iiif/2/x/%2e%2E/mnt%2Fprivate.png/info.json",
                "/iiif/2/mnt%2Fpublic.png;/../mnt%2Fprivate.png/info.json", "/iiif/2/x/..;/mnt%2Fprivate.png/info.json",
                "/iiif/2//mnt%2Fprivate.png/info.json", "/iiif/../iiif/2/mnt%2Fprivate.png/info.json", "/iiif/2/./mnt%2Fx.png/info.json"):
      self.assertIsNone(re.match(regex, url), url)
    self.assertIn("default $request_uri;", files[files.index("$qaboard_iiif_identifier {"):])

  def test_the_files_check_is_asked_about_the_file_nginx_serves(self):
    """$uri, not the raw $request_uri, that the backend would read another way (tests/test_nginx_files.py runs nginx)"""
    auth = (SNIPPETS / "qaboard-files-auth.conf").read_text()
    self.assertLess(auth.index("set $qaboard_files_uri $uri;"), auth.index("auth_request /__qaboard/files-auth;"))
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    check = server[server.index("location = /__qaboard/files-auth {"):]
    check = check[:check.index("\n}")]
    self.assertIn("uwsgi_param QABOARD_ORIGINAL_PATH $qaboard_files_uri;", check)
    self.assertNotIn("$request_uri", check)
    api = (SNIPPETS.parent.parent.parent / "backend" / "backend" / "api" / "files.py").read_text()
    self.assertIn("request.environ.get('QABOARD_ORIGINAL_PATH')", api)
    # projects.hide_from_outsiders: the backend's header says to answer like for a file that doesn't exist
    self.assertIn("auth_request_set $qaboard_files_hidden $upstream_http_x_qaboard_hidden;", auth)
    self.assertIn("HIDDEN_HEADER = 'X-QABoard-Hidden'", api)
    self.assertIn("error_page 403 = @qaboard_files_refused;", (SNIPPETS / "qaboard-files.conf").read_text())

  def test_the_backend_knows_nginx_checked_the_token(self):
    """The backend's yes reaches the endpoints that receive files (uploads.unchecked_by_proxy)"""
    uploads_auth = (SNIPPETS / "qaboard-uploads-auth.conf").read_text()
    header = PROXY_CHECKED_HEADER.lower().replace('-', '_')
    self.assertIn(f"auth_request_set $qaboard_upload_checked $upstream_http_{header};", uploads_auth)
    self.assertIn("uwsgi_param QABOARD_UPLOAD_CHECKED $qaboard_upload_checked;", uploads_auth)

  def test_uploads_are_checked_for_runs_named_by_either_id(self):
    """`qa` sends runs' files to output/<id>/files/: their integer id, or their public id (only the latter with
    api.hide_integer_ids, qaboard/public_ids.py). A URL the location misses goes to /api/, unchecked: the backend refuses it"""
    root = SNIPPETS.parent.parent.parent
    confs = (SNIPPETS.parent / "conf.d" / "qaboard.conf", root / "charts" / "qaboard" / "files" / "qaboard.conf")
    # the sites' confs moved to the site repositories, checked by their CI
    regexes = set()
    for conf in confs:
      text = re.sub(r'#[^\n]*', '', conf.read_text())
      # with a `{` (as in {16}) nginx needs the regex in quotes
      for regex in re.findall(r'location\s+~\*?\s+([^"\s][^\s]*)\s*\{', text):
        self.assertNotIn("{", regex, (conf, regex))
      found = [regex for regex, block in re.findall(r'location\s+~\s+"([^"]+)"\s*\{([^}]*)\}', text)
               if "include snippets/qaboard-uploads-auth.conf;" in block and "/files/" in regex]
      self.assertEqual(len(found), 1, conf)
      regexes.add(found[0])
    self.assertEqual(len(regexes), 1, regexes)
    regex = re.compile(regexes.pop())
    for url in ("/api/v1/output/flvzxwr6rjpi3hw4/files/log.txt", "/api/v1/output/7/files/log.txt",
                f"/api/v1/commit/{'a' * 40}/artifacts/files/build/app"):
      self.assertTrue(regex.match(url), url)
    for url in ("/api/v1/output/flvzxwr6rjpi3hw/files/log.txt", "/api/v1/output/FLVZXWR6RJPI3HW4/files/a",
                "/api/v1/output/7/manifest", "/api/v1/output/flvzxwr6rjpi3hw4/upload-plan"):
      self.assertFalse(regex.match(url), url)
    # the backend's routes take the same ids (backend/public_ids.py RefConverter)
    public_ids = (root / "backend" / "backend" / "public_ids.py").read_text()
    self.assertIn("regex = r'(?:[0-9]{1,18}|[a-z2-7]{%d})' % LENGTH", public_ids)
    self.assertIn("LENGTH = 16", (root / "qaboard" / "public_ids.py").read_text())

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
    text = (SNIPPETS.parent / "conf.d" / "qaboard-files.conf").read_text()
    csp = ''.join(re.findall(r'map [^{]* \$qaboard_(?:files|object)_csp \{[^}]*\}', text))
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

  def test_users_html_opened_in_a_tab_gets_the_file_page(self):
    """QABOARD_FRAME_HTML: users' HTML, SVG and XML are never a page of their own on our host"""
    nginx = SNIPPETS.parent
    files = (nginx / "conf.d" / "qaboard-files.conf").read_text()
    block = files[files.index('$qaboard_files_frame {'):]
    regex = re.search(r'"~\*(\^on[^"]*)"\s+frame;', block[:block.index('}')]).group(1)

    def frames(dest="document", download="", uri="/s/algo/run/report.html", frame="on"):
      return bool(re.search(regex, f"{frame}|{dest}|{download}|{uri}", re.I))
    self.assertTrue(frames())
    for uri in ("/s/a/b.htm", "/s/a/Report.HTML", "/s/a/drawing.svg", "/s/a/d.svgz", "/s/a/junit.xml", "/s/a/feed.rss", "/s/a/x.xhtml", "/s/a|b/r.html"):
      self.assertTrue(frames(uri=uri), uri)
    for uri in ("/s/a/image.png", "/s/a/report.pdf", "/s/a/log.txt", "/s/a/report.html.txt", "/s/a/folder/", "/api/v1/x.html", "/report.html"):
      self.assertFalse(frames(uri=uri), uri)
    # what pages fetch, frames, images, ?download, clients that don't say (scripts, `qa`), and when it's off
    for dest in ("iframe", "empty", "image", "object", ""):
      self.assertFalse(frames(dest=dest), dest)
    self.assertFalse(frames(download="attachment"))
    self.assertFalse(frames(frame="off"))
    # every extension nginx gives a type that can run scripts (those the CSP sandboxes)
    active = re.compile(r'(text/html|application/xhtml\+xml|image/svg\+xml|text/xml|text/xsl|application/xml|application/[^;]*\+xml)$')
    extensions = [ext for line in (nginx / "mime.types").read_text().splitlines()
                  if (m := re.match(r'\s*(\S+/\S+)\s+([^;]+);', line)) and active.match(m.group(1)) for ext in m.group(2).split()]
    self.assertIn("html", extensions)
    for ext in extensions:
      self.assertTrue(frames(uri=f"/s/a/file.{ext}"), ext)
    # the web app's dev server does the same
    vite = (nginx.parent.parent / "webapp" / "vite.config.js").read_text()
    self.assertIn(re.search(r'\\\.\(([^)]+)\)\$', regex).group(1), vite)
    # ?download, anywhere in the query
    download = re.search(r'map \$request_uri \$qaboard_files_download \{[^}]*"~([^"]*)" attachment;', files).group(1)
    for uri in ("/s/a.html?download", "/s/a.html?x=1&download=1", "/s/a.html?download&x"):
      self.assertTrue(re.search(download, uri), uri)
    for uri in ("/s/a.html", "/s/a.html?downloads", "/s/download.html", "/s/a.html?x=download"):
      self.assertFalse(re.search(download, uri), uri)

    snippet = (SNIPPETS / "qaboard-files.conf").read_text()
    self.assertIn("if ($qaboard_files_frame = frame) {\n  rewrite ^ /__qaboard/files.html last;", snippet)
    # the page and the file have the same URL: browsers' caches keep them apart
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    page = server[server.index("location = /__qaboard/files.html {"):]
    self.assertIn('add_header Vary "Accept, Sec-Fetch-Dest";', page[:page.index("\n}")])
    # add_header in an "if" drops the others: every block that sets the files' CSP sets these too
    for text in ((nginx / "cors").read_text(), snippet):
      count = text.count('$qaboard_files_csp always;')
      self.assertEqual(count, text.count('add_header "Content-Disposition" $qaboard_files_disposition always;'))
      self.assertEqual(count, text.count('add_header "Vary" $qaboard_files_vary always;'))
    proxy = server[server.index("location = /__qaboard/object {"):server.index("location @qaboard_object_missing {")]
    self.assertIn('add_header "Content-Disposition" $qaboard_files_download always;', proxy)
    self.assertIn('add_header "Vary" $qaboard_object_vary always;', proxy)
    # files of buckets: the backend decides for the types nginx doesn't know, with nginx's setting
    ask = server[server.index("location @qaboard_object {"):server.index("location = /__qaboard/object {")]
    self.assertIn("uwsgi_param QABOARD_FRAME_HTML $qaboard_frame_html;", ask)
    api = (nginx.parent.parent / "backend" / "backend" / "api" / "files.py").read_text()
    self.assertIn("FILE_PAGE = '/__qaboard/files.html'", api)
    self.assertIn("request.environ.get('QABOARD_FRAME_HTML') != 'on'", api)
    # on by default, only with the sandbox: its scripts run sandboxed in the page
    configure = (nginx / "configure.sh").read_text()
    self.assertIn('"${QABOARD_FRAME_HTML:-true}"', configure)
    self.assertIn("*) frame_html=$sandbox_html ;;", configure)
    # never on the host of users' files (QABOARD_FILES_URL): served as they are there
    self.assertIn("map \\$qaboard_on_files_host \\$qaboard_frame_html { default $frame_html; 1 off; }", configure)

  def test_servers_that_serve_files_include_the_server_snippet(self):
    """snippets/qaboard-files.conf sends the storage's 404 to @qaboard_object, a location of the server snippet. nginx
    can't make that error_page depend on it: without the snippet, nginx -t passes and every missing file is a 500"""
    root = SNIPPETS.parent.parent.parent
    # the sites' confs moved to the site repositories, checked by their CI: only the server's and the chart's remain
    confs = [*(SNIPPETS.parent / "conf.d").glob("*.conf"), *root.glob("charts/qaboard/files/*.conf")]
    checked = 0
    for conf in confs:
      for server in server_blocks(conf.read_text()):
        if "include snippets/qaboard-files.conf;" in server:
          self.assertIn("include snippets/qaboard-files-server.conf;", server, conf)
          checked += 1
    self.assertGreaterEqual(checked, 2)

  def test_files_in_buckets_are_proxied_without_the_users_credentials(self):
    """Runs' files in their project's bucket (backend/buckets.py): the storage's 404 asks the backend, which checks who asks"""
    files = (SNIPPETS / "qaboard-files.conf").read_text()
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    self.assertIn("error_page 404 = @qaboard_object;", files)
    # the bucket's own errors get an error page too: we got there through one
    self.assertIn("recursive_error_pages on;", files)
    ask = server[server.index("location @qaboard_object {"):server.index("location = /__qaboard/object {")]
    self.assertIn("uwsgi_param PATH_INFO /api/v1/files/object;", ask)
    # the file nginx looked for, and the URL for its query
    self.assertIn("uwsgi_param QABOARD_ORIGINAL_PATH $uri;", ask)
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
    # the URL may name an address the backend checked (endpoints `*` allows: backend/buckets.py proxy_target): the
    # host it was signed for goes in Host and SNI (nginx 1.24 tried: SNI without the port, Host as given)
    self.assertIn("set $qaboard_object_host $upstream_http_x_qaboard_object_host;", proxy)
    self.assertIn("proxy_set_header Host $qaboard_object_host;", proxy)
    self.assertIn("proxy_ssl_name $qaboard_object_host;", proxy)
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
    self.assertIn("'X-QABoard-Object-URL': target, 'X-QABoard-Object-Host': host", api)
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
    for snippet in ("qaboard-uploads-auth.conf", "qaboard-admins-only.conf", "qaboard-iiif-auth.conf"):
      self.assertIn(page, (SNIPPETS / snippet).read_text(), snippet)
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    refused = server[server.index("location @qaboard_upload_refused {"):]
    refused = refused[:refused.index("\n}")]
    self.assertIn(page, refused)
    # A 500 of the upload itself, after the check said yes (e.g. nginx couldn't write the body), stays a 500, and one of
    # a check that wasn't asked too: asking the check again would answer its 204, and the client would think the file
    # was sent (with a real nginx: test_nginx_files.py)
    uploads = (SNIPPETS / "qaboard-uploads-auth.conf").read_text()
    self.assertIn("error_page 401 403 500 = @qaboard_upload_refused;", uploads)
    self.assertIn("auth_request_set $qaboard_upload_check_status $upstream_status;", uploads)
    self.assertIn("recursive_error_pages on;", uploads)
    self.assertRegex(refused, r'if \(\$qaboard_upload_check_status !~ "\[45\]\[0-9\]\[0-9\]\$"\) \{\s*return 500 ')
    self.assertIn("uwsgi_param QABOARD_UPLOAD_REFUSED 1;", refused)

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
    # runs' files: programs read them, browsers open them
    self.assertEqual(error_type("*/*", "/s/mnt/qaboard/a/log.txt"), "json")
    self.assertEqual(error_type("text/html,application/xhtml+xml,*/*;q=0.8", "/s/mnt/qaboard/a/report.html"), "html")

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
    self.assertIn("add_header Retry-After $qaboard_error_retry_after always;", snippet)
    self.assertRegex((SNIPPETS.parent / "conf.d" / "qaboard-errors.conf").read_text(),
                     r'map \$uri \$qaboard_error_retry_after \{\s*default 30;')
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


def directives(text: str) -> list:
  """An nginx file's directives, without comments and blank lines"""
  return [line.strip() for line in re.sub(r'#[^\n]*', '', text).splitlines() if line.strip()]


class TestFilesHostScript(unittest.TestCase):
  """QABOARD_FILES_URL (services/nginx/files-host.sh, run by configure.sh): users' files on hosts of their own, a base"""
  root = SNIPPETS.parent.parent.parent

  def render(self, **env):
    """What files-host.sh writes with these variables, or the CompletedProcess when it fails"""
    with tempfile.TemporaryDirectory() as folder:
      os.makedirs(os.path.join(folder, "conf.d"))
      result = subprocess.run(["sh", str(SNIPPETS.parent / "files-host.sh"), folder], capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env})
      if result.returncode != 0:
        return result
      return (Path(folder) / "conf.d" / "qaboard-files-host-names.conf").read_text()

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_unset_nothing_changes(self):
    """Unset: no host is the files host, and the repository's file says the same"""
    rendered = self.render(QABOARD_URL="https://qaboard.example.com")
    self.assertEqual(directives(rendered), directives((SNIPPETS.parent / "conf.d" / "qaboard-files-host-names.conf").read_text()))
    self.assertIn('map $host $qaboard_files_url { default ""; }', rendered)

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_the_host_and_the_apps_url(self):
    rendered = self.render(QABOARD_FILES_URL="https://Files.Example.NET/", QABOARD_URL="https://qaboard.example.com/")
    self.assertIn("files.example.net 1;", directives(rendered))
    # every name under the base is a files host; projects' are a label (backend/files_host.py label_of)
    self.assertIn('"~\\.files\\.example\\.net$" 1;', rendered)
    self.assertIn('"~^(?<qaboard_files_host_label>[a-z2-7]{16})\\.files\\.example\\.net$" $qaboard_files_host_label;', rendered)
    self.assertIn('map $host $qaboard_files_url { default "https://Files.Example.NET"; }', rendered)
    self.assertIn('map $host $qaboard_app_url { default "https://qaboard.example.com"; }', rendered)
    # an apex domain as the base
    apex = self.render(QABOARD_FILES_URL="https://qaboard-files.example", QABOARD_URL="https://qaboard.example.com")
    self.assertIn('"~^(?<qaboard_files_host_label>[a-z2-7]{16})\\.qaboard-files\\.example$" $qaboard_files_host_label;', apex)
    # what would make nginx serve another host, or redirect nowhere: the proxy doesn't start
    for env in ({"QABOARD_FILES_URL": "https://files.example.net/files", "QABOARD_URL": "https://qaboard.example.com"},
                {"QABOARD_FILES_URL": "files.example.net", "QABOARD_URL": "https://qaboard.example.com"},
                {"QABOARD_FILES_URL": "https://files.example.net"},
                {"QABOARD_FILES_URL": "https://files.example.net", "QABOARD_URL": 'https://qaboard.example.com/"; }'},
                {"QABOARD_FILES_URL": "https://qaboard.example.com", "QABOARD_URL": "https://qaboard.example.com"},
                {"QABOARD_FILES_URL": "https://example.com", "QABOARD_URL": "https://qaboard.example.com"}):
      result = self.render(**env)
      self.assertIsInstance(result, subprocess.CompletedProcess, env)
      self.assertIn("ERROR", result.stderr, env)

  def test_the_proxy_and_the_backend_get_the_variables(self):
    """Compose and the chart give the proxy and the backend the files host (the backend makes its links)"""
    configure = (SNIPPETS.parent / "configure.sh").read_text()
    self.assertIn("sh /etc/nginx.new/files-host.sh /etc/nginx.new", configure)
    compose = (self.root / "docker-compose.yml").read_text()
    proxy = compose[compose.index("\n  proxy:\n"):compose.index("\n  cantaloupe:\n")]
    for name in ("QABOARD_FILES_URL", "QABOARD_URL"):
      self.assertIn(f"- {name}=${{{name}:-}}", proxy, name)
    chart = (self.root / "charts" / "qaboard" / "templates" / "proxy.yaml").read_text()
    self.assertIn("name: QABOARD_FILES_URL", chart)
    self.assertIn("name: QABOARD_URL", chart)
    # the server snippet brings the files hosts' locations, and its checks say which host asks
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    self.assertIn("include snippets/qaboard-files-host.conf;", server)
    for location in ("location = /__qaboard/files-auth {", "location @qaboard_object {"):
      block = server[server.index(location):]
      self.assertIn("include snippets/qaboard-files-host-params.conf;", block[:block.index("\n}")], location)


class TestNginxLimits(unittest.TestCase):
  """The limits per client on files (services/nginx/limits.sh, run by configure.sh): off unless set"""
  root = SNIPPETS.parent.parent.parent
  generated = ("conf.d/qaboard-client.conf", "conf.d/qaboard-limits.conf", "snippets/qaboard-files-limits.conf",
               "snippets/qaboard-images-limits.conf", "snippets/qaboard-object-limits.conf")
  variables = ('QABOARD_FILES_REQUESTS_PER_SECOND', 'QABOARD_FILES_REQUESTS_BURST', 'QABOARD_FILES_CONNECTIONS',
               'QABOARD_FILES_BYTES_PER_SECOND', 'QABOARD_FILES_THROTTLE_AFTER')

  def render(self, **env):
    """What limits.sh writes with these variables: {file: its text}, or the CompletedProcess when it fails"""
    with tempfile.TemporaryDirectory() as folder:
      for sub in ("conf.d", "snippets"):
        os.makedirs(os.path.join(folder, sub))
      result = subprocess.run(["sh", str(SNIPPETS.parent / "limits.sh"), folder], capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env})
      if result.returncode != 0:
        return result
      return {name: (Path(folder) / name).read_text() for name in self.generated}

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_unset_the_configuration_is_todays(self):
    """Without variables: no limit, and the files limits.sh writes say the same as the repository's"""
    rendered = self.render()
    self.assertEqual(directives(rendered["conf.d/qaboard-client.conf"]),
                     ["map $http_x_forwarded_for $qaboard_client {", "default $remote_addr;", "}"])
    for name in ("conf.d/qaboard-limits.conf", "snippets/qaboard-files-limits.conf", "snippets/qaboard-images-limits.conf"):
      self.assertEqual(directives(rendered[name]), [], name)
    # the files of buckets come as they always did
    self.assertEqual(directives(rendered["snippets/qaboard-object-limits.conf"]), ["proxy_buffering off;"])
    for name, text in rendered.items():
      self.assertEqual(directives((SNIPPETS.parent / name).read_text()), directives(text), name)
    # 0 and empty values are unset
    self.assertEqual(self.render(**{name: "0" for name in self.variables}, QABOARD_TRUSTED_PROXY_HOPS=""), rendered)

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_the_limits_when_set(self):
    rendered = self.render(QABOARD_FILES_REQUESTS_PER_SECOND="20", QABOARD_FILES_CONNECTIONS="8",
                           QABOARD_FILES_BYTES_PER_SECOND="2m", QABOARD_FILES_THROTTLE_AFTER="20m")
    http = rendered["conf.d/qaboard-limits.conf"]
    self.assertIn("limit_req_zone $qaboard_client zone=qaboard_files:10m rate=20r/s;", directives(http))
    self.assertIn("limit_conn_zone $qaboard_client zone=qaboard_files_connections:10m;", directives(http))
    # each refusal is logged, with the client, without the query (tokens can be there)
    self.assertIn("access_log /dev/stderr qaboard_limits if=$qaboard_limit_refused;", directives(http))
    log_format = http[http.index("log_format"):http.index("access_log")]
    self.assertIn("$qaboard_client", log_format)
    self.assertIn("$qaboard_log_path", log_format)
    self.assertNotIn("$request_uri", log_format)
    files = directives(rendered["snippets/qaboard-files-limits.conf"])
    # bursts of 10 seconds' worth by default, refused with 429 (snippets/qaboard-errors.conf)
    self.assertEqual(files, ["limit_req zone=qaboard_files burst=200 nodelay;", "limit_req_status 429;", "limit_req_log_level warn;",
                             "limit_conn qaboard_files_connections 8;", "limit_conn_status 429;", "limit_conn_log_level warn;",
                             "limit_rate 2m;", "limit_rate_after 20m;"])
    # images: no limit on downloads at once, viewers ask for many tiles together
    self.assertEqual(directives(rendered["snippets/qaboard-images-limits.conf"]), [line for line in files if "limit_conn" not in line])
    # nginx only throttles what it buffers: the files of buckets in memory, never on its disk
    self.assertEqual(directives(rendered["snippets/qaboard-object-limits.conf"]),
                     ["proxy_buffering on;", "proxy_max_temp_file_size 0;", "limit_rate 2m;", "limit_rate_after 20m;"])
    # one alone
    only = self.render(QABOARD_FILES_CONNECTIONS="3")
    self.assertEqual(directives(only["snippets/qaboard-files-limits.conf"]),
                     ["limit_conn qaboard_files_connections 3;", "limit_conn_status 429;", "limit_conn_log_level warn;"])
    self.assertEqual(directives(only["snippets/qaboard-images-limits.conf"]), [])
    self.assertEqual(directives(only["snippets/qaboard-object-limits.conf"]), ["proxy_buffering off;"])
    burst = self.render(QABOARD_FILES_REQUESTS_PER_SECOND="5", QABOARD_FILES_REQUESTS_BURST="7")
    self.assertIn("limit_req zone=qaboard_files burst=7 nodelay;", directives(burst["snippets/qaboard-files-limits.conf"]))

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_invalid_values_stop_the_proxy(self):
    """Rather than run without the limit: the message names the variable"""
    for name, value in (("QABOARD_FILES_REQUESTS_PER_SECOND", "20r/s"), ("QABOARD_FILES_CONNECTIONS", "-1"),
                        ("QABOARD_FILES_BYTES_PER_SECOND", "2 MB/s"), ("QABOARD_TRUSTED_PROXY_HOPS", "one")):
      result = self.render(**{name: value})
      self.assertIsInstance(result, subprocess.CompletedProcess, name)
      self.assertEqual(result.returncode, 1, name)
      self.assertIn(name, result.stderr)
    # what only means something with another
    for env in ({"QABOARD_FILES_REQUESTS_BURST": "10"}, {"QABOARD_FILES_THROTTLE_AFTER": "10m"}):
      self.assertIsInstance(self.render(**env), subprocess.CompletedProcess, env)

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_the_client_behind_trusted_proxies_is_the_backends(self):
    """QABOARD_TRUSTED_PROXY_HOPS: the address the proxies saw, like backend/audit.py client_ip"""
    def client(hops, forwarded, remote="10.0.0.2"):
      text = self.render(QABOARD_TRUSTED_PROXY_HOPS=str(hops))["conf.d/qaboard-client.conf"]
      for regex, group in re.findall(r'^\s*"~([^"]*)"\s+\$(\w+);', text, re.M):
        match = re.search(regex.replace("(?<", "(?P<"), forwarded)
        if match:
          return match.group(group)
      return remote

    def backend(hops, forwarded, remote="10.0.0.2"):
      entries = [ip.strip() for ip in forwarded.split(',') if ip.strip()]
      return entries[-min(hops, len(entries))] if entries and hops > 0 else remote

    for hops in (1, 2, 3):
      for forwarded in ("", "203.0.113.7", "6.6.6.6, 203.0.113.7", "6.6.6.6,203.0.113.7, 10.0.0.9", "2001:db8::1, 10.0.0.9"):
        self.assertEqual(client(hops, forwarded), backend(hops, forwarded), (hops, forwarded))
    self.assertEqual(client(1, "6.6.6.6, 203.0.113.7"), "203.0.113.7")
    # without it, the address nginx sees, whatever clients send
    self.assertNotIn('"~', self.render()["conf.d/qaboard-client.conf"])

  def test_configure_runs_it_and_locations_apply_it(self):
    configure = (SNIPPETS.parent / "configure.sh").read_text()
    # after the site's conf.d is copied, before the reload's check
    self.assertLess(configure.index("/tmp/deployment/nginx/conf.d/"), configure.index("sh /etc/nginx.new/limits.sh /etc/nginx.new"))
    files = (SNIPPETS / "qaboard-files.conf").read_text()
    self.assertIn("include snippets/qaboard-files-limits.conf;", files)
    self.assertIn("error_page 429 /__qaboard/errors/rate-limited.$qaboard_error_type;", files)
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    proxy = server[server.index("location = /__qaboard/object {"):server.index("location @qaboard_object_unavailable {")]
    self.assertIn("include snippets/qaboard-object-limits.conf;", proxy)
    self.assertNotIn("proxy_buffering", re.sub(r'#[^\n]*', '', proxy))
    for conf in (SNIPPETS.parent / "conf.d" / "qaboard.conf", self.root / "charts" / "qaboard" / "files" / "qaboard.conf"):
      text = conf.read_text()
      block = text[text.index("location /iiif/ {"):text.index("\n  }", text.index("location /iiif/ {"))]
      self.assertIn("include snippets/qaboard-images-limits.conf;", block, conf)
      # the sign-in's limit counts the same clients
      self.assertIn("limit_req_zone $qaboard_client zone=qaboard_sign_in:10m rate=30r/m;", text, conf)
    chart = (self.root / "charts" / "qaboard" / "files" / "qaboard.conf").read_text()
    iiif = chart[chart.index("location /iiif/ {"):]
    # not only with proxy.restrictFiles
    self.assertLess(iiif.index("{{- end }}"), iiif.index("include snippets/qaboard-images-limits.conf;"))

  def test_the_proxy_and_the_backend_get_the_variables(self):
    """The backend shows them (backend/proxy_limits.py, Admin → Security): compose, the chart and deploy.py pass both"""
    proxy_limits = (self.root / "backend" / "backend" / "proxy_limits.py").read_text()
    limits = (SNIPPETS.parent / "limits.sh").read_text()
    compose = (self.root / "docker-compose.yml").read_text()
    backend = compose[compose.index("\n  backend:\n"):compose.index("\n  frontend:\n")]
    proxy = compose[compose.index("\n  proxy:\n"):compose.index("\n  cantaloupe:\n")]
    chart = (self.root / "charts" / "qaboard" / "templates" / "proxy.yaml").read_text()
    deploy = (self.root / "deployments" / "deploy.py").read_text()
    for name in self.variables:
      self.assertIn(f"'{name}'", proxy_limits, name)
      self.assertIn(f'"${name}"', limits, name)
      self.assertIn(f"- {name}=${{{name}:-}}", backend, name)
      self.assertIn(f"- {name}=${{{name}:-}}", proxy, name)
      self.assertIn(f'"{name}"', chart, name)
      self.assertIn(f'"{name}"', deploy, name)
    self.assertIn("- QABOARD_TRUSTED_PROXY_HOPS=${QABOARD_TRUSTED_PROXY_HOPS:-}", proxy)
    self.assertIn('"QABOARD_TRUSTED_PROXY_HOPS"', chart)

  def test_the_refusals_answers(self):
    """The error pages' contract: 429, rate_limited, retry_after as Retry-After says"""
    from qaboard.conventions import Reason
    text = (SNIPPETS.parent / "errors" / "rate-limited.json").read_text()
    connections = re.search(r'<!--# if expr="\$limit_conn_status = REJECTED" -->(.*?)<!--# else -->', text, re.S).group(1)
    requests = re.search(r'<!--# else -->(.*?)<!--# endif -->', text, re.S).group(1)
    retry = re.search(r'"~\^/__qaboard/errors/rate-limited\\\." (\d+);', (SNIPPETS.parent / "conf.d" / "qaboard-errors.conf").read_text())
    for answer, limit in ((json.loads(connections), "connections"), (json.loads(requests), "requests")):
      self.assertEqual((answer["reason"], answer["limit"]), (Reason.RATE_LIMITED, limit))
      self.assertEqual(answer["retry_after"], int(retry.group(1)))
      self.assertTrue(answer["error"])
    errors = (SNIPPETS / "qaboard-errors.conf").read_text()
    self.assertIn("error_page 429 /__qaboard/errors/rate-limited.$qaboard_error_type;", errors)
    self.assertIn("add_header Retry-After $qaboard_error_retry_after always;", errors)
    self.assertTrue((SNIPPETS.parent / "errors" / "rate-limited.html").is_file())


class TestNginxBucketsTLS(unittest.TestCase):
  """nginx verifies projects' buckets (services/nginx/bucket-cas.sh, run by configure.sh); with nginx: test_nginx_bucket_tls.py"""
  root = SNIPPETS.parent.parent.parent
  CERT = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"

  def render(self, system: str = None, extra: str = None):
    """(exit code, stderr, the snippet's directives, the bundle) of bucket-cas.sh with this system bundle and QABOARD_BUCKET_CA_FILE"""
    with tempfile.TemporaryDirectory() as folder:
      os.makedirs(os.path.join(folder, "snippets"))
      env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
      if extra is not None:
        env["QABOARD_BUCKET_CA_FILE"] = os.path.join(folder, "extra.pem")
        Path(env["QABOARD_BUCKET_CA_FILE"]).write_text(extra)
      Path(folder, "system.pem").write_text(system or "")
      result = subprocess.run(["sh", str(SNIPPETS.parent / "bucket-cas.sh"), folder, os.path.join(folder, "system.pem")],
                              capture_output=True, text=True, env=env)
      snippet, bundle = Path(folder, "snippets", "qaboard-bucket-tls.conf"), Path(folder, "qaboard-bucket-cas.pem")
      return (result.returncode, result.stderr, directives(snippet.read_text()) if snippet.exists() else None,
              bundle.read_text() if bundle.exists() else None)

  def test_the_bucket_location_verifies_its_certificate(self):
    server = (SNIPPETS / "qaboard-files-server.conf").read_text()
    proxy = server[server.index("location = /__qaboard/object {"):server.index("location @qaboard_object_missing {")]
    # for the host the URL was signed for (an address the backend checked can be in the URL)
    self.assertIn("proxy_ssl_server_name on;", proxy)
    self.assertIn("proxy_ssl_name $qaboard_object_host;", proxy)
    self.assertIn("include snippets/qaboard-bucket-tls.conf;", proxy)
    # its failures are our 502 (@qaboard_object_unavailable), as when the snippet refuses
    self.assertRegex(proxy, r'error_page 500 501 502 503 504 = @qaboard_object_unavailable;')
    # the repository's snippet, for servers that don't run configure.sh: no bucket is read rather than read unverified
    self.assertEqual(directives((SNIPPETS / "qaboard-bucket-tls.conf").read_text()), ["return 502;"])

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_the_system_cas_and_qaboard_bucket_ca_file(self):
    verify = ["proxy_ssl_verify on;", "proxy_ssl_verify_depth 4;", "proxy_ssl_trusted_certificate qaboard-bucket-cas.pem;"]
    code, _, snippet, bundle = self.render(system=self.CERT + "\n")
    self.assertEqual((code, snippet, bundle), (0, verify, self.CERT + "\n"))
    # more CAs, after the system's: on their own line, even after a bundle without a final newline
    private = self.CERT.replace("MIIB", "PRIV")
    code, _, snippet, bundle = self.render(system=self.CERT, extra=private + "\n")
    self.assertEqual((code, snippet), (0, verify))
    self.assertEqual(bundle, f"{self.CERT}\n{private}\n")
    # the private CA alone, without the system's
    self.assertEqual(self.render(extra=private)[:3:2], (0, verify))
    # no CA at all: no bucket is read, with a warning
    code, stderr, snippet, _ = self.render()
    self.assertEqual((code, snippet), (0, ["return 502;"]))
    self.assertIn("WARNING", stderr)

  @unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
  def test_a_qaboard_bucket_ca_file_that_isnt_one_stops_the_proxy(self):
    for extra in ("", "not a certificate"):
      code, stderr, _, _ = self.render(system=self.CERT, extra=extra)
      self.assertEqual(code, 1, extra)
      self.assertIn("QABOARD_BUCKET_CA_FILE", stderr)
    with tempfile.TemporaryDirectory() as folder:
      os.makedirs(os.path.join(folder, "snippets"))
      result = subprocess.run(["sh", str(SNIPPETS.parent / "bucket-cas.sh"), folder], capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "QABOARD_BUCKET_CA_FILE": "/nonexistent/ca.pem"})
      self.assertEqual(result.returncode, 1)

  def test_the_proxy_and_the_backend_trust_the_same_cas(self):
    """configure.sh runs it; the image has the system's CAs (and CA_CERT_URL's, like the backend's); compose and the
    chart pass QABOARD_BUCKET_CA_FILE to the proxy, the backend reads it too (backend/buckets.py ca_bundle)"""
    configure = (SNIPPETS.parent / "configure.sh").read_text()
    self.assertLess(configure.index("/tmp/deployment/nginx/conf.d/"), configure.index("sh /etc/nginx.new/bucket-cas.sh /etc/nginx.new"))
    dockerfile = (SNIPPETS.parent / "Dockerfile").read_text()
    self.assertIn("ca-certificates", dockerfile)
    self.assertIn('ARG CA_CERT_URL=""', dockerfile)
    self.assertIn("update-ca-certificates", dockerfile)
    # the backend's image verifies with the same system bundle
    system = re.search(r'system="\$\{2:-([^}]+)\}"', (SNIPPETS.parent / "bucket-cas.sh").read_text()).group(1)
    self.assertIn(f"REQUESTS_CA_BUNDLE={system}", (self.root / "backend" / "Dockerfile").read_text())
    compose = (self.root / "docker-compose.yml").read_text()
    proxy = compose[compose.index("\n  proxy:\n"):compose.index("\n  cantaloupe:\n")]
    self.assertIn("- QABOARD_BUCKET_CA_FILE=${QABOARD_BUCKET_CA_FILE:-}", proxy)
    self.assertIn('"QABOARD_BUCKET_CA_FILE"', (self.root / "charts" / "qaboard" / "templates" / "proxy.yaml").read_text())
    self.assertIn("environ.get('QABOARD_BUCKET_CA_FILE')", (self.root / "backend" / "backend" / "buckets.py").read_text())

  def test_clients_use_tls_1_2_or_later(self):
    text = (SNIPPETS.parent / "nginx.conf.template").read_text()
    self.assertEqual(re.findall(r'^\s*ssl_protocols\s+([^;]+);', text, re.M), ["TLSv1.2 TLSv1.3"])
    ciphers = re.search(r'^\s*ssl_ciphers\s+([^;]+);', text, re.M).group(1)
    # forward secrecy, no CBC nor 3DES
    self.assertTrue(all(cipher.startswith("EECDH+") for cipher in ciphers.split(":")), ciphers)
    self.assertNotIn("3DES", ciphers)

  def test_no_https_upstream_goes_unverified(self):
    """Every proxy_pass of the repository's configurations, the chart's and the sites': plain HTTP to services next to
    nginx, or the buckets' location, which verifies them"""
    confs = [*(SNIPPETS.parent).rglob("*.conf"), *(self.root / "charts" / "qaboard" / "files").glob("*.conf"),
             *(self.root / "deployments").rglob("*.conf")]
    for conf in confs:
      text = re.sub(r'#[^\n]*', '', conf.read_text())
      self.assertNotRegex(text, r'proxy_ssl_verify\s+off', conf)
      for upstream in re.findall(r'proxy_pass\s+([^;\s]+);', text):
        if upstream == "$qaboard_object_url":
          self.assertEqual(conf, SNIPPETS / "qaboard-files-server.conf")
          continue
        self.assertTrue(upstream.startswith("http://"), f"{conf}: proxy_pass {upstream}: verify its certificate")

if __name__ == '__main__':
  unittest.main()
