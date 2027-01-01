import {
  useStateSt,
  useEffectSt,
  readSettingsResponse,
  settingsFetch,
  Toggle,
} from "./shared.jsx"
import { ExtensionGlyph } from "./plugin-center-catalog.jsx"
import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"

var AGENT_ICON = <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="5" y="8" width="14" height="11" rx="3" /><path d="M12 8V4.5M9.5 13.5h.01M14.5 13.5h.01" /></svg>
var PLUS_ICON = <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
var CHEVRON_ICON = <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>

var PERMISSION_POLICIES = [
  { id: "ask_user", key: "settings.agentPolicyAskShort", fallback: "Ask" },
  { id: "auto_read_only", key: "settings.agentPolicyReadOnlyShort", fallback: "Read only" },
  { id: "auto_in_worktree", key: "settings.agentPolicyWorktreeShort", fallback: "Workspace" },
  { id: "auto_all", key: "settings.agentPolicyAllShort", fallback: "Allow all" },
]

var MANIFEST_TEMPLATE = JSON.stringify({
  manifestApi: "cyrene.agent/v1",
  agentId: "my-agent",
  displayName: "My Agent",
  version: "1.0.0",
  driver: "acp_stdio",
  command: "my-agent",
  protocolVersion: 1,
  description: "Declarative ACP stdio Agent profile.",
  capabilities: {
    session: { load: "unknown" },
    input: { text: "supported", image: "unknown", file: "unknown", audio: "unknown" },
    output: { streaming: "supported", reasoning: "unknown", toolLifecycle: "unknown" },
    interaction: { permission: "agent_defined", steer: "supported", cancel: "supported" },
    model: { agentManaged: "supported", cyreneManaged: [] },
  },
  modelAccess: { mode: "agent_managed" },
}, null, 2)

function request(path, init) {
  return settingsFetch(path, init).then(readSettingsResponse).then(function (payload) {
    if (payload && payload.ok === false) throw new Error(String(payload.error || payload.detail || workbenchServices.i18n().t("settings.requestFailed")))
    return payload
  })
}

function agentId(agent) {
  return String(agent && (agent.agentId || agent.agent_id || agent.id) || "")
}

function installationId(agent) {
  return String(agent && (agent.installationId || agent.installation_id) || "")
}

function agentName(agent) {
  return String(agent && (agent.displayName || agent.display_name || agent.name || agentId(agent)) || "Agent")
}

function stateLabel(prefix, value, t) {
  if (Array.isArray(value)) return value.map(String).join(", ")
  var camel = String(value || "unknown").replace(/_([a-z])/g, function (_match, letter) { return letter.toUpperCase() })
  var translationKey = ["settings", "agent" + prefix, camel].join(".")
  return t(translationKey, String(value || "unknown").replace(/_/g, " "))
}

function capabilityStateLabel(value, t) {
  if (Array.isArray(value)) return value.map(String).join(", ")
  return stateLabel("CapabilityState", value, t)
}

function capabilityRows(agent) {
  var groups = agent && agent.capabilities && typeof agent.capabilities === "object" ? agent.capabilities : {}
  var rows = []
  Object.keys(groups).forEach(function (group) {
    var values = groups[group]
    if (!values || typeof values !== "object") return
    Object.keys(values).forEach(function (name) { rows.push({ group: group, name: name, state: values[name] }) })
  })
  return rows
}

function runtimeDetails(agent) {
  var runtime = agent && agent.runtime && typeof agent.runtime === "object" ? agent.runtime : {}
  return {
    state: agent.runtimeState || agent.runtime_state || runtime.state || "unknown",
    command: agent.command || runtime.command || "",
    lastStarted: runtime.lastStartedAt || runtime.last_started_at || agent.lastStartedAt || agent.last_started_at || "",
  }
}

function agentUsability(agent, t) {
  var installState = String(agent.installState || agent.install_state || "installed")
  var auth = String(agent.authState || agent.auth_state || "not_configured")
  var runtime = runtimeDetails(agent).state
  if (installState !== "installed") return t("settings.agentUsability.notInstalled", "Unavailable · not installed")
  if (agent.enabled === false) return t("settings.agentUsability.disabled", "Unavailable · disabled")
  if (auth === "failed" || auth === "expired") return t("settings.agentUsability.auth", "Unavailable · login required")
  if (runtime === "crashed" || runtime === "error") return t("settings.agentUsability.runtime", "Unavailable · runtime error")
  return t("settings.agentUsability.available", "Available in Composer")
}

