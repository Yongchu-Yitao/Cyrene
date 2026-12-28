import {
  FieldRow,
  PageDescription,
  SectionBlock,
  Toggle,
  readSettingsResponse,
  settingsFetch,
  showSettingsToast,
  useEffectSt,
  useRefSt,
  useStateSt,
  workbenchServices,
} from "./shared.jsx"
import { TaskList, displayName } from "./plugin-center-catalog.jsx"
import { AgentProposalDialog, AgentTab, agentId, installationId } from "./plugin-center-agents.jsx"

var ACTIVE_TASK_STATES = ["queued", "running", "cancelling"]
var TERMINAL_TASK_STATES = ["completed", "failed", "cancelled", "canceled", "interrupted"]
var EMPTY_STATE = { recommended: [], installed: [], tasks: [] }

function jsonRequest(path, init) {
  return settingsFetch(path, init).then(readSettingsResponse).then(function (payload) {
    if (payload && payload.ok === false) {
      throw new Error(String(payload.error || payload.detail || workbenchServices.i18n().t("settings.requestFailed")))
    }
    return payload
  })
}

function taskId(task) {
  return String(task && (task.id || task.task_id) || "")
}

function taskIsActive(task) {
  return ACTIVE_TASK_STATES.indexOf(String(task && task.status || "")) >= 0
}

function taskIsTerminal(task) {
  return TERMINAL_TASK_STATES.indexOf(String(task && task.status || "")) >= 0
}

function errorText(value) {
  if (!value) return ""
  if (typeof value === "string") return value
  if (value.message || value.detail || value.error) return String(value.message || value.detail || value.error)
  try { return JSON.stringify(value) } catch (_error) { return String(value) }
}

function emitAgentsChanged() {
  try { window.dispatchEvent(new Event("cyrene:agents-changed")) } catch (_error) {}
}

function mergedTasks(list, activeTask) {
  var tasks = Array.isArray(list) ? list.slice() : []
  var selectedId = taskId(activeTask)
  if (!selectedId) return tasks
  var found = false
  tasks = tasks.map(function (item) {
    if (taskId(item) !== selectedId) return item
    found = true
    return activeTask
  })
  if (!found) tasks.unshift(activeTask)
  return tasks
}

