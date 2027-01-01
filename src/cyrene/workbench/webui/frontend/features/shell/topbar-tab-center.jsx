import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbDeliverResourceToChat } from "../session/activity.jsx"
import { loadChatFileIndex, peekChatFileIndex } from "../session/resources.jsx"
import { wbSessionStatusLabel, wbSessionActivityCopy, WorkbenchSessionStatusIcon } from "./topbar-session-view.jsx"
import { topbarSessionFileProps } from "../../shared/file-context-menu/surface-helpers.jsx"
import {
  collectImmediateTabCenterFiles,
  filterTabCenterSessions,
  formatTabCenterRelativeTime,
  selectRecentChatSessionsForFiles,
  tabCenterAttachmentSource,
  tabCenterCitationFile,
  tabCenterSessionBuckets,
} from "./tab-center-files.mjs"

var useTcEffect = React.useEffect;
var useTcState = React.useState;

function tcFileRoleLabel(role, t) {
  if (role === "open") return t("workbench.tabCenter.fileRoleOpen", "Open");
  if (role === "attachment") return t("workbench.tabCenter.fileRoleAttachment", "Attachment");
  return t("workbench.tabCenter.fileRoleOutput", "Output");
}

function tcPinIconSvg() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 17v5" />
      <path d="M5 17h14" />
      <path d="M17 3a1 1 0 0 1 1 1v4.6a2 2 0 0 0 .6 1.4l1.7 1.7A1 1 0 0 1 19.6 13H4.4a1 1 0 0 1-.7-1.7l1.7-1.7A2 2 0 0 0 6 8.2V4a1 1 0 0 1 1-1Z" />
    </svg>
  );
}

function tcFindPinnedFileResource(entry, pinnedResources) {
  if (!entry || !Array.isArray(pinnedResources)) return null;
  var path = String(entry.path || "");
  var url = String(entry.file && entry.file.url || "");
  var id = String(entry.file && entry.file.id || "");
  return pinnedResources.find(function (res) {
    if (!res || res.kind !== "file") return false;
    if (String(res.ownerSessionId || "") !== entry.ownerChatId) return false;
    var rFile = res.file || {};
    if (path && String(res.path || rFile.path || "") === path) return true;
    if (url && String(res.url || rFile.url || "") === url) return true;
    return Boolean(id && String(res.stableRef || rFile.id || "") === id);
  }) || null;
}

function tcFileDragResource(entry) {
  var owner = entry.ownerSession || {};
  var raw = entry.file || {};
  return {
    kind: "file",
    file: entry.file,
    name: entry.name,
    title: entry.name,
    path: entry.path,
    url: String(raw.url || ""),
    ownerSessionId: entry.ownerChatId,
    ownerProjectId: entry.ownerProjectId,
    ownerProjectName: String(owner.projectName || ""),
    stableRef: entry.path || String(raw.url || raw.id || entry.name),
  };
}

function tcSessionMetaText(item, activity, kindLabel, now, t) {
  var primary = kindLabel;
  if (item.kind === "chat") {
    var status = wbSessionStatusLabel(activity, t);
    var detail = wbSessionActivityCopy(activity, t);
    primary = detail && detail !== status ? status + " · " + detail : status;
  }
  var relTime = formatTabCenterRelativeTime(item.updatedAt, now, t);
  return [primary, item.projectName, relTime].filter(Boolean).join(" · ");
}

