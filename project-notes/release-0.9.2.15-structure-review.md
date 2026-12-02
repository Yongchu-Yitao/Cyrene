# 0.9.2.15 structural review

Reviewed the four-line question-label helper in conversation.jsx. It centralizes readable label/title selection with the existing option-value fallback for chat, sidebar and voice consumers. Submission remains based on the existing value helper. The helper belongs alongside the existing question-option helpers.

Only this scoped module budget changes, from 2598 to 2602 lines. Global limits and checkers remain unchanged. No runtime behavior is modified to satisfy structure validation.
