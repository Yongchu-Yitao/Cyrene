import { WBC_ICONS, WorkbenchChatModel, useWbcEffect, useWbcLayoutEffect, useWbcRef, useWbcState, wbcAgentColor, wbcAgentInitials, wbcErrorText, wbcFormatTime, wbcHighlightMentions, wbcRenderMarkdown, wbcSubagentStatusClass, wbcSubagentStatusText, wbcT } from "../../workbench-chat.jsx"

var SUB_UI_ICONS = {
  discussion: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
      <path d="M8 9h8M8 13h5" />
    </svg>
  ),
  execution: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
      <circle cx="9" cy="7" r="4" />
      <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
      <path d="M16 3.13a4 4 0 0 1 0 7.75" />
    </svg>
  ),
  chevronDown: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  ),
  chevronRight: (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m9 6 6 6-6 6" />
    </svg>
  ),
  splitPane: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="2.5" />
      <path d="M15 4v16" />
    </svg>
  ),
  sendUp: (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 19V5M5 12l7-7 7 7" />
    </svg>
  ),
};

function wbcSubagentIsWorking(status) {
  var key = String(status || "").trim().toLowerCase();
  return key === "running" || key === "resumed" || key === "waiting";
}

function wbcSubagentMsgTimestamp(msg) {
  return String((msg && (msg.createdAt || msg.timestamp)) || "");
}

function wbcSubagentSummaryModel(data) {
  var rounds = data && Array.isArray(data.rounds) ? data.rounds : [];
  var agents = data && Array.isArray(data.agents) ? data.agents : [];
  var allMessages = data && Array.isArray(data.messages) ? data.messages : [];
  var discussionId = String((data && data.discussionId) || "").trim();
  if (!discussionId) {
    var firstDiscAgent = agents.find(function (a) { return a && a.discussionId; });
    if (firstDiscAgent) discussionId = String(firstDiscAgent.discussionId || "").trim();
  }
  var explicitMode = String((data && data.mode) || "").trim().toLowerCase();
  var isDiscussion = explicitMode === "discussion"
    || Boolean(discussionId)
    || agents.some(function (a) {
      return a && (String(a.mode || "").toLowerCase() === "discussion"
        || String(a.role || "").toLowerCase() === "moderator"
        || String(a.role || "").toLowerCase() === "participant");
    });
  var activeCount = agents.filter(function (a) { return wbcSubagentIsWorking(a && a.status); }).length;
  var doneCount = Math.max(0, agents.length - activeCount);
  var pct = agents.length ? Math.round((doneCount / agents.length) * 100) : 0;
  var chatMessages = isDiscussion
    ? allMessages.filter(function (m) { return String((m && m.type) || "message") !== "result"; })
    : allMessages;
  if (isDiscussion && !chatMessages.length && allMessages.length) {
    chatMessages = allMessages;
  }
  var title = discussionId || (
    isDiscussion
      ? wbcT("workbenchChat.subagent.discussionTitle", "Subagent discussion")
      : wbcT("workbenchChat.subagent.executionTitle", "Parallel subagents")
  );
  return {
    rounds: rounds,
    agents: agents,
    messages: chatMessages,
    activeRoundId: String((data && data.activeRoundId) || ""),
    discussionId: discussionId,
    isDiscussion: isDiscussion,
    canSendMessage: Boolean(data && data.canSendMessage),
    activeCount: activeCount,
    doneCount: doneCount,
    pct: pct,
    title: title,
  };
}

function wbcCopySubagentPrompt(text) {
  var value = String(text || "");
  if (!value) return Promise.resolve(false);
  var desktopBridge = typeof window !== "undefined" ? window.cyrene : null;
  if (desktopBridge && typeof desktopBridge.writeClipboardText === "function") {
    try {
      return Promise.resolve(desktopBridge.writeClipboardText(value)).then(function (ok) { return ok !== false; });
    } catch (e) {}
  }
  var clip = typeof navigator !== "undefined" ? navigator.clipboard : null;
  if (clip && typeof clip.writeText === "function") {
    return clip.writeText(value).then(function () { return true; }).catch(function () { return false; });
  }
  return Promise.resolve(false);
}

function WbcSubagentAvatarStack({ agents, size, maxShow }) {
  var limit = maxShow || 4;
  var list = Array.isArray(agents) ? agents : [];
  var shown = list.slice(0, limit);
  var overflow = Math.max(0, list.length - limit);
  return (
    <span className={"wbc-sub-avatar-stack" + (size === "sm" ? " is-sm" : "")}>
      {shown.map(function (agent) {
        var name = agent.name || agent.id;
        return (
          <span
            key={agent.id}
            className="wbc-sub-avatar-pill"
            style={{ background: wbcAgentColor(agent.id) }}
            title={name}
          >
            {wbcAgentInitials(name)}
          </span>
        );
      })}
      {overflow > 0 ? (
        <span className="wbc-sub-avatar-pill is-more">{"+" + overflow}</span>
      ) : null}
    </span>
  );
}

