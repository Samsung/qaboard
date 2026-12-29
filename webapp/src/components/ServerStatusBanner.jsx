// One banner, on every page, signed in or not, for what concerns everyone (website/docs/backend-admin/maintenance.mdx):
// 1. QA-Board doesn't answer, or is in maintenance (serverStatus.js): we retry, and say when it's back
// 2. it's read-only (maintenance.read_only, or a change refused with `read_only`)
// 3. what admins announce (banner.* settings: /api/v1/config's `banner`): people close info and warning banners, until
//    their text changes; danger banners stay
// Fixed at the bottom of the window, above the pages: their layouts (fixed navbar and sidebar) don't move.
import { useEffect, useRef, useState } from "react";
import { Button, Intent } from "@blueprintjs/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import styled from "styled-components";

import { siteConfigQuery } from "../api/queries";
import { useAppName, useSiteConfig } from "../hooks/server";
import { LinkedText } from "../explore/Welcome";
import { checkNow, useServerStatus } from "../serverStatus";
import { Callout } from "./headings";

export const DISMISSED_KEY = 'qaboard.banner.dismissed';

const Bar = styled.div`
  position: fixed;
  bottom: 16px;
  left: 50%;
  transform: translateX(-50%);
  width: min(760px, calc(100vw - 32px));
  /* above the pages, below dialogs and toasts (Blueprint's overlays) */
  z-index: 19;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.25);
  border-radius: 4px;
  /* the callout's color is see-through: not the page behind it */
  background: var(--qa-surface);

  .bp6-callout {
    display: flex;
    align-items: flex-start;
    gap: 12px;
  }
  .text {
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .text a {
    text-decoration: underline;
  }
`;

const intents = { info: Intent.PRIMARY, warning: Intent.WARNING, danger: Intent.DANGER };
const icons = { info: 'info-sign', warning: 'warning-sign', danger: 'error' };

const readDismissed = () => {
  try {
    return localStorage.getItem(DISMISSED_KEY);
  } catch {
    return null;
  }
};

// Whether the banner shows now: between starts_at and ends_at, when they're set. The config we keep may be minutes old
export const bannerActive = (banner, now = Date.now()) => {
  if (!banner?.text) return false;
  const starts = banner.starts_at ? Date.parse(banner.starts_at) : NaN;
  const ends = banner.ends_at ? Date.parse(banner.ends_at) : NaN;
  return !(starts > now) && !(ends <= now);
};

// Re-renders at `time` (ms), when it's within a day: e.g. when an announcement ends
const useRenderAt = time => {
  const [, setTick] = useState(0);
  useEffect(() => {
    const wait = time - Date.now();
    if (!(wait > 0 && wait < 24 * 3600 * 1000)) return;
    const timer = setTimeout(() => setTick(tick => tick + 1), wait + 100);
    return () => clearTimeout(timer);
  }, [time]);
};

const OutageBanner = ({ outage, app_name }) => {
  const checking = useServerStatus(state => state.checking);
  const title = outage.reason === 'maintenance' ? `${app_name} is in maintenance` : `Can't reach ${app_name}`;
  const message = outage.reason === 'maintenance'
    ? outage.message
    : outage.reason === 'unavailable' ? (outage.message ?? `${app_name} can't reach its database.`) : `${app_name} or the network isn't answering.`;
  return <Bar role="alert" data-testid="server-status-banner">
    <Callout intent={outage.reason === 'maintenance' ? Intent.WARNING : Intent.DANGER} icon={outage.reason === 'maintenance' ? 'wrench' : 'offline'}>
      <div className="text">
        <strong>{title}</strong>{message ? <>: {message}</> : null} Retrying… This page updates by itself when it's back.
      </div>
      <Button size="small" variant="minimal" loading={checking} onClick={() => checkNow()}>Retry now</Button>
    </Callout>
  </Bar>;
};

export const ServerStatusBanner = () => {
  const app_name = useAppName();
  const { banner, read_only: config_read_only } = useSiteConfig();
  const { dataUpdatedAt: config_at } = useQuery(siteConfigQuery);
  const outage = useServerStatus(state => state.outage);
  const refused = useServerStatus(state => state.read_only);
  const queryClient = useQueryClient();
  const [dismissed, setDismissed] = useState(readDismissed);

  // a change was refused as read-only: what the server says now
  useEffect(() => {
    if (refused) queryClient.invalidateQueries({ queryKey: ['config'] });
  }, [refused, queryClient]);
  // back: what failed meanwhile loads again
  const was_down = useRef(false);
  useEffect(() => {
    if (outage) was_down.current = true;
    else if (was_down.current) {
      was_down.current = false;
      queryClient.invalidateQueries();
    }
  }, [outage, queryClient]);

  useRenderAt(banner?.ends_at ? Date.parse(banner.ends_at) : NaN);
  useRenderAt(banner?.starts_at ? Date.parse(banner.starts_at) : NaN);

  if (outage) return <OutageBanner outage={outage} app_name={app_name}/>;

  // the config says so, or a change was refused since we fetched it
  const read_only = config_read_only ?? (refused && refused.at > config_at ? refused : null);
  if (read_only) {
    return <Bar role="status" data-testid="server-status-banner">
      <Callout intent={Intent.WARNING} icon="lock">
        <div className="text">
          <strong>{app_name} is read-only for maintenance</strong>: you can look at results, but changes aren't saved.
          {read_only.message ? <> {read_only.message}</> : null}
        </div>
      </Callout>
    </Bar>;
  }

  if (!bannerActive(banner)) return null;
  const level = intents[banner.level] ? banner.level : 'info';
  if (level !== 'danger' && dismissed === banner.text) return null;
  const dismiss = () => {
    try {
      localStorage.setItem(DISMISSED_KEY, banner.text);
    } catch {
      // no storage: closed until the page reloads
    }
    setDismissed(banner.text);
  };
  return <Bar role="status" data-testid="server-status-banner">
    <Callout intent={intents[level]} icon={icons[level]}>
      <div className="text"><LinkedText text={banner.text}/></div>
      {level !== 'danger' && <Button size="small" variant="minimal" icon="cross" aria-label="Close this announcement" onClick={dismiss}/>}
    </Callout>
  </Bar>;
};

export default ServerStatusBanner;
