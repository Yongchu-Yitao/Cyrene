import assert from "node:assert/strict";
import test from "node:test";
import {
  buildFallbackDownloadUrl,
  clampMenuPosition,
  classifyAnchorElement,
  inferPlatform,
  isCyreneFileUrl,
  isExternalWebUrl,
  normalizeFileDescriptor,
  normalizeUrlDescriptor,
  placeSubmenuPosition,
  revealFolderLabelSpec,
} from "./model.mjs";

test("isCyreneFileUrl and isExternalWebUrl distinguish internal file endpoints from external links", () => {
  const origin = "http://127.0.0.1:8765";
  assert.equal(isCyreneFileUrl("/api/projects/p1/files/content/a.html", origin), true);
  assert.equal(isCyreneFileUrl("/api/workbench/uploads/abc_doc.pdf", origin), true);
  assert.equal(isCyreneFileUrl("/api/workbench/exports/out.md", origin), true);
  assert.equal(isCyreneFileUrl("/api/workbench/chats/c1/files/sub/file.txt", origin), true);
  assert.equal(isCyreneFileUrl("/api/workbench/library/items/i1/raw?workspace=p1", origin), true);
  assert.equal(isCyreneFileUrl("http://127.0.0.1:8765/api/projects/p1/files/content/a.html", origin), true);

  assert.equal(isExternalWebUrl("https://example.com/guide", origin), true);
  assert.equal(isExternalWebUrl("http://localhost:3000/app", origin), true);
  assert.equal(isExternalWebUrl("mailto:team@cyrene.app", origin), true);
  assert.equal(isExternalWebUrl("http://127.0.0.1:8765/api/projects/p1/files/content/a.html", origin), false);
  assert.equal(isExternalWebUrl("javascript:alert(1)", origin), false);
  assert.equal(isExternalWebUrl("#section", origin), false);
});

test("normalizeFileDescriptor and buildFallbackDownloadUrl preserve identifiers and forced download flag", () => {
  const file = normalizeFileDescriptor(
    { name: "floating-dragon-garden.html", path: "floating-dragon-garden.html", url: "/api/projects/p1/files/content/floating-dragon-garden.html" },
    { chatId: "c1", projectId: "p1" }
  );
  assert.equal(file.name, "floating-dragon-garden.html");
  assert.equal(file.projectId, "p1");
  assert.equal(file.chatId, "c1");
  assert.equal(file.isDirectory, false);
  assert.equal(buildFallbackDownloadUrl(file), "/api/projects/p1/files/content/floating-dragon-garden.html?download=1");

  const dir = normalizeFileDescriptor({ name: "src", path: "src", kind: "directory" }, { projectId: "p1" });
  assert.equal(dir.isDirectory, true);
  assert.equal(buildFallbackDownloadUrl(dir), "");
});

test("normalizeUrlDescriptor detects distinct visible link text", () => {
  const titled = normalizeUrlDescriptor({ url: "https://example.com/docs", text: "Documentation" });
  assert.equal(titled.text, "Documentation");

  const raw = normalizeUrlDescriptor({ url: "https://example.com/docs", text: "https://example.com/docs/" });
  assert.equal(raw.text, "");
});

test("classifyAnchorElement classifies file links and web URLs", () => {
  const origin = "http://127.0.0.1:8765";
  const webAnchor = {
    href: "https://cyrene.dev/docs",
    textContent: "Cyrene Docs",
    getAttribute: (name) => ({ href: "https://cyrene.dev/docs", title: "" }[name] || null),
  };
  const webResult = classifyAnchorElement(webAnchor, origin);
  assert.equal(webResult.kind, "url");
  assert.equal(webResult.descriptor.url, "https://cyrene.dev/docs");
  assert.equal(webResult.descriptor.text, "Cyrene Docs");

  const fileAnchor = {
    href: "http://127.0.0.1:8765/api/workbench/uploads/123_demo.pdf",
    textContent: "demo.pdf",
    getAttribute: (name) => ({ href: "/api/workbench/uploads/123_demo.pdf", download: "demo.pdf" }[name] || null),
  };
  const fileResult = classifyAnchorElement(fileAnchor, origin);
  assert.equal(fileResult.kind, "file");
  assert.equal(fileResult.descriptor.url, "/api/workbench/uploads/123_demo.pdf");
  assert.equal(fileResult.descriptor.name, "demo.pdf");
});

test("inferPlatform, revealFolderLabelSpec, and positioning clamp inside viewport", () => {
  assert.equal(inferPlatform("darwin"), "darwin");
  assert.equal(inferPlatform("win32"), "win32");
  assert.equal(revealFolderLabelSpec("darwin").key, "fileMenu.revealInFinder");
  assert.equal(revealFolderLabelSpec("win32").key, "fileMenu.revealInFolder");

  assert.deepEqual(clampMenuPosition(990, 750, 224, 220, 1000, 760), { left: 768, top: 532 });
  const subRight = placeSubmenuPosition({ left: 100, right: 324, top: 200 }, 236, 180, 1000, 760);
  assert.equal(subRight.left, 328);
  const subFlip = placeSubmenuPosition({ left: 760, right: 984, top: 200 }, 236, 180, 1000, 760);
  assert.equal(subFlip.left, 520);
});
