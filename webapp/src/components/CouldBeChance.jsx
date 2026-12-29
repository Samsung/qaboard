// "could be chance", next to how many tests got better and worse, when a sign test can't tell it from coin tosses.
// Else nothing, and nothing with too few tests for it to say anything.
import { Classes } from "@blueprintjs/core";
import { could_be_chance, sign_test } from "../utils/signTest";

// In plain words, for tooltips
export const chance_text = (better, worse) => {
  const n = better + worse;
  const often = Math.round(100 * sign_test(better, worse));
  return `Could be chance: toss ${n} coins, and ${often === 100 ? 'every time' : `${often}% of the time`} they split at least as unevenly as ${Math.max(better, worse)} to ${Math.min(better, worse)}`
    + " (two-sided sign test). It's about how many tests changed each way, not by how much. Under 5%, this note goes away.";
};

const CouldBeChance = ({ better, worse }) => could_be_chance(better, worse)
  ? <span className={Classes.TEXT_MUTED} style={{ fontWeight: 400, cursor: 'help' }} title={chance_text(better, worse)}>could be chance</span>
  : null;

export default CouldBeChance;