function cardStatusMeta(agent, t) {
  var auth = String(agent && (agent.authState || agent.auth_state) || "not_configured")
  var runtime = runtimeDetails(agent || {}).state
  if (agent && agent.enabled === false) {
    return { tone: "muted", label: t("settings.agentStatusDisabled", "Disabled") }
  }
  if (auth === "failed" || auth === "expired") {
    return { tone: "warn", label: t("settings.agentStatusNeedsLogin", "Sign-in required") }
  }
  if (runtime === "crashed" || runtime === "error" || agent && agent.health === "unhealthy") {
    return { tone: "error", label: t("settings.agentStatusError", "Connection issue") }
  }
  if (auth === "connected") {
    return { tone: "ok", label: t("settings.agentStatusConnected", "Ready") }
  }
  return { tone: "neutral", label: t("settings.agentStatusReady", "Installed") }
}

function loginCommandFor(agent) {
  var auth = agent && agent.auth && typeof agent.auth === "object" ? agent.auth : {}
  var explicit = String(agent && agent.loginCommand || auth.loginCommand || "").trim()
  if (explicit) return explicit
  var id = agentId(agent)
  if (id === "opencode") return "opencode auth login"
  if (id === "codex-acp") return "codex login"
  if (id === "pi-acp") return "pi"
  if (id === "gemini") return "gemini"
  return String(runtimeDetails(agent || {}).command || id || "").trim()
}

function protocolAuthMethods(agent) {
  var auth = agent && agent.auth && typeof agent.auth === "object" ? agent.auth : {}
  var list = Array.isArray(agent && agent.authMethods) ? agent.authMethods
    : Array.isArray(auth.methods) ? auth.methods : []
  return list.filter(function (item) {
    return item && typeof item === "object" && item.id && String(item.type || "agent") !== "terminal"
  })
}

function resultNote(result) {
  if (!result || typeof result !== "object") return ""
  return String(result.detail || result.message || result.error || result.instructions || result.url || "")
}

function diagnosticsErrors(payload) {
  var diagnostics = payload && payload.diagnostics && typeof payload.diagnostics === "object" ? payload.diagnostics : payload
  return Array.isArray(diagnostics && (diagnostics.lastErrors || diagnostics.last_errors)) ? (diagnostics.lastErrors || diagnostics.last_errors) : []
}

function diagnosticsNote(payload, t) {
  var diagnostics = payload && payload.diagnostics && typeof payload.diagnostics === "object" ? payload.diagnostics : payload
  var code = String(diagnostics && (diagnostics.noteCode || diagnostics.note_code || diagnostics.reason) || "")
  if (code === "starts_on_demand") return t("settings.agentDiagnosticsStartsOnDemand", "ACP stdio starts on demand. Diagnostics never expose process environment or credentials.")
  return resultNote(diagnostics)
}

function sourceUrl(agent) {
  var source = agent && agent.source && typeof agent.source === "object" ? agent.source : {}
  return String(source.url || source.manifestUrl || source.manifest_url || agent.repository || agent.sourceUrl || agent.source_url || "")
}

function checksum(agent) {
  var checksums = agent && agent.checksums && typeof agent.checksums === "object" ? agent.checksums : {}
  return String(checksums.sha256 || agent.sha256 || "")
}

function AgentCapabilities(props) {
  var rows = capabilityRows(props.agent)
  if (!rows.length) return <div className="wb-agent-capabilities-empty">{props.t("settings.agentCapabilitiesEmpty", "No capabilities reported yet.")}</div>
  var grouped = {}
  rows.forEach(function (row) { (grouped[row.group] || (grouped[row.group] = [])).push(row) })
  return <div className="wb-agent-capabilities">{Object.keys(grouped).map(function (group) {
    return <section key={group} className="wb-agent-capability-group"><h5>{props.t("settings.agentCapabilityGroup." + group, group)}</h5>{grouped[group].map(function (row) { return <div key={row.name}><code>{row.name}</code><span>{capabilityStateLabel(row.state, props.t)}</span></div> })}</section>
  })}</div>
}

