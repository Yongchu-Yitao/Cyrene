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

  function CornerOverlayBadge() {
    return React.createElement(
      "div",
      { style: { position: "fixed", inset: 0, pointerEvents: "none", zIndex: 880 } },
      React.createElement(
        "button",
        {
          type: "button",
          style: {
            position: "fixed",
            right: "18px",
            bottom: "18px",
            pointerEvents: "auto",
            padding: "6px 12px",
            borderRadius: "999px",
            fontSize: "12px",
            background: "var(--wb-flyout-bg, #1b2230)",
            color: "var(--wb-text, #eef2f8)",
            border: "1px solid var(--wb-line, rgba(255,255,255,0.16))",
            boxShadow: "0 8px 24px rgba(0,0,0,0.28)",
            cursor: "pointer",
          },
          onClick: () => sdk.nav.open({ type: "plugin_page", packId: sdk.packId, pageId: "hub" }),
        },
        "Aurora Overlay",
      ),
    );
  }

  return {
    slots: {
      "shell.overlay": CornerOverlayBadge,
      "notification.panel.header": NotifHeaderPill,
      "sidebar.rail.bottom": SidebarFooterBadge,
    },
    dispose() {},
  };
}