/**
 * Main-thread Boost-inspired inline card for active or completed subagent runs.
 */
function WbcSubagentsInlineCard({ data, isOpen, onOpen }) {
  var model = wbcSubagentSummaryModel(data);
  var [userCollapsed, setUserCollapsed] = useWbcState(null);
  if (!model.agents.length) return null;

  var collapsed = userCollapsed === null ? false : Boolean(userCollapsed);
  var isDisc = model.isDiscussion;
  var activeCount = model.activeCount;
  var doneCount = model.doneCount;
  var agents = model.agents;

  var byId = {};
  agents.forEach(function (a) { byId[a.id] = a; });

  var metaText = isDisc
    ? (activeCount
      ? wbcT("workbenchChat.subagent.membersDiscussing", "{n} members discussing · jump in anytime", { n: agents.length })
      : wbcT("workbenchChat.subagent.membersEnded", "{n} members · discussion ended", { n: agents.length }))
    : (activeCount
      ? (doneCount
        ? wbcT("workbenchChat.subagent.execSummaryActive", "{done} done · {active} running", { done: doneCount, active: activeCount })
        : wbcT("workbenchChat.subagent.execSummaryRunning", "{active} running", { active: activeCount }))
      : wbcT("workbenchChat.subagent.execSummaryDone", "All {n} done", { n: agents.length }));

  var ratioText = isDisc
    ? wbcT("workbenchChat.subagent.messageCount", "{n} messages", { n: model.messages.length })
    : (doneCount + "/" + agents.length);

  var isIndeterminate = (isDisc && activeCount > 0) || (!isDisc && activeCount > 0 && doneCount === 0);
  var fillClass = "wbc-sub-progress-fill"
    + (activeCount === 0 ? " is-done" : "")
    + (isIndeterminate ? " is-indeterminate" : "");
  var fillStyle = isIndeterminate
    ? undefined
    : { width: (activeCount === 0 ? 100 : Math.max(model.pct, 14)) + "%" };

  function openSplit(agentId) {
    if (onOpen) onOpen({ agentId: agentId || "" });
  }

  function toggleCollapse(event) {
    if (event && event.stopPropagation) event.stopPropagation();
    setUserCollapsed(!collapsed);
  }

  var namesList = agents.slice(0, 3).map(function (a) { return a.name || a.id; }).join("、");
  var namesPreview = agents.length > 3
    ? wbcT("workbenchChat.subagent.membersPreviewMore", "{names} +{n}", { names: namesList, n: agents.length })
    : namesList;
  var channelMeta = model.discussionId
    ? ("#" + model.discussionId)
    : wbcT("workbenchChat.subagent.liveDiscussion", "Live discussion");

  var recentMessages = isDisc
    ? model.messages.filter(function (m) { return String((m && m.content) || "").trim(); }).slice(-2)
    : [];

  return (
    <div className="wbc-sub-inline-slot">
      <section className={"wbc-sub-card" + (collapsed ? " is-collapsed" : "")} aria-label={model.title}>
        <div className="wbc-sub-card-head">
          <div className="wbc-sub-card-title" onClick={toggleCollapse} role="button" tabIndex={0}
            onKeyDown={function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleCollapse(e); } }}>
            <span className="wbc-sub-badge-lg" aria-hidden="true">
              {isDisc ? SUB_UI_ICONS.discussion : SUB_UI_ICONS.execution}
            </span>
            <div className="wbc-sub-card-heading">
              <div className="wbc-sub-card-name">{model.title}</div>
              <div className="wbc-sub-card-meta">
                <span className="wbc-sub-card-meta-copy">{metaText}</span>
                <span className="wbc-sub-card-ratio">{ratioText}</span>
              </div>
            </div>
          </div>
          <div className="wbc-sub-header-actions" role="group">
            <button
              type="button"
              className={"wbc-sub-act-btn wbc-sub-card-toggle" + (collapsed ? "" : " is-expanded")}
              onClick={toggleCollapse}
              aria-expanded={!collapsed}
              title={collapsed ? wbcT("workbenchChat.subagent.expand", "Expand") : wbcT("workbenchChat.subagent.collapse", "Collapse")}
            >
              {SUB_UI_ICONS.chevronDown}
            </button>
            <button
              type="button"
              className={"wbc-sub-act-btn" + (isOpen ? " is-active" : "")}
              onClick={function () { openSplit(""); }}
              aria-pressed={Boolean(isOpen)}
              title={isOpen ? wbcT("workbenchChat.subagent.splitOpen", "Subagents split open") : wbcT("workbenchChat.subagent.openSplit", "Open in split")}
            >
              {SUB_UI_ICONS.splitPane}
            </button>
          </div>
        </div>

        {!collapsed ? (
          <div className="wbc-sub-card-body">
            <div className="wbc-sub-progress-track" aria-hidden="true">
              <div className={fillClass} style={fillStyle} />
            </div>
            <div className="wbc-sub-card-rows">
              {isDisc ? (
                <React.Fragment>
                  <button type="button" className="wbc-sub-card-row" onClick={function () { openSplit(""); }}>
                    <WbcSubagentAvatarStack agents={agents} size="sm" maxShow={5} />
                    <span className="wbc-sub-card-row-main">
                      <span className="wbc-sub-card-row-name">{namesPreview}</span>
                      <span className="wbc-sub-card-row-sub is-mono">{channelMeta}</span>
                    </span>
                    <span className={"wbc-sub-card-row-state " + (activeCount ? "st-running" : "st-done")}>
                      {activeCount
                        ? <span className="wbc-sub-spinner" aria-hidden="true" />
                        : <span className="wbc-sub-dot st-done" aria-hidden="true" />}
                      <span>{activeCount ? wbcT("workbenchChat.subagent.discussing", "Discussing") : wbcT("workbenchChat.subagent.discussionEnded", "Ended")}</span>
                    </span>
                    <span className="wbc-sub-card-row-arrow" aria-hidden="true">{SUB_UI_ICONS.chevronRight}</span>
                  </button>
                  {recentMessages.map(function (msg, idx) {
                    var isUser = String(msg.from || "") === "user";
                    var sender = isUser ? null : byId[msg.from];
                    var senderName = isUser ? wbcT("workbenchChat.subagent.you", "You") : ((sender && (sender.name || sender.id)) || msg.from);
                    var badgeBg = isUser ? "var(--wb-modal-soft)" : wbcAgentColor(msg.from);
                    var badgeFg = isUser ? "var(--wb-text)" : "#fff";
                    var ts = wbcSubagentMsgTimestamp(msg);
                    return (
                      <button
                        type="button"
                        key={msg.id || ("recent_" + idx)}
                        className="wbc-sub-card-row"
                        onClick={function () { openSplit(isUser ? "" : msg.from); }}
                      >
                        <span className="wbc-sub-row-badge" style={{ background: badgeBg, color: badgeFg }}>
                          {isUser ? wbcT("workbenchChat.subagent.you", "You").slice(0, 1) : wbcAgentInitials(senderName)}
                        </span>
                        <span className="wbc-sub-card-row-main">
                          <span className="wbc-sub-card-row-name">{senderName}</span>
                          <span className="wbc-sub-card-row-sub">{String(msg.content || "").replace(/\s+/g, " ").trim()}</span>
                        </span>
                        {ts ? <time className="wbc-sub-card-row-time">{wbcFormatTime(ts)}</time> : null}
                        <span className="wbc-sub-card-row-arrow" aria-hidden="true">{SUB_UI_ICONS.chevronRight}</span>
                      </button>
                    );
                  })}
                </React.Fragment>
              ) : (
                agents.map(function (agent) {
                  var running = wbcSubagentIsWorking(agent.status);
                  var statusCls = wbcSubagentStatusClass(agent.status);
                  var name = agent.name || agent.id;
                  var firstLine = String(agent.task || "").split("\n")[0].trim();
                  return (
                    <button
                      type="button"
                      key={agent.id}
                      className="wbc-sub-card-row"
                      onClick={function () { openSplit(agent.id); }}
                    >
                      <span className="wbc-sub-row-badge" style={{ background: wbcAgentColor(agent.id), color: "#fff" }}>
                        {wbcAgentInitials(name)}
                      </span>
                      <span className="wbc-sub-card-row-main">
                        <span className="wbc-sub-card-row-name is-mono">{name}</span>
                        {firstLine ? <span className="wbc-sub-card-row-sub">{firstLine}</span> : null}
                      </span>
                      <span className={"wbc-sub-card-row-state st-" + statusCls}>
                        {running
                          ? <span className="wbc-sub-spinner" aria-hidden="true" />
                          : <span className={"wbc-sub-dot st-" + statusCls} aria-hidden="true" />}
                        <span>{wbcSubagentStatusText(agent.status)}</span>
                      </span>
                      <span className="wbc-sub-card-row-arrow" aria-hidden="true">{SUB_UI_ICONS.chevronRight}</span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        ) : null}
      </section>
    </div>
  );
}

/**
 * Redesigned Subagents Split Pane:
 * - Adaptive layout: continuous round-free discussion room (with user participation
 *   reusing Cyrene's real floating .wbc-composer-box) vs parallel execution worker cards.
 * - Stacked overlapping avatars in header (toggles member filter strip).
 * - Member cards show full expandable Prompt (with copy); execution mode additionally
 *   shows Output ('产出'), while discussion mode omits Output.
 */
function WbcSubagentsTab({ data, loading, chatId, focusedAgentId, onSelectRound, onDataChange, onClose }) {
  var model = wbcSubagentSummaryModel(data);
  var rounds = model.rounds;
  var agents = model.agents;
  var messages = model.messages;
  var isDisc = model.isDiscussion;
  var activeCount = model.activeCount;
  var doneCount = model.doneCount;
  var activeRoundId = model.activeRoundId;

  var [paneTab, setPaneTab] = useWbcState(isDisc ? "stream" : "members");
  var [rosterOpen, setRosterOpen] = useWbcState(true);
  var [selectedAgentId, setSelectedAgentId] = useWbcState(String(focusedAgentId || ""));
  var [mentionTarget, setMentionTarget] = useWbcState("all");
  var [draft, setDraft] = useWbcState("");
  var [sending, setSending] = useWbcState(false);
  var [sendError, setSendError] = useWbcState("");
  var [expandedPrompts, setExpandedPrompts] = useWbcState({});
  var [expandedOutputs, setExpandedOutputs] = useWbcState({});
  var [copiedId, setCopiedId] = useWbcState("");
  var inputRef = useWbcRef(null);
  var copyTimerRef = useWbcRef(null);

  var modeKey = isDisc ? "discussion" : "execution";
  useWbcEffect(function () {
    setPaneTab(isDisc ? "stream" : "members");
  }, [modeKey, model.discussionId]);

  useWbcEffect(function () {
    var req = String(focusedAgentId || "").trim();
    if (!req) return;
    if (agents.some(function (a) { return a.id === req; })) {
      setSelectedAgentId(req);
      if (!isDisc) {
        setExpandedOutputs(function (prev) {
          return Object.assign({}, prev, { [req]: true });
        });
      }
    }
  }, [focusedAgentId]);

  var rosterKey = agents.map(function (a) { return a.id; }).join("|");
  useWbcEffect(function () {
    setSelectedAgentId(function (current) {
      if (!current) return "";
      return agents.some(function (a) { return a.id === current; }) ? current : "";
    });
    setMentionTarget(function (current) {
      if (!current || current === "all") return "all";
      return agents.some(function (a) { return a.id === current; }) ? current : "all";
    });
  }, [activeRoundId, rosterKey]);

  useWbcEffect(function () {
    return function () {
      if (copyTimerRef.current) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  function focusAgent(id) {
    setSelectedAgentId(function (current) { return current === id ? "" : id; });
  }

  function pickMention(targetId) {
    setMentionTarget(targetId || "all");
    if (inputRef.current && typeof inputRef.current.focus === "function") {
      inputRef.current.focus();
    }
  }

  function togglePrompt(id, event) {
    if (event && event.stopPropagation) event.stopPropagation();
    setExpandedPrompts(function (prev) {
      var next = Object.assign({}, prev);
      next[id] = !prev[id];
      return next;
    });
  }

  function toggleOutput(id, event) {
    if (event && event.stopPropagation) event.stopPropagation();
    setExpandedOutputs(function (prev) {
      var next = Object.assign({}, prev);
      next[id] = !prev[id];
      return next;
    });
  }

  function handleCopyPrompt(agent, event) {
    if (event && event.stopPropagation) event.stopPropagation();
    wbcCopySubagentPrompt(agent.task || "").then(function (ok) {
      if (!ok) return;
      setCopiedId(agent.id);
      if (copyTimerRef.current) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(function () { setCopiedId(""); }, 1500);
    });
  }

  function handleSend(event) {
    if (event && event.preventDefault) event.preventDefault();
    var text = String(draft || "").trim();
    if (!text || sending || !chatId || !model.canSendMessage) return;
    setSending(true);
    setSendError("");
    WorkbenchChatModel.sendSubagentMessage(chatId, {
      content: text,
      to: mentionTarget || "all",
      discussionId: model.discussionId || "",
    }, { toast: false })
      .then(function (payload) {
        setDraft("");
        if (payload && payload.subagents && typeof onDataChange === "function") {
          onDataChange(payload.subagents);
        }
      })
      .catch(function (err) {
        setSendError(wbcErrorText(err));
      })
      .finally(function () {
        setSending(false);
      });
  }

  function handleKeyDown(event) {
    if (event.nativeEvent && event.nativeEvent.isComposing) return;
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleSend(event);
    }
  }

  if (loading && !rounds.length && !agents.length) {
    return (
      <div className="wbc-subagent-page">
        <WbcSubagentPaneHeader model={model} loading={true} onClose={onClose} />
        <div className="wbc-subagent-empty">
          <span className="wbc-spinner" aria-hidden="true"></span>
          <p>{wbcT("workbenchChat.subagent.loading", "Loading subagents...")}</p>
        </div>
      </div>
    );
  }
  if (!rounds.length && !agents.length) {
    return (
      <div className="wbc-subagent-page">
        <WbcSubagentPaneHeader model={model} loading={false} onClose={onClose} />
        <div className="wbc-subagent-empty">
          <span className="wbc-subagent-empty-glyph" aria-hidden="true">⠿</span>
          <b>{wbcT("workbenchChat.subagent.emptyTitle", "No subagents in this chat")}</b>
          <p>{wbcT("workbenchChat.subagent.emptyBody", "When the main agent delegates work, subagents and their results will appear here.")}</p>
        </div>
      </div>
    );
  }

  var selectedAgent = agents.find(function (a) { return a.id === selectedAgentId; }) || null;
  var showDiscussionStream = isDisc && paneTab === "stream";

  return (
    <div className={"wbc-subagent-page" + (showDiscussionStream ? " has-composer" : "")}>
      <WbcSubagentPaneHeader
        model={model}
        loading={false}
        paneTab={paneTab}
        onChangeTab={setPaneTab}
        onToggleRoster={function () { setRosterOpen(function (v) { return !v; }); }}
        onClose={onClose}
      />

      {!isDisc && rounds.length > 1 ? (
        <label className="wbc-subagent-round">
          <span>{wbcT("workbenchChat.subagent.round", "Round")}</span>
          <select value={activeRoundId} onChange={function (event) { if (onSelectRound) onSelectRound(event.target.value); }}>
            {rounds.map(function (round, index) {
              return <option key={round.id} value={round.id}>{wbcT("workbenchChat.subagent.roundNumber", "Round {n}", { n: index + 1 })}</option>;
            })}
          </select>
        </label>
      ) : null}

      {rosterOpen ? (
        <div className="wbc-sub-roster-strip">
          <button
            type="button"
            className={"wbc-sub-roster-pill" + (!selectedAgentId ? " is-active" : "")}
            onClick={function () { setSelectedAgentId(""); }}
          >
            {wbcT("workbenchChat.subagent.allMembers", "All {n}", { n: agents.length })}
          </button>
          {agents.map(function (agent) {
            var statusCls = wbcSubagentStatusClass(agent.status);
            var active = selectedAgentId === agent.id;
            var name = agent.name || agent.id;
            return (
              <button
                key={agent.id}
                type="button"
                className={"wbc-sub-roster-pill" + (active ? " is-selected" : "")}
                onClick={function () { focusAgent(agent.id); }}
                title={name + " · " + wbcSubagentStatusText(agent.status)}
              >
                <span className={"wbc-sub-dot st-" + statusCls} aria-hidden="true" />
                <span>{name}</span>
                {agent.role === "moderator" ? (
                  <span className="wbc-sub-roster-role">{"·" + wbcT("workbenchChat.subagent.moderator", "Host")}</span>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}

      {!isDisc ? (
        <div className="wbc-sub-exec-banner">
          <span>
            {activeCount
              ? wbcT("workbenchChat.subagent.waitBannerActive", "Waiting for {n} remaining subagents before summarizing in main chat", { n: activeCount })
              : wbcT("workbenchChat.subagent.waitBannerDone", "All {n} subagents finished and summarized in main chat", { n: agents.length })}
          </span>
        </div>
      ) : null}

      {showDiscussionStream && selectedAgent ? (
        <WbcSubagentMemberSpotlight
          agent={selectedAgent}
          expanded={Boolean(expandedPrompts[selectedAgent.id])}
          canMention={model.canSendMessage}
          onTogglePrompt={function (e) { togglePrompt(selectedAgent.id, e); }}
          onMention={function () { pickMention(selectedAgent.id); }}
          onClose={function () { setSelectedAgentId(""); }}
        />
      ) : null}

      {showDiscussionStream ? (
        <WbcSubagentStream
          messages={messages}
          agents={agents}
          active={activeCount > 0}
          selectedId={selectedAgentId}
          hasComposer={Boolean(chatId && model.canSendMessage)}
          onSelectAgent={focusAgent}
        />
      ) : (
        <WbcSubagentMemberList
          agents={selectedAgentId ? agents.filter(function (a) { return a.id === selectedAgentId; }) : agents}
          isDiscussion={isDisc}
          expandedPrompts={expandedPrompts}
          expandedOutputs={expandedOutputs}
          copiedId={copiedId}
          onTogglePrompt={togglePrompt}
          onToggleOutput={toggleOutput}
          onCopyPrompt={handleCopyPrompt}
        />
      )}

      {showDiscussionStream ? (
        chatId && model.canSendMessage ? (
          <div className="wbc-composer wbc-sub-composer-wrap">
            <form className="wbc-composer-box wbc-sub-composer-box" onSubmit={handleSend}>
              <textarea
                ref={inputRef}
                rows={2}
                value={draft}
                onChange={function (e) { setDraft(e.target.value); if (sendError) setSendError(""); }}
                onKeyDown={handleKeyDown}
                placeholder={wbcT("workbenchChat.subagent.composerPlaceholder", "Join the discussion directly, press Enter to send…")}
                className="wbc-composer-textarea wbc-sub-composer-input"
                disabled={sending}
              />
              {sendError ? <div className="wbc-sub-composer-error">{sendError}</div> : null}
              <div className="wbc-composer-actions wbc-sub-composer-actions">
                <div className="wbc-sub-composer-targets">
                  <button
                    type="button"
                    className={"wbc-sub-target-pill" + (mentionTarget === "all" ? " is-active" : "")}
                    onClick={function () { pickMention("all"); }}
                  >
                    {wbcT("workbenchChat.subagent.mentionAll", "@all")}
                  </button>
                  {agents.map(function (agent) {
                    var name = agent.name || agent.id;
                    return (
                      <button
                        type="button"
                        key={agent.id}
                        className={"wbc-sub-target-pill" + (mentionTarget === agent.id ? " is-active" : "")}
                        onClick={function () { pickMention(agent.id); }}
                      >
                        {"@" + name}
                      </button>
                    );
                  })}
                </div>
                <button
                  type="submit"
                  className="wbc-send"
                  disabled={sending || !String(draft || "").trim()}
                  title={wbcT("workbenchChat.subagent.sendToDiscussion", "Send to discussion")}
                  aria-label={wbcT("workbenchChat.subagent.sendToDiscussion", "Send to discussion")}
                >
                  {SUB_UI_ICONS.sendUp}
                </button>
              </div>
            </form>
          </div>
        ) : (
          <div className="wbc-sub-readonly-note">
            {wbcT("workbenchChat.subagent.discussionReadOnly", "This discussion is archived. Send a message in the main chat to continue.")}
          </div>
        )
      ) : null}
    </div>
  );
}

function WbcSubagentPaneHeader({ model, loading, paneTab, onChangeTab, onToggleRoster, onClose }) {
  var isDisc = model.isDiscussion;
  var activeCount = model.activeCount;
  var agents = model.agents;
  var liveLabel = activeCount
    ? (isDisc
      ? wbcT("workbenchChat.subagent.discussing", "Discussing")
      : (model.doneCount + "/" + agents.length))
    : wbcT("workbenchChat.subagent.complete", "Complete");

  return (
    <header className="wbc-sub-pane-head">
      <div className="wbc-sub-pane-head-left">
        {agents.length > 0 ? (
          <button
            type="button"
            className="wbc-sub-stack-btn"
            onClick={onToggleRoster}
            title={wbcT("workbenchChat.subagent.toggleRoster", "Filter or view members")}
          >
            <WbcSubagentAvatarStack agents={agents} maxShow={4} />
          </button>
        ) : null}
        <strong className="wbc-sub-pane-title" title={model.title}>{model.title}</strong>
        {!loading && agents.length > 0 ? (
          <span className={"wbc-subagent-livepill " + (activeCount ? "live" : "idle")} role="status">
            <i aria-hidden="true"></i>
            {liveLabel}
          </span>
        ) : null}
      </div>
      <div className="wbc-sub-pane-head-right">
        {isDisc && agents.length > 0 && onChangeTab ? (
          <div className="wbc-sub-view-switch" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={paneTab === "stream"}
              className={"wbc-sub-view-tab" + (paneTab === "stream" ? " is-active" : "")}
              onClick={function () { onChangeTab("stream"); }}
            >
              {wbcT("workbenchChat.subagent.viewStream", "Chat")}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={paneTab === "members"}
              className={"wbc-sub-view-tab" + (paneTab === "members" ? " is-active" : "")}
              onClick={function () { onChangeTab("members"); }}
            >
              {wbcT("workbenchChat.subagent.viewMembers", "Members")}
            </button>
          </div>
        ) : null}
        {onClose ? (
          <button type="button" className="wbc-side-agent-split-close" onClick={onClose} aria-label={wbcT("workbenchChat.closeSubagents", "Close subagents")}>
            {WBC_ICONS.x}
          </button>
        ) : null}
      </div>
    </header>
  );
}

function WbcSubagentMemberSpotlight({ agent, expanded, canMention, onTogglePrompt, onMention, onClose }) {
  var name = agent.name || agent.id;
  var statusCls = wbcSubagentStatusClass(agent.status);
  return (
    <section className="wbc-sub-spotlight">
      <div className="wbc-sub-spotlight-head">
        <div className="wbc-sub-spotlight-id">
          <b>{name}</b>
          <span className="wbc-sub-handle">{"@" + agent.id}</span>
          <span className={"wbc-subagent-status " + statusCls}>{wbcSubagentStatusText(agent.status)}</span>
        </div>
        <div className="wbc-sub-spotlight-acts">
          {canMention ? (
            <button type="button" className="wbc-sub-spotlight-mention" onClick={onMention}>
              {wbcT("workbenchChat.subagent.mentionTarget", "Reply to")}
            </button>
          ) : null}
          <button type="button" className="wbc-subagent-spotlight-close" onClick={onClose} aria-label={wbcT("workbenchChat.subagent.close", "Close")}>×</button>
        </div>
      </div>
      {agent.task ? (
        <div className="wbc-sub-prompt-box">
          <div className="wbc-sub-box-head">
            <span className="wbc-sub-box-label">{wbcT("workbenchChat.subagent.prompt", "Prompt")}</span>
            <button type="button" className="wbc-sub-box-link" onClick={onTogglePrompt}>
              {expanded ? wbcT("workbenchChat.subagent.collapse", "Collapse") : wbcT("workbenchChat.subagent.expand", "Expand")}
            </button>
          </div>
          <div className={"wbc-sub-box-text" + (expanded ? "" : " is-clamp-2")}>{agent.task}</div>
        </div>
      ) : null}
    </section>
  );
}

function WbcSubagentMemberList({ agents, isDiscussion, expandedPrompts, expandedOutputs, copiedId, onTogglePrompt, onToggleOutput, onCopyPrompt }) {
  return (
    <div className="wbc-sub-members-list">
      {agents.map(function (agent) {
        var name = agent.name || agent.id;
        var statusCls = wbcSubagentStatusClass(agent.status);
        var color = wbcAgentColor(agent.id);
        var expP = Boolean(expandedPrompts[agent.id]);
        var expO = Boolean(expandedOutputs[agent.id]);
        var copied = copiedId === agent.id;
        var metrics = agent.metrics || {};
        var turns = Number(metrics.turns || 0);
        var toolCalls = Number(metrics.toolCalls || 0);
        var hasMetrics = turns > 0 || toolCalls > 0;
        return (
          <article key={agent.id} className="wbc-sub-member-card">
            <div className="wbc-sub-member-head">
              <div className="wbc-sub-member-identity">
                <span className="wbc-subagent-avatar sm" style={{ background: color }}>{wbcAgentInitials(name)}</span>
                <div className="wbc-sub-member-title">
                  <div className="wbc-sub-member-name-row">
                    <b>{name}</b>
                    {agent.id && agent.id !== name ? <span className="wbc-sub-handle">{"@" + agent.id}</span> : null}
                    {agent.role === "moderator" ? (
                      <span className="wbc-sub-role-badge">{wbcT("workbenchChat.subagent.moderator", "Host")}</span>
                    ) : null}
                  </div>
                  {hasMetrics ? (
                    <div className="wbc-sub-member-metrics">
                      {wbcT("workbenchChat.subagent.metrics", "{turns} turns · {tools} tools", { turns: turns, tools: toolCalls })}
                    </div>
                  ) : null}
                </div>
              </div>
              <span className={"wbc-subagent-status " + statusCls}>
                <span className={"wbc-sub-dot st-" + statusCls} aria-hidden="true" />
                {wbcSubagentStatusText(agent.status)}
              </span>
            </div>

            {agent.task ? (
              <div className="wbc-sub-prompt-box">
                <div className="wbc-sub-box-head">
                  <span className="wbc-sub-box-label">{wbcT("workbenchChat.subagent.prompt", "Prompt")}</span>
                  <div className="wbc-sub-box-actions">
                    <button type="button" className="wbc-sub-box-muted-btn" onClick={function (e) { onCopyPrompt(agent, e); }}>
                      {copied ? wbcT("workbenchChat.subagent.copied", "Copied") : wbcT("workbenchChat.subagent.copy", "Copy")}
                    </button>
                    <button type="button" className="wbc-sub-box-link" onClick={function (e) { onTogglePrompt(agent.id, e); }}>
                      {expP ? wbcT("workbenchChat.subagent.collapse", "Collapse") : wbcT("workbenchChat.subagent.expand", "Expand")}
                    </button>
                  </div>
                </div>
                <div className={"wbc-sub-box-text" + (expP ? "" : " is-clamp-3")}>{agent.task}</div>
              </div>
            ) : null}

            {!isDiscussion && agent.error ? (
              <div className="wbc-sub-error-box">{agent.error}</div>
            ) : null}

            {!isDiscussion && agent.result ? (
              <div className="wbc-sub-prompt-box">
                <div className="wbc-sub-box-head">
                  <span className="wbc-sub-box-label">{wbcT("workbenchChat.subagent.output", "Output")}</span>
                  <button type="button" className="wbc-sub-box-link" onClick={function (e) { onToggleOutput(agent.id, e); }}>
                    {expO ? wbcT("workbenchChat.subagent.collapse", "Collapse") : wbcT("workbenchChat.subagent.expand", "Expand")}
                  </button>
                </div>
                <div
                  className={"wbc-sub-output-md markdown" + (expO ? "" : " is-clamp-3")}
                  dangerouslySetInnerHTML={{ __html: wbcRenderMarkdown(agent.result) }}
                />
              </div>
            ) : null}
          </article>
        );
      })}
    </div>
  );
}

function WbcSubagentStream({ messages, agents, active, selectedId, hasComposer, onSelectAgent }) {
  var scrollRef = useWbcRef(null);
  var atBottomRef = useWbcRef(true);
  var initedRef = useWbcRef(false);

  function handleScroll() {
    var el = scrollRef.current;
    if (!el) return;
    atBottomRef.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 48;
  }

  useWbcLayoutEffect(function () {
    var el = scrollRef.current;
    if (!el) return;
    if (!initedRef.current) {
      initedRef.current = true;
      el.scrollTop = el.scrollHeight;
      atBottomRef.current = true;
      return;
    }
    if (atBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [messages.length]);

  var byId = {};
  var agentIds = [];
  agents.forEach(function (agent) {
    byId[agent.id] = agent;
    agentIds.push(agent.id);
  });

  if (!messages.length) {
    return (
      <div className={"wbc-subagent-stream is-empty" + (hasComposer ? " has-composer" : "")}>
        <div className="wbc-subagent-stream-empty">
          {active ? (
            <span className="wbc-subagent-typing">
              <i></i><i></i><i></i>
              {wbcT("workbenchChat.subagent.working", "Subagents are working…")}
            </span>
          ) : (
            wbcT("workbenchChat.subagent.noActivity", "No messages recorded for this round.")
          )}
        </div>
      </div>
    );
  }

  var rows = [];
  var prevFrom = null;
  var prevTs = null;
  for (var i = 0; i < messages.length; i++) {
    var msg = messages[i];
    var ts = wbcSubagentMsgTimestamp(msg);
    if (prevTs && ts) {
      try {
        if (new Date(ts) - new Date(prevTs) > 300000) {
          rows.push(<div className="wbc-subagent-timesep" key={"ts_" + i}><span>{wbcFormatTime(ts)}</span></div>);
          prevFrom = null;
        }
      } catch (e) {}
    }
    var senderObj = byId[msg.from] || null;
    var toObj = byId[msg.to] || null;
    rows.push(
      <WbcSubagentBubble
        key={msg.id || i}
        msg={msg}
        sender={senderObj}
        target={toObj}
        agentIds={agentIds}
        grouped={prevFrom === msg.from && msg.from && msg.from !== "user"}
        dimmed={Boolean(selectedId) && msg.from !== selectedId && msg.to !== selectedId}
        onSelectAgent={onSelectAgent}
      />
    );
    prevFrom = msg.from;
    prevTs = ts;
  }

  return (
    <div className={"wbc-subagent-stream" + (hasComposer ? " has-composer" : "")} ref={scrollRef} onScroll={handleScroll}>
      {rows}
    </div>
  );
}

function WbcSubagentBubble({ msg, sender, target, agentIds, grouped, dimmed, onSelectAgent }) {
  var from = String(msg.from || "");
  var to = String(msg.to || "");
  var ts = wbcSubagentMsgTimestamp(msg);
  var html = wbcHighlightMentions(wbcRenderMarkdown(msg.content || ""), agentIds);

  if (!from) {
    return <div className="wbc-subagent-syssep"><span dangerouslySetInnerHTML={{ __html: html }} /></div>;
  }

  if (from === "user") {
    var targetLabel = (!to || to === "all")
      ? wbcT("workbenchChat.subagent.mentionAll", "@all")
      : ("@" + ((target && (target.name || target.id)) || to));
    return (
      <article className={"wbc-subagent-msg is-user" + (dimmed ? " dimmed" : "")}>
        <div className="wbc-subagent-user-head">
          <span>{"→ " + targetLabel}</span>
          {ts ? <time>{wbcFormatTime(ts)}</time> : null}
          <b>{wbcT("workbenchChat.subagent.you", "You")}</b>
        </div>
        <div className="wbc-subagent-bubble is-user markdown" dangerouslySetInnerHTML={{ __html: html }} />
      </article>
    );
  }

  var name = (sender && (sender.name || sender.id)) || from;
  var color = wbcAgentColor(from);
  var isModerator = Boolean(sender && sender.role === "moderator");
  var routeLabel = "";
  if (to === "user") {
    routeLabel = wbcT("workbenchChat.subagent.replyToYou", "To you");
  } else if (to && to !== "all" && to !== "main") {
    routeLabel = "→ @" + ((target && (target.name || target.id)) || to);
  }

  return (
    <article className={"wbc-subagent-msg" + (grouped ? " grouped" : "") + (dimmed ? " dimmed" : "")} style={{ "--wb-agent-color": color }}>
      {grouped ? (
        <span className="wbc-subagent-avatar-spacer" aria-hidden="true"></span>
      ) : (
        <button
          type="button"
          className="wbc-subagent-avatar sm"
          style={{ background: color }}
          onClick={function () { if (onSelectAgent) onSelectAgent(from); }}
          title={name}
        >
          {wbcAgentInitials(name)}
        </button>
      )}
      <div className="wbc-subagent-msg-body">
        {grouped ? null : (
          <div className="wbc-subagent-msg-head">
            <b style={{ color: color }}>{name}</b>
            {isModerator ? <span className="wbc-sub-role-badge">{wbcT("workbenchChat.subagent.moderator", "Host")}</span> : null}
            {routeLabel ? <span className="wbc-sub-route-badge">{routeLabel}</span> : null}
            {ts ? <time>{wbcFormatTime(ts)}</time> : null}
          </div>
        )}
        <div className="wbc-subagent-bubble markdown" dangerouslySetInnerHTML={{ __html: html }} />
      </div>
    </article>
  );
}

export { WbcSubagentsInlineCard, WbcSubagentsTab, wbcSubagentSummaryModel }
