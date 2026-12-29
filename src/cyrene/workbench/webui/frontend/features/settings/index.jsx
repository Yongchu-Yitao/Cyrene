function lazyPanel(load) {
  const Component = React.lazy(load);
  return function LazySettingsPanel(props) {
    return <React.Suspense fallback={<span className="wb-spinner small" role="status"/>}>
      <Component {...props}/>
    </React.Suspense>;
  };
}

export const RemotePanel = lazyPanel(() => import("./remote.jsx").then(m => ({ default: m.RemotePanel })));
export const GeneralPanel = lazyPanel(() => import("./general.jsx").then(m => ({ default: m.GeneralPanel })));
export const SearchPanel = lazyPanel(() => import("./search.jsx").then(m => ({ default: m.SearchPanel })));
export const ChannelsPanel = lazyPanel(() => import("./channels.jsx").then(m => ({ default: m.ChannelsPanel })));
export const AgentsPanel = lazyPanel(() => import("./agents.jsx"));
export const ExternalAgentsPanel = lazyPanel(() => import("./external-agents.jsx"));
export const AppearancePanel = lazyPanel(() => import("./appearance.jsx").then(m => ({ default: m.AppearancePanel })));
export const CapabilitiesPanel = lazyPanel(() => import("./capabilities.jsx"));
export const DataPanel = lazyPanel(() => import("./data.jsx").then(m => ({ default: m.DataPanel })));
export function requestDataPanelStorage(...args) {
  return import("./data.jsx").then(m => m.requestDataPanelStorage(...args));
}
export const AboutPanel = lazyPanel(() => import("./about.jsx").then(m => ({ default: m.AboutPanel })));
export const PluginRegistryPanel = lazyPanel(() => import("./custom-plugins.jsx").then(m => ({ default: m.PluginRegistryPanel })));
export const HooksPanel = lazyPanel(() => import("./plugin-center-cli-hooks.jsx").then(m => ({ default: m.HooksPanel })));
export { ShortcutsPanel } from "./shortcuts.jsx"
export const BudgetPanel = lazyPanel(() => import("./budget.jsx").then(m => ({ default: m.BudgetPanel })));
export const MediaPanel = lazyPanel(() => import("./media.jsx").then(m => ({ default: m.MediaPanel })));
