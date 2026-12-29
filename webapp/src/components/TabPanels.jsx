// What Blueprint's <Tabs> show when we render it ourselves, somewhere else than right under them (or keep it mounted
// from tab to tab), instead of giving each <Tab> its `panel`: each tab's aria-controls names a panel that must exist.
import { TabPanel } from "@blueprintjs/core";
import styled from "styled-components";

// No margin of its own: pages have theirs
const Panel = styled(TabPanel)`
  && { margin-top: 0; }
`;

// `parentId`: the id of the <Tabs>. `tabs`: [{id}], theirs. `children`: what the selected tab shows. It stays the same
// element when the tab changes, so what several tabs share keeps its state. The other tabs' panels are empty, hidden.
export const TabPanels = ({ parentId, tabs, selected, className, children }) => <>
  <Panel parentId={parentId} id={selected} selectedTabId={selected} className={className} panel={children ?? null}/>
  {tabs.filter(({ id }) => id !== selected).map(({ id }) => <Panel key={id} parentId={parentId} id={id} selectedTabId={selected} panel={null}/>)}
</>;
