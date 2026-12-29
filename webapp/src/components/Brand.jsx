// The server's name, after its logo when it has one (web.app_name, web.logo_url): in the navigation bars
import { useAppName, useSiteConfig } from "../hooks/server";

const logo_style = { width: 20, height: 20, objectFit: 'contain', flex: '0 0 auto' };

export const Brand = () => {
  const app_name = useAppName();
  const { logo_url } = useSiteConfig();
  return <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
    {logo_url && <img src={logo_url} alt="" style={logo_style}/>}
    <span>{app_name}</span>
  </span>;
};
