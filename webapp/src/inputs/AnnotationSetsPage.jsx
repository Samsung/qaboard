// /<project>/annotations, "Annotations" in the sidebar: the sets of annotations seen from the project, to manage them: whose each is, how
// many regions on how many of the project's inputs, who sees it and who edits it (changed right there), its name, its color, archiving it.
// From here: its inputs, its labels, how to use it in a batch or a script. When there are none: how to make some.
// The dialogs are the image viewer's (annotationSetDialogs.jsx); sets are "groups" in the code (annotations.js).
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, HTMLTable, Icon, InputGroup, Intent, Switch, Tag } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { CodeBlock } from "../components/CodeBlock";
import { Callout } from "../components/headings";
import { ViewError, NonIdealState } from "../components/states";
import { useUser } from "../hooks/server";
import { usePageTitle, join_title, project_name } from "../routing/pageTitle";
import { Link } from "../routing/router";
import { useSelected } from "../routing/selection";
import { toaster } from "../toaster";
import { plural_number } from "../utils/plural";
import { match_query } from "../utils/runFilters";
import { set_color } from "../viewers/images/regionProviders";
import { GroupDialog, NarrowAlert, SharingMenu } from "./annotationSetDialogs";
import { group_owner, groupLabelsQuery, SEEN_BY, sharing_summary, sharing_words } from "./annotations";
import { batch_name, inputs_path } from "./api";
import { full_date, relative } from "./dates";
import { annotations_icon } from "./icons";
import { Page } from "./InputsPage";
import { useAnnotationGroups } from "./useAnnotations";
import styles from "./AnnotationSetsPage.module.css";


const import_command = (project, name) => `qa annotations import ${name} labels.json --images /mnt/data/street --project ${project}`;

// a day that's over, in UTC, as the server reads it
const yesterday = () => new Date(Date.now() - 24 * 3600 * 1000).toISOString().slice(0, 10);

const batch_snippet = name => [
  `${batch_name(name)}:`,
  '  inputs: [street/*.jpg]',
  '  annotations:',
  `    # to keep those of a day: ${name}@${yesterday()}`,
  `    sets: ${name}`,
].join('\n');

const find_snippet = (project, name) => [
  'import qaboard',
  '',
  'found = qaboard.annotations.find(',
  `    "${name}",`,
  `    project="${project}",`,
  ')',
  'for item in found:',
  '    print(item.absolute_path, item.region)',
].join('\n');

const Empty = ({ project, onNew }) => <div className={styles.empty}>
  <div style={{ textAlign: 'center' }}>
    <Icon icon={annotations_icon} size={40} className={Classes.TEXT_MUTED}/>
    <h1 className={Classes.HEADING} style={{ margin: '12px 0 8px' }}>No annotations on the inputs of {project} yet</h1>
    <p className={Classes.TEXT_MUTED}>
      Annotations mark what matters in an input: a defect to check, an object to find, some seconds of a recording. They're in sets, like <code>labels/road-users</code>, and
      batches compare your results with them.
    </p>
  </div>
  <section aria-labelledby="qa-draw-some">
    <h2 id="qa-draw-some">Draw some</h2>
    <p className={Classes.TEXT_MUTED}>Double-click an input to open it, press <strong>R</strong> and drag. Your first region makes a set of yours.</p>
    <div style={{ display: 'flex', gap: 8 }}>
      <Link to={inputs_path(project)}><Button intent={Intent.PRIMARY} icon="media" text="Browse inputs"/></Link>
      {!!onNew && <Button icon="add" text="New set…" onClick={onNew}/>}
    </div>
  </section>
  <section aria-labelledby="qa-import-labels">
    <h2 id="qa-import-labels">Import your labels</h2>
    <p className={Classes.TEXT_MUTED}>From a COCO file, again each time it changes. For other formats: <code>qaboard.annotations.save()</code>.</p>
    <CodeBlock language="shell" code={import_command(project, 'labels/road-users')}/>
  </section>
</div>;

