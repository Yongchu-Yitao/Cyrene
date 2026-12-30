// Match only the trailing token. Never forward the rest of the draft to a provider.
export function matchPluginMention(draft, prefix) {
  if (!prefix) return null;
  const start = draft.lastIndexOf(prefix);
  if (start < 0 || (start && !/[\s，。、；：！？(（]/.test(draft[start - 1]))) return null;
  const query = draft.slice(start + prefix.length);
  return query.length <= 64 && !/\s/.test(query) ? { start, query } : null;
}

export async function pluginMentionChoices(item, match, chatId, projectId, call) {
  const response = await call(item.pack_id, item.method, {
    item_id: item.local_id, chat_id: chatId, query: match.query,
  }, projectId);
  const rows = Array.isArray(response) ? response : response?.items;
  if (!Array.isArray(rows)) return [];
  return rows.slice(0, 20).flatMap((row, index) => {
    const text = typeof row === "string" ? row : row?.insert_text;
    if (typeof text !== "string" || !text.trim()) return [];
    return [{
      executorId: "plugin:" + item.id + ":" + index,
      displayName: typeof row.label === "string" ? row.label : text,
      insertText: text, start: match.start,
    }];
  });
}
