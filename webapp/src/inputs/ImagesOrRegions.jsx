// What to save as a collection when a set or a label filters the Inputs page: the inputs shown, or their regions. Saving
// the whole inputs without a word surprised everyone who looked for regions.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Classes, FormGroup, Intent, Radio, RadioGroup } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { Callout } from "../components/headings";
import { plural_number } from "../utils/plural";
import { matchingRegionsQuery, member_key, members_words } from "./api";

// "labeled car in truth/objects", "in truth/objects", "labeled car". null when neither filters: people didn't look for regions
export const regions_words = ({ label, annotation_set, annotation_set_name } = {}) =>
  [label && `labeled ${label}`, annotation_set && `in ${annotation_set_name || 'the set'}`].filter(Boolean).join(' ') || null;

// {ids, inputs, notes, choice, loading}: what the dialogs save, and the question. `filters`: the page's, for `ids` (of whole inputs)
export const useImagesOrRegions = ({ project, ids, inputs, notes, filters }) => {
  const words = regions_words(filters);
  const [picked, setPicked] = useState('regions');
  const { data, isPending, error } = useQuery({ ...matchingRegionsQuery(project, filters), enabled: !!words && !!project });
  if (!words) return { ids, inputs, notes, choice: null, loading: false };
  const selected = new Set(ids.map(String));
  const regions = (data?.regions ?? []).filter(member => selected.has(String(member.input)));
  const usable = !error && !data?.too_many && (isPending || regions.length > 0);
  const about_regions = picked === 'regions' && usable;
  const by_id = new Map(inputs.map(input => [String(input.id), input]));
  const crops = () => regions.slice(0, 6).map(({ input, region }) => {
    const crop = { ...by_id.get(String(input)), id: input, region };
    return { ...crop, member_key: member_key(crop) };
  });
  const choice = <FormGroup label="What to save" style={{ marginBottom: 12 }}>
    <RadioGroup selectedValue={about_regions ? 'regions' : 'images'} onChange={event => setPicked(event.currentTarget.value)}>
      <Radio value="regions" disabled={!usable}>
        {isPending ? <span className={Classes.SKELETON}>Their 100 regions {words}</span>
          : <>{ids.length === 1 ? 'Its' : 'Their'} <strong>{plural_number(regions.length, 'region')}</strong> {words}: a run each, about the region</>}
      </Radio>
      <Radio value="images">The <strong>{ids.length === 1 ? 'input' : `${ids.length.toLocaleString('en')} inputs`}</strong>, whole</Radio>
    </RadioGroup>
    {data?.too_many && <Callout compact intent={Intent.WARNING}>These filters match more than {data.max?.toLocaleString('en')} regions, the most a collection holds: narrow them to save regions.</Callout>}
    {error && <Callout compact intent={Intent.WARNING}>Could not list the regions: {errorMessage(error)}</Callout>}
  </FormGroup>;
  return about_regions
    ? { ids: regions, inputs: crops(), notes: `${members_words(regions)}, ${words}. ${notes}`, choice, loading: isPending }
    : { ids, inputs, notes, choice, loading: false };
};
