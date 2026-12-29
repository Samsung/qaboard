// Copies a link to the page, as chats and documents paste it: its name, not a long URL (see copyLink)
import { Button, Classes, Tooltip } from "@blueprintjs/core";

import { copyLink } from "../utils/clipboard";


// url: what gives the address when people click, by default the page's
export const CopyLinkButton = ({ text, details, url, what = 'the link to this page', ...props }) => (
  <Tooltip content={<span>Copy a link to this page. In Teams, Outlook or Confluence it pastes as “{text}”.</span>} hoverOpenDelay={300}>
    <Button
      icon="link"
      variant="minimal"
      className={Classes.TEXT_MUTED}
      aria-label="Copy a link to this page"
      onClick={() => copyLink({ text, details, url: url?.() }, { what })}
      {...props}
    />
  </Tooltip>
);

export default CopyLinkButton;
