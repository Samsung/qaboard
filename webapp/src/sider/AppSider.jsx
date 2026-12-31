import { useEffect, useRef } from "react";
import classNames from "classnames";
import { Button, Classes, Tooltip } from "@blueprintjs/core";

import { reference_branch_of } from "../defaults";
import { Link } from "../routing/router";
import { NavList } from "./SiderNav";
import { Brand } from "../components/Brand";
import AuthButton from "../components/authentication/Auth";
import { WhatsNewButton } from "../releaseNotes/ReleaseNotes";
import { ThemeButton } from "../components/ThemeButton";
import { useHelpSheet } from "../components/HelpSheet";
import { PaletteButton } from "../palette/CommandPalette";
import { useCommitsList, useComparison } from "../comparison/useComparison";
import { useSiteConfig, useUser } from "../hooks/server";
import { toggleSider, useIsPhone, useSiderCollapsed, useSiderOverlay } from "./siderState";
import { useIntegrationStatuses } from "../integrations/useIntegrationStatuses";
import { branch_integrations, results_integrations, ProjectSideAvatar, ProjectSideCommitList, ProjectSideResults } from "./ProjectSider";
import { useToggleShortcut, useNarrowSiderClosing, SiderWidthSync, MenuButton, CollapseItem } from "./collapse";
import { SiderCollapsedContext, Sider, SiderHeader, SiderSearch, SiderSection, SiderMenu, SiderFooter } from "./parts";

const AppSider = () => {
  const { docs_root } = useSiteConfig();
  const { open: openHelp } = useHelpSheet();
  const user = useUser();
  const { project, project_data, selected, selected_views, default_views, new_commit, ref_commit, new_batch, ref_batch } = useComparison();
  const route = selected.route;
  // searching commits doesn't change the latest commit
  const { latest_commit } = useCommitsList({ ignore_search: true });
  // the commit whose integrations we show
  const commit = route.is_commit ? new_commit : latest_commit;

  const integrations = [
    ...branch_integrations({ project_data, commit }),
    ...results_integrations({ new_batch, commit, project_data }),
  ];
  const template_context = {
    project, project_data, commit, ref_commit, integrations, user, docs_root,
    branch: selected.branch ?? reference_branch_of(project_data, null) ?? undefined,
    new_batch, ref_batch: ref_batch?.label,
    filter: selected.filter_batch_new, ref_filter: selected.filter_batch_ref, ref_project: selected.ref_project,
  };
  const integrationProps = useIntegrationStatuses(template_context);
  const collapsed = useSiderCollapsed();
  const overlay = useSiderOverlay();
  const toggle = toggleSider;
  useToggleShortcut(toggle);
  const nav = useRef(null);
  useNarrowSiderClosing(overlay, nav);
  const phone = useIsPhone();
  // opened from the menu button: keyboard users continue in it
  useEffect(() => { if (phone && overlay) nav.current?.focus(); }, [phone, overlay]);

  return (
    <SiderCollapsedContext.Provider value={collapsed}>
    <SiderWidthSync/>
    {phone && !overlay && <MenuButton variant="minimal" icon="menu" aria-label="Navigation" title="The project's pages" aria-expanded={false} aria-controls="qa-sider" onClick={toggle}/>}
    <Sider ref={nav} id="qa-sider" tabIndex={-1} className={classNames(Classes.DARK, { collapsed, overlay, 'phone-closed': phone && !overlay })} aria-label="Navigation" as="nav">
      {/* Header Section */}
      <SiderHeader>
        <Link to="/" className="qa-brand" title="All the projects"><Brand/></Link>
        <span className="qa-header-actions">
          <WhatsNewButton via="sidebar"/>
          <ThemeButton/>
          <Tooltip content={<span>Cheat sheet: shortcuts, words, docs <kbd className={Classes.KEY}>?</kbd></span>}>
            <Button
              variant="minimal"
              size="small"
              icon="help"
              onClick={openHelp}
              aria-label="Cheat sheet"
              aria-keyshortcuts="?"
            />
          </Tooltip>
        </span>
      </SiderHeader>

      {/* Go anywhere: the command palette */}
      <SiderSearch>
        <PaletteButton dark fill compact={collapsed}/>
      </SiderSearch>

      {/* Project Section */}
      <SiderSection>
        <ProjectSideAvatar project={project} project_data={project_data} />
      </SiderSection>

      {/* Navigation Section: views of the results on commit pages, else (commit lists, history, admin) the project's pages */}
      <SiderSection>
        {(route.is_list || route.is_history || route.is_access || route.is_project_admin || route.is_inputs || route.is_runs) && (
          <SiderMenu>
            <ProjectSideCommitList
              commit={latest_commit}
              ref_commit={ref_commit}
              project={project}
              project_data={project_data}
              user={user}
              docs_root={docs_root}
              {...integrationProps}
            />
          </SiderMenu>
        )}
        {route.is_commit && (
          <SiderMenu>
            <ProjectSideResults
              new_batch={new_batch}
              commit={new_commit}
              ref_commit={ref_commit}
              selected_views={selected_views}
              default_views={default_views}
              project={project}
              project_data={project_data}
              user={user}
              docs_root={docs_root}
              ref_batch={ref_batch}
              filter={selected.filter_batch_new}
              ref_filter={selected.filter_batch_ref}
              ref_project={selected.ref_project}
              {...integrationProps}
            />
          </SiderMenu>
        )}
      </SiderSection>

      {/* At the bottom, like in most apps */}
      <SiderFooter>
        <SiderMenu>
          <NavList>
            <AuthButton appSider={true}/>
            <CollapseItem collapsed={collapsed} onClick={toggle}/>
          </NavList>
        </SiderMenu>
      </SiderFooter>
    </Sider>
    </SiderCollapsedContext.Provider>
  )
}

export default AppSider;
