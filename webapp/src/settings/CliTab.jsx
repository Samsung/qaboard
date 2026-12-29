// Settings → CLI sign-ins: the computers where `qa auth login` saved a token
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { QueryError, Loading, NonIdealState } from "../components/states";
import { tokensQuery, revokeToken } from "./api";
import { TokensTable } from "./tokens";
import { CodeBlock } from "../components/CodeBlock";
import { ref } from '../publicIds';
import { Link } from "../routing/router";
import { useSiteConfig } from "../hooks/server";
import { install_command } from "../plugins/ScriptPlugin";


const LoginInstructions = () => {
  const { cli_requirements } = useSiteConfig();
  // the server's address: `qa` remembers it, and sends results there
  const command = `qa auth login --server ${window.location.origin}`;
  return <div style={{ marginBottom: 20, maxWidth: 680 }}>
    <p>
      To use <code>qa</code> as you on a computer, run this there. It shows a code to approve here, in the web app,
      then saves a token for this server, where <code>qa</code> then sends your results. It works over SSH too.
    </p>
    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <CodeBlock language="shell" code={command} style={{ margin: 0, flex: 1, overflowWrap: 'anywhere', whiteSpace: 'pre-wrap' }}/>
      <Button icon="duplicate" variant="minimal" aria-label="Copy the command" onClick={() => copyWithToast(command, { what: 'the command' })}/>
    </div>
    <p className={Classes.TEXT_MUTED} style={{ marginTop: 8 }}>
      No <code>qa</code> yet? <code>{install_command(cli_requirements?.length ? cli_requirements : ['qaboard'])}</code>.
      {' '}CLI sign-ins can read, save and act on runs. They expire after months without use. Revoke the ones you don't use anymore.
      {' '}For CI jobs, create an <Link to="/settings/tokens">access token</Link> instead.
    </p>
  </div>;
};


export const CliTab = () => {
  const queryClient = useQueryClient();
  const { data: tokens, isPending, error, refetch } = useQuery(tokensQuery);
  const cli_tokens = (tokens ?? []).filter(token => token.kind === 'cli' && (token.status ?? 'active') === 'active');
  return <section aria-label="CLI sign-ins">
    <LoginInstructions/>
    {isPending && <Loading label="Loading your CLI sign-ins"/>}
    {error && <QueryError error={error} refetch={refetch} what="your CLI sign-ins"/>}
    {!isPending && !error && (cli_tokens.length === 0
      ? <NonIdealState icon="console" title="No CLI sign-ins yet" description={<>Computers where you run <code>qa auth login</code> show up here.</>}/>
      : <TokensTable kind="cli" tokens={cli_tokens} onRevoke={token => revokeToken(queryClient, ref(token))}/>)}
  </section>;
};

export default CliTab;