// Under a set, when it's open: what it's for, its labels, how to use it
const Details = ({ project, group }) => {
  const { data: labels, isPending, error } = useQuery(groupLabelsQuery(group.id, '', project));
  const set = group.public_id ?? group.id;
  return <div className={styles.details}>
    {!!group.description && <p className={styles.description}>{group.description}</p>}
    <div>
      <h3>Labels</h3>
      {isPending ? <p className={Classes.SKELETON}>Loading its labels</p>
        : error ? <p>Could not load its labels: {errorMessage(error)}</p>
        : labels.length === 0 ? <p className={Classes.TEXT_MUTED}>None of its regions has a label.</p>
        : <ul className={styles.labels} aria-label={`Labels of ${group.name}`}>
            {labels.map(({ label, count }) => <li key={label}><Link to={inputs_path(project, { annotation_set: set, label })} title={`Inputs with a region labeled ${label}`}>
              <Tag minimal interactive round><strong>{label}</strong> {count.toLocaleString('en')}</Tag>
            </Link></li>)}
          </ul>}
    </div>
    {!group.archived && <div className={styles.snippets}>
      <div><h3>In a batch</h3><CodeBlock language="yaml" code={batch_snippet(group.name)}/></div>
      <div><h3>In a script</h3><CodeBlock language="python" code={find_snippet(project, group.name)}/></div>
    </div>}
  </div>;
};

const Row = ({ project, group, onShare, onEdit, onArchive }) => {
  const [open, setOpen] = useState(false);
  const { count = 0, inputs = 0, elsewhere = 0 } = group;
  const seen_icon = SEEN_BY.find(s => s.visibility === group.visibility)?.icon;
  const details_id = `qa-set-${group.id}`;
  return <>
    <tr className={group.archived ? styles.archived : undefined}>
      <td aria-label={group.name}>
        <div className={styles.name}>
          <span className={styles.swatch} style={{ background: set_color(group) }}/>
          <span style={{ minWidth: 0 }}>
            <button type="button" className={styles.toggle} aria-expanded={open} aria-controls={open ? details_id : undefined} title={open ? undefined : 'Its labels, and how to use it'} onClick={() => setOpen(!open)}>
              {group.name}<Icon icon={open ? 'chevron-down' : 'chevron-right'} size={12} className={Classes.TEXT_MUTED}/>
            </button>
            {group.archived && <Tag minimal round style={{ marginLeft: 8 }}>archived</Tag>}
            {!group.mine && <span className={Classes.TEXT_MUTED}> by {group_owner(group)}</span>}
            {!!group.description && !open && <span className={`${styles.line} ${Classes.TEXT_MUTED}`}>{group.description}</span>}
          </span>
        </div>
      </td>
      <td>
        {count > 0
          ? <Link to={inputs_path(project, { annotation_set: group.public_id ?? group.id })} title={`Open the inputs annotated in ${group.name}, e.g. to save its regions as a collection`}>{count.toLocaleString('en')} on {plural_number(inputs, 'input')}</Link>
          : <span className={Classes.TEXT_MUTED}>{elsewhere > 0 ? 'None here' : 'None yet'}</span>}
        {elsewhere > 0 && <span className={`${styles.line} ${Classes.TEXT_MUTED}`} title={`On inputs that ${project} doesn't have`}>{elsewhere.toLocaleString('en')} in other projects</span>}
      </td>
      <td>
        {group.can_share
          ? <SharingMenu group={group} project={project} onShare={onShare} text={<><Icon icon={seen_icon} size={12} className={styles.seen}/>{sharing_summary(group)}</>}/>
          : <span className={styles.sharing} title={sharing_words(group)}><Icon icon={seen_icon} size={12} className={styles.seen}/>{sharing_summary(group)}</span>}
      </td>
      <td className={Classes.TEXT_MUTED} title={full_date(group.changed_at ?? group.updated_at)}>{relative(group.changed_at ?? group.updated_at)}</td>
      <td className={styles.actions}>
        {group.can_share && <>
          <Button size="small" variant="minimal" icon="edit" aria-label={`Edit ${group.name}`} title="Rename, describe, color" onClick={() => onEdit(group)}/>
          <Button size="small" variant="minimal" icon={group.archived ? 'unarchive' : 'archive'} aria-label={`${group.archived ? 'Bring back' : 'Archive'} ${group.name}`}
            title={group.archived ? 'Bring it back' : "Archive: hidden from the lists and the images, its annotations are kept"} onClick={() => onArchive(group, !group.archived)}/>
        </>}
      </td>
    </tr>
    {open && <tr id={details_id}><td colSpan={5} className={styles.opened}><Details project={project} group={group}/></td></tr>}
  </>;
};

const Sets = ({ title, groups, ...props }) => groups.length > 0 && <section aria-label={title}>
  <h2>{title} <span className={Classes.TEXT_MUTED}>{groups.length}</span></h2>
  <div className={styles.scroll}>
    <HTMLTable compact className={styles.table}>
      <thead><tr><th>Set</th><th>Annotations</th><th>Who sees and edits it</th><th>Last change</th><th><span className={styles.hidden}>Actions</span></th></tr></thead>
      <tbody>{groups.map(group => <Row key={group.id} group={group} {...props}/>)}</tbody>
    </HTMLTable>
  </div>
