// At the top of each docs page: copy it as Markdown (to paste in a chat with an agent), read the Markdown, or report a problem.
// The .md files are written by plugins/llms-txt, for the public site only: a server's own docs don't have them.
import React, {useState} from 'react';
import Head from '@docusaurus/Head';
import {useDoc} from '@docusaurus/plugin-content-docs/client';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import styles from './styles.module.css';

const LABELS = {idle: 'Copy page', copied: 'Copied', failed: "Couldn't copy"};

export default function PageActions() {
  const {metadata} = useDoc();
  const {siteConfig} = useDocusaurusContext();
  const [state, setState] = useState<keyof typeof LABELS>('idle');
  if (siteConfig.customFields?.is_for_webapp)
    return null;
  const markdown = `${metadata.permalink.replace(/\/$/, '')}.md`;
  const issue = new URL('https://github.com/Samsung/qaboard/issues/new');
  issue.searchParams.set('title', `Docs: ${metadata.title}`);
  issue.searchParams.set('body', `Page: ${siteConfig.url}${metadata.permalink}\n\nWhat's wrong or missing:\n`);

  const copy = async () => {
    try {
      // the clipboard takes the promise: Safari refuses to write after a request
      const text = fetch(markdown).then(response => {
        if (!response.ok)
          throw new Error(`${response.status}`);
        return response.text();
      });
      if (typeof ClipboardItem !== 'undefined')
        await navigator.clipboard.write([new ClipboardItem({'text/plain': text.then(t => new Blob([t], {type: 'text/plain'}))})]);
      else
        await navigator.clipboard.writeText(await text);
      setState('copied');
    } catch {
      setState('failed');
    }
    setTimeout(() => setState('idle'), 2000);
  };
  return (
    <div className={styles.actions} data-nosearch="">
      <Head>
        <link rel="alternate" type="text/markdown" href={`${siteConfig.url}${markdown}`} />
      </Head>
      <button type="button" onClick={copy} title="Copy this page as Markdown, e.g. for a coding agent" aria-live="polite">
        {LABELS[state]}
      </button>
      {/* not <Link>: files, not pages of the site */}
      <a href={markdown}>Markdown</a>
      <a href={issue.href} target="_blank" rel="noopener">
        Report a problem
      </a>
    </div>
  );
}
