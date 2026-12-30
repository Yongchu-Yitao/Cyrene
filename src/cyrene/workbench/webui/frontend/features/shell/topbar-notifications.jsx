import { workbenchServices } from "../../shared/runtime/services.jsx"
import { AnchoredPopoverPortal, useAnchoredPopover } from "../../shared/overlay/anchored-popover.jsx"
import { WorkbenchIcon } from "../../shared/icons/icon-registry.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { PluginSlot } from "../../platform/plugin-slots.jsx"
import { wbNotificationNavigationTarget } from "../session/activity.jsx"

var { useEffect: useWbEffect, useRef: useWbRef, useState: useWbState } = React;

function WorkbenchBellIcon({ size, className }) {
  var dim = size || 15;
  return (
    <svg className={className} viewBox="0 0 24 24" width={dim} height={dim} fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M10.3 21a1.9 1.9 0 0 0 3.4 0" />
    </svg>
  );
}

var NOTIF_GEAR_SVG = (
  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z" />
    <circle cx="12" cy="12" r="3" />
  </svg>
);

var BUILTIN_NOTIF_ICONS = {
  mention: {
    cls: "mention",
    svg: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.95" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="4.2" /><path d="M16.2 12v1a2.5 2.5 0 0 0 5 0v-1a9.2 9.2 0 1 0-3 6.8" /></svg>,
  },
  comment: {
    cls: "comment",
    svg: <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><path d="M12 2.5 13.7 9 20 10.7 13.7 12.4 12 19l-1.7-6.6L4 10.7 10.3 9Z" /></svg>,
  },
  upload: {
    cls: "upload",
    svg: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M12 16V6m-3.5 3.5L12 6l3.5 3.5" /><path d="M20 16.5a4 4 0 0 1-4 4H8a4 4 0 1 1 .9-7.9A5 5 0 0 1 18 10a4 4 0 0 1 2 6.5Z" /></svg>,
  },
  schedule: {
    cls: "schedule",
    svg: <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5" /><path d="M3.5 9.5h17M8 3v4M16 3v4" /></svg>,
  },
  system: { cls: "system", svg: NOTIF_GEAR_SVG },
};

function wbNotifIconMeta(item) {
  if (item && item.icon && (item.icon.asset || item.icon.name || item.icon.text)) {
    var knownCls = item.severity === "success" ? "success" : "system";
    return {
      cls: knownCls,
      svg: <WorkbenchIcon name={item.icon.name} asset={item.icon.asset} text={item.icon.text} packId={item.packId} size={15} fallback="bell" />,
    };
  }
  var tab = String(item && item.tab || "system");
  if (tab === "mention") return BUILTIN_NOTIF_ICONS.mention;
  if (tab === "comment") return BUILTIN_NOTIF_ICONS.comment;
  var src = String(item && item.source || "");
  if (src.indexOf("knowledge") === 0) return BUILTIN_NOTIF_ICONS.upload;
  if (src.indexOf("schedule") === 0 || src.indexOf("scheduled") === 0) return BUILTIN_NOTIF_ICONS.schedule;
  return BUILTIN_NOTIF_ICONS.system;
}

function wbNotifCanNavigate(item) {
  var target = wbNotificationNavigationTarget(item);
  var category = item && item.meta ? item.meta.category : "";
  var source = String(item && item.source || "");
  return !!target || category === "app_update" || category === "hook_approval" || source === "updater";
}

function WorkbenchNotificationActions({ item, busyActionKey, onRunAction }) {
  var actions = Array.isArray(item && item.actions) ? item.actions.slice(0, 3) : [];
  if (!actions.length) return null;
  return (
    <span className="workbench-notif-item-actions" onClick={function (e) { e.stopPropagation(); }}>
      {actions.map(function (action) {
        var key = String(item.id) + ":" + String(action.id);
        var label = pluginLocalizedField(action, "label") || action.label || action.id;
        var toneCls = action.tone === "primary" ? " is-primary" : (action.tone === "danger" ? " is-danger" : "");
        return (
          <button
            key={action.id}
            type="button"
            className={"workbench-notif-action-btn" + toneCls}
            disabled={busyActionKey === key}
            onClick={function (event) {
              event.stopPropagation();
              if (onRunAction) onRunAction(item, action);
            }}
          >
            {label}
          </button>
        );
      })}
    </span>
  );
}

