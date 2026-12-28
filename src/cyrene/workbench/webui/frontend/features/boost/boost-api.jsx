/** HTTP client and live SSE hook for Cyrene Boost task groups. */

import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useCallback, useEffect, useRef, useState } = React;

// Match the scheduler's reserved worker slots. The commander can work
// in parallel, but never consumes a delegated slot.
export function boostSlotUsage(group) {
  if (!group || !group.effective_concurrency || !["running", "blocked"].includes(group.status)) return "";
  var used = (group.tasks || []).filter(function (task) {
    return !task.is_self_work && ["starting", "running", "awaiting_user", "stopping"].includes(task.status);
  }).length;
  return used + "/" + group.effective_concurrency;
}

function apiBase(path) {
  return path;
}

async function boostJsonFetch(url, options) {
  var res = await fetch(apiBase(url), Object.assign({
    headers: { "Content-Type": "application/json" },
  }, options || {}));
  var data = await res.json().catch(function () { return {}; });
  if (!res.ok) {
    throw new Error(String((data && data.error) || ("HTTP " + res.status)));
  }
  return data;
}

export function fetchBoostGroups(ownerSessionId, signal) {
  if (!ownerSessionId) return Promise.resolve({ groups: [] });
  return boostJsonFetch(
    "/api/workbench/boost/groups?owner_session_id=" + encodeURIComponent(ownerSessionId),
    signal ? { signal: signal } : undefined,
  );
}

export function fetchBoostGroup(groupId, signal) {
  if (!groupId) return Promise.resolve({ group: null });
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId),
    signal ? { signal: signal } : undefined,
  );
}

export function sendBoostGroupMessage(groupId, content, targets) {
  return boostJsonFetch("/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/messages", {
    method: "POST",
    body: JSON.stringify({
      content: content,
      targets: Array.isArray(targets) ? targets : [],
      client_request_id: "boost_ui_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8),
    }),
  });
}

export function retryBoostTask(groupId, taskKey) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/tasks/" + encodeURIComponent(taskKey) + "/retry",
    { method: "POST", body: JSON.stringify({}) },
  );
}

export function stopBoostTask(groupId, taskKey) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/tasks/" + encodeURIComponent(taskKey) + "/stop",
    { method: "POST", body: JSON.stringify({}) },
  );
}

export function stopBoostGroup(groupId) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/stop",
    { method: "POST", body: JSON.stringify({}) },
  );
}

export function answerBoostApproval(groupId, taskKey, questionId, answer) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/tasks/" + encodeURIComponent(taskKey) + "/approval",
    { method: "POST", body: JSON.stringify({ question_id: questionId, answer: answer }) },
  );
}

export function fetchWorkbenchExecutors() {
  return boostJsonFetch("/api/workbench/executors").then(function (data) {
    return Array.isArray(data && data.executors) ? data.executors : [];
  });
}

export function reassignBoostTask(groupId, taskKey, executorId) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/tasks/" + encodeURIComponent(taskKey) + "/reassign",
    { method: "POST", body: JSON.stringify({ executor_id: executorId }) },
  );
}

export function mergeBoostTask(groupId, taskKey) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/tasks/" + encodeURIComponent(taskKey) + "/merge",
    { method: "POST", body: JSON.stringify({}) },
  );
}

export function switchBoostCommander(groupId, executorId) {
  return boostJsonFetch(
    "/api/workbench/boost/groups/" + encodeURIComponent(groupId) + "/commander",
    { method: "POST", body: JSON.stringify({ executor_id: executorId }) },
  );
}

export function useWorkbenchExecutors() {
  var [executors, setExecutors] = useState(function () {
    return [{ executorId: "cyrene", displayName: "Cyrene", isBuiltin: true, available: true }];
  });
  useEffect(function () {
    var cancelled = false;
    function load() {
      fetchWorkbenchExecutors().then(function (list) {
        if (!cancelled && list.length) setExecutors(list);
      }).catch(function () {});
    }
    load();
    window.addEventListener("cyrene:agents-changed", load);
    return function () {
      cancelled = true;
      window.removeEventListener("cyrene:agents-changed", load);
    };
  }, []);
  return executors;
}

function collectTaskSessionIds(groups) {
  var ids = new Set();
  (Array.isArray(groups) ? groups : []).forEach(function (g) {
    (Array.isArray(g && g.tasks) ? g.tasks : []).forEach(function (t) {
      if (t && t.session_id) ids.add(String(t.session_id));
    });
  });
  return ids;
}

