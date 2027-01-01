import { workbenchServices } from "../shared/runtime/services.jsx"
import {
  PluginViewModalHost,
  clampIframeHeight,
  dispatchPluginHostCall,
  isAllowedPluginEventTopic,
  isTrustedPluginFrameOrigin,
  readHostThemePayload,
} from "../shared/iframe/sandbox-bridge.jsx"
import {
  extractTopbarIslandFields,
  createTopbarIslandStateController,
  handlePluginStateOrIslandMessage,
} from "./plugin-topbar-islands.jsx"

var { useEffect, useMemo, useRef, useState } = React

function emptyPluginSnapshot() {
  return {
    loaded: false,
    loading: false,
    reloading: false,
    view: "none",
    ok: true,
    directory: null,
    packs: [],
    plugins: [],
    standalonePlugins: [],
    frontendViews: [],
    projectTools: [],
    topbarIslands: [],
    topbarIslandStates: {},
    workbenchEntries: [],
    workbenchSurfaces: [],
    workspaceFileTypes: [],
    workspaceActions: [],
    workbenchSlashCommands: [],
    notificationCategories: [],
    notificationChannels: [],
    workbenchThemes: [],
    workbenchSettingsPages: [],
    workbenchPages: [],
    workbenchMenuItems: [],
    workbenchComposerItems: [],
    workbenchShortcuts: [],
    workbenchSearchPresenters: [],
    markdownRenderers: [],
    toolResultRenderers: [],
    messageDecorators: [],
    workbenchUiSlots: [],
    failures: [],
    attachedApplicationPacks: [],
    applicationRestartRequired: false,
    reload: null,
    error: "",
  }
}

var SNAPSHOT_ARRAY_FIELDS = [
  ["packs", "packs"],
  ["plugins", "plugins"],
  ["standalonePlugins", "standalone_plugins"],
  ["frontendViews", "frontend_views"],
  ["projectTools", "project_tools"],
  ["workbenchEntries", "workbench_entries"],
  ["workbenchSurfaces", "workbench_surfaces"],
  ["workspaceFileTypes", "workspace_file_types"],
  ["workspaceActions", "workspace_actions"],
  ["workbenchSlashCommands", "workbench_slash_commands"],
  ["notificationCategories", "notification_categories"],
  ["notificationChannels", "notification_channels"],
  ["workbenchThemes", "workbench_themes"],
  ["workbenchSettingsPages", "workbench_settings_pages"],
  ["workbenchPages", "workbench_pages"],
  ["workbenchMenuItems", "workbench_menu_items"],
  ["workbenchComposerItems", "workbench_composer_items"],
  ["workbenchShortcuts", "workbench_shortcuts"],
  ["workbenchSearchPresenters", "workbench_search_presenters"],
  ["markdownRenderers", "markdown_renderers"],
  ["toolResultRenderers", "tool_result_renderers"],
  ["messageDecorators", "message_decorators"],
  ["workbenchUiSlots", "workbench_ui_slots"],
  ["failures", "failures"],
  ["attachedApplicationPacks", "attached_application_packs"],
]

function extractSnapshotArrays(payload) {
  var result = {}
  SNAPSHOT_ARRAY_FIELDS.forEach(function (pair) {
    var val = payload[pair[1]]
    result[pair[0]] = Array.isArray(val) ? val : []
  })
  return result
}

function resolveSnapshotView(payload) {
  if (payload.view) return String(payload.view)
  var hasPacks = Array.isArray(payload.packs) && payload.packs.length > 0
  var hasPlugins = Array.isArray(payload.plugins) && payload.plugins.length > 0
  return hasPacks || hasPlugins ? "full" : "shell"
}

function normalizePluginSnapshot(payload, pending, prevState) {
  payload = payload && typeof payload === "object" ? payload : {}
  var islandFields = extractTopbarIslandFields(payload, prevState)
  return Object.assign({
    loaded: true,
    loading: false,
    reloading: false,
    view: resolveSnapshotView(payload),
    ok: payload.ok !== false,
    directory: payload.directory && typeof payload.directory === "object" ? payload.directory : null,
    applicationRestartRequired: payload.application_restart_required === true,
    reload: payload.reload && typeof payload.reload === "object" ? payload.reload : null,
    error: "",
    request: pending || "",
  }, extractSnapshotArrays(payload), islandFields)
}

