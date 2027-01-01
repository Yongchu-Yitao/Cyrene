import assert from "node:assert/strict"
import test from "node:test"
import {
  collectImmediateTabCenterFiles,
  filterTabCenterSessions,
  formatTabCenterRelativeTime,
  mergeTabCenterFiles,
  normalizeTabCenterChatFiles,
  selectRecentChatSessionsForFiles,
  tabCenterAttachmentSource,
  tabCenterCitationFile,
  tabCenterFileExtension,
  tabCenterFileTone,
  tabCenterSessionBuckets,
} from "../features/shell/tab-center-files.mjs"

test("tabCenterSessionBuckets separates urgent, failed, and regular sessions cleanly and limits urgent to last 7 days", () => {
  const now = Date.parse("2027-01-01T14:00:00Z");
  const buckets = tabCenterSessionBuckets([
    { id: "done-1", kind: "chat", title: "Done", updatedAt: "2027-01-01T10:00:00Z", activity: { phase: "completed" } },
    { id: "pin-1", kind: "chat", title: "Pinned", updatedAt: "2027-01-01T08:00:00Z", pinned: true, activity: { phase: "cancelled" } },
    { id: "fail-1", kind: "chat", title: "Failed", updatedAt: "2027-01-01T11:00:00Z", activity: { phase: "failed" } },
    { id: "run-1", kind: "chat", title: "Running", updatedAt: "2027-01-01T12:00:00Z", activity: { phase: "running", isLive: true } },
    { id: "attn-recent", kind: "chat", title: "Needs input", updatedAt: "2026-12-28T09:00:00Z", activity: { phase: "attention" } },
    { id: "attn-stale", kind: "chat", title: "Old needs input", updatedAt: "2026-08-11T09:00:00Z", activity: { phase: "attention" } },
  ], now);

  assert.deepEqual(buckets.urgent.map((i) => i.id), ["attn-recent", "run-1"]);
  assert.deepEqual(buckets.failed.map((i) => i.id), ["fail-1"]);
  assert.deepEqual(buckets.regular.map((i) => i.id), ["pin-1", "done-1", "attn-stale"]);
});

test("filterTabCenterSessions supports active, pinned, failed, and all filters", () => {
  const now = Date.parse("2027-01-01T14:00:00Z");
  const items = [
    { id: "a", pinned: true, updatedAt: "2027-01-01T10:00:00Z", activity: { phase: "completed" } },
    { id: "b", pinned: false, updatedAt: "2027-01-01T10:00:00Z", activity: { phase: "running" } },
    { id: "c", pinned: false, updatedAt: "2026-12-29T10:00:00Z", activity: { phase: "attention" } },
    { id: "c-old", pinned: false, updatedAt: "2026-08-30T10:00:00Z", activity: { phase: "attention" } },
    { id: "d", pinned: false, updatedAt: "2027-01-01T10:00:00Z", activity: { phase: "failed" } },
  ];
  assert.deepEqual(filterTabCenterSessions(items, "all", now).map((i) => i.id), ["a", "b", "c", "c-old", "d"]);
  assert.deepEqual(filterTabCenterSessions(items, "active", now).map((i) => i.id), ["b", "c"]);
  assert.deepEqual(filterTabCenterSessions(items, "pinned", now).map((i) => i.id), ["a"]);
  assert.deepEqual(filterTabCenterSessions(items, "failed", now).map((i) => i.id), ["d"]);
});