function WorkbenchNotificationCardFooter({ item, canNavigate, onMarkRead, onDismiss, t }) {
  var metaLabel = item.linkLabel || item.sourceLabel || item.projectName || t("notifications.title");
  var showMark = !item.read && !!onMarkRead;
  var showDismiss = Boolean(onDismiss && (item.packId || item.dismissible));
  return (
    <span className="workbench-notif-item-footer">
      <span className="workbench-notif-item-meta">{metaLabel}</span>
      <span className="workbench-notif-item-ops">
        {showMark ? (
          <button type="button" className="workbench-notif-quick-read" title={t("notifications.markRead", "Mark as read")} aria-label={t("notifications.markRead", "Mark as read")} onClick={function (event) { event.stopPropagation(); onMarkRead(item); }}>
            <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m5 13 4 4L19 7" /></svg>
          </button>
        ) : null}
        {showDismiss ? (
          <button type="button" className="workbench-notif-quick-read" title={t("notifications.dismiss", "Dismiss")} aria-label={t("notifications.dismiss", "Dismiss")} onClick={function (event) { event.stopPropagation(); onDismiss(item); }}>
            <WorkbenchIcon name="x" size={11} />
          </button>
        ) : null}
        {canNavigate ? (
          <span className="workbench-notif-item-jump" aria-hidden="true">
            {t("notifications.view")}
            <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>
          </span>
        ) : null}
      </span>
    </span>
  );
}

function wbNotifCardClass(item, canNavigate) {
  var sev = String(item && item.severity || "info");
  return "workbench-notif-item"
    + (item.read ? "" : " unread")
    + (canNavigate ? " navigable" : "")
    + (sev !== "info" ? " sev-" + sev : "");
}

function wbNotifCardMeta(item, t) {
  var canNavigate = wbNotifCanNavigate(item);
  var model = workbenchServices.model();
  var hasProg = typeof item.progress === "number" && Number.isFinite(item.progress);
  return {
    canNavigate: canNavigate,
    iconMeta: wbNotifIconMeta(item),
    relTime: model && model.formatRelativeTime ? model.formatRelativeTime(item.createdAt) : "",
    cardCls: wbNotifCardClass(item, canNavigate),
    ariaLabel: canNavigate ? t("notifications.open", { title: item.title }) : item.title,
    progressPct: hasProg ? Math.round(item.progress * 100) : null,
  };
}

function WorkbenchNotificationCard({ item, busyActionKey, onOpen, onMarkRead, onDismiss, onRunAction, t }) {
  var m = wbNotifCardMeta(item, t);

  function onCardKeyDown(event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    if (onOpen) onOpen(item);
  }

  return (
    <div role="button" tabIndex={0} className={m.cardCls} onClick={function () { if (onOpen) onOpen(item); }} onKeyDown={onCardKeyDown} aria-label={m.ariaLabel}>
      <span className={"workbench-notif-item-icon " + m.iconMeta.cls} aria-hidden="true">{m.iconMeta.svg}</span>
      <span className="workbench-notif-item-main">
        <span className="workbench-notif-item-top">
          <b>{item.title}</b>
          <span className="workbench-notif-item-top-right">
            <time>{m.relTime}</time>
            {!item.read ? <span className="workbench-notif-unread-dot" aria-hidden="true" /> : null}
          </span>
        </span>
        {item.body ? <span className="workbench-notif-item-body">{item.body}</span> : null}
        {m.progressPct != null ? (
          <span className="workbench-notif-progress" aria-label={m.progressPct + "%"}>
            <span className="workbench-notif-progress-bar" style={{ width: m.progressPct + "%" }} />
          </span>
        ) : null}
        <WorkbenchNotificationActions item={item} busyActionKey={busyActionKey} onRunAction={onRunAction} />
        <PluginSlot name="notification.card.extra" context={{ notification: item }} />
        <WorkbenchNotificationCardFooter item={item} canNavigate={m.canNavigate} onMarkRead={onMarkRead} onDismiss={onDismiss} t={t} />
      </span>
    </div>
  );
}

