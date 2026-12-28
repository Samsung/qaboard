import { AppBridge, PostMessageTransport } from "@modelcontextprotocol/ext-apps/app-bridge";

window.events = [];
async function call(name, args) {
  const r = await fetch("/call", { method: "POST", body: JSON.stringify({ name, arguments: args }) });
  return await r.json();
}
async function main() {
  const params = new URLSearchParams(location.search);
  const tool = params.get("tool"), args = JSON.parse(params.get("args") || "{}"), theme = params.get("theme") || "light";
  // Like hosts do: the app's frame reaches nothing but what its resource declares (the MCP Apps spec's policy).
  // ?csp=none: a host that doesn't open it to the declared domains
  const declared = params.get("csp") === "none" ? {} : await (await fetch("/csp")).json();
  const sources = list => (list || []).join(" ");
  const policy = ["default-src 'none'", `script-src 'unsafe-inline' ${sources(declared.resourceDomains)}`, "style-src 'unsafe-inline'",
    `img-src data: ${sources(declared.resourceDomains)}`, `connect-src ${sources(declared.connectDomains) || "'none'"}`,
    `font-src ${sources(declared.resourceDomains) || "'none'"}`, "media-src data:"].join("; ");
  const html = (await (await fetch("/app.html")).text()).replace("<head>", `<head><meta http-equiv="Content-Security-Policy" content="${policy}">`);
  const iframe = document.getElementById("app");
  const hostContext = { theme, displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"], containerDimensions: { maxHeight: 4000, width: 760 } };
  const bridge = new AppBridge(null, { name: "TestHost", version: "1.0.0" }, { openLinks: {}, serverTools: {}, updateModelContext: { text: {} } }, { hostContext });
  bridge.oncalltool = async (p) => { window.events.push({ type: "tools/call", ...p }); return await call(p.name, p.arguments); };
  bridge.onopenlink = async ({ url }) => { window.events.push({ type: "open-link", url }); return {}; };
  bridge.onmessage = async (p) => { window.events.push({ type: "message", ...p }); return {}; };
  bridge.onupdatemodelcontext = async (p) => { window.events.push({ type: "model-context", ...p }); return {}; };
  // fullscreen: the frame takes the window, and stops following the app's size
  let fullscreen = false;
  bridge.onrequestdisplaymode = async ({ mode }) => {
    window.events.push({ type: "display-mode", mode });
    fullscreen = mode === "fullscreen";
    iframe.style.height = fullscreen ? "100vh" : "";
    bridge.setHostContext({ ...hostContext, displayMode: mode });
    return { mode };
  };
  bridge.onsizechange = ({ width, height }) => { window.events.push({ type: "size", width, height }); if (height && !fullscreen) iframe.style.height = `${height}px`; };
  bridge.oninitialized = async () => {
    window.events.push({ type: "initialized" });
    bridge.sendToolInput({ arguments: args });
    const result = await call(tool, args);
    window.events.push({ type: "result-sent" });
    bridge.sendToolResult(result);
  };
  window.bridge = bridge;  // check.js sends its own results
  // the host listens before the app loads: the app says ui/initialize as soon as its script runs
  await bridge.connect(new PostMessageTransport(iframe.contentWindow, iframe.contentWindow));
  iframe.srcdoc = html;
}
main().catch(e => { window.events.push({ type: "error", message: String(e) }); console.error(e); });
