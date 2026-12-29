// What the sidebar shows on a project's pages: its lists of commits, and a commit's results
import { useContext } from "react";
import { Classes, Icon } from "@blueprintjs/core";

import { reference_branch_of } from "../defaults";
import { Link } from "../routing/router";
import { path_segment, project_url } from "../routing/selection";
import { ProjectAvatar } from "../components/avatars";
import { IntegrationsMenus } from "../integrations/integrations";
import { NavLink, NavList } from "./SiderNav";
import { LogsMenuItem } from "./LogsMenuItem";
import { has_runs_page, runs_path } from "../runs/state";
import { experiment_of } from "../runs/tree";
import { useProjectHome, useRunsHomeUrl } from "../runs/home";
import { useComparison } from "../comparison/useComparison";
import { useProjects } from "../hooks/projects";
import { path_segments } from "../explore/tree";
import { tuning_kind } from "../components/tuning/analysis";
import { VIEWS } from "../routing/views";
import { has_local_changes_data, local_changes_view, unpushed_commit } from "../components/LocalChanges/localChanges";
import { default_integrations } from "../git";
import { CodeMenu } from "./CodeMenu";
import { SiderData } from "./SiderData";
import { SiderMilestones } from "./SiderMilestones";
import { ActivityMenuItem, StorageMenuItem, AdminMenuItem, MetricsMenuItem } from "./pages";
import { SiderCollapsedContext, SiderProjectAvatar, SiderItem, NavRouterLink, SectionDivider, SiderHint, SectionHeader, ViewItem, ViewLink } from "./parts";

// The integrations of the branch pages: from qaboard.yaml, or the defaults for the project's git host
export const branch_integrations = ({ project_data, commit }) =>
  project_data.data?.qatools_config?.integrations ?? commit?.data?.qatools_config?.integrations ?? default_integrations(project_data);

// "group / repo / sub": links to the ancestors that are projects
const ProjectBreadcrumbs = ({ project }) => {
  const { data: projects } = useProjects();
  const ancestors = path_segments(project, projects).slice(0, -1);
  if (ancestors.length === 0) return null;
  return <div className="project-path">
    {ancestors.map(({ name, path, is_project }, i) => <span key={path}>
      {i > 0 && ' / '}
      {is_project ? <Link to={project_url(path)} title={path}>{name}</Link> : <span title={`${path}: not a project`}>{name}</span>}
    </span>)}
    {' /'}
  </div>;
}

export const ProjectSideAvatar = ({ project, project_data = {} }) => {
  const collapsed = useContext(SiderCollapsedContext);
  let project_name = project.split('/').slice(-1)[0];
  return (
    <SiderProjectAvatar>
      <ProjectBreadcrumbs project={project}/>
      <Link to={project_url(project)} title={`${project}: its page`}>
        <ProjectAvatar
          className="avatar"
          project={project}
          data={project_data.data}
          size={collapsed ? "32px" : undefined}
        />
        <span className="project-name">{project_name}</span>
      </Link>
    </SiderProjectAvatar>
  )
}