function WorkbenchNotificationList({ items, busyActionKey, onOpenItem, onMarkOneRead, onDismissItem, onRunAction, t }) {
  if (!items.length) {
    return (
      <div className="workbench-notif-empty">
        <span className="workbench-notif-empty-icon" aria-hidden="true"><WorkbenchBellIcon size={20} /></span>
        <strong>{t("notifications.empty")}</strong>
        <span>{t("notifications.emptyHint", "New mentions, updates, and task alerts will appear here")}</span>
      </div>
    );
  }
  var unreadItems = items.filter(function (item) { return !item.read; });
  var readItems = items.filter(function (item) { return !!item.read; });
  return (
    <>
      {unreadItems.length ? (
        <>
          <div className="workbench-notif-group-head">
            <span>{t("notifications.groupUnread", "Unread")}</span>
            <span>{unreadItems.length}</span>
          </div>
          {unreadItems.map(function (item) {
            return <WorkbenchNotificationCard key={item.id} item={item} busyActionKey={busyActionKey} onOpen={onOpenItem} onMarkRead={onMarkOneRead} onDismiss={onDismissItem} onRunAction={onRunAction} t={t} />;
          })}
        </>
      ) : null}
      {readItems.length ? (
        <>
          {unreadItems.length ? <div className="workbench-notif-group-head"><span>{t("notifications.groupEarlier", "Earlier")}</span></div> : null}
          {readItems.map(function (item) {
            return <WorkbenchNotificationCard key={item.id} item={item} busyActionKey={busyActionKey} onOpen={onOpenItem} onMarkRead={onMarkOneRead} onDismiss={onDismissItem} onRunAction={onRunAction} t={t} />;
          })}
        </>
      ) : null}
    </>
  );
}

function readNotificationTabs(t) {
  try {
    var svc = workbenchServices.notifications();
    if (svc && typeof svc.listCategories === "function") return svc.listCategories(t);
  } catch (error) {}
  return [
    { id: "all", label: t("notifications.tab.all") },
    { id: "mention", label: t("notifications.tab.mention") },
    { id: "comment", label: t("notifications.tab.comment") },
    { id: "system", label: t("notifications.tab.system") },
  ];
}

function WorkbenchNotificationPanelContent({ items, unreadCount, unreadByTab, unreadByCategory, tab, busy, busyActionKey, onTabChange, onMarkAllRead, onMarkOneRead, onDismissItem, onRunAction, onOpenItem, onSettings, t }) {
  var tabUnread = Object.assign({}, unreadByTab || {}, unreadByCategory || {});
  var tabs = readNotificationTabs(t);
  var statusLabel = unreadCount > 0
    ? t("notifications.unreadCount", { count: unreadCount > 99 ? "99+" : unreadCount }, "{count} unread")
    : t("notifications.allRead", "All caught up");

  return (
    <>
      <div className="workbench-notif-head">
        <div className="workbench-notif-head-left">
          <b>{t("notifications.title")}</b>
          <span className={"workbench-notif-status-chip" + (unreadCount > 0 ? "" : " is-zero")}>{statusLabel}</span>
        </div>
        <div className="workbench-notif-head-actions">
          <button type="button" className="workbench-notif-markread" disabled={busy || !unreadCount} onClick={onMarkAllRead}>
            <svg viewBox="0 0 24 24" width="13.5" height="13.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m18 6-11 11-5-5" /><path d="m22 10-7.5 7.5L13 16" /></svg>
            <span>{t("notifications.markAllRead")}</span>
          </button>
          <button type="button" className="workbench-notif-settings" onClick={onSettings} title={t("notifications.settings")} aria-label={t("notifications.settings")}>
            {NOTIF_GEAR_SVG}
          </button>
        </div>
      </div>
      <div className="workbench-notif-tabs-wrap">
        <PluginSlot name="notification.panel.header" context={{ tab: tab, unreadCount: unreadCount }} />
        <div className={"workbench-notif-tabs" + (tabs.length > 4 ? " has-extra-tabs" : "")} role="tablist">
          {tabs.map(function (entry) {
            var hasDot = entry.id !== "all" && Number(tabUnread[entry.id] || 0) > 0;
            return (
              <button key={entry.id} type="button" role="tab" aria-selected={tab === entry.id} className={"workbench-notif-tab" + (tab === entry.id ? " active" : "")} onClick={function () { onTabChange(entry.id); }}>
                <span>{entry.label}</span>
                {hasDot ? <span className="workbench-notif-tab-dot" aria-hidden="true" /> : null}
              </button>
            );
          })}
        </div>
      </div>
      <div className="workbench-notif-list">
        <WorkbenchNotificationList items={items} busyActionKey={busyActionKey} onOpenItem={onOpenItem} onMarkOneRead={onMarkOneRead} onDismissItem={onDismissItem} onRunAction={onRunAction} t={t} />
      </div>
    </>
  );
}

