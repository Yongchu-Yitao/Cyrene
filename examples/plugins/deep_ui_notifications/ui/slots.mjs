// Elevated runtime ESM slot module consuming frozen CyrenePluginSDK v1.
export function register(sdk) {
  const { React } = sdk;

  function NotifHeaderPill() {
    return React.createElement(
      "div",
      { style: { padding: "4px 10px", fontSize: "11px", opacity: 0.85 } },
      "Aurora Slots Active (SDK v" + sdk.sdkVersion + ")"
    );
  }

  function SidebarFooterBadge() {
    return React.createElement(
      "button",
      {
        type: "button",
        style: { margin: "6px auto", fontSize: "11px", padding: "3px 8px", borderRadius: "999px" },
        onClick: () => sdk.nav.open({ type: "plugin_page", packId: sdk.packId, pageId: "hub" }),
      },
      "Aurora"
    );
  }

  return {
    slots: {
      "notification.panel.header": NotifHeaderPill,
      "sidebar.rail.bottom": SidebarFooterBadge,
    },
    dispose() {},
  };
}
