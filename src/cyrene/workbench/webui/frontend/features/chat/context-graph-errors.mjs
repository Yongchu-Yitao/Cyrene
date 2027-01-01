const GRAPH_ERROR_KEYS = [
  ['Conversation not found', 'errConversationNotFound'],
  ['Unsupported agent', 'errUnsupportedAgent'],
  ['Task document not found', 'errTaskDocumentNotFound'],
  ['Node not found', 'errNodeNotFound'],
  ['operationId is required', 'errInvalidRequest'],
  ['Operation ID was reused for a different request', 'errOperationConflict'],
  ['Source revision changed', 'errSourceChanged'],
  ['Wait for a completed turn', 'errWaitCompletedTurn'],
  ['Invalid edit scope', 'errInvalidScope'],
  ['Unknown branch operation', 'errUnknownOperation'],
  ['Task documents support explicit content revisions only', 'errTaskEditOnly'],
  ['Select a completed reply', 'errSelectCompletedReply'],
  ['Select a user message', 'errSelectUserMessage'],
  ['Only context mounts may be removed', 'errRemoveContextOnly'],
  ['References require a completed reply boundary', 'errReferenceBoundary'],
  ['Copy destination must be a completed reply', 'errCopyDestination'],
  ['Copy source is required', 'errCopySourceRequired'],
  ['Copy source changed while copying', 'errCopySourceChanged'],
  ['Copy source changed; refresh and retry', 'errCopySourceChanged'],
  ['Only ordinary user questions can be copied', 'errCopyUserOnly'],
  ['Invalid content', 'errInvalidContent'],
  ['User message cannot be empty', 'errEmptyUserMessage'],
  ['Resolve the pending question first', 'errPendingQuestion'],
  ['Unsupported editable role', 'errUnsupportedRole'],
  ['Incomplete tool group', 'errIncompleteToolGroup'],
  ['Expected a JSON object array', 'errExpectedJsonArray'],
  ['Tool result IDs must preserve the complete call group', 'errToolResultGroup'],
  ['Task document is unavailable at this boundary', 'errTaskUnavailable'],
  ['Source changed while copying; refresh and retry', 'errSourceChanged'],
  ['Revision conflict', 'errSourceChanged'],
  ['Context changed; refresh before editing', 'errSourceChanged'],
  ['Unable to read context', 'errReadFailed'],
  ['Unable to save revision', 'errSaveFailed'],
];

export function localizeGraphError(rawMessage, graphText) {
  const text = String(rawMessage || '').trim();
  if (!text) return graphText('error');
  for (const [needle, key] of GRAPH_ERROR_KEYS) {
    if (text.includes(needle)) return graphText(key);
  }
  return text;
}
