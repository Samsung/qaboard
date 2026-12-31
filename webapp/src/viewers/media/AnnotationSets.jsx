// "3 sets of annotations", on a card: people marked its input. It opens the image viewer's Layers menu, whose choices are for all the runs.
import { lazy, Suspense } from "react";
import { Button } from "@blueprintjs/core";

import { LazyPopover } from "../../components/LazyPopover";
import { sets_words } from "../images/runLayers";

const LoadableMenu = lazy(() => import('../images/LayersPopover'));

const AnnotationSets = ({ nb_sets, nb_on, menu }) => nb_sets === 0 ? null : <LazyPopover
  placement="bottom-start" popupKind="dialog"
  content={<Suspense fallback={null}><LoadableMenu {...menu}/></Suspense>}
>
  <Button size="small" variant="minimal" icon="layers" endIcon="caret-down" intent={nb_on > 0 ? 'primary' : undefined} title="What people marked on this input: choose what shows, on all the runs">
    {sets_words(nb_on, nb_sets)}
  </Button>
</LazyPopover>;

export default AnnotationSets;
