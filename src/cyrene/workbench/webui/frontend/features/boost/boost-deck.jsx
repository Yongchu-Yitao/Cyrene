/** Main-thread redesigned Boost Task Group card (turn-anchored, collapsible when historical). */

import { wbcT } from "../../workbench-chat.jsx"
import { WbcHoverMarquee } from "../chat/rail-model.jsx"
import { boostSlotUsage, useBoostGroups, useOpenBoostGroupIds } from "./boost-api.jsx"
import { insertBoostCardsIntoTimeline } from "./boost-timeline.mjs"

var { useMemo, useState } = React;

var DECK_ICONS = {
  bolt: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" />
    </svg>
  ),
  api: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polyline points="16 18 22 12 16 6" /><polyline points="8 6 2 12 8 18" />
    </svg>
  ),
  ui: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M3 10h18M9 10v10" />
    </svg>
  ),
  metrics: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 19V5M4 19h16M8 15v-3M12 15V8M16 15v-5" />
    </svg>
  ),
  verify: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m9 12 2 2 4-4" /><circle cx="12" cy="12" r="9" />
    </svg>
  ),
  general: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" />
    </svg>
  ),
  chevron: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m9 6 6 6-6 6" />
    </svg>
  ),
  chevronDown: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  ),
  splitPane: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M15 4v16" />
    </svg>
  ),
};

function formatDurationHuman(startIso, endIso) {
  var start = startIso ? Date.parse(startIso) : NaN;
  var end = endIso ? Date.parse(endIso) : Date.now();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return "";
  var secs = Math.max(1, Math.round((end - start) / 1000));
  if (secs < 60) return secs + "s";
  var mins = Math.floor(secs / 60);
  var rem = secs % 60;
  return mins + "m " + (rem < 10 ? "0" : "") + rem + "s";
}

function taskStatusText(status) {
  var keys = {
    starting: "boost.status.starting",
    stopping: "boost.status.stopping",
    running: "boost.status.running",
    queued: "boost.status.queued",
    waiting_deps: "boost.status.waiting",
    awaiting_user: "boost.status.awaiting",
    completed: "boost.status.completed",
    failed: "boost.status.failed",
    cancelled: "boost.status.cancelled",
  };
  return keys[status] ? wbcT(keys[status], status) : status;
}

function groupProgress(group) {
  var tasks = Array.isArray(group && group.tasks) ? group.tasks : [];
  var completed = 0;
  var running = 0;
  var waiting = 0;
  var failed = 0;
  tasks.forEach(function (t) {
    if (t.status === "completed") completed += 1;
    else if (t.status === "running" || t.status === "awaiting_user") running += 1;
    else if (t.status === "failed") failed += 1;
    else if (t.status === "waiting_deps" || t.status === "queued") waiting += 1;
  });
  var total = tasks.length;
  var pct = total > 0 ? Math.round((completed / total) * 100) : 0;
  if (group.status === "completed") pct = 100;
  return { total: total, completed: completed, running: running, waiting: waiting, failed: failed, pct: pct };
}

function groupMetaText(group, prog) {
  if (group.status === "completed") {
    var dur = formatDurationHuman(group.created_at, group.delivered_at || group.updated_at);
    var doneLabel = prog.total + " " + wbcT("boost.summaryDone", "项已完成");
    return dur ? doneLabel + " · " + dur : doneLabel;
  }
  var parts = [];
  if (prog.completed) parts.push(prog.completed + " " + wbcT("boost.summaryDone", "项已完成"));
  var usage = boostSlotUsage(group);
  if (usage) parts.push(wbcT("boost.slotsUsed", "子任务并发") + " " + usage);
  if (prog.waiting) parts.push(prog.waiting + " " + wbcT("boost.summaryWaiting", "项等待中"));
  if (prog.failed) parts.push(prog.failed + " " + wbcT("boost.summaryFailed", "项失败"));
  return parts.join(" · ") || (prog.total + " " + wbcT("boost.summaryTasks", "项任务"));
}

