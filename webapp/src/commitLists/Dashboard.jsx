import { useMemo, useState } from "react";
import { DateTime } from "luxon";
import styled from "styled-components";

import {
  Button,
  Classes,
  Card,
  Spinner,
  Tabs,
  Tab,
  HTMLSelect,
} from "@blueprintjs/core";

import CommitsEvolution from "./CommitsEvolution";
import { HistoryTrends } from "./CommitsTrends";
import { describesTrends, isGrouped, compositionKeys } from "../metrics/metricGroups";
import { Container, Section } from "../components/layout";
import { SectionErrorBoundary } from "../components/ErrorFallback";
import { MetricsSummary, MetricSelect } from "../metrics/summary/MetricsSummary";
import { TableCompare, TableKpi } from "../metrics/tables";

import { useCommitsList, useComparison, used_metrics_signature, with_used_metrics } from "../comparison/useComparison";
import { order_labels, run_sort_keys } from "../selectors/sorting";
import { Link } from "../routing/router";
import { path_segment, updateSelected } from "../routing/selection";
import { metric_info } from "../metrics/metricDefinitions";
import { usePageTitle, history_title, history_heading } from "../routing/pageTitle";
import { ViewError, ViewLoading, NonIdealState } from "../components/states";
import { TabPanels } from "../components/TabPanels";
import { MAX_LIST_METRICS, chosen_metrics, key_metrics } from "../metrics/keyMetrics";


// Like the views of the commit pages: the title on a row above the card
const ViewSectionBox = styled(Section)`
  margin-top: 0;
  margin-bottom: 32px;
`;
// a view that crashes doesn't take the others with it
const ViewSection = ({ children, ...props }) => <ViewSectionBox {...props}>
  <SectionErrorBoundary>{children}</SectionErrorBoundary>
</ViewSectionBox>;
const ViewHeader = styled.div`
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 12px;
  h2 {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 20px;
    line-height: 28px;
    margin: 0;
  }
  p {
    margin: 0;
  }
`;

// The tables' tabs, their sort at the right: not in the Tabs, a tablist has only tabs
const TabsBar = styled.div`
  display: flex;
  align-items: flex-end;
  column-gap: 20px;
  > .${Classes.TABS} {
    flex: 1 0 auto;
  }
`;

const PageHeader = styled.div`
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 20px;
  h1 {
    margin: 0;
  }
  p {
    margin: 0;
  }
`;

// The metrics of the runs of these commits, declared ones first, then the others, and the run time last: it's rarely
// the most interesting
const history_metrics = (commits, batch_label, available_metrics) => {
  const used = new Set();
  commits.forEach(commit => Object.values(commit.batches?.[batch_label]?.outputs ?? {})
    .forEach(output => Object.keys(output.metrics ?? {}).forEach(key => used.add(key))));
  // people can plot run times too, last
  return [...key_metrics({ available_metrics }, { used }), ...(used.has('compute_time') ? ['compute_time'] : [])];
};

