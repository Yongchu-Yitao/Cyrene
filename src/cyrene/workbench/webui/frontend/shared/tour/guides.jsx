// Cyrene in-app tutorial catalog (v0.9.3).
// Copy lives in shared/tour/translations.jsx (registered via shared/i18n/translations.jsx).
var GUIDES = [
  {
    id: "overview",
    module: "overview",
    order: 1,
    minutes: 2,
    titleKey: "tour.overview.title",
    descKey: "tour.overview.desc",
    steps: [
      { id: "dock", target: "sidebar_dock", interact: "click", bodyKey: "tour.overview.dock.body" },
      { id: "work", target: "rail_work", interact: "click", bodyKey: "tour.overview.work.body" },
      { id: "cyrene", target: "rail_cyrene", interact: "click", bodyKey: "tour.overview.cyrene.body" },
      { id: "search", target: "open_search", interact: "click", bodyKey: "tour.overview.search.body" },
      { id: "resources", target: "topbar_resources", interact: "click", bodyKey: "tour.overview.resources.body" },
      { id: "notifications", target: "topbar_notifications", interact: "click", bodyKey: "tour.overview.notifications.body" },
      { id: "account", target: "topbar_help", interact: "click", bodyKey: "tour.overview.account.body" },
      { id: "done", points: ["tour.overview.done.p1", "tour.overview.done.p2"], bodyKey: "tour.overview.done.body" },
    ],
  },
  {
    id: "project-basics",
    module: "overview",
    order: 2,
    minutes: 2,
    titleKey: "tour.project-basics.title",
    descKey: "tour.project-basics.desc",
    steps: [
      { id: "switcher", target: "project_switcher", interact: "click", bodyKey: "tour.project-basics.switcher.body" },
      { id: "new", points: ["tour.project-basics.new.p1", "tour.project-basics.new.p2"], bodyKey: "tour.project-basics.new.body" },
      { id: "memory", navigate: { page: "memory" }, target: "project_memory", interact: "click", bodyKey: "tour.project-basics.memory.body" },
      { id: "done", points: ["tour.project-basics.done.p1", "tour.project-basics.done.p2"], bodyKey: "tour.project-basics.done.body" },
    ],
  },
  {
    id: "cyrene-assistant",
    module: "chat",
    order: 1,
    minutes: 2,
    titleKey: "tour.cyrene-assistant.title",
    descKey: "tour.cyrene-assistant.desc",
    steps: [
      { id: "entry", navigate: { page: "cyrene" }, target: "rail_cyrene", interact: "click", bodyKey: "tour.cyrene-assistant.entry.body" },
      { id: "home", navigate: { page: "cyrene" }, points: ["tour.cyrene-assistant.home.p1", "tour.cyrene-assistant.home.p2"], bodyKey: "tour.cyrene-assistant.home.body" },
      { id: "identity", points: ["tour.cyrene-assistant.identity.p1", "tour.cyrene-assistant.identity.p2"], bodyKey: "tour.cyrene-assistant.identity.body" },
      { id: "delegate", points: ["tour.cyrene-assistant.delegate.p1", "tour.cyrene-assistant.delegate.p2"], bodyKey: "tour.cyrene-assistant.delegate.body" },
    ],
  },
  {
    id: "chat-basics",
    module: "chat",
    order: 2,
    minutes: 3,
    titleKey: "tour.chat-basics.title",
    descKey: "tour.chat-basics.desc",
    steps: [
      { id: "composer", navigate: { page: "chat" }, target: "chat_composer", interact: "type", bodyKey: "tour.chat-basics.composer.body" },
      { id: "perm", navigate: { page: "chat" }, target: "chat_model_picker", interact: "click", bodyKey: "tour.chat-basics.perm.body" },
      { id: "attach", navigate: { page: "chat" }, target: "chat_attach", interact: "click", bodyKey: "tour.chat-basics.attach.body" },
      { id: "tools", navigate: { page: "chat" }, target: "chat_tools", interact: "click", bodyKey: "tour.chat-basics.tools.body" },
      { id: "voice", navigate: { page: "chat" }, target: "chat_voice", interact: "click", bodyKey: "tour.chat-basics.voice.body" },
      { id: "send", points: ["tour.chat-basics.send.p1", "tour.chat-basics.send.p2"], bodyKey: "tour.chat-basics.send.body" },
    ],
  },
  {
    id: "chat-deep",
    module: "chat",
    order: 3,
    minutes: 4,
    titleKey: "tour.chat-deep.title",
    descKey: "tour.chat-deep.desc",
    steps: [
      { id: "sidebar", navigate: { page: "chat" }, target: "chat_list", interact: "click", bodyKey: "tour.chat-deep.sidebar.body" },
      { id: "split", navigate: { page: "chat" }, target: "chat_split_pane", interact: "click", bodyKey: "tour.chat-deep.split.body" },
      { id: "panels", points: ["tour.chat-deep.panels.p1", "tour.chat-deep.panels.p2", "tour.chat-deep.panels.p3"], bodyKey: "tour.chat-deep.panels.body" },
      { id: "history", points: ["tour.chat-deep.history.p1", "tour.chat-deep.history.p2"], bodyKey: "tour.chat-deep.history.body" },
      { id: "retry", navigate: { page: "chat" }, target: "chat_retry", interact: "click", bodyKey: "tour.chat-deep.retry.body" },
    ],
  },
  {
    id: "knowledge-basics",
    module: "knowledge",
    pluginModule: "knowledge",
    order: 1,
    minutes: 3,
    titleKey: "tour.knowledge-basics.title",
    descKey: "tour.knowledge-basics.desc",
    steps: [
      { id: "upload", navigate: { page: "knowledge" }, target: "knowledge_add", interact: "click", bodyKey: "tour.knowledge-basics.upload.body" },
      { id: "collections", navigate: { page: "knowledge" }, target: "knowledge_collections", interact: "click", bodyKey: "tour.knowledge-basics.collections.body" },
      { id: "tags", navigate: { page: "knowledge" }, target: "knowledge_tags", interact: "click", bodyKey: "tour.knowledge-basics.tags.body" },
      { id: "embedding", points: ["tour.knowledge-basics.embedding.p1", "tour.knowledge-basics.embedding.p2"], bodyKey: "tour.knowledge-basics.embedding.body" },
    ],
  },
  {
    id: "memory-basics",
    module: "memory",
    pluginModule: "memory",
    order: 1,
    minutes: 2,
    titleKey: "tour.memory-basics.title",
    descKey: "tour.memory-basics.desc",
    steps: [
      { id: "new", navigate: { page: "memory" }, target: "memory_new", interact: "click", bodyKey: "tour.memory-basics.new.body" },
      { id: "project", navigate: { page: "memory" }, target: "project_memory", interact: "click", bodyKey: "tour.memory-basics.project.body" },
      { id: "skills", points: ["tour.memory-basics.skills.p1", "tour.memory-basics.skills.p2"], bodyKey: "tour.memory-basics.skills.body" },
      { id: "auto", points: ["tour.memory-basics.auto.p1", "tour.memory-basics.auto.p2"], bodyKey: "tour.memory-basics.auto.body" },
    ],
  },
  {
    id: "schedule-basics",
    module: "schedule",
    pluginModule: "schedule",
    order: 1,
    minutes: 2,
    titleKey: "tour.schedule-basics.title",
    descKey: "tour.schedule-basics.desc",
    steps: [
      { id: "views", navigate: { page: "schedule" }, target: "schedule_views", interact: "click", bodyKey: "tour.schedule-basics.views.body" },
      { id: "new", navigate: { page: "schedule" }, target: "schedule_new", interact: "click", bodyKey: "tour.schedule-basics.new.body" },
      { id: "repeat", points: ["tour.schedule-basics.repeat.p1", "tour.schedule-basics.repeat.p2"], bodyKey: "tour.schedule-basics.repeat.body" },
    ],
  },
  {
    id: "search",
    module: "extensions",
    order: 1,
    minutes: 1,
    titleKey: "tour.search.title",
    descKey: "tour.search.desc",
    steps: [
      { id: "open", target: "open_search", interact: "click", bodyKey: "tour.search.open.body" },
      { id: "modes", points: ["tour.search.modes.p1", "tour.search.modes.p2", "tour.search.modes.p3"], bodyKey: "tour.search.modes.body" },
    ],
  },
  {
    id: "plugins-hooks",
    module: "extensions",
    order: 2,
    minutes: 3,
    titleKey: "tour.plugins-hooks.title",
    descKey: "tour.plugins-hooks.desc",
    steps: [
      { id: "registry", openSettings: "plugin-registry", target: "settings_content_plugin-registry", interact: "click", bodyKey: "tour.plugins-hooks.registry.body" },
      { id: "hooks", openSettings: "hooks", target: "settings_content_hooks", interact: "click", bodyKey: "tour.plugins-hooks.hooks.body" },
      { id: "tips", points: ["tour.plugins-hooks.tips.p1", "tour.plugins-hooks.tips.p2"], bodyKey: "tour.plugins-hooks.tips.body" },
    ],
  },
  {
    id: "shortcuts",
    module: "extensions",
    order: 3,
    minutes: 2,
    titleKey: "tour.shortcuts.title",
    descKey: "tour.shortcuts.desc",
    steps: [
      { id: "list", points: ["tour.shortcuts.list.p1", "tour.shortcuts.list.p2"], bodyKey: "tour.shortcuts.list.body" },
      { id: "rebind", openSettings: "shortcuts", target: "settings_content_shortcuts", interact: "click", bodyKey: "tour.shortcuts.rebind.body" },
      { id: "quickchat", points: ["tour.shortcuts.quickchat.p1", "tour.shortcuts.quickchat.p2"], bodyKey: "tour.shortcuts.quickchat.body" },
    ],
  },
  {
    id: "settings-overview",
    module: "settings",
    order: 1,
    minutes: 3,
    titleKey: "tour.settings-overview.title",
    descKey: "tour.settings-overview.desc",
    steps: [
      { id: "general", openSettings: "general", target: "settings_content_general", interact: "click", bodyKey: "tour.settings-overview.general.body" },
      { id: "appearance", openSettings: "appearance", target: "settings_content_appearance", interact: "click", bodyKey: "tour.settings-overview.appearance.body" },
      { id: "models", openSettings: "models", target: "settings_content_models", interact: "click", bodyKey: "tour.settings-overview.models.body" },
      { id: "agents", openSettings: "agents", target: "settings_content_agents", interact: "click", bodyKey: "tour.settings-overview.agents.body" },
      { id: "data", openSettings: "data", target: "settings_content_data", interact: "click", bodyKey: "tour.settings-overview.data.body" },
    ],
  },
  {
    id: "browser-live",
    module: "settings",
    order: 2,
    minutes: 2,
    titleKey: "tour.browser-live.title",
    descKey: "tour.browser-live.desc",
    steps: [
      { id: "open", navigate: { page: "chat" }, target: "browser_viewport", interact: "click", bodyKey: "tour.browser-live.open.body" },
      { id: "control", points: ["tour.browser-live.control.p1", "tour.browser-live.control.p2"], bodyKey: "tour.browser-live.control.body" },
    ],
  },
  {
    id: "remote-control",
    module: "settings",
    order: 3,
    minutes: 2,
    titleKey: "tour.remote-control.title",
    descKey: "tour.remote-control.desc",
    steps: [
      { id: "remote", openSettings: "remote", target: "settings_content_remote", interact: "click", bodyKey: "tour.remote-control.remote.body" },
      { id: "channels", openSettings: "channels", target: "settings_content_channels", interact: "click", bodyKey: "tour.remote-control.channels.body" },
      { id: "tips", points: ["tour.remote-control.tips.p1", "tour.remote-control.tips.p2"], bodyKey: "tour.remote-control.tips.body" },
    ],
  },
  {
    id: "profile-tray",
    module: "settings",
    order: 4,
    minutes: 2,
    titleKey: "tour.profile-tray.title",
    descKey: "tour.profile-tray.desc",
    steps: [
      { id: "profile", openSettings: "profile", target: "settings_content_profile", interact: "click", bodyKey: "tour.profile-tray.profile.body" },
      { id: "doctor", openSettings: "doctor", target: "settings_content_doctor", interact: "click", bodyKey: "tour.profile-tray.doctor.body" },
      { id: "tray", points: ["tour.profile-tray.tray.p1", "tour.profile-tray.tray.p2"], bodyKey: "tour.profile-tray.tray.body" },
    ],
  },
];