function useAgentDetails(agent, expanded, onChanged, notify, t) {
  var id = installationId(agent), [details, setDetails] = useStateSt(agent || {}), [busy, setBusy] = useStateSt("")
  var [probeResult, setProbeResult] = useStateSt(null), [diagnostics, setDiagnostics] = useStateSt(null), [authResult, setAuthResult] = useStateSt(null)
  function load() {
    if (!id) return Promise.resolve(agent)
    return request("/api/agents/" + encodeURIComponent(id)).then(function (payload) {
      var next = payload.agent || payload
      setDetails(next); if (onChanged) onChanged(next); return next
    }).catch(function (error) { if (notify) notify(error.message, "error") })
  }
  useEffectSt(function () { if (expanded && id) load() }, [expanded, id])
  function action(name, method, body) {
    if (!id) return Promise.resolve(null)
    setBusy(name)
    return settingsFetch("/api/agents/" + encodeURIComponent(id) + "/" + name, {
      method: method || "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    }).then(readSettingsResponse)
      .then(function (payload) {
        if (name === "probe" || name === "restart") setProbeResult(payload || {})
        if (name.indexOf("auth/") === 0) setAuthResult(payload || {})
        if (name === "diagnostics") setDiagnostics(payload || {})
        if (payload && payload.agent) {
          setDetails(payload.agent)
          if (onChanged) onChanged(payload.agent)
        }
        if (payload && payload.ok === false) {
          if (name === "auth/start" && payload.requiresTerminalLogin) {
            return payload
          }
          if (notify && name !== "auth/start") notify(String(payload.detail || payload.message || payload.error || "Request failed"), "error")
          if (name === "probe") return load().then(function () { return payload })
          return payload
        }
        if (payload && payload.agent) return payload
        if (name === "diagnostics") return payload
        return load().then(function () { return payload })
      }).catch(function (error) {
        var failure = { ok: false, error: error.message }
        if (name === "probe" || name === "restart") setProbeResult(failure)
        if (name.indexOf("auth/") === 0) setAuthResult(failure)
        if (name === "diagnostics") setDiagnostics(failure)
        if (notify && name !== "auth/start") notify(error.message, "error")
        throw error
      }).finally(function () { setBusy("") })
  }
  function savePermissionPolicy(policy) {
    return action("settings", "PATCH", { defaultPermissionPolicy: String(policy || "auto_in_worktree") }).then(function (payload) {
      if (notify) notify(t ? t("settings.saved", "Saved") : "Saved", "success")
      return payload
    }).catch(function () {})
  }
  return {
    details: details, busy: busy, load: load, action: action, savePermissionPolicy: savePermissionPolicy,
    probeResult: probeResult, diagnostics: diagnostics, authResult: authResult, setAuthResult: setAuthResult,
  }
}

function AgentLoginDialog(props) {
  var agent = props.controller.details || props.agent
  var t = props.t
  var auth = String(agent.authState || agent.auth_state || "not_configured")
  var connected = auth === "connected"
  var methods = protocolAuthMethods(agent)
  var loginCmd = loginCommandFor(agent)
  var [selectedMethod, setSelectedMethod] = useStateSt(function () { return methods[0] ? String(methods[0].id) : "" })
  var [copied, setCopied] = useStateSt(false)
  var [feedback, setFeedback] = useStateSt(null)
  var [forceTerminal, setForceTerminal] = useStateSt(false)
  var busy = props.controller.busy

  useEffectSt(function () {
    if (!selectedMethod && methods[0]) setSelectedMethod(String(methods[0].id))
  }, [methods.length])

  function copyCommand() {
    if (!loginCmd) return
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(loginCmd).catch(function () {})
      }
      setCopied(true)
      setTimeout(function () { setCopied(false) }, 1800)
    } catch (_error) {}
  }

  function startProtocolLogin() {
    setFeedback(null)
    var body = selectedMethod ? { methodId: selectedMethod } : undefined
    props.controller.action("auth/start", "POST", body).then(function (payload) {
      if (payload && payload.requiresTerminalLogin) {
        setForceTerminal(true)
        setFeedback({ tone: "info", text: resultNote(payload) })
      } else if (payload && payload.ok === false) {
        setFeedback({ tone: "error", text: resultNote(payload) || t("settings.requestFailed", "Request failed") })
      } else {
        setFeedback({ tone: "ok", text: resultNote(payload) || t("settings.agentLoginSuccess", "Signed in.") })
      }
    }).catch(function (error) {
      setFeedback({ tone: "error", text: error && error.message || t("settings.requestFailed", "Request failed") })
    })
  }

  function verifyConnection() {
    setFeedback(null)
    props.controller.action("probe", "POST").then(function (payload) {
      if (payload && payload.ok) {
        setFeedback({ tone: "ok", text: t("settings.agentProbeOk", "Connection verified.") })
      } else {
        setFeedback({ tone: "error", text: resultNote(payload) || t("settings.agentProbeFailed", "Connection check failed.") })
      }
    }).catch(function (error) {
      setFeedback({ tone: "error", text: error && error.message || t("settings.agentProbeFailed", "Connection check failed.") })
    })
  }

  function logout() {
    setFeedback(null)
    props.controller.action("auth/logout", "POST").then(function (payload) {
      if (payload && payload.ok) {
        setFeedback({ tone: "info", text: resultNote(payload) || t("settings.agentLoggedOut", "Signed out.") })
      } else {
        setFeedback({ tone: "error", text: resultNote(payload) || t("settings.requestFailed", "Request failed") })
      }
    }).catch(function (error) {
      setFeedback({ tone: "error", text: error && error.message || t("settings.requestFailed", "Request failed") })
    })
  }

  var showProtocol = !connected && !forceTerminal && methods.length > 0
  var showTerminal = forceTerminal || !showProtocol

  return <div className="wb-extension-modal-scrim" onMouseDown={function (event) { if (event.target === event.currentTarget && !busy) props.onClose() }}>
    <section className="wb-extension-modal wb-agent-login-modal" role="dialog" aria-modal="true" aria-labelledby="agent-login-title">
      <WbModalHeader
        as="header"
        titleTag="h3"
        titleId="agent-login-title"
        title={agentName(agent)}
        subtitle={t("settings.agentLoginModalSubtitle", "Manage sign-in for this assistant")}
        tone="violet"
        icon={AGENT_ICON}
        closeLabel={t("settings.close", "Close")}
        closeDisabled={!!busy}
        onClose={props.onClose}
      />
      <div className="wb-modal-body">
        <div className="wb-agent-login-body">
          <div className={"wb-agent-login-status " + (connected ? "ok" : auth === "failed" || auth === "expired" ? "warn" : "neutral")}>
            <span className="wb-agent-status-dot" aria-hidden="true" />
            <div>
              <strong>{stateLabel("Auth", auth, t)}</strong>
              <p>{t("settings.agentModelOwnHint", "Uses this assistant's own account and model settings.")}</p>
            </div>
          </div>

          {showProtocol && <div className="wb-agent-login-methods">
            <span className="wb-agent-login-label">{t("settings.agentLoginMethodLabel", "Sign-in method")}</span>
            <div className="wb-agent-login-method-list">
              {methods.map(function (method) {
                var mid = String(method.id)
                return <label key={mid} className={"wb-agent-login-method" + (selectedMethod === mid ? " selected" : "")}>
                  <input
                    type="radio"
                    name="agent-login-method"
                    checked={selectedMethod === mid}
                    disabled={!!busy}
                    onChange={function () { setSelectedMethod(mid) }}
                  />
                  <span>
                    <strong>{String(method.name || mid)}</strong>
                    {method.description && <small>{String(method.description)}</small>}
                  </span>
                </label>
              })}
            </div>
          </div>}

          {showTerminal && <div className="wb-agent-terminal-login">
            <span className="wb-agent-login-label">{t(connected ? "settings.agentTerminalSwitchLabel" : "settings.agentTerminalLoginLabel", connected ? "Switch account in terminal" : "Sign in via terminal")}</span>
            <p className="wb-hint">{t("settings.agentTerminalLoginHint", "Run this command in your terminal to sign in, then click Verify connection.")}</p>
            {loginCmd && <div className="wb-agent-command-pill">
              <code className="mono">{loginCmd}</code>
              <button type="button" className="wb-btn" onClick={copyCommand}>
                {copied ? t("settings.agentCopied", "Copied") : t("settings.agentCopyCommand", "Copy")}
              </button>
            </div>}
          </div>}

          {feedback && <div className={"wb-agent-login-feedback " + feedback.tone} role={feedback.tone === "error" ? "alert" : "status"}>{feedback.text}</div>}
        </div>
      </div>
      <footer className="wb-modal-foot wb-agent-login-foot">
        <div className="wb-agent-login-foot-left">
          {connected && <button type="button" className="wb-btn ghost danger-text" disabled={!!busy} onClick={logout}>
            {t("settings.agentLoginLogout", "Sign out")}
          </button>}
        </div>
        <div className="wb-agent-login-foot-right">
          <button type="button" className="wb-btn ghost" disabled={!!busy} onClick={props.onClose}>
            {t("settings.close", "Close")}
          </button>
          {showProtocol
            ? <button type="button" className="wb-btn primary" disabled={!!busy} onClick={startProtocolLogin}>
              {t("settings.agentLoginStart", "Sign in")}
            </button>
            : <button type="button" className={"wb-btn" + (connected ? "" : " primary")} disabled={!!busy} onClick={verifyConnection}>
              {t("settings.agentVerifyConnection", "Verify connection")}
            </button>}
        </div>
      </footer>
    </section>
  </div>
}