test("selectRecentChatSessionsForFiles prioritizes active chat, live chats, then same project", () => {
  const sessions = [
    { id: "other-old", kind: "chat", projectId: "p2", updatedAt: "2027-01-01T01:00:00Z", activity: { phase: "completed" } },
    { id: "other-new", kind: "chat", projectId: "p2", updatedAt: "2027-01-01T09:00:00Z", activity: { phase: "completed" } },
    { id: "same-proj", kind: "chat", projectId: "p1", updatedAt: "2027-01-01T05:00:00Z", activity: { phase: "completed" } },
    { id: "live-chat", kind: "chat", projectId: "p3", updatedAt: "2027-01-01T04:00:00Z", activity: { phase: "running" } },
    { id: "active-chat", kind: "chat", projectId: "p1", updatedAt: "2027-01-01T03:00:00Z", activity: { phase: "completed" } },
    { id: "file-tab", kind: "file", projectId: "p1", updatedAt: "2027-01-01T10:00:00Z", activity: { phase: "idle" } },
  ];
  const chosen = selectRecentChatSessionsForFiles(sessions, "active-chat", "p1", 4);
  assert.deepEqual(chosen.map((i) => i.id), ["active-chat", "live-chat", "same-proj", "other-new"]);
});

test("normalizeTabCenterChatFiles and mergeTabCenterFiles deduplicate and prioritize current chat files", () => {
  const ownerA = { id: "c1", kind: "chat", title: "Eval", projectId: "p1", updatedAt: "2027-01-01T10:00:00Z" };
  const ownerB = { id: "c2", kind: "chat", title: "Other", projectId: "p2", updatedAt: "2027-01-01T12:00:00Z" };
  const listA = normalizeTabCenterChatFiles(ownerA, {
    id: "c1",
    messages: [
      { role: "user", attachments: [{ name: "notes.md", path: "docs/notes.md" }] },
      { role: "assistant", attachments: [{ name: "notes.md", path: "docs/notes.md" }] },
    ],
    files: [{ path: "src/app.jsx" }],
  }, "c1", "p1");
  const listB = normalizeTabCenterChatFiles(ownerB, {
    id: "c2",
    messages: [{ role: "assistant", attachments: [{ name: "paper.pdf", url: "/files/paper.pdf" }] }],
    files: [],
  }, "c1", "p1");

  const merged = mergeTabCenterFiles([listA, listB]);
  assert.equal(merged.length, 3);
  assert.equal(merged[0].isCurrentChat, true);
  assert.equal(merged[1].isCurrentChat, true);
  assert.equal(merged[2].name, "paper.pdf");
  const notes = merged.find((f) => f.name === "notes.md");
  assert.equal(notes.role, "output");
  assert.equal(notes.file.url, "/api/workbench/chats/c1/files/docs/notes.md");
  assert.equal(tabCenterFileExtension(notes.file), "MD");
  assert.equal(tabCenterFileTone("MD"), "cyan");
});

test("collectImmediateTabCenterFiles includes open file tabs and pinned file resources immediately", () => {
  const sessions = [
    { id: "c1", kind: "chat", title: "Main chat", projectId: "p1", updatedAt: "2027-01-01T10:00:00Z" },
    { id: "f1", kind: "file", title: "topbar.jsx", ownerChatId: "c1", projectId: "p1", updatedAt: "2027-01-01T11:00:00Z", payload: { path: "frontend/topbar.jsx", name: "topbar.jsx" } },
  ];
  const pinned = [
    { kind: "file", ownerSessionId: "c1", ownerProjectId: "p1", title: "spec.pdf", path: "docs/spec.pdf" },
  ];
  const immediate = collectImmediateTabCenterFiles(sessions, pinned, "c1", "p1", null);
  assert.deepEqual(immediate.map((f) => f.name), ["topbar.jsx", "spec.pdf"]);
  assert.equal(immediate[0].role, "open");
});

test("formatTabCenterRelativeTime formats concise relative labels", () => {
  const now = Date.parse("2027-01-01T12:00:00Z");
  const t = (_k, params, fallback) => {
    const raw = typeof params === "string" ? params : fallback;
    if (params && typeof params === "object" && "count" in params) {
      return raw.replace("{count}", String(params.count));
    }
    return raw;
  };
  assert.equal(formatTabCenterRelativeTime("2027-01-01T11:59:45Z", now, t), "Just now");
  assert.equal(formatTabCenterRelativeTime("2027-01-01T11:42:00Z", now, t), "18m ago");
  assert.equal(formatTabCenterRelativeTime("2027-01-01T09:00:00Z", now, t), "3h ago");
  assert.equal(formatTabCenterRelativeTime("2026-12-31T10:00:00Z", now, t), "Yesterday");
});

