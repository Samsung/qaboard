// On the views of a batch's results: says that the batch tried several parameters, and that Tuning analysis compares them.
// Without it, people look at the runs one by one and never open the analysis, nor the cards with sliders.
import { Button, Intent } from "@blueprintjs/core";

import { updateSelected, useSelected } from "../../hooks";
import { tuning_kind } from "./analysis";
import { explorable } from "./explore";
import { plural } from "./report";
import { Callout } from "../headings";

// on_cards: the Visualizations are shown: they can show one card per test, with sliders for the parameters. From the
// other views, the button goes there
const TuningBanner = ({ batch, on_cards }) => {
  const kind = tuning_kind(batch);
  const { query } = useSelected();
  const by_parameters = query.by_parameters === '1';
  if (!kind) return null;
  const open = () => updateSelected({ selected_views: 'tuning-analysis' });
  // the Visualizations by parameters: from their cards of each run, the same view, else another one
  const sliders = () => on_cards
    ? updateSelected({ by_parameters: '1' }, { replace: true })
    : updateSelected({ selected_views: 'visualizations', by_parameters: '1' });
  return <Callout compact intent={Intent.PRIMARY} icon="predictive-analysis" data-testid="tuning-banner" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 12px' }}>
    <span style={{ flex: 1, minWidth: 240 }}>
      {kind.kind === 'automated'
        ? <>This batch is an <strong>automated tuning</strong>: {plural(kind.evaluations, 'evaluation')}. The runs below are those of its best parameters.</>
        : <>This batch tried <strong>{plural(kind.sets, 'parameter set')}</strong> of {kind.parameters.slice(0, 3).map((name, i) => <span key={name}>{i > 0 && ', '}<code>{name}</code></span>)}{kind.parameters.length > 3 && ` and ${kind.parameters.length - 3} more`}{kind.tests > 1 && <> on {plural(kind.tests, 'test')}</>}.</>}
    </span>
    {!(on_cards && by_parameters) && explorable(batch) && <Button size="small" icon="settings" text="See each test with sliders" data-testid="by-parameters" onClick={sliders}/>}
    <Button size="small" intent={Intent.PRIMARY} endIcon="arrow-right" text={kind.kind === 'automated' ? 'See what it found' : kind.has_metrics ? 'See which is best' : 'Compare them'} onClick={open}/>
  </Callout>;
};

export default TuningBanner;
