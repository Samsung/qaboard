// The theme's breadcrumbs, with what readers can do with the page on the same line
import React from 'react';
import DocBreadcrumbs from '@theme-original/DocBreadcrumbs';
import PageActions from '@site/src/components/PageActions';
import styles from '@site/src/components/PageActions/styles.module.css';

export default function DocBreadcrumbsWrapper() {
  return (
    <div className={styles.row}>
      <DocBreadcrumbs />
      <PageActions />
    </div>
  );
}
