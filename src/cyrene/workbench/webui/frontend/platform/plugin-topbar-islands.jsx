// Helper module for Plugin Topbar Island live state normalization, client
// sanitization, SSE subscription, and PluginView postMessage handling.

import { workbenchServices } from "../shared/runtime/services.jsx"

var ALLOWED_TONES = { accent: 1, green: 1, amber: 1, blue: 1, red: 1, neutral: 1 }
var ALLOWED_INDICATORS = { none: 1, dot: 1, pulse: 1, spinner: 1, progress: 1, equalizer: 1 }

function clampStr(value, maxLen) {
  return String(value || "").trim().slice(0, maxLen)
}

function clampRange(value, min, max, fallback) {
  var num = Number(value)
  if (!Number.isFinite(num)) return fallback
  return Math.max(min, Math.min(max, num))
}

function resolveOptionalTtl(body) {
  var raw = body.ttlMs != null ? body.ttlMs : body.ttl_ms
  var num = Number(raw)
  if (!Number.isFinite(num) || num <= 0) return null
  return Math.round(clampRange(num, 1000, 86400000, 1000))
}

function resolveBroadcastMs(body) {
  var raw = body.broadcastMs != null ? body.broadcastMs : body.broadcast_ms
  return Math.round(clampRange(raw, 800, 10000, 2800))
}

function resolvePopoverData(body) {
  if (body.popoverData && typeof body.popoverData === "object") return body.popoverData
  if (body.popover_data && typeof body.popover_data === "object") return body.popover_data
  return {}
}

function pickAllowed(value, allowed, fallback) {
  var key = clampStr(value, 16).toLowerCase()
  return allowed[key] ? key : fallback
}

function resolveOptionalProgress(body) {
  if (body.progress == null) return null
  var num = Number(body.progress)
  return Number.isFinite(num) ? clampRange(num, 0, 1, 0) : null
}

function resolveOptionalBool(value) {
  return typeof value === "boolean" ? value : null
}

function sanitizeClientTopbarIslandState(packId, islandId, raw, projectId) {
  var body = raw && typeof raw === "object" ? raw : {}
  var now = Date.now()
  var ttlMs = resolveOptionalTtl(body)
  return {
    key: packId + "/" + islandId,
    pack_id: packId,
    island_id: islandId,
    active: body.active !== false,
    project_id: clampStr(body.projectId || body.project_id || projectId, 128),
    label: clampStr(body.label, 48),
    dot_label: clampStr(body.dotLabel || body.dot_label, 24),
    badge: clampStr(body.badge, 20),
    tone: pickAllowed(body.tone, ALLOWED_TONES, ""),
    indicator: pickAllowed(body.indicator, ALLOWED_INDICATORS, "none"),
    width: pickAllowed(body.width, { dot: 1, full: 1 }, ""),
    show_icon: resolveOptionalBool(body.showIcon != null ? body.showIcon : body.show_icon),
    icon_name: clampStr(body.iconName || body.icon_name, 32),
    icon_text: clampStr(body.iconText || body.icon_text, 4),
    icon_asset: clampStr(body.iconAsset || body.icon_asset, 200),
    progress: resolveOptionalProgress(body),
    broadcast: clampStr(body.broadcast, 80),
    broadcast_ms: resolveBroadcastMs(body),
    ttl_ms: ttlMs,
    expires_at: ttlMs ? now + ttlMs : null,
    updated_at: now,
    popover_data: resolvePopoverData(body),
    state: body.state && typeof body.state === "object" ? body.state : null,
    _source: "view",
  }
}

function extractTopbarIslandFields(payload, prevState) {
  var topbarIslands = Array.isArray(payload && payload.topbar_islands) ? payload.topbar_islands : []
  return {
    topbarIslands: topbarIslands,
    topbarIslandStates: normalizeTopbarIslandStatesMap(payload, prevState, topbarIslands),
  }
}

