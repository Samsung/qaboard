// "Things to try" (./showcases.js, web.showcases): a project's views worth opening first, as tiles. On Explore's Featured cards, and
// on top of the project's page, where people can fold them.
import { Button, Classes, Icon } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../routing/router";
import { project_url } from "../routing/selection";
import { track } from "../telemetry/analytics";
import { usePrefsStore } from "../stores/prefs";
import { Heading } from "../components/headings";
import { showcase_icon, useShowcases } from "./showcases";

const Tiles = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
  gap: 8px;

  li { display: flex; min-width: 0; }
  a {
    flex: 1;
    display: flex;
    align-items: flex-start;
    gap: 10px;
    min-width: 0;
    padding: 10px 12px;
    border: 1px solid var(--qa-border);
    border-radius: 6px;
    background: var(--qa-surface);
    color: var(--qa-text);
    text-decoration: none;
    transition: border-color 120ms, box-shadow 120ms, transform 120ms;
  }
  a:hover, a:focus-visible {
    border-color: var(--qa-intent-primary);
    box-shadow: 0 2px 8px rgba(17, 20, 24, 0.12);
    text-decoration: none;
  }
  a:hover { transform: translateY(-1px); }
  .showcase-icon {
    flex: 0 0 30px;
    height: 30px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 50%;
    color: var(--qa-intent-primary);
    background: color-mix(in srgb, var(--qa-intent-primary) 14%, transparent);
  }
  .showcase-body { min-width: 0; }
  .showcase-title {
    display: block;
    font-weight: 600;
    line-height: 1.35;
    color: var(--qa-link, var(--qa-intent-primary));
    overflow-wrap: anywhere;
  }
  .showcase-text {
    display: block;
    margin-top: 2px;
    font-size: 12px;
    line-height: 1.45;
    color: var(--qa-text-secondary);
  }
  /* phones: a row that scrolls sideways, the next tile peeking, so that what's below stays close */
  @media (max-width: 600px) {
    grid-template-columns: none;
    grid-auto-flow: column;
    grid-auto-columns: 80%;
    overflow-x: auto;
    overscroll-behavior-x: contain;
    scroll-snap-type: x mandatory;
    padding-bottom: 6px;
    li { scroll-snap-align: start; }
  }
  @media (prefers-reduced-motion: reduce) {
    a, a:hover { transition: none; transform: none; }
  }
`;

// `where`: for the usage events, e.g. "explore" or "project"
export const ShowcaseTiles = ({ showcases, where, ...props }) => <Tiles {...props}>
  {showcases.map(({ project, title, text, link }, index) => <li key={`${index}:${link}`}>
    <Link to={link} onClick={() => track('showcase_open', { where, index }, { project_id: project })}>
      <span className="showcase-icon" aria-hidden="true"><Icon icon={showcase_icon(link)} size={14}/></span>
      <span className="showcase-body">
        <span className="showcase-title">{title}</span>
        {text && <span className="showcase-text">{text}</span>}
      </span>
    </Link>
  </li>)}
</Tiles>;

// Under a featured project on Explore, or a project on its group's page (GroupPage.jsx): the first ones, the others on the project's page
const featured_shown = 3;
export const FeaturedShowcases = ({ project, where = "explore" }) => {
  const showcases = useShowcases(project);
  if (showcases.length === 0) return null;
  const nb_more = showcases.length - featured_shown;
  return <div style={{ flex: '1 1 100%', minWidth: 0 }} data-testid="showcases">
    <div className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL}`} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, margin: '2px 0 6px' }}>
      <span style={{ fontWeight: 600, letterSpacing: '0.02em' }}><Icon icon="lightbulb" size={12} style={{ marginRight: 5, verticalAlign: '-1px' }}/>Things to try</span>
      {nb_more > 0 && <Link to={project_url(project)}>{nb_more} more on its page<Icon icon="arrow-right" size={12} style={{ marginLeft: 4, verticalAlign: '-1px' }}/></Link>}
    </div>
    <ShowcaseTiles showcases={showcases.slice(0, featured_shown)} where={where} aria-label={`Things to try in ${project}`}/>
  </div>;
};

const Section = styled.section`
  margin: 0 0 16px;
  .showcases-header {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 8px;
  }
`;

// On top of the project's page: open until people fold them (remembered per project)
export const ProjectShowcases = ({ project }) => {
  const showcases = useShowcases(project);
  const folded = usePrefsStore(state => !!state.showcasesFolded?.[project]);
  const setFolded = usePrefsStore(state => state.setShowcasesFolded);
  if (showcases.length === 0) return null;
  const id = `showcases-${project}`;
  return <Section aria-labelledby={`${id}-title`} data-testid="showcases">
    <div className="showcases-header">
      <Icon icon="lightbulb" color="var(--qa-intent-primary)"/>
      <Heading look={5} id={`${id}-title`} style={{ margin: 0 }}>Things to try</Heading>
      <span className={Classes.TEXT_MUTED}>{folded ? `· ${showcases.length}` : '· start here'}</span>
      <Button
        variant="minimal"
        size="small"
        icon={folded ? "chevron-down" : "chevron-up"}
        aria-expanded={!folded}
        aria-controls={id}
        aria-label={folded ? "Show the things to try" : "Hide the things to try"}
        title={folded ? "Show them" : "Hide them (you can show them again here)"}
        onClick={() => setFolded(project, !folded)}
      />
    </div>
    {!folded && <ShowcaseTiles id={id} showcases={showcases} where="project"/>}
  </Section>;
};