</section>;

const AnnotationSetsPage = () => {
  const { project } = useSelected();
  const user = useUser();
  usePageTitle(join_title('Annotations', project_name(project)));
  const [archived, setArchived] = useState(false);
  const [search, setSearch] = useState('');
  // 'new', {edit: a set}, or {narrow: a set, fields}: people are asked before others don't see their regions anymore
  const [dialog, setDialog] = useState(null);
  const group_info = useAnnotationGroups(project, { archived, counts: true });
  const { groups, isPending, error, refetch, update } = group_info;
  const can_create = !!group_info.can_create && !!user?.is_logged;
  if (error) return <Page><ViewError level={1} error={error} refetch={refetch} what="the sets of annotations"/></Page>;
  if (isPending) return <Page aria-busy="true"><h1 className={`${Classes.HEADING} ${Classes.SKELETON}`}>Annotations</h1><p className={Classes.SKELETON}>Loading the sets of annotations</p></Page>;

  const change = (group, fields) => update(group, fields).catch(err => {
    toaster.show({ message: `${group.name}: ${errorMessage(err)}`, intent: Intent.WARNING, timeout: 10000 });
    return null;
  });
  const share = async (group, fields) => {
    const narrow = await group_info.hides_from_others(group, fields).catch(() => null);
    if (narrow) return setDialog({ narrow, fields });
    await change(group, fields);
  };
  const archive = async (group, archived_now) => {
    if (!await change(group, { archived: archived_now })) return;
    toaster.show({
      message: archived_now ? <>Archived <strong>{group.name}</strong>. Its annotations are kept.</> : <><strong>{group.name}</strong> is back.</>,
      icon: archived_now ? 'archive' : 'unarchive', action: { text: 'Undo', onClick: () => change(group, { archived: !archived_now }) },
    });
  };
  const dialogs = dialog?.narrow
    ? <NarrowAlert group={dialog.narrow} fields={dialog.fields} project={project} onClose={() => setDialog(null)} onConfirm={() => change(dialog.narrow, dialog.fields)}/>
    : dialog && <GroupDialog
        project={project} group_info={group_info} group={dialog.edit ? { ...dialog.edit, shown_color: set_color(dialog.edit) } : null} onClose={() => setDialog(null)}
        onBringBack={taken => update(taken, { archived: false })}
      />;
  if (groups.length === 0 && !archived) return <Page><Empty project={project} onNew={can_create ? () => setDialog('new') : undefined}/>{dialogs}</Page>;

  const matcher = match_query(search);
  const found = groups.filter(g => matcher([g.name, g.description, g.mine ? '' : group_owner(g)].filter(Boolean).join(' ')));
  const props = { project, onShare: share, onEdit: edit => setDialog({ edit }), onArchive: archive };
  return <Page>
    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
      <div style={{ marginRight: 'auto', maxWidth: 720 }}>
        <h1 className={Classes.HEADING} style={{ display: 'flex', alignItems: 'center', gap: 10 }}><Icon icon={annotations_icon} size={20}/>Annotations</h1>
        <p className={`qa-lede ${Classes.TEXT_MUTED}`} style={{ margin: '6px 0 0' }}>
          The regions people and tools marked on the inputs of {project}, in sets. To draw some, open an input from the <Link to={inputs_path(project)}>Inputs</Link> page.
        </p>
      </div>
      {can_create && <Button icon="add" intent={Intent.PRIMARY} text="New set…" onClick={() => setDialog('new')}/>}
    </div>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
      <InputGroup type="search" leftIcon="search" placeholder={`Search ${plural_number(groups.length, 'set')}`} aria-label="Search sets" value={search} onChange={e => setSearch(e.target.value)} style={{ minWidth: 280 }}/>
      <Switch role="switch" aria-checked={archived} checked={archived} onChange={() => setArchived(!archived)} label="Show archived" style={{ margin: 0 }}/>
    </div>
    <Sets title="Your sets" groups={found.filter(g => g.mine)} {...props}/>
    <Sets title="Others' sets" groups={found.filter(g => !g.mine)} {...props}/>
    {found.length === 0 && <NonIdealState icon="search" title="No set matches" description={search ? <>Nothing matches “{search}”</> : undefined}/>}
    <Callout icon="import" compact>
      Labels in a COCO file? <code>{import_command(project, 'labels/road-users')}</code> saves them in a set, and follows the file when you run it again.
    </Callout>
    {dialogs}
  </Page>;
};

export default AnnotationSetsPage;
