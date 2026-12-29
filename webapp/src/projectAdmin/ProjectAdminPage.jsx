// /<project>/admin/<section>: the project's Admin pages besides Access (routing/route_paths.js project_admin)
import { useSelected } from "../routing/selection";
import { GatePage } from "./GatePage";
import { RetentionPage } from "./RetentionPage";
import { AuditPage } from "./AuditPage";
import { StoragePage } from "./StoragePage";
import { SecretsPage } from "./SecretsPage";


const pages = { gate: GatePage, retention: RetentionPage, storage: StoragePage, secrets: SecretsPage, audit: AuditPage };

export const ProjectAdminPage = () => {
  const { route } = useSelected();
  const Section = pages[route.section] ?? GatePage;
  return <Section/>;
};

export default ProjectAdminPage;