function useTabCenterRecentFiles(isOpen, centerTabs, pinnedResources, activeChatId, activeProjectId) {
  var [files, setFiles] = useTcState([]);
  var [loading, setLoading] = useTcState(false);

  useTcEffect(function () {
    if (!isOpen) return undefined;
    var cancelled = false;
    var immediate = collectImmediateTabCenterFiles(
      centerTabs, pinnedResources, activeChatId, activeProjectId, peekChatFileIndex
    );
    setFiles(immediate);
    var targets = selectRecentChatSessionsForFiles(centerTabs, activeChatId, activeProjectId, 6);
    var pending = targets.filter(function (session) { return !peekChatFileIndex(session.id); });
    if (!pending.length) {
      setLoading(false);
      return undefined;
    }
    setLoading(true);
    Promise.all(pending.map(function (session) {
      return loadChatFileIndex(session.id);
    })).then(function () {
      if (cancelled) return;
      setFiles(collectImmediateTabCenterFiles(centerTabs, pinnedResources, activeChatId, activeProjectId, peekChatFileIndex));
      setLoading(false);
    }).catch(function () {
      if (!cancelled) setLoading(false);
    });
    return function () { cancelled = true; };
  }, [isOpen, centerTabs, pinnedResources, activeChatId, activeProjectId]);

  return { files: files, loading: loading };
}

function tcSessionRowClass(phase, pinned, isActive) {
  var cls = "workbench-tc-row phase-" + phase;
  if (pinned) cls += " pinned";
  if (isActive) cls += " active";
  return cls;
}

function TabCenterSessionRowPin({ item, onToggle, t }) {
  if (!onToggle) return null;
  var label = item.pinned ? t("workbench.sessionMenu.unpin", "Unpin tab") : t("workbench.sessionMenu.pin", "Pin tab");
  return (
    <button
      type="button"
      className={"workbench-tc-icon-btn" + (item.pinned ? " active" : "")}
      title={label}
      aria-label={label}
      onClick={function (event) { event.stopPropagation(); onToggle(item); }}
    >
      {tcPinIconSvg()}
    </button>
  );
}

function TabCenterSessionRow(props) {
  var item = props.item;
  var t = props.t;
  var activity = item.activity || { phase: "idle" };
  var phase = String(activity.phase || "idle");
  var isActive = props.selectedTabKey === (item.kind + ":" + item.id);
  var kindLabel = props.topbarTabKindLabel(item);
  var metaText = tcSessionMetaText(item, activity, kindLabel, props.now, t);
  var dragLabel = t("workbench.sessionTab.drag", "Drag to split");
  var iconNode = item.kind === "chat"
    ? <WorkbenchSessionStatusIcon phase={phase} active={activity.isLive} />
    : props.renderKindIcon(item);

  return (
    <div
      className={tcSessionRowClass(phase, item.pinned, isActive)}
      data-kind={item.kind}
      draggable="true"
      onDragStart={function (event) { props.startTopbarTabDrag(event, item); }}
      onDragEnd={props.finishTopbarTabDrag}
      onDragOver={function (event) { props.previewPinnedTabReorder(event, item); }}
      onDragLeave={props.clearPinnedTabReorder}
      onDrop={function (event) {
        event.preventDefault();
        props.clearPinnedTabReorder(event);
        props.commitPinnedTabReorder(event, item);
      }}
      onContextMenu={function (event) { props.handleOpenSessionMenu(event, item, activity, false); }}
    >
      <button
        type="button"
        role="menuitem"
        className="workbench-tc-row-main"
        aria-label={kindLabel + ": " + item.title + " · " + dragLabel}
        title={dragLabel}
        onClick={function () {
          props.closeOverflowMenu();
          if (props.onOpenSession) props.onOpenSession(item);
        }}
      >
        <span className={"workbench-session-overflow-icon " + phase}>{iconNode}</span>
        <span className="workbench-session-overflow-copy">
          <span className="workbench-tc-title-line">
            <b title={item.title}>{item.title}</b>
            {item.pinned ? <span className="workbench-tc-pin-badge" aria-label={t("workbench.sessionMenu.pinned", "Pinned")}>{tcPinIconSvg()}</span> : null}
          </span>
          <small>{metaText}</small>
        </span>
      </button>
      <span className="workbench-tc-row-actions">
        <TabCenterSessionRowPin item={item} onToggle={props.onTogglePinnedSession} t={t} />
        <span className="workbench-session-overflow-drag-handle" aria-hidden="true" />
      </span>
    </div>
  );
}

