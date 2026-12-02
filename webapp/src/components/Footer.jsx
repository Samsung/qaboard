// At the bottom of every page, even short ones: pages are flex columns at least as tall as the window
import { Classes } from "@blueprintjs/core";
import styled from "styled-components";

import { WhatsNewLink } from "../releaseNotes/ReleaseNotes";
import { useHelpSheet } from "./HelpSheet";
import { useSiteConfig } from "../hooks";

export const repository_url = "https://github.com/Samsung/qaboard";

const Bar = styled.footer`
  margin-top: auto;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 16px;
  padding: 10px 20px;
  border-top: 1px solid var(--qa-border);
  font-size: 12px;

  /* a link in a sentence: not told apart by its color only */
  > span a {
    text-decoration: underline;
  }

  nav {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 14px;
  }
`;

// The footer's text (web.footer) in pieces: texts, and links written [label](url). Only web pages and mailto: links,
// the others stay text (the server refuses them too, backend/settings.py).
const link = /\[([^\]\n]+)\]\(([^)\s]+)\)/g;
const safe_url = url => /^(https?:\/\/|mailto:)/i.test(url);
export const footer_parts = text => {
  const parts = [];
  let last = 0;
  for (const match of (text ?? '').matchAll(link)) {
    if (match.index > last) parts.push({ text: text.slice(last, match.index) });
    parts.push(safe_url(match[2]) ? { text: match[1], href: match[2] } : { text: match[0] });
    last = match.index + match[0].length;
  }
  if (last < (text ?? '').length) parts.push({ text: text.slice(last) });
  return parts;
};

const Footer = () => {
  const { open: openHelp } = useHelpSheet();
  const { app_name, footer } = useSiteConfig();
  // servers with another name (e.g. a managed service) credit the open-source project they run
  const own_name = !app_name || app_name === 'QA-Board';
  return <Bar className={Classes.TEXT_MUTED}>
    <span>
      {footer_parts(footer).map((part, index) => part.href
        ? <a key={index} href={part.href} rel="noopener noreferrer" target="_blank">{part.text}</a>
        : <span key={index}>{part.text}</span>)}
    </span>
    <nav aria-label={`About ${app_name || 'QA-Board'}`}>
      <WhatsNewLink via="footer"/>
      <a href="#cheat-sheet" onClick={e => { e.preventDefault(); openHelp(); }} aria-keyshortcuts="?">Cheat sheet</a>
      <a href={repository_url} rel="noopener noreferrer" target="_blank">{own_name ? 'QA-Board on GitHub' : 'Built on QA-Board'}</a>
    </nav>
  </Bar>;
};

export default Footer;