test("relative files stay separate across workspace overrides and prefer the current chat in one workspace", () => {
  function list(id, workspaceOverride, updatedAt) {
    return normalizeTabCenterChatFiles(
      { id, projectId: "p", updatedAt },
      { workspaceOverride, files: [{ path: "report.txt" }] },
      "a", "p"
    );
  }
  const current = list("a", "/work/a", "2027-01-01");
  const other = list("b", "/work/b", "2027-01-03");
  const newer = list("c", "/work/a/", "2027-01-02");
  for (const lists of [[current, newer, other], [other, newer, current]]) {
    assert.deepEqual(mergeTabCenterFiles(lists).map((item) => item.file.url), [
      "/api/workbench/chats/a/files/report.txt",
      "/api/workbench/chats/b/files/report.txt",
    ]);
  }
});

test("open tabs and public pins use the same workspace keys as indexed chat files", () => {
  const sessions = [
    { kind: "file", ownerChatId: "a", projectId: "p", payload: { path: "a b.txt" } },
    { kind: "chat", id: "a", projectId: "p", source: { workspaceOverride: "/work/a" } },
    { kind: "chat", id: "b", projectId: "p", source: { workspaceOverride: "/work/b" } },
  ];
  const pins = [{ kind: "file", ownerSessionId: "b", ownerProjectId: "p",
    file: { name: "a b.txt", url: "/api/workbench/chats/b/files/a%20b.txt" } }];
  const peek = (id) => ({ workspaceOverride: "/work/" + id, files: [{ path: "a b.txt" }] });
  const initial = collectImmediateTabCenterFiles(sessions, pins, "a", "p", null);
  const hydrated = collectImmediateTabCenterFiles(sessions, pins, "a", "p", peek);
  assert.deepEqual(initial.map((f) => f.ownerChatId), ["a", "b"]);
  assert.deepEqual(hydrated.map((f) => f.key), initial.map((f) => f.key));
  assert.equal(hydrated[0].role, "open");
});

test("cross-chat citations upload the original workspace bytes before attaching to a different draft", async () => {
  const [entry] = normalizeTabCenterChatFiles(
    { id: "source", projectId: "p" },
    { workspaceOverride: "/work/source", files: [{ path: "docs/a b.txt" }] },
    "target", "p"
  );
  const dragSource = tabCenterAttachmentSource(entry);
  assert.equal(dragSource.path, undefined);
  assert.equal(dragSource.url, "/api/workbench/chats/source/files/docs/a%20b.txt");
  const managed = { name: "a b.txt", path: "/uploads/managed.txt", id: "new" };
  const file = await tabCenterCitationFile(entry, async (url) => {
    assert.equal(url, "/api/workbench/chats/source/files/docs/a%20b.txt");
    return new Response("source bytes");
  }, async ([upload]) => {
    assert.equal(upload.name, "a b.txt");
    assert.equal(await upload.text(), "source bytes");
    return [managed];
  });
  assert.equal(file, managed);
  assert.equal(entry.file.path, "docs/a b.txt");
  assert.equal(await tabCenterCitationFile({ file }, assert.fail, assert.fail), managed);
});

test("failed source reads or uploads never return an unresolved workspace file to the draft", async () => {
  const entry = { name: "report.txt", file: { path: "report.txt", url: "/source" } };
  await assert.rejects(tabCenterCitationFile(entry, async () => new Response(null, { status: 404 }), assert.fail), /404/);
  await assert.rejects(tabCenterCitationFile(entry, async () => new Response("data"), async () => []), /Missing uploaded file/);
});
