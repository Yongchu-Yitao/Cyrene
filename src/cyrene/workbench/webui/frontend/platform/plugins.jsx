import { workbenchServices } from "../shared/runtime/services.jsx"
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
    failures: [],
    attachedApplicationPacks: [],
    applicationRestartRequired: false,
    reload: null,
    error: "",
  }
}

function normalizePluginSnapshot(payload, pending, prevState) {
  payload = payload && typeof payload === "object" ? payload : {}
  var islandFields = extractTopbarIslandFields(payload, prevState)
  return Object.assign({
    loaded: true,
    loading: false,
    reloading: false,
    view: String(payload.view || ((Array.isArray(payload.packs) && payload.packs.length) || (Array.isArray(payload.plugins) && payload.plugins.length) ? "full" : "shell")),
    ok: payload.ok !== false,
    directory: payload.directory && typeof payload.directory === "object" ? payload.directory : null,
    packs: Array.isArray(payload.packs) ? payload.packs : [],
    plugins: Array.isArray(payload.plugins) ? payload.plugins : [],
    standalonePlugins: Array.isArray(payload.standalone_plugins) ? payload.standalone_plugins : [],
    frontendViews: Array.isArray(payload.frontend_views) ? payload.frontend_views : [],
    projectTools: Array.isArray(payload.project_tools) ? payload.project_tools : [],
    workbenchEntries: Array.isArray(payload.workbench_entries) ? payload.workbench_entries : [],
    workbenchSurfaces: Array.isArray(payload.workbench_surfaces) ? payload.workbench_surfaces : [],
    workspaceFileTypes: Array.isArray(payload.workspace_file_types) ? payload.workspace_file_types : [],
    workspaceActions: Array.isArray(payload.workspace_actions) ? payload.workspace_actions : [],
    failures: Array.isArray(payload.failures) ? payload.failures : [],
    attachedApplicationPacks: Array.isArray(payload.attached_application_packs) ? payload.attached_application_packs : [],
    applicationRestartRequired: payload.application_restart_required === true,
    reload: payload.reload && typeof payload.reload === "object" ? payload.reload : null,
    error: "",
    request: pending || "",
  }, islandFields)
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

function PluginView(props) {
  var payload = props.payload && typeof props.payload === "object" ? props.payload : {}
  var packId = String(payload.packId || payload.pack_id || "")
  var viewId = String(payload.viewId || payload.view_id || "")
  var projectId = String(props.projectId || payload.projectId || payload.project_id || "")
  var instanceId = String(payload.instanceId || payload.instance_id || "default")
  var iframeRef = useRef(null)
  var [registry, setRegistry] = useState(function () { return PluginFrontendService.snapshot() })

  useEffect(function () { return PluginFrontendService.subscribe(setRegistry) }, [])
  var view = useMemo(function () {
    return (registry.frontendViews || []).find(function (item) {
      return String(item && item.pack_id || "") === packId
        && String(item && item.id || "") === viewId
    }) || null
  }, [registry, packId, viewId])

  useEffect(function () {
    function post(message) {
      var frame = iframeRef.current
      if (frame && frame.contentWindow) frame.contentWindow.postMessage(message, "*")
    }
    function currentTheme() {
      return document.documentElement.dataset.theme === "light" ? "light" : "dark"
    }
    function postTheme() {
      post({ source: "cyrene-host", type: "theme", theme: currentTheme() })
    }
    function onMessage(event) {
      var frame = iframeRef.current
      if (!frame || event.source !== frame.contentWindow) return
      if (event.origin !== window.location.origin && event.origin !== "null") return
      var message = event.data && typeof event.data === "object" ? event.data : {}
      if (message.source !== "cyrene-plugin") return
      if (message.type === "interaction") {
        window.dispatchEvent(new CustomEvent("cyrene:plugin-view-interaction", {
          detail: { packId: packId, viewId: viewId, instanceId: instanceId },
        }))
        return
      }
      if (handlePluginStateOrIslandMessage(PluginFrontendService, message, packId, projectId, props.onStateChange)) return
      if (message.type === "host-call") {
        var hostRequestId = String(message.requestId || "")
        var hostCapabilities = Array.isArray(view && view.host_capabilities)
          ? view.host_capabilities.map(String) : []
        var hostMethod = String(message.method || "")
        var hostResult
        try {
          if (hostCapabilities.indexOf("clipboard_text") < 0) throw new Error("Plugin host capability denied.")
          if (hostMethod === "clipboard.readText") {
            if (!window.cyrene || typeof window.cyrene.readClipboardText !== "function") throw new Error("Clipboard host unavailable.")
            hostResult = window.cyrene.readClipboardText()
          } else if (hostMethod === "clipboard.writeText") {
            if (!window.cyrene || typeof window.cyrene.writeClipboardText !== "function") throw new Error("Clipboard host unavailable.")
            hostResult = window.cyrene.writeClipboardText(String(message.args && message.args.text || "").slice(0, 1024 * 1024))
          } else {
            throw new Error("Plugin host method is not supported.")
          }
        } catch (error) {
          post({ source: "cyrene-host", type: "host-response", requestId: hostRequestId, ok: false, error: String(error && error.message || error) })
          return
        }
        Promise.resolve(hostResult).then(function (value) {
          var result = hostMethod === "clipboard.readText"
            ? String(value || "").slice(0, 1024 * 1024) : value
          post({ source: "cyrene-host", type: "host-response", requestId: hostRequestId, ok: true, result: result })
        }).catch(function (error) {
          post({ source: "cyrene-host", type: "host-response", requestId: hostRequestId, ok: false, error: String(error && error.message || error) })
        })
        return
      }
      if (message.type !== "call") return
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
          body: JSON.stringify({
            method: String(message.method || ""),
            args: message.args,
            project_id: projectId,
          }),
          toast: false,
          timeout: requestTimeout,
        }
      ).then(function (response) {
        post({ source: "cyrene-host", type: "response", requestId: requestId, ok: true, result: response && response.result })
      }).catch(function (error) {
        post({
          source: "cyrene-host",
          type: "response",
          requestId: requestId,
          ok: false,
          error: workbenchServices.api().errorText(error),
          code: String(error && error.code || ""),
          status: Number(error && error.status || 0),
        })
      })
    }
    window.addEventListener("message", onMessage)
    var themeObserver = new MutationObserver(postTheme)
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] })
    return function () {
      window.removeEventListener("message", onMessage)
      themeObserver.disconnect()
    }
  }, [packId, projectId, instanceId, props.onStateChange, view])

  var pluginViewCommand = payload.state && payload.state.pluginViewCommand
  var pluginViewCommandId = String(pluginViewCommand && pluginViewCommand.id || "")
  useEffect(function () {
    if (!pluginViewCommandId || !iframeRef.current || !iframeRef.current.contentWindow) return
    iframeRef.current.contentWindow.postMessage({
      source: "cyrene-host",
      type: "command",
      command: pluginViewCommand,
    }, "*")
    if (typeof props.onStateChange === "function") {
      window.setTimeout(function () { props.onStateChange({ pluginViewCommand: null }) }, 0)
    }
  }, [pluginViewCommandId])

  if (registry.loading && !registry.loaded) {
    return <div className="wbc-plugin-view-state" role="status">{pluginLocalizedField({ title: "Loading Plugin…", i18n: { zh: { title: "正在加载插件…" } } }, "title")}</div>
  }
  if (!view) {
    return <div className="wbc-plugin-view-state" role="status">
      <strong>{payload.title || viewId || packId || pluginLocalizedField({ title: "Plugin", i18n: { zh: { title: "插件" } } }, "title")}</strong>
      <span>{pluginLocalizedField({ title: "This Plugin view is disabled or unavailable.", i18n: { zh: { title: "该插件视图已禁用或不可用。" } } }, "title")}</span>
    </div>
  }
  var entry = String(view.entry || "")
  var src = "/api/plugins/packs/" + encodeURIComponent(packId) + "/assets/"
    + entry.split("/").map(encodeURIComponent).join("/")
  var iframeAllow = (Array.isArray(view.iframe_permissions) ? view.iframe_permissions : [])
    .map(String).filter(Boolean).join("; ")
  return <iframe
    ref={iframeRef}
    className="wbc-plugin-view-frame"
    src={src}
    title={pluginLocalizedField(view, "title") || viewId || packId}
    sandbox="allow-scripts allow-forms allow-modals allow-downloads allow-popups"
    allow={iframeAllow || undefined}
    onLoad={function () {
      if (!iframeRef.current || !iframeRef.current.contentWindow) return
      iframeRef.current.contentWindow.postMessage({
        source: "cyrene-host",
        type: "init",
        context: {
          packId: packId,
          projectId: projectId,
          viewId: viewId,
          instanceId: instanceId,
          language: String(document.documentElement.lang || navigator.language || "en"),
          theme: document.documentElement.dataset.theme === "light" ? "light" : "dark",
          state: payload.state == null ? null : payload.state,
        },
      }, "*")
    }}
  />
}

window.CyreneUI.plugins = window.CyreneUI.register("plugins", PluginFrontendService)

export { PluginFrontendService, PluginView, pluginLocalizedField }