function TabCenterSessionGroup(props) {
  if (!props.items.length) return null;
  return (
    <div className="workbench-tc-section" role="group" aria-label={props.label}>
      <div className={"workbench-tc-section-head" + (props.danger ? " is-danger" : "")}>
        <span>{props.label}</span>
        <small>{props.items.length}</small>
      </div>
      <div className="workbench-tc-list">
        {props.items.map(function (item) {
          return <TabCenterSessionRow key={item.kind + ":" + item.id} item={item} {...props.rowProps} />;
        })}
      </div>
    </div>
  );
}

function TabCenterFailedSection(props) {
  var t = props.t;
  var label = t("workbench.tabCenter.failedTasks", "Failed tasks");
  if (!props.items.length) return null;
  if (props.expandedDirectly) {
    return <TabCenterSessionGroup label={label} items={props.items} danger={true} rowProps={props.rowProps} />;
  }
  return (
    <div className="workbench-tc-failed-drawer" role="group" aria-label={label}>
      <button type="button" className="workbench-tc-failed-toggle" aria-expanded={props.expanded} onClick={props.onToggle}>
        <span className="workbench-tc-failed-label">
          <WorkbenchSessionStatusIcon phase="failed" active={false} />
          <span>{label}</span>
        </span>
        <span className="workbench-tc-failed-meta">
          <small>{props.items.length}</small>
          <svg className={"workbench-tc-chevron" + (props.expanded ? " is-open" : "")} viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
        </span>
      </button>
      {props.expanded ? (
        <div className="workbench-tc-list">
          {props.items.map(function (item) {
            return <TabCenterSessionRow key={item.kind + ":" + item.id} item={item} {...props.rowProps} />;
          })}
        </div>
      ) : null}
    </div>
  );
}

function TabCenterSessionSections(props) {
  var t = props.t;
  var buckets = tabCenterSessionBuckets(props.items, props.rowProps && props.rowProps.now);
  var total = buckets.urgent.length + buckets.failed.length + buckets.regular.length;
  if (!total) {
    return <div className="workbench-tc-empty">{t("workbench.tabCenter.emptyTabs", "No matching tabs")}</div>;
  }
  var regularLabel = props.sessionFilter === "pinned"
    ? t("workbench.tabCenter.pinnedSection", "Pinned tabs")
    : t("workbench.tabCenter.recentTabs", "Recent tabs");
  return (
    <div className="workbench-tc-sections">
      <TabCenterSessionGroup label={t("workbench.tabCenter.activeSection", "Active & needs attention")} items={buckets.urgent} rowProps={props.rowProps} />
      <TabCenterFailedSection items={buckets.failed} expandedDirectly={props.sessionFilter === "failed"} expanded={props.failedExpanded} onToggle={props.onToggleFailed} t={t} rowProps={props.rowProps} />
      <TabCenterSessionGroup label={regularLabel} items={buckets.regular} rowProps={props.rowProps} />
    </div>
  );
}

function TabCenterFileCard(props) {
  var entry = props.entry;
  var t = props.t;
  var relTime = formatTabCenterRelativeTime(entry.updatedAt, props.now, t);
  var ctxProps = topbarSessionFileProps(entry.file, entry.ownerSession, props.closeOverflowMenu, props.onOpenSessionResource);
  return (
    <div
      className="workbench-tc-file-card"
      draggable="true"
      onDragStart={function (event) { props.onStartFileDrag(event, entry); }}
      onDragEnd={props.finishTopbarTabDrag}
      {...ctxProps}
    >
      <button type="button" role="menuitem" className="workbench-tc-file-card-main" title={entry.path || entry.name} onClick={function () { props.onOpenFile(entry); }}>
        <span className="workbench-tc-file-card-top">
          <span className={"workbench-tc-ext-badge tone-" + entry.tone}>{entry.ext}</span>
          <small>{[tcFileRoleLabel(entry.role, t), relTime].filter(Boolean).join(" · ")}</small>
        </span>
        <b title={entry.name}>{entry.name}</b>
        <span className="workbench-tc-file-card-sub" title={entry.sessionTitle}>{entry.sessionTitle || entry.path}</span>
      </button>
      {props.canCite(entry) ? (
        <button
          type="button"
          className="workbench-tc-cite-btn"
          title={t("workbench.tabCenter.citeFile", "Add to current conversation")}
          onClick={function (event) { event.stopPropagation(); props.onCiteFile(entry); }}
        >
          + {t("workbench.tabCenter.citeShort", "Cite")}
        </button>
      ) : null}
    </div>
  );
}