function AgentDetails(props) {
  var agent = props.controller.details || props.agent, t = props.t, id = installationId(agent)
  var runtime = runtimeDetails(agent)
  var auth = String(agent.authState || agent.auth_state || "not_configured")
  var connected = auth === "connected"
  var policy = String(agent.defaultPermissionPolicy || "auto_in_worktree")
  var probeResult = props.controller.probeResult
  var probeText = probeResult
    ? (probeResult.ok ? t("settings.agentProbeOk", "Connection verified.") : (resultNote(probeResult) || t("settings.agentProbeFailed", "Connection check failed.")))
    : ""
  var diagnosticNote = diagnosticsNote(props.controller.diagnostics, t)
  var errors = diagnosticsErrors(props.controller.diagnostics)
  var busy = props.controller.busy
  var [loginOpen, setLoginOpen] = useStateSt(false)

  return <div className="wb-agent-details wb-agent-details-simple">
    <div className="wb-agent-setting-row">
      <div className="wb-agent-setting-copy">
        <strong>{t("settings.agentAccountRow", "Account & login")}</strong>
        <small className={"wb-agent-inline-status " + (connected ? "ok" : auth === "failed" || auth === "expired" ? "warn" : "neutral")}>
          <span className="wb-agent-status-dot" aria-hidden="true" />
          <span>{stateLabel("Auth", auth, t)}</span>
        </small>
      </div>
      <div className="wb-agent-setting-control">
        <button
          type="button"
          className={"wb-btn" + (connected ? "" : " primary")}
          disabled={!!busy}
          onClick={function () { setLoginOpen(true) }}
        >
          {connected ? t("settings.agentLoginManage", "Manage login") : t("settings.agentLoginAction", "Sign in")}
        </button>
      </div>
    </div>

    <div className="wb-agent-setting-row">
      <div className="wb-agent-setting-copy">
        <strong>{t("settings.agentPermissionPolicy", "Default permission")}</strong>
        <small>{t("settings.agentPermissionPolicyHint", "How file edits and commands are approved during tasks.")}</small>
      </div>
      <div className="wb-agent-setting-control">
        <div className="wb-agent-seg" role="group" aria-label={t("settings.agentPermissionPolicy", "Default permission")}>
          {PERMISSION_POLICIES.map(function (option) {
            var active = policy === option.id
            return <button
              key={option.id}
              type="button"
              className={"wb-agent-seg-btn" + (active ? " active" : "")}
              aria-pressed={active ? "true" : "false"}
              disabled={!!busy}
              onClick={function () { if (!active) props.controller.savePermissionPolicy(option.id) }}
            >
              {t(option.key, option.fallback)}
            </button>
          })}
        </div>
      </div>
    </div>

    <div className="wb-agent-footer-bar">
      <div className="wb-agent-footer-actions">
        <button type="button" className="wb-btn" disabled={!!busy} onClick={function () { props.controller.action("probe").catch(function () {}) }}>
          {t("settings.agentProbe", "Test connection")}
        </button>
        <button type="button" className="wb-btn" disabled={!!busy} onClick={function () { props.controller.action("restart").catch(function () {}) }}>
          {t("settings.agentRestart", "Restart")}
        </button>
        {probeText && <span className={"wb-agent-probe-pill " + (probeResult && probeResult.ok ? "ok" : "error")} role="status">{probeText}</span>}
      </div>
      <button type="button" className="wb-btn ghost danger-text" disabled={!!busy || props.busy} onClick={function () { props.onRemove(agent) }}>
        {t("settings.uninstall", "Uninstall")}
      </button>
    </div>

    <details className="wb-agent-advanced">
      <summary>{t("settings.agentAdvancedDetails", "Advanced details")}</summary>
      <div className="wb-agent-advanced-body">
        <dl className="wb-agent-advanced-dl">
          <div><dt>{t("settings.extensionVersion", "Version")}</dt><dd className="mono">{agent.version || "—"}</dd></div>
          <div><dt>{t("settings.agentPublisher", "Publisher")}</dt><dd>{agent.publisher || "—"}</dd></div>
          <div><dt>{t("settings.placeholderCommand", "Command")}</dt><dd className="mono">{runtime.command || "—"}</dd></div>
          <div><dt>{t("settings.agentRuntimeState", "Process state")}</dt><dd>{stateLabel("Runtime", runtime.state, t)}</dd></div>
          <div><dt>{t("settings.agentComposerAvailability", "Availability")}</dt><dd>{agentUsability(agent, t)}</dd></div>
          <div><dt>{t("settings.agentSourceUrl", "Repository")}</dt><dd className="mono">{sourceUrl(agent) || "—"}</dd></div>
          {checksum(agent) && <div><dt>{t("settings.agentChecksum", "SHA-256")}</dt><dd className="mono">{checksum(agent)}</dd></div>}
        </dl>
        <div className="wb-agent-advanced-block">
          <h5>{t("settings.agentSectionCapabilities", "Capabilities")}</h5>
          <AgentCapabilities agent={agent} t={t} />
        </div>
        <div className="wb-agent-advanced-block">
          <div className="wb-agent-action-row">
            <button type="button" className="wb-btn" disabled={!!busy} onClick={function () { props.controller.action("diagnostics", "GET").catch(function () {}) }}>
              {t("settings.agentLoadDiagnostics", "Load diagnostics")}
            </button>
          </div>
          {diagnosticNote && <p className="wb-hint">{diagnosticNote}</p>}
          {errors.length > 0 && <ul className="wb-agent-errors">{errors.map(function (error, index) { return <li key={index} className="mono">{String(error)}</li> })}</ul>}
        </div>
      </div>
    </details>

    {loginOpen && <AgentLoginDialog agent={agent} controller={props.controller} t={t} onClose={function () { setLoginOpen(false) }} />}
  </div>
}

