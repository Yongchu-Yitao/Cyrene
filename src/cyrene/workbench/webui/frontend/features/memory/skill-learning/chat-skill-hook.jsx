import { isEligibleForSkillReminder } from "./eligibility.mjs"
import { SkillDistillModal } from "./skill-distill-modal.jsx"

var useState = React.useState;
var useEffect = React.useEffect;
var useMemo = React.useMemo;
var h = React.createElement;

export function useChatSkillReminder({ chatId, projectId, displayMessages, running, setOpenMenu }) {
  var [modalTarget, setModalTarget] = useState(null);
  var [dismissedIds, setDismissedIds] = useState([]);
  var dismissedSet = useMemo(function () { return new Set(dismissedIds); }, [dismissedIds]);

  useEffect(function () {
    setModalTarget(null);
    setDismissedIds([]);
  }, [chatId, running]);

  var canSaveSkill = !running && Boolean(chatId);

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
    if (!canSaveSkill || !msg) return false;
    return isEligibleForSkillReminder(msg, displayMessages, {
      running: running,
      dismissedSet: dismissedSet,
    });
  }

  var modal = modalTarget ? h(SkillDistillModal, {
    projectId: modalTarget.projectId,
    initialMode: "from_chat",
    initialChatId: modalTarget.chatId,
    initialRoundIds: modalTarget.roundIds,
    autoStart: true,
    onClose: function () { setModalTarget(null); },
    onSaved: function (saved) {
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
    saveSkillModal: modal,
  };
}