function TabCenterFileStrip(props) {
  var t = props.t;
  var stripFiles = props.files.slice(0, 6);
  if (!stripFiles.length) return null;
  return (
    <div className="workbench-tc-section workbench-tc-file-strip-section" role="group" aria-label={t("workbench.tabCenter.recentFiles", "Recent related files")}>
      <div className="workbench-tc-section-head">
        <span>{t("workbench.tabCenter.recentFiles", "Recent related files")}</span>
        {props.totalCount > 0 ? (
          <button type="button" className="workbench-tc-link-btn" onClick={props.onViewAll}>
            {t("workbench.tabCenter.viewAllFiles", { count: props.totalCount }, "All {count}")} →
          </button>
        ) : null}
      </div>
      <div className="workbench-tc-file-strip">
        {stripFiles.map(function (entry) {
          return <TabCenterFileCard key={entry.key} entry={entry} {...props.fileActionProps} />;
        })}
      </div>
    </div>
  );
}

function TabCenterFileRow(props) {
  var entry = props.entry;
  var t = props.t;
  var relTime = formatTabCenterRelativeTime(entry.updatedAt, props.now, t);
  var pinnedRes = tcFindPinnedFileResource(entry, props.pinnedResources);
  var pinLabel = pinnedRes ? t("workbench.resourceShelf.remove", "Remove from topbar") : t("workbench.browserManager.pin", "Pin to topbar");
  var ctxProps = topbarSessionFileProps(entry.file, entry.ownerSession, props.closeOverflowMenu, props.onOpenSessionResource);
  return (
    <div
      className="workbench-tc-row workbench-tc-file-row"
      draggable="true"
      onDragStart={function (event) { props.onStartFileDrag(event, entry); }}
      onDragEnd={props.finishTopbarTabDrag}
      {...ctxProps}
    >
      <button type="button" role="menuitem" className="workbench-tc-row-main" title={entry.path || entry.name} onClick={function () { props.onOpenFile(entry); }}>
        <span className={"workbench-tc-ext-tile tone-" + entry.tone}>{entry.ext}</span>
        <span className="workbench-session-overflow-copy">
          <span className="workbench-tc-title-line">
            <b title={entry.name}>{entry.name}</b>
            <span className="workbench-tc-role-tag">{tcFileRoleLabel(entry.role, t)}</span>
          </span>
          <small>{[entry.sessionTitle || entry.path, relTime].filter(Boolean).join(" · ")}</small>
        </span>
      </button>
      <span className="workbench-tc-row-actions">
        {props.canCite(entry) ? (
          <button
            type="button"
            className="workbench-tc-cite-btn"
            title={t("workbench.tabCenter.citeFile", "Add to current conversation")}
            onClick={function (event) { event.stopPropagation(); props.onCiteFile(entry); }}
          >
            + {t("workbench.tabCenter.citeShort", "Cite")}
          </button>
        ) : null}
        {props.onTogglePinFile ? (
          <button
            type="button"
            className={"workbench-tc-icon-btn" + (pinnedRes ? " active" : "")}
            title={pinLabel}
            aria-label={pinLabel}
            onClick={function (event) { event.stopPropagation(); props.onTogglePinFile(entry, pinnedRes); }}
          >
            {tcPinIconSvg()}
          </button>
        ) : null}
      </span>
    </div>
  );
}

