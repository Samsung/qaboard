// The tabs of an admin section, for what would otherwise be one long page: each tab has its URL,
// /admin/<section>/<tab> (routing/route_paths.js `admin`), the first one /admin/<section>. `keep`: the query parameters that
// stay when switching tabs (e.g. Usage's period), the others belong to the tab they were set in.
import { Tab, Tabs } from "@blueprintjs/core";
import { useEffect } from "react";
import { useLocation } from "react-router";

import { history } from "../routing/router";
import { ScrollingTabs } from "../components/PageShell";
import { TabPanels } from "../components/TabPanels";


// tabs: [{id, title, icon?, count?, intent?, to?}]. The first one is the default. `to`: a tab that opens another page
// (e.g. Storage's Jobs opens Admin → Jobs): its own URL redirects there. Read from the URL, /admin/<section>/<tab>
export const tabOf = pathname => pathname.split('/').filter(Boolean)[2];
export const useAdminTab = tabs => {
  const { pathname } = useLocation();
  return tabs.find(tab => tab.id === tabOf(pathname)) ?? tabs[0];
};

export const adminTabUrl = (section, tabs, id, search = '') => tabs.find(tab => tab.id === id)?.to
  ?? `/admin/${section}${id && id !== tabs[0].id ? `/${id}` : ''}${search}`;

const keptSearch = (search, keep) => {
  const params = new URLSearchParams(search);
  const kept = new URLSearchParams();
  for (const key of keep)
    if (params.has(key)) kept.set(key, params.get(key));
  const query = kept.toString();
  return query ? `?${query}` : '';
};

// `count`: next to the title, e.g. what's left to review; nothing while it's unknown. `children`: what the selected
// tab shows
export const AdminTabs = ({ section, tabs, selected, keep = [], label, children }) => {
  const location = useLocation();
  useEffect(() => {
    if (selected.to) history.replace(selected.to);
  }, [selected.to]);
  const id = `admin-${section}-tabs`;
  return <>
    <ScrollingTabs style={{ marginBottom: 20 }}>
      <Tabs
        id={id}
        aria-label={label}
        selectedTabId={selected.id}
        onChange={tab => history.push(adminTabUrl(section, tabs, tab, keptSearch(location.search, keep)))}
      >
        {tabs.map(tab => <Tab
          disabled={false}
          key={tab.id}
          id={tab.id}
          title={tab.title}
          icon={tab.icon}
          tagContent={typeof tab.count === 'number' ? tab.count : undefined}
          tagProps={tab.intent ? { intent: tab.intent } : undefined}
        />)}
      </Tabs>
    </ScrollingTabs>
    <TabPanels parentId={id} tabs={tabs} selected={selected.id}>{children}</TabPanels>
  </>;
};
