// The input a page's address opens (address.js): found in the list shown, else asked to the server, and the address
// written so that people can read it.
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Dialog, DialogBody, DialogFooter, Intent, Menu, MenuItem } from "@blueprintjs/core";

import { inputQuery, inputsByPathQuery, region_text } from "./api";
import { input_address, parse_address } from "./address";
import { relative } from "./dates";
import { ref, is_named } from "../publicIds";
import { Callout } from "../components/headings";
import { plural_number } from "../utils/plural";

const same_input = (a, b) => String(a?.id) === String(b?.id);

// {index: in `items` (-1: not there), input: the one opened (undefined while asked for), choices: several inputs have this path, missing}
// `write(address, {replace})`: changes the URL. `items`: the inputs the page lists.
export const useOpenedInput = ({ project, query, items, write }) => {
  const queryClient = useQueryClient();
  const asked = parse_address(query);
  const by_path = !!asked && asked.id === undefined;
  // with its database, the page's own list can have it: no request
  const listed = !asked ? null : items.find(item => by_path
    ? asked.database !== undefined && item.path === asked.path && item.database === asked.database
    : is_named(item, asked.id));
  const found = useQuery({ ...inputsByPathQuery(project, asked?.path, asked?.database), enabled: by_path && !listed && !!project });
  const candidates = by_path && !listed ? found.data?.inputs ?? [] : [];
  // never one of several: people choose
  const choices = candidates.length > 1 ? candidates : null;
  const named = listed ?? (candidates.length === 1 ? candidates[0] : null);
  const here = item => named ? same_input(item, named) : false;
  const with_region = asked?.region ? items.findIndex(item => here(item) && item.region && region_text(item.region) === asked.region) : -1;
  const index = with_region >= 0 ? with_region : items.findIndex(here);
  const id = named ? ref(named) : asked?.id ?? null;
  // the viewer asks for it too: one request
  const details = useQuery({ ...inputQuery(project, id), enabled: id !== null && !!project });
  const input = index >= 0 ? items[index] : details.data ?? named ?? undefined;

  // Shorter when it's the only one with this path, and readable when a link had an id
  const same_path = details.data?.same_path;
  const address = input && same_path && !choices ? input_address(input, same_path) : null;
  const is_written = !address || ['input', 'in', 'region'].every(key => (query[key] ?? '') === address[key]);
  useEffect(() => {
    if (is_written) return;
    const { path, database } = parse_address(address);
    // known already: the page doesn't ask who has this path
    if (path !== undefined) queryClient.setQueryData(inputsByPathQuery(project, path, database).queryKey, { inputs: [input] });
    write(address, { replace: true });
    // oxlint-disable-next-line react/exhaustive-deps -- when the address changes
  }, [is_written, address?.input, address?.in, address?.region]);

  const error = by_path && !listed && found.error ? found.error : details.error;
  return { is_open: !!asked, index, input, choices, missing: !!asked && error?.response?.status === 404 };
};

// Several databases have the path: which one
export const SamePathDialog = ({ choices, onPick, onClose }) => <Dialog isOpen onClose={onClose} title="Which input?" icon="media" style={{ width: 560, maxWidth: 'calc(100vw - 32px)' }}>
  <DialogBody>
    <p>{plural_number(choices.length, 'input')} of the project {choices.length === 1 ? 'has' : 'have'} the path <code style={{ overflowWrap: 'anywhere' }}>{choices[0].path}</code>, in different databases.</p>
    <Menu aria-label="Inputs with this path">
      {choices.map(input => <MenuItem
        key={input.id} icon="database" text={<code>{input.database || '(no database)'}</code>} multiline onClick={() => onPick(input)}
        label={input.last_run_at ? `used ${relative(input.last_run_at)}` : undefined}
      />)}
    </Menu>
  </DialogBody>
  <DialogFooter actions={<Button text="Cancel" onClick={onClose}/>}/>
</Dialog>;

// The address names an input the project doesn't have, or that people don't see: the server answers the same
export const NoSuchInput = ({ query, onClose }) => <Callout intent={Intent.WARNING} icon="search" compact>
  This project has no input <code className={Classes.MONOSPACE_TEXT} style={{ overflowWrap: 'anywhere' }}>{parse_address(query)?.path ?? query.input}</code>, or you don't see it.{' '}
  <Button size="small" variant="minimal" text="Dismiss" onClick={onClose}/>
</Callout>;