function ExternalAgentsPanel({
  t,
  config = {},
  setConfig,
  configLoading = false,
  pluginModules = [],
  initialAgentId = "",
  initialAgentRequest = 0,
}) {
  var hasBoost = Array.isArray(pluginModules) && pluginModules.indexOf("boost") >= 0
  var [listing, setListing] = useStateSt(EMPTY_STATE)
  var [loading, setLoading] = useStateSt(true)
  var [busy, setBusy] = useStateSt("")
  var [savingToggle, setSavingToggle] = useStateSt("")
  var [notice, setNotice] = useStateSt("")
  var [noticeKind, setNoticeKind] = useStateSt("info")
  var [task, setTask] = useStateSt(null)
  var [expandedId, setExpandedId] = useStateSt("")
  var [proposalOpen, setProposalOpen] = useStateSt(false)
  var loadSequenceRef = useRefSt(0)
  var loadAbortRef = useRefSt(null)
  var finishedTasksRef = useRefSt({})

  function notify(message, level) {
    setNotice(message || "")
    setNoticeKind(level || "info")
    if (message && (level === "success" || level === "error")) {
      showSettingsToast(message, level)
    }
  }

  function loadAgents() {
    var loadId = ++loadSequenceRef.current
    if (loadAbortRef.current) loadAbortRef.current.abort()
    var controller = new AbortController()
    loadAbortRef.current = controller
    setLoading(true)
    return jsonRequest("/api/plugin-center/agent", { signal: controller.signal }).then(function (payload) {
      if (loadSequenceRef.current !== loadId) return payload
      var nextRecommended = Array.isArray(payload.recommended) ? payload.recommended : []
      var nextInstalled = Array.isArray(payload.installed) ? payload.installed : []
      var nextTasks = Array.isArray(payload.tasks) ? payload.tasks : []
      setListing({ recommended: nextRecommended, installed: nextInstalled, tasks: nextTasks })
      var running = nextTasks.filter(taskIsActive).sort(function (left, right) {
        return String(right.created_at || "").localeCompare(String(left.created_at || ""))
      })[0]
      if (running) setTask(running)
      setLoading(false)
      return payload
    }).catch(function (error) {
      if (loadSequenceRef.current === loadId && !(error && error.name === "AbortError")) {
        setLoading(false)
        notify(error && error.message || String(error), "error")
      }
      if (!(error && error.name === "AbortError")) throw error
      return null
    }).finally(function () {
      if (loadAbortRef.current === controller) loadAbortRef.current = null
    })
  }

  useEffectSt(function () {
    loadAgents().catch(function () {})
    return function () {
      if (loadAbortRef.current) loadAbortRef.current.abort()
    }
  }, [])

  useEffectSt(function () {
    var target = String(initialAgentId || "").trim()
    if (!target) return
    var installed = Array.isArray(listing.installed) ? listing.installed : []
    var match = installed.find(function (item) {
      return installationId(item) === target || agentId(item) === target
    })
    if (match) {
      setExpandedId(installationId(match) || agentId(match))
      return
    }
    var recommended = Array.isArray(listing.recommended) ? listing.recommended : []
    var recMatch = recommended.find(function (item) {
      return installationId(item) === target || agentId(item) === target
    })
    if (recMatch) {
      setExpandedId(installationId(recMatch) || agentId(recMatch))
    }
  }, [initialAgentId, initialAgentRequest, listing.installed.length, listing.recommended.length])

  function finishTask(nextTask) {
    var id = taskId(nextTask)
    if (!id || finishedTasksRef.current[id]) return
    finishedTasksRef.current[id] = true
    var status = String(nextTask.status || "")
    if (status === "completed") {
      loadAgents().then(function () {
        emitAgentsChanged()
        notify(t("settings.externalAgentInstallComplete", "External Agent installed."), "success")
      }).catch(function (error) {
        notify(error && error.message || String(error), "error")
      })
    } else if (status === "cancelled" || status === "canceled") {
      loadAgents().catch(function () {})
      notify(t("settings.pluginCenterInstallCancelled", "Installation cancelled."), "info")
    } else {
      loadAgents().catch(function () {})
      notify(errorText(nextTask.error) || String(nextTask.message || t("settings.pluginCenterInstallFailed", "Installation failed.")), "error")
    }
  }

  var activeTaskId = taskId(task)
  var activeTaskStatus = String(task && task.status || "")
  useEffectSt(function () {
    if (!activeTaskId || !taskIsActive(task)) return undefined
    var stopped = false
    var timer = null
    var controller = null
    function poll() {
      controller = new AbortController()
      jsonRequest("/api/plugin-center/agent/tasks/" + encodeURIComponent(activeTaskId), { signal: controller.signal }).then(function (payload) {
        if (stopped) return
        var nextTask = payload.task || payload
        setTask(nextTask)
        setListing(function (current) {
          var found = false
          var nextTasks = (current.tasks || []).map(function (item) {
            if (taskId(item) !== taskId(nextTask)) return item
            found = true
            return nextTask
          })
          if (!found) nextTasks.unshift(nextTask)
          return Object.assign({}, current, { tasks: nextTasks })
        })
        if (taskIsTerminal(nextTask)) { finishTask(nextTask); return }
        timer = setTimeout(poll, 900)
      }).catch(function () {
        if (!stopped) timer = setTimeout(poll, 1800)
      })
    }
    timer = setTimeout(poll, 650)
    return function () {
      stopped = true
      if (timer) clearTimeout(timer)
      if (controller) controller.abort()
    }
  }, [activeTaskId, activeTaskStatus])

  function cancelTask(selectedTask) {
    var target = selectedTask || task
    var id = taskId(target)
    if (!id || String(target && target.status || "") === "cancelling") return
    setBusy("cancel-task")
    jsonRequest("/api/plugin-center/agent/tasks/" + encodeURIComponent(id) + "/cancel", { method: "POST" }).then(function (payload) {
      setTask(payload.task || payload)
    }).catch(function (error) {
      notify(error && error.message || String(error), "error")
    }).finally(function () { setBusy("") })
  }

  function installAgent(agent) {
    var id = agentId(agent)
    var name = displayName({ id: id, name: agent && (agent.displayName || agent.name) }, t)
    var version = String(agent && (agent.version || agent.recommended_version) || "")
    var summary = [name, version].filter(Boolean).join(" · ")
    var feedback = workbenchServices.feedback()
    var confirmation = feedback && typeof feedback.confirmModal === "function"
      ? feedback.confirmModal({
        title: t("settings.extensionInstallConfirmTitle", "Confirm installation"),
        body: t("settings.extensionInstallConfirmBody", { summary: summary }, "Install {summary}?"),
        confirmLabel: t("settings.install", "Install"),
      })
      : Promise.resolve(typeof window.confirm !== "function" || window.confirm(t("settings.extensionInstallConfirmBody", { summary: summary }, "Install {summary}?")))
    Promise.resolve(confirmation).then(function (confirmed) {
      if (!confirmed) return null
      setBusy("install:" + id)
      setNotice("")
      return jsonRequest("/api/plugin-center/agent/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ extension_id: id, request: {} }),
      }).then(function (payload) {
        var nextTask = payload.task || { id: payload.task_id, extension_id: id, kind: "agent", status: "queued", progress: 0 }
        setTask(nextTask)
        setListing(function (current) {
          var rest = (current.tasks || []).filter(function (item) { return taskId(item) !== taskId(nextTask) })
          return Object.assign({}, current, { tasks: [nextTask].concat(rest) })
        })
        notify(t("settings.pluginCenterInstallStarted", "Installation started."), "success")
        if (taskIsTerminal(nextTask)) finishTask(nextTask)
        return payload
      }).catch(function (error) {
        notify(error && error.message || String(error), "error")
      }).finally(function () { setBusy("") })
    })
  }

  function toggleAgent(agent) {
    var id = String(installationId(agent) || agentId(agent))
    if (!id) return
    setBusy("toggle:" + id)
    jsonRequest("/api/plugin-center/agent/" + encodeURIComponent(id) + "/enabled", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: agent.enabled === false }),
    }).then(function () {
      emitAgentsChanged()
      return loadAgents().then(function () {
        notify(t("settings.saved", "Saved"), "success")
      })
    }).catch(function (error) {
      notify(error && error.message || String(error), "error")
    }).finally(function () { setBusy("") })
  }

  function removeAgent(agent) {
    var id = String(installationId(agent) || agentId(agent))
    if (!id) return
    var name = String(agent && (agent.displayName || agent.name || id) || id)
    var message = t("settings.extensionRemoveConfirm", { name: name }, "Remove {name}?")
    var feedback = workbenchServices.feedback()
    var confirmation = feedback && typeof feedback.confirmModal === "function"
      ? feedback.confirmModal({ body: message, confirmLabel: t("settings.uninstall", "Uninstall"), danger: true })
      : Promise.resolve(typeof window.confirm !== "function" || window.confirm(message))
    Promise.resolve(confirmation).then(function (confirmed) {
      if (!confirmed) return
      setBusy("remove:" + id)
      return jsonRequest("/api/plugin-center/agent/" + encodeURIComponent(id), { method: "DELETE" }).then(function () {
        emitAgentsChanged()
        return loadAgents().then(function () {
          notify(t("settings.externalAgentRemoved", "External Agent removed."), "success")
        })
      }).catch(function (error) {
        notify(error && error.message || String(error), "error")
      }).finally(function () { setBusy("") })
    }).catch(function (error) {
      notify(error && error.message || String(error), "error")
    })
  }

  function replaceAgent(nextAgent) {
    var target = installationId(nextAgent)
    setListing(function (current) {
      var installed = (current.installed || []).map(function (item) {
        return installationId(item) === target ? Object.assign({}, item, nextAgent) : item
      })
      return Object.assign({}, current, { installed: installed })
    })
    emitAgentsChanged()
  }

  function proposalStarted(payload) {
    var nextTask = payload && payload.task
    if (nextTask) {
      setTask(nextTask)
      setListing(function (current) {
        return Object.assign({}, current, { tasks: [nextTask].concat(current.tasks || []) })
      })
      notify(t("settings.pluginCenterInstallStarted", "Installation started."), "success")
      if (taskIsTerminal(nextTask)) finishTask(nextTask)
    }
    return loadAgents().catch(function () {})
  }

  function saveBooleanSetting(key, nextValue) {
    var body = {}
    body[key] = !!nextValue
    setSavingToggle(key)
    if (typeof setConfig === "function") {
      setConfig(function (previous) { return Object.assign({}, previous, body) })
    }
    settingsFetch("/api/settings/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(readSettingsResponse).then(function (payload) {
      if (typeof setConfig === "function") {
        setConfig(function (previous) {
          var next = Object.assign({}, previous, body)
          if (payload && payload.revision != null) next.revision = payload.revision
          return next
        })
      }
      showSettingsToast(t("settings.saved", "Saved"), "success")
    }).catch(function (error) {
      if (typeof setConfig === "function") {
        setConfig(function (previous) {
          var rollback = {}
          rollback[key] = !nextValue
          return Object.assign({}, previous, rollback)
        })
      }
      showSettingsToast(t("settings.error", "Error") + ": " + (error && error.message || ""), "error")
    }).finally(function () { setSavingToggle("") })
  }

  var allowExternalDefault = config.boost_allow_external_agents_default === true
  var worktreeIsolation = config.boost_worktree_isolation_enabled !== false
  var mutating = !!busy

  return <div className="settings-panel wb-external-agents-page" id="setting-external-agents">
    {PageDescription(t("settings.externalAgentsSubtitle", "Install and manage external Agents, and configure default collaboration options."))}

    {hasBoost && React.cloneElement(
      SectionBlock(
        t("settings.externalAgentsCollabTitle", "Collaboration defaults"),
        t("settings.externalAgentsCollabHint", "Applies when external Agents work together with Cyrene in Boost mode."),
        FieldRow(
          t("settings.boostAllowExternalDefault", "Enable external Agents in Boost by default"),
          t("settings.boostAllowExternalDefaultHint", "Allow Boost mode to dispatch work to external Agents automatically in new chats."),
          Toggle(
            allowExternalDefault,
            function () { saveBooleanSetting("boost_allow_external_agents_default", !allowExternalDefault) },
            configLoading || savingToggle === "boost_allow_external_agents_default",
            t("settings.boostAllowExternalDefault", "Enable external Agents in Boost by default")
          ),
          "boost_allow_external_agents_default",
          "setting-boost-allow-external-default"
        ),
        FieldRow(
          t("settings.boostWorktreeIsolation", "Isolate file edits in coding tasks"),
          t("settings.boostWorktreeIsolationHint", "Run parallel coding tasks in separate working copies and merge results automatically while protecting uncommitted edits."),
          Toggle(
            worktreeIsolation,
            function () { saveBooleanSetting("boost_worktree_isolation_enabled", !worktreeIsolation) },
            configLoading || savingToggle === "boost_worktree_isolation_enabled",
            t("settings.boostWorktreeIsolation", "Isolate file edits in coding tasks")
          ),
          "boost_worktree_isolation_enabled",
          "setting-boost-worktree-isolation"
        )
      ),
      { id: "setting-external-agents-collab" }
    )}

    <section className="wb-plugin-center-popover wb-plugin-center-page wb-external-agents-host" aria-busy={loading ? "true" : "false"}>
      {notice && <div className={"wb-extension-notice " + noticeKind} role={noticeKind === "error" ? "alert" : "status"}>{notice}</div>}
      <TaskList tasks={mergedTasks(listing.tasks, task)} t={t} onCancel={cancelTask} />
      {loading && !listing.recommended.length && !listing.installed.length
        ? <div className="wb-extensions-empty">{t("settings.loading", "Loading…")}</div>
        : <AgentTab
          t={t}
          listing={{ recommended: listing.recommended, installed: listing.installed }}
          busy={mutating}
          expandedId={expandedId}
          onToggleExpand={function (id) { setExpandedId(expandedId === id ? "" : id) }}
          onInstall={installAgent}
          onToggle={toggleAgent}
          onRemove={removeAgent}
          onChanged={replaceAgent}
          notify={notify}
          onOpenProposal={function () { setProposalOpen(true) }}
        />}
      {proposalOpen && <AgentProposalDialog t={t} onClose={function () { setProposalOpen(false) }} onStarted={proposalStarted} />}
    </section>
  </div>
}

export default ExternalAgentsPanel
