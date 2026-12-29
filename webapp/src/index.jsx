import { createRoot } from 'react-dom/client';

import App from "./App";
import { migrateFromReduxPersist } from "./stores/prefs";
import { open_files_in_app } from "./installedApp";

// Older builds (create-react-app) may have left a service worker behind
navigator.serviceWorker?.getRegistrations().then(registrations => {
  registrations.forEach(registration => registration.unregister())
})

// Favorites, private milestones... used to be stored elsewhere
migrateFromReduxPersist();

open_files_in_app();

// none in a user's file's sandboxed frame: index.html links to the page instead
const container = document.getElementById('root');
if (container) createRoot(container).render(<App/>);
