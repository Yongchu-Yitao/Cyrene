import json
import subprocess
from pathlib import Path

from conftest import frontend_module_source, workbench_chat_source, workbench_style_source


ROOT = Path(__file__).resolve().parent.parent


def test_pluginized_side_chat_opens_instant_draft_and_aligns_with_main_ui():
    api = frontend_module_source("features/side-chat/side-chat-api.jsx")
    controller = frontend_module_source("features/side-chat/side-chat-controller.jsx")
    pane = frontend_module_source("features/side-chat/side-chat-pane.jsx")
    panel = frontend_module_source("features/side-chat/side-chat-panel.jsx")
    page = frontend_module_source("features/chat/page.jsx")
    styles = workbench_style_source()

    assert '"/api/workbench/chats/" + encodeURIComponent(id) + "/side-chats"' in api
    assert "function createSideChatDraft" in api
    assert "isDraft: true" in api
    assert 'SIDE_CHAT_CLIENT_ACTION = "open_side_chat"' in api

    assert "useSideChatLoader" in controller
    assert "useSideChatEvents" in controller
    assert 'window.addEventListener("cyrene:side-chat-changed", onEvent)' in controller
    assert "createSideChatDraft(activeChat" in controller
    assert 'openPaneContent("side-chat", draft.id' in controller

    assert "WbcSideChatsPanel" in panel
    assert 'className="wbc-side-chat-list"' in panel
    assert "wbc-side-chat-new-btn" in panel

    assert "WorkbenchChatRuntimes" in pane
    assert "import { WbcMain, wbcIsLiveAgentRequest } from \"../chat/conversation.jsx\"" in pane
    assert "<WbcMain" in pane
    assert "<WbcConversationMessages" not in pane
    assert "<WbcComposer" not in pane
    assert "composerExcludeClientCommands: SIDE_CHAT_EXCLUDE_COMMANDS" in pane
    assert 'SIDE_CHAT_EXCLUDE_COMMANDS = ["side"]' in pane
    assert "composerAutoFocus: autoFocus !== false" in pane
    assert "autoFocus: !initialSubmission" in pane
    assert 'composerDraftNamespace: "side-chat:"' in pane
    assert "WbcSideChatHeader" in pane
    assert "WbcSideChatQuote" in pane
    assert "wbc-side-agent-split-head wbc-side-chat-head" in pane

    conversation = frontend_module_source("features/chat/conversation.jsx")
    assert "function wbcMainSurfaceOptions(surface, composerChat)" in conversation
    assert "useWbcComposerReserveHeight(mainRef, composerChat && composerChat.id, isSecondary)" in conversation
    assert "if (!isSecondary) wbcSyncAgentCursorRunning" in conversation

    assert 'pluginModules.indexOf("side_chat") >= 0' in page
    assert "function handleClientCommand" in page
    assert "SIDE_CHAT_CLIENT_ACTION" in page
    assert 'card.kind === "side-chat"' in page
    assert "<WbcSideChatPane" in page

    assert "WbcSideAgentTab" not in workbench_chat_source()
    assert "WbcSideAgentsPanel" not in workbench_chat_source()
    assert ".wbc-selection-menu-layer" in styles
    assert ".wbc-selection-menu" in styles
    assert ".wbc-selection-menu.above" not in styles
    assert ".wbc-side-chat-head" in styles
    assert ".wbc-side-chat-quote" in styles
    assert ".wbc-side-chat-list" in styles


def test_selection_menu_uses_text_fragments_and_auto_flips_placement():
    source = frontend_module_source("features/side-chat/side-chat-selection.jsx")
    styles = workbench_style_source()

    helper = "function wbcSelectionTextRect(" + source.split(
        "function wbcSelectionTextRect(", 1
    )[1].split("function selectionPlacement(", 1)[0]
    script = f"""
eval({json.dumps(helper)});
const range = {{
  getClientRects: () => [
    {{ left: 138, top: 65, right: 342, bottom: 109, width: 204, height: 44 }}
  ],
  getBoundingClientRect: () => (
    {{ left: 0, top: 20, right: 930, bottom: 109, width: 930, height: 89 }}
  )
}};
process.stdout.write(JSON.stringify(wbcSelectionTextRect(range)));
"""
    completed = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    rect = json.loads(completed.stdout)

    assert rect == {
        "left": 138,
        "top": 65,
        "right": 342,
        "bottom": 109,
        "width": 204,
        "height": 44,
    }
    assert 'placement: "below"' in source
    assert 'placement: "above"' in source
    assert "rect.left + rect.width / 2" in source
    assert "top: rect.bottom + SELECTION_MENU_MARGIN" in source
    assert "ReactDOM.createPortal" in source
    assert "), document.body)" in source
    assert "readPortalTheme" in source
    assert 'className="wb-item-context-layer wbc-selection-menu-layer"' in source
    assert 'className={"wb-item-context-menu wbc-selection-menu " + menu.placement}' in source
    assert 'role="menu"' in source
    assert 'role="menuitem"' in source
    assert 'document.addEventListener("selectionchange", handleSelectionChange)' in source
    assert "requestAnimationFrame(syncSelection)" in source
    menu_css = styles.split(".wbc-selection-menu {", 1)[1].split("}", 1)[0]
    assert "transform: translate(-50%, 0);" in menu_css
    for legacy_prop in (
        "backdrop-filter",
        "background:",
        "border:",
        "border-radius:",
        "box-shadow:",
        "padding:",
    ):
        assert legacy_prop not in menu_css
    assert ".wbc-selection-menu button" not in styles
    assert ".wbc-selection-menu svg" not in styles
    assert 'html[data-theme="dark"] .wbc-selection-menu' not in styles
