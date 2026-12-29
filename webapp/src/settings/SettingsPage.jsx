// /settings: the user's profile, preferences, sign-in methods, sessions, access tokens, CLI sign-ins, connected apps
// and activity.
// The tab is in the URL.
import { Tab, Tabs } from "@blueprintjs/core";

import { useRouter } from "../routing/router";
import { PageShell, RequireLogin, ScrollingTabs } from "../components/PageShell";
import { TabPanels } from "../components/TabPanels";
import { ProfileTab } from "./ProfileTab";
import { PreferencesTab } from "./PreferencesTab";
import { TokensTab } from "./TokensTab";
import { CliTab } from "./CliTab";
import { AppsTab } from "./AppsTab";
import { ActivityTab } from "./ActivityTab";
import { SignInTab } from "./SignInTab";
import { SessionsTab } from "./SessionsTab";


export const tabs = [
  { id: 'profile', title: 'Profile', icon: 'person', Panel: ProfileTab },
  { id: 'preferences', title: 'Preferences', icon: 'settings', Panel: PreferencesTab },
  { id: 'sign-in', title: 'Sign-in methods', icon: 'log-in', Panel: SignInTab },
  { id: 'sessions', title: 'Sessions', icon: 'desktop', Panel: SessionsTab },
  { id: 'tokens', title: 'Access tokens', icon: 'key', Panel: TokensTab },
  { id: 'cli', title: 'CLI sign-ins', icon: 'console', Panel: CliTab },
  { id: 'apps', title: 'Connected apps', icon: 'applications', Panel: AppsTab },
  { id: 'activity', title: 'Activity', icon: 'history', Panel: ActivityTab },
];

export const SettingsPage = () => {
  const { match, history } = useRouter();
  const selected = tabs.find(tab => tab.id === match.params?.tab) ?? tabs[0];
  const { Panel } = selected;
  return <PageShell title="Settings" tab_title={selected.title} wide>
    <RequireLogin what="see your settings">
      {user => <>
        <ScrollingTabs>
          <Tabs
            id="settings-tabs"
            selectedTabId={selected.id}
            onChange={id => history.push(`/settings/${id}`)}
            size="large"
          >
            {tabs.map(tab => <Tab disabled={false} key={tab.id} id={tab.id} title={tab.title} icon={tab.icon}/>)}
          </Tabs>
        </ScrollingTabs>
        <TabPanels parentId="settings-tabs" tabs={tabs} selected={selected.id}>
          <div style={{ marginTop: 20, minWidth: 0 }}>
            <Panel user={user}/>
          </div>
        </TabPanels>
      </>}
    </RequireLogin>
  </PageShell>;
};

export default SettingsPage;