function AgentCard(props) {
  var agent = props.agent || {}, t = props.t, id = installationId(agent), installed = !!id || String(agent.installState || agent.install_state) === "installed"
  var upgrade = agent.upgradeAvailable === true || String(agent.installState || agent.install_state) === "upgrade_available"
  var expanded = installed && props.expandedId === (id || agentId(agent))
  var details = useAgentDetails(agent, expanded, props.onChanged, props.notify, t)
  var status = installed ? cardStatusMeta(details.details || agent, t) : null

  return <article className={"wb-agent-card" + (expanded ? " expanded" : "") + (installed ? " installed" : " available")}>
    <div className="wb-extension-card-main">
      {installed
        ? <button type="button" className="wb-extension-card-summary" onClick={function () { props.onToggleExpand(id || agentId(agent)) }} aria-expanded={expanded ? "true" : "false"}>
          <span className="wb-extension-glyph agent"><ExtensionGlyph kind="agent" label={agentName(agent)} /></span>
          <span className="wb-extension-copy">
            <span className="wb-extension-title-row">
              <strong>{agentName(agent)}</strong>
              {status && <span className={"wb-agent-status-chip " + status.tone}><span className="wb-agent-status-dot" aria-hidden="true" />{status.label}</span>}
              {agent.version && <span className="wb-agent-version">{agent.version}</span>}
            </span>
            {agent.description && <span className="wb-extension-description">{agent.description}</span>}
          </span>
        </button>
        : <div className="wb-extension-card-summary wb-agent-available-summary">
          <span className="wb-extension-glyph agent"><ExtensionGlyph kind="agent" label={agentName(agent)} /></span>
          <span className="wb-extension-copy">
            <span className="wb-extension-title-row">
              <strong>{agentName(agent)}</strong>
              {agent.version && <span className="wb-agent-version">{agent.version}</span>}
            </span>
            {agent.description && <span className="wb-extension-description">{agent.description}</span>}
          </span>
        </div>}
      <div className="wb-extension-actions">
        {(!installed || upgrade) && <button type="button" className={"wb-btn" + (installed ? "" : " primary")} disabled={props.busy} onClick={function () { props.onInstall(agent) }}>
          {t(upgrade ? "settings.agentUpgrade" : "settings.install", upgrade ? "Upgrade" : "Install")}
        </button>}
        {installed && agent.enabled !== undefined && Toggle(agent.enabled !== false, function () { props.onToggle(agent) }, props.busy, agentName(agent))}
        {installed && <button
          type="button"
          className={"wb-agent-expand-chevron" + (expanded ? " open" : "")}
          aria-expanded={expanded ? "true" : "false"}
          aria-label={t("settings.extensionDetailsFor", { name: agentName(agent) }, "Show details")}
          onClick={function () { props.onToggleExpand(id || agentId(agent)) }}
        >
          {CHEVRON_ICON}
        </button>}
      </div>
    </div>
    {expanded && installed && <AgentDetails agent={agent} controller={details} t={t} busy={props.busy} onRemove={props.onRemove} />}
  </article>
}

