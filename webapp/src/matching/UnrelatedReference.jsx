// The reference ran none of the inputs: one line says it, instead of a tag on each run, a count in the header and a row above
// the runs, with what people can do: an earlier batch that ran them, another reference, or names to pair when it's the same
// inputs renamed. Or it ran these inputs, but other areas of them: then running this batch on it is what there is to do. When nobody chose the reference, the page takes that batch itself (comparison/defaultReference.js).
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Icon, Intent } from "@blueprintjs/core";

import { sameInputsQuery } from "../api/queries";
import { is_from_code, nb_inputs, related_batch } from "../comparison/sameInputs";
import { usePickerStore } from "../commitPage/HeaderPickers";
import { TextChange } from "../configurations/ConfigurationsTags";
import { useComparison } from "../comparison/useComparison";
import { ref } from "../publicIds";
import { update_reference } from "../comparison/references";
import { updateSelected } from "../routing/selection";
import { changeWithUndo } from "../routing/selectionUndo";
import { likely_rename } from "../selectors/batches";
import { batch_name } from "../utils/batchName";
import { plural } from "../utils/plural";
import { can_have_reference, is_new_area } from "./match";
import { area_of } from "../utils/runArea";
import { rule_text } from "./names";
import { PairNames, save_pair } from "./ReferenceMatching";
import styles from "./UnrelatedReference.module.css";

// "ran these 5 inputs whole, not these regions"
const areas_text = (runs, { ref_lookup, total, count }) => {
  const inputs = count === total ? (count === 1 ? 'this input' : `these ${nb_inputs(count)}`) : `${count} of these ${nb_inputs(total)}`;
  if (runs.every(output => !area_of(output))) return `only ran regions of ${inputs}`;
  const whole = runs.every(output => ref_lookup.by_test_input_path.get(output.test_input_path).every(i => !area_of(ref_lookup.outputs[i])));
  return `ran ${inputs}${whole ? ' whole' : ''}, not ${runs.length === 1 ? 'this region' : 'these regions'}`;
};

export const UnrelatedReference = () => {
  const { unrelated_reference, new_batch, ref_batch, ref_lookup, selected, labels } = useComparison();
  const [pairing, setPairing] = useState(false);
  const setOpen = usePickerStore(state => state.setOpen);
  const { data: batches } = useQuery({
    ...sameInputsQuery({ project: selected.new_project, batch_id: ref(new_batch) }),
    enabled: unrelated_reference && !!ref(new_batch),
  });
  const rename = useMemo(() => unrelated_reference ? likely_rename(new_batch, ref_batch, ref_lookup) : undefined, [unrelated_reference, new_batch, ref_batch, ref_lookup]);
  if (!unrelated_reference) return null;
  const outputs = Object.values(new_batch.outputs).filter(can_have_reference);
  const paths = runs => new Set(runs.map(o => o.test_input_path));
  const total = paths(outputs).size;
  const other_areas = outputs.filter(output => is_new_area(output, ref_lookup));
  const best = batches && related_batch(batches, { label: new_batch.label, from_code: is_from_code(new_batch) });
  const name = best && batch_name(best);
  const compare = () => changeWithUndo(
    // (the name people gave the reference said what it was)
    () => updateSelected(update_reference(selected, selected.ref_index ?? 0, { project: best.project, commit_id: best.commit.id, batch: best.label, label: '' })),
    `Compared with ${name}`, { key: 'same-inputs' },
  );
  return <section className={styles.box} aria-label="Reference on other inputs" data-testid="unrelated-reference">
    <span className={styles.text}>
      <Icon icon="disable" size={14} className={styles.icon}/>
      <b>{labels.reference}</b> {other_areas.length > 0
        ? <>{areas_text(other_areas, { ref_lookup, total, count: paths(other_areas).size })}: there is nothing to compare. Run this batch on {labels.reference} to compare them.</>
        : <>ran {total === 1 ? 'another input' : `none of these ${nb_inputs(total)}`}: there is nothing to compare.</>}
      {rename && <> Renamed? <code><TextChange before={rename.rule.from} after={rename.rule.to}/></code> pairs {plural(rename.pairs, 'run')}. <Button size="small" text="Pair" aria-label={`Pair ${rule_text(rename.rule)}`} onClick={() => save_pair(selected.reference_rules, rename.rule, rename.pairs)}/></>}
    </span>
    <span className={styles.actions}>
      {best && <Button size="small" intent={Intent.PRIMARY} onClick={compare} title={`It ran ${best.same_inputs.shared} of the ${nb_inputs(best.same_inputs.total)}`}>
        Compare with {name} ({best.same_inputs.shared}/{best.same_inputs.total})
      </Button>}
      <Button size="small" text={best ? 'Pick another…' : 'Pick a reference…'} onClick={() => setOpen(selected.ref_index ?? 0)}/>
      {other_areas.length < outputs.length && <Button size="small" variant="minimal" text={rename ? 'Pair other names…' : 'Pair by name…'} title="The same inputs, with other names? Say what changed in them" active={pairing} onClick={() => setPairing(!pairing)}/>}
    </span>
    {pairing && <div className={styles.pair}><PairNames rules={selected.reference_rules} outputs={outputs} ref_lookup={ref_lookup} onDone={() => setPairing(false)}/></div>}
  </section>;
};