function TabCenterFileScopeBar({ scope, relatedCount, totalCount, onChange, t }) {
  return (
    <div className="workbench-tc-pills">
      {relatedCount > 0 ? (
        <button type="button" className={"workbench-tc-pill" + (scope === "related" ? " active" : "")} onClick={function () { onChange("related"); }}>
          <span>{t("workbench.tabCenter.scopeRelated", "Related")}</span>
          <small>{relatedCount}</small>
        </button>
      ) : null}
      <button type="button" className={"workbench-tc-pill" + (scope === "all" ? " active" : "")} onClick={function () { onChange("all"); }}>
        <span>{t("workbench.tabCenter.scopeAll", "All recent")}</span>
        <small>{totalCount}</small>
      </button>
    </div>
  );
}

function TabCenterFilesView(props) {
  var t = props.t;
  var related = props.files.filter(function (entry) { return entry.isCurrentRelated; });
  var scope = props.fileScope === "related" && related.length > 0 ? "related" : "all";
  var visibleFiles = scope === "related" ? related : props.files;
  var emptyCopy = props.loading
    ? t("workbench.tabCenter.loadingFiles", "Loading recent files…")
    : t("workbench.tabCenter.emptyFiles", "No recent related files yet");
  return (
    <div className="workbench-tc-sections">
      <TabCenterFileScopeBar scope={scope} relatedCount={related.length} totalCount={props.files.length} onChange={props.onChangeFileScope} t={t} />
      {visibleFiles.length ? (
        <div className="workbench-tc-list">
          {visibleFiles.map(function (entry) {
            return <TabCenterFileRow key={entry.key} entry={entry} pinnedResources={props.pinnedResources} onTogglePinFile={props.onTogglePinFile} {...props.fileActionProps} />;
          })}
        </div>
      ) : (
        <div className="workbench-tc-empty">{emptyCopy}</div>
      )}
    </div>
  );
}

function TabCenterTabsView(props) {
  var t = props.t;
  var allTabs = props.allTabs;
  var now = props.rowProps && props.rowProps.now;
  var buckets = tabCenterSessionBuckets(allTabs, now);
  var pinnedCount = allTabs.filter(function (item) { return Boolean(item && item.pinned); }).length;
  var filters = [
    { id: "all", label: t("workbench.tabCenter.filterAll", "All"), count: allTabs.length },
    { id: "active", label: t("workbench.tabCenter.filterActive", "Active"), count: buckets.urgent.length },
    { id: "pinned", label: t("workbench.tabCenter.filterPinned", "Pinned"), count: pinnedCount },
    { id: "failed", label: t("workbench.tabCenter.filterFailed", "Failed"), count: buckets.failed.length },
  ];
  return (
    <div className="workbench-tc-sections">
      <div className="workbench-tc-pills">
        {filters.map(function (f) {
          return (
            <button key={f.id} type="button" className={"workbench-tc-pill" + (props.sessionFilter === f.id ? " active" : "")} onClick={function () { props.onChangeFilter(f.id); }}>
              <span>{f.label}</span>
              <small>{f.count}</small>
            </button>
          );
        })}
      </div>
      <TabCenterSessionSections
        items={filterTabCenterSessions(allTabs, props.sessionFilter, now)}
        sessionFilter={props.sessionFilter}
        failedExpanded={props.failedExpanded}
        onToggleFailed={props.onToggleFailed}
        t={t}
        rowProps={props.rowProps}
      />
    </div>
  );
}

function tcOpenFileEntry(entry, props) {
  props.closeOverflowMenu();
  if (entry.sourceKind === "file-tab" && entry.sessionTab && props.onOpenSession) {
    props.onOpenSession(entry.sessionTab);
  } else if (entry.sourceKind === "pinned" && entry.pinnedResource && props.onOpenPinnedResource) {
    props.onOpenPinnedResource(entry.pinnedResource);
  } else if (entry.ownerSession && props.onOpenSessionResource) {
    props.onOpenSessionResource(entry.ownerSession, { type: "file", file: entry.file });
  }
}