const Dashboard = () => {
  const { project, project_data, selected, new_commit, ref_commit, new_batch, ref_batch, selected_batch_new, labels, sorting } = useComparison();
  // what the tables call the new and reference results
  const table_labels = useMemo(() => [labels.new, labels.reference], [labels]);
  const { commits, error, refetch, isPending, isFetching, date_range, qatools_metrics } = useCommitsList();

  usePageTitle(history_title({ project, branch: selected.branch }));
  // the page's h1, as the sidebar names it: screen readers hear the branch and project too, the bar above shows them
  const title = <PageHeader>
    <h1 className={`${Classes.HEADING} qa-h2`}>
      Trends{' '}<span className="qa-sr-only">{history_heading({ project, branch: selected.branch }).replace(/^Trends /, '')}</span>
    </h1>
    <p className={Classes.TEXT_MUTED}>
      {selected.branch ? <>The commits of <code>{selected.branch}</code></> : 'The commits'} in these dates, oldest on the left.{' '}
      <Link to={`/${path_segment(project)}/admin/gate`}>Key metrics and limits</Link>
    </p>
  </PageHeader>;

  // On branches, the metrics configuration comes from the latest commit. All the metrics of the runs are shown, declared or not.
  const used_metrics = new_batch.used_metrics;
  const used_metrics_key = used_metrics_signature(used_metrics);
  const metrics = useMemo(
    () => with_used_metrics(qatools_metrics ?? {}, used_metrics_key),
    [qatools_metrics, used_metrics_key],
  );
  const { available_metrics, dashboard_metrics, dashboard_evolution_metrics, dashboard_breakdown_by_tag } = metrics;
  // Runs whose metrics say how they group (tests, benchmarks from `qa upload`): the trends section shows those, and
  // without configuration the views below keep to the other metrics, and to the totals in the tables
  const has_trends = describesTrends(available_metrics);
  const listed_metrics = useMemo(() => chosen_metrics(metrics), [metrics]);
  // Without configuration, the plot over time offers the metrics of all the commits shown (the latest may still be running)
  // Key metrics come first, they don't hide the others like the lists of metrics files do
  const has_key_metrics = !!metrics.has_key_metrics;
  const evolution_metrics = useMemo(() => {
    if (Array.isArray(dashboard_evolution_metrics)) return dashboard_evolution_metrics;
    if (listed_metrics.length > 0 && !has_key_metrics) return listed_metrics;
    const all = history_metrics(commits, selected_batch_new, qatools_metrics?.available_metrics).filter(key => !has_trends || !isGrouped(available_metrics, key));
    return [...new Set([...listed_metrics, ...all])];
  }, [dashboard_evolution_metrics, listed_metrics, has_key_metrics, commits, selected_batch_new, qatools_metrics, has_trends, available_metrics]);

  // null: the project's default metrics, else the summary chooses
  const [user_selected_metrics, setSelectedMetrics] = useState(null);
  // lists, see normalize_metrics: but the cache may have metrics files from before it
  const configured_metrics = Array.isArray(dashboard_metrics) && dashboard_metrics.length > 0 ? dashboard_metrics
    : listed_metrics.length > 0 || !has_trends ? listed_metrics : compositionKeys(available_metrics).slice(0, MAX_LIST_METRICS);
  const selected_metrics_keys = user_selected_metrics ?? configured_metrics;
  const selected_metrics = (user_selected_metrics || configured_metrics.length > 0) ? selected_metrics_keys.map(k => metric_info(available_metrics, k)) : undefined;
  const [selected_tab, setSelectedTab] = useState('table-kpi');

  if (!!error && commits.length === 0) return <Container style={{paddingTop: '50px'}}>
    {title}
    <ViewError error={error} refetch={refetch} what="the trends"/>
  </Container>
  if (isPending || (isFetching && commits.length === 0))
    return (
      <Container style={{paddingTop: '50px'}}>
        {title}
        <ViewLoading label={`Loading the trends${selected.branch ? ` of ${selected.branch}` : ''}`}/>
      </Container>
    );
  const show_older = () => updateSelected({ from: DateTime.fromJSDate(date_range[0]).minus({ days: 30 }).toJSDate() }, { replace: true });
  if (commits.length === 0) return <Container style={{paddingTop: '50px'}}>
    {title}
    <NonIdealState
      title="No commits found"
      description="There are no commits with results in this date range."
      icon='search'
      action={<Button icon="history" text="Search 30 more days" onClick={show_older}/>}
    />
  </Container>

  const has_reference = Object.keys(ref_batch?.filtered?.outputs ?? {}).length > 0
  // Named like the views of the commit pages
  const tabs = [
    { id: 'table-kpi', title: 'Metrics table', Table: TableKpi },
    ...(has_reference ? [{ id: 'table-compare', title: 'Metrics diff', Table: TableCompare }] : []),
  ];
  const shown_tab = tabs.find(({ id }) => id === selected_tab) ?? tabs[0];

  const metricTableSelect = <MetricSelect
    available_metrics={available_metrics}
    used_metrics={new_batch.used_metrics}
    selected={selected_metrics_keys}
    onChange={setSelectedMetrics}
  />;

  const outputs_nb = new_batch.filtered.outputs.length
  const count = outputs_nb > 0 && <p className={Classes.TEXT_MUTED}>{outputs_nb} run{outputs_nb > 1 ? 's' : ''}</p>
  return (
    <Container style={{ marginTop: 0, paddingTop: 50 + 16 }}>
      {title}
      {/* tests, benchmarks: what the metrics' definitions group (src/trends/), without configuration */}
      <HistoryTrends project={project} commits={commits} batch_label={selected_batch_new} available_metrics={available_metrics} filter={selected.filter_batch_new}>
        {sections => <ViewSection>
          <ViewHeader>
            <h2 className={Classes.HEADING}>Tests and benchmarks over time</h2>
          </ViewHeader>
          <Card>{sections}</Card>
        </ViewSection>}
      </HistoryTrends>
      {/* nothing left to plot once the trends show their metrics: no "No metrics to plot" below them */}
      {!(has_trends && evolution_metrics.length === 0) && <ViewSection style={{ breakInside: "avoid" }}>
        <ViewHeader>
          {/* a small spinner while refreshing: a big one would push the page down */}
          <h2 className={Classes.HEADING}>
            Performance over time
            {isFetching && <Spinner size={16} aria-label="Refreshing"/>}
          </h2>
        </ViewHeader>
        <Card>
          <CommitsEvolution
            project={project}
            project_data={project_data}
            commits={commits}
            shown_batches={[selected_batch_new]}
            new_commit={new_commit}
            ref_commit={ref_commit}
            select_metrics={evolution_metrics}
            output_filter={selected.filter_batch_new}
            per_output_granularity
            default_breakdown_per_test={true}
            onSelect={commits => updateSelected(commits, { replace: true })}
          />
        </Card>
      </ViewSection>}

      {/* the metrics file's dashboard_breakdown_by_tag: the summary per tag of the inputs' metadata */}
      {dashboard_breakdown_by_tag && <ViewSection>
        <ViewHeader>
          <h2 className={Classes.HEADING}>Metrics per input tag</h2>
          {count}
        </ViewHeader>
        <Card>
          <MetricsSummary
            breakdown_by_tag
            selected_metrics={selected_metrics}
            project={project}
            project_data={project_data}
            metrics={metrics}
            new_batch={new_batch}
            ref_batch={ref_batch}
            labels={labels}
          />
        </Card>
      </ViewSection>}

      <ViewSection>
        <ViewHeader>
          <h2 className={Classes.HEADING}>Metrics per test</h2>
          {/* the commit the chart's point hovered or clicked last, else the latest */}
          {!!new_commit && <p className={Classes.TEXT_MUTED}>
            At <code>{new_commit.id.slice(0, 7)}</code>{has_reference && !!ref_commit && ref_commit.id !== new_commit.id && <>, compared with <code>{ref_commit.id.slice(0, 7)}</code></>}
          </p>}
        </ViewHeader>
        <Card>
          <TabsBar>
            <Tabs id="tabs-outputs" onChange={setSelectedTab} selectedTabId={shown_tab.id}>
              {tabs.map(({ id, title }) => <Tab disabled={false} key={id} id={id} title={title}/>)}
            </Tabs>
            <HTMLSelect
              aria-label="Sort by"
              value={sorting?.by ?? selected.sort_by ?? metrics.default_metric ?? 'test_input_path'}
              onChange={e => updateSelected({ sort_by: e.target.value, sort_order: undefined }, { replace: true })}
            >
              {Object.entries(run_sort_keys).map(([key, { label }]) => <option key={key} value={key}>Sort by {label}</option>)}
              {Object.values(available_metrics).filter(m => used_metrics.has(m.key)).map(m => (
                <option key={m.key} value={m.key}>
                  Sort by {m.label}
                </option>
              ))}
            </HTMLSelect>
            <HTMLSelect aria-label="Sort order" value={sorting?.order ?? -1} onChange={e => updateSelected({ sort_order: e.target.value }, { replace: true })}>
              <option value={-1}>{order_labels(sorting?.by, available_metrics)[1].toLowerCase()}</option>
              <option value={1}>{order_labels(sorting?.by, available_metrics)[0].toLowerCase()}</option>
            </HTMLSelect>
          </TabsBar>
          <TabPanels parentId="tabs-outputs" tabs={tabs} selected={shown_tab.id}>
            <div style={{ marginTop: 20 }}>
              <shown_tab.Table
                new_batch={new_batch}
                ref_batch={ref_batch}
                metrics={selected_metrics_keys}
                available_metrics={available_metrics}
                input={metricTableSelect}
                labels={table_labels}
              />
            </div>
          </TabPanels>
        </Card>
      </ViewSection>
    </Container>
  );
}

export default Dashboard;