var MODULES = [
  { id: "overview", labelKey: "tour.module.overview" },
  { id: "chat", labelKey: "tour.module.chat" },
  { id: "knowledge", labelKey: "tour.module.knowledge" },
  { id: "memory", labelKey: "tour.module.memory" },
  { id: "schedule", labelKey: "tour.module.schedule" },
  { id: "extensions", labelKey: "tour.module.extensions" },
  { id: "settings", labelKey: "tour.module.settings" },
];

function enabledPluginModules() {
  try {
    if (typeof window === "undefined" || !window.CyreneUI || !window.CyreneUI.has("data")) return [];
    var data = window.CyreneUI.require("data");
    return data && data.state && Array.isArray(data.state.pluginModules) ? data.state.pluginModules : [];
  } catch (e) {
    return [];
  }
}

function guideAvailable(guide, activePlugins) {
  if (!guide.pluginModule || !activePlugins.length) return true;
  return activePlugins.indexOf(guide.pluginModule) >= 0;
}

function findGuide(id) {
  for (var i = 0; i < GUIDES.length; i += 1) {
    if (GUIDES[i].id === id) return GUIDES[i];
  }
  return null;
}

function stepKey(guideId, stepId, suffix) {
  return "tour." + guideId + "." + stepId + "." + suffix;
}

function catalog() {
  var activePlugins = enabledPluginModules();
  return MODULES.map(function (module) {
    var guides = GUIDES.filter(function (guide) {
      return guide.module === module.id && guideAvailable(guide, activePlugins);
    }).sort(function (a, b) { return a.order - b.order; });
    return { id: module.id, labelKey: module.labelKey, guides: guides };
  }).filter(function (entry) { return entry.guides.length > 0; });
}

var service = {
  list: function () { return GUIDES.slice(); },
  find: findGuide,
  catalog: catalog,
  stepKey: stepKey,
  modules: MODULES,
};

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.register("tour-guides", service);
}

export { GUIDES, MODULES, findGuide, catalog, stepKey }