function dispatchPluginChange() {
  try {
    window.dispatchEvent(new CustomEvent("cyrene:plugins-changed", {
      detail: { source: "plugin-registry" },
    }))
  } catch (error) {}
}

function pluginSnapshotSurface(snapshot, surfaceId) {
  var id = String(surfaceId || "")
  return (snapshot.workbenchSurfaces || []).find(function (item) {
    return String(item && item.id || "") === id
  }) || null
}

function pluginSnapshotFileTypeFor(snapshot, pathValue, mimeValue) {
  var path = String(pathValue || "").toLowerCase()
  var mime = String(mimeValue || "").toLowerCase()
  var matches = (snapshot.workspaceFileTypes || []).filter(function (item) {
    var extensions = Array.isArray(item && item.extensions) ? item.extensions : []
    var mimeTypes = Array.isArray(item && item.mime_types) ? item.mime_types : []
    return extensions.some(function (extension) { return path.endsWith(String(extension || "").toLowerCase()) })
      || (!!mime && mimeTypes.some(function (candidate) { return String(candidate || "").toLowerCase() === mime }))
  })
  matches.sort(function (left, right) {
    var leftLength = Math.max.apply(Math, [0].concat((left.extensions || []).map(function (item) { return String(item).length })))
    var rightLength = Math.max.apply(Math, [0].concat((right.extensions || []).map(function (item) { return String(item).length })))
    return rightLength - leftLength
  })
  return matches[0] || null
}

function pluginSnapshotActionsFor(snapshot, resource) {
  var value = resource && typeof resource === "object" ? resource : {}
  var path = String(value.path || value.name || "").toLowerCase()
  var fileTypeId = String(value.fileTypeId || value.file_type_id || "")
  return (snapshot.workspaceActions || []).filter(function (item) {
    var applies = item && item.applies_to && typeof item.applies_to === "object" ? item.applies_to : {}
    var fileTypes = Array.isArray(applies.file_type_ids) ? applies.file_type_ids.map(String) : []
    var extensions = Array.isArray(applies.extensions) ? applies.extensions : []
    if (!fileTypes.length && !extensions.length) return true
    return (!!fileTypeId && fileTypes.indexOf(fileTypeId) >= 0)
      || extensions.some(function (extension) { return path.endsWith(String(extension || "").toLowerCase()) })
  })
}

function requestWorkbenchEntryVisibility(packId, entryId, visible) {
  var api = workbenchServices.api()
  var path = "/api/plugins/workbench-entries/"
    + encodeURIComponent(String(packId || "")) + "/"
    + encodeURIComponent(String(entryId || ""))
  return api.json(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ visible: visible === true }),
    toast: false,
  })
}

function requestPackTrustUpdate(packId, capabilities) {
  return workbenchServices.api().json(
    "/api/plugins/packs/" + encodeURIComponent(String(packId || "")) + "/trust",
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capabilities: Array.isArray(capabilities) ? capabilities : [] }),
      toast: false,
    }
  )
}

function callPluginFrontend(packId, method, args, projectId) {
  return workbenchServices.api().json(
    "/api/plugins/packs/" + encodeURIComponent(String(packId || "")) + "/call",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        method: String(method || ""),
        args: args == null ? {} : args,
        project_id: String(projectId || ""),
      }),
      toast: false,
    }
  ).then(function (response) { return response && response.result })
}

