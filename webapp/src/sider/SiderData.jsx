// The project's inputs and collections in the sidebar
import { useContext } from "react";
import { Colors, Icon } from "@blueprintjs/core";

import { useRouter } from "../routing/router";
import { NavDisclosure, NavPanelList } from "./SiderNav";
import { useCollections } from "../inputs/hooks";
import { annotation_sets_path, collection_path, collections_index_path, inputs_path, pretty_name, is_pinned, organize_collections } from "../inputs/api";
import { annotations_icon, collections_icon, data_icon } from "../inputs/icons";
import { useComparison } from "../comparison/useComparison";
import { parse_ref, is_named } from "../publicIds";
import { SiderCollapsedContext, NavRouterItem, SiderHint, NavRouterLink } from "./parts";

// Data: the project's inputs, the annotations on them and the collections saved from them, one entry with its pages under it
// (docs/data-plan.md). The pinned and favorite collections are
// one click away. Collapsed, its icon shows its pages.
const max_sider_collections = 6;
export const SiderData = ({ project }) => {
  const collapsed = useContext(SiderCollapsedContext);
  const { match } = useRouter();
  const { selected } = useComparison();
  const { list } = useCollections(project);
  const { pinned, favorites } = organize_collections(list, project);
  const shown = [...pinned, ...favorites];
  const current = selected.route.is_collection && match.params.collection_id ? parse_ref(match.params.collection_id) : null;
  const page = { paddingLeft: 24, minHeight: 26, fontSize: 13 };
  const extra = { ...page, paddingLeft: 40 };
  const hidden = shown.length - max_sider_collections;
  const index = collections_index_path(project);
  const inputs = <NavRouterItem
    to={inputs_path(project)}
    active={selected.route.is_inputs && !selected.route.is_collection && !selected.route.is_annotations}
    icon="media"
    text="Inputs"
    title="Every input the project's runs used, and those added before any run: find some, look at them, save them as a collection"
    style={collapsed ? undefined : page}
  />;
  const annotations = <NavRouterItem
    to={annotation_sets_path(project)}
    icon={annotations_icon}
    text="Annotations"
    title="The regions people and tools marked on the inputs, in sets: whose they are, who sees them, how many"
    active={selected.route.is_annotations}
    style={collapsed ? undefined : page}
  />;
  const collections = <NavRouterItem
    to={index}
    icon={collections_icon}
    text="Collections"
    title="Named, versioned sets of inputs, to run batches on: pinned for your team, your favorites, all of them"
    label={list.length > 0 ? String(list.length) : undefined}
    // on the list and on each collection's page
    active={selected.route.is_collection}
    style={collapsed ? undefined : page}
  />;
  if (collapsed)
    return <NavDisclosure
      icon={data_icon}
      text="Data"
      active={selected.route.is_inputs}
      wrap={(row, open) => <SiderHint name="Data" hidden={open}>{row}</SiderHint>}
      content={<NavPanelList>{inputs}{annotations}{collections}</NavPanelList>}
    />;
  return <>
    <li>
      <SiderHint name="Data" content="The project's inputs, the annotations on them, and the collections saved from them.">
        <NavRouterLink to={inputs_path(project)} icon={data_icon} text="Data"/>
      </SiderHint>
    </li>
    {inputs}
    {annotations}
    {collections}
    {shown.slice(0, max_sider_collections).map(c => <NavRouterItem
      key={c.id}
      to={collection_path(project, c)}
      icon={<Icon icon={is_pinned(c) ? 'pin' : 'heart'} size={12} color={is_pinned(c) ? Colors.BLUE5 : Colors.RED5}/>}
      text={pretty_name(c.name)}
      title={`${pretty_name(c.ref ?? c.name)}@${c.latest_version}: ${is_pinned(c) ? 'pinned' : 'your favorite'}. ${c.description ?? ''}`}
      active={is_named(c, current)}
      style={extra}
    />)}
    {hidden > 0 && <NavRouterItem
      to={index}
      text={`${hidden} more…`}
      style={{ ...extra, fontSize: 12 }}
    />}
  </>;
};
