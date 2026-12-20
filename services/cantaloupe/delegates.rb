##
# QA-Board's delegate script for Cantaloupe 5 (cantaloupe.properties: delegate_script.*, source.delegate,
# HttpSource.lookup_strategy). Identifiers are files' absolute paths with their slashes encoded
# (webapp/src/viewers/images/utils.js iiif_url): /iiif/2/mnt%2Fqaboard%2Frun%2Fout.tiff is /mnt/qaboard/run/out.tiff.
#
# - The file is in the storage (/repository, FilesystemSource.BasicLookupStrategy.path_prefix): FilesystemSource
#   reads it, as without this script.
# - Else, with a secret shared with the backend ($QABOARD_IMAGE_SERVER_SECRET), the file may be in the bucket its
#   project connected: HttpSource asks the backend ($QABOARD_IMAGE_SERVER_BACKEND_URL, its plain HTTP port), which
#   answers with a redirect to a URL signed for that file (backend/backend/image_server.py), or 404. HttpSource
#   follows it: a HEAD, then ranged GETs. The request is signed (HMAC-SHA256 of the path and an expiry), the secret
#   isn't sent: Cantaloupe logs what these methods return.
# - Without the secret, or when choosing fails: FilesystemSource, i.e. images as before this script.
#
# Who may see an image was checked before the request reaches Cantaloupe (nginx: snippets/qaboard-iiif-auth.conf):
# nothing here authorizes. Plain Ruby (Cantaloupe runs it with JRuby 9.2, Ruby 2.5): a script that doesn't load
# breaks every image, so tests/test_cantaloupe_config.py runs it with ruby.
#
require 'erb'
require 'openssl'

class CustomDelegate

  # Set by Cantaloupe before it calls the methods below
  attr_accessor :context

  # Where the storage is mounted, unless cantaloupe.properties says otherwise
  REPOSITORY = '/repository/'.freeze
  # Shorter secrets are ignored by the backend too (image_server.MIN_SECRET_LENGTH)
  MIN_SECRET_LENGTH = 16
  # Seconds the backend accepts a signature for: one image request reads its chunks within it
  LIFETIME = 900

  def source(options = {})
    path = file_path
    return 'FilesystemSource' if path.nil? || secret.nil?
    File.exist?(repository + path.sub(%r{\A/+}, '')) ? 'FilesystemSource' : 'HttpSource'
  rescue StandardError
    'FilesystemSource'
  end

  def httpsource_resource_info(options = {})
    path = file_path
    key = secret
    return nil if path.nil? || key.nil?
    expires = Time.now.to_i + LIFETIME
    query = {'path' => path, 'expires' => expires.to_s, 'signature' => signature(key, path, expires)}
      .map { |name, value| "#{name}=#{ERB::Util.url_encode(value)}" }.join('&')
    {'uri' => "#{backend_url}/api/v1/files/image-server?#{query}"}
  end

  # The defaults of Cantaloupe's sample script, for the methods it calls when a script is enabled
  def pre_authorize(options = {})
    true
  end

  def authorize(options = {})
    true
  end

  def extra_iiif2_information_response_keys(options = {})
    {}
  end

  def extra_iiif3_information_response_keys(options = {})
    {}
  end

  def deserialize_meta_identifier(meta_identifier)
  end

  def serialize_meta_identifier(components)
  end

  def filesystemsource_pathname(options = {})
  end

  def azurestoragesource_blob_key(options = {})
  end

  def jdbcsource_database_identifier(options = {})
  end

  def jdbcsource_last_modified(options = {})
  end

  def jdbcsource_media_type(options = {})
  end

  def jdbcsource_lookup_sql(options = {})
  end

  def s3source_object_info(options = {})
  end

  def overlay(options = {})
  end

  def redactions(options = {})
    []
  end

  def metadata(options = {})
  end

  private

  # The image's absolute path, or nil for identifiers the backend refuses too (files.py image_server_path)
  def file_path
    identifier = context && context['identifier']
    return nil if identifier.nil? || identifier.empty?
    return nil if identifier.include?("\0") || identifier.include?('\\')
    path = '/' + identifier.sub(%r{\A/+}, '')
    return nil if path.split('/').include?('..')
    path
  end

  # FilesystemSource.BasicLookupStrategy.path_prefix: where FilesystemSource reads, so where we look
  def repository
    prefix = Java::EduIllinoisLibraryCantaloupeConfig::Configuration.getInstance
      .getString('FilesystemSource.BasicLookupStrategy.path_prefix', REPOSITORY).to_s
    prefix.empty? ? REPOSITORY : (prefix.end_with?('/') ? prefix : prefix + '/')
  rescue Exception # Java's exceptions too; and outside Cantaloupe (tests), there is no Java
    REPOSITORY
  end

  def secret
    value = (ENV['QABOARD_IMAGE_SERVER_SECRET'] || '').strip
    value.length >= MIN_SECRET_LENGTH ? value : nil
  end

  # image_server.signature in the backend
  def signature(key, path, expires)
    OpenSSL::HMAC.hexdigest('SHA256', key, "qaboard-image-server\n#{expires}\n#{path}")
  end

  def backend_url
    value = (ENV['QABOARD_IMAGE_SERVER_BACKEND_URL'] || '').strip
    (value.empty? ? 'http://backend:3001' : value).sub(%r{/+\z}, '')
  end

end