var boostGroupsCache = new Map();
var boostGroupCache = new Map();
var BOOST_CACHE_LIMIT = 64;

function setBoundedCache(map, key, value) {
  if (map.has(key)) map.delete(key);
  map.set(key, value);
  if (map.size > BOOST_CACHE_LIMIT) map.delete(map.keys().next().value);
}

function readCachedGroups(ownerSessionId) {
  var key = String(ownerSessionId || "");
  if (!key || !boostGroupsCache.has(key)) return [];
  return boostGroupsCache.get(key) || [];
}

function readCachedGroup(groupId) {
  var key = String(groupId || "");
  return key && boostGroupCache.has(key) ? boostGroupCache.get(key) : null;
}

function cacheGroupsList(ownerSessionId, list) {
  var key = String(ownerSessionId || "");
  if (!key) return;
  setBoundedCache(boostGroupsCache, key, list);
  list.forEach(function (g) {
    if (g && g.group_id) setBoundedCache(boostGroupCache, String(g.group_id), g);
  });
}

function isAbortError(err) {
  return Boolean(err && err.name === "AbortError");
}

function abortCurrentRequest(abortRef) {
  if (abortRef.current) {
    try { abortRef.current.abort(); } catch (_) {}
    abortRef.current = null;
  }
}

function clearRetryTimer(timerRef) {
  if (timerRef.current) {
    clearTimeout(timerRef.current);
    timerRef.current = null;
  }
}

export function useBoostGroups(ownerSessionId) {
  var ownerKey = String(ownerSessionId || "");
  var [groups, setGroups] = useState(function () { return readCachedGroups(ownerKey); });
  var mountedRef = useRef(true);
  var activeOwnerRef = useRef(ownerKey);
  var reqSeqRef = useRef(0);
  var abortRef = useRef(null);
  var retryTimerRef = useRef(null);
  var workerIdsRef = useRef(collectTaskSessionIds(readCachedGroups(ownerKey)));

  var refresh = useCallback(function (allowRetry) {
    clearRetryTimer(retryTimerRef);
    abortCurrentRequest(abortRef);
    var seq = ++reqSeqRef.current;
    var targetOwner = String(ownerSessionId || "");
    activeOwnerRef.current = targetOwner;
    if (!targetOwner) {
      setGroups([]);
      workerIdsRef.current = new Set();
      return Promise.resolve();
    }
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    abortRef.current = controller;
    return fetchBoostGroups(targetOwner, controller ? controller.signal : undefined).then(function (data) {
      if (!mountedRef.current || reqSeqRef.current !== seq || activeOwnerRef.current !== targetOwner) return;
      var next = Array.isArray(data && data.groups) ? data.groups : [];
      cacheGroupsList(targetOwner, next);
      workerIdsRef.current = collectTaskSessionIds(next);
      setGroups(next);
    }).catch(function (err) {
      if (isAbortError(err) || !mountedRef.current || reqSeqRef.current !== seq || activeOwnerRef.current !== targetOwner) return;
      if (allowRetry !== false) {
        retryTimerRef.current = setTimeout(function () {
          retryTimerRef.current = null;
          if (mountedRef.current && reqSeqRef.current === seq && activeOwnerRef.current === targetOwner) {
            refresh(false);
          }
        }, 1000);
      }
    });
  }, [ownerSessionId]);

  useEffect(function () {
    mountedRef.current = true;
    activeOwnerRef.current = ownerKey;
    var cached = readCachedGroups(ownerKey);
    workerIdsRef.current = collectTaskSessionIds(cached);
    setGroups(cached);
    refresh(true);
    return function () {
      mountedRef.current = false;
      clearRetryTimer(retryTimerRef);
      abortCurrentRequest(abortRef);
    };
  }, [ownerKey, refresh]);

  useEffect(function () {
    if (!ownerKey) return undefined;
    var events = workbenchServices.events && workbenchServices.events();
    if (!events || typeof events.subscribe !== "function") return undefined;
    var debounceTimer = null;
    var unsub = events.subscribe(function (event) {
      if (!event || event.type !== "workbench_chat_changed") return;
      var cid = String(event.chat_id || "");
      var isOwnerBoost = cid === ownerKey && (event.change === "boost_group_updated" || event.group_id);
      var isWorkerEvent = cid && workerIdsRef.current.has(cid);
      if (!isOwnerBoost && !isWorkerEvent) return;
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(function () { debounceTimer = null; refresh(false); }, 150);
    });
    return function () { if (debounceTimer) clearTimeout(debounceTimer); unsub(); };
  }, [ownerKey, refresh]);

  return { groups: groups, setGroups: setGroups, refresh: refresh };
}

