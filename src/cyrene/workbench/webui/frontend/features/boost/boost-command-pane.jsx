/** Simplified Boost Command Group pane (strictly aligned with approved cyrene-boost-design-mockup.html). */
import { wbcRenderMarkdown, wbcT } from "../../workbench-chat.jsx"
import { pathSurfaceContextProps } from "../../shared/file-context-menu/surface-helpers.jsx"
import {
  answerBoostApproval,
  boostSlotUsage,
  mergeBoostTask,
  reassignBoostTask,
  retryBoostTask,
  sendBoostGroupMessage,
  switchBoostCommander,
  useBoostGroup,
  useRegisterOpenBoostGroup,
  useWorkbenchExecutors,
} from "./boost-api.jsx"

var { useEffect, useRef, useState } = React;

var BOOST_ICONS = {
  bolt: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" />
    </svg>
  ),
  folder: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />
    </svg>
  ),
  spark: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m12 3 1.9 5.3L19 10l-5.1 1.7L12 17l-1.9-5.3L5 10l5.1-1.7L12 3Z" />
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
  shield: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3 5 6v6c0 5 3.5 8.5 7 9 3.5-.5 7-4 7-9V6l-7-3Z" />
    </svg>
  ),
  alert: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5h.01" />
    </svg>
  ),
  stop: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <rect x="6" y="6" width="12" height="12" rx="2" />
    </svg>
  ),
  close: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M18 6 6 18M6 6l12 12" />
    </svg>
  ),
  at: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" /><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-3.92 7.94" />
    </svg>
  ),
  chatOpen: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 4h6v6" /><path d="M10 14 20 4" /><path d="M20 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h5" />
    </svg>
  ),
  retry: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5" />
    </svg>
  ),
  send: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 19V5M6 11l6-6 6 6" />
    </svg>
  ),
  doc: (
    <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" /><path d="M14 3v5h5M9 13h6M9 17h4" />
    </svg>
  ),
  chevronDown: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  ),
};

function roleIcon(role, ownerKind) {
  if (role === "commander") {
    return ownerKind === "personal-assistant" ? BOOST_ICONS.spark : BOOST_ICONS.folder;
  }
  return BOOST_ICONS[role] || BOOST_ICONS.bolt;
}