function BoostCardTaskRow({ task, onClick }) {
  var role = task.role || "general";
  var status = task.status || "queued";
  var agentLabel = task.executor_name && task.executor_id && task.executor_id !== "cyrene"
    ? task.executor_name
    : "";
  return (
    <button type="button" className="wbc-boost-card-row" onClick={onClick}>
      <span className={"wbc-boost-badge is-sm wbc-boost-role-" + role}>
        {DECK_ICONS[role] || DECK_ICONS.general}
      </span>
      <span className="wbc-boost-card-row-main">
        <WbcHoverMarquee text={task.name} className="wbc-boost-card-row-name" auto />
        {task.is_self_work ? (
          <span className="wbc-boost-card-self-tag">{wbcT("boost.selfShort", "亲自")}</span>
        ) : agentLabel ? (
          <span className="wbc-boost-card-self-tag">{agentLabel}</span>
        ) : null}
        {task.goal ? <span className="wbc-boost-card-row-goal" title={task.goal}>{task.goal}</span> : null}
      </span>
      <span className={"wbc-boost-card-row-state st-" + status}>
        {status === "running"
          ? <span className="wbc-boost-spinner" aria-hidden="true" />
          : <span className={"wbc-boost-dot st-" + status} aria-hidden="true" />}
        <span>{taskStatusText(status)}</span>
      </span>
      <span className="wbc-boost-card-row-arrow" aria-hidden="true">{DECK_ICONS.chevron}</span>
    </button>
  );
}

function BoostCardActionButtons({ status, isOpen, collapsible, collapsed, onToggleCollapse, onOpen }) {
  var label = status === "completed"
    ? wbcT("boost.continueAdjust", "继续调整")
    : (isOpen ? wbcT("boost.commandOpen", "指挥群已打开") : wbcT("boost.openCommand", "打开指挥群"));
  var toggleLabel = collapsed ? wbcT("common.expand", "展开") : wbcT("common.collapse", "收起");
  return (
    <div className="wbc-boost-header-actions" role="group">
      {collapsible ? (
        <button
          type="button"
          className={"wbc-boost-act-btn wbc-boost-card-toggle" + (collapsed ? "" : " is-expanded")}
          aria-label={toggleLabel}
          aria-expanded={!collapsed}
          title={toggleLabel}
          onClick={onToggleCollapse}
        >
          {DECK_ICONS.chevronDown}
        </button>
      ) : null}
      <button
        type="button"
        className={"wbc-boost-act-btn" + (isOpen ? " is-active" : "")}
        aria-label={label}
        aria-pressed={isOpen}
        title={label}
        onClick={onOpen}
      >
        {DECK_ICONS.splitPane}
      </button>
    </div>
  );
}

function BoostProgressBar({ status, prog }) {
  var isIndeterminate = status === "running" && prog.completed === 0;
  var barClass = "wbc-boost-progress-fill"
    + (status === "completed" ? " is-done" : "")
    + (prog.failed > 0 ? " is-failed" : "")
    + (isIndeterminate ? " is-indeterminate" : "");
  var widthPct = Math.max(prog.pct, prog.running > 0 ? 12 : 0) + "%";
  return (
    <div className="wbc-boost-progress-track" aria-hidden="true">
      <div className={barClass} style={isIndeterminate ? undefined : { width: widthPct }} />
    </div>
  );
}