var PluginFrontendService = (function () {
  var state = emptyPluginSnapshot()
  var listeners = []
  var refreshPromise = null
  var refreshTargetView = ""
  var reloadPromise = null
  var fullRequested = false
  var requestSeq = 0

  function snapshot() { return state }

  function notify(emitGlobal) {
    listeners.slice().forEach(function (listener) {
      try { listener(state) } catch (error) {}
    })
    if (emitGlobal !== false) dispatchPluginChange()
  }

  function commit(next, emitGlobal) { state = next; notify(emitGlobal); return state }
  var islands = createTopbarIslandStateController(snapshot, commit, function () { refresh() })

  function refresh(options) {
    var wantsFull = Boolean((options && options.full) || fullRequested || state.view === "full")
    var targetView = wantsFull ? "full" : "shell"
    if (refreshPromise && (refreshTargetView === "full" || targetView === "shell")) return refreshPromise
    var seq = ++requestSeq
    refreshTargetView = targetView
    state = Object.assign({}, state, { loading: true, error: "", request: "status" })
    notify()
    var api = workbenchServices.api()
    var endpoint = wantsFull ? "/api/plugins" : "/api/plugins?view=shell"
    var currentPromise = api.json(endpoint, { toast: false }).then(function (payload) {
      if (seq !== requestSeq) return state
      return commit(normalizePluginSnapshot(payload, "status", state))
    }).catch(function (error) {
      if (seq !== requestSeq) return state
      return commit(Object.assign({}, state, {
        loaded: true,
        loading: false,
        error: api.errorText(error),
        request: "status",
      }))
    }).finally(function () {
      if (refreshPromise === currentPromise) {
        refreshPromise = null
        refreshTargetView = ""
      }
    })
    refreshPromise = currentPromise
    return currentPromise
  }

  function ensureFull() {
    fullRequested = true
    if (state.loaded && state.view === "full" && !refreshPromise) {
      return Promise.resolve(state)
    }
    return refresh({ full: true })
  }

  function reload() {
    if (reloadPromise) return reloadPromise
    var seq = ++requestSeq
    state = Object.assign({}, state, { reloading: true, error: "", request: "reload" })
    notify()
    var api = workbenchServices.api()
    reloadPromise = api.json("/api/plugins/reload", {
      method: "POST",
      toast: false,
    }).then(function (payload) {
      if (seq !== requestSeq) return state
      return commit(normalizePluginSnapshot(payload, "reload", state))
    }).catch(function (error) {
      if (seq === requestSeq) {
        commit(Object.assign({}, state, {
          reloading: false,
          error: api.errorText(error),
          request: "reload",
        }))
      }
      throw error
    }).finally(function () {
      reloadPromise = null
    })
    return reloadPromise
  }

  function mutateTool(canonicalId, payload, remove) {
    var api = workbenchServices.api()
    var path = "/api/plugins/tools/" + encodeURIComponent(String(canonicalId || ""))
    return api.json(path, {
      method: remove ? "DELETE" : "PATCH",
      headers: remove ? undefined : { "Content-Type": "application/json" },
      body: remove ? undefined : JSON.stringify(payload || {}),
      toast: false,
    }).then(function (response) {
      return commit(normalizePluginSnapshot(response, remove ? "delete-tool" : "update-tool", state))
    })
  }

  function setWorkbenchEntryVisible(packId, entryId, visible) {
    return requestWorkbenchEntryVisibility(packId, entryId, visible).then(function (response) {
      return commit(normalizePluginSnapshot(response, "workbench-entry-visibility", state))
    })
  }

  function setPackTrust(packId, capabilities) {
    return requestPackTrustUpdate(packId, capabilities).then(function (r) { return commit(normalizePluginSnapshot(r, "pack-trust", state)) })
  }

  function call(packId, method, args, projectId) {
    return callPluginFrontend(packId, method, args, projectId)
  }

  function subscribe(listener) {
    if (typeof listener !== "function") return function () {}
    islands.ensureEventBridge(); listeners.push(listener); listener(state)
    if (!state.loaded && !state.loading) refresh()
    return function () { listeners = listeners.filter(function (item) { return item !== listener }) }
  }

  return {
    refresh: refresh, ensureFull: ensureFull, reload: reload, call: call, snapshot: snapshot, subscribe: subscribe,
    updateTool: function (canonicalId, payload) { return mutateTool(canonicalId, payload, false) },
    deleteTool: function (canonicalId) { return mutateTool(canonicalId, null, true) },
    setWorkbenchEntryVisible: setWorkbenchEntryVisible,
    setPackTrust: setPackTrust,
    updateTopbarIslandState: islands.update, dismissTopbarIslandState: islands.dismiss, syncTopbarIslandStates: islands.sync,
    surface: function (surfaceId) { return pluginSnapshotSurface(state, surfaceId) },
    fileTypeFor: function (path, mime) { return pluginSnapshotFileTypeFor(state, path, mime) },
    actionsFor: function (resource) { return pluginSnapshotActionsFor(state, resource) },
  }
})()

function pluginLocalizedField(item, field) {
  item = item && typeof item === "object" ? item : {}
  var locale = String(document.documentElement.lang || navigator.language || "en").replace(/_/g, "-").toLowerCase()
  var language = locale.split("-", 1)[0]
  var translations = item.i18n && typeof item.i18n === "object" ? item.i18n : {}
  var value = translations[locale] || translations[language] || null
  if (!value) {
    Object.keys(translations).some(function (key) {
      var normalized = String(key).replace(/_/g, "-").toLowerCase()
      if (normalized !== locale && normalized !== language) return false
      value = translations[key]
      return true
    })
  }
  return String(value && value[field] || item[field] || "")
}

