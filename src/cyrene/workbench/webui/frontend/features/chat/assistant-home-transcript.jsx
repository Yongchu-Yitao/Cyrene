import React, { useEffect, useRef, useState } from 'react';
import { AssistantHomeCards } from './assistant-home-cards.jsx';
import { requestCard } from './assistant-cards.jsx';
import { captureHomePosition } from './home-timeline.mjs';

const homeClientStartedAt = Date.now() / 1000;

// Only a claimed daily/time-slot display moves the home. Data updates never move it.
export function AssistantHomeTranscript({ Transcript, messages, runtime, sessionId, active, deferDisplay, onOpenFile, onOpenResult, onOpenBoost, onEditMessage, canEdit, onRetryMessage }) {
  const [position, setPosition] = useState(null);
  const [clientId] = useState(() => crypto.randomUUID());
  const shownSlot = useRef(null);
  const [claimedSlot, setClaimedSlot] = useState(null);
  const [ready, setReady] = useState(false);
  const onReady = useRef(() => setReady(true)).current;
  useEffect(() => {
    if (!active || !ready) return;
    let cancelled = false, pending = false;
    async function check() {
      if (cancelled || pending || document.hidden) return;
      pending = true;
      try {
        const result = await requestCard('/api/assistant/cards/home/display', {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client_id: clientId, started_at: homeClientStartedAt, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone}),
        });
        if (!cancelled && result.slot) setClaimedSlot(result.slot);
      } catch { /* Keep the current surface and retry on the next tick. */ }
      finally { pending = false; }
    }
    check();
    const timer = setInterval(check, 30000);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [active, ready, sessionId, clientId]);
  useEffect(() => {
    if (!active || deferDisplay || !claimedSlot || claimedSlot === shownSlot.current) return;
    function display() {
      if (document.hidden || claimedSlot === shownSlot.current) return;
      shownSlot.current = claimedSlot;
      setPosition(captureHomePosition(messages, sessionId));
    }
    if (!document.hidden) {
      display();
      return;
    }
    document.addEventListener('visibilitychange', display);
    return () => document.removeEventListener('visibilitychange', display);
  }, [active, deferDisplay, claimedSlot, messages, sessionId]);
  return <Transcript messages={messages} runtime={runtime} chatId={sessionId} onOpenFile={onOpenFile} onOpenBoost={onOpenBoost}
    onEditMessage={onEditMessage} canEdit={canEdit} onRetryMessage={onRetryMessage}
    homeInsertion={{ position, content: <AssistantHomeCards onOpenResult={onOpenResult} active={active} sessionId={sessionId} onReady={onReady} visible={!!position} /> }} />;
}
