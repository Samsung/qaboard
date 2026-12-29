import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { optimistic } from "../api/optimistic";
import { useUser } from "../hooks/server";
import { usePrefsStore } from "../stores/prefs";
import { toaster } from "../toaster";
import { track } from "../telemetry/analytics";
import {
  milestonesQuery, no_milestones, index_milestones, milestone_name, milestone_key,
  createMilestone, updateMilestone, deleteMilestone, setFavorite, setGroupFavorite, importMilestones,
} from "./api";
import { ref } from '../publicIds';


// The project's milestones the user sees, indexed (see index_milestones). Empty while they load.
export const useMilestones = project => {
  const query = useQuery(milestonesQuery(project));
  return { ...(query.data ?? no_milestones), isPending: query.isPending && !!project, error: query.error };
};


const saved_message = (saved, existing) => existing ? `Saved “${milestone_name(saved)}”` : `Saved the milestone “${milestone_name(saved)}”${saved.shared ? ', shared with the project' : ''}`;

// Saving, deleting, favorites. They toast what happened, and throw on errors.
export const useMilestoneActions = project => {
  const queryClient = useQueryClient();
  const queryKey = milestonesQuery(project).queryKey;
  // edit the cached list in place, the server's answer wins when it comes
  const update = change => queryClient.setQueryData(queryKey, index => index ? index_milestones(change(index.list), index.favorite_groups) : index);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['milestones'] });
  const fail = (what, error) => {
    toaster.show({ message: `Could not ${what}: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 6000 });
    throw error;
  };

  const save = async (fields, existing) => {
    const send = () => existing ? updateMilestone(ref(existing), fields) : createMilestone({ project, ...fields });
    try {
      const saved = await send();
      track('milestone_save', { existing: !!existing }, { project_id: project });
      update(list => existing ? list.map(m => m.id === saved.id ? saved : m) : [saved, ...list]);
      queryClient.setQueryData(milestone_key(saved), saved);
      toaster.show({
        message: saved_message(saved, existing),
        intent: Intent.SUCCESS, icon: 'star', timeout: 4000,
      });
      refresh();
      return saved;
    } catch (error) {
      return fail('save the milestone', error);
    }
  };

  const remove = async milestone => {
    try {
      await deleteMilestone(ref(milestone));
      update(list => list.filter(m => m.id !== milestone.id));
      queryClient.removeQueries({ queryKey: milestone_key(milestone) });
      toaster.show({ message: `Deleted the milestone “${milestone_name(milestone)}”`, intent: Intent.SUCCESS, timeout: 4000 });
      refresh();
    } catch (error) {
      return fail('delete the milestone', error);
    }
  };

  // Several milestones at once, from the Manage dialog: one toast for all of them. The table shows it at once, also when
  // they're shared: it's about whose lists they are in, not who can open them.
  const updateMany = async (milestones, fields, what) => {
    const edited = new Set(milestones.map(m => m.id));
    const failed = new Map(); // id => why: they are shown as they were
    const saved = await optimistic(queryClient, {
      edits: [{ queryKey, change: (index, answers) => index_milestones(
        index.list.map(m => !edited.has(m.id) || failed.has(m.id) ? m : answers?.get(m.id) ?? { ...m, ...fields }),
        index.favorite_groups,
      ) }],
      send: async () => {
        const answers = new Map();
        await Promise.all(milestones.map(m => updateMilestone(ref(m), fields).then(answer => answers.set(m.id, answer), error => failed.set(m.id, error))));
        return answers;
      },
    });
    toaster.show(failed.size > 0
      ? { message: `${what}: ${saved.size} done, ${failed.size} failed: ${errorMessage([...failed.values()][0])}`, intent: Intent.WARNING, timeout: 8000 }
      : { message: `${what}: ${saved.size} milestone${saved.size > 1 ? 's' : ''}`, intent: Intent.SUCCESS, timeout: 4000 });
  };

  const removeMany = async milestones => {
    const results = await Promise.allSettled(milestones.map(m => deleteMilestone(ref(m))));
    const deleted = milestones.filter((_, i) => results[i].status === 'fulfilled').map(m => m.id);
    update(list => list.filter(m => !deleted.includes(m.id)));
    refresh();
    const failed = results.filter(r => r.status === 'rejected');
    toaster.show(failed.length
      ? { message: `Deleted ${deleted.length} milestone${deleted.length === 1 ? '' : 's'}, ${failed.length} failed: ${errorMessage(failed[0].reason)}`, intent: Intent.WARNING, timeout: 8000 }
      : { message: `Deleted ${deleted.length} milestone${deleted.length === 1 ? '' : 's'}`, intent: Intent.SUCCESS, timeout: 4000 });
  };

  // section: "mine" or "shared"
  const toggleGroupFavorite = async (section, group) => {
    const index = queryClient.getQueryData(queryKey);
    const is_favorite = !(index?.favorite_groups ?? []).some(f => f.section === section && f.group === group);
    return optimistic(queryClient, {
      edits: [{ queryKey, change: index => {
        const others = index.favorite_groups.filter(f => !(f.section === section && f.group === group));
        return index_milestones(index.list, is_favorite ? [...others, { section, group }] : others);
      } }],
      send: () => setGroupFavorite(project, section, group, is_favorite),
      what: is_favorite ? 'add the group to your favorites' : 'remove the group from your favorites',
    });
  };

  const toggleFavorite = async milestone => {
    const is_favorite = !milestone.is_favorite;
    const change = m => ({ ...m, is_favorite });
    return optimistic(queryClient, {
      edits: [
        // others' milestones may be listed only once they are favorites
        { queryKey, change: ({ list, favorite_groups }) => index_milestones(
          list.some(m => m.id === milestone.id) ? list.map(m => m.id === milestone.id ? change(m) : m) : [...list, change(milestone)],
          favorite_groups,
        ) },
        { queryKey: milestone_key(milestone), change },
      ],
      send: () => setFavorite(ref(milestone), is_favorite),
      what: is_favorite ? 'add the milestone to your favorites' : 'remove the milestone from your favorites',
    });
  };

  return { save, remove, toggleFavorite, toggleGroupFavorite, updateMany, removeMany };
};


// Until October 2026, "private" milestones were saved in browsers: {project: {key: milestone}}
export const useLegacyMilestones = () => usePrefsStore(state => state.milestones);
export const count_legacy = legacy => Object.values(legacy ?? {}).reduce((n, milestones) => n + Object.keys(milestones ?? {}).length, 0);

// Once users are logged in, we move them to their account, as personal milestones
export const useImportLegacyMilestones = () => {
  const user = useUser();
  const legacy = useLegacyMilestones();
  const queryClient = useQueryClient();
  // what we last tried to import: milestones the server can't take (e.g. projects the user can't access) stay in the
  // browser, and we don't send them again and again
  const attempted = useRef(null);
  const count = count_legacy(legacy);
  useEffect(() => {
    if (!user.is_logged || count === 0) return;
    const key = `${user.user_name}:${JSON.stringify(legacy)}`;
    if (attempted.current === key) return;
    attempted.current = key;
    importMilestones(legacy)
      .then(({ imported, done }) => {
        if (done.length > 0) usePrefsStore.getState().forgetLegacyMilestones(done);
        if (imported > 0) {
          toaster.show({
            message: `Moved ${imported} milestone${imported > 1 ? 's' : ''} from this browser to your account: they now follow you on every computer.`,
            intent: Intent.SUCCESS, icon: 'star', timeout: 8000,
          });
        }
        queryClient.invalidateQueries({ queryKey: ['milestones'] });
      })
      // we'll try again next time the app loads
      .catch(error => console.warn('Could not move the milestones saved in this browser', error));
  }, [user.is_logged, user.user_name, count, legacy, queryClient]);
};
