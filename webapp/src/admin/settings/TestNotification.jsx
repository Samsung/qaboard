// Admin → Settings → Notifications: sends a rule now, saved or being edited, with the latest event it matches,
// and says what happened
import { useState } from "react";
import { Button, Intent, Tooltip } from "@blueprintjs/core";

import { errorMessage } from "../../api/http";
import { toaster } from "../../toaster";
import { sendTestNotification } from "../api";
import { recordForServer } from "./model";


export const TestNotification = ({ setting, record, text }) => {
  const [sending, setSending] = useState(false);
  const name = record.name || 'The notification';
  const send = () => {
    setSending(true);
    sendTestNotification(recordForServer(setting, record))
      .then(data => toaster.show({ message: <>Sent <strong>{name}</strong>: <em>{data.label}</em>. Check that it arrived.</>, intent: Intent.SUCCESS, icon: 'tick' }))
      .catch(error => toaster.show({
        message: <><strong>{name}</strong> wasn't sent: <span style={{ overflowWrap: 'anywhere' }}>{errorMessage(error)}</span></>,
        intent: Intent.DANGER, icon: 'error', timeout: 15000,
      }))
      .finally(() => setSending(false));
  };
  const button = <Button size="small" variant={text ? undefined : 'minimal'} icon="send-message" text={text} aria-label={text ? undefined : `Send a test of ${name}`} loading={sending} onClick={send}/>;
  return text ? button : <Tooltip content="Send a test now, with the latest event it matches" hoverOpenDelay={300}>{button}</Tooltip>;
};
