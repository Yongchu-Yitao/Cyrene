import { useWbcRef, useWbcLayoutEffect } from "../../workbench-chat.jsx"
import { protectTranscriptResize } from "./transcript-resize.mjs"

export function useMainTranscriptResize(scrollRef, mainRef, stickRef, chatId) {
  var resizeAvoidanceRef = useWbcRef(null);
  useWbcLayoutEffect(function () {
    var thread = scrollRef.current;
    var page = mainRef.current && mainRef.current.closest(".wbc-page");
    if (!thread || !page) return undefined;
    return protectTranscriptResize(thread, page, function () { return stickRef.current; }, function () { if (resizeAvoidanceRef.current) resizeAvoidanceRef.current(); }, chatId);
  }, [chatId]);
  return resizeAvoidanceRef;
}

export function useSplitTranscriptResize(scrollRef, splitRef, sticking, chatId, loading, messages, running, streamText) {
  useWbcLayoutEffect(function () {
    var thread = scrollRef.current;
    var page = splitRef.current && splitRef.current.closest(".wbc-page");
    if (!thread) return undefined;
    sticking.current = true;
    return page ? protectTranscriptResize(thread, page, function () { return sticking.current; }, undefined, chatId) : undefined;
  }, [chatId]);

  useWbcLayoutEffect(function () {
    var el = scrollRef.current;
    if (el && sticking.current) el.scrollTop = el.scrollHeight;
  }, [messages, loading, running, streamText]);


}
