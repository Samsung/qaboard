import { history } from "../routing/router";
import { goTo } from "./api";

// After signing in. The server's own pages (e.g. shared files under /s/, pgAdmin, Flower) aren't the app's.
export const continueTo = next => {
  if (next && /^\/(api|s|pgadmin4|flower)\//.test(next)) goTo(next);
  else history.replace(next ?? '/');
};