async function tcCiteFileEntry(entry, props) {
  var targetChatId = String(props.activeChatId || entry.ownerChatId || "");
  if (!targetChatId) return;
  try {
    var file = await tabCenterCitationFile(
      entry,
      function (url) { return workbenchServices.api().fetch(url, { toast: false, timeout: 120000 }); },
      function (files) { return workbenchServices.chat().Model.uploadFiles(files); }
    );
    if (!wbDeliverResourceToChat(targetChatId, { kind: "file", file: file })) throw new Error("Draft unavailable");
    workbenchServices.feedback().showToast(props.t("workbench.resourceShelf.addedToChat", "Added to conversation input"), "success");
  } catch (error) {
    workbenchServices.feedback().showToast(props.t("workbench.tabCenter.citeFailed", "Could not add this file to the conversation"), "error");
  }
}

function WorkbenchTabCenterHeader(props) {
  var t = props.t;
  return (
    <div className="workbench-session-overflow-head workbench-tc-head">
      <b>{t("workbench.sessionOverflow.title", "Tab Center")}</b>
      <div className="workbench-tc-seg" role="tablist" aria-label={t("workbench.sessionOverflow.title", "Tab Center")}>
        <button type="button" role="tab" aria-selected={props.activeTab === "overview"} className={props.activeTab === "overview" ? "active" : ""} onClick={function () { props.onSelectTab("overview"); }}>
          {t("workbench.tabCenter.overview", "Overview")}
        </button>
        <button type="button" role="tab" aria-selected={props.activeTab === "tabs"} className={props.activeTab === "tabs" ? "active" : ""} onClick={function () { props.onSelectTab("tabs"); }}>
          {t("workbench.tabCenter.tabs", "Tabs")} <small>{props.tabCount}</small>
        </button>
        <button type="button" role="tab" aria-selected={props.activeTab === "files"} className={props.activeTab === "files" ? "active" : ""} onClick={function () { props.onSelectTab("files"); }}>
          {t("workbench.tabCenter.files", "Files")}{props.fileCount ? <small> {props.fileCount}</small> : null}
        </button>
      </div>
    </div>
  );
}

function tcBuildFileActionProps(props, now) {
  return {
    now: now,
    t: props.t,
    canCite: function (entry) { return Boolean(props.activeChatId || entry.ownerChatId); },
    onOpenFile: function (entry) { tcOpenFileEntry(entry, props); },
    onCiteFile: function (entry) { tcCiteFileEntry(entry, props); },
    onStartFileDrag: function (event, entry) {
      var api = workbenchServices.resources();
      if (api && api.setDrag) api.setDrag(event, { ...tcFileDragResource(entry), file: tabCenterAttachmentSource(entry) });
      document.documentElement.classList.add("wbc-tab-center-drag-active");
    },
    finishTopbarTabDrag: props.finishTopbarTabDrag,
    closeOverflowMenu: props.closeOverflowMenu,
    onOpenSessionResource: props.onOpenSessionResource,
  };
}

function WorkbenchTabCenterBody(props) {
  if (props.activeTab === "files") {
    return (
      <TabCenterFilesView
        files={props.files}
        loading={props.loading}
        fileScope={props.fileScope}
        onChangeFileScope={props.onChangeFileScope}
        pinnedResources={props.pinnedResources}
        onTogglePinFile={props.onTogglePinFile}
        fileActionProps={props.fileActionProps}
        t={props.t}
      />
    );
  }
  if (props.activeTab === "tabs") {
    return (
      <TabCenterTabsView
        allTabs={props.allTabs}
        sessionFilter={props.sessionFilter}
        onChangeFilter={props.onChangeFilter}
        failedExpanded={props.failedExpanded}
        onToggleFailed={props.onToggleFailed}
        rowProps={props.rowProps}
        t={props.t}
      />
    );
  }
  return (
    <div className="workbench-tc-sections">
      <TabCenterFileStrip
        files={props.stripFiles}
        totalCount={props.files.length}
        loading={props.loading}
        onViewAll={props.onViewAllFiles}
        fileActionProps={props.fileActionProps}
        t={props.t}
      />
      <TabCenterSessionSections
        items={props.allTabs}
        sessionFilter="all"
        failedExpanded={props.failedExpanded}
        onToggleFailed={props.onToggleFailed}
        rowProps={props.rowProps}
        t={props.t}
      />
    </div>
  );
}

