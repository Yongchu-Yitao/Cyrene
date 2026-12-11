import { wbcT } from "../../workbench-chat.jsx"

var WBC_QUESTION_CHEVRON = <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>;

function wbcQuestionHeaderMeta(isPermission, isPlanConfirmation, hasSchemaForm) {
  if (isPermission) {
    return {
      tone: "is-permission",
      title: wbcT("workbenchChat.permissionTitle", "Authorization needed"),
      icon: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3 5 6v6c0 4.5 3 7.7 7 9 4-1.3 7-4.5 7-9V6l-7-3Z" /><path d="M12 8.5v4M12 15.5h.01" /></svg>,
    };
  }
  if (isPlanConfirmation) {
    return {
      tone: "is-plan",
      title: wbcT("workbenchChat.questionTitle", "Confirmation needed"),
      icon: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M9 6h11M9 12h11M9 18h11" /><path d="m4 6 1.2 1.2L7 5.2M4 12l1.2 1.2L7 11.2M4 18l1.2 1.2L7 17.2" /></svg>,
    };
  }
  if (hasSchemaForm) {
    return {
      tone: "is-question",
      title: wbcT("workbenchChat.questionTitle", "Confirmation needed"),
      icon: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="3.5" width="16" height="17" rx="2.5" /><path d="M8 8.5h8M8 12.5h8M8 16.5h5" /></svg>,
    };
  }
  return {
    tone: "is-question",
    title: wbcT("workbenchChat.questionTitle", "Confirmation needed"),
    icon: <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12a8.5 8.5 0 0 1-12.6 7.4L3 21l1.6-5.2A8.5 8.5 0 1 1 21 12Z" /><path d="M9.6 9.6a2.4 2.4 0 1 1 3.7 2c-.8.5-1.3 1-1.3 1.9M12 16.5h.01" /></svg>,
  };
}

export { WBC_QUESTION_CHEVRON, wbcQuestionHeaderMeta }
