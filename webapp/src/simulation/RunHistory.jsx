// The run's simulations, before the flags: which one is open, and the others to go back to.
import { Button, Classes, Menu, MenuDivider, MenuItem, PopoverNext } from "@blueprintjs/core";

import { compact_json } from "../components/tuning/values";
import { run_status } from "../runs/runStatus";
import { PixelSign } from "./PixelIcons";

const short = text => text.length > 40 ? `${text.slice(0, 38)}…` : text;
const changes_text = (changes, labelOf) => {
  const texts = Object.entries(changes).map(([key, value]) => labelOf(key, value) ?? `${key.split('.').pop()} ${short(typeof value === 'string' ? value : compact_json(value))}`);
  return texts.length > 3 ? `${texts.slice(0, 3).join(', ')} and ${texts.length - 3} more` : texts.join(', ') || 'original values';
};
const icons = { failed: 'error', running: 'play', pending: 'time' };

// `opened`: the simulation shown, null for the run itself. `labelOf(key, value)`: a change in words, or null
export const RunHistory = ({ simulations, opened, onOpen, labelOf }) => <PopoverNext placement="bottom-start" minimal popoverClassName="qa-sim-menu" content={<Menu style={{ maxWidth: 420 }}>
  {[...simulations].reverse().map(simulation => <MenuItem
    key={simulation.output.id}
    icon={icons[run_status(simulation.output)] ?? 'blank'}
    text={`Run ${simulation.number}`}
    label={changes_text(simulation.changes, labelOf)}
    active={simulation.number === opened?.number}
    onClick={() => onOpen(simulation)}
  />)}
  {simulations.length > 0 && <MenuDivider/>}
  <MenuItem icon="blank" text="Original run" active={!opened} onClick={() => onOpen(null)}/>
</Menu>}>
  <Button size="small" variant="minimal" icon={<PixelSign name="clock"/>} className="qa-sim-history" endIcon="caret-down" disabled={simulations.length === 0} data-testid="simulation-history">
    History{simulations.length > 0 && <span className={Classes.TEXT_MUTED}> · {opened ? `Run ${opened.number}` : 'original'}</span>}
  </Button>
</PopoverNext>;