export const ProjectSideCommitList = ({ project, project_data = {}, commit = {}, ref_commit = {}, user, docs_root, ...integrationProps }) => {
  const { selected } = useComparison();
  let integrations = branch_integrations({ project_data, commit });
  let reference_branch = reference_branch_of(project_data, null) ?? undefined;

  const is_history = selected.route.is_history;
  // the project's Admin pages: Access, Quality
  const is_admin = selected.route.is_access || selected.route.is_project_admin || selected.route.is_inputs;
  const is_branch = !!selected.branch;
  const is_project_home = selected.route.is_commits && !is_branch;
  const tag = selected.branch ?? selected.committer ?? reference_branch;
  const branch = selected.branch ?? reference_branch;
  const commits_url = branch ? `/${path_segment(project)}/commits/${path_segment(branch)}` : `/${path_segment(project)}/commits`;
  const history_url = branch ? `/${path_segment(project)}/trends/${path_segment(branch)}` : `/${path_segment(project)}/trends`;
  // Runs across commits: for projects with runs started from code, first for those that open on them
  const is_runs = selected.route.is_runs;
  const runs_first = useProjectHome(project, project_data).home === 'runs';
  const runs_url = useRunsHomeUrl(project);
  const runs_item = (is_runs || has_runs_page(project_data)) && <SiderItem name="Runs" hint="Every run of the project across commits, by experiment: their curves on the same plots, the best ones, each run opened in place.">
    <NavRouterLink to={runs_url} active={is_runs} icon="lab-test" text="Runs"/>
  </SiderItem>;
  return <>
    <NavList>
      {runs_first && runs_item}
      {/* The branch's commits: highlighted on their page, a link elsewhere */}
      <SiderItem name={branch ? `Commits on ${branch}` : tag && !is_branch && !(is_project_home || is_history) ? `Commits by ${tag}` : 'All commits'}>
        {(is_project_home || is_history || is_admin || is_runs)
          ? <NavRouterLink to={commits_url} text={(is_branch || project_data.is_loaded) ? branch ?? 'All commits' : <span className={Classes.SKELETON}>branch</span>} title={branch ? `Commits on ${branch}` : 'Commits on all branches'} icon='git-branch'/>
          : <NavLink icon={is_branch ? "git-branch" : 'user'} active text={tag ?? 'All commits'} title={is_branch ? `Commits on ${tag}` : tag && `Commits by ${tag}`}/>
        }
      </SiderItem>
      <CodeMenu project={project} project_data={project_data} branch={branch}/>
      <SiderItem name="Trends" hint="Tests, benchmarks and metrics of the branch, commit after commit.">
        <NavRouterLink to={history_url} active={is_history} icon="timeline-line-chart" text="Trends"/>
      </SiderItem>
      {!runs_first && runs_item}
      <SiderData project={project}/>
    </NavList>
    <SectionDivider />
    <NavList>
      <IntegrationsMenus
        single_menu
        integrations={integrations}
        project={project}
        project_data={project_data}
        branch={branch}
        commit={commit}
        ref_commit={ref_commit}
        user={user}
        docs_root={docs_root}
        wrap={(row, open) => <SiderHint name="Integrations" hidden={open}>{row}</SiderHint>}
        {...integrationProps}
      />
      <SiderMilestones project={project} project_data={project_data} docs_root={docs_root}/>
      <ActivityMenuItem user={user} project={project} />
      <StorageMenuItem user={user} project={project} />
      <AdminMenuItem project={project} route={selected.route}/>
    </NavList>
  </>
}

export const results_integrations = ({ new_batch, commit, project_data }) =>
  new_batch?.data?.qatools_config?.integrations ?? commit?.data?.qatools_config?.integrations ?? project_data.data?.qatools_config?.integrations ?? [];

