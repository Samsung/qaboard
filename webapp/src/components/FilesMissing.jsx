// Runs that send their files to the server (`storage: upload`), and couldn't send them all: `qa` says how many when the
// run ends (data.files_missing, qaboard/reporting.py), and nothing once it sent them.
import { Intent, Tag, Tooltip } from "@blueprintjs/core";

export const files_missing = output => {
  const missing = output?.data?.files_missing;
  return !output?.is_pending && Number.isInteger(missing) && missing > 0 ? missing : 0;
};

export const files_missing_text = missing => `${missing} file${missing > 1 ? 's' : ''} missing`;

export const SendMissingFiles = () => <>
  To send them, use <code>qa sync</code> where the run ran, if its folder is still there. Else run it again.
</>;

// In the run's card. For the batch: messages.jsx
export const FilesMissingTag = ({ output, style }) => {
  const missing = files_missing(output);
  if (!missing) return null;
  return <Tooltip placement="bottom" hoverOpenDelay={300} content={<div style={{ maxWidth: 360 }}>
    QA-Board didn't get all the files of this run: its log may say why. <SendMissingFiles/>
  </div>}>
    <Tag minimal icon="warning-sign" intent={Intent.WARNING} style={style}>{files_missing_text(missing)}</Tag>
  </Tooltip>;
};