function AgentProposalSummary(props) {
  var result = props.result || {}, t = props.t, inspect = result.inspect && typeof result.inspect === "object" ? result.inspect : {}
  var source = result.source && typeof result.source === "object" ? result.source : {}
  var sourceText = source.url ? String(source.url) : t("settings.agentProposalSourceInline", "Inline manifest")
  var rows = [
    [t("settings.agentProposalFieldName", "Name"), result.displayName || result.agentId || ""],
    [t("settings.agentProposalFieldId", "Agent ID"), result.agentId || "", true],
    [t("settings.agentProposalFieldVersion", "Version"), result.version || inspect.version || ""],
    [t("settings.agentProposalFieldCommand", "Launch command"), inspect.command || "", true],
    [t("settings.agentProposalFieldSource", "Source"), sourceText],
    [t("settings.agentProposalFieldTrust", "Source trust"), t("settings.agentProposalTrustExternal", "External source (manual confirmation required)")],
  ].filter(function (row) { return Boolean(row[1]) })
  return <div className="wb-agent-proposal-result">
    <strong>{t("settings.agentProposalReady", "Proposal ready")}</strong>
    <dl className="wb-agent-proposal-summary">
      {rows.map(function (row) {
        return <div className="wb-agent-proposal-row" key={row[0]}><dt>{row[0]}</dt><dd>{row[2] ? <code>{row[1]}</code> : row[1]}</dd></div>
      })}
    </dl>
    <details className="wb-agent-proposal-raw">
      <summary>{t("settings.agentProposalRawDetails", "View raw proposal JSON")}</summary>
      <pre>{JSON.stringify(result, null, 2)}</pre>
    </details>
  </div>
}

