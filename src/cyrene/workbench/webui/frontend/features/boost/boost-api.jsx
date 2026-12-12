/** HTTP client and live SSE hook for Cyrene Boost task groups. */

import { workbenchServices } from "../../shared/runtime/services.jsx"

var { useCallback, useEffect, useRef, useState } = React;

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

export function fetchBoostGroups(ownerSessionId) {
  if (!ownerSessionId) return Promise.resolve({ groups: [] });
  return boostJsonFetch("/api/workbench/boost/groups?owner_session_id=" + encodeURIComponent(ownerSessionId));
}

export function fetchBoostGroup(groupId) {
  if (!groupId) return Promise.resolve({ group: null });
  return boostJsonFetch("/api/workbench/boost/groups/" + encodeURIComponent(groupId));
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

function collectTaskSessionIds(groups) {
  var ids = new Set();
  (Array.isArray(groups) ? groups : []).forEach(function (g) {
    (Array.isArray(g && g.tasks) ? g.tasks : []).forEach(function (t) {
      if (t && t.session_id) ids.add(String(t.session_id));
    });
  });
  return ids;
}

export function useBoostGroups(ownerSessionId) {
  var [groups, setGroups] = useState([]);
  var mountedRef = useRef(true);
  var workerIdsRef = useRef(new Set());

  var refresh = useCallback(function () {
    if (!ownerSessionId) {
      setGroups([]);
      workerIdsRef.current = new Set();
      return Promise.resolve();
    }
    return fetchBoostGroups(ownerSessionId).then(function (data) {
      if (mountedRef.current) {
        var next = Array.isArray(data && data.groups) ? data.groups : [];
        workerIdsRef.current = collectTaskSessionIds(next);
        setGroups(next);
      }
    }).catch(function () {});
  }, [ownerSessionId]);

  useEffect(function () {
    mountedRef.current = true;
    refresh();
    return function () { mountedRef.current = false; };
  }, [refresh]);

  useEffect(function () {
    if (!ownerSessionId) return undefined;
    var events = workbenchServices.events && workbenchServices.events();
    if (!events || typeof events.subscribe !== "function") return undefined;
    return events.subscribe(function (event) {
      if (!event || event.type !== "workbench_chat_changed") return;
      var cid = String(event.chat_id || "");
      var isOwnerBoost = cid === String(ownerSessionId) && (event.change === "boost_group_updated" || event.group_id);
      var isWorkerEvent = cid && workerIdsRef.current.has(cid);
      if (isOwnerBoost || isWorkerEvent) refresh();
    });
  }, [ownerSessionId, refresh]);

  return { groups: groups, setGroups: setGroups, refresh: refresh };
}

export function useBoostGroup(groupId, ownerSessionId) {
  var [group, setGroup] = useState(null);
  var mountedRef = useRef(true);
  var workerIdsRef = useRef(new Set());

  var refresh = useCallback(function () {
    if (!groupId) {
      setGroup(null);
      workerIdsRef.current = new Set();
      return Promise.resolve();
    }
    return fetchBoostGroup(groupId).then(function (data) {
      if (mountedRef.current) {
        var next = (data && data.group) || null;
        workerIdsRef.current = collectTaskSessionIds(next ? [next] : []);
        setGroup(next);
      }
    }).catch(function () {});
  }, [groupId]);

  useEffect(function () {
    mountedRef.current = true;
    refresh();
    return function () { mountedRef.current = false; };
  }, [refresh]);

  useEffect(function () {
    if (!groupId) return undefined;
    var events = workbenchServices.events && workbenchServices.events();
    if (!events || typeof events.subscribe !== "function") return undefined;
    return events.subscribe(function (event) {
      if (!event || event.type !== "workbench_chat_changed") return;
      var cid = String(event.chat_id || "");
      var sameGroup = String(event.group_id || "") === String(groupId);
      var sameOwner = ownerSessionId && cid === String(ownerSessionId);
      var isWorker = cid && workerIdsRef.current.has(cid);
      if (sameGroup || sameOwner || isWorker) refresh();
    });
  }, [groupId, ownerSessionId, refresh]);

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