export function useBoostGroup(groupId, ownerSessionId) {
  var groupKey = String(groupId || "");
  var [group, setGroup] = useState(function () { return readCachedGroup(groupKey); });
  var mountedRef = useRef(true);
  var activeGroupRef = useRef(groupKey);
  var reqSeqRef = useRef(0);
  var abortRef = useRef(null);
  var retryTimerRef = useRef(null);
  var workerIdsRef = useRef(collectTaskSessionIds(readCachedGroup(groupKey) ? [readCachedGroup(groupKey)] : []));

  var refresh = useCallback(function (allowRetry) {
    clearRetryTimer(retryTimerRef);
    abortCurrentRequest(abortRef);
    var seq = ++reqSeqRef.current;
    var targetGroup = String(groupId || "");
    activeGroupRef.current = targetGroup;
    if (!targetGroup) {
      setGroup(null);
      workerIdsRef.current = new Set();
      return Promise.resolve();
    }
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    abortRef.current = controller;
    return fetchBoostGroup(targetGroup, controller ? controller.signal : undefined).then(function (data) {
      if (!mountedRef.current || reqSeqRef.current !== seq || activeGroupRef.current !== targetGroup) return;
      var next = (data && data.group) || null;
      if (next) setBoundedCache(boostGroupCache, targetGroup, next);
      workerIdsRef.current = collectTaskSessionIds(next ? [next] : []);
      setGroup(next);
    }).catch(function (err) {
      if (isAbortError(err) || !mountedRef.current || reqSeqRef.current !== seq || activeGroupRef.current !== targetGroup) return;
      if (allowRetry !== false) {
        retryTimerRef.current = setTimeout(function () {
          retryTimerRef.current = null;
          if (mountedRef.current && reqSeqRef.current === seq && activeGroupRef.current === targetGroup) {
            refresh(false);
          }
        }, 1000);
      }
    });
  }, [groupId]);

  useEffect(function () {
    mountedRef.current = true;
    activeGroupRef.current = groupKey;
    var cached = readCachedGroup(groupKey);
    workerIdsRef.current = collectTaskSessionIds(cached ? [cached] : []);
    setGroup(cached);
    refresh(true);
    return function () {
      mountedRef.current = false;
      clearRetryTimer(retryTimerRef);
      abortCurrentRequest(abortRef);
    };
  }, [groupKey, refresh]);

  useEffect(function () {
    if (!groupKey) return undefined;
    var events = workbenchServices.events && workbenchServices.events();
    if (!events || typeof events.subscribe !== "function") return undefined;
    var debounceTimer = null;
    var unsub = events.subscribe(function (event) {
      if (!event || event.type !== "workbench_chat_changed") return;
      var cid = String(event.chat_id || "");
      var sameGroup = String(event.group_id || "") === groupKey;
      var sameOwner = ownerSessionId && cid === String(ownerSessionId);
      var isWorker = cid && workerIdsRef.current.has(cid);
      if (!sameGroup && !sameOwner && !isWorker) return;
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(function () { debounceTimer = null; refresh(false); }, 150);
    });
    return function () { if (debounceTimer) clearTimeout(debounceTimer); unsub(); };
  }, [groupKey, ownerSessionId, refresh]);

  return { group: group, refresh: refresh };
}

var openBoostGroups = new Set();
var openBoostListeners = new Set();

function emitOpenBoostGroups() {
  openBoostListeners.forEach(function (fn) {
    try { fn(); } catch (_) {}
  });
}

export function useRegisterOpenBoostGroup(groupId) {
  useEffect(function () {
    var id = String(groupId || "");
    if (!id) return undefined;
    openBoostGroups.add(id);
    emitOpenBoostGroups();
    return function () {
      openBoostGroups.delete(id);
      emitOpenBoostGroups();
    };
  }, [groupId]);
}

export function useOpenBoostGroupIds() {
  var [snapshot, setSnapshot] = useState(function () { return Array.from(openBoostGroups); });
  useEffect(function () {
    function sync() { setSnapshot(Array.from(openBoostGroups)); }
    openBoostListeners.add(sync);
    sync();
    return function () { openBoostListeners.delete(sync); };
  }, []);
  return snapshot;
}
