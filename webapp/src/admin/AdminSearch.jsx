// The admin navigation's search: sections, their tabs and the server's settings (search.js). While admins type, the
// results replace the sections in the navigation; Enter opens the first one, Escape clears. "/" focuses it, unless a
// page has a search of its own (Admin → Settings).
import { useEffect, useId, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Classes, InputGroup } from "@blueprintjs/core";

import { history, useLinkClickHandler } from "../routing/router";
import { NavLink, NavList } from "../sider/SiderNav";
import { settingsDataQuery } from "./api";
import { pageResults, settingResults } from "./search";

const max_settings = 40;

const ResultLink = ({ result, onOpen }) => {
  const handle = useLinkClickHandler(result.href);
  return <li>
    <NavLink
      href={result.href}
      onClick={event => { handle(event); onOpen(); }}
      icon={result.icon}
      multiline
      text={<>
        {result.title}
        {result.context && <span className={Classes.TEXT_MUTED}> · {result.context}</span>}
        {result.code && <div className={Classes.TEXT_MUTED} style={{ fontSize: 11, fontFamily: 'var(--qa-font-mono, monospace)', overflowWrap: 'anywhere' }}>{result.code}</div>}
      </>}
    />
  </li>;
};

export const useAdminSearchResults = (sections, query) => {
  const searching = !!query.trim();
  // the settings are only asked for once admins search
  const { data, isPending, error } = useQuery({ ...settingsDataQuery, enabled: searching });
  const pages = pageResults(sections, query);
  const settings = settingResults(data, query);
  return { pages, settings, loading_settings: searching && isPending && !error, settings_error: searching && !!error };
};

export const AdminSearchInput = ({ query, setQuery, sections }) => {
  const input = useRef(null);
  const { pages, settings } = useAdminSearchResults(sections, query);
  const first = pages[0] ?? settings[0];
  useEffect(() => {
    const onKey = e => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      if (e.target?.closest?.('input, textarea, select, [contenteditable="true"]')) return;
      // Admin → Settings focuses its own search
      if (window.location.pathname.startsWith('/admin/settings')) return;
      e.preventDefault();
      input.current?.focus();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  return <InputGroup
    inputRef={input}
    type="search"
    leftIcon="search"
    placeholder="Search admin…"
    aria-label="Search the admin pages and settings"
    value={query}
    onValueChange={setQuery}
    onKeyDown={e => {
      if (e.key === 'Escape' && query) { e.preventDefault(); setQuery(''); }
      if (e.key === 'Enter' && first) { e.preventDefault(); history.push(first.href); setQuery(''); }
    }}
    style={{ marginBottom: 8 }}
  />;
};

export const AdminSearchResults = ({ query, setQuery, sections }) => {
  const id = useId();
  const { pages, settings, loading_settings, settings_error } = useAdminSearchResults(sections, query);
  const clear = () => setQuery('');
  const nb = pages.length + settings.length;
  return <div>
    <div role="status" className="qa-sr-only">{loading_settings ? 'Searching' : `${nb} result${nb === 1 ? '' : 's'}`}</div>
    {pages.length > 0 && <>
      <div id={`${id}-pages`} className="qa-admin-nav-heading">Pages</div>
      <NavList aria-labelledby={`${id}-pages`}>
        {pages.map(result => <ResultLink key={result.id} result={result} onOpen={clear}/>)}
      </NavList>
    </>}
    {settings.length > 0 && <>
      <div id={`${id}-settings`} className="qa-admin-nav-heading">Settings</div>
      <NavList aria-labelledby={`${id}-settings`}>
        {settings.slice(0, max_settings).map(result => <ResultLink key={result.id} result={result} onOpen={clear}/>)}
      </NavList>
      {settings.length > max_settings && <NavList>
        <ResultLink
          result={{ id: 'all', title: `All ${settings.length} settings`, icon: 'more', href: `/admin/settings?q=${encodeURIComponent(query)}` }}
          onOpen={clear}
        />
      </NavList>}
    </>}
    {loading_settings && <p className={Classes.TEXT_MUTED} style={{ margin: '8px' }}>Searching the settings…</p>}
    {settings_error && <p className={Classes.TEXT_MUTED} style={{ margin: '8px' }}>Couldn't load the settings.</p>}
    {!nb && !loading_settings && <p className={Classes.TEXT_MUTED} style={{ margin: '8px' }}>Nothing matches “{query}”.</p>}
  </div>;
};
