export function acceptsAssistantScope(chat, isolated) {
  if (chat && chat.kind === "side-chat") return false;
  const managed = chat.kind === "personal-assistant" || chat.kind === "assistant-task";
  return Boolean(isolated) === managed;
}
