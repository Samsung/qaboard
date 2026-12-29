// What signed-out visitors see first, above the projects: the welcome admins write (web.welcome_title,
// web.welcome_text in Admin → Settings → Web app), and where to go next. Nothing when neither is set.
import { useMemo } from "react";
import { AnchorButton, Classes, Intent } from "@blueprintjs/core";
import styled from "styled-components";

import { footer_parts } from "../components/Footer";
import { useProjects } from "../hooks/projects";
import { useSiteConfig } from "../hooks/server";
import { loginUrl } from "../login/api";
import { history } from "../routing/router";
import { showcases_of } from "./showcases";

// Paragraphs are separated by an empty line; a single line break stays one
export const paragraphs = text => (text ?? '').split(/\n[ \t]*\n/).map(p => p.trim()).filter(Boolean);

// Text with [label](url) links, like the footer: only web pages and mailto: links become links
export const LinkedText = ({ text }) => text.split('\n').map((line, index) => <span key={index}>
  {index > 0 && <br/>}
  {footer_parts(line).map((part, i) => part.href
    ? <a key={i} href={part.href} rel="noopener noreferrer">{part.text}</a>
    : <span key={i}>{part.text}</span>)}
</span>);

// The featured projects that this visitor can read, in the order admins chose
export const useFeaturedProjects = () => {
  const { featured_projects } = useSiteConfig();
  const { data: projects } = useProjects();
  return useMemo(() => projects ? (featured_projects ?? []).filter(id => projects[id]) : [], [featured_projects, projects]);
};

const Section = styled.section`
  margin: 30px 0 6px;
  padding: 28px 32px;
  border: 1px solid var(--qa-border);
  border-radius: 8px;
  background: linear-gradient(135deg, var(--qa-surface) 0%, var(--qa-surface-alt) 100%);

  h1 {
    margin: 0 0 12px;
    font-size: 28px;
    line-height: 1.25;
    overflow-wrap: anywhere;
  }
  p {
    max-width: 72ch;
    font-size: 15px;
    line-height: 1.6;
    color: var(--qa-text-secondary);
  }
  p a {
    text-decoration: underline;
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 18px;
  }

  @media (max-width: 600px) {
    padding: 20px 16px;
    h1 { font-size: 22px; }
  }
`;

export const Welcome = () => {
  const { welcome, app_name, docs_root, local_signup, setup_required, showcases } = useSiteConfig();
  const featured = useFeaturedProjects();
  // featured projects with things to try (web.showcases) say so: what newcomers want is a place to start
  const to_try = featured.some(id => showcases_of(showcases, id).length > 0);
  if (!welcome?.title && !welcome?.text) return null;
  const to_login = loginUrl('/');
  const to_signup = loginUrl('/', { signup: 1 });
  return <Section aria-labelledby="welcome-title" data-testid="welcome">
    <h1 id="welcome-title" className={Classes.HEADING}>{welcome.title || `Welcome to ${app_name || 'QA-Board'}`}</h1>
    {paragraphs(welcome.text).map((paragraph, index) => <p key={index}><LinkedText text={paragraph}/></p>)}
    <div className="actions">
      {featured.length > 0 && (to_try
        ? <AnchorButton intent={Intent.PRIMARY} icon="lightbulb" text="Things to try" href="#featured"/>
        : <AnchorButton intent={Intent.PRIMARY} icon="star" text="Featured projects" href="#featured"/>)}
      <AnchorButton icon="log-in" text="Sign in" href={to_login} onClick={event => { event.preventDefault(); history.push(to_login); }}/>
      {local_signup && !setup_required && <AnchorButton icon="new-person" text="Create an account" href={to_signup} onClick={event => { event.preventDefault(); history.push(to_signup); }}/>}
      <AnchorButton variant="minimal" icon="help" text="How QA-Board works" href={`${docs_root}docs/get-started/overview`}/>
    </div>
  </Section>;
};