function handlePluginRpcMessage(post, packId, projectId, message) {
  var requestId = String(message.requestId || "")
  var requestedTimeout = Number(message.timeoutMs)
  var requestTimeout = Number.isFinite(requestedTimeout) && requestedTimeout > 0
    ? Math.max(1000, Math.min(300000, Math.round(requestedTimeout)))
    : undefined
  workbenchServices.api().json(
    "/api/plugins/packs/" + encodeURIComponent(packId) + "/call",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ method: String(message.method || ""), args: message.args, project_id: projectId }),
      toast: false,
      timeout: requestTimeout,
    }
  ).then(function (response) {
    post({ source: "cyrene-host", type: "response", requestId: requestId, ok: true, result: response && response.result })
  }).catch(function (error) {
    post({
      source: "cyrene-host", type: "response", requestId: requestId, ok: false,
      error: workbenchServices.api().errorText(error),
      code: String(error && error.code || ""), status: Number(error && error.status || 0),
    })
  })
}

function handlePluginHostCallMessage(post, view, packId, projectId, message, onEventSubscription, composerElement) {
  var reqId = String(message.requestId || "")
  var caps = Array.isArray(view && view.host_capabilities) ? view.host_capabilities.map(String) : []
  var promise
  try {
    promise = dispatchPluginHostCall(String(message.method || ""), message.args, {
      packId: packId, projectId: projectId, composerElement, hostCapabilities: caps, onEventSubscription: onEventSubscription,
    })
  } catch (error) {
    post({ source: "cyrene-host", type: "host-response", requestId: reqId, ok: false, error: String(error && error.message || error) })
    return
  }
  Promise.resolve(promise).then(function (result) {
    post({ source: "cyrene-host", type: "host-response", requestId: reqId, ok: true, result: result })
  }).catch(function (error) {
    post({ source: "cyrene-host", type: "host-response", requestId: reqId, ok: false, error: String(error && error.message || error) })
  })
}

function resolvePluginViewIdentity(props) {
  var payload = props.payload && typeof props.payload === "object" ? props.payload : {}
  return {
    payload: payload,
    packId: String(payload.packId || payload.pack_id || ""),
    viewId: String(payload.viewId || payload.view_id || ""),
    projectId: String(props.projectId || payload.projectId || payload.project_id || ""),
    instanceId: String(payload.instanceId || payload.instance_id || "default"),
  }
}

function buildPluginIframeAttrs(packId, viewId, view) {
  var entry = String(view.entry || "")
  var src = "/api/plugins/packs/" + encodeURIComponent(packId) + "/assets/" + entry.split("/").map(encodeURIComponent).join("/")
  var allow = (Array.isArray(view.iframe_permissions) ? view.iframe_permissions : []).map(String).filter(Boolean).join("; ")
  return { src: src, allow: allow || undefined, title: pluginLocalizedField(view, "title") || viewId || packId }
}