function useNotificationToastPulse(notifications, panelOpen) {
  var [pulse, setPulse] = useWbState({ title: "", ringKey: 0 });
  var seededRef = useWbRef(false);
  var seenIdsRef = useWbRef({});
  var timerRef = useWbRef(0);
  var items = notifications && Array.isArray(notifications.items) ? notifications.items : [];
  var unreadCount = Number(notifications && notifications.unreadCount || 0);
  var newestUnread = items.find(function (item) { return item && !item.read; }) || null;
  var newestId = newestUnread ? String(newestUnread.id || "") : "";
  var newestTitle = newestUnread ? String(newestUnread.title || "") : "";

  useWbEffect(function () {
    return function () { if (timerRef.current) clearTimeout(timerRef.current); };
  }, []);

  useWbEffect(function () {
    if (panelOpen || unreadCount <= 0) {
      if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = 0; }
      setPulse(function (cur) { return cur.title ? { title: "", ringKey: cur.ringKey } : cur; });
    }
  }, [panelOpen, unreadCount]);

  useWbEffect(function () {
    if (!seededRef.current) {
      if (items.length || unreadCount === 0) {
        items.forEach(function (item) { if (item && item.id) seenIdsRef.current[String(item.id)] = true; });
        seededRef.current = true;
      }
      return;
    }
    if (!newestId || seenIdsRef.current[newestId]) return;
    items.forEach(function (item) { if (item && item.id) seenIdsRef.current[String(item.id)] = true; });
    if (panelOpen || !newestTitle) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    setPulse(function (cur) { return { title: newestTitle, ringKey: cur.ringKey + 1 }; });
    timerRef.current = setTimeout(function () {
      timerRef.current = 0;
      setPulse(function (cur) { return { title: "", ringKey: cur.ringKey }; });
    }, 3200);
  }, [newestId, newestTitle, items.length, unreadCount, panelOpen]);

  return pulse;
}

function WorkbenchNotifDropletContent({ unreadCount, toastTitle, ringKey }) {
  var countLabel = unreadCount > 99 ? "99+" : String(unreadCount);
  var bellCls = "workbench-island-notif-bell" + (ringKey > 0 ? " is-ringing" : "");
  return (
    <>
      <span key={ringKey} className={bellCls}><WorkbenchBellIcon size={15} /></span>
      {toastTitle ? <span className="workbench-island-notif-toast-copy">{toastTitle}</span> : null}
      {unreadCount > 0 ? <span className="workbench-island-notif-count">{countLabel}</span> : null}
    </>
  );
}

function wbNotifDropletMeta(p) {
  var isToast = !!p.toastTitle;
  var stateCls = p.notifSplit ? " is-split" : " is-merged";
  var toastCls = isToast ? " is-live-toast" : "";
  var btnCls = "workbench-island-notif-btn" + (p.menuOpen ? " active" : "") + (p.notifSplit ? " is-split" : "") + toastCls;
  return {
    rootCls: "workbench-island-notif-sat" + stateCls + toastCls,
    rootStyle: p.ready ? { width: p.notifWidth + "px", marginRight: p.notifGap + "px" } : undefined,
    btnCls: btnCls,
    title: p.t("notifications.title"),
  };
}

function WorkbenchNotifDropletSatellite(p) {
  var m = wbNotifDropletMeta(p);
  return (
    <div className={m.rootCls} style={m.rootStyle}>
      <span className="workbench-island-sat-accent-ring" aria-hidden="true" />
      <div className="workbench-island-notif-body">
        <button
          type="button"
          data-tour="topbar_notifications"
          data-workbench-topbar-item="notifications"
          className={m.btnCls}
          aria-haspopup="dialog"
          aria-expanded={p.menuOpen}
          aria-label={m.title}
          title={m.title}
          onClick={p.onToggleMenu}
          onKeyDown={p.onKeyDown}
        >
          <WorkbenchNotifDropletContent unreadCount={p.unreadCount} toastTitle={p.toastTitle} ringKey={p.ringKey} />
        </button>
      </div>
      <div ref={p.notifMeasureRef} className="workbench-island-sat-sizer" aria-hidden="true">
        <div className="workbench-island-notif-sizer-row">
          <span className={m.btnCls}>
            <WorkbenchNotifDropletContent unreadCount={p.unreadCount} toastTitle={p.toastTitle} ringKey={0} />
          </span>
        </div>
      </div>
    </div>
  );
}

