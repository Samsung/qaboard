// On a picture that isn't the input's own pixels but the JPEG the server made of it: people must not take one for the other
import { Intent, Tag } from "@blueprintjs/core";

// refusal: why the image server that reads this format didn't show it ({message}), when there is one
export const PreviewTag = ({ refusal, more = '' }) => refusal
  ? <Tag minimal intent={Intent.WARNING} icon="warning-sign" title={`The image server didn't show the file (${refusal.message}): this is a JPEG that QA-Board made of it, 1024 pixels at most.${more}`}>preview: the image server failed</Tag>
  : <Tag minimal icon="info-sign" title={`Browsers can't decode this format: the server decoded it into a JPEG (1024 pixels at most).${more}`}>preview</Tag>;
