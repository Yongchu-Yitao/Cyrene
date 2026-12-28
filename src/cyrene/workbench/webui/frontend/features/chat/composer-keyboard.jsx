import { workbenchServices } from "../../shared/runtime/services.jsx"

export function handleComposerKey(event, { slashDraftOpen, slashItems, slashActiveIndex, mentionDraftOpen, mentionItems, mentionActiveIndex, draft, setSlashActiveIndex, chooseSlashCommand, setSlashDismissedDraft, setMentionActiveIndex, chooseMentionAgent, setMentionDismissedDraft, submit, setToolsOpen, setModelOpen, setModelPanel }) {
  if (handleMentionKey(event, { mentionDraftOpen, mentionItems, mentionActiveIndex, draft, setMentionActiveIndex, chooseMentionAgent, setMentionDismissedDraft })) return;
  if (handleSlashKey(event, { slashDraftOpen, slashItems, slashActiveIndex, draft, setSlashActiveIndex, chooseSlashCommand, setSlashDismissedDraft })) return;
  var sc = workbenchServices.shortcuts();
  if (sc && sc.matches(event, "composer-send")) {
    if (event.nativeEvent && event.nativeEvent.isComposing) return; // IME guard
    event.preventDefault();
    submit();
    return;
  }
  if (sc && sc.matches(event, "composer-newline")) {
    // Allow the textarea's default Shift+Enter behavior (insert newline).
    return;
  }
  // Fallback when the shortcut module is unavailable: plain Enter sends,
  // Shift/Cmd/Ctrl+Enter inserts a newline.
  if (!sc && event.key === "Enter" && !event.shiftKey && !event.metaKey && !event.ctrlKey) {
    if (event.nativeEvent && event.nativeEvent.isComposing) return; // IME guard
    event.preventDefault();
    submit();
    return;
  }
  if (event.key === "Escape") {
    setToolsOpen(false);
    setModelOpen(false);
    setModelPanel("root");
  }
}


function handleMentionKey(event, { mentionDraftOpen, mentionItems, mentionActiveIndex, draft, setMentionActiveIndex, chooseMentionAgent, setMentionDismissedDraft }) {
  if (mentionDraftOpen && mentionItems && mentionItems.length && !event.metaKey && !event.ctrlKey && !event.altKey) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      var direction = event.key === "ArrowDown" ? 1 : -1;
      setMentionActiveIndex(function (current) {
        return (current + direction + mentionItems.length) % mentionItems.length;
      });
      return true;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      if (event.nativeEvent && event.nativeEvent.isComposing) return true;
      event.preventDefault();
      chooseMentionAgent(mentionItems[Math.min(mentionActiveIndex, mentionItems.length - 1)]);
      return true;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      setMentionDismissedDraft(draft);
      return true;
    }
  }
  return false;
}

function handleSlashKey(event, { slashDraftOpen, slashItems, slashActiveIndex, draft, setSlashActiveIndex, chooseSlashCommand, setSlashDismissedDraft }) {
  if (slashDraftOpen && slashItems.length && !event.metaKey && !event.ctrlKey && !event.altKey) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      var direction = event.key === "ArrowDown" ? 1 : -1;
      setSlashActiveIndex(function (current) {
        return (current + direction + slashItems.length) % slashItems.length;
      });
      return true;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      if (event.nativeEvent && event.nativeEvent.isComposing) return true;
      event.preventDefault();
      var triggers = { Tab: "tab", Enter: "enter" };
      chooseSlashCommand(slashItems[Math.min(slashActiveIndex, slashItems.length - 1)], triggers[event.key]);
      return true;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      setSlashDismissedDraft(draft);
      return true;
    }
  }
  return false;
}
