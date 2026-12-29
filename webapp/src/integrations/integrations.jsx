import { useState } from "react";
import { DateTime } from 'luxon';

import classNames from "classnames";
import {
    Classes,
    Icon,
    Intent,
    Spinner,
    Tag,
    Tooltip,
    InputGroup,
} from "@blueprintjs/core";

import { errorMessage } from '../api/http';

import { make_eval_templates_recursively } from './evalTemplates';
import { image_url } from '../git';
import { useSiteConfig } from '../hooks/server';
import { integration_key } from './useIntegrationStatuses';
import { NavDisclosure, NavDivider, NavItem, NavLink, NavList, NavPanelList } from '../sider/SiderNav';
import { action_off, integration_action, off_hints } from "./serverActions";
import { toRelative } from '../utils/dates';

  
// TODO:
// Today we support integrations with
// - links
// - webhooks
// - gitlabCI jobs
// - githubActions workflows
// - jenkins builds
// In the future, to support more, we should refactor this code.
// It looks like we can easily into a class/functions with
//   .props.integration: what's in qaboard.yaml
//   .state.status:
//           Today we rely on
//           - status.error / status.loading
//           - status.job.web_url for logs (or status.job.url for the queue URL before a "build" is assigned)
//           - status.job.status for the icon
//   .trigger()
//           Makes an API call to trigger an action
//   .update()
//           Makes an API call to update the status 
//   .render()      // maybe just return NavLink props (eg icon...), 
//   .renderLabel() // idem


// TODO:
// - The gitlabCI response includes data we could use to improve the tooltip
//     {
//        created_at': '2020-01-01T08:35:34.361Z',
//        'started_at': None,
//        'finished_at': None,
//        'duration': None     // 0.192 (s)
//      }
//     => started/finished Xmin ago, duration: Ymin
// - Same with the jenkins response
//     {
//       timestamp: 1577947320838,
//       duration: 354, //in ms,  ==0 if building..
//       estimatedDuration: 354,
//     }
//     => started/finished Xmin ago, est. Ymin left / duration: Zmin


// The key uniquely identifies an integration in the statuses map. A prefix
// (parent path) disambiguates sub-menu items that share a text/name with a
// sibling elsewhere in the tree (e.g. two "Executable" entries under
// different parents).

// Fields of integrations in qaboard.yaml that are not <NavLink> (formerly Blueprint <MenuItem>) props
const integration_fields = [
  'sub', 'webhook', 'gitlabCI', 'githubActions', 'jenkins', 'src', 'alt', 'only', 'in_menu',
  'allow_failed', 'allow_failure', 'ignore_failure', 'id', 'name',
];
const menu_item_props = integration => Object.fromEntries(Object.entries(integration).filter(([k]) => !integration_fields.includes(k)));


const filterIntegrations = (integrations, searchQuery) => {
  if (!searchQuery.trim()) {
    return integrations;
  }

  const query = searchQuery.toLowerCase();

  const filterRecursively = (items) => {
    const filtered = [];
    let currentSection = [];
    let currentDivider = null;

    for (const integration of items) {
      if (integration.divider) {
        // If we have a previous section with matches, add the divider and items
        if (currentSection.length > 0) {
          if (currentDivider) {
            filtered.push(currentDivider);
          }
          filtered.push(...currentSection);
        }
        // Start new section
        currentDivider = integration;
        currentSection = [];
      } else {
        const searchableText = [
          integration.text,
          integration.name,
          integration.label,
          integration.alt,
          integration.id
        ].filter(Boolean).join(' ').toLowerCase();

        const matchesSearch = searchableText.includes(query);

        // Check if any sub-items match
        let hasMatchingSubItems = false;
        let filteredSubItems = [];
        if (integration.sub && integration.sub.length > 0) {
          filteredSubItems = filterRecursively(integration.sub);
          hasMatchingSubItems = filteredSubItems.length > 0;
        }

        // Include this integration if it matches or has matching sub-items
        if (matchesSearch || hasMatchingSubItems) {
          const filteredIntegration = { ...integration };
          if (filteredSubItems.length > 0) {
            filteredIntegration.sub = filteredSubItems;
          }
          currentSection.push(filteredIntegration);
        }
      }
    }

    // Handle the last section
    if (currentSection.length > 0) {
      if (currentDivider) {
        filtered.push(currentDivider);
      }
      filtered.push(...currentSection);
    }

    return filtered;
  };

  return filterRecursively(integrations);
}


