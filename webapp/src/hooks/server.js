// The server's configuration (/api/v1/config) and who is signed in
import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { siteConfigQuery, default_site_config, userQuery, logged_out_user, inputBucketsQuery } from "../api/queries";
import { sharesPaths, exportDestinations, readsFolders, is_bucket_url } from "../utils/paths";

// With defaults for what the server doesn't say, or while it doesn't answer
export const useSiteConfig = () => {
  const { data } = useQuery(siteConfigQuery);
  return useMemo(() => ({ ...default_site_config, ...data }), [data]);
};
// Until then, useSiteConfig() gives defaults. Kept between visits (api/queryClient.js): only the first one waits
export const useHasSiteConfig = () => useQuery(siteConfigQuery).data !== undefined;

// Whether people open the server's folders from their machines (/api/v1/config's storage.shared_paths): without it,
// offer links, never server paths to copy or folders to export to. Read through the config, so components render again
// when it arrives
export const useSharedPaths = () => sharesPaths(useSiteConfig());

// Whether the server reads folders runs read their inputs from (utils/paths.js readsFolders)
export const useServerReadsFolders = () => readsFolders(useSiteConfig());

// The URLs of the buckets a project's inputs are in (s3://bucket/folder/): [] when it has none, undefined while we
// don't know (loading, or the server didn't answer): callers don't say "not connected" then
// `database`: asked only for inputs in a bucket (a run's test_input_database), [] for the others
const no_buckets = [];
export const useInputBuckets = (project, database) => {
  const asks = is_bucket_url(database);
  const { data } = useQuery({ ...inputBucketsQuery(project), enabled: !!project && asks });
  return asks ? data : no_buckets;
};

// Where people can export runs' files: ["folder"] where they open the server's folders, else ["zip"], or what its admins
// chose among folder, zip, bucket, agent (/api/v1/config's exports.destinations)
export const useExportDestinations = () => exportDestinations(useSiteConfig());

// What users see this server called: QA-Board, or e.g. a managed service's name (web.app_name)
export const useAppName = () => useSiteConfig().app_name || 'QA-Board';

export const useUser = () => useQuery(userQuery).data ?? logged_out_user;