function WorkbenchNotifPopoverPortal({ menu, notifications, tab, busy, busyActionKey, onTabChange, onMarkAllRead, onMarkOneRead, onDismissItem, onRunAction, onOpenItem, onSettings, onClose, t }) {
  var items = notifications && Array.isArray(notifications.items) ? notifications.items : [];
  var unreadCount = Number(notifications && notifications.unreadCount || 0);
  var unreadByTab = notifications && notifications.unreadByTab || {};
  var unreadByCategory = notifications && notifications.unreadByCategory || {};

  return (
    <AnchoredPopoverPortal
      menu={menu}
      onClose={onClose}
      portalClassName="workbench-notif-popover-portal"
      dialogClassName="workbench-notif-popover workbench-island-notif-popover"
      ariaLabel={t("notifications.title")}
      defaultOriginX={192}
    >
      <WorkbenchNotificationPanelContent
        items={items}
        unreadCount={unreadCount}
        unreadByTab={unreadByTab}
        unreadByCategory={unreadByCategory}
        tab={tab}
        busy={busy}
        busyActionKey={busyActionKey}
        onTabChange={onTabChange}
        onMarkAllRead={onMarkAllRead}
        onMarkOneRead={onMarkOneRead}
        onDismissItem={onDismissItem}
        onRunAction={onRunAction}
        onOpenItem={onOpenItem}
        onSettings={onSettings}
        t={t}
      />
    </AnchoredPopoverPortal>
  );
}

function useIslandNotifController({ notifications, onReload, onOpenNotification, onSettings }) {
  var pop = useAnchoredPopover({ width: 384, align: "center", originPad: 18 });
  var [tab, setTab] = useWbState("all");
  var [busy, setBusy] = useWbState(false);
  var [busyActionKey, setBusyActionKey] = useWbState("");
  var pulse = useNotificationToastPulse(notifications, pop.isOpen);

  useWbEffect(function () {
    if (!pop.isOpen) return;
    if (onReload) onReload(tab, 80);
  }, [pop.isOpen, tab]);

  function toggle(event) {
    event.preventDefault();
    event.stopPropagation();
    if (pop.isOpen) { pop.close(); return; }
    pop.open(event.currentTarget);
  }

  function markRead(ids, markAll) {
    var model = workbenchServices.model();
    if (!model || typeof model.markNotificationsRead !== "function") return;
    setBusy(true);
    Promise.resolve(model.markNotificationsRead(ids, markAll))
      .then(function () { if (onReload) onReload(tab, 80); })
      .finally(function () { setBusy(false); });
  }

  function dismissItem(item) {
    if (!item || !item.id) return;
    workbenchServices.notifications().dismiss(item.id)
      .then(function () { if (onReload) onReload(tab, 80); })
      .catch(function () {});
  }

  function runAction(item, action) {
    if (!item || !action) return;
    var key = String(item.id) + ":" + String(action.id);
    setBusyActionKey(key);
    workbenchServices.notifications().invokeAction(item.id, action, {
      onAfter: function () { if (onReload) onReload(tab, 80); },
    }).then(function (res) {
      if (res && (res.kind === "navigate" || res.target)) pop.close();
    }).catch(function () {}).finally(function () { setBusyActionKey(""); });
  }

  function openItem(item) {
    if (!item) return;
    if (!item.read) markRead([item.id], false);
    if (onOpenNotification && onOpenNotification(item)) pop.close();
  }

  function openSettings() {
    pop.close();
    if (onSettings) onSettings();
  }

  return {
    menu: pop.menu,
    isOpen: pop.isOpen,
    tab: tab,
    busy: busy,
    busyActionKey: busyActionKey,
    toastTitle: pulse.title,
    ringKey: pulse.ringKey,
    setTab: setTab,
    toggle: toggle,
    close: pop.close,
    markAllRead: function () { markRead([], true); },
    markOneRead: function (item) { if (item && item.id) markRead([item.id], false); },
    dismissItem: dismissItem,
    runAction: runAction,
    openItem: openItem,
    openSettings: openSettings,
  };
}

export {
  WorkbenchNotificationPanelContent,
  WorkbenchNotifDropletSatellite,
  WorkbenchNotifPopoverPortal,
  useIslandNotifController,
};