// The integrations of the sidebar: items of its list. Those `in_menu` are in the Integrations entry's panel, which
// a click opens (the statuses refresh while it's open). Their `sub` integrations expand under them.
// `wrap`: wraps the Integrations entry (the sidebar's hint)
const IntegrationsMenus = props => {
  const { integrations, level=0, key_prefix='', integrationStatuses={}, triggerIntegration, startUpdateIntegrationStatuses, stopUpdateIntegrationStatuses, wrap } = props;
  const site_config = useSiteConfig()
  const docs_root = props.docs_root ?? site_config.docs_root
  const [searchQuery, setSearchQuery] = useState('')
  const eval_templates_recusively = make_eval_templates_recursively(props)

  const render_integration = (integration, idx) => {
    try {
      integration = eval_templates_recusively(integration)
    } catch {
      // console.log('error with integration', integration, e)
      return null;
    }
    if (!integration) {
      // console.log('undef integration', integration)
      return null;
    }
    // console.log('good', integration)
    if (integration.divider) {
      return <NavDivider key={idx} title={integration.title}/>
    }
    const entry_key = integration_key(integration, key_prefix);
    let status = integrationStatuses[entry_key];
    let first_loading = !!status && (status.loading && !status.is_loaded);
    let trigger_loading = !!status && (status.loading && status.triggered);
    let has_error = !!status && !!status.error
    // what the admins turned off isn't offered (integrations/serverActions.js)
    const off_action = integration_action(integration);
    const off = !!off_action && action_off(site_config, off_action);
    let disabled = off || (!integration.src && (integration.disabled || first_loading || (has_error && !integration.allow_failed) || trigger_loading));

    // TODO: always show the JobTag if "status.data" has some info
    if (integration.gitlabCI || integration.githubActions || integration.jenkins) {
      // errors restored from the browser's storage are only `true`
      let label = has_error ? <Tooltip content={status.error === true ? "The last request failed" : errorMessage(status.error)}>
                                <Tag round icon="cross" intent="danger"/>
                              </Tooltip>
                            : <StatusTag integration={integration} status={status}/>
      const has_run = (!!status?.data?.web_url || !!status?.data?.url) && status.data.status !== 'manual'
      // the status links to the job: next to the button, not in it
      return <li key={idx} className="qa-nav-row">
        <NavLink
          shouldDismissPopover={false}
          icon={has_run ? 'repeat' : 'play'}
          htmlTitle={off ? off_hints[off_action] : has_run ? "Run the job again" : "Start the job"}
          {...menu_item_props(integration)}
          label={undefined}
          onClick={triggerIntegration(integration, entry_key)}
          disabled={disabled}
        />
        <span className={classNames(Classes.MENU_ITEM_LABEL, 'qa-nav-status')}>{label}</span>
      </li>
    }

    const badge = integration.src && <img
      alt={integration.alt || entry_key}
      src={image_url(integration.src)}
      // e.g. private projects, or projects without CI
      onError={e => { e.currentTarget.style.display = 'none' }}
    />
    let right_label
    let status_label
    if (badge) {
      right_label = integration.icon && <Icon icon={integration.icon}/>
    } else {
      if (integration.webhook) {
        status_label = <StatusTag integration={integration} status={status}/>
      } else {
        right_label = !!integration.label ? integration.label : ''
        if (has_error) {
          status_label = <StatusTag integration={integration} status={status}/>
        }
      }
    }
    const { sub, webhook } = integration;
    const has_trigger = !!webhook;
    const link = <NavLink
      shouldDismissPopover={!!integration.href}
      {...menu_item_props(integration)}
      disabled={disabled}
      htmlTitle={off ? off_hints[off_action] : undefined}
      icon={badge || integration.icon}
      // the badge is its icon: hidden from screen readers
      aria-label={badge && !integration.text ? (integration.alt || entry_key) : undefined}
      label={right_label}
      target={!!integration.href ? "_blank" : undefined}
      rel={!!integration.href ? "noopener noreferrer" : undefined}
      onClick={!integration.href && has_trigger ? triggerIntegration(integration, entry_key) : undefined}
    />
    // statuses can link to their job: next to the entry, not in it
    const status_tag = status_label && <span className={classNames(Classes.MENU_ITEM_LABEL, 'qa-nav-status')}>{status_label}</span>
    if (sub) {
      const content = <NavList><IntegrationsMenus {...props} integrations={sub} level={level+1} key_prefix={`${entry_key}/`} /></NavList>
      // the entry is a link or an action: the caret shows the integrations under it, else the entry does
      return (integration.href || has_trigger)
        ? <NavDisclosure key={idx} inline link={<>{link}{status_tag}</>} toggleLabel={`${integration.text ?? integration.name ?? 'Integration'}: more`} content={content}/>
        : <NavDisclosure key={idx} inline icon={badge || integration.icon} text={integration.text} label={right_label} disabled={disabled} content={content}/>
    }
    return status_tag
      ? <li key={idx} className="qa-nav-row">{link}{status_tag}</li>
      : <li key={idx}>{link}</li>
  }

  const integrations_in_menu = integrations.filter(i => i?.in_menu !== false);
  const integrations_outside_menu = integrations.filter(i => i?.in_menu === false || level > 0);

  // Apply search filtering only to top-level menu items
  const filtered_integrations_in_menu = level === 0 ? filterIntegrations(integrations_in_menu, searchQuery) : integrations_in_menu;

  return <>
    {integrations_outside_menu.map(render_integration)}
    {level === 0 && <NavDisclosure
      icon="send-to"
      text="Integrations"
      wrap={wrap}
      onOpening={() => {startUpdateIntegrationStatuses?.(5000)}}
      onClosed={stopUpdateIntegrationStatuses}
      content={<NavPanelList>
        {integrations_in_menu.length > 5 && (
          <li
            style={{
              padding: '8px',
              // a neutral gray: the panel is dark in the sider, light elsewhere
              borderBottom: '1px solid rgba(128, 128, 128, 0.3)',
              marginBottom: '4px',
              position: 'sticky',
              top: 0,
              // the panel's background
              backgroundColor: 'inherit',
              zIndex: 1000
            }}
          >
            <InputGroup
              leftIcon="search"
              placeholder="Search integrations..."
              aria-label="Search integrations"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              size="small"
              fill
            />
          </li>
        )}
        {filtered_integrations_in_menu.map(render_integration)}
        {filtered_integrations_in_menu.length === 0 && searchQuery && (
          <NavItem
            icon="search"
            text={`No integrations found for "${searchQuery}"`}
            disabled
          />
        )}
        {integrations_in_menu.length === 0 && <>
            <NavDivider />
            <NavItem
                icon="info-sign"
                target="_blank"
                rel="noopener noreferrer"
                href={`${docs_root}docs/triggering-third-party-tools`}
                // on a few lines: on one, the panel is wider than small windows
                multiline
                text={<span style={{display: 'inline-block', maxWidth: 280}}>
                  No integrations yet. Learn how to add links, and buttons that trigger webhooks, CI jobs or Jenkins builds
                </span>}
            />
        </>}
      </NavPanelList>}
    />}
  </>;
}