function statusLabel(status) {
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

function formatClock(startIso, endIso) {
  var start = startIso ? Date.parse(startIso) : NaN;
  var end = endIso ? Date.parse(endIso) : Date.now();
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "";
  var secs = Math.max(0, Math.floor((end - start) / 1000));
  var mins = Math.floor(secs / 60);
  var rem = secs % 60;
  return (mins < 10 ? "0" : "") + mins + ":" + (rem < 10 ? "0" : "") + rem;
}

function useGroupClock(group) {
  var [nowTick, setNowTick] = useState(function () { return Date.now(); });
  var isRunning = Boolean(group && group.status === "running");
  useEffect(function () {
    if (!isRunning) return undefined;
    var tick = function () { if (!document.hidden) setNowTick(Date.now()); };
    var timer = setInterval(tick, 1000);
    document.addEventListener("visibilitychange", tick);
    return function () { clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
  }, [isRunning]);
  if (!group || !group.created_at) return "";
  var endIso = isRunning ? new Date(nowTick).toISOString() : (group.delivered_at || group.updated_at);
  return formatClock(group.created_at, endIso);
}

function resolveDepNames(deps, tasksByKey) {
  return deps.map(function (dep) {
    return (tasksByKey[dep] && tasksByKey[dep].name) || dep;
  });
}

function BoostDetailActions({ task, onMention, onOpenChat, onRetry, onClose }) {
  return (
    <div className="wbc-boost-header-actions is-compact" role="group">
      <button
        type="button"
        className="wbc-boost-act-btn is-sm is-accent"
        title={"@" + task.name}
        aria-label={"@" + task.name}
        onClick={function () { onMention(task); }}
      >
        {BOOST_ICONS.at}
      </button>
      {task.session_id && onOpenChat ? (
        <button
          type="button"
          className="wbc-boost-act-btn is-sm"
          title={wbcT("boost.openTaskSession", "查看会话")}
          aria-label={wbcT("boost.openTaskSession", "查看会话")}
          onClick={function () { onOpenChat(task.session_id); }}
        >
          {BOOST_ICONS.chatOpen}
        </button>
      ) : null}
      {task.status === "failed" || task.status === "cancelled" ? (
        <button
          type="button"
          className="wbc-boost-act-btn is-sm is-accent"
          title={wbcT("boost.retryTask", "重试")}
          aria-label={wbcT("boost.retryTask", "重试")}
          onClick={function () { onRetry(task.task_key); }}
        >
          {BOOST_ICONS.retry}
        </button>
      ) : null}
      <button
        type="button"
        className="wbc-boost-act-btn is-sm"
        title={wbcT("common.collapse", "收起")}
        aria-label={wbcT("common.collapse", "收起")}
        onClick={onClose}
      >
        {BOOST_ICONS.close}
      </button>
    </div>
  );
}

function taskOwnerLabel(task) {
  if (task.is_self_work) return wbcT("boost.selfOwned", "当前 Agent 亲自执行");
  return task.role === "ui" ? wbcT("boost.uiRoleOwner", "专职版面任务") : wbcT("boost.delegated", "独立助理任务");
}

function summarizeCommandGroup(group) {
  var tasks = Array.isArray(group && group.tasks) ? group.tasks : [];
  var completed = 0;
  var running = 0;
  var failed = 0;
  tasks.forEach(function (t) {
    if (t.status === "completed") completed += 1;
    else if (t.status === "running" || t.status === "awaiting_user") running += 1;
    else if (t.status === "failed") failed += 1;
  });
  var total = tasks.length;
  var pct = total > 0 ? Math.round((completed / total) * 100) : 0;
  if (group && group.status === "completed") pct = 100;
  return { total: total, completed: completed, running: running, failed: failed, pct: pct };
}

function commandGroupSubmeta(group, stats) {
  var parts = [];
  if (stats.total > 0) {
    parts.push(stats.completed + " / " + stats.total + " " + wbcT("boost.summaryDone", "项已完成"));
  }
  var usage = boostSlotUsage(group);
  if (usage) parts.push(wbcT("boost.slotsUsed", "子任务并发") + " " + usage);
  if (stats.failed > 0) {
    parts.push(stats.failed + " " + wbcT("boost.summaryFailed", "项失败"));
  }
  if (!parts.length && stats.total > 0) {
    parts.push(stats.total + " " + wbcT("boost.summaryTasks", "项任务"));
  }
  return parts;
}

function BoostMetaRow({ label, items, mono }) {
  if (!items.length) return null;
  return (
    <div className="wbc-boost-meta-row">
      <span className="wbc-boost-meta-label">{label}</span>
      <div className="wbc-boost-meta-chips">
        {items.map(function (item, idx) {
          return (
            <span key={idx + "-" + item} className={"wbc-boost-meta-chip" + (mono ? " mono" : "")} title={item}>
              {item}
            </span>
          );
        })}
      </div>
    </div>
  );
}

function BoostInlineDetail({ task, tasksByKey, executors, onMention, onOpenChat, onRetry, onReassign, onMerge, onClose }) {
  var [switching, setSwitching] = useState(false);
  var [merging, setMerging] = useState(false);
  if (!task) return null;
  var files = Array.isArray(task.files) ? task.files.filter(Boolean) : [];
  var deps = resolveDepNames(Array.isArray(task.depends_on) ? task.depends_on : [], tasksByKey);
  var inlineSingleFile = deps.length === 0 && files.length === 1;
  var availableExecutors = (Array.isArray(executors) ? executors : []).filter(function (ex) { return ex && ex.available !== false; });
  var currentExecutorId = String(task.executor_id || "cyrene");
  function handleAgentChange(e) {
    var nextId = String(e.target.value || "").trim();
    if (!nextId || nextId === currentExecutorId || !onReassign || switching) return;
    setSwitching(true);
    Promise.resolve(onReassign(task.task_key, nextId)).finally(function () { setSwitching(false); });
  }
  function handleMerge() {
    if (!onMerge || merging) return;
    setMerging(true);
    Promise.resolve(onMerge(task.task_key)).finally(function () { setMerging(false); });
  }
  return (
    <div className="wbc-boost-detail-box">
      <div className="wbc-boost-detail-head">
        <div className="wbc-boost-detail-title">
          <span className={"wbc-boost-badge is-md wbc-boost-role-" + (task.role || "general")}>{roleIcon(task.role)}</span>
          <strong>{task.name}</strong>
          <span className={"wbc-boost-status-chip st-" + (task.status || "queued")}>{statusLabel(task.status)}</span>
        </div>
        <BoostDetailActions task={task} onMention={onMention} onOpenChat={onOpenChat} onRetry={onRetry} onClose={onClose} />
      </div>
      {task.goal ? <div className="wbc-boost-detail-goal">{task.goal}</div> : null}
      <div className="wbc-boost-detail-meta">
        <div className="wbc-boost-meta-chips">
          {!task.is_self_work && availableExecutors.length > 1 ? (
            <label className="wbc-boost-agent-switch-wrap">
              <span className="wbc-boost-meta-label">{wbcT("workbenchChat.agent", "Agent")}</span>
              <select
                className="wbc-boost-agent-select"
                value={currentExecutorId}
                disabled={switching}
                aria-label={wbcT("boost.switchAgent", "切换 Agent")}
                onChange={handleAgentChange}
              >
                {availableExecutors.map(function (ex) {
                  return <option key={ex.executorId} value={ex.executorId}>{ex.displayName}</option>;
                })}
              </select>
            </label>
          ) : (
            <span className="wbc-boost-meta-chip">{task.executor_name || taskOwnerLabel(task)}</span>
          )}
          {task.merge_status === "pending_review" && onMerge ? (
            <button type="button" className="wbc-boost-btn is-sm primary" disabled={merging} onClick={handleMerge}>
              {wbcT("boost.mergeChanges", "合并改动")}
            </button>
          ) : null}
          {deps.length === 0 ? <span className="wbc-boost-meta-chip">{wbcT("boost.noDeps", "无依赖")}</span> : null}
          {inlineSingleFile ? <span className="wbc-boost-meta-chip mono" title={files[0]}>{files[0]}</span> : null}
        </div>
        <BoostMetaRow label={wbcT("boost.dependsOn", "依赖")} items={deps} mono={false} />
        {!inlineSingleFile ? <BoostMetaRow label={wbcT("boost.filesLabel", "文件")} items={files} mono={true} /> : null}
      </div>
    </div>
  );
}

function BoostRichBody({ text }) {
  var html = typeof wbcRenderMarkdown === "function" ? wbcRenderMarkdown(String(text || "")) : "";
  if (!html) return <div className="wbc-boost-msg-text">{text}</div>;
  return <div className="wbc-boost-md" dangerouslySetInnerHTML={{ __html: html }} />;
}

function BoostDispatchLead({ selfWork, delegatedCount, hasContract }) {
  if (!selfWork) {
    return (
      <div className="wbc-boost-dispatch-lead">
        {wbcT("boost.dispatchSplitPrefix", "拆分为 ") + delegatedCount + wbcT("boost.dispatchSplitSuffix", " 项任务并约定契约，并行推进：")}
      </div>
    );
  }
  var suffix = hasContract ? wbcT("boost.dispatchWithContract", "，按约定契约并行推进：") : wbcT("boost.dispatchParallel", "，并行推进以下任务：");
  return (
    <div className="wbc-boost-dispatch-lead">
      {wbcT("boost.dispatchSelfPrefix", "我亲自实现 ")}
      <strong>{selfWork.name}</strong>
      {suffix}
    </div>
  );
}

function BoostDispatchContractToggle({ contract }) {
  var [open, setOpen] = useState(false);
  if (!contract) return null;
  var label = open ? wbcT("boost.hideContract", "收起约定契约") : wbcT("boost.showContract", "查看约定契约");
  return (
    <div className="wbc-boost-contract-wrap">
      <button
        type="button"
        className={"wbc-boost-contract-toggle" + (open ? " is-open" : "")}
        aria-expanded={open}
        aria-label={label}
        title={label}
        onClick={function () { setOpen(!open); }}
      >
        <span className="wbc-boost-contract-label">
          {BOOST_ICONS.doc}
          <span>{label}</span>
        </span>
        <span className="wbc-boost-contract-chevron" aria-hidden="true">{BOOST_ICONS.chevronDown}</span>
      </button>
      <div className={"wbc-boost-collapse" + (open ? " open" : "")}>
        <div className="wbc-boost-collapse-inner">
          <div className="wbc-boost-subitem wbc-boost-contract-body"><BoostRichBody text={contract} /></div>
        </div>
      </div>
    </div>
  );
}

function BoostDispatchCard({ group, msg, tasksByKey, selectedKey, onSelectTask }) {
  var tasks = Array.isArray(group.tasks) ? group.tasks : [];
  var selfWork = tasks.find(function (t) { return t.is_self_work; }) || null;
  var delegated = tasks.filter(function (t) { return !t.is_self_work; });
  var contract = String(group.contract || "").trim();
  var timeText = formatClock(group.created_at, msg.created_at);
  return (
    <div className="wbc-boost-msg">
      <div className="wbc-boost-msg-head">
        <div className="wbc-boost-msg-head-left">
          <span className="wbc-boost-badge is-sm wbc-boost-role-commander">{roleIcon("commander", group.owner_kind)}</span>
          <span className="wbc-boost-sender">{msg.sender_name || msg.sender_key}</span>
          <span className="wbc-boost-tag">{wbcT("boost.dispatchTag", "派发任务组")}</span>
        </div>
        {timeText ? <span className="wbc-boost-msg-time">{timeText}</span> : null}
      </div>
      <div className="wbc-boost-surface-bubble">
        <BoostDispatchLead selfWork={selfWork} delegatedCount={delegated.length} hasContract={Boolean(contract)} />
        <div className="wbc-boost-dispatch-list">
          {delegated.map(function (t) {
            var deps = resolveDepNames(Array.isArray(t.depends_on) ? t.depends_on : [], tasksByKey);
            var isSelected = selectedKey === t.task_key;
            return (
              <button
                key={t.task_key}
                type="button"
                className={"wbc-boost-dispatch-item wbc-boost-role-" + (t.role || "general") + (isSelected ? " is-selected" : "")}
                onClick={function () { if (onSelectTask) onSelectTask(t.task_key); }}
              >
                <span className="wbc-boost-dispatch-item-top">
                  <span className="wbc-boost-dispatch-mention">
                    <span className="wbc-boost-dispatch-dot" aria-hidden="true" />
                    <span>{"@" + t.name}</span>
                  </span>
                  {deps.length > 0 ? (
                    <span className="wbc-boost-dispatch-dep" title={wbcT("boost.waitingDepsShort", "等待：") + deps.join(" + ")}>
                      {wbcT("boost.waitingDepsShort", "等待：") + deps.join(" + ")}
                    </span>
                  ) : null}
                </span>
                {(t.goal || t.brief) ? <span className="wbc-boost-dispatch-desc">{t.goal || t.brief}</span> : null}
              </button>
            );
          })}
        </div>
        <BoostDispatchContractToggle contract={contract} />
      </div>
    </div>
  );
}

function BoostPreviewControls({ device, setDevice, versions, safeIdx, setVerIndex }) {
  return (
    <div className="wbc-boost-preview-controls">
      <div className="wbc-boost-seg">
        <button type="button" className={device === "desktop" ? "on" : ""} onClick={function () { setDevice("desktop"); }}>{wbcT("boost.desktop", "桌面")}</button>
        <button type="button" className={device === "mobile" ? "on" : ""} onClick={function () { setDevice("mobile"); }}>{wbcT("boost.mobile", "手机")}</button>
      </div>
      {versions.length > 1 ? (
        <div className="wbc-boost-seg">
          {versions.map(function (v, idx) {
            return <button key={v.version} type="button" className={idx === safeIdx ? "on" : ""} onClick={function () { setVerIndex(idx); }}>{v.version}</button>;
          })}
        </div>
      ) : null}
    </div>
  );
}

function resolvePreviewPath(active, device) {
  if (!active) return "";
  return device === "mobile" ? (active.mobile || active.desktop || "") : (active.desktop || active.mobile || "");
}

function BoostPreviewStreamItem({ msg, preview, sender, onOpenFile, onSteerUi }) {
  var versions = Array.isArray(preview && preview.versions) ? preview.versions : [];
  var [verIndex, setVerIndex] = useState(Math.max(0, versions.length - 1));
  var [device, setDevice] = useState("mobile");
  var safeIdx = Math.min(verIndex, Math.max(0, versions.length - 1));
  var targetPath = resolvePreviewPath(versions[safeIdx], device);
  var fileName = targetPath ? String(targetPath).split("/").pop() : "";
  return (
    <div className="wbc-boost-msg">
      <div className="wbc-boost-msg-head">
        <div className="wbc-boost-msg-head-left">
          <span className="wbc-boost-badge is-sm wbc-boost-role-ui">{BOOST_ICONS.ui}</span>
          <span className="wbc-boost-sender">{sender}</span>
        </div>
        <BoostPreviewControls device={device} setDevice={setDevice} versions={versions} safeIdx={safeIdx} setVerIndex={setVerIndex} />
      </div>
      <div className="wbc-boost-surface-bubble">
        {msg.content ? <BoostRichBody text={msg.content} /> : null}
        <div className="wbc-boost-preview-foot" {...pathSurfaceContextProps(targetPath, { name: fileName, onPreview: onOpenFile ? function () { onOpenFile(targetPath); } : null })}>
          <span className="wbc-boost-preview-path mono">{fileName}</span>
          <div className="wbc-boost-preview-links">
            {targetPath && onOpenFile ? (
              <button type="button" className="wbc-boost-link" onClick={function () { onOpenFile(targetPath); }}>{wbcT("boost.openPreview", "打开预览")}</button>
            ) : null}
            <button type="button" className="wbc-boost-link" onClick={onSteerUi}>{"@" + sender + " " + wbcT("boost.tweakShort", "微调")}</button>
          </div>
        </div>
      </div>
    </div>
  );
}

function resolveApprovalOptions(pq) {
  var raw = Array.isArray(pq && pq.options) ? pq.options : [];
  var valid = raw.filter(function (o) { return o && o.id; });
  if (valid.length) {
    return valid.map(function (o, idx) {
      return {
        id: String(o.id),
        label: String(o.label || o.id),
        primary: o.decision === "allow" && (o.scope === "once" || idx === 0),
      };
    });
  }
  return [
    { id: "allow_once", label: wbcT("boost.approve", "批准"), primary: true },
    { id: "deny", label: wbcT("boost.deny", "拒绝并改方案"), primary: false },
  ];
}

function isApprovalStillActive(task, pq) {
  if (!pq || !pq.id || !task || task.status !== "awaiting_user") return false;
  var activePq = task.pending_question;
  return Boolean(activePq && String(activePq.id || "") === String(pq.id));
}

function BoostApprovalCard({ msg, task, groupId, onRefresh }) {
  var pq = (msg.metadata && msg.metadata.pending_question) || {};
  var [busy, setBusy] = useState(false);
  var [errText, setErrText] = useState("");
  var active = isApprovalStillActive(task, pq);
  var options = resolveApprovalOptions(pq);
  var bodyText = String(pq.text || msg.content || "").replace(/^(?:⚠️|⚠|📂|💡|🔐|🔒|🛡️|🛡)\s*/gm, "").replace(/`{3,}[^\n`]*\n([\s\S]*?)\n`{3,}/g, "$1").trim();

  function submitChoice(optionId) {
    if (busy) return;
    setBusy(true);
    setErrText("");
    answerBoostApproval(groupId, msg.sender_key, pq.id, optionId)
      .then(function () { if (onRefresh) onRefresh(); })
      .catch(function (err) { setErrText(String((err && err.message) || wbcT("boost.actionFailed", "操作失败"))); })
      .finally(function () { setBusy(false); });
  }

  return (
    <div className="wbc-boost-surface-bubble is-card">
      <div className="wbc-boost-card-alert-head">
        <span className="wbc-boost-badge is-sm wbc-boost-role-warn">{BOOST_ICONS.shield}</span>
        <span>{(msg.sender_name || msg.sender_key) + " · " + bodyText}</span>
      </div>
      {active ? (
        <div className="wbc-boost-inline-actions">
          {options.map(function (opt) {
            return (
              <button
                key={opt.id}
                type="button"
                className={"wbc-boost-btn " + (opt.primary ? "primary" : "soft")}
                disabled={busy}
                onClick={function () { submitChoice(opt.id); }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      ) : (
        <div className="wbc-boost-receipt">{wbcT("boost.approvalResolved", "已处理")}</div>
      )}
      {errText ? <div className="wbc-boost-receipt">{errText}</div> : null}
    </div>
  );
}

function BoostErrorCard({ msg, task, groupId, onRefresh, onOpenChat }) {
  var [busy, setBusy] = useState(false);
  var [errText, setErrText] = useState("");
  var canRetry = Boolean(msg.sender_key && task && (task.status === "failed" || task.status === "cancelled"));

  function handleRetry() {
    if (busy || !canRetry) return;
    setBusy(true);
    setErrText("");
    retryBoostTask(groupId, msg.sender_key)
      .then(function () { if (onRefresh) onRefresh(); })
      .catch(function (err) { setErrText(String((err && err.message) || wbcT("boost.actionFailed", "重试失败"))); })
      .finally(function () { setBusy(false); });
  }

  return (
    <div className="wbc-boost-surface-bubble is-error">
      <div className="wbc-boost-card-alert-head">
        <span className="wbc-boost-badge is-sm wbc-boost-role-err">{BOOST_ICONS.alert}</span>
        <span>{"「" + (msg.sender_name || msg.sender_key) + "」" + wbcT("boost.failedKeepOthers", "执行失败 · 其余产物已保留")}</span>
      </div>
      {msg.content ? <div className="wbc-boost-msg-text">{msg.content}</div> : null}
      <div className="wbc-boost-inline-actions">
        {canRetry ? (
          <button type="button" className="wbc-boost-btn primary" disabled={busy} onClick={handleRetry}>
            {wbcT("boost.retryOnlyThis", "仅重试此项")}
          </button>
        ) : null}
        {task && task.session_id && onOpenChat ? (
          <button type="button" className="wbc-boost-btn soft" onClick={function () { onOpenChat(task.session_id); }}>
            {wbcT("boost.openTaskSession", "查看会话")}
          </button>
        ) : null}
      </div>
      {errText ? <div className="wbc-boost-receipt">{errText}</div> : null}
    </div>
  );
}

function BoostUserMessage({ msg }) {
  var text = String(msg.content || "");
  var match = text.match(/^(@\S+)(\s+[\s\S]*)?$/);
  return (
    <div className="wbc-boost-msg is-user">
      <div className="wbc-boost-user-bubble">
        {match ? <><strong>{match[1]}</strong>{match[2] || ""}</> : text}
      </div>
      {msg.receipt_text ? <div className="wbc-boost-receipt">{msg.receipt_text}</div> : null}
    </div>
  );
}

function buildTargetTag(msg, tasksByKey) {
  var keys = Array.isArray(msg.target_keys) ? msg.target_keys : [];
  if (keys.indexOf("all") >= 0) return "@" + wbcT("boost.all", "全体");
  var names = keys
    .filter(function (k) { return k && k !== "commander"; })
    .map(function (k) { return "@" + ((tasksByKey[k] && tasksByKey[k].name) || k); });
  if (names.length) return names.join(" ");
  if (msg.msg_kind === "handoff") return wbcT("boost.handoffTag", "推进下游");
  return "";
}

function buildStreamEntries(messages) {
  var entries = [];
  var firstDispatchSeen = false;
  messages.forEach(function (msg) {
    if (msg.msg_kind === "answer" && msg.sender_kind !== "user" && entries.length) {
      var prev = entries[entries.length - 1];
      var targets = Array.isArray(msg.target_keys) ? msg.target_keys : [];
      if (prev.msg.msg_kind === "question" && targets.indexOf(prev.msg.sender_key) >= 0) {
        prev.answers.push(msg);
        return;
      }
    }
    var isInitial = msg.msg_kind === "dispatch" && !firstDispatchSeen;
    if (isInitial) firstDispatchSeen = true;
    entries.push({ msg: msg, isInitialDispatch: isInitial, answers: [] });
  });
  return entries;
}

function extractPreview(meta) {
  var preview = meta && meta.preview;
  return preview && Array.isArray(preview.versions) && preview.versions.length ? preview : null;
}

function BoostStandardStreamItem({ entry, group, tasksByKey, senderTask }) {
  var msg = entry.msg;
  var sender = msg.sender_name || msg.sender_key;
  var role = senderTask ? senderTask.role : (msg.sender_kind === "commander" ? "commander" : "general");
  var tag = buildTargetTag(msg, tasksByKey);
  var timeText = formatClock(group.created_at, msg.created_at);
  return (
    <div className="wbc-boost-msg">
      <div className="wbc-boost-msg-head">
        <div className="wbc-boost-msg-head-left">
          <span className={"wbc-boost-badge is-sm wbc-boost-role-" + role}>{roleIcon(role, group.owner_kind)}</span>
          <span className="wbc-boost-sender">{sender}</span>
          {tag ? <span className="wbc-boost-tag">{tag}</span> : null}
        </div>
        {timeText ? <span className="wbc-boost-msg-time">{timeText}</span> : null}
      </div>
      <div className="wbc-boost-surface-bubble">
        <BoostRichBody text={msg.content} />
        {entry.answers.map(function (ans) {
          return (
            <div key={ans.message_id} className="wbc-boost-subitem">
              <strong>{(ans.sender_name || ans.sender_key) + "："}</strong>
              <BoostRichBody text={ans.content} />
            </div>
          );
        })}
      </div>
      {msg.receipt_text ? <div className="wbc-boost-receipt">{msg.receipt_text}</div> : null}
    </div>
  );
}

function BoostStreamEntry({ entry, group, tasksByKey, selectedKey, onSelectTask, onRefresh, onOpenFile, onOpenChat, onPrefill }) {
  var msg = entry.msg;
  if (msg.sender_kind === "user") return <BoostUserMessage msg={msg} />;
  if (entry.isInitialDispatch) {
    return <BoostDispatchCard group={group} msg={msg} tasksByKey={tasksByKey} selectedKey={selectedKey} onSelectTask={onSelectTask} />;
  }
  var senderTask = tasksByKey[msg.sender_key] || null;
  var meta = msg.metadata || {};
  if (meta.needs_human_approval && meta.pending_question) {
    return <BoostApprovalCard msg={msg} task={senderTask} groupId={group.group_id} onRefresh={onRefresh} />;
  }
  if (msg.msg_kind === "error") {
    return <BoostErrorCard msg={msg} task={senderTask} groupId={group.group_id} onRefresh={onRefresh} onOpenChat={onOpenChat} />;
  }
  var preview = extractPreview(meta);
  if (preview) {
    var sender = msg.sender_name || msg.sender_key;
    return <BoostPreviewStreamItem msg={msg} preview={preview} sender={sender} onOpenFile={onOpenFile} onSteerUi={function () { onPrefill("@" + sender + " "); }} />;
  }
  return <BoostStandardStreamItem entry={entry} group={group} tasksByKey={tasksByKey} senderTask={senderTask} />;
}

function handleHorizontalWheel(event) {
  var el = event.currentTarget;
  if (!el || el.scrollWidth <= el.clientWidth) return;
  if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
    el.scrollLeft += event.deltaY;
    event.preventDefault();
  }
}

function BoostTaskPillStrip({ tasks, selectedKey, onSelect }) {
  var [expanded, setExpanded] = useState(false);
  var canExpand = tasks.length > 2;
  var toggleLabel = expanded ? wbcT("boost.collapseTasks", "收起任务列表") : wbcT("boost.expandTasks", "展开全部任务");
  return (
    <div className="wbc-boost-roster-bar">
      <div className={"wbc-boost-pill-viewport" + (expanded ? "" : " is-single")}>
        <div className={"wbc-boost-pill-row" + (expanded ? " is-wrapped" : "")} onWheel={expanded ? undefined : handleHorizontalWheel}>
          {tasks.map(function (t) {
            var active = selectedKey === t.task_key;
            return (
              <button
                key={t.task_key}
                type="button"
                className={"wbc-boost-task-pill wbc-boost-role-" + (t.role || "general") + (active ? " active" : "")}
                title={t.name}
                onClick={function () { onSelect(active ? "" : t.task_key); }}
              >
                {t.status === "running"
                  ? <span className="wbc-boost-spinner" aria-hidden="true" />
                  : <span className={"wbc-boost-dot st-" + (t.status || "queued")} aria-hidden="true" />}
                <span className="wbc-boost-task-pill-name">{t.name}</span>
              </button>
            );
          })}
        </div>
      </div>
      {canExpand ? (
        <button
          type="button"
          className={"wbc-boost-pill-expand" + (expanded ? " is-open" : "")}
          aria-expanded={expanded}
          aria-label={toggleLabel}
          title={toggleLabel}
          onClick={function () { setExpanded(!expanded); }}
        >
          <span>{tasks.length}</span>
          {BOOST_ICONS.chevronDown}
        </button>
      ) : null}
    </div>
  );
}

function BoostCommandComposer({ tasks, draft, setDraft, mentionOpen, setMentionOpen, busy, inputRef, onSubmit }) {
  function insertMention(text) {
    setDraft(function (prev) { return text + prev.replace(/^@\S+\s*/, ""); });
    setMentionOpen(false);
    if (inputRef && inputRef.current) inputRef.current.focus();
  }
  return (
    <div className="wbc-boost-composer-wrap">
      <div className={"wbc-boost-collapse" + (mentionOpen ? " open" : "")}>
        <div className="wbc-boost-collapse-inner">
          <div className="wbc-boost-mention-row">
            <button type="button" className="wbc-boost-btn is-sm primary" onClick={function () { insertMention("@" + wbcT("boost.all", "全体") + " "); }}>{"@" + wbcT("boost.all", "全体")}</button>
            {tasks.map(function (t) {
              return <button key={t.task_key} type="button" className="wbc-boost-btn is-sm soft" onClick={function () { insertMention("@" + t.name + " "); }}>{"@" + t.name}</button>;
            })}
          </div>
        </div>
      </div>
      <form className="wbc-boost-composer" onSubmit={onSubmit}>
        <button
          type="button"
          className={"wbc-boost-at-btn" + (mentionOpen ? " is-open" : "")}
          aria-expanded={mentionOpen}
          title={wbcT("boost.mentionTask", "点名任务")}
          aria-label={wbcT("boost.mentionTask", "点名任务")}
          onClick={function () { setMentionOpen(!mentionOpen); }}
        >
          {BOOST_ICONS.at}
        </button>
        <input
          ref={inputRef}
          type="text"
          value={draft}
          disabled={busy}
          placeholder={wbcT("boost.composerPlaceholderShort", "输入 @ 点名任务，或直接发话…")}
          onChange={function (e) {
            setDraft(e.target.value);
            if (e.target.value.endsWith("@")) setMentionOpen(true);
          }}
        />
        <button type="submit" className="wbc-boost-send" disabled={busy || !draft.trim()} title={wbcT("boost.send", "发送")} aria-label={wbcT("boost.send", "发送")}>
          {BOOST_ICONS.send}
        </button>
      </form>
    </div>
  );
}

function BoostPaneHeader({ group, stats, clockText, executors, onSwitchCommander, onClose }) {
  var [cmdBusy, setCmdBusy] = useState(false);
  var isRunning = group.status === "running";
  var subParts = commandGroupSubmeta(group, stats);
  var isIndeterminate = isRunning && stats.completed === 0;
  var barClass = "wbc-boost-progress-fill"
    + (group.status === "completed" ? " is-done" : "")
    + (stats.failed > 0 ? " is-failed" : "")
    + (isIndeterminate ? " is-indeterminate" : "");
  var widthPct = Math.max(stats.pct, stats.running > 0 ? 12 : 0) + "%";
  var availableExecutors = (Array.isArray(executors) ? executors : []).filter(function (ex) { return ex && ex.available !== false; });
  var currentCommander = String(group.commander_executor_id || "cyrene");
  function handleCommanderChange(e) {
    var nextId = String(e.target.value || "").trim();
    if (!nextId || nextId === currentCommander || !onSwitchCommander || cmdBusy) return;
    setCmdBusy(true);
    Promise.resolve(onSwitchCommander(nextId)).finally(function () { setCmdBusy(false); });
  }
  return (
    <div className="wbc-boost-pane-top">
      <header className="wbc-boost-pane-head">
        <div className="wbc-boost-pane-title">
          <span className="wbc-boost-badge wbc-boost-role-commander">{BOOST_ICONS.bolt}</span>
          <div className="wbc-boost-title-stack">
            <h3 title={group.title}>{group.title}</h3>
            <div className="wbc-boost-pane-submeta">{subParts.join(" · ")}</div>
          </div>
        </div>
        <div className="wbc-boost-pane-head-right">
          {availableExecutors.length > 1 && onSwitchCommander ? (
            <select
              className="wbc-boost-agent-select is-header"
              value={currentCommander}
              disabled={cmdBusy}
              title={wbcT("boost.switchCommander", "切换指挥 Agent")}
              aria-label={wbcT("boost.switchCommander", "切换指挥 Agent")}
              onChange={handleCommanderChange}
            >
              {availableExecutors.map(function (ex) {
                return <option key={ex.executorId} value={ex.executorId}>{ex.displayName}</option>;
              })}
            </select>
          ) : null}
          {clockText ? (
            <span className={"wbc-boost-time-badge" + (isRunning ? " is-running" : "")}>
              {isRunning ? <span className="wbc-boost-live-dot" aria-hidden="true" /> : null}
              <span>{clockText}</span>
            </span>
          ) : null}
          {onClose ? (
            <button type="button" className="wbc-boost-close-btn" title={wbcT("common.close", "收起")} aria-label={wbcT("common.close", "收起")} onClick={onClose}>
              {BOOST_ICONS.close}
            </button>
          ) : null}
        </div>
      </header>
      <div className="wbc-boost-progress-track wbc-boost-pane-progress" aria-hidden="true">
        <div className={barClass} style={isIndeterminate ? undefined : { width: widthPct }} />
      </div>
    </div>
  );
}

function BoostTopControls({ group, tasks, tasksByKey, executors, selectedKey, selectedTask, onSelect, onPrefill, onOpenChat, onRefresh }) {
  var constraintText = group.active_constraint && group.active_constraint.text;
  return (
    <div className="wbc-boost-top-controls">
      <BoostTaskPillStrip tasks={tasks} selectedKey={selectedKey} onSelect={onSelect} />
      <div className={"wbc-boost-collapse" + (selectedTask ? " open" : "")}>
        <div className="wbc-boost-collapse-inner">
          <BoostInlineDetail
            task={selectedTask}
            tasksByKey={tasksByKey}
            executors={executors}
            onMention={function (t) { onPrefill("@" + t.name + " "); }}
            onOpenChat={onOpenChat}
            onRetry={function (k) { retryBoostTask(group.group_id, k).then(onRefresh).catch(function () {}); }}
            onReassign={function (k, exId) { return reassignBoostTask(group.group_id, k, exId).then(onRefresh).catch(function () {}); }}
            onMerge={function (k) { return mergeBoostTask(group.group_id, k).then(onRefresh).catch(function () {}); }}
            onClose={function () { onSelect(""); }}
          />
        </div>
      </div>
      {constraintText ? <div className="wbc-boost-constraint-bar"><strong>{"@" + wbcT("boost.all", "全体")}</strong><span>{constraintText}</span></div> : null}
    </div>
  );
}

export function WbcBoostCommandPane({ group, initialTaskKey, embeddedInSplit, onClose, onRefresh, onOpenFile, onOpenChat }) {
  var [selectedKey, setSelectedKey] = useState(initialTaskKey || "");
  var [mentionOpen, setMentionOpen] = useState(false);
  var [draft, setDraft] = useState("");
  var [busy, setBusy] = useState(false);
  var executors = useWorkbenchExecutors();
  var inputRef = useRef(null);
  var streamRef = useRef(null);
  var prevCountRef = useRef(0);
  var clockText = useGroupClock(group);
  var entries = buildStreamEntries(Array.isArray(group && group.messages) ? group.messages : []);

  useEffect(function () {
    if (initialTaskKey !== undefined) setSelectedKey(initialTaskKey || "");
  }, [initialTaskKey]);

  useEffect(function () {
    var el = streamRef.current;
    var count = entries.length;
    if (!el || count <= prevCountRef.current) {
      prevCountRef.current = count;
      return;
    }
    var nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    if (prevCountRef.current === 0 || nearBottom) {
      el.scrollTop = el.scrollHeight;
    }
    prevCountRef.current = count;
  }, [entries.length]);

  if (!group) return null;
  var tasks = Array.isArray(group.tasks) ? group.tasks : [];
  var stats = summarizeCommandGroup(group);
  var tasksByKey = {};
  tasks.forEach(function (t) { tasksByKey[t.task_key] = t; });
  var selectedTask = selectedKey ? tasksByKey[selectedKey] || null : null;

  function prefillAndFocus(text) {
    setDraft(text);
    if (inputRef.current) inputRef.current.focus();
  }

  function handleSubmit(event) {
    event.preventDefault();
    var text = draft.trim();
    if (!text || busy) return;
    setBusy(true);
    sendBoostGroupMessage(group.group_id, text).then(function () {
      setDraft("");
      setMentionOpen(false);
      if (onRefresh) onRefresh();
    }).catch(function () {}).finally(function () { setBusy(false); });
  }

  return (
    <aside className={"wbc-boost-pane" + (embeddedInSplit ? " is-split" : "")} aria-label={wbcT("boost.commandGroup", "指挥群")}>
      <BoostPaneHeader
        group={group}
        stats={stats}
        clockText={clockText}
        executors={executors}
        onSwitchCommander={function (exId) { return switchBoostCommander(group.group_id, exId).then(onRefresh).catch(function () {}); }}
        onClose={onClose}
      />
      <BoostTopControls group={group} tasks={tasks} tasksByKey={tasksByKey} executors={executors} selectedKey={selectedKey} selectedTask={selectedTask} onSelect={setSelectedKey} onPrefill={prefillAndFocus} onOpenChat={onOpenChat} onRefresh={onRefresh} />
      <div ref={streamRef} className="wbc-boost-stream">
        {entries.map(function (entry) {
          return <BoostStreamEntry key={entry.msg.message_id} entry={entry} group={group} tasksByKey={tasksByKey} selectedKey={selectedKey} onSelectTask={setSelectedKey} onRefresh={onRefresh} onOpenFile={onOpenFile} onOpenChat={onOpenChat} onPrefill={prefillAndFocus} />;
        })}
      </div>
      <BoostCommandComposer tasks={tasks} draft={draft} setDraft={setDraft} mentionOpen={mentionOpen} setMentionOpen={setMentionOpen} busy={busy} inputRef={inputRef} onSubmit={handleSubmit} />
    </aside>
  );
}

export function WbcBoostSplitPane({ payload, onClose, onOpenFile, onOpenChat }) {
  var groupId = payload && payload.groupId ? String(payload.groupId) : "";
  var sessionId = payload && payload.sessionId ? String(payload.sessionId) : "";
  var taskKey = payload && payload.taskKey ? String(payload.taskKey) : "";
  useRegisterOpenBoostGroup(groupId);
  var state = useBoostGroup(groupId, sessionId);
  if (!state.group) {
    return (
      <div className="wbc-boost-split-empty">
        <span className="wbc-boost-spinner" aria-hidden="true" />
      </div>
    );
  }
  return (
    <WbcBoostCommandPane
      group={state.group}
      initialTaskKey={taskKey}
      embeddedInSplit={true}
      onClose={onClose}
      onRefresh={state.refresh}
      onOpenFile={onOpenFile}
      onOpenChat={onOpenChat}
    />
  );
}

export function renderBoostOrHomePaneCard(card, close, openContentFromPaneCard, HomeResultPane) {
  if (card.kind === "home-result") return <HomeResultPane key={card.id} result={card.payload} onClose={close} />;
  if (card.kind !== "boost") return null;
  return (
    <WbcBoostSplitPane
      key={card.id}
      payload={card.payload}
      onClose={close}
      onOpenFile={function (filePath) { openContentFromPaneCard(card, "file", { path: filePath, name: String(filePath).split("/").pop() }); }}
      onOpenChat={function (sid) { openContentFromPaneCard(card, "chat", sid); }}
    />
  );
}