function WorkbenchTabCenter(props) {
  var overflowMenu = props.overflowMenu;
  var t = props.t;
  var isOpen = Boolean(overflowMenu && !overflowMenu.closing);
  var [activeTab, setActiveTab] = useTcState("overview");
  var [sessionFilter, setSessionFilter] = useTcState("all");
  var [fileScope, setFileScope] = useTcState("related");
  var [failedExpanded, setFailedExpanded] = useTcState(false);

  useTcEffect(function () {
    if (!isOpen) return;
    setActiveTab("overview");
    setSessionFilter("all");
    setFileScope("related");
    setFailedExpanded(false);
  }, [isOpen]);

  var projectId = String(props.activeProject && props.activeProject.id || "");
  var fileState = useTabCenterRecentFiles(Boolean(overflowMenu), props.centerTabs, props.pinnedResources, props.activeChatId, projectId);

  if (!overflowMenu || typeof ReactDOM === "undefined") return null;

  var now = Date.now();
  var allTabs = Array.isArray(props.centerTabs) ? props.centerTabs : [];
  var files = fileState.files;
  var relatedFiles = files.filter(function (entry) { return entry.isCurrentRelated; });
  var closingCls = overflowMenu.closing ? " is-closing" : "";
  var menuStyle = { ...overflowMenu.portalTheme, left: overflowMenu.left, top: overflowMenu.top, maxHeight: overflowMenu.height };

  function togglePinFile(entry, pinnedRes) {
    if (pinnedRes && props.onUnpinResource) props.onUnpinResource(pinnedRes);
    else if (!pinnedRes && props.onPinResource) props.onPinResource(tcFileDragResource(entry));
  }
  function toggleFailed() { setFailedExpanded(function (v) { return !v; }); }

  return ReactDOM.createPortal((
    <div className={"workbench-session-menu-portal workbench-tab-center-portal" + closingCls} style={overflowMenu.portalTheme}>
      <div className="workbench-session-menu-scrim" onPointerDown={props.closeOverflowMenu} />
      <div
        className={"workbench-session-overflow-menu workbench-session-context-menu" + closingCls}
        role="menu"
        aria-label={t("workbench.sessionOverflow.title", "Tab Center")}
        style={menuStyle}
        onDragLeave={props.leaveTabCenterDragSurface}
      >
        <WorkbenchTabCenterHeader activeTab={activeTab} onSelectTab={setActiveTab} tabCount={allTabs.length} fileCount={files.length} t={t} />
        <div className="workbench-tc-body">
          <WorkbenchTabCenterBody
            activeTab={activeTab}
            allTabs={allTabs}
            files={files}
            stripFiles={relatedFiles.length ? relatedFiles : files}
            loading={fileState.loading}
            sessionFilter={sessionFilter}
            fileScope={fileScope}
            failedExpanded={failedExpanded}
            pinnedResources={props.pinnedResources}
            rowProps={Object.assign({}, props, { now: now })}
            fileActionProps={tcBuildFileActionProps(props, now)}
            onChangeFilter={setSessionFilter}
            onChangeFileScope={setFileScope}
            onToggleFailed={toggleFailed}
            onTogglePinFile={togglePinFile}
            onViewAllFiles={function () { setActiveTab("files"); }}
            t={t}
          />
        </div>
      </div>
    </div>
  ), document.body);
}

export { WorkbenchTabCenter }