// A status tag for job: {status, allow_failure} like jenkins, gitlabCI or githubActions (the backend uses GitLab's statuses).
// Reference:
// - gitlabCI statuses: https://docs.gitlab.com/ee/api/jobs.html#list-project-jobs
// - jenkins statuses:  https://javadoc.jenkins-ci.org/hudson/model/Result.html
const StatusTag = ({integration, status}) => {
  if (status === undefined || status === null) {
    return <span></span>;
  }

  const make_props = (status, allow_failure) => {
    if (status === 'created')
      return {icon: 'flash', intent: 'warning'}
    if (status === 'BLOCKED' || status === 'STUCK')
      return {icon: 'pause', intent: 'warning'}
    if (status === 'pending' || status === 'queued')
      return {icon: 'time', intent: 'warning'}
    if (status === 'running' || status === 'building')
      return {icon: <Spinner size={12} intent="primary"/>, intent: 'primary'}
    if (status === 'failed') {
      return {
        icon: allow_failure ? 'issue' : 'cross',
        intent: allow_failure ? 'warning' : 'danger',
      } 
    }
    if (status === 'success')
      return {icon: 'tick', intent: 'success'}
    if (status === 'canceled' || status === 'ABORTED')
      return {icon: 'disable'}
    if (status === 'skipped' || status === 'NOT_BUILT')
      return {icon: 'fast-forward'}
    if (status === 'manual')
      return {icon: 'cog'}
    if (status === 'UNSTABLE')
      return {icon: 'cog', intent: 'warning'}
    return {}
  }
  const { data={}, allow_failure, statusText, error } = status;
  let tag_props = {...make_props(data.status, allow_failure)}
  if (data.status === undefined && statusText) {
    tag_props.intent = !!error ? Intent.DANGER : Intent.SUCCESS
    tag_props.icon = !!error ? "cross" : "tick"
  }
  const tag = <Tag
    round
    onClick={e => {e.stopPropagation()}}
    minimal
    interactive
    {...tag_props}
    >
      {!data.status && statusText}
  </Tag>
  // a webhook's answer links to its `url` (the docs say so). A CI job's `url` can be where it waits (Jenkins' queue
  // item): its page once it started, `web_url`, first
  const url = integration?.webhook ? (data.url ?? data.web_url) : (data.web_url ?? data.url)
  const started = data.created_at ? `, started ${toRelative(DateTime.fromISO(data.created_at))}` : ''
  // why Jenkins didn't start it yet
  const why = typeof data.why === 'string' && data.why ? `: ${data.why}` : ''
  const open_job = url ? ' Click to open the job.' : ''
  const tooltip = data.status ? `${data.status}${why}${started}.${open_job}` : (statusText ? `${statusText}.${open_job}` : open_job.trim())
  return <Tooltip content={tooltip} disabled={!tooltip}>
    <>
      {url && <a href={url.replace("/api/json", "")} target="_blank"  rel="noopener noreferrer">
        {tag}
      </a>}
      {!url && tag}
    </>
  </Tooltip>
}

export { IntegrationsMenus };

