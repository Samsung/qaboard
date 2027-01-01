// Makes these components available in every MDX page without an import:
// - <Shot id="...">, <Clip id="...">, <Compare before="..." after="...">. See docs-media/README.md.
// - <StackPicker />, and the <Tabs>/<TabItem> it drives. See website/STYLE.md#tabs-and-the-stack-picker.
// - <RepoFile path="..." />: a file of the repository in a code block (website/plugins/snippets).
// - <Cards> of <Card title="..." to="/docs/...">: links to the next pages, as a grid of cards.
// - <Anchor id="..." />: keeps an old link's #anchor working where a section moved.
// - <Playground id="flame-graphs" />: a viewer of the web app, live, on made-up data (src/components/Playground).
import MDXComponents from '@theme-original/MDXComponents';
import Tabs from '@theme/Tabs';
import TabItem from '@theme/TabItem';
import Shot from '@site/src/components/Shot';
import Clip from '@site/src/components/Clip';
import Compare from '@site/src/components/Compare';
import StackPicker from '@site/src/components/StackPicker';
import RepoFile from '@site/src/components/RepoFile';
import {Cards, Card} from '@site/src/components/Cards';
import Anchor from '@site/src/components/Anchor';
import Playground, {PlaygroundGallery} from '@site/src/components/Playground';
import {Prop, Facts, Fold, Group, Endpoint, EndpointLink} from '@site/src/components/Reference';

export default {
  ...MDXComponents,
  Shot,
  Clip,
  Compare,
  StackPicker,
  Tabs,
  TabItem,
  RepoFile,
  Cards,
  Card,
  Anchor,
  Playground,
  PlaygroundGallery,
  // what plugins/reference makes the reference pages of
  Prop,
  Facts,
  Fold,
  Group,
  Endpoint,
  EndpointLink,
};
