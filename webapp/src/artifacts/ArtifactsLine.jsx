// In Run tests / tuning: which files the runs will use, the commit's artifacts, and a way to see them. It's where people
// wonder about them. One line, never an error: the callouts above the form say what stops runs from starting.
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, Icon } from "@blueprintjs/core";

import { artifactsQuery } from "../api/queries";
import { updateSelected, useComparison } from "../hooks";
import { humanFileSize } from "../viewers/bit_accuracy/utils";
import { artifacts_definition, compare_files, comparison_text, files_text, total_size } from "./artifacts";

export const ArtifactsLine = ({ project, commit, style }) => {
  const comparison = useComparison();
  const ref_commit = comparison?.ref_commit;
  const { data } = useQuery(artifactsQuery(project, commit?.id));
  const { data: ref_data } = useQuery(artifactsQuery(comparison?.ref_project ?? project, ref_commit?.id));
  if (!data?.files) return null;

  const count = Object.keys(data.files).length;
  const reference = ref_data?.files ?? {};
  // nothing to compare with when the reference is this commit, or has no artifacts
  const compared = count > 0 && Object.keys(reference).length > 0 && ref_commit?.id !== commit.id
    ? comparison_text(compare_files(data.files, reference))
    : null;
  return <div className={Classes.TEXT_MUTED} style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '2px 6px', ...style }} data-testid="artifacts-line">
    <Icon icon="box" size={14}/>
    <span title={`Artifacts are ${artifacts_definition}`}>
      {count > 0
        ? <>Uses this commit's artifacts: {files_text(count)}, {humanFileSize(total_size(data.files), true)}{compared && <>, {compared}</>}</>
        : <>This commit has no saved artifacts, {artifacts_definition}</>}
    </span>
    <Button size="small" variant="minimal" text={count > 0 ? "See them" : "How to save them"} onClick={() => updateSelected({ selected_views: 'artifacts' })}/>
  </div>;
};
