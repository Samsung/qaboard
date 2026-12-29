// Whether the viewers are in a card that's put away: its run isn't shown now (its section is folded, a filter leaves it
// out), it's hidden, still mounted (OutputCard.jsx). What plays by itself, video and sound, pauses then
import { createContext, useContext } from "react";

export const PutAwayContext = createContext(false);
export const usePutAway = () => useContext(PutAwayContext);