function PluginView(props) {
  var id = resolvePluginViewIdentity(props)
  var iframeRef = useRef(null)
  var [frameHeight, setFrameHeight] = useState(null)
  var [registry, setRegistry] = useState(function () { return PluginFrontendService.snapshot() })

  useEffect(function () { return PluginFrontendService.subscribe(setRegistry) }, [])
  var view = useMemo(function () {
    return (registry.frontendViews || []).find(function (item) {
      return String(item && item.pack_id || "") === id.packId && String(item && item.id || "") === id.viewId
    }) || null
  }, [registry, id.packId, id.viewId])

  useEffect(function () {
    var subscribedTopics = new Set()
    function post(message) {
      var frame = iframeRef.current
      if (frame && frame.contentWindow) frame.contentWindow.postMessage(message, "*")
    }
    function postTheme() { post(readHostThemePayload()) }
    function onEventSubscription(method, args) {
      var topics = Array.isArray(args && args.topics) ? args.topics : [args && args.topic]
      topics.forEach(function (topic) {
        if (!isAllowedPluginEventTopic(topic)) return
        if (method === "events.unsubscribe") subscribedTopics.delete(String(topic))
        else subscribedTopics.add(String(topic))
      })
      return Array.from(subscribedTopics)
    }
    function onMessage(event) {
      if (!isTrustedPluginFrameOrigin(event, iframeRef.current)) return
      var message = event.data && typeof event.data === "object" ? event.data : {}
      if (message.source !== "cyrene-plugin") return
      if (message.type === "interaction") {
        window.dispatchEvent(new CustomEvent("cyrene:plugin-view-interaction", { detail: { packId: id.packId, viewId: id.viewId, instanceId: id.instanceId } }))
        return
      }
      if (message.type === "resize") {
        var h = clampIframeHeight(message.height)
        if (h != null) setFrameHeight(h)
        return
      }
      if (handlePluginStateOrIslandMessage(PluginFrontendService, message, id.packId, id.projectId, props.onStateChange)) return
      if (message.type === "host-call") {
        handlePluginHostCallMessage(post, view, id.packId, id.projectId, message, onEventSubscription, iframeRef.current?.closest?.(".wbc-composer"))
        return
      }
      if (message.type === "call") handlePluginRpcMessage(post, id.packId, id.projectId, message)
    }
    window.addEventListener("message", onMessage)
    var unsubTheme = null
    try { unsubTheme = workbenchServices.theme().subscribe(postTheme) } catch (error) {}
    var unsubEvents = null
    try {
      unsubEvents = workbenchServices.events().subscribe(function (ev) {
        if (ev && subscribedTopics.has(ev.type)) post({ source: "cyrene-host", type: "event", event: ev })
      })
    } catch (error) {}
    return function () {
      window.removeEventListener("message", onMessage)
      if (typeof unsubTheme === "function") unsubTheme()
      if (typeof unsubEvents === "function") unsubEvents()
    }
  }, [id.packId, id.projectId, id.instanceId, props.onStateChange, view])

  var pluginViewCommand = id.payload.state && id.payload.state.pluginViewCommand
  var pluginViewCommandId = String(pluginViewCommand && pluginViewCommand.id || "")
  useEffect(function () {
    if (!pluginViewCommandId || !iframeRef.current || !iframeRef.current.contentWindow) return
    iframeRef.current.contentWindow.postMessage({ source: "cyrene-host", type: "command", command: pluginViewCommand }, "*")
    if (typeof props.onStateChange === "function") {
      window.setTimeout(function () { props.onStateChange({ pluginViewCommand: null }) }, 0)
    }
  }, [pluginViewCommandId])

  if (registry.loading && !registry.loaded) {
    return <div className="wbc-plugin-view-state" role="status">{pluginLocalizedField({ title: "Loading Plugin…", i18n: { zh: { title: "正在加载插件…" } } }, "title")}</div>
  }
  if (!view) {
    return <div className="wbc-plugin-view-state" role="status">
      <strong>{id.payload.title || id.viewId || id.packId || pluginLocalizedField({ title: "Plugin", i18n: { zh: { title: "插件" } } }, "title")}</strong>
      <span>{pluginLocalizedField({ title: "This Plugin view is disabled or unavailable.", i18n: { zh: { title: "该插件视图已禁用或不可用。" } } }, "title")}</span>
    </div>
  }
  var attrs = buildPluginIframeAttrs(id.packId, id.viewId, view)
  return <iframe
    ref={iframeRef}
    className="wbc-plugin-view-frame"
    style={frameHeight != null ? { height: frameHeight + "px" } : undefined}
    src={attrs.src}
    title={attrs.title}
    sandbox="allow-scripts allow-forms allow-modals allow-downloads allow-popups"
    allow={attrs.allow}
    onLoad={function () {
      if (!iframeRef.current || !iframeRef.current.contentWindow) return
      var themePayload = readHostThemePayload()
      iframeRef.current.contentWindow.postMessage({
        source: "cyrene-host",
        type: "init",
        context: {
          packId: id.packId, projectId: id.projectId, viewId: id.viewId, instanceId: id.instanceId,
          language: String(document.documentElement.lang || navigator.language || "en"),
          theme: themePayload.theme, pluginThemeId: themePayload.pluginThemeId, tokens: themePayload.tokens,
          state: id.payload.state == null ? null : id.payload.state,
        },
      }, "*")
    }}
  />
}

function WorkbenchPluginViewModal() {
  return <PluginViewModalHost renderView={function (modal) { return <PluginView payload={modal} projectId={modal.projectId || ""} /> }} />
}

window.CyreneUI.plugins = window.CyreneUI.register("plugins", PluginFrontendService)

export { PluginFrontendService, PluginView, WorkbenchPluginViewModal, pluginLocalizedField }