function AgentProposalDialog(props) {
  var t = props.t, [value, setValue] = useStateSt(MANIFEST_TEMPLATE), [result, setResult] = useStateSt(null), [busy, setBusy] = useStateSt(""), [error, setError] = useStateSt("")
  function createProposal() {
    var parsed
    try { parsed = JSON.parse(value) } catch (_error) { setError(t("settings.agentProposalInvalidJson", "Enter valid JSON.")); return }
    var payload = parsed.manifestApi ? { source: { type: "inline", manifest: parsed }, requestedVersion: parsed.version || "" } : parsed
    setBusy("create"); setError("")
    request("/api/plugin-center/agent/install-proposals", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }).then(function (response) {
      if (response && response.requiresConfirmation === false) {
        if (props.onStarted) props.onStarted(response)
        props.onClose()
        return
      }
      setResult(response)
    }).catch(function (reason) { setError(reason.message) }).finally(function () { setBusy("") })
  }
  function confirmProposal() {
    var id = String(result && (result.proposalId || result.proposal_id) || "")
    if (!id) return
    setBusy("confirm")
    request("/api/plugin-center/agent/install-proposals/" + encodeURIComponent(id) + "/confirm", { method: "POST" }).then(function (payload) { if (props.onStarted) props.onStarted(payload); props.onClose() }).catch(function (reason) { setError(reason.message) }).finally(function () { setBusy("") })
  }
  return <div className="wb-extension-modal-scrim" onMouseDown={function (event) { if (event.target === event.currentTarget && !busy) props.onClose() }}>
    <section className="wb-extension-modal wb-agent-proposal-modal" role="dialog" aria-modal="true" aria-labelledby="agent-proposal-title">
      <WbModalHeader as="header" titleTag="h3" titleId="agent-proposal-title" title={t("settings.agentProposalTitle", "Add custom assistant")} subtitle={t("settings.agentProposalSubmitHint", "Paste a cyrene.agent/v1 manifest. Cyrene validates it before installation.")} tone="violet" icon={AGENT_ICON} closeLabel={t("settings.close", "Close")} closeDisabled={!!busy} onClose={props.onClose} />
      <div className="wb-modal-body">
        <div className="wb-modal-surface wb-agent-proposal-body">
          <textarea className="wb-input mono" rows="14" value={value} disabled={!!busy} onChange={function (event) { setValue(event.target.value) }} />
          {error && <div className="wb-extension-notice error" role="alert">{error}</div>}
          {result && <AgentProposalSummary result={result} t={t} />}
        </div>
      </div>
      <footer className="wb-modal-foot">
        <button type="button" className="wb-btn ghost" disabled={!!busy} onClick={props.onClose}>{t("settings.cancel", "Cancel")}</button>
        {result
          ? <button type="button" className="wb-btn primary" disabled={!!busy} onClick={confirmProposal}>{t("settings.agentProposalConfirmInstall", "Confirm and install")}</button>
          : <button type="button" className="wb-btn primary" disabled={!!busy} onClick={createProposal}>{t("settings.agentProposalCreate", "Validate and create proposal")}</button>}
      </footer>
    </section>
  </div>
}