export const ProjectSideResults = ({ project, project_data = {}, commit, ref_commit, new_batch, ref_batch, selected_views, default_views, filter, ref_filter, ref_project, user, docs_root, ...integrationProps }) => {
  const has_optim = new_batch?.data?.optimization === true;
  // a batch that tried several parameters has something to analyze
  const has_tuning = has_optim || tuning_kind(new_batch) !== null;
  const active = view => selected_views.includes(view);
  // runs started from a computer recorded their local changes
  // the runs shown, like the batch's callout
  const batch_outputs = (new_batch?.filtered?.outputs ?? Object.keys(new_batch?.outputs ?? {})).map(id => new_batch.outputs[id]);
  const has_local_changes = has_local_changes_data(batch_outputs);
  const unpushed = has_local_changes ? unpushed_commit(batch_outputs) : null;
  // Back to the list of commits the commit page was opened from: its branch's, else the project's
  const branch = commit?.branch ?? reference_branch_of(project_data, null) ?? null;
  const back_text = branch ? `Commits on ${branch}` : 'All commits';
  // ...or the project's runs across commits: those of the experiment shown, for what people ran outside the CI
  const runs_url = useRunsHomeUrl(project);
  const is_experiment = !!new_batch?.label && experiment_of(new_batch.label) !== new_batch.label;
  return <>
    {/* On a commit, the project's pages (Trends, Data, Runs activity...) give way to the views of its results:
        the way back to its branch's commits comes first */}
    <NavList aria-label="Back to the commits">
      <SiderItem name={back_text} hint={branch ? `Back to the commits on ${branch}, and the project's pages (Trends, Data, Runs activity...)` : "Back to the project's commits, and its pages (Trends, Data, Runs activity...)"}>
        <NavRouterLink
          to={branch ? `/${path_segment(project)}/commits/${path_segment(branch)}` : `/${path_segment(project)}/commits`}
          icon="arrow-left"
          text={back_text}
        />
      </SiderItem>
      {has_runs_page(project_data) && <SiderItem name="Runs" hint={is_experiment ? "The runs of this experiment, on every commit." : "Every run of the project across commits, by experiment."}>
        <NavRouterLink to={is_experiment ? runs_path(project, experiment_of(new_batch.label)) : runs_url} icon="lab-test" text={is_experiment ? `Runs of ${experiment_of(new_batch.label)}` : 'Runs'}/>
      </SiderItem>}
    </NavList>

    {/* What the runs gave */}
    <SectionHeader id="qa-sider-results">Results</SectionHeader>
    <NavList aria-labelledby="qa-sider-results">
      <MetricsMenuItem batch={new_batch} default_views={default_views} active={active}/>
      <ViewItem view="visualizations" default_views={default_views} active={active}/>
      <ViewItem view="output-files" default_views={default_views} active={active}/>
      <SiderItem name={VIEWS.logs.label} hint={VIEWS.logs.hint}>
        <ViewLink as={LogsMenuItem} view='logs' default_views={default_views} batch={new_batch} active={active('logs')}/>
      </SiderItem>
    </NavList>

    {/* Source Section */}
    <SectionHeader id="qa-sider-source">Source</SectionHeader>
    <NavList aria-labelledby="qa-sider-source">
      {/* few people need them: in the Code menu, and here while they're shown */}
      {active('artifacts') && <ViewItem view="artifacts" default_views={default_views} active={active}/>}
      {has_local_changes && <ViewItem view={local_changes_view} default_views={default_views} active={active}/>}
      <CodeMenu project={project} project_data={project_data} commit={commit?.id ? commit : undefined} branch={commit?.branch} unpushed={unpushed}
        artifacts={in_menu => in_menu
          ? <li><ViewLink view="artifacts" default_views={default_views} icon={VIEWS.artifacts.icon} text="The commit's artifacts" title={VIEWS.artifacts.hint}/></li>
          : !active('artifacts') && <ViewItem view="artifacts" default_views={default_views} active={active}/>}
      />
      <IntegrationsMenus
        integrations={results_integrations({ new_batch, commit, project_data })}
        project={project}
        project_data={project_data}
        commit={commit}
        ref_commit={ref_commit}
        docs_root={docs_root}
        batch={new_batch}
        ref_batch={ref_batch?.label}
        filter={filter}
        ref_filter={ref_filter}
        ref_project={ref_project}
        user={user}
        wrap={(row, open) => <SiderHint name="Integrations" hidden={open}>{row}</SiderHint>}
        {...integrationProps}
      />
    </NavList>

    {/* Run Section: what to run, running it, and analyzing tunings */}
    <SectionHeader id="qa-sider-run">Run</SectionHeader>
    <NavList aria-labelledby="qa-sider-run">
      <ViewItem view="test-lists" default_views={default_views} active={active}/>
      <ViewItem view="tuning" default_views={default_views} active={active}/>
      <ViewItem
        view="tuning-analysis"
        default_views={default_views}
        active={active}
        hint={has_optim ? "This batch is an automated tuning: see what it found, and what to do next." : has_tuning ? "This batch tried several parameters: see which are best, which matter, and what to try next." : undefined}
        intent={has_tuning ? "primary" : undefined}
        labelElement={has_tuning && !active('tuning-analysis') ? <Icon icon="dot" intent="primary" title="This batch has results to analyze"/> : undefined}
      />
    </NavList>

    <SectionHeader id="qa-sider-milestones">Milestones</SectionHeader>
    <NavList aria-labelledby="qa-sider-milestones">
      <SiderMilestones project={project} project_data={project_data} docs_root={docs_root}/>
    </NavList>
    {/* no Collections: they're the project's, not a commit's (on the project's pages) */}
  </>
}
