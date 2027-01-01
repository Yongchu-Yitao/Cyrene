import { evaluateSkillReminder } from "./api.mjs"
import { findLatestSkillReminderCandidate } from "./eligibility.mjs"
import { SkillDistillModal } from "./skill-distill-modal.jsx"

var useState = React.useState;
var useEffect = React.useEffect;
var useMemo = React.useMemo;
var h = React.createElement;

var VERDICT_CACHE = new Map();
var VERDICT_CACHE_MAX = 200;

function writeVerdictCache(key, verdict) {
  if (VERDICT_CACHE.has(key)) VERDICT_CACHE.delete(key);
  VERDICT_CACHE.set(key, verdict);
  if (VERDICT_CACHE.size > VERDICT_CACHE_MAX) {
    var oldest = VERDICT_CACHE.keys().next().value;
    if (oldest !== undefined) VERDICT_CACHE.delete(oldest);
  }
}

function useSemanticSkillVerdict(chatId, projectId, candidate, enabled) {
  var candidateId = candidate ? String(candidate.msg.id || "") : "";
  var cacheKey = enabled && chatId && candidateId ? (String(chatId) + ":" + candidateId) : "";
  var [verdict, setVerdict] = useState(function () {
    return cacheKey && VERDICT_CACHE.has(cacheKey) ? VERDICT_CACHE.get(cacheKey) : null;
  });

  useEffect(function () {
    if (!cacheKey || !candidate) { setVerdict(null); return undefined; }
    if (VERDICT_CACHE.has(cacheKey)) {
      setVerdict(VERDICT_CACHE.get(cacheKey));
      return undefined;
    }
    setVerdict(null);
    var cancelled = false;
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    evaluateSkillReminder(
      Object.assign({ chat_id: String(chatId), project_id: String(projectId || "") }, candidate.payload),
      controller ? controller.signal : undefined
    ).then(function (data) {
      if (cancelled) return;
      var next = { suggest: Boolean(data && data.suggest), reason: String((data && data.reason) || "") };
      writeVerdictCache(cacheKey, next);
      setVerdict(next);
    }).catch(function () {
      if (!cancelled) setVerdict({ suggest: false, reason: "" });
    });
    return function () {
      cancelled = true;
      if (controller) { try { controller.abort(); } catch (_e) {} }
    };
  }, [cacheKey, chatId, projectId]);

  return { candidateId: candidateId, verdict: verdict };
}

export function useChatSkillReminder({ chatId, projectId, displayMessages, running, setOpenMenu }) {
  var [modalTarget, setModalTarget] = useState(null);
  var [dismissedIds, setDismissedIds] = useState([]);
  var [savedInChat, setSavedInChat] = useState(false);
  var dismissedSet = useMemo(function () { return new Set(dismissedIds); }, [dismissedIds]);

  useEffect(function () {
    setModalTarget(null);
    setDismissedIds([]);
    setSavedInChat(false);
  }, [chatId]);

  useEffect(function () {
    if (running) setModalTarget(null);
  }, [running]);

  var canSaveSkill = !running && Boolean(chatId);
  var cooledDown = savedInChat || dismissedIds.length >= 2;
  var candidate = useMemo(function () {
    if (!canSaveSkill || cooledDown) return null;
    return findLatestSkillReminderCandidate(displayMessages, {
      running: running,
      dismissedSet: dismissedSet,
      cooledDown: cooledDown,
    });
  }, [canSaveSkill, cooledDown, displayMessages, running, dismissedSet]);

  var semantic = useSemanticSkillVerdict(chatId, projectId, candidate, canSaveSkill && !cooledDown);

  function onRequestSaveSkill(msg) {
    if (setOpenMenu) setOpenMenu(null);
    if (!chatId || !msg) return;
    var roundId = String(msg.runId || msg.roundId || msg.id || "").trim();
    setModalTarget({
      chatId: String(chatId),
      projectId: String(projectId || ""),
      roundIds: roundId ? [roundId] : [],
    });
  }

  function onDismissSkillReminder(msgId) {
    var key = String(msgId || "");
    if (!key) return;
    setDismissedIds(function (prev) {
      return prev.includes(key) ? prev : prev.concat([key]);
    });
  }

  function isSkillReminderEligible(msg) {
    if (!canSaveSkill || cooledDown || !msg || !semantic.verdict || !semantic.verdict.suggest) return false;
    var key = String(msg.id || "");
    return Boolean(key && key === semantic.candidateId && !dismissedSet.has(key));
  }

  function getSkillReminderReason(msg) {
    return isSkillReminderEligible(msg) ? String((semantic.verdict && semantic.verdict.reason) || "") : "";
  }

  var modal = modalTarget ? h(SkillDistillModal, {
    projectId: modalTarget.projectId,
    initialMode: "from_chat",
    initialChatId: modalTarget.chatId,
    initialRoundIds: modalTarget.roundIds,
    autoStart: true,
    onClose: function () { setModalTarget(null); },
    onSaved: function (saved) {
      setSavedInChat(true);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("cyrene:skills-updated", { detail: { skill: saved } }));
      }
    },
  }) : null;

  return {
    canSaveSkill: canSaveSkill,
    onRequestSaveSkill: onRequestSaveSkill,
    onDismissSkillReminder: onDismissSkillReminder,
    isSkillReminderEligible: isSkillReminderEligible,
    getSkillReminderReason: getSkillReminderReason,
    saveSkillModal: modal,
  };
}