function BoostCardBody({ group, prog, collapsed, onOpenTask }) {
  var tasks = Array.isArray(group && group.tasks) ? group.tasks : [];
  return (
    <div className={"wbc-boost-collapse" + (collapsed ? "" : " open")}>
      <div className="wbc-boost-collapse-inner wbc-boost-card-body">
        <BoostProgressBar status={group.status} prog={prog} />
        {tasks.length > 0 ? (
          <div className="wbc-boost-card-rows">
            {tasks.map(function (t) {
              return (
                <BoostCardTaskRow
                  key={t.task_key}
                  task={t}
                  onClick={function () { onOpenTask(group.group_id, t.task_key); }}
                />
              );
            })}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function useBoostCollapseState(status, isHistorical) {
  var isTerminal = status === "completed" || status === "cancelled";
  var collapsible = Boolean(isHistorical || isTerminal);
  var defaultCollapsed = Boolean(isHistorical && isTerminal);
  var [userExpanded, setUserExpanded] = useState(null);
  var collapsed = userExpanded === null ? defaultCollapsed : !userExpanded;
  return {
    collapsible: collapsible,
    collapsed: collapsed,
    toggle: function () { setUserExpanded(collapsed); },
  };
}

export function WbcBoostGroupCard({ group, isOpen, isHistorical, onOpenGroup, onOpenTask }) {
  var prog = groupProgress(group);
  var metaText = groupMetaText(group, prog);
  var fold = useBoostCollapseState(group.status, isHistorical);

  return (
    <section className={"wbc-boost-card" + (fold.collapsed ? " is-collapsed" : "")} aria-label={group.title}>
      <div className="wbc-boost-card-head">
        <div
          className={"wbc-boost-card-title" + (fold.collapsible ? " is-clickable" : "")}
          onClick={fold.collapsible ? fold.toggle : undefined}
        >
          <span className="wbc-boost-badge is-lg wbc-boost-role-commander" aria-hidden="true">
            {DECK_ICONS.bolt}
          </span>
          <div className="wbc-boost-card-heading">
            <div className="wbc-boost-card-name"><WbcHoverMarquee text={group.title} auto /></div>
            <div className="wbc-boost-card-meta">
              <span>{metaText}</span>
              {prog.total > 0 ? <span className="wbc-boost-card-ratio">{prog.completed + "/" + prog.total}</span> : null}
            </div>
          </div>
        </div>
        <BoostCardActionButtons
          status={group.status}
          isOpen={isOpen}
          collapsible={fold.collapsible}
          collapsed={fold.collapsed}
          onToggleCollapse={fold.toggle}
          onOpen={function () { onOpenGroup(group.group_id); }}
        />
      </div>
      <BoostCardBody group={group} prog={prog} collapsed={fold.collapsed} onOpenTask={onOpenTask} />
    </section>
  );
}

export function renderBoostTimelineItem(msg, sessionId, onOpenBoost, ThreadItem) {
  if (!msg || !msg.boostGroup) return null;
  var card = <WbcBoostInlineCard group={msg.boostGroup} sessionId={sessionId} isHistorical={msg.isHistorical} onOpenBoost={onOpenBoost} />;
  return ThreadItem ? <ThreadItem key={msg.id}>{card}</ThreadItem> : <React.Fragment key={msg.id}>{card}</React.Fragment>;
}

export function WbcBoostInlineCard({ group, sessionId, isHistorical, onOpenBoost }) {
  var openIds = useOpenBoostGroupIds();
  if (!group) return null;
  var isOpen = openIds.indexOf(String(group.group_id)) >= 0;
  function openRightPane(groupId, taskKey) {
    if (typeof onOpenBoost === "function") {
      onOpenBoost({ groupId: groupId, taskKey: taskKey || "", sessionId: sessionId });
    }
  }
  return (
    <div className="wbc-boost-inline-slot">
      <WbcBoostGroupCard
        group={group}
        isOpen={isOpen}
        isHistorical={Boolean(isHistorical)}
        onOpenGroup={function (gid) { openRightPane(gid, ""); }}
        onOpenTask={function (gid, taskKey) { openRightPane(gid, taskKey); }}
      />
    </div>
  );
}

export function useBoostTimeline(sessionId, items) {
  var boost = useBoostGroups(sessionId);
  return useMemo(function () {
    return insertBoostCardsIntoTimeline(items, boost.groups);
  }, [items, boost.groups]);
}

export function WbcBoostThreadDeck({ sessionId, onOpenBoost, activeBoostGroupId }) {
  var boost = useBoostGroups(sessionId);
  var openIds = useOpenBoostGroupIds();

  if (!boost.groups.length) return null;

  function openRightPane(groupId, taskKey) {
    if (typeof onOpenBoost === "function") {
      onOpenBoost({ groupId: groupId, taskKey: taskKey || "", sessionId: sessionId });
    }
  }

  return (
    <div className="wbc-boost-deck">
      <div className="wbc-boost-card-list">
        {boost.groups.map(function (group) {
          var isOpen = String(activeBoostGroupId || "") === String(group.group_id)
            || openIds.indexOf(String(group.group_id)) >= 0;
          return (
            <WbcBoostGroupCard
              key={group.group_id}
              group={group}
              isOpen={isOpen}
              onOpenGroup={function (gid) { openRightPane(gid, ""); }}
              onOpenTask={function (gid, taskKey) { openRightPane(gid, taskKey); }}
            />
          );
        })}
      </div>
    </div>
  );
}
