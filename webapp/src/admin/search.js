// The admin pages' search, without React: what admins type finds the sections, their tabs, and the server's settings
// (Admin → Settings, which has its own search and filters). Every word must be found, in any order.
import { matchesSearch, settingsUrl } from "./settings/model";
import { adminTabUrl } from "./AdminTabs";

const normalize = text => String(text ?? '').toLowerCase();
const wordsOf = query => normalize(query).split(/\s+/).filter(Boolean);

// sections: AdminPage's [{id, title, icon, keywords?, tabs?: [{id, title, icon, keywords?}]}]
export const pageResults = (sections, query) => {
  const words = wordsOf(query);
  if (!words.length) return [];
  const found = [];
  for (const section of sections) {
    const section_text = normalize([section.title, section.id, section.keywords].join(' '));
    if (words.every(word => section_text.includes(word)))
      found.push({ id: section.id, title: section.title, icon: section.icon, href: `/admin/${section.id}` });
    for (const tab of section.tabs ?? []) {
      // a tab is found by its own words, or by its section's and its own together ("storage quotas")
      const text = normalize([tab.title, tab.id, tab.keywords, section_text].join(' '));
      if (!words.every(word => text.includes(word))) continue;
      if (found.some(result => result.id === section.id) && !words.some(word => normalize([tab.title, tab.keywords].join(' ')).includes(word))) continue;
      found.push({
        id: `${section.id}/${tab.id}`, title: tab.title, context: section.title, icon: tab.icon ?? section.icon,
        href: adminTabUrl(section.id, section.tabs, tab.id),
      });
    }
  }
  return found;
};

// data: what /api/v1/admin/settings answers ({settings, groups}). The environment's read-only variables aren't
// listed: the Settings page shows them with its own search.
export const settingResults = (data, query) => {
  if (!data || !wordsOf(query).length) return [];
  const groups = Object.fromEntries((data.groups ?? []).map(group => [group.id, group]));
  return (data.settings ?? [])
    .filter(setting => matchesSearch(setting, query, groups[setting.group]))
    .map(setting => ({
      id: `setting:${setting.key}`, title: setting.label || setting.key, context: groups[setting.group]?.title ?? 'Settings',
      code: setting.key, icon: 'cog', href: settingsUrl({ setting: setting.key }),
    }));
};