function normalizeTopbarIslandStatesMap(payload, prevState, topbarIslands) {
  var next = {}
  var serverStates = payload && payload.topbar_island_states && typeof payload.topbar_island_states === "object"
    ? payload.topbar_island_states : {}
  Object.keys(serverStates).forEach(function (key) {
    var item = serverStates[key]
    if (item && typeof item === "object" && item.active !== false) next[key] = item
  })
  var allowedPacks = new Set((Array.isArray(topbarIslands) ? topbarIslands : []).map(function (item) {
    return String(item && item.pack_id || "")
  }))
  var prev = prevState && prevState.topbarIslandStates && typeof prevState.topbarIslandStates === "object"
    ? prevState.topbarIslandStates : {}
  Object.keys(prev).forEach(function (key) {
    var item = prev[key]
    if (!next[key] && item && item._source === "view" && allowedPacks.has(String(item.pack_id || ""))) {
      next[key] = item
    }
  })
  return next
}

function createTopbarIslandStateController(getState, commit, onRegistryChanged) {
  var attached = false

  function applyEvent(event) {
    if (!event) return
    if (event.type === "plugin_registry_changed") {
      if (typeof onRegistryChanged === "function") onRegistryChanged()
      return
    }
    if (event.type !== "plugin_topbar_island_update") return
    var packId = clampStr(event.pack_id, 128)
    var islandId = clampStr(event.island_id, 128)
    var key = clampStr(event.key || (packId && islandId ? packId + "/" + islandId : ""), 260)
    if (!key) return
    var cur = getState()
    var nextStates = Object.assign({}, cur.topbarIslandStates || {})
    if (event.state && typeof event.state === "object" && event.active !== false && event.state.active !== false) {
      nextStates[key] = event.state
    } else {
      delete nextStates[key]
    }
    commit(Object.assign({}, cur, { topbarIslandStates: nextStates }), false)
  }

  function ensureEventBridge() {
    if (attached) return
    var eventsApi = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.events
    if (!eventsApi || typeof eventsApi.subscribe !== "function") return
    attached = true
    eventsApi.subscribe(applyEvent)
  }

  function dismiss(packId, islandId) {
    var key = clampStr(packId, 128) + "/" + clampStr(islandId, 128)
    var cur = getState()
    if (!cur.topbarIslandStates || !cur.topbarIslandStates[key]) return false
    var nextStates = Object.assign({}, cur.topbarIslandStates)
    delete nextStates[key]
    commit(Object.assign({}, cur, { topbarIslandStates: nextStates }), false)
    return true
  }

  function update(packId, islandId, patch, projectId) {
    var p = clampStr(packId, 128)
    var i = clampStr(islandId, 128)
    if (!p || !i) return null
    var body = patch && typeof patch === "object" ? patch : {}
    if (body.active === false) { dismiss(p, i); return null }
    var item = sanitizeClientTopbarIslandState(p, i, body, projectId)
    var cur = getState()
    var nextStates = Object.assign({}, cur.topbarIslandStates || {})
    nextStates[item.key] = item
    commit(Object.assign({}, cur, { topbarIslandStates: nextStates }), false)
    return item
  }

  function sync() {
    return workbenchServices.api().json("/api/plugins/topbar-islands", { toast: false }).then(function (payload) {
      var cur = getState()
      var merged = normalizeTopbarIslandStatesMap({ topbar_island_states: payload && payload.states }, cur, cur.topbarIslands)
      return commit(Object.assign({}, cur, { topbarIslandStates: merged }), false)
    }).catch(function () { return getState() })
  }

  return { ensureEventBridge: ensureEventBridge, update: update, dismiss: dismiss, sync: sync }
}

function handlePluginStateOrIslandMessage(service, message, packId, projectId, onStateChange) {
  if (message.type === "state") {
    if (typeof onStateChange === "function") onStateChange(message.state)
    return true
  }
  if (!packId) return false
  var islandId = clampStr(message.islandId || message.island_id, 128)
  if (message.type === "topbar-island:dismiss") {
    if (islandId) service.dismissTopbarIslandState(packId, islandId)
    return true
  }
  if (message.type === "topbar-island:update") {
    if (islandId) service.updateTopbarIslandState(packId, islandId, message.state || message, projectId)
    return true
  }
  return false
}

export {
  sanitizeClientTopbarIslandState,
  normalizeTopbarIslandStatesMap,
  extractTopbarIslandFields,
  createTopbarIslandStateController,
  handlePluginStateOrIslandMessage,
}
