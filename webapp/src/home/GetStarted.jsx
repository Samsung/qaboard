// The home page's "Get started", for users without batches yet: the commands that send results to this server, as
// them, into a project they may create (their own namespace, when the server says they can), and projects to look at.
import { useQuery } from "@tanstack/react-query";
import { Classes, Icon } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { useSiteConfig, useUser } from "../hooks/server";
import { newProjectCheckQuery } from "../projects/api";
import { install_command } from "../plugins/ScriptPlugin";
import { Snippet } from "../settings/CreateTokenDialog";
import { useFeaturedProjects } from "../explore/Welcome";
import { Section } from "./parts";


// What the commands name when users have no project yet
export const first_project_name = 'my-project';

// The project the commands send to: in the user's own namespace when the server lets them create it there.
// `check`: /api/v1/projects/check's answer for <user name>/my-project, or undefined while it loads or on older servers.
export const firstProject = (user, check) => {
  if (!check?.allowed || check.exists) return null;
  const namespace = check.personal_namespace ?? user.user_name;
  return namespace ? `${namespace}/${first_project_name}` : null;
};

// Shell words with spaces or quotes are quoted
const shell_word = word => /^[\w@%+=:,./-]+$/.test(word) ? word : `'${word.replace(/'/g, `'\\''`)}'`;

export const getStartedCommands = ({ origin, requirements, project }) => ({
  install: install_command(requirements),
  login: `qa auth login --server ${origin}`,
  upload: `pytest --junitxml=junit.xml   # or any test report, benchmark, file\nqa upload ${project ? `--project ${shell_word(project)} ` : ''}junit.xml`,
});

const Step = ({ icon, number, title, first, children }) => <li style={{ display: 'flex', gap: 12, padding: '10px 0', borderTop: first ? undefined : '1px solid var(--qa-border)' }}>
  <span style={{ flex: 'none', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 32, height: 32, borderRadius: '50%', background: 'var(--qa-hover)', color: 'var(--qa-link)' }}>
    <Icon icon={icon}/>
  </span>
  <div style={{ minWidth: 0, flex: 1 }}>
    <strong>{number}. {title}</strong>
    <div style={{ marginTop: 2 }}>{children}</div>
  </div>
</li>;

const Muted = ({ children }) => <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 6px', fontSize: 13 }}>{children}</p>;

export const GetStarted = () => {
  const user = useUser();
  const { docs_root, cli_requirements, uploads, app_name } = useSiteConfig();
  const featured = useFeaturedProjects();
  const { data: check, isError } = useQuery({ ...newProjectCheckQuery(user.user_name ? `${user.user_name}/${first_project_name}` : ''), retry: false });
  const project = isError ? null : firstProject(user, check);
  const origin = window.location.origin;
  const commands = getStartedCommands({ origin, requirements: cli_requirements?.length ? cli_requirements : ['qaboard'], project });
  // servers that don't take files over HTTP: runs write to a storage shared with the server
  const uploads_off = uploads?.enabled === false;
  const refused = check && !check.allowed && !check.exists ? check : null;
  const name = app_name || 'QA-Board';

  return <Section id="get-started" title="Get started" icon="flag">
    <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0 8px' }}>
      Send your first results to {name}, from your computer or your CI. Then this page shows what runs, what failed and what ended.
    </p>
    <ol style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      <Step icon="download" number={1} title="Install qa" first>
        <Snippet what="the command" title="The command line tool and the Python SDK, with Python 3.11+" code={commands.install}/>
      </Step>
      <Step icon="key" number={2} title="Sign in from your terminal">
        <Snippet what="the command" title={<>It shows a code: approve it in this browser. Then <code>qa</code> works as {user.user_name ? <strong>{user.user_name}</strong> : 'you'}.</>} code={commands.login}/>
        <Muted>In CI, use an <Link to="/settings/tokens">access token</Link> instead. <a href={`${docs_root}docs/installation#signing-in`}>How to sign in</a></Muted>
      </Step>
      <Step icon="cloud-upload" number={3} title="Send your first results">
        {uploads_off
          ? <Muted>Run your code with <code>qa run</code> or <code>qa batch</code> in a project: <a href={`${docs_root}docs/running-your-code`}>Run your code</a>.</Muted>
          : <>
            <Snippet what="the commands" title={project
              ? <>From your repository: the first upload creates the project <strong>{project}</strong>, in your namespace.</>
              : "From your repository: it reads the project and the commit from git or the CI."} code={commands.upload}/>
            {refused?.error && <Muted>{refused.error} {refused.hint}</Muted>}
            <Muted>
              Or log from Python with <code>qaboard.start_run()</code>. <a href={`${docs_root}docs/upload-results`}>Upload results</a>
              {' · '}<a href={`${docs_root}docs/log-from-code`}>Log from code</a>
              {' · '}<a href={`${docs_root}docs/running-your-code`}>Run your code</a>
            </Muted>
          </>}
      </Step>
      <Step icon="projects" number={4} title={featured.length > 0 ? "Look at an example" : "Explore the projects"}>
        {featured.length > 0
          ? <Muted>
            See how results look: {featured.slice(0, 3).map((id, i) => <span key={id}>{i > 0 && ', '}<Link to={`/${path_segment(id)}`}>{id}</Link></span>)}.
            {' '}<Link to="/projects">All projects</Link>
          </Muted>
          : <Muted>See what your teammates run, and pin your projects with their star. <Link to="/projects">Explore all projects</Link></Muted>}
      </Step>
    </ol>
  </Section>;
};