function AgentTab(props) {
  var t = props.t
  var recommended = Array.isArray(props.listing && props.listing.recommended) ? props.listing.recommended : []
  var installed = Array.isArray(props.listing && props.listing.installed) ? props.listing.installed : []

  var recommendedById = {}
  recommended.forEach(function (item) { recommendedById[agentId(item)] = item })

  var installedAgentIds = {}
  var enrichedInstalled = installed.map(function (item) {
    var id = agentId(item)
    installedAgentIds[id] = true
    var rec = recommendedById[id]
    if (!rec) return item
    return Object.assign({}, item, {
      description: item.description || rec.description || "",
      upgradeAvailable: String(rec.installState || rec.install_state) === "upgrade_available",
      latestVersion: rec.version || "",
    })
  })
  var available = recommended.filter(function (item) { return !installedAgentIds[agentId(item)] })

  return <div className="wb-agent-tab">
    <section className="wb-agent-section">
      <div className="wb-agent-section-head">
        <div className="wb-agent-section-title">
          <h4>{t("settings.agentInstalled", "Installed")}</h4>
          <span>{enrichedInstalled.length}</span>
        </div>
        <button type="button" className="wb-btn ghost wb-agent-add-custom" onClick={props.onOpenProposal}>
          {PLUS_ICON}
          <span>{t("settings.agentInstallOther", "Add custom")}</span>
        </button>
      </div>
      {enrichedInstalled.length
        ? <div className="wb-agent-installed-list">{enrichedInstalled.map(function (agent) { return <AgentCard key={installationId(agent)} {...props} agent={agent} /> })}</div>
        : <div className="wb-extensions-empty">{t("settings.agentInstalledEmpty", "No external assistants installed yet.")}</div>}
    </section>

    {available.length > 0 && <section className="wb-agent-section">
      <div className="wb-agent-section-head">
        <div className="wb-agent-section-title">
          <h4>{t("settings.agentAvailable", "Available to install")}</h4>
          <span>{available.length}</span>
        </div>
      </div>
      <div className="wb-agent-recommended-list">{available.map(function (agent) { return <AgentCard key={agentId(agent)} {...props} agent={agent} /> })}</div>
    </section>}
  </div>
}

export { AgentProposalDialog, AgentTab, AgentLoginDialog, agentId, installationId }
