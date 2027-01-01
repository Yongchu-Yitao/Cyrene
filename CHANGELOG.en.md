# Changelog

[中文](CHANGELOG.md) · [English](CHANGELOG.en.md)

## [0.9.5.6] - 2027-01-02

### Features and interface updates

#### 1. Conversation history and empty thinking cards

- Fixed completed thinking cards containing only whitespace or empty quote placeholders appearing in conversations, reducing execution blocks with no meaningful content.
- Aligned empty-content handling across live output, history, and expanded details. Meaningful thinking content and tool records appear in order, with execution status available for running tasks.
- Filtering blank cards keeps adjacent execution records grouped together, reducing a single task round being split into multiple blocks by empty placeholders.

#### 2. Split-pane transitions and composer display

- Improved the composer background when opening, closing, or swapping split panes, reducing chat text showing sharply through the input during transitions and making transparency blend more consistently with the panel surface.

#### 3. Task completion notifications

- Improved timely delivery of task completion notifications, reducing notices that are recorded but appear only after a later refresh.

## [0.9.5.5] - 2027-01-02

### Features and interface updates

#### 1. Plugin creation and settings

- Interface plugins can target global floating widgets, sidebars, areas above or inside the composer toolbar, before or after messages, and notification areas. Creation offers only locations that can display independently, reducing plugins that are created successfully but never appear while preserving existing plugin compatibility.
- Widgets, application plugins, inline interfaces, complete packs, and workbench pages can include a plugin settings page, bringing enable switches and configuration into application settings.
- Settings switches for newly created widgets control visibility immediately and update open interfaces without reinstalling or restarting the application.
- Plugin authoring guidance can return several related topics in one request, with expanded explanations of interface customization, settings pages, display locations, and troubleshooting.
- Installation checks interface plugin entry points and dependencies, clearly reporting missing files, obvious syntax issues, or invalid entries. Fixed valid plugins being incorrectly rejected.

#### 2. Plugin updates, loading, and troubleshooting

- Editing or reloading a plugin refreshes its interface using the latest content, including changes in related files, reducing stale components and retries that still load an older version.
- Improved coordination between updates, disabling, permission changes, and asynchronous loading. Outdated components are cleaned up and stale load results no longer replace newer state, reducing duplicates, lingering state, and updates that appear ineffective.
- Inspecting a plugin in chat can read its actual component state from open application windows, distinguishing missing permission, safe mode, not-yet-displayed components, load failures, and render failures when investigating an enabled plugin that is not visible.
- Diagnostics include whether components are displayed or hidden and where they appear, alongside recent loading and rendering errors. Existing reports remain available when an interface cannot be reached, reducing reliance on the enabled state alone.
- Recovery, reloads, and updates clear outdated errors, with separate state for each display location. Improved retry recovery and current-version identification to prevent stale errors affecting diagnosis.

#### 3. Conversation menus and content display

- Fixed opening a message menu lifting an entire long message above the composer, conversation navigation, or floating browser. Scrolled content remains behind these floating areas while the menu stays usable.
- Adjusted horizontal spacing in collapsible context details to reduce clipping along the edges of expanded content.
- Disabled action-area transitions while a message menu is open, reducing flicker, stacking changes, and unstable menu display.

## [0.9.5.4] - 2027-01-01

### Features and interface updates

#### 1. Tab Center and related files

- Reorganized Tab Center into Overview, Tabs, and Files views for active, attention-needed, failed, pinned, and recently opened content. Tabs can be filtered by state, with failed tasks in a collapsible section.
- Tab entries show project, activity, and relative time, with refined icons, selected states, pin controls, and drag handles to make returning to the right conversation easier.
- Added recent related files collected from conversation outputs, attachments, open files, and pinned resources. Switch between Related and All recent and inspect file type, source conversation, and time.
- Open, pin, or drag files into the workspace, or cite them in the current chat input. Identical paths are distinguished by workspace, with current-chat files prioritized to avoid merging files from different projects or opening the wrong content.
- Cross-chat citations read the file from its source workspace and turn it into a sendable attachment before adding it to the target draft. Failures show clear feedback rather than reusing the source path in a different workspace.
- Refined Tab Center width, sections, scrolling, file cards, and narrow-window layouts, aligning colors, borders, and interaction feedback across light and dark themes.

#### 2. Remote work devices and file transfers

- The assistant can inspect paired devices' online status, Cyrene versions, shared workspaces, and transfer capabilities while recognizing the selected work device. Requests to use another device point to the assistant header's device selector.
- Upload and download large files directly between this controller and the selected remote device's shared workspace, up to 2 GiB in total per transfer operation. Interrupted transfers can resume and file integrity is verified, reducing repeated downloads and copying.
- Starting or updating remote tasks can automatically transfer large inputs to the shared workspace and provide usable paths to the executing task. Smaller files remain attachments. Upload conflicts can be skipped, renamed, or overwritten; downloads avoid overwriting by default.
- Large transfers allocate distinct destinations for identical and Chinese filenames. Repeated uploads recheck remote state, recover from lost acknowledgements, and allow a fresh transfer after a conflict is resolved.
- Queued files are checked again for size and content before delivery, reporting changes clearly. Downloads recheck the destination at completion to avoid accidentally replacing a same-named file created during the transfer.
- Stopping an offline remote task can settle locally without waiting indefinitely for a connection. The stop is reconciled when the device reconnects, distinguishing retries from new stop operations to reduce stopped tasks appearing active again, old operations affecting new tasks, or continued model use.
- Reduced repeated queries and transfers when remote task content is unchanged, restoring timely updates after new activity. Added clearer timeout details and improved compatibility with older pairings and downloading clients, cancellation records, and recovery across multiple devices.

#### 3. Skill reminders and extraction workflow

- Save as skill reminders first filter the current task and then assess whether it contains a reusable workflow, with a short reason when appropriate. Reduced reminders for ordinary questions, simple operations, automated messages, existing skill invocations, and unsuccessful tasks.
- Reminders focus on the latest completed reply, retaining dismissal and cooldown behavior. Conversation or task changes cancel stale evaluations to reduce repeated requests, old reminders, and flicker.
- Reorganized source selection, generation, and draft review in the extraction dialog, adding progress descriptions for reading the trajectory, distilling steps, and generating a draft. Generation can be cancelled; completed drafts remain editable before saving and enabling.
- Drafts more clearly show trigger conditions, manual invocation, and where to manage saved skills. Refined titles, footers, controls, input areas, narrow-window layouts, and reminder colors, sizing, and hover feedback.
- Memory and skill toolbar menus close on outside clicks or Escape, reducing overlay interference. Memory details use a simpler summary while retaining common edit actions and reducing repeated content.

#### 4. Plugin permissions and custom interfaces

- Installing a plugin that needs advanced permissions can show their purpose directly in chat and offer Allow and enable. Approval activates the plugin immediately. Installed plugins can also request approval in chat without locating individual settings toggles.
- Permission explanations use Custom UI Components, Custom Appearance Styles, and Manage App Notifications, with continued management in Settings. Deleting a plugin clears its grants to avoid retaining old permissions after reinstallation.
- Fixed custom plugin components that could fail to load under page restrictions. Loading errors show clearer feedback, including notifications for floating components, and retry reloads the component to reduce enabled plugins appearing absent.
- Updated plugin development, installation, and permission guidance to align in-chat approval with settings management.

#### 5. Windows typography and interface details

- Improved Chinese and monospaced text on Windows screens at lower scaling, adjusting font choices, sizing, and weight in buttons, tabs, menus, notices, and the browser tab picker to reduce heavy or blurred small text.
- Adjusted settled split-pane animations and some translucent effects to reduce lingering transforms affecting text after panels and windows stop moving.
- Removed hover shadows from the sidebar Show all button while preserving background, border, and state feedback, aligning related styling across light and dark themes.

## [0.9.5.3] - 2027-01-01

### Features and interface updates

#### 1. Skill creation, refinement, and management

- Use Save as skill from an assistant reply menu or an eligible reply's reminder to turn a completed workflow into a reusable skill. Reminders can be dismissed individually.
- The skill workspace can extract workflows from selected rounds in a project's past conversations, or create a skill directly from a description, rules, or an operating procedure. Text-only rounds can be included, with additional extraction instructions.
- Preview and edit generated drafts, adjust names and scope, inspect changes, or request another revision before saving and enabling. Existing skills can also be refined through the same workflow.
- Save accompanying scripts and resources, inspect and edit files, open the source conversation, copy invocation commands, and switch between project-only and global scope. Search and filter skills by name, identifier, tags, and origin.
- Unified management and use of imported and AI-generated skills. Available skills refresh when switching projects to reduce stale cross-project entries. Imports use only selected folders and ask for a new search when a fixed repository revision is unavailable.
- Conversation extraction uses bounded input, records the rounds actually used, and redacts credentials and sensitive inputs. Accompanying scripts receive syntax checks to reduce unusable saved content.

#### 2. Knowledge base, memory, and schedule interfaces

- Reorganized knowledge base toolbars, sidebars, lists, and cards around search, filters, sorting, additions, and bulk actions. Collections and tags can collapse; cards more clearly show thumbnails, file information, favorites, and embedding status.
- Knowledge details use grouped expandable sections for previews, file information, citations, attachments, and related items. Common actions are grouped together, with DOI, citation key, and citation copying and clearer unavailable-image feedback.
- Updated memory search and filter controls, cards, and detail panels, aligning edit, mark-outdated, and restore actions with the skill workspace. Search fields show current item counts.
- Schedule details use expandable sections for timing, recurrence, state, next and previous runs, errors, and run history. Day and week views initially scroll to the morning instead of midnight.
- Aligned floating toolbars, detail panels, quick actions, spacing, and narrow-window layouts across these pages, refining borders, visual hierarchy, and selected states in light and dark themes.

#### 3. Subagent discussions and user participation

- Group participants primarily speak to the whole room and respond directly to peers. Moderators open the topic, refocus when needed, and summarize, reducing rigid roll calls, relayed statements, and repetition.
- Public statements appear as messages to everyone, with each broadcast recorded once per discussion room. Deliberate one-to-one communication remains available.
- Guidance from the main chat reaches ongoing discussions as a user message that participants can answer directly. Guidance remains attached to the original task round, improving history review and subsequent skill extraction.
- Fixed active discussions that could not be recognized by the panel or accept user participation. Partially failed delivery can be retried without resending to participants who already received the message.
- Aligned default discussion limits at 12 rounds, 10 messages per participant, and 60 messages overall. Task-specific limits and settings can still restrict discussion size.

#### 4. Context maps and information inspection

- Improved branch connector and label placement to reduce overlapping text on shared paths. Unified the Mind map entry button and its interaction feedback.
- Node details include type, source, recording time, content length, revision state, and attachments. Comparisons distinguish node content from actual model input; copying a question to another branch can show differences between the two histories first.
- Revised context map and panel labels, explanations, and errors to clarify saving branches, regenerating replies, temporarily hiding nodes, and restoring them, reducing unexplained internal fields.
- Diagnostic reports, repair verification, and Agent installation proposals present key information as readable fields, with raw data available in expandable sections. Added clearer explanations of trigger scope, built-in behavior, and the effect of changes.

#### 5. Plugins and composer integration

- Plugins can display extensions above the chat input alongside existing toolbar controls. They can read or replace the active draft, append text, insert short text labels, and return focus to the input.
- Advanced permissions now use plain-language labels: Custom UI Components, Custom Appearance Styles, and Manage App Notifications, each with an explanation and an Allowed or Not allowed state.
- Updated plugin creation guidance, examples, installation instructions, and bilingual documentation to distinguish immediately available features from permissions requiring manual activation. Safe mode and loading-error messages match the actual settings labels.

#### 6. Memory use and long-running sessions

- Reduced eager loading of desktop modules, agents, and plugin components. Code-block editors and some editing features load when needed, reducing the resident cost of unused functionality.
- Local speech and knowledge models can release memory after extended idle periods and reload when needed. Improved coordination between unloading and new requests to avoid disrupting active processing.
- Reclaim idle conversation, database, background worker, and terminal interface resources. Bound caches for file selections, change previews, API results, icons, and content measurements to reduce memory accumulation during frequent switching and extended use.
- Revised retention of debug records and telemetry to reduce duplicate large model inputs, tool results, and images. Browser screenshots, remote desktop, and local previews also avoid unnecessary content copies.
- Release graph layout, code-block scrolling, and browser background resources when idle or closed, improving cleanup across multiple windows, tabs, and long conversations.

#### 7. Message sending and other interface fixes

- Guidance sent just as a task finishes enters the subsequent sending flow with text, attachments, and selected file content preserved, reducing messages left unsent.
- Refined sizing and alignment of subagent filters, switches, copy controls, avatars, and close buttons. Member lists and discussion streams hide scrollbars while remaining scrollable.
- Adjusted spacing, button states, and typography in file preview zoom controls, and corrected icon and text alignment on the PDF selection analysis button.
- Improved reliability when multiple tools save long results simultaneously, reducing failures caused by temporary storage cleanup.
- Added feedback when terminal output is restored after reconnection. Browser learning records no longer store ordinary character keys or physical key codes, reducing captured input content.

## [0.9.5.2] - 2026-12-31

### Features and interface updates

#### 1. Subagent discussions and parallel tasks

- Reworked the subagent panel to distinguish live discussions from parallel execution, with conversation streams, member lists, filtering and split-view access. Refined cards, avatars, statuses, expandable details and narrow-panel layouts.
- Join active discussions directly, addressing an individual member or everyone, with user messages and reply relationships shown in the stream. Completed discussions show a read-only notice and can be continued from the main conversation.
- Inspect and copy member prompts and outputs, with execution rounds and tool-use counts. Added explicit failed, cancelled, timed-out and partially completed states so finished work is not left looking active.
- Improved discussion-message delivery, follow-up rounds and continuation after members finish, reducing delayed messages, missed follow-ups and premature completion. Parallel subagents return their results to the main conversation together, reducing repeated wakeups and early summaries.
- Live updates keep member status and discussion messages current. Improved merging of current members and historical rounds to reduce duplicates, stale states and delayed updates when returning to a conversation.

#### 2. Long-conversation navigation and history loading

- Conversation navigation can list earlier user messages that are not loaded yet, using readable summaries and ordering without requiring every history page to be opened first.
- Selecting an older entry loads the required history before jumping to the message. A loading indicator and cancellation of stale jumps on conversation or history changes reduce incorrect navigation.
- Improved history-page merging, deduplication and range handling to reduce repeated requests and duplicated content in large conversations. Navigation summaries omit internal records and resolved approval choices while retaining readable attachment and card-request descriptions.
- Refined navigation markers, reading-position highlights and history-loading coordination for more reliable jumps during streaming, historical reading and conversation switching.

#### 3. Desktop attachments and file previews

- Desktop attachment selection uses the native file picker with multiple selection and file/image restrictions matching assistant capabilities. Improved picker behavior in regular, always-on-top and fullscreen macOS windows.
- Selected files upload directly from the desktop host, reducing repeated transfer through the interface. Separate selection and upload states prevent duplicate pickers, with clearer cancellation, expiry and failure feedback.
- Switching conversations during selection or upload no longer adds files to the wrong draft. Dragged attachments target the actual composer more reliably instead of split drop sensors or hidden inputs.
- Unified external-open, download and source/render controls in file previews and split headers, with consistent icons, grouping, spacing and accessible labels.

## [0.9.5.1] - 2026-12-31

### Features and interface updates

#### 1. Context usage and compaction

- Aligned usage accounting across messages, tool definitions, tool calls and per-turn injected content, improving consistency between the context panel, capacity notices and automatic compaction.
- Fixed stale measurements after clearing tool lists or switching models, and duplicate counting of the default context, reducing inflated or outdated usage figures.
- Added a dynamic-context section showing the current context, switched or archived contexts and the cumulative count. Refined grouping, proportions, descriptions and empty states for long-running work.
- Tool definitions and tool-call usage are presented separately. Added clearer localized context types, sources and capacity labels, with refined panel and detail layouts that expose fewer internal identifiers.
- Context graphs show clearer tool previews, default-context and message descriptions, and an explicit unavailable-source message when original content is deleted or missing.

#### 2. Split-pane dragging and resource selection

- Improved dropping conversations, browsers and files into empty workspaces or new-conversation areas, opening the intended content more reliably.
- Refined side-by-side, stacked and replacement drop targets while retaining existing panels and divider proportions, with clearer highlights and more reliable drag-state cleanup.
- Browser tabs retain ownership of their source conversation when dragged across tasks. Existing resources reuse the appropriate panel when reopened.
- File, change-preview, map and conversation pickers retain their current item even before the full list is available. Unified clickable states, dismissal and empty-list feedback.
- Improved scroll-position and animation continuity during pane swaps, with layout refinements to resource panels and drag regions that reduce jumps and leftover transition states.

#### 3. Browser and desktop windows

- Fixed asynchronous races during browser screenshots, size transitions and window switches so older requests cannot overwrite newer bounds or visibility.
- Browser occlusion is scoped to the owning window, improving main-window and detached-panel handoffs without one window's dialogs obscuring another window's webpage.
- Browser surfaces yield correctly to message menus, deletion confirmations, rename dialogs, context details, goal panels and selection popovers. Closing dialogs, invalidating pages or cancelling stale requests no longer incorrectly restores hidden pages.
- Coordinated browser visibility with startup and page reloads, and synchronized native window backgrounds with the theme to reduce webpage overlap on the launch screen and background flashes.

#### 4. Plugin widgets, runtime status and audio

- Plugins can add transparent floating widgets or desktop pets inside the workbench, with dragging, saved positions, bubbles and focused interaction areas. New scaffolds and examples simplify lightweight status widgets.
- Plugins can inspect session and project summaries, current steps, tools, plans, goals, subagents and pending approvals, and subscribe to live changes. Running and approval counts avoid double-counting the same session.
- Plugin notifications support optional cues, packaged audio and speech, with stop, mute and rate controls. Notifications remain silent when no sound is specified, and disabling a plugin cleans up playback and subscriptions.
- Extended plugin interfaces can use host icons, popovers, themes, assets and local storage. Updated guides, scaffolds and validation feedback reduce reliance on internal host modules.

## [0.9.5.0] - 2026-12-30

### Features and interface updates

#### 1. Ask about and edit content directly from file previews

- Select text or drag an area in the file viewer to request an edit, analyze the selection or quote it into the composer, reducing copying and repeated explanations of where a change belongs.
- Selection handling covers PDF, Word, presentations, code, text, Markdown, HTML and image previews, retaining applicable page numbers, line ranges, nearby text and region locations. Supported previews identify selected page elements and attach a cropped image when capture is available.
- Queue multiple selections, add an edit note to each and send them together. Remove individual references or locate them in the source file, with matching highlights in the preview.
- Selection references work with regular conversations, the personal assistant and side-chat drafts and submissions. During an active task, submit selected content and edit notes as guidance without starting a separate turn.
- Messages retain file and selection references for retries. Selection-only requests are supported, using file information to seed a new conversation title.
- File changes refresh the corresponding preview and attempt to restore the reading position. Edits requested from exported attachments attempt to resolve the original work file instead of modifying only an exported copy.

#### 2. Code-block editing and terminal execution

- Code blocks gain a floating action bar for copying, inline editing, restoring original content and opening the side editor. Finish or cancel edits with visible editing state.
- Shell, PowerShell and other command blocks can send commands to a project terminal, reusing a running terminal or opening a new one on the right. Commands wait for terminal readiness, with success or failure feedback.
- Applicable terminal examples have prompt markers removed so sample output is less likely to be sent as commands. Projects without terminal support show a clear explanation.
- Refined code typography, line numbers, backgrounds, borders, controls and edit transitions. Horizontal scrollbars appear as needed to leave more room for long code.

#### 3. PDF and file reading

- Reworked preview toolbars, selection menus, edit-note popovers and quoted-selection chips, with consistent light/dark themes, narrow-panel layouts and scrollbar presentation.
- Improved PDF zooming, text selection and region navigation, reducing repeated loads and position jumps during zoom and split-view changes. Document selections connect to the new quote, analyze and edit workflow.
- Reduced interface work when opening PDFs, resizing windows and dragging panels, avoiding unnecessary refreshes of offscreen pages and idle text layers for smoother simultaneous document reading and workbench use.
- Delay disposal of preview content still needed by a pane transition so PDF and other file previews do not disappear abruptly during the animation.

#### 4. Long conversations and split-view continuity

- Preserve the reading position when opening, closing or swapping panes, anchoring historical reading to the same message or paragraph while retaining bottom-following behavior for current output.
- Improved long-conversation layout during window resizing and divider dragging, reducing repeated reflow of offscreen content. Normal layout returns afterward while preserving selection and editing interactions.
- Expanding or collapsing activity records is less likely to be mistaken for deliberate upward reading, avoiding unrelated history loads and scroll-state changes.
- Pane animations retain scroll state across conversations, files, code editors and terminals, improving panel swaps, content reuse and size restoration with fewer jumps.

#### 5. Settings and interface refinements

- Refined Chinese product and assistant terminology, including consistent subagent labels and clearer wording in side chats, remote settings, plugins, onboarding and task prompts.
- Settings content uses a workbench-style card with refined spacing, backgrounds, corners and layout. Switching categories resets the page to the top instead of carrying over the previous page's scroll position.
- Improved breadcrumb, back-navigation and model-service detail transitions to reduce whole-title and content jumps during navigation.
- Unified typography and themes across file, message, knowledge-library and model-configuration menus, including menus rendered in separate floating layers.
- Refined mobile drawers, resource panels, memory and knowledge-library spacing and borders, with improved coordination between file scrolling and drawer gestures. Updated focus appearance in remote desktop, recovery and Office panels.

## [0.9.4.8] - 2026-12-30

### Features and interface updates

#### 1. Permission confirmations and task continuation

- Redesigned permission cards with separate sections for the action, tool, target paths, reason, command and file checks, improving readability of long paths and commands in light and dark themes.
- Simplified repeated wording, decorative symbols and internal identifiers, with clearer spacing, tool names and session-approval hints. Legacy permission prompts use the same presentation.
- Approval and denial choices no longer appear as ordinary chat messages. Resolved permission prompts are also hidden from the transcript and conversation summaries; regular questions and answers retain their existing behavior.
- Denied permissions retain a review result and reason in activity history. Approved operations continue within the original task, reducing duplicate activity cards, stale waiting states and disconnected completion records.
- Improved merging of historical and live activity records while preserving commands, output, exit results and run ownership. Duplicate copies of one operation are removed while independent operations in separate turns stay distinct.
- Retrying an answer anchors to the original user request rather than treating an older permission choice as a new question, reducing incorrect retry boundaries.

#### 2. Browser splits, tabs and window transitions

- Improved native browser positioning during pane swaps, expansion, dragging and resize transitions. Temporarily hide unsuitable surfaces while moving and restore their actual bounds afterward to reduce blank, misplaced or offscreen pages.
- Improved browser handoff between floating and split views so temporary animation snapshots do not count as active pages or interfere with the replacement view.
- Tab pickers check that the browser surface is still visible in the current window and near the clicked control, using visible window bounds when needed to avoid offscreen or misplaced lists.
- The close button in a maximized browser now closes the current tab, selects a remaining tab when available and exits the browser panel after the final tab closes. The normal split-view close control retains its panel-closing purpose.
- Removed the floating chat composer and status strip inside browser content to reduce webpage obstruction. Chat remains available through the workbench conversation area.

#### 3. Message menus and conversation layout

- The Ask in sidebar selection menu now shares the floating-menu appearance used for files and links, follows the current theme and preserves plugin actions. Plugin selections can close the menu correctly.
- Refined spacing between activity records and assistant replies across collapsed, expanded and open-detail states, reducing excessive gaps before reply text.
- Unified header and drag-handle spacing in docked split cards, reduced extra padding above subtask panels and refined alignment across chat, side-chat and resource panels.

#### 4. File diffs and reading controls

- File diffs now scroll horizontally so long code lines and multiple diff sections remain fully accessible instead of being clipped.
- Horizontal scrolling inside a diff takes priority over mobile drawer gestures, reducing accidental drawer activation.
- Commands in permission cards use a dedicated display area so ordinary Markdown code-action controls do not crowd confirmation content.

## [0.9.4.7] - 2026-12-30

### Features and interface updates

#### 1. Plugin interfaces and personalization

- Plugins can add dedicated workbench pages, settings pages, and actions in file, URL, text selection, message, and conversation menus, putting enabled plugin features closer to everyday workflows.
- Plugins can contribute composer buttons, toggles, completions and slash commands, extend search results and message badges, and customize code-block and tool-result displays. Plugin shortcuts can be viewed and remapped in settings.
- Appearance settings now offer plugin theme packs with light/dark palettes, fonts and background presets. Embedded plugin views follow the host theme and adapt their height for a more consistent interface.
- Plugin settings provide separate grants for custom styles, deeper interface extensions and notification interception. A plugin UI safe mode can pause advanced extensions, and failed interface sections can be retried individually.

#### 2. Notifications and task feedback

- Workbench and plugin notifications share a consistent presentation with plugin categories, icons, severity levels and task progress. Progress can update an existing notification instead of creating repeated entries.
- Notifications can offer direct action buttons and open related plugin pages, settings or work content. Dismiss supported notifications, with improved card controls, focus handling and layout.
- Plugins can add delivery channels and, with permission, routing, do-not-disturb and deferred-delivery rules to direct task alerts to an appropriate destination.

#### 3. Context usage and conversation lists

- The context panel now shows tool-call usage separately, grouping calls, argument usage and result usage by tool and combining overflow tools into an Other entry to make major context costs easier to identify.
- Refined context ordering, colors, grouping and spacing. Usage totals and the proportion bar remain visible while scrolling, and hovering a legend or segment highlights its matching content with more reliable highlight cleanup.
- Recent conversations adapt to window height and group-panel space. Resizing or dragging the divider reveals rows continuously, with a faded overflow edge and a bottom-docked Show all button to reduce gaps and abrupt layout changes.
- Reduced unnecessary conversation-list measurements and refreshes for smoother large lists, running-state indicators and window resizing.
- Improved automatic text color on custom accents and theme consistency across topbar controls, popovers and panels for better readability across palettes.

#### 4. Voice responsiveness and everyday performance

- Reduced repeated state reads, audio processing and unrelated interface refreshes during continuous voice and parallel conversations. Microphone animations pause while the page is hidden or a modal is open while voice input continues to be processed.
- Improved rapid voice-mode changes and transitions while awaiting an answer to prevent stale wakeups or requests from affecting the current mode. Audio resources are released more consistently during extended use.
- Optimized conversation deletion cleanup and group handling to reduce waiting and storage contention while still cleaning up associated content.
- Improved browser tab-picker recovery so one load error does not repeatedly trigger the fallback interface and unrelated subframe errors do not interrupt the list.

#### 5. File cleanup and workspace protection

- Added a workspace trash tool for assistants to move batches of ordinary files and directories into recoverable storage, retaining original paths for recovery within seven days. Task scratch files can be removed directly; protected content and paths outside the workspace are refused.
- Automatically reclaim expired task scratch files and trash entries. Internal work state is excluded from local Git change listings to reduce unrelated file noise.
- Improved permission handling for file reads, deletion, overwrites and temporary-file cleanup across common command combinations and workspace paths, reducing unnecessary blocks on routine work. Broad scans, sensitive locations and unbounded deletion remain distinguished, and batch deletion in Boost respects files assigned to other tasks.

## [0.9.4.6] - 2026-12-30

### Features and interface updates

#### 1. Browser tab selection and recovery

- Improve tab pickers in maximized and split browser views, using the current conversation and actual window bounds to reduce obscured menus, insufficient space and incorrect window placement.
- Try a fallback interface when the tab list fails to load and recreate failed views. Browser error pages no longer count as a ready picker.
- Synchronize native-picker and interface visibility so the list can reopen promptly after closing. Clear inappropriate menus when switching chats, hiding the browser or entering separate fullscreen mode.
- Unify browser-open, return-to-embedded-view and takeover-completion buttons, including hover and keyboard-focus feedback in light and dark themes.

#### 2. Message and URL context menus

- Position message context menus near the click and keep them within window bounds. Display them in an independent layer to avoid clipping, and dismiss them on scrolling, resizing or outside clicks.
- Recognize URLs in plain text and inline code, including www addresses, trimming surrounding punctuation and unmatched closing parentheses.
- Preserve link, attachment, media, input and text-selection interactions rather than opening a competing message menu. Keep context menus and More actions popovers in their correct states.

#### 3. Conversation panels and layout

- Constrain floating and split conversation panels to available height with internal scrolling, keeping long lists accessible in smaller windows without overflowing or compressing content.
- Refine compact context-usage typography, spacing, wrapping and number alignment in narrow panels.

## [0.9.4.5] - 2026-12-30

### Features and interface updates

#### 1. Message editing, organization and branches

- Add message actions for copying, editing, retrying, branching and deleting. Delete one message, multiple selected messages or everything from a chosen point; active conversations ask you to wait for work to finish.
- Edit user messages in place and continue, or create a branch while preserving the original conversation. Available actions reflect the selected assistant's support.
- Keep execution records and subsequent context aligned with edits and deletions, reducing stale context, orphaned activity cards and misplaced records.

#### 2. Files, attachments and links

- Add a shared context menu across attachments, tool results, project files, resource lists, split panes and top-bar resources. Copy paths or links, download, open, reveal files or choose an application where supported.
- On desktop, list available applications or choose another app to open a file. Improve feedback for missing files, unavailable downloads and failed opens, resolving each action to its actual file.
- Improve dragging, previews and resource splits, including conflicts with native window drag regions. Refine attachment, file and image cards, with images retaining their content proportions.

#### 3. Chat interface and execution history

- Reorganize conversation overview, context and resource sections with clearer context usage, cache hit rate, token counts and category summaries. Link hover highlighting between context segments and their legends.
- Copy session IDs directly. Use distinct file, location, route and terminal visuals, with a consolidated split-opening area for tasks, browsers and workspaces.
- Complete opening and closing transitions for conversation panels, floating surfaces and accordion menus, disabling interaction during closing to reduce flashes and accidental clicks.

- Coordinate pane cards, dividers and the docked conversation panel through continuous opening, closing and drill-down transitions, retaining visible content and scroll positions while reducing flashes, blur and overlapping text.

- Unify Boost effort indicators, sliders and collaboration switches with the composer’s flowing gradient, disabling animation when reduced motion is requested.

- Restore the pre-drag column width when closing a split by dragging, preserving dimensions when the prior layout returns.

- Align the top-bar avatar with status-island height and adjust menu positioning, retaining the existing avatar size inside the menu.

- Smooth drill-down and return transitions between split-pane cards, keeping movement and restoration continuous without covering the rail or stretching text, while respecting reduced-motion preferences.

- Refresh message, reply, thinking, tool and error-card presentation, including spacing, corners, colors and text contrast in light and dark themes.
- Show action-based execution summaries, counts and file or image results, with expandable details and direct file access. Improve tool arguments, result snapshots, historical traces and localized labels.
- Improve scroll anchoring and bottom-following when details expand, messages are removed or windows and split panes resize.
- Refine top-bar status islands, session and project menus, resource panels and assistant cards, including popup placement, layering and readability. Expand Chinese tool names and interface translations.

#### 4. Voice and assistant reasoning

- Improve continuous utterance synthesis and audio scheduling. DeepSeek speech can receive multiple sentences over one connection, reducing gaps, repeated connections and out-of-order chunks; fall back when connection setup fails before audio is emitted.
- Preserve natural punctuation for cloud speech while removing display-only markup. Clear pending stale audio promptly on stopping or interruption.
- Shorten voice-routing waits and use fallback decisions directly after a timeout instead of stacking another wait on the same model. Use supported low reasoning effort for these immediate interactions.
- Show processing feedback after input is received but before the main run becomes visible, and improve synchronization between transcripts, run startup and saved activity.

- Share the personal assistant's voice connection and state across surfaces, with top-bar controls. Improve connection retention, idle cleanup and restarting when chat panels change or close.
- Improve voice capability checks, connection waiting, startup errors and stop cleanup to reduce duplicate starts, inconsistent status and lingering microphone use.
- Prefer a supported lower reasoning effort for regular assistant interaction and a higher effort for Boost work. Reflect the effective choice in reasoning controls.

#### 5. Model calls and result feedback

- Improve attribution of truncated replies, prematurely closed streams and unavailable fallback models, retaining the original response error instead of masking it with a later connection failure.
- Reduce stacked automatic retries after incomplete-response retries are exhausted, and retain stream diagnostics for clearer recovery.
- Improve waiting for longer external-assistant requests and access to remote-task results, knowledge files and attachments.
- Reuse loaded conversations when moving into split panes, and smooth opening or closing the second column to reduce reloads and abrupt width changes.
- Refine Boost assistant pickers with compact sizing, spacing, theme colors and hover/focus/disabled states, avoiding interference from generic select styling.

## [0.9.4.3] - 2026-12-29

### Features and interface updates

#### 1. Workbench loading and long conversations

- Improve startup data loading. Load settings, memory, schedules, code editors and terminals when needed to reduce initial waiting and resource use.
- Prioritize common Chinese interface characters before loading the complete font, retaining full character coverage.
- Reduce repeated rendering during long conversations, streamed replies, activity cards and browser-status updates. Refine message presentation for smoother reading and chat switching.
- Defer unnecessary refreshes while hidden and catch up when visible. Reduce unrelated refreshes in Quick Chat and detached panes.
- Release hidden, idle Quick Chat windows and recreate them when opened, while retaining windows with drafts, attachments or active work. Improve cleanup of inactive browser chat overlays.

#### 2. Boost and external assistants

- Improve concurrent task startup, working-copy preparation and session opening. Preserve successfully started workers when another launch fails, reducing duplicate execution.
- Improve external-assistant connection reuse, configuration, collaboration messages and process management to reduce repeated startup and concurrency conflicts.
- Reduce repeated scans when tracking isolated working-copy changes, retaining added, modified, deleted and renamed file results for review and merging.
- Improve task-context and plugin isolation to reduce configuration leakage, duplicate session creation and continuation errors.

#### 3. Continuous voice and conversation during work

- Improve routing and reply handoff during active work. Parallel conversation can consult relevant history, knowledge, schedules and ongoing tasks, reducing repeated background explanations.
- Receive and play speech chunks sooner, with improved interruption, playback stopping and cancellation handling to reduce stale or repeated audio.
- Improve voice activity, pauses and utterance boundaries. Report recognition connection failures and allow subsequent input to recover.
- Improve playback ordering so completed work follows the current conversation instead of interrupting it.

#### 4. History continuation and daily operation

- When a new release is detected before the platform installer is uploaded, show a retry-later message rather than implying the platform is unsupported.

- Improve context reading, capacity accounting and long-conversation compaction, retaining searchable history references and reducing duplicate context.
- Reduce repeated reads and writes in memory, model calls, plugin handling and task-message storage to reduce overhead during long or concurrent tasks.
- Improve task references and conversation restoration, reducing missing task links, repeated context mounts and interference between tasks.
- Refine bilingual messages for failed updates, incomplete downloads, startup errors, browser recovery and external-assistant connections, with clearer retry guidance and detailed diagnostics retained in logs.

## [0.9.4.2] - 2026-12-28

### Features and interface updates

#### 1. Conversation while work continues

- Improve parallel conversation while the personal assistant searches or executes tools. Continue chatting across multiple turns without stopping the original work or requiring a separate background task.
- Retain recent questions, replies and ongoing-work context for follow-ups, and carry these exchanges into the main conversation. Upgrades do not replay historical side conversations as new input.
- Stream parallel replies as they arrive and handle new input without waiting behind a slow side reply.

#### 2. Voice and task-result handoff

- Improve speech ordering during parallel conversation, reducing interruptions from work progress and letting completed results follow the current side reply.
- Improve repeated interruptions, overlapping replies and playback stopping to reduce stale reply tails, duplicate speech and partial output from cancelled work.
- Distinguish muting speech from cancelling work, and better recognize requests to chat without looking up information.

#### 3. Steering and task-state synchronization

- Fix updated work being blocked by a previous stop state after a change of direction or added instructions. Superseded actions remain blocked while the updated task can proceed.
- Improve task-state and result notifications when services start in different orders.
- Distinguish intermediate tool steps from task completion to preserve active-work and conversation state. Brief acknowledgements do not approve permission requests.

## [0.9.4.1] - 2026-12-28

### Features and interface updates

#### 1. Assistant replies and progress feedback

- Refine initial replies in personal-assistant and regular conversations. For requests requiring deeper thought, information gathering or task execution, the assistant explains its next step earlier, reducing silence before work begins. Simple questions still receive direct answers.
- Refine progress messages before and during work, reducing duplicated explanations and repeated status messages when nothing has changed.

#### 2. Boost tasks and work devices

- Fix local Boost collaboration tasks failing to start when assistant execution settings were not passed through correctly. Preserve the selected assistant, model configuration and permissions for both built-in Cyrene and external assistants.
- Improve task creation on remote work devices by preserving built-in executor and permission settings. Unsupported external assistants receive a clear message explaining how to switch to local execution or built-in Cyrene.
- Increase limits for Boost group titles, task names, goals, acceptance criteria, deliverables and collaboration messages. Support more detailed assignments, additional constraints, handoffs and result summaries, and more files per task, reducing rejections caused by lengthy task descriptions.
- Allow longer task messages and clarification answers so complete requirements and background can be provided to ongoing tasks.

#### 3. Boost cards and long titles

- Display long Boost group titles and task names with scrolling text. Hover over a task goal to read its full content.
- Refine task-row width allocation, alignment and overflow handling so long names and descriptions leave room for assistant labels, status and other card content.

## [0.9.4.0] - 2026-12-28

### Features and interface updates

#### 1. Personal-assistant interaction and voice

- Route messages received during active work according to their purpose: added context, side questions or changes of direction. Display side replies separately while the original task can continue, and apply steering before subsequent actions.
- Add live voice interaction for the personal assistant, including continuous microphone input, transcription, response playback and connection/listening/processing states. Exit through the interface or by asking the assistant.
- Improve guidance, stopping and new-instruction handoff, with explicit feedback when tools are skipped or blocked by updated directions.

#### 2. External assistants and Boost collaboration

- Add a dedicated External assistants settings page for installation, enablement, removal, login and connection checks, with terminal login commands and clear readiness or error states.
- External assistants use their own accounts, models and native configuration; built-in Cyrene retains Cyrene model settings. Improve connections, session recovery, permission interactions and error feedback.
- Enable external-assistant collaboration in Boost with per-chat and default choices. Switch task executors or the commander and follow collaborative progress.
- Isolate coding changes in separate working copies and merge results while preserving existing uncommitted work. Add merge controls and status to command groups.

#### 3. Input and task continuation

- Refine model, effort, Boost and assistant controls, including external-assistant selection, keyboard handling and send-state transitions.
- Improve guidance, pending-input and task-state synchronization and final conversation persistence to reduce misplaced, lost or repeated messages.
- Update tool activity, file-resource and voice-playback presentation and feedback.

#### 4. Workbench and settings interface

- Refresh the personal-assistant chat, side replies, voice panel and composer layouts, distinguishing task output from immediate interaction.
- Refine top-bar status, plugin entries, popovers and transitions when multiple states are active.
- Reorganize external-assistant installation, details, login and collaboration settings, with updated navigation and bilingual guidance.

## [0.9.3.12] - 2026-12-26

### Features and interface updates

#### 1. Personal-assistant task continuation

- Improve context routing across tasks. Task notifications, home cards and private wakeups point back to their source task, reducing results handled in unrelated conversations or progress overwritten by unrelated topics.
- Return to an idle context when the user explicitly closes or leaves a topic, and preserve progress when resuming old work. Support batch archival and restoration of inactive tasks, with reminders when the catalog grows.
- Validate target contexts when creating or updating home cards. Improve recent-task and idle-time information to help the assistant resume the right work.

#### 2. Plugin entries and status

- Support plugin-provided icons in top-bar entries and project tools, with improved icon, status and popup layouts.
- Refine entry width allocation, compact presentation and interactions, reducing crowding and layout changes as status updates. Refresh related chat, sidebar and plugin-entry styling.
- Improve plugin update and resource loading so icon, entry and status changes appear more consistently in the workbench.

#### 3. Browser tab selection and layout

- Adapt browser tab-picker placement and width to maximized views, split panes and resizing, keeping long titles from crowding action buttons.
- Improve native desktop tab-picker placement and window ownership. Refresh tab lists and title-pill styling for more reliable tab switching.

## [0.9.3.11] - 2026-12-24

### Features and interface updates

#### 1. Side conversations and split views

- Create independent side conversations from selected text or `/side`, branching from the current chat context and continuing follow-up questions within that branch.
- List, create and delete side conversations, expand or collapse quoted content, and inherit the parent model, workspace and permissions. Refine split selection and card dragging for opening branches and resources.
- Refresh side-chat, quote, attachment, composer and card styling for clearer layout and interaction feedback.

#### 2. Top-bar plugin access

- Plugins can provide active top-bar entries as full pills or dots, with access to their split-view surfaces.
- Add display controls to hide the terminal, plugin menu or individual entries, switch presentation and restore defaults. Refine arrangement, space allocation, menus and window controls.
- Improve remote-desktop and other plugin status presentation and access.

#### 3. Browser keyboard controls

- Add key presses, shortcuts, key-down and key-up actions, and character-by-character input that preserves existing content, supporting page shortcuts, canvases, terminals and custom keyboard interactions.
- Update desktop and Android browser keyboard handling and presentation, operation guidance and localized tool names.

#### 4. Long conversations, tool output and approvals

- Refine context estimation and compaction, retaining head-and-tail previews for oversized recent tool results. Show projected tool content in context usage and detail views.
- Bound command-output capture and persistence, retaining beginning and end sections with truncation notices and references for inspecting larger captured results, reducing memory and storage pressure.
- Restore DeepSeek reasoning within the active turn while avoiding repeated reasoning from completed historical turns and preserving tool continuation.
- Fix approval rendering of commands, paths, dollar signs and backticks so requested operations remain readable.
- Improve permission classification for multiline commands and read-only file checks, reducing false positives while retaining checks for file-changing operations.

## [0.9.3.10] - 2026-12-14

### Features and interface updates

#### 1. Boost stopping and recovery

- Show pending stop confirmation for individual and whole-group stops, marking cancellation only after execution is confirmed stopped. Preserve feedback on timeouts or unconfirmed stops instead of presenting still-running work as finished.
- Cancel queued work when stopping a group, and cancel dependent waiting tasks when stopping an individual task. Stopping no longer holds up other task-status updates for extended periods.
- Improve recovery after application restarts: confirm interruption before continuing the original task session, preserve existing work and avoid replaying old tool operations.
- Deliver completion and failure notifications independently to reduce waits between task teardown, stopping and coordination. Reconcile active groups in the background to recover missing status updates and continue scheduling.

#### 2. Concurrency and progress

- Display delegated slots used and the limit in task cards and command groups. Distinguish starting, running, awaiting-user and unconfirmed-stop states; the lead assistant's own work does not consume a delegated slot.
- Raising the concurrency setting admits ready tasks up to the group's requested amount. Lowering it preserves running tasks and applies the new limit as slots become available. Queued retries and added instructions continue to respect dependencies and capacity.
- Load Boost concurrency settings correctly and clarify how setting changes apply.

#### 3. Task interface details

- Allow retrying cancelled tasks from their details to resume unfinished work.
- Refine Boost cards, command groups and composer layout. Preserve full dependency text in hover hints when space is limited.

## [0.9.3.9] - 2026-12-14

### Features and interface updates

#### 1. Workbench loading and background overhead

- Consolidate recent-chat loading to reduce repeated requests when many projects exist. Boost status changes no longer trigger unrelated top-bar chat-list refreshes.
- Combine closely spaced Boost refreshes and bound historical task caches, reducing request and memory overhead during long sessions and frequent task switching.
- Pause interface animations and Boost clock display updates while the window is hidden, refreshing the clock when visible again. Reduce background plugin checking frequency and routine log noise.

#### 2. Long-running tasks and file changes

- Reduce frequent progress-saving work during streamed replies and prune old or excessive execution-replay and diagnostic records to limit storage growth.
- Improve activity-card persistence for consecutive tool operations so distinct tool-call records do not block one another, reducing gaps in the displayed execution history.
- Exclude dependency and application-managed directories earlier in workspace watching, and combine rapid file changes to reduce repeated checks in large projects and bulk edits.
- Reduce repeated tool and background-plugin lookups, and avoid initializing unused model connections during shutdown.
- Fix compatibility of the Android persistent-root startup script with its runtime shell, and verify cross-version data preservation using the actual startup interpreter.
- Further compact intermediate streaming records for finished tasks while retaining conversation snapshots and key outcomes, and bound tool-activity previews to reduce storage and loading overhead from long replies and large tool outputs.
- Optimize inbox reads and offline-device checks, avoid rewriting unchanged connection details, reduce routine status-query logs and prune expired diagnostics to lower long-term disk and background overhead.

## [0.9.3.8] - 2026-12-14

### Features and interface updates

#### 1. Android in-app updates

- Check for, download and install new APK versions from Settings → About, with download progress and preparation status. Installation proceeds through Android's system installer after user confirmation.
- Verify downloaded content, app version and signing identity before installation. Explain required install-source permission and incompatible signatures. Stop the workspace and sync data before updating, and restart it if installation is cancelled.
- Publish Android release APKs with a fixed release signing identity. In-app updates match only the release ARM64 APK. Older debug installations may require a separate installation because their signature differs; the interface reports this clearly.

- Resume interrupted APK downloads for the same release, restarting automatically when the server does not support ranges. Remove the additional 2 GiB size cap while still verifying the complete file against release metadata.

#### 2. Android workspace persistence

- Store workspace files, databases and settings on a separate sparse data disk, reused by subsequent upgrades using this layout. Remove old system files after the new system starts successfully.
- Provide an 8 GiB workspace data-disk capacity and improve startup and hibernation synchronization. Preserve local additions, edits and deletions in the Linux root filesystem across upgrades: local changes override matching image files, while untouched files update with the system. Temporary mounts and data from system disks predating this layout are not migrated automatically.

#### 3. Narrow-screen workbench and task details

- Refine the narrow-screen top bar, avatar tools, project menus and runtime-status access. Improve drawer and popup layering around the embedded browser.
- Group Boost task ownership, dependencies and files into clearer detail rows. Show multiple entries separately and retain full-name tooltips for long file paths.

## [0.9.3.7] - 2026-12-14

### Features and interface updates

#### 1. Boost execution and recovery

- Improve retries, approval continuation and status synchronization by ignoring duplicate or stale completion, failure and pending-question notices while accepting new results within the same run. Reduce old errors overriding progress, repeated notifications and premature group completion.
- Apply concurrency limits to retries and reopened tasks, queueing them when no slot is available. Keep groups blocked while failed tasks or unanswered questions remain.
- Remove unstarted groups when no worker could be created. Do not report commands as successful when device mismatches or queue rejection prevent delivery. Reject self-dependent tasks.
- Retain and retry undelivered completion, failure and clarification notices for the lead assistant. Where tasks share file ownership, require the earlier task to finish or be cancelled before handoff to reduce concurrent overwrites.
- Unify highest-effort selection across the lead assistant and workers according to the current model's supported levels, including models without selectable effort.

#### 2. Approval and task cards

- Show actual approval options and scopes in command-group cards. Mark resolved or stale requests as handled, disable repeated submissions while busy and show operation errors directly.
- Offer retries only for tasks still failed or cancelled, prevent duplicate submissions and display retry errors. Anchor finished cards using a stable end time to reduce movement after later updates.

#### 3. Local and remote task responsiveness

- Deliver messages to different tasks independently so a slow or offline remote device does not block other tasks' input or notifications, while preserving command ordering within each task.
- Back off remote refresh attempts after connection failures and resume earlier when the device becomes active. Continue handling completed-task notifications and resource release independently.
- Avoid unnecessary full-history reads when refreshing Boost lists and synchronizing status, reducing loading overhead for long task-group histories.

## [0.9.3.6] - 2026-12-13

### Features and interface updates

#### 1. Boost task display and continuation

- Keep running or blocked Boost cards at the bottom of the conversation for continued monitoring and steering. Completed or cancelled cards remain in the turn where they finished instead of moving with new messages. Finished groups outside the loaded history remain hidden.
- Start Boost groups after brief reconnaissance and before implementation. Include the lead assistant's prerequisite work and dependencies in the group so independent tasks can start earlier and the command group becomes visible sooner.
- Refresh the command-group layout with completed counts, running or failed status, progress and elapsed time. Improve presentation of task status, ownership, dependencies and files.
- Open task details directly from dispatch descriptions. Browse tasks in a horizontal row or expand the full list, with hover labels for long names. Refine mention controls, the mention-everyone entry and send-button styling and labels.

- Fix retried or resumed Boost tasks being marked failed again by an older failure record. Tasks that are still running resynchronize their status and clear stale errors, while genuine later completion updates their results, keeping displayed progress consistent with execution.

#### 2. Conversation navigation and interface styling

- Add current position and message totals to conversation navigation, along with buttons for the first and latest user messages. Unify numbering and strengthen active-item, hover and jump-direction indicators.
- Update navigation and Boost command-group cards, spacing, borders, status colors and expansion effects for clearer hierarchy and narrow-screen layouts, preserving existing task actions and message navigation.

## [0.9.3.5] - 2026-12-13

### Features and interface updates

#### 1. Boost task cards and history browsing

- Fix older completed Boost task cards incorrectly stacking at the end of the current conversation when only part of a long history is loaded. Cards outside the loaded history appear when their corresponding history enters the browsing window, keeping the current task view clear.
- Place Boost cards in the correct turn using visible replies and task records even when that turn's user message is not loaded. Keep running or blocked tasks visible and place cards before subsequent continuation messages.

#### 2. Workbench layout and menus

- Align the project switcher menu's position and width with the expanded sidebar card, using consistent top and left spacing. Opening and closing animations continue to originate from the project button.
- Fix stacking in the chat composer so the scroll-to-bottom button does not cover menus opened from the input area, preserving the button's position and the composer's appearance.

#### 3. Boost mode and task continuation

- Boost becomes a persistent per-conversation setting, staying enabled after sending and restoring the conversation's choice when switching or reopening chats. It uses the model's highest supported effort while preserving the underlying level; manually choosing an effort level disables Boost.
- Allow only one unfinished Boost group per conversation. Further messages steer the current group, and requests after completion start a new group. Retrying or reactivating an older task also checks for another active group to reduce duplicate work.
- Show previously loaded task information immediately when switching conversations or reopening group details, then refresh it. Cancel obsolete requests, ignore late responses and retry an initial failed request once, reducing empty-card flashes and state leaking between conversations.
- Improve active card placement when earlier history is not fully loaded, keeping cards with their visible replies and before subsequent turns.

#### 4. Top bar and effort controls

- Refine top-bar sizing and transitions as titles, task status and pinned resources change, reducing jumps, crowding and clipping when content switches or resource areas expand and collapse.
- Align effort-slider thumbs, dots and labels consistently, including single-level models and longer English labels.

## [0.9.3.4] - 2026-12-12

### Features and interface updates

#### 1. Boost coordination and task continuation

- Shared constraints, targeted instructions, peer questions and retry continuations in Boost no longer interrupt an in-progress model response. They are received at normal processing boundaries, consistently across local and remote work devices. Direct user guidance can still intervene promptly.
- Update Boost coordination to notify the leading assistant when tasks ask questions, fail, need clarification or finish, reducing repeated status checks and idle waiting. Parallel edits to shared files are instructed to prepare and check complete content before replacement, reducing exposure to unfinished files.

#### 2. File editing

- Edit supports multiple replacements in one file within a single request, alongside existing single replacements and replace-all behavior. Batch matches are located in the original file so earlier replacements do not affect later matches.
- Validate every target before writing. Missing text, ambiguous multiple matches and overlapping edits produce a combined error without partial changes. Successful edits replace the file in one step and preserve permissions, reducing reads of partially written content.
- Serialize edits targeting the same file to reduce concurrent overwrites. Invalid paths, argument combinations and text formats continue to receive specific feedback.

- Refine how the assistant handles consecutive edits and repeated verification: group confirmed changes, check automatically measurable issues first, and compare multiple interface variants together where appropriate, reducing one-at-a-time adjustments, repeated checks and waiting.

#### 3. Image context and long-running tasks

- After the assistant successfully reads and responds to attached images, tool screenshots or images returned by MCP, subsequent requests retain source references instead of repeatedly sending already-seen images, reducing image overhead in long conversations. Newly obtained images still reach the assistant normally.
- Retries after failures or cancellations preserve images that have not yet been read. Returning to an earlier branch can still access its original images. Task switching, reloading and session recovery preserve image sources for later reference.

#### 4. Conversation content display

- Fix incomplete Markdown styling in segmented messages. Code blocks, line numbers, language labels, lists, headings, quotations and links use consistent styling across ordinary and segmented messages.
- Adjust table spacing, padding, headers, borders and row hover states while preserving explicit column alignment. Improve table and code-block widths and horizontal browsing in split views to reduce overflow outside message areas.

## [0.9.3.3] - 2026-12-12

### Features and interface updates

#### 1. Execution and recovery after permission approval

- Approving a pending operation resumes the original tool and arguments directly, instead of relying on the model to request it again. This reduces repeated prompts, delayed execution and changes to the operation after approval.
- One-time approval belongs only to the resumed operation, including nested tool calls, and is unavailable to other concurrent operations. Continuation records are saved with the answer; recovery checks the original execution result to avoid repeating an operation with an existing result.
- When a batch contains multiple pending requests, resolving one advances to the next. A denial is not treated as authorization, and other pending requests remain available.

#### 2. Consistent full-access behavior

- Unify full-access and temporary full-access handling. In this mode, operations including deletion, browser file upload, extension and plugin changes, system trigger changes and advanced Office editing follow full-access authorization without additional confirmation fields or repeated approval required by other modes.
- Other modes retain their review requirements. Delegated tasks still return operations requiring human confirmation to the main assistant. Browser upload continues checking the page, target input and exact file contents and does not click a separate submit button.
- Update tool descriptions, confirmation prompts and browser documentation to align the assistant's instructions with the selected permission mode.

#### 3. Application operations and Office editing

- Application-operation authorization still checks for a valid tool execution context. Full-access operations are no longer blocked by an additional exact-request-text requirement; other modes retain their corresponding checks.
- Advanced Office editing can proceed directly in full-access mode. Office script execution in other modes explicitly reports when confirmation is missing so the assistant can continue under the selected permissions.

## [0.9.3.2] - 2026-12-12

### Features and interface updates

#### 1. Boost parallel task groups

- Add Boost to the reasoning-effort selector for a single turn. It uses the selected model's highest supported effort and asks the assistant to split work, coordinate dependencies and run tasks in parallel. The previous effort returns after sending.
- Add task-group and command-group views for queued, running, dependency-waiting, approval, completed and failed states. Address individual tasks, view their conversations and previews, and stop a task or the whole group. Retry a failed task without discarding completed work.
- Configure maximum Boost concurrency from 1 to 12, defaulting to 4. Tasks retain their assigned responsibilities, interface deliverables can expose desktop and mobile previews, and permissions retain their respective scopes.

#### 2. History and conversation continuation

- Update history loading in main chat, personal-assistant and split views. Older-message browsing continues receiving current updates while preserving reading position where possible. Merging history handles duplicates, deletions and retries to reduce reappearing or missing messages and retain run ownership.
- Side-assistant lists and synchronization read only the message ranges they need. First-turn naming begins when a reply starts, with a completion fallback for runs without text, avoiding duplicate naming requests.
- Refine model, reasoning-effort, permission and Boost controls while preserving the choices for the submitted turn. Improve voice-input and voice-command status handling.

#### 3. Top bar, terminals and resource status

- Update the top bar and resource area with conversation/file switching and centralized terminal and plugin views. Terminal lists show status and support creating, opening and closing terminals. Opening a terminal preserves its workspace and target instead of creating duplicates.
- Add active sensitive-resource status, including integrated screen and microphone usage. Inspect sources, invoke the corresponding stop action or open privacy settings.
- Refine pinned resources, model menus, history areas and memory-page styles, including interface changes made after the previous release, with narrow-layout and alignment adjustments. Settings preferences use separators and consistent spacing, with updated toggle backgrounds, borders and shadows.

#### 4. Permissions and task execution

- Refine deletion, overwrite and cleanup classification. Clearly scoped workspace operations follow the selected permission policy; broad or high-risk deletion still requires human confirmation. Mixed temporary and deliverable files are not treated as simple scratch cleanup.
- Show session-wide permission choices only when the request supports that scope. Improve instruction and execution-state continuation between the main assistant, remote work devices and delegated tasks.

#### 5. Android runtime

- Fix verification of compressed and unpacked runtime-image content, consuming and verifying the full compressed asset while preserving sparse-disk writes and progress reporting to reduce first-time setup failures.

## [0.9.3.1] - 2026-12-12

### Features and interface updates

#### 1. Workspace interface and navigation

- Update the top bar, pinned-resource area, account menu and notifications. Drag resources into the top area and manage pins together; notifications separate unread and earlier items, show unread counts and support marking items read. Theme controls offer light, dark and system options.
- Align controls, spacing and dialogs across chat, knowledge and files, memory, schedules, settings, search and feedback. Adjust narrow layouts, context-tree and interactive-card presentation. Update tutorials and guided steps to match current entry points.
- Adjust account-menu width and right alignment on desktop and narrow screens, keeping the popup within the viewport without spanning the entire mobile page. Adjust the help center’s Customize shortcuts typography, hover and keyboard-focus styles, removing conflicting legacy styles.
- Add Launch at login to desktop settings on supported platforms, with an explanation where unsupported.

#### 2. Conversation activity, history and performance

- Group consecutive reasoning and tool activity from the first item, showing current activity and completed processing time. Keep records tied to their user request and run so clock differences do not place activity before the question. Preserve grouping after saving, reconnecting and reopening.
- Adjust streamed-answer fades, history loading and positioning to preserve reading position and reduce duplicate display or jumps during saving and continuation. Context usage opens the context tree; question metadata and card actions receive matching presentation updates.
- Reduce repeated task-context reads, continuation and history-restoration work while preserving task ownership, edited context and tool records.

- Opening, inspecting and switching task context reads the content needed for the current task without expanding every inactive task. Saved contexts needed together are read in batches, reducing waits with many tasks or long histories.
- Message appends and task-state updates avoid repeated full-history reconciliation, unchanged writes and usage calculations. Read-only searches and inspections also do less extra preparation while preserving search scope, results and history.
- Improve waiting when concurrent operations access task context, reducing idle checks that compete with foreground work. Background learning finds the latest execution without traversing the entire history tree.

#### 3. Models, permissions and tools

- Update model selection with a reasoning-effort slider using the selected model's supported levels, including off and minimal where available. Keep settings synchronized on model changes and restore confirmed choices if saving fails.
- Improve OpenCode Go discovery of reasoning levels, context limits and vision capabilities, and model selection for auxiliary work. Fix forced tool choice, temperature and reasoning-content compatibility across model protocols.
- Allow ready parallel tools to execute while sibling tools await permission review. Aggregate multiple invalid-argument errors, coalesce repeated array issues and bound long error lists to help the assistant correct its inputs.
- Exclude inapplicable card tools and card context from delegated personal-assistant tasks. Fill omitted synthetic card identifiers while retaining duplicate-ID and selectable-table row checks.

- Invoking loaded, unchanged tools avoids repeated scans and parsing across all plugins and translation files. File changes, additions, removals and prior load failures still trigger checks. Repeated text requires less usage estimation and fingerprinting, and large content avoids extra copies.

#### 4. Attachments, cards and resource use

- Avoid repeatedly creating identical attachments when the same file is sent within a short interval. Fold large encoded images and image-heavy HTML tool results into retrievable content references, retaining useful previews without filling conversation context with encoded data.
- Improve length estimates for dense encoded content. Diagnostic replay omits unnecessary large debug fields while preserving usage and status information, reducing history and background-learning overhead.
- Improve browser screenshots, page commands and resource opening so screenshots reflect current page state. Adjust embedded-browser and card layout and fullscreen controls.

#### 5. Android startup, storage and browsing

- Reduce large intermediate files and duplicate copying during runtime extraction, image verification and disk preparation. Preserve legacy writable-disk contents and remove obsolete compressed intermediate files during upgrades.
- Check existing service health after hibernation before restarting. Improve startup progress, service recovery and connection handling. Reduce overhead in file access, directory listing and internal request proxying while retaining scope and size checks.
- Adjust system-edge scrims, workspace layout, browser URL checks and page commands for mobile display and embedded browsing.
- First-time setup decompresses and verifies runtime images directly, reducing multi-gigabyte intermediate copies. Unchanged, verified resources reuse verification receipts, and disk preparation skips empty blocks. Resume reuses valid services and connections with fewer serial requests and startup-progress checks.

## [0.9.3.0] - 2026-12-10

### Features and interface updates

#### 1. Workspace performance and long conversations

- Improve startup, opening chats, sending messages and continuing long tasks, reducing preparation time with extensive history or many tools. Search starts when needed, while idle sessions and unchanged files require fewer repeated checks. Full conversations, task context, edits and execution records remain available.
- Prepare neighboring history in advance and load it near scroll edges while preserving the reading position and surrounding messages where possible. A centered Load earlier messages button has touch-friendly sizing. Loading errors keep existing content visible, and the scroll-to-bottom action returns to the live conversation.

- Further reduce preparation before the first reply and long-task continuation. Workspace change baselines are prepared alongside assistant startup, while file-changing tools still wait for the baseline to preserve accurate change comparisons.

#### 2. Task execution, permissions and background work

- Improve synchronization of task context, plugin state and new messages across concurrent edits, chat switches and reopening. Reduce waiting when saving, restoring and inspecting status. Cancellation and failure recovery remain tied to the original execution; shutdown releases background work without letting one unfinished handler block other cleanup.
- External assistants using model connections can display text as it is generated. Idle connections continue delivering status, slow consumers cause less unnecessary background work, and long or similar tool names remain distinct.
- The personal assistant directs terminal execution to tasks. Eligible read permissions can be reused within the same execution, while denied, one-time, write and terminal permissions retain their own scope. Permission review and visual understanding use reasoning settings suited to the work.
- Background skill learning reduces work on empty skill catalogs, repeated workflows and oversized execution records. Each learning step receives relevant content and recent representative workflows, reducing its impact on ongoing work.

- Improve failure feedback for file reads, edits, attachment analysis, file delivery and web access. Distinguish invalid paths, directories, insufficient permissions, unsupported formats, network errors and timeouts. Search can recover from temporary failures and rechecks service health after configuration changes instead of remaining unavailable for the rest of a task.
- Preserve the tail of received output when terminal commands time out, and prevent noninteractive commands from waiting for standard input. Update subassistant and task-tool parameter descriptions and defaults, and fill missing card input defaults correctly.

#### 3. Images, files and content previews

- Vision-capable primary models can observe images directly with less repeated conversion. Attachment, knowledge and diagnostic-record storage and reads reduce duplicate copying while preserving original content, access scope and downloads.
- Charts, maps, PDFs, mathematical rendering and code highlighting load on demand to reduce initial interface load. Previews, interactive cards, maps and budget trends appear once their display resources are ready, retaining existing interactions and zoom controls.
- Library lists and card views automatically load the next page as you scroll. Adjust conversation-navigation text wrapping, content spacing, settings controls and popup layout. Fonts and styles update with the release to reduce stale presentation after upgrades.

- Fix opening the wrong task or tab from assistant browser resources when tasks share a tab identifier. Rapid selection changes reject stale requests, and reopening an existing browser pane restores the selected page. Adjust history-button and activity-summary typography and related pane layout.

#### 4. Home and weather updates

- Scheduled home refresh avoids repeated preparation triggered by conversation or weather changes between time slots. Failed updates gradually back off, with fresh checks in the next slot.
- Weather prioritizes structured local observations and short forecasts, falls back to search when necessary, and avoids repeated weather refreshes when no weather card is present.

#### 5. Android workspace

- Improve startup, control and recovery of the built-in desktop environment, and fix long commands being truncated during transport.
- Adjust frontend resource updates and internal access to reduce errors when opening the mobile workspace and running tasks.

## [0.9.2.16] - 2026-12-04

### Features and interface updates

- Improve paged loading and history browsing across the main chat, personal assistant, split conversations and side assistants. Recent-message windows reduce initial and synchronization work; scrolling to either edge loads neighboring history, alongside earlier, newer and latest controls.
- Keep neighboring messages visible, deduplicate page overlaps and preserve the reading position when possible. Bound the displayed history while scrolling to reduce page load. New replies do not replace older history being read; returning to latest restores live content. Chat switches, cleared history and reset generations are checked before reusing pages.
- Improve long turns with many tool activities. When the latest page contains only tool or assistant records, include the corresponding user request to make the task’s starting point clear while preserving pagination order.
- Improve scroll following in split chats and side assistants. Reading upward no longer repeatedly jumps to the bottom as content arrives; views at the bottom still follow new messages, and resizing preserves the reading position. Historical and live content remain separate, with a return-to-latest action.
- Fix missing initial context usage when opening a running chat. Read saved usage once on entry, then use live updates without rereading for every reply-state change. Switching chats and finishing execution still refresh the corresponding information.
- Reduce duplicate memory use in diagnostic records for image conversations while preserving image content, record lookup and exports. Image memory can be released along with the last associated records, reducing the burden of long-running image sessions.

## [0.9.2.15] - 2026-12-02

### Features and interface updates

- Improve permission-request recognition and presentation. Broad-read confirmations, task permission requests and extension changes display their authorization choices. Requests with explicit valid decisions and scopes are also recognized, preserving allow-once, allow-for-session and deny semantics instead of presenting them as ordinary questions.
- Fix display and submission for clarification and plan-confirmation choices that carry separate labels and values. Buttons show readable labels and submit the corresponding values. Plan confirmation retains approval with Auto continuation and rejection, while existing text choices continue to work.
- Align question choices across chat messages, background-conversation status previews and spoken prompts. Ordinary choices display and speak their labels, while permission choices retain their authorization descriptions. Answering a background chat from the sidebar also keeps labels separate from submitted values, reducing inconsistent presentation and incorrect submissions.

## [0.9.2.14] - 2026-12-02

### Features and interface updates

- Reduce repeated reads when sending to the main assistant, listing tasks and updating the sidebar. Healthy live streams supply messages and status; reconnecting or awaiting an answer resumes necessary checks. Starting a main-assistant reply updates its summary while preserving other tasks and pending questions.
- Improve task ownership checks, work-device lookup, notifications, context inspection and card reads without loading full history for basic state. Task lists reuse status and preview reads, and information reads block other interface requests less. Deleted tasks, ownership changes and missing records retain their existing handling.
- Reduce background card refreshes when cards are fully offscreen, the page is hidden or another book page is selected; refresh promptly when visible again. Unloaded book pages still load once for directory titles, while loaded cards avoid an immediate duplicate read. Animation, drafts, submission and retries remain available.
- Context usage indicators use live reply data instead of repeatedly querying during replies. Opening the inspector still provides refreshed details. Switching chats clears the previous chat’s usage, and pages without a visible indicator no longer make those queries.
- Improve the transition between replies and tool activity. Text preceding tool calls remains marked as progress. Completed final replies stay visible while saving, avoiding an unnecessary continuation indicator; later guidance, progress or activity can still show processing status. Attachment-only final replies are recognized too.
- Recheck stopped executions before continuation, including cancellation or failure recorded after an earlier check in the same session. Main-assistant and delegated-task sends skip ordinary-chat grouping work that does not apply, preserving task isolation, notifications and recovery.

## [0.9.2.13] - 2026-12-02

### Features and interface updates

- Improve long-conversation, task-context, context-graph and pinned-chat preparation, reducing repeated work when sending, restoring, checking status and switching tasks. Pinned chats read only the recent messages they display while keeping full history and task ownership available.
- Improve task-context synchronization across appends, edits, concurrent writes and reopening. Preserve call/result order and the current request’s context. Older dialogue without tool records can also be compacted while retaining the current request in full.
- Improve automatic recovery from temporary connection failures, server errors and interrupted streaming replies. Interrupted partial replies and reasoning are cleared before the replacement appears, including retries that return only tool actions, reducing duplicate or stale output.
- Reduce repeated model-configuration and history preparation, and improve DeepSeek reasoning restoration using the matching model, task and original records. Only try an alternate network connection when the endpoint offers both address families, avoiding redundant connection attempts.
- Background skill learning is now off by default, with matching initial settings and runtime behavior. Users can still enable it manually. Disabling it stops new browser-action and conversation-learning capture; enabled learning reads only the recent content needed for its summary.
- Improve custom interactive cards’ initial size and responsive layout. Cards default to 16:9 and use measured heights when needed. Updated content is measured again, avoiding stale heights; resizing, stopping and restarting retain a suitable layout, alongside existing fullscreen and interaction controls.
- Make right-panel resizing and edge-collapse smoother by reducing repeated updates and transcript reflow. Collapsing correctly frees chat space; reversing the drag reopens the panel, while cancellation and minimum-width behavior remain intact.

## [0.9.2.12] - 2026-12-02

### Features and interface updates

- Add paged browsing for long conversations, with Earlier messages, Newer messages, and a direct return to Latest messages. Open recent content first to reduce loading and rendering overhead while retaining access to older history. Reaching the end restores the live transcript. Prevent duplicate page requests, retain current content with an explanation after load failures, and keep pages separate when switching chats or clearing history.
- Improve sending, conversation restoration, status viewing, and continuation after tools finish with long histories and many tasks. Reduce repeated reading, copying, and rewriting of saved dialogue and task background. Process the records needed for current work as history grows while preserving complete history access and actual model context, without deleting conversation or tool evidence to shorten waits.
- Improve persistence and synchronization of messages, attachments, and execution results. Append new content to existing history while retaining order and provenance, reducing stale writes overwriting later content, duplicate delivery, and lost progress after reopening. Live replies, reconnection, and history browsing continue using the appropriate execution records, with attachments and generated files accessible from their original conversation.
- Show knowledge-source cards for attachments actually cited in the final answer, directly at the corresponding position in the reply. Uncited search hits no longer accumulate beside answers. Avoid repeated cards for the same cited attachment in a turn, prevent evidence from earlier turns or other runs being matched to the current answer, and defer final citation cards until the reply completes.
- Improve feedback and recovery for incorrect tool inputs across file reading and writing, search, replacement, terminal interaction, web fetching, browser uploads, media generation, schedules, and private assistant checks. Invalid paths, formats, ranges, or parameter combinations report correctable causes so the assistant can adjust its arguments rather than repeat the same input as a generic execution failure. Text replacement explains missing or ambiguous matches, and invalid regular expressions and timestamps provide clearer guidance. Permissions and execution boundaries remain in place.
- Strengthen consistency of task background, cards, Hooks, and conversation state across appends, switches, restarts, and concurrent edits. Existing conversations adapt to the updated storage while retaining edited content, task ownership, and execution evidence. Release background read and connection resources when processing ends or closes to reduce accumulation after repeatedly opening conversations.
- Prepare home updates using the required recent dialogue and configuration, reducing the effect of long conversations on refreshes. Retain weather lookup, silent preparation, and scheduled presentation, and continue checking for resets before publishing prepared content so older work cannot overwrite the reset home screen.

## [0.9.2.11] - 2026-11-28

### Features and interface updates

- Fix permission decisions losing their authorization meaning while passing through the conversation interface. Confirmation cards preserve the decision and scope behind Allow once, Allow for this session, and Deny, and resume using the actual option selected from the current card. Conversation history still displays readable option labels. One-time grants, session grants, and refusals retain their existing scope. Ordinary clarification questions remain text-based, and assistant answers cannot replace human authorization.
- Improve distinction and continuation between successive permission requests. Requesting the same operation again after a refusal produces a new visible confirmation rather than being hidden by interface deduplication. Answers to earlier cards cannot apply to later requests. Answers that do not select an issued option from the current permission card prompt you to choose again while retaining the pending request, preventing similar text, stale client submissions, or repeated answers from granting unintended permission.
- Restore permission options left pending by older versions during upgrade. Existing conversation cards that cached only display labels recover their complete options from the original execution record and retain the original request. Recovery neither grants permission nor reissues the operation, allowing correct choices after reopening the app.

## [0.9.2.10] - 2026-11-27

### Features and interface updates

- Improve conversation opening, restoration, and preparation after sending in long conversations and workspaces with many tasks. Reduce repeated full-history reads just to obtain current state. Reuse unchanged material more efficiently when preparing replies, continuing after tools complete, and appending task background, improving responsiveness with larger histories.
- Reduce unnecessary history reconciliation during status viewing and background updates. Cards, current time, task evidence, and work-device context retain their existing refresh conditions, while permissions and recovery evidence continue using the corresponding records. Preserve the actual model messages, tool definitions, and execution order without reducing task background to gain responsiveness.
- Strengthen context synchronization during concurrent edits, task switches, appends, deletions, and reopening. Reuse previously read content only after confirming the original records remain unchanged, and recheck when other writes occur. Handle conflicts where an earlier edit could overwrite newer records, reducing stale content or state being reused incorrectly. Task-background snapshots remain isolated from subsequent modifications.
- Reduce repeated loading and copying of lengthy history and tool output during conversation processing, and release temporarily retained history when related reads finish. Preserve committed results, pending questions, cancellation and failure state, retries, and history-compaction behavior while remaining compatible with existing conversations.

## [0.9.2.9] - 2026-11-27

### Features and interface updates

- Fix older language, workspace, and execution-policy guidance from previous task turns repeatedly entering the current task after a switch. Per-turn guidance now stays with its originating user message when that message is retained or removed. Current work keeps its own guidance, reducing unrelated background occupying context and unexpectedly oversized requests after switching tasks.
- Improve guidance ownership when reloading tasks, reopening conversations, and reading older history. Guidance without explicit source information is matched against the original conversation order rather than attached to another task. Guidance adjusted in the context inspector continues to apply with the current message. Preserve system instructions, current user text, tool calls and results, and existing append, replacement, and history-compaction behavior.

## [0.9.2.8] - 2026-11-27

### Features and interface updates

- Fix home greetings remaining stuck in an earlier time period after long conversations. Home preparation now uses the latest 20 real user messages and main assistant replies combined, reducing refresh failures caused by excessive history. Filter task notifications, background maintenance, tool activity, intermediate progress, and blank records before selecting recent dialogue so they do not displace useful exchanges.
- Reconcile confirmations, progress, and results from recent dialogue without additionally reading complete historical task content or task lists. Hide stale items unsupported by the latest conversation, reducing old work lingering on the home screen after it is no longer relevant. Existing cards retain presentation state without being treated as fresh evidence of task status.
- Align dialogue-change detection with the conversation actually used for home preparation, reducing unnecessary preparation caused by unrelated task states, tool output, or notifications. Time-period, new-day, and expired-weather updates remain available, and home preparation continues silently in the background.

## [0.9.2.7] - 2026-11-25

### Features and interface updates

- Keep user messages, assistant replies, tool calls and results, and later background additions together in each task context in chronological order. Inspect and edit the complete work record to understand the evidence and progress behind a task. Existing contexts and previously saved content remain compatible, and reopening a conversation does not duplicate already recorded entries.
- Improve how additional task and shared background joins ongoing work. New material stays where it was actually added rather than moving ahead of earlier conversation, and tool calls remain paired with their results. Repeated additions retain prior records and ordering, reducing unnecessary reorganization of older content and keeping later processing grounded in the existing background.
- Refine deliberate context organization and editing. The assistant can explicitly replace task background, and the context inspector can adjust retained conversation and execution content. Subsequent work uses the edited content while the original execution history remains traceable. Explicitly removed or replaced content does not reappear during synchronization. Switching and resuming tasks retain their respective backgrounds without treating historical tool calls as operations to run again.
- Update context search, task evidence reading, and the context graph to follow the complete ordered record, retaining work and source associations while reducing duplicate display. Reading, searching, and preparing subsequent model input keep snapshots independent so one read or edit does not unexpectedly alter another snapshot or another task's background.

## [0.9.2.6] - 2026-11-24

### Features and interface updates

- Add the Current time plugin, enabled by default, to provide the main assistant and execution tasks with time references in your configured timezone. Record the time when processing begins, then refresh during subsequent processing after five minutes, at a date boundary, after a timezone change, or when the system clock moves backward. Include elapsed time since the previous record to help with time-sensitive work. Reopened conversations reuse their saved reference, and compressed histories receive a new sample when needed. Idle models are not awakened just to update time, and the plugin can be disabled in plugin settings.
- Update OpenCode Go's default connection and model discovery to improve subscription model listing and conversation connectivity. Select the appropriate conversation endpoint for the model protocol and maintain consistent service routing across turns and tool calls in the same conversation. Routing identifiers do not expose original local conversation IDs; independent connection tests use separate identifiers, and custom service addresses retain their configured behavior.
- Improve model connection tests in Settings by allowing a sufficient but bounded response budget for models that reason before producing an answer. Reduce false failures caused by cutting the response off too early. Standard chat, Responses, Anthropic, and Gemini protocol tests use a consistent budget while still requesting a short confirmation.
- Refine software update feedback on the About page in Settings. Show download and verification errors in a separate status description while retaining the main version status when an update is available. Remove the premature cannot-verify message based solely on missing release checksum metadata. Actual download and verification results and failure details remain visible.


## [0.9.2.5] - 2026-11-23

### Features and interface updates

- Improve immediate synchronization of the personal assistant's task sidebar. Creating, updating, or stopping tasks, receiving or answering questions, and changing the work device refresh the list as changes occur. Combine bursts of changes to reduce repeated loading. Changes arriving during an existing refresh trigger another update afterward so the latest state is not missed.
- Reduce background sidebar refreshes while idle. Hidden windows pause list updates and cancel pending requests, then synchronize immediately when shown again. Reconnection and conversation reloads also refresh the list. Periodic reconciliation supplements immediate updates to recover missed changes. Failed refreshes retain the displayed tasks and show an error while allowing later recovery, and older responses cannot overwrite state after the window becomes visible again.
- Improve task-list and status responsiveness with many tasks or long conversation histories, reducing waits and interface pauses from reading lengthy messages and tool output. Local running state, pending questions, failures and retry details, stopped state, and completed results continue following current valid records. Remote tasks retain the status obtained from their execution device, distinguishing unknown status during device errors from tasks that have ended.
- Keep status viewing compatible with existing conversations and execution history on first open. Subsequent additions, edits, retries, and deletion of execution records update the displayed state. Preserve task branches, committed results, and recovery behavior without restarting tasks or repeating operations just to inspect their status.

## [0.9.2.4] - 2026-11-23

### Features and interface updates

- Expand an interactive page within a card independently into its current split pane. Cards containing explanatory text or several content blocks now place the fullscreen entry on the interactive page itself, giving it the available space while surrounding text and other blocks stay in their original positions. Regular cards without interactive pages retain whole-card fullscreen viewing. Entering and leaving fullscreen preserves the running page and its interaction state, and submission confirmation remains accessible in fullscreen.
- Add Stop running for interactive pages. Stopping ends the current page, clears its pending submission confirmation, and shows a Card stopped message with a Restart action. Restart reloads the interactive page. The stopped view retains its previous display space and remains usable in fullscreen, reducing sudden layout shifts.
- Refine actions inside paged card groups. Individual cards and interactive pages in a group no longer offer fullscreen buttons, keeping reading and navigation within the group's existing page controls. Interactive pages still offer Stop running. Cards in ordinary conversations, pinned areas, and detached windows retain their supported expansion behavior.
- Combine fullscreen and Stop running into a compact rounded control bar with consistent button sizes, icons, spacing, and light and dark theme styling. Stop uses a distinct red appearance and becomes disabled after stopping to prevent repeated clicks. Controls appear on top-right hover or keyboard focus and remain visible in fullscreen and on touch devices. Buttons retain descriptive labels, focus indicators, and fullscreen state feedback, while respecting reduced-motion preferences.
- Improve responsiveness and size positioning when expanding a card for the first time, reducing waits and pauses from repeated layout work. Hidden or disconnected areas do not attempt to expand. The expanded bounds continue following window, scroll, and pane size changes, and exiting restores the original position and keyboard focus.
- Improve task continuation after changing the selected work device. Before accepting an update or clarification answer for an existing task, compare the selected device with the original task device. If they differ, explicitly report that nothing was sent or queued and guide the assistant to start a new task on the selected device using a workspace on that device, carrying over relevant history and results without asking you to select the device again. Check old tasks that are running or have an unknown state before arranging new work to reduce duplicate execution. Existing tasks and previously accepted updates stay on their original device, while stopping tasks and reading evidence remain available across devices. Renaming a device does not count as switching it, and replaying the same rejected request cannot unexpectedly execute it.
- Fix task completion notices being delayed by unrelated remote-device waits. Newly completed local or remote tasks can notify the main assistant while an older remote task is refreshing slowly, its device is offline, or an input update is awaiting delivery. Retry notices when the assistant cannot receive them yet or delivery fails, resume unacknowledged notices after restart, and retain duplicate protection so repeated processing does not repeatedly deliver the same completion. Older tasks continue to be tracked on their original devices.


## [0.9.2.3] - 2026-11-23

### Features and interface updates

- Improve weather refreshes on the assistant home screen. Before preparing an update, look up current information for the location saved in the weather card or its weather-unavailable message. Follow the configured search provider order and try subsequent providers when the preferred service is unavailable. If the supplied evidence lacks a valid current observation, the assistant searches local weather again and checks the location, source, and observation time without treating the search time as the observation time. Missing evidence produces a short local weather-unavailable message, retaining the location for later refreshes and restoring weather display when current information becomes available.
- Open files from Recent Results more accurately in their original tasks. Full paths saved with a result can resolve to files under the original workspace, including path conventions from different operating systems. Distinguish files with the same name in different directories by their actual paths to reduce incorrect or missing matches. If the recorded conversation is missing or has no matching file, check the original task as well. Older results still resolve by card title or file name, and ambiguous matches explicitly direct you to the original task.
- Refine loading and unavailable states in result previews. Show the result title and loading feedback while opening, and clear the previous content and error when switching results. Missing files, read failures, and ambiguous matches have a dedicated preview with a file icon, result name, specific explanation, and close button, keeping errors separate from regular content and allowing you to close the preview directly.
- Reorganize Backup settings around Export backup, Restore from file, and Local backups. Local entries show their name, modification time, and size, with a direct restore action for each backup and an empty state when none exist. Before choosing an export destination, explain that backups include app configuration, sessions, attachments, built-in projects, and data from participating plugins, and that external project folders need separate backups.
- Require confirmation before restoring from either the backup list or a local file. Show the selected file name and explain that restoration replaces corresponding current data, that sessions, attachments, or built-in projects added since the backup may be lost, and that Cyrene needs a restart afterward. Cancelling confirmation or file selection leaves restoration unstarted. Disable backup actions while an operation is in progress to reduce duplicate submissions. Continue showing results and failure details in notifications, and improve backup lists and long file names in narrow windows.
- Fix incomplete model usage accounting for background home preparation. Preparation remains silent without inserting progress messages into the current conversation. Model usage that has already occurred remains recorded even if that home preparation attempt does not complete successfully.
- Adjust the assistant's floating entry point so it remains above conversation content while staying below top bar menus, preventing it from covering an open menu.
- Add fullscreen viewing for ordinary conversation cards within their current split pane, making long content and interactive pages easier to use. Pinned cards and cards in detached windows expand within their own areas without taking over other panes. The button appears when hovering over the top-right corner or focusing it with the keyboard, and remains visible on touch devices. Home overview cards keep their existing layout. Only one card expands at a time in each pane.
- Preserve entered values and the running state of interactive pages when switching card fullscreen mode, then return the card to its original position. The expanded area follows window resizing, scrolling, and pane size changes. A single interactive page can fill the available space, while longer regular content remains scrollable. Exit with the button or Esc, including while working inside an interactive page, and restore the previous keyboard focus afterward.
- Improve recovery when a model returns malformed actions. Unrecognizable action names or incomplete groups of actions stop the entire current group before anything in it runs, then ask the model to regenerate valid actions. This reduces partial execution and repeated failures from switching models without correcting the actions. Earlier completed actions and file content remain available, with explicit guidance to avoid repeating completed writes. Repeated correction failures terminate normally with an error.
- Keep the personal assistant's persona out of delegated execution tasks and tasks they further delegate, even when personality is enabled in Settings. These tasks stay focused on their specific requirements with less persona-related distraction. The personal assistant itself continues using the selected personality preferences.
- Continue applying the original memory guidance when task status notifications return to the main assistant conversation, helping task progress and results stay connected to existing preferences and background. These notifications are not consequently treated as new user information to write or archive into memory.
- Reduce unnecessary work-organization prompts in execution tasks. With only one unarchived workstream, older archived records no longer trigger a prompt to organize the work list. Reminders remain available when several unarchived workstreams exist, and warnings about the current conversation approaching its history capacity remain in place.


## [0.9.2.2] - 2026-11-20

### Features and interface updates

- Add reply style preferences for concise, balanced, or detailed answers and direct, natural, or warm tone, with an option to inherit existing preferences. Edit them in Settings or the assistant menu for subsequent turns. Explicit requests for length, format, tone, and audience take priority. Replies favor conclusions and usable deliverables while reducing repetition and unrelated disclaimers.
- Rework proactive assistant follow-ups. Enable Proactive Work and choose an average number of daily revisits, defaulting to one per day. Checks occur randomly between 06:00 and 22:00 in the configured timezone. A private follow-up compares the original request, task results, and newly verified information. Substantiated progress goes to the main assistant to decide whether to notify you. Already reported results, unchanged work, and work you stopped finish silently, and recently checked or pending work is revisited less often.
- The personal assistant can schedule a short-term private check for ongoing work, then inspect its progress and continue at the specified time. It can replace or cancel the check for that work. Checks resume when the assistant is idle with no pending question and survive restarts. Obsolete, cancelled, and pre-reset checks are discarded. They work independently of proactive revisits, stay with the original work, and produce feedback when relevant without appearing in your calendar or as a new user message.
- Improve recovery after task failures. The main assistant checks the task's current state, failure details, and queued updates before attempting authorized remedies. Retryable unfinished work gets recovery per failed run to reduce duplicate submissions, and rate limits retain the provider's waiting period. Missing credentials, permission, quota, or essential information produce a specific request for what is needed. User stops remain respected, and private checks can resume work after a wait.
- Add cloud speech recognition and DeepSeek speech playback, alongside configured MiniMax models and voices. Local recognition, preset playback, and custom voices remain available. Cloud speech uses enabled Model Services connections and their proxy preferences, with setup guidance when unavailable. MiniMax offers only the speech models enabled on the corresponding connection. Legacy automatic playback retains its local selection when cloud connections are added.
- Redesign Voice settings around separate local and cloud input and playback choices, bringing models, voices, previews, automatic playback, send-after-recognition, and silence stopping together. Download missing local models and view their progress directly. DeepSeek recordings stop and transcribe after a maximum of two minutes. Chats with text input can use available speech recognition to enter text. Custom voice reference recordings continue to use local recognition. Switching or leaving a conversation ends its recording, and late results cannot enter another conversation.
- Add text, files, images, or attachments alone while a reply is running in conversations that support follow-ups. Vision-capable models receive added images as part of the current request. Work switching, history compaction, and subsequent guidance preserve the original request and its images. Inputs temporarily awaiting admission retain both text and attachments. Failed sends restore the original conversation's draft while keeping later edits, and unavailable attachments prompt you to attach them again.
- Improve model and conversation errors. Explicit streamed failures retain recognizable causes, providing more specific feedback for exhausted quota, authentication, rate limits, and other run failures. Model service test errors appear beside the affected model or credential for direct correction. Editing the relevant connection clears stale test results, and redacted diagnostics remain available to copy.
- Open the corresponding card or deliverable file directly from Recent Results on the home screen in the right pane. Earlier saved home rows can resolve content using the original work and name. Missing or ambiguous matches show an explanation and retry option. Expanded task progress uses an explicit collapse label, and home content and action state display more consistently.
- Refine Settings navigation and layout with a returnable breadcrumb, consistent page titles, descriptions, sections, and actions, and fewer redundant headings and hints. Model editing, assistant behavior, and Voice pages load on demand with loading feedback. Model list and detail switching is more focused, and common behavior preferences, personality activation, execution limits, and discussion limits are grouped together. Forms, search, lists, and actions fit narrow windows more consistently.
- Stabilize the assistant icon and menu. Keep the loading pose until the welcome destination has been measured, then transition directly to it to reduce initial jumps. The menu follows its pane through scrolling, sidebar transitions, content resizing, and theme changes. Refine buttons, icons, and spacing across Quick Chat, Settings, memory lists, and cards.
- Refresh the Chinese and English repository homepages and documentation with localized demonstration video titles and more direct explanations of conversations, cards, plugins, permissions, local storage, and model configuration. Update the website's follow-up guidance and remove obsolete settings and behavior descriptions.

## [0.9.2.1] - 2026-11-20

### Features and interface updates

- Reorganize Settings into expandable groups for preferences, models and capabilities, connections, automation, and maintenance, with compact navigation and a separate profile entry. Network proxy and map settings have dedicated pages. Search by setting name, keyword, model service, or model name to jump to the matching option or connection. Existing settings links continue to reach their current destinations.
- Unify Settings cards, forms, buttons, icons, and disclosures, with revised spacing, alignment, and hierarchy in light and dark themes. Choice cards make language, appearance, voice mode, and map service selection clearer, and longer edits open in dedicated dialogs. Map settings provide expandable AMap key entry and save feedback. Unavailable custom voice modes explain their requirements.
- Redesign first-run setup around language, welcome, preferences, model connection, and assistant personality, followed by a review of the chosen settings. Configure theme, text size, timezone, desktop notifications, background operation, and quick chat during setup. Reopening can resume a saved step. Choose a provider preset or custom connection, select or enter a model, and verify the connection before continuing. Setup skips personality when its module is unavailable and loads its page on demand with a loading indicator.
- Rework model service lists and details to bring connection state, models, configuration, tests, and errors together. New models stay as drafts until explicitly submitted. Connection autosaves run in order and support retrying failed saves, so earlier responses cannot replace later edits. Switching protocols retains saved credentials. Model discovery errors provide context-specific explanations and copyable diagnostics with sensitive content redacted.
- Repair duplicate local Qwen3 Embedding entries created by older configuration upgrades. Confirmed generated duplicates are merged while retaining the selected model and ordered candidates. Distinct entries with user names or customized connections, proxy settings, dimensions, or other options are preserved.
- Update Plugin Center with clearer lists, filtering, counts, and activation state for packs, members, tools, and app entries. Removing an installed user plugin shows a confirmation and the affected contributions. Installation accepts folders, standalone Python files, and ZIP archives. The assistant can update an installed plugin with matching identity while preserving activation and data. Failed loading or startup restores the old source. Updates requiring restart are verified on the next start, and interrupted updates can recover.
- Display plugin tool interfaces directly in ordinary conversations, including interactive model usage reports. Each invocation has its own view and inputs, available during live replies and when reopening history. Saved inputs return in the same browser, and duplicate views are suppressed. Views load from their enabled owning plugin and show feedback when unavailable. The assistant can also scaffold tools and pages ready for inline conversation display.
- Extend user Hook automation with triggers for model requests, context changes, usage reports, and saved turns. Describe the intended action in Settings and let the assistant generate its configuration. Actions can display literal chat messages, give the assistant instructions, edit tool arguments or results, narrow the visible model tool catalog, ask a question, or block execution. Choose triggers and actions independently. Decisions for an upcoming target wait for its next occurrence, and answering a question resumes the operation. Instructions requiring an explanation before tool execution run before the tool, and related messages remain visible in history.
- Reorganize the assistant home screen into today's overview, continuing work, and recent results. Buttons with item counts expand pending actions, progress, and deliverables. Adjacent lists share compact controls, and weather advice can expand separately. Revise spacing and hierarchy for headlines, greetings, weather, and actions.
- Refresh home weather artwork and motion with local day and night effects. Weather can show an observed temperature, a condition, or both, including zero, negative values, and a known daily range. Temperature-only observations use a neutral background. Readings retain their source and timezone-aware time. Failed lookups reuse only a still-current reading for the same location. Missing location or current observations produces a brief unavailable message until fresh data is obtained.
- Create and use persistent cards in ordinary work conversations, including content, collections, data, forms, maps, and custom interactive pages. Cards, pins, and submissions belong to their conversation and switch with it. The assistant can place a card at a suitable point in a reply. The personal assistant continues to manage home and welcome cards.
- Combine existing cards into a paged book or a stack. Books can have an authored title, introduction, and cover. Browse with a table of contents, page controls, or touch swipes, with page and cover motion that respects reduced-motion preferences. Pin an entire group on the right, jump to chapters, and retain reading space after expanding content to reduce vertical jumps between pages.
- Improve card updates and history. A card appears once within each reply turn, with its current version at the new reference or after the turn's tool activity. Earlier turns retain collapsed, read-only snapshots that can be expanded to review the content at that time. Reopening restores the corresponding versions, and replayed older records cannot replace newer content.
- Improve custom card interaction and presentation. Bound inputs can immediately recalculate related numbers, charts, and conclusions. Draft inputs and device-local display preferences return when reopening. Cards resize with content and disclosures, wait for initial sizing to reduce flicker, and offer retry feedback on failure. Transparent surfaces, typography, spacing, and disclosure icons fit the surrounding reply. Optional form values may stay blank, and unchecked booleans can be saved and submitted. Explicit required confirmations still require a check.
- Browse pinned cards and groups together on the right of the current conversation. Newly pinned content becomes visible promptly and temporarily occupies the conversation panel space. Removing the last pin restores the previous panel preference. Closing the pinned column clears that conversation's pins after applicable unsaved-content confirmation. Switching conversations restores their own pins, and unpinned cards remain available in the transcript.
- Show schedules in the personal assistant as date-grouped agenda cards, with times, item counts, date ranges, and an empty state. Creation, editing, rescheduling, pausing, resuming, and cancellation can display receipts in the conversation. Rescheduling shows previous and new times, while pause and cancellation receipts identify the original time.
- The personal assistant can search knowledge documents and library records across projects. Clickable source cards show document names and quoted excerpts and open the original attachment on the right for side-by-side review. Repeated hits for the same source are combined.
- Improve PDF selection and copying around justified Latin text, bold headings, and word edges, reducing missing final characters, extra spaces, and manuscript line numbers in copied text. PDFs fit the available width and adapt as windows or split panes resize while preserving a manually selected zoom. Library, split-pane, and standalone previews share this behavior.
- Keep the assistant welcome logo visible until the first message, stabilize its menu as position, visibility, and theme change, and align task group bottom spacing with resources and navigation. Quick Chat selection, Settings disclosures, and card arrows use consistent icons, and automation tool selection removes a redundant hint.
- Improve failures when sending task follow-ups. Explicitly rejected inputs notify the main assistant promptly, while inputs with unconfirmed admission retry under the same message identity. Model rate limits defer follow-ups and retries until the provider's retry time, including across restarts. Exhausted quota is reported separately to reduce futile retries. Task failure, cancellation, and stale-inbox cleanup also produce more accurate running state and final-answer display.
- When a brief request is independent of the current work, the assistant saves that work and switches before acting or answering. Short lookups serving the active goal can stay with it, helping later work resume in context. Daily cleanup removes expired dated temporary memories from the personality file.
- Simplify updates in About, bringing current and available versions, download progress, verification, and installation together. Automatic updates and preview releases use expandable options. Release notes open inline and belong to the selected pending upgrade. When that release has no notes, the page reports their absence instead of showing the installed version's changelog.

## [0.9.2.0] - 2026-11-14

### Features and interface updates

- Click the Cyrene icon at the top of the main assistant conversation to open the assistant menu. It brings together customization, memory editing, and device selection. It also lists up to four recent activities with their status, and clicking one opens the original task in a split pane. With the corresponding modules enabled, you can edit collaboration preferences and toggle proactive reminders. The menu supports keyboard navigation and follows the pane's position and theme. Dragging the icon still lets you interact with it or move the pane.
- The device list shows the local device name immediately and updates connection status for paired devices. Click an available device to select it for new tasks, or use its menu to select it, revoke access, or remove the pairing. Offline devices remain visible. Selection is disabled while a device is being checked, is offline, or lacks execution access. You can revoke remote access on the current device, and the option to remove it is disabled.
- The main assistant can delegate new tasks to a selected paired device. That device needs Cyrene 0.9.2.0 or later and permission to run chat tasks in a shared workspace. Tasks use paths on the selected device. The main assistant and model settings stay on the local device, and work device selection is independent of the composer's remote context selection. Changing the work device applies to new tasks. Existing tasks receive follow-ups, answers, retries, and stop requests on their original device.
- Review remote task history, results, and registered deliverable attachments in the local assistant. Workspace files remain on the execution device, and follow-ups can continue the original task. Pending results can arrive after reconnection without repeating the work. When connection retries run out, the assistant saves undelivered inputs and asks how to proceed. It leaves the task status unconfirmed during the outage to avoid reporting an unverified stop or starting a duplicate run locally.
- Edit memories in a conversation. Open Edit Memory to review a summary, describe changes in your own words, and refine the draft before confirming. Confirmation applies the changes to the corresponding memories. If the source changed in the meantime, the editor asks you to review it again to avoid overwriting newer content. The main assistant and its tasks can also use existing project memories in relevant work.
- Improve closing and dragging split panes. Dragging a divider past the close threshold immediately previews the collapse, and reversing the drag restores the pane. Releasing still protects the main assistant pane and prompts for unsaved changes. The layout and transcript position stay steadier as a pane closes, resource panes close promptly, and an interrupted drag no longer drops the pane elsewhere.
- Refine the assistant and Workbench interface. When woken from sleep, Cyrene briefly opens its eyes wide, recoils, and looks around before resuming its live state. An active task or reduced-motion preference takes precedence. Sidebar menus avoid clipping in scrolling areas. The browser tab picker hides the generic icon once a site icon loads and keeps the fallback when loading fails. The home weather glow is more contained and fades within short cards. The bottom module dock uses the same opaque background as the module directory, and spacing around the composer, task resources, and top resource shelf is adjusted.
- While preparing the home screen in the background, the assistant can use enabled tools and extensions to check the weather, verify task progress, and find delivered results under the usual permissions. Prepared content appears at the scheduled time, and the prior weather reading and observation time remain available when a new reading cannot be obtained.
- The assistant gets a short preview of lengthy tool output and can read the full result in sections as needed. Results from parallel calls and lengthy error output can be retrieved individually. Older output stays available for reference in long conversations, reducing delays from rereading it in full.

## [0.9.1.7] - 2026-11-13

### Features and interface updates

- The built-in assistant and Workbench conversations now send uploaded images directly to vision-capable models. Send images on their own or with text and other files. The model can see the images without first calling the attachment analysis tool. If the selected model cannot accept images, the composer prompts you to switch models and keeps the images and draft ready to send.
- Improve continuity in conversations with images. Images in the current request stay available while the assistant decides which task to continue. After switching or reloading tasks, or compacting conversation history, older images remain as file references so the original images are not repeatedly sent to the model.
- Fix an issue where the assistant could fail to reply when OpenAI Responses rejected task tool parameters. Requests can now use these tools to switch, save and continue tasks.

## [0.9.1.6] - 2026-11-12

### Features and interface updates

- Expanded Bash activity records now show the full command inline after the tool name. Long and multiline commands remain available when viewing or copying the activity, and failed commands remain marked.
- Fix an issue that could prevent the assistant from creating or updating welcome cards during background preparation. New cards and updates to existing cards are saved as drafts and appear at the scheduled time, so preparation leaves the visible home cards intact.

## [0.9.1.5] - 2026-11-11

### Features and interface updates

- Create and update custom cards directly from an existing HTML deliverable in the assistant workspace or an associated task, such as a calculator, report or interactive page. The card saves a copy of the page and stays viewable if the source file is edited, moved or deleted. Select the file again to refresh the card. An unreadable file produces an error and preserves the existing card. Embedded HTML and total card content can now exceed the previous size limits, allowing richer pages and multimedia to display in full.
- Update the assistant home welcome schedule. Morning cards appear only if the first launch of the local day is from 08:00 up to 11:00, excluding 11:00. An earlier launch that stays open and later relaunches leave the morning display unclaimed. The other display times are 12:00, 18:00 and 22:00. While the app is running, it prepares cards half an hour early and shows them when due. Prepared cards survive a restart, missed periods are not replayed, and drafts cannot overwrite newer home edits or restore cards after an assistant reset.
- Write the home headline, greeting and supporting copy together for the intended display time, including references such as “today” and “yesterday.” The interface displays the saved wording. Greetings are simpler and more natural, with task names, decisions and progress in the relevant sections. Pending confirmations and recent verification are shown when supported by the task record.
- Permission prompts show the scopes available for each operation, such as allowing it once, allowing it for the current session or rejecting it. Browser uploads, remote operations, app controls, and Telegram and WeChat deliveries use their applicable scopes. Single-use operations offer one-time approval and rejection. The selected option determines the grant regardless of button wording, translation or order. Numbered selections in the terminal and external chat channels apply the selected scope as well.
- When moving, creating or deleting files, the assistant can check the exact source and destination in the same step and report the command result and file state separately. After warnings, timeouts or mismatches, it checks the actual files before retrying to reduce duplicate changes and inaccurate completion reports. Ready, independent deliverables are sent together to the main assistant conversation, with each delivery confirmed individually and retries limited to failed files.
- Task completion notifications give the main assistant the original final reply from that execution, with a way to continue reading long replies from the same run. The assistant can retrieve the latest result directly or inspect the end of execution records and identify empty entries. Follow-up reads verify that the source still matches. Running, waiting, failed and cancelled tasks, and completed tasks without a final reply, are identified separately to avoid delivering an old result or a progress update as the current outcome.
- Fix detached panes returning to the wrong workspace. Regular conversations and resources return to their originating project or assistant workspace. The main personal assistant conversation stays in the main window even when dragged from another page, and older detached assistant windows return only to the assistant workspace. The main conversation can still be rearranged within the window, and regular conversations can still be detached.
- Focus short-term memory on facts, preferences, recurring topics, action items and decisions. Retire automatic emotion summaries and memory sentiment scores. The terminal memory list drops the sentiment column, today's learned items are ranked by mentions, and legacy scores no longer affect retention. Skill learning stops flagging the preceding turn as corrected solely because a message uses wording such as “retry” or “fix,” reducing false feedback from ordinary requests.
- Expand a Bash execution record in the conversation to see the complete multiline command. Copying the execution record includes the command. A nonzero exit code marks the command as failed, while warnings alone do not mark a successful command as failed. Live and reopened history show the same details, with a single record per invocation and separate records for separately run commands.
- Improve synchronization of the main assistant conversation and status icons. Unchanged conversations retain their content and scroll position. Routine refresh pauses while the window is hidden, then resumes immediately when the window returns or the connection recovers. In-progress replies can reconnect, and previously displayed history and unanswered questions remain available during a brief disconnect.
- Expanded assistant task groups update their files, terminals and browser tabs as resources change. If one type temporarily fails to load, the existing content and other available resources remain browsable, with a retry notice and automatic recovery attempts. Returning to the window refreshes the list, and attachments and generated files from older tasks remain accessible in their original groups.
- Reduce background activity for home and conversation cards. Home cards refresh together and retain unsubmitted input during updates. Routine refresh pauses in hidden windows, and card interface animations pause when scrolled out of view or when the window is hidden. Animations resume from the same point when visible again.
- Give the Cyrene icon a sleep state. When the window loses focus or goes two minutes without interaction, the icon closes its eyes, shows sleep marks and settles into a still pose. Refocusing or interacting wakes it and shows the current assistant state. With reduced motion enabled, it goes directly to the static sleep pose.
- Reduce background activity while the app is idle. Assistant task messages, card delivery and follow-up after a terminal exits still resume when new work arrives, and pending retries continue. Workspace and remote desktop checks quiet down while idle and resume when work or a connection starts.

## [0.9.1.4] - 2026-11-10

### Features and interface updates

- Let the assistant search the current conversation's work titles, progress summaries, notes and historical dialogue by keyword, including archived work and shared background. Results are grouped by work with original excerpts and dialogue sources, and more results can be retrieved without first switching to or restoring older work. Finding relevant background before deciding whether to resume or start work helps reduce repeated questions and duplicate tasks. Searching preserves existing work and the currently active task.
- Improve continuity after answering clarification questions. The recently answered questions, options and answers remain temporarily available to the next task after the first switch, helping the assistant continue with confirmed requirements rather than forgetting answers, asking again or duplicating records. The original questions and answers stay with their source task and remain available when returning to it; temporary continuity ends at the next switch. Unloading and then loading work, reopening the app and continuing from existing history preserve this behavior. Permission decisions retain their existing handling.
- Make split-width dragging and long read-only Markdown previews smoother by reducing repeated layout work in long conversations and documents. Preserve the current reading position where possible after resizing, and restore all content when dragging ends, is interrupted or the preview closes. Editable Markdown retains its existing editing behavior, while text selection and normal interaction with lists and other content remain available.
- Fix the appearance of assistant sidebar task context menus so their backgrounds, borders, rounded corners and shadows follow the current interface theme in both light and dark modes. Existing actions such as pinning, renaming and deleting remain available.
- Improve immediate feedback after sending a message or answering a question. Processing appears as soon as the input is submitted, without waiting for server content, and remains visible when an empty reply first arrives to reduce flicker. Actual reasoning, tool activity or reply content replaces the fallback, which disappears when the reply finishes. Brief gaps during ongoing work retain the existing delayed indicator to avoid flashes. Waiting for an answer or reconnecting does not add an initial processing indicator, and conversation history and message order remain intact.
- Fix assistant clarification questions disappearing when a reply ends or the conversation refreshes. Questions and their conversation content remain available while awaiting an answer; older running-state responses no longer overwrite them or trigger repeated reconnections. The original question remains visible through a temporary connection loss and can be answered after reconnection. Answering hides it normally, and completion of the follow-up reply clears the old question. Questions in other conversations remain separate, and permission requests retain their existing behavior.
- Improve drag protection for the main assistant conversation. It remains in the main window and cannot be moved out through dragging or detached-window actions, while still allowing rearrangement between split panes and vertical positions within the main window. Ordinary conversations retain detached-window dragging, and panes that cannot detach no longer lose their ability to move within the window.
- Refine assistant replies, progress updates and cards to focus on the task, its progress, results and necessary questions, referring to work by name or purpose. Reduce unsolicited internal identifiers and background execution details; provide relevant explanations when the user explicitly asks for them.
- Let running assistant tasks receive additional or corrected requirements promptly and adjust work that has not yet been completed, without waiting for the entire current reply to finish. Updates can contain text, files or both. Tasks that are still running continue their existing execution while retaining completed actions and artifacts.
- Improve immediate communication between built-in Cyrene conversations. Messages to ready, running conversations are delivered during the sending operation so the recipient can use new information without waiting for its entire turn to end. Messages retain their source and recipients can reply to the original conversation. Incoming messages remain queued while a human answer or permission decision is pending and do not substitute for that answer or authorization.
- Improve the display and continuity of files supplied during execution. Files sent with additional requirements remain available in conversation history and subsequent task context, including their names and accessible attachment information after recovery. Tasks use the copy saved when the file was sent, so later edits to the original do not silently change previously supplied material. Repairing conversation history after a restart or interruption also restores attachment information.
- Change how task completion, failure, stopping and attention notifications reach the main assistant. While it is thinking or replying, notifications are retained until a subsequent normal processing point, reducing repeated interruptions from progress reports. Retries and application restarts preserve this behavior. Explicit task updates and conversation messages still take effect promptly, and later status notifications do not cancel an already received update.
- Improve message continuity while tasks start, await answers or finish a turn. Updates retain their original order while a task is not ready or is waiting for the user, then continue delivery when possible. If the original turn ends just as an update arrives, the update remains available for subsequent processing. Delayed send results, repeated send attempts and reopening the app are less likely to produce duplicate messages or processing, with attachments still referring to the content originally sent.

## [0.9.1.3] - 2026-11-10

### Features and interface updates

- Order assistant sidebar task groups from newest to oldest by creation time by default, placing newly created tasks at the top. Later progress updates to older tasks do not disturb this order, and existing explicit group ordering is preserved. Search and archived-task views use the same ordering.
- Let the assistant organize the context catalog for different work: revise names and progress summaries, archive completed or explicitly shelved work, and find or restore earlier work by name, summary or identifier. Archiving preserves background, history and progress; continuing the original work restores it automatically. Active work must first be checkpointed and left to prevent accidental archival. Archived work remains available after reopening the app without crowding the everyday catalog.
- Improve organization and continuity in long conversations. As conversation material grows, the assistant reviews outdated summaries and finished work and tidies the catalog when appropriate. It saves progress before changing goals, keeps related follow-ups with the original work, and continues retrieved tasks, reducing duplicate tasks and lost background.
- Adjust automatic task-group organization by temporarily suspending assistant-driven renaming, ordering, group archival, resource hiding and delivered-file association. Existing organization and resource records remain available. Sidebar expansion, collapse, search, resource opening and context-menu actions for pinning, renaming and deleting conversations remain usable.
- Refine background preparation of the assistant home. A dedicated background assistant updates welcome cards from actual task progress, pending confirmations and delivered results separately from foreground work. Existing cards and user inputs are retained, relevant sections appear only when useful, and outdated items are removed. Home actions continue their original task. Weather still uses a known location and actual lookup results, retaining the original observation time if a lookup fails.
- Synchronize the assistant status icon more reliably with actual execution. Completed, stopped or failed work no longer keeps thinking, replying or tool animations alive because of old running records, delayed refreshes or closing connections. Failures and cancellations do not play success feedback. New work and questions update the state promptly, and background completion feedback returns to idle afterward.
- Improve reconnection in assistant and ordinary conversations by checking actual run status before resuming a reply stream. This reduces repeated reconnections and busy composers after work has ended while preserving normal connection and display for replies still in progress.
- Show a spinner on running assistant task groups so ongoing work is easier to identify. Other states retain their existing task icons and colors.
- Refine the top Cyrene icon with a translucent backdrop matching the composer and bottom navigation, fading softly at its edges. Improve centering and the animation pivot while keeping the artwork, expressions and interaction symbols crisp, with coordinated materials in light and dark themes.
- Simplify custom-card headers by removing the redundant custom-type label and refining title, subtitle, spacing and pin-button layout. Long titles wrap naturally, archived cards retain a clear read-only label, and pinning and unpinning remain available.
- Allow custom cards to play audio and video embedded in the card, making generated multimedia viewable directly. Improve recognition of embedded content during card creation and updates, reducing failures caused by an omitted type marker. Existing text, forms, charts, maps and other native card content retain their usual presentation.
- Improve card and tool argument errors with the affected block, missing content, unsupported fields, available choices or text-length requirements. Nested card errors identify the specific location, and Chinese messages retain the relevant reason so the assistant can correct the request and continue.
- Check that one-time schedules still specify a future time when creating, editing or reactivating them. Elapsed times or missing valid future times produce a clear request to choose another time while preserving the existing task content and state. Selecting a future time allows the task to be enabled normally.

## [0.9.1.2] - 2026-11-10

### Features and interface updates

- Add a context menu to assistant task groups for pinning or unpinning, renaming and deleting the associated task conversation, matching ordinary chat actions. Open it with a right-click, the keyboard menu key or Shift+F10, and close it with Escape or a click outside. Opening the menu does not expand the task or open its conversation; the menu adjusts near window edges and remains visible outside rounded task-group boundaries.
- Preserve an existing task conversation and its pane position when expanding its resource group if the conversation is already open in either the left or right split column. Tasks that are not open still open in a split pane, allowing files, terminals and browser resources to be browsed without reopening or reloading the conversation.
- Refine task-group titles and borders while scrolling. Expanded titles remain sticky with a rounded top that follows the header, avoiding trailing straight borders and broken corners. Collapsed groups use a natural header layout with a transparent background. Task titles and resource names also use a consistent weight that better matches conversation text and improves readability.
- Improve translucent surfaces while expanding or collapsing the desktop sidebar, reducing stutter and sharp background text showing through navigation, the composer and other glass surfaces as the page changes width. The original appearance returns after the transition, including rapid reversals, interrupted animations and leaving the page; the system's reduced-motion preference is respected.
- Update “Reset personal assistant” in settings to clear the assistant's conversation history, context, all task conversations and related session archives together. It also removes task listings, task organization details, pending task messages and notifications so old tasks and reminders do not return after a reset. Other chats, long-term memory and app settings remain intact. The description and confirmation explain the deletion scope and irreversible nature, and a successful reset refreshes the page to show the cleared state.
- Check the main assistant conversation and every related task for active replies before resetting. If any reply is still running, reject the reset and ask for it to be stopped first, avoiding partially cleared conversations. Associated tasks missing from the task listing are also removed, and resetting an already-cleared assistant completes normally.

## [0.9.1.1] - 2026-11-09

### Features and interface updates

- Reorganize the Cyrene assistant sidebar into collapsible task groups containing each task's conversation, files, terminals and browser tabs. Groups start collapsed, opening a group opens its conversation, and tasks without resources open directly. Collapse preferences persist; search temporarily expands matching content and clearing it restores the saved preference.
- Let the assistant organize existing task titles, display order and resource visibility, and associate files delivered in the main conversation with their original task. Related follow-ups and revisions stay with the same task so conversations and results remain easy to find.
- Add archived task visibility controls. Archived groups leave the regular list and can be shown or hidden using the archived-tasks button. Archiving organizes the sidebar without stopping execution, deleting conversations or removing files.
- Align task file lists with conversation resources, including uploaded inputs, workspace changes and current deliverables. Associated files delivered in the main conversation also appear under their original task. Duplicate files are merged while tasks sharing a workspace retain resource ownership; files, terminals and browser tabs remain openable and draggable into split panes.
- Refine task-group hierarchy with aligned titles, icons and resource rows, and icon colors for planning, running, completed, attention and failed states. Long titles scroll on hover or keyboard focus, expanded group headers remain visible while scrolling, files show type icons or thumbnails, and browser tabs show site icons with a generic fallback.
- Open sidebar tasks in split panes while preserving the main assistant's working position. Protect the main assistant conversation from individual-pane closing, whole-column closing and edge-drag collapse. Other task and resource panes retain resizing, movement, closing and unsaved-change confirmation.
- Clarify coordination between the assistant and execution tasks: the assistant understands requests, assigns work, follows progress, checks results and delivers them, while task conversations carry out execution. Missing work and revisions continue in the original task without requiring the user to manage separate conversations.
- Improve artifact delivery. After verifying final files, the assistant proactively sends downloadable results to the main conversation with clear names and brief descriptions, including the latest version after revisions. A completed task, a path in a reply or a sidebar entry no longer substitutes for delivery. Missing, incomplete or undelivered files are followed up or explicitly reported; requests for interactive cards are fulfilled by displaying the finished card.
- Allow assistant-created execution tasks to search knowledge documents, literature and project memories across projects, with source-project labels. Search balances results from different projects and memory inventories retain filtering and pagination. Ordinary project conversations keep their existing read scope and project writes retain their original ownership.
- Adjust execution-task permissions: operations requiring individual human approval are denied by default. Tasks first try permitted alternatives and skip optional cleanup that does not affect delivery. Only restrictions that block the requested result are escalated to the main assistant with the action, reason, alternatives and remaining work, reducing repeated approval interruptions. Assistant replies do not count as human authorization.
- Allow automatic review of intermediate-file cleanup inside dedicated workspace scratch directories. This is limited to contents of the dedicated scratch directories within the workspace or its subprojects, excluding the scratch directory itself, outside files and links to external content. Deletions whose scope cannot be established retain the existing permission requirements.
- Improve interrupted-task follow-up by distinguishing user stops from application shutdowns and process restarts. Unfinished work interrupted by the system can resume in the original task after checking progress; user-stopped or deleted tasks do not restart automatically. Unknown causes and exhausted retries require inspection first, and outdated cancellation notices do not interfere with later execution.
- Refresh the empty assistant welcome page with a more prominent Cyrene icon, name and a concise prompt in a clean left-aligned layout. Short windows use a smaller icon and reduced spacing to keep the main content visible.
- Move the animated assistant status icon to the main conversation's top drag grip. It continues to reflect thinking, replies, tool execution, waiting, completion, errors and reconnection, with gaze, blinking and click feedback. The bottom navigation uses a static Cyrene icon, placing live status alongside the conversation.
- Add playful dragging of the top Cyrene icon in a single-pane layout, with resistance, tilt, slight stretching and a spring return. Its gaze follows the pull, while pulling distance and repeated shaking produce curious, strained or annoyed expressions and small symbols. Movement stays within the pane and resets on release, cancellation or window blur; reduced-motion and performance modes simplify the feedback.
- Improve grip click and drag handling: a light click retains the existing menu, deliberate dragging avoids accidental clicks, and multiple-pane layouts retain pane dragging. Menus anchor to the stable icon position rather than its animation and preserve the workspace theme, corners and shadow.
- Match bottom module navigation to the composer's translucent material, border and shadows in light and dark themes. Align navigation widths and positions with sidebar groups on desktop and mobile drawers. Assistant task lists can scroll behind the floating navigation with enough bottom clearance to bring the final item fully into view.
- Refine weather artwork with distinct cloud silhouettes and details for partly cloudy, overcast, rain, snow and thunderstorms. Improve sun, moon, raindrop and lightning placement and layering for clearer compact home cards.
- Synchronize weather cards and home atmosphere with local day and night: daytime runs from 06:00 to 18:00, with nighttime outside that interval. Clear and partly cloudy scenes switch between sun and moon, and cloudy or rainy nights use corresponding night colors. Saved observations no longer freeze the scene in daytime; temperatures and weather text continue to reflect the actual observation.
- Reduce assistant-home maintenance checks to once every two hours while the app runs. Home preparation uses the assistant's currently selected model. Without a configured model, saved cards remain available and preparation waits; later checks can recover after configuration without restarting the app or repeatedly sending invalid model requests.
- Improve interactive-card creation and updates with clear form-field titles, descriptions and underscore-containing names, reducing failures caused by mismatched field definitions. The assistant creates the requested card directly instead of leaving disposable probe cards. Archiving continues to retain card content and inputs and does not act as deletion.

## [0.9.1.0] - 2026-11-09

### Features and interface updates

- Reorganize the bottom module navigation: Work now contains both conversations and the board, with repeated selection switching between them, alongside a separate Cyrene assistant entry. Horizontal sidebar gestures follow the new module order.
- Add a dedicated Cyrene personal assistant page with one application-wide conversation. Continue the same assistant conversation across projects, module changes and app restarts while ordinary project chats keep their existing behavior.
- Let the assistant start independent tasks, follow up with more requirements, retry existing work and stop tasks. Each task retains its own working directory and browser state, so follow-ups continue the original work and stopping preserves its records and outputs.
- Add an assistant task sidebar showing titles, recent updates, execution states, pending questions and failures, with search and task switching. Use the home action or select the Cyrene entry again to return from task and resource views to the main assistant conversation.
- Reuse the familiar chat experience for assistant and task messages, thinking, tool activity, attachments and composition. Replies keep running across navigation; reopening a conversation shows cached history before refreshing it to reduce waiting and flicker.
- Let the assistant handle task clarifications from known information and ask the user when necessary details are missing. Users can answer clarification cards or type in the composer. Failed submissions remain retryable, with safeguards against duplicate answers and stale question cards.
- Show task permission requests in the main assistant conversation and apply the user's approval or denial to the original task. Tasks do not share authorization, the assistant cannot approve on the user's behalf, and existing permission modes remain in effect.
- Expose delivered files, terminals and browser tabs in the task sidebar, including drag-and-drop into split panes. Opening another task's resources preserves the current layout and resource ownership; dragging an already visible browser moves its pane instead of opening a duplicate.
- Improve task file lists by merging duplicate deliveries, excluding scratch files, uploaded inputs and internal tool output, and retaining the delivering task when workspaces are shared. The assistant can deliver files from its owned task workspaces for users to open or download.
- Let the assistant inspect task progress and relevant evidence, preserving progress when switching goals. Internal task status updates stay out of user messages while task results remain visible as normal assistant replies.
- Improve assistant memory handling for preferences, lasting facts and corrections by checking existing information and the intended scope, keeping temporary progress out of long-term memory and user information out of unrelated projects.
- Add a Reset assistant action to data settings. Confirmation clears the assistant conversation and refreshes the page without clearing ordinary chats. Cancellation preserves data; failures display an error and allow retrying.
- Update the Cyrene entry icon and animated status feedback for thinking, replying, tool use, pending answers, completion, errors, stopping and reconnection, including when viewing other pages. Each state has several motion styles with continuous transitions. Idle glances and blinking respond to the pointer or assistant composer, with hover, press and keyboard feedback. Completion, error and stopped feedback settle to rest; reduced-motion and performance modes retain static status indicators.
- Align assistant sidebars, conversation cards and split panes with shared corners, shadows, dark surfaces and composer spacing. Reuse Work's task-row geometry and status colors, and complete English and Chinese task-tool labels and descriptions.
- Add assistant cards in six forms: content, collections, data, inputs, maps and custom interfaces. The assistant can present summaries, comparisons, budgets, checklists, reference material and confirmation forms directly in the conversation. Cards remain available when reopening the chat, outside collapsed tool activity.
- Combine text, metrics, reference fields, checklists, tables, forms, timelines, file entries, charts and maps in one card, with task-specific ordering, stacked or grid layouts and compact or comfortable spacing. Forms support text, numbers, dates, choices and checkboxes; tables and maps support single or multiple selection, and checklist items can be checked directly.
- Map cards use the existing basemap and coordinate settings, with place notes, place selection and focused connections. Up to eight color groups and a legend distinguish places and connections. Connections represent relationships between places rather than road navigation routes.
- Pin ordinary assistant cards to the persistent area on the right using their header icon. Pinned and conversation copies stay synchronized, the scrollable area includes all pinned cards, and pins survive task changes and refreshes. Unpinning keeps the original card, and the assistant respects cards the user has explicitly unpinned.
- Updates appear in the existing card rather than adding duplicate cards. Saved inputs and pin preferences are preserved, and a changed form cannot silently discard valid input. Archived cards remain readable and can still be unpinned, with inputs made read-only; loading failures offer an in-card retry.
- Card inputs are saved as drafts and restored when reopened. Editing a draft is separate from submitting it, and displayed defaults are not treated as confirmed choices. If another operation changes the card, users are asked to review the latest content before submitting stale selections.
- Submitting or confirming a card adds a readable user message with the card title, action and field values, and the assistant continues from that input, including while already working. Past submissions retain the choices made at that time. Saved or sending status is distinguished from completion of the actual task.
- Card actions can continue their original task with its context and selections, even after switching to other work. Pending decisions and continue-work entries on the home surface can likewise resume the corresponding task through their actions.
- Preserve card inputs and the exact submission when a connection fails, with a retry for the same content. Saved inputs that have not reached the assistant can be resent, and pending delivery resumes after restarting the app without duplicating user messages. Clearing a conversation prevents old pending submissions from entering the new conversation.
- Custom cards can contain specialized editors, calculators or simulators and restore saved inputs like ordinary cards. A custom interface's submission request first presents its values for the user to confirm with the native confirmation button. Repeated refreshes do not overwrite ongoing edits.
- Add a return-home surface in the main assistant conversation, combining a contextual greeting, weather, pending decisions, work to continue and recent results. The assistant prepares the greeting from actual work; weather sits beside it, ongoing timelines start collapsed, and results use compact lists for a quick overview when returning.
- Show the return-home surface according to local time on the first daily visit and 12:00, 18:00 and 22:00 slots. Restarting or opening multiple windows does not duplicate a slot, and missed slots do not accumulate. Routine updates refresh existing content without repeatedly moving the home surface or interrupting reading.
- While the app runs, the assistant can prepare home updates from actual task progress even when foreground work is running or waiting for an answer. Finished updates appear together, without maintenance messages or partial results in the main conversation. Conflicts preserve the user's latest changes and are retried later. Opening the home surface reads existing content without starting an extra assistant conversation.
- Weather cards show location, conditions, temperature range and advice, with clear, cloudy, rainy, snowy, stormy, foggy or night illustrations that respect reduced-motion preferences. Stale weather is refreshed when possible; failed queries retain the previous observation for a later retry instead of inventing conditions. Updates pause when the app fully exits and are checked again on return.
- Home sections can be shown or hidden according to current needs while retaining their existing content. Home sections have no pin button and do not occupy the persistent card area on the right, keeping return-home information distinct from work cards the user chooses to pin.
- Improve live assistant conversations: completed replies immediately retain their full transcript, and older refresh requests cannot overwrite newly saved content. Temporary disconnections preserve visible messages and show a reconnection notice. Scrolling up keeps the reading position, with a button above the composer to return to the latest message.
- Assistant-created schedules are independent of the current project and can be viewed, edited, cancelled and inspected for run history from project calendars. A shared schedule is not listed repeatedly just because it appears across projects; ordinary project schedules retain their own scope.
- Improve dropping files into the composer: files and images dragged from conversations, resources or previews can be sent again as attachments without split-pane drop zones intercepting them. Link-only attachments fetch the original file before being added, avoiding visible but unsendable attachments. Duplicate resources are reduced, and switching chats during upload does not place the file in the wrong composer.
- Fix file-card drags turning into whole-window drags when crossing the title bar on macOS. The floating card preserves its fonts, theme and icons, while an ordinary click still opens the preview. Escape, cancellation and loss of window focus correctly end the drag and remove the floating card.
- Give resumable work contexts short titles and recent activation times. Switching to independent work saves current progress, returning resumes the matching task, and related follow-ups remain with the same work. Branching from history retains the titles, progress and switching state at that point without importing later work.
- Improve multi-turn conversations and tool use with official OpenAI GPT-6 models, along with tool-name compatibility across model services. This reduces rejected requests with tool history, empty replies and interrupted tool continuation while preserving familiar tool names in the conversation.
- Upgrade DeepSeek web search and page retrieval. Enabled official DeepSeek configurations can return query-specific summaries or page content, with readable page retrieval and direct retrieval fallback when the service is unavailable. DeepSeek search and page retrieval are billed separately from chat-model usage under the service’s pricing rules.
- Keep search aligned with enabled services and their configured order, trying the next available service after a failure. Direct page retrieval follows the search proxy; local and LAN pages stay local. Improve query-length, credential, quota and service-error messages.
- Improve drag-to-collapse for split panes. Hold briefly at an edge and continue dragging to collapse a panel, row or column; reverse before release to restore it. Ordinary resizing avoids accidental closure, transitions remain continuous, and cancellation restores the layout.
- Confirm unsaved edits before closing a whole column or a pane containing edited files. Cancelling preserves edits and layout. Closing keeps remaining conversations and resources correctly displayed instead of leaving an empty or unowned workspace.
- Fix hidden side panels intercepting drop targets in narrow windows, improve mobile drawer behavior with the assistant page, and remove excess blank space around the exceptional-status group in the top tab overflow list.
- Preserve the existing conversation pane when returning to the assistant home view, reducing reloads and retaining composer and scroll position. Store assistant and ordinary project split layouts separately so they do not overwrite one another.
- Improve the agent's understanding of the current split view. Closing or replacing panes updates the layout information; when the layout cannot be read, earlier left/right pane positions are no longer mistaken for the current state.
- Repair missing or malformed historical tool names, arguments and outcomes after task context restoration. Keep past work as reference material rather than treating it as new instructions to execute.
- Improve recovery after app restarts, interrupted tasks and new messages. Abandoned runs no longer remain indefinitely marked as running; operations with unknown outcomes retain interruption information instead of being marked successful or immediately repeated.
- Fix blank or tiny screenshots and stalled click targeting in background task browsers that have not been opened in the foreground. Pages can initialize and capture in the background without switching the task or page the user is viewing, retaining high-resolution capture and native screenshot fallback.
- Honor the manually selected model’s context capacity for long conversations, avoiding premature history compression caused by a smaller fallback model.
- Improve DeepSeek multi-turn replies and continuation after tool calls, reducing failures caused by mismatched thinking history. Abnormal tool-protocol text is no longer shown as a normal answer; the incomplete reply is withdrawn and handled by the existing recovery path.
- Report invalid requests more directly instead of repeatedly switching models only to encounter the same error. A single terminal command timeout no longer makes all later terminal operations unavailable for that run.
- Refine reflection and progress updates: reconsider the approach after repeated unsuccessful attempts rather than abandoning it after one ordinary tool failure. Complete required task-context switches before reporting subsequent execution progress.
- Fix duplicate permission activity across saved and live messages. Keep continuation work in its existing activity group with the same disclosure state, and prevent reconnection or waiting from relabeling completed work as processing.

## [0.9.0.2] - 2026-10-26

### Features and interface updates

- Refined the conversation context map header with a context-tree icon, a separate current-model label, and clearer spacing and hierarchy for the title, statistics, and close button. Long model names are easier to read.
- Added progress bars for context usage and cache hit rate alongside percentages and actual token counts. Message and turn counts remain available, and unknown statistics still display “—”, making conversation capacity and caching easier to assess.
- Header icons, model labels, progress bars, and separators follow the Workbench theme and font scaling. Statistics move to a second row in narrower windows, while message information gets its own row at phone widths to reduce crowding.
- Removed the map's separate full-screen toggle in favor of a consistent panel that occupies most of the window. Panning, zooming, overview, node details, and branch actions remain available, with space reserved for macOS window controls.
- Improved opening and viewing long conversations and maps with many branches. Unchanged maps reuse previously loaded history while preserving questions, replies, tool steps, branch relationships, and saved layouts.
- Automatic map refresh pauses while the application is in the background and resumes when it returns. Earlier reads no longer replace the newly selected conversation when switching conversations or refreshing quickly.
- Changes to branch names, notes, layouts, context content, or the active execution path refresh the corresponding map instead of leaving stale information visible. Historical relationships remain identifiable when a source conversation has been deleted.
- Improved streamed replies, long tool arguments, and large tool outputs to reduce delays and resource use while preserving reply text, reasoning content, tool arguments, and execution order.
- Preserved Chinese text, emoji, and text split across response chunks. Damaged encoding, interrupted responses, and incomplete tool arguments still report a failure instead of treating corrupted or unfinished content as a valid reply and continuing execution.
- Fixed repeated confirmation prompts for similar file deletions after choosing to allow them throughout the current conversation. Approval covers only the explicitly approved operation category in that conversation and workspace, and remains available when reopening the conversation.
- Remote file deletion and remote tool calls also respect conversation approvals while keeping the device, project, capability, and operation category separate. Changing the target or operation category requires a new confirmation. One-time approvals, denials, and operations requiring individual confirmation retain their behavior, and other conversations do not inherit approval.
- Fixed retrying a restored paused run potentially restarting unfinished operations from the old run. Retry stops the old run first so its tool operations or completion processing cannot execute alongside the new attempt.
- Improved code indexing and reindexing by reducing repeated work on unchanged files and dependency or build directories. Indexing one file or subdirectory preserves symbols, references, and imports already indexed elsewhere in the project.
- Improved indexing when files change during reading, become temporarily unreadable, or directory scans fail, avoiding incomplete results and unintended removal of unrelated code from the index.

## [0.9.0.1] - 2026-10-21

### Features and interface updates

- Added an interactive, editable conversation context map. Open it from the context indicator beside the composer to explore questions, replies, tool steps, context, and branches. The model-input list and full-screen view remain available.
- Related conversation forks, regenerated replies, and revisions appear together, with current and historical paths distinguished. Shared earlier content is grouped while retaining access to each source conversation.
- Selecting a historical node only previews it and does not change where messages are sent. Explicit actions let you switch conversations, continue from a completed reply, or create a branch and regenerate the original question.
- Pan, zoom, use the minimap, drag nodes, arrange automatically, fit the canvas, view the whole graph, or return to 100%. The initial view prioritizes readable questions and answers; selected nodes are located automatically and remain visible when the panel resizes.
- Search node content and use the navigation list to locate a node. Collapse or expand descendants, temporarily hide nodes, and restore hidden content to make long conversations easier to explore.
- Prompts, personality, language preferences, workspace rules, memory, and other input appear in expandable context groups, with task documents grouped separately. Individual items remain available for inspection, navigation, and editing.
- Tool calls and results have separate cards showing tool names, counts, completion or failure, and their relationships. Show or collapse tool steps together while retaining full arguments and results in details.
- Node details show complete content, model messages up to the selected node, effective input for its branch, sources, and revision information. Nodes outside the current model input are clearly identified; older history without itemized records can still show model messages from that path.
- Edit user questions, assistant replies, system and context content, complete tool-result groups, compaction and reflection content, and task documents. Saving creates an independent revision branch, preserves the original conversation, and clearly marks manually edited replies.
- Save an edited question as a draft awaiting generation, or create a branch and generate immediately. Saved drafts remain usable after reopening or restarting, without adding the same question twice when generation begins.
- Editing content in the existing model-input list also saves to a new branch and opens the new conversation, preserving the history being inspected.
- Copy a question from one branch after a completed reply in another using buttons or dragging. Preview the differences between both model inputs before confirming. The new draft uses the destination history and retains related attachments; later answers from the source are not presented as newly generated results.
- Add context after a completed reply, reference a pinned node, or remove a context item in a new branch. Context edits can apply to the historical snapshot alone or to subsequent turns in that branch.
- Pin a comparison baseline to compare another node's content, effective model input, and model configuration. Restore earlier content as a new branch while retaining the current revision.
- Rename, color, favorite, archive, restore, or delete branches. Deleting a branch preserves descendant branches, and a source placeholder remains when the original conversation no longer exists.
- Add and save branch notes for organizing the graph; notes are not sent to the model.
- Undo, redo, and save layouts, including node positions, collapsed groups, hidden content, viewport, and selection, then restore the saved layout when reopening.
- Export complete text content as JSON or Markdown, or export the visible graph as SVG or PNG for sharing and records. Attachment files themselves are not included.
- Node context menus provide editing, question copying, pasting as a branch, regeneration, continuation, conversation switching, hiding, and comparison according to the selected node's capabilities. Context groups also support inspection, expansion, and collapse.
- The canvas context menu offers fit, overview, 100%, automatic arrangement, save, undo, redo, restore hidden nodes, and refresh. Menus stay within window boundaries and support arrow keys, Home, End, Escape, and outside-click dismissal.
- Unsaved content or notes prompt you to keep editing or discard before switching nodes or conversations or closing the map. Conflicting operations are restricted while busy to protect drafts.
- The header retains the active conversation's model, context usage, cache hit rate, and message count. Unknown statistics display “—”, and historical node details are clearly separated from active-conversation statistics.
- Refined the map layout with a compact header and toolbar, a consolidated More options panel for display, layout, navigation, and export, and a separate branch navigation row. The details panel occupies space only when a node is selected.
- Details are organized around content, model input, source and revisions, and branch settings. Primary and additional actions are separated, with icons and explanations; tool cards, groups, and the active path are easier to distinguish.
- Controls, context menus, overlays, selection, the minimap, and connections follow the workbench's light, dark, and accent themes. On narrow screens, details move below the canvas with independent scrolling; full-screen and button layouts also adapt to window size.
- Fixed completed first-run setup reopening after a restart and asking for model setup again. A temporarily unavailable model or unreadable setup item no longer makes completed onboarding appear unfinished. Incomplete setup can still resume, and explicitly resetting app data still allows a fresh start.

## [0.9.0] - 2026-09-21

### Agent execution, plans, and long-running work

- Agents can continue through reasoning, tool use, verification, and follow-up work in one request, while discovering available tools on demand and recovering from correctable tool-selection errors.
- Persistent Plan and Goal workflows add reviewable steps, dependencies, scope, constraints, acceptance criteria, pause/resume controls, and evidence-based completion review.
- DeepReflect can reassess the actual goal, verified facts, failed assumptions, and next direction without losing the original request or completed work.
- Mid-run guidance and permission answers are preserved and applied safely. Tool failures carry actionable retry information, repeated failures are bounded, and unexpected internal failures receive limited recovery without repeating completed actions.

### Subagents, task contexts, and conversation collaboration

- Independent, discussion, and synthesis subagents have separate histories, limits, checkpoints, evidence, and explicit complete, partial, or blocked outcomes.
- Large projects can use isolated task contexts that pause, resume, unload, and reload without mixing another task's messages or tool results. Near the context limit, work continues in a new segment with saved progress and evidence.
- Agents can discover other local Cyrene conversations and hand off context or follow-up work. Ordered delivery survives restarts, resumes idle recipients, and never counts as user authorization.
- Normal repeated reads, discovery, polling, and waiting no longer trigger premature “no progress” shutdown, while time, cost, tool, context, and completion limits remain enforced.

### Plugins, extensions, and Hooks

- A unified plugin framework now covers model providers, tools, app services, context, Hooks, and interface integrations. Plugin Center supports discovery, search, categories, status, enable/disable controls, details, restart requirements, and removal.
- Plugins can be installed from a local folder or ZIP with path and content checks. Failed plugins remain inspectable and repairable without affecting neighboring plugins, and updates preserve disabled choices.
- Plugin creation supports drafting, editing, validation, review, installation, and capability checks; changed drafts must be reviewed again before use.
- Natural-language Hooks can run around conversations, model requests, tools, context changes, usage, commits, and stopping, with testing, editing, enable/disable controls, audit, and run history.
- MCP services, CLI tools, user plugins, and remotely granted capabilities use the same discovery and permission flow.

### Models, routing, and reply compatibility

- Model settings now unify providers, connections, models, and routing for main, helper, vision, and embedding models. Built-in paths include OpenAI-compatible services, Anthropic, Gemini, DeepSeek, MiniMax, Kimi, GLM, OpenRouter, Alibaba Cloud, AMD, Ollama, local ONNX, and custom endpoints.
- Codex OAuth adds in-app sign-in, model choice, usage checks, and its managed CLI runtime. Authentication, quota, and model errors remain visible without silently switching providers.
- Cyrene-managed local models and Qwen3 Embedding appear in the connection list; Codex and local connections can be removed and added again.
- Streaming text, reasoning, tool calls, usage, and model identity remain linked. Empty or truncated replies, incomplete tool arguments, and broken text encoding enter visible recovery rather than being saved as normal answers.
- DeepSeek thinking conversations, Anthropic output limits, tool-required replies, cache separation, and capability checks now match each service more reliably. Upgrades preserve credentials, custom IDs, profiles, and routing while removing unused duplicate defaults.

### Conversations, Quick Chat, streaming, and split workspaces

- Conversation uses one ordered timeline for user messages, replies, reasoning, tools, progress, questions, permissions, waiting, failures, and completion. Live Markdown, code, activity cards, and final replies transition more smoothly.
- Reconnects resume from the last position without duplicating events. Failed, cancelled, completed, retried, or shutdown-interrupted runs keep the correct final state and preserve completed work.
- Split Agent workspaces support side-by-side or stacked conversations, resizing, swapping, detached windows, and merging back while keeping each conversation's state and scroll position.
- The composer can select workspace files, attachments, MCP, Skills, visible panes, and pinned resources, and supports slash commands, paste, edit, regenerate, copy, and attachment actions.
- Main Conversation, split panes, Side Agents, Quick Chat, browser entry points, and desktop entry points now show the same run history, message order, and completion state.
- Conversation cards can be pinned and groups keep their saved order. Board cards have more consistent density, state display, and actions. Per-conversation memory learning can be disabled and its sources inspected.

### Coding, projects, files, and terminals

- Coding combines full-file reading and writing, precise edits, search, symbols, analysis, Git, builds, tests, and previews without the former fixed full-file write limit.
- JavaScript/TypeScript, Python, Go, Rust, Java, TeX, Make, GitHub, and general projects receive relevant actions in one project workspace.
- Persistent terminals and background commands survive page changes and restarts with complete screen state, high-volume output, history, multilingual text, emoji, colors, and control sequences.
- Managed SSH terminals support remote directories and recoverable tmux sessions, including reconnect behavior and clear remote directory, title, state, and exit information.
- Terminal recognizes Codex, Claude Code, Gemini CLI, Kimi, OpenCode, Aider, Qwen, Copilot, Goose, Amp, and MiniMax CLI Agents and separately shows active, waiting, completed, failed, interrupted, and unread-output states.
- Agents can identify the visible current, left, or right terminal, including SSH sessions not bound to the current conversation. Timeouts and cancellation stop the whole process tree instead of leaving background children running.

### Browser, web search, and content

- The browser workspace adds tabs, navigation, refresh, wait, screenshots, upload, download, find, login takeover, shared user/Agent pages, picture-in-picture, maximize, and detachable-window workflows.
- Agents can inspect visible content and controls, click, type, scroll, wait for changes, and follow nested interactive content using traceable page references.
- Web Search supports multiple engines, source links, previews, full-page reading, local or external SimpleXNG, and the user's selected proxy route.
- SimpleXNG engines can be enabled individually, reset to defaults, or extended with custom JSON and HTML sources using GET, JSON POST, form POST, relative links, content types, and secret request headers.
- Large attachments, web pages, tool results, and paginated content can be read on demand with evidence locations retained. Local interactive HTML previews can open safely inside Workbench.

### Memory, knowledge, Skills, schedules, and proactive work

- Memory now combines SOUL, short-term, project, structured, and archived-conversation sources with search, editing, disable/restore controls, provenance, revision, conflict handling, retry, and source withdrawal.
- Knowledge supports document import, parsing, OCR, hybrid retrieval, publication metadata, collections, tags, notes, annotations, import/export, and local Zotero import.
- Skills can be installed or learned from successful workflows, then merged, parameterized, approved, versioned, rolled back, activated, retired, and reviewed through run statistics.
- Persistent entities track tasks, issues, decisions, projects, events, and habits with state, due dates, priority, relationships, and sources.
- Optional proactive work acts only on registered active items with completion checks, cooldown, deduplication, blocking explanations, and optional silent completion.
- Scheduled work supports one-time, interval, and cron timing, time zones, history, pause/resume, cancellation, and deduplicated delivery back to the originating conversation.

### Channels, notifications, and quick entry points

- Telegram and WeChat channels use the same plugin-based Agents, tools, context, and result delivery as Workbench, with their enablement and runtime state managed by the owning plugin.
- Notification Center refreshes when opened, closes reliably, links back to relevant conversations, and preserves traceable update failures and background-task states.
- Quick Chat shares Workbench's Agent runtime, history, and message rules so a quick request can continue in the full workspace.

### Desktop control, remote devices, and cross-device work

- App Use can inspect and operate accessible macOS and Windows interfaces through click, input, selection, scrolling, and drag, while Linux reports only the semantic actions it can actually verify.
- Device pairing adds shared projects, file transfer, remote tasks, remote Conversation and Goal control, and authorized remote plugins.
- Remote Desktop adds screen viewing and control, multiple displays, audio, and file capabilities with explicit enablement and visible status.

### PowerPoint, images, video, music, and voice

- PowerPoint supports live authoring and direct PPTX editing: create, open, inspect, edit, add slides, text, shapes, lines, images, editable tables and charts, arrange layers, render-check, undo, and save.
- Image generation and editing supports references, localized edits, variants, dimensions, and transparent backgrounds.
- Video and music jobs run in the background with progress, retry, wake-up, and result delivery, while media settings choose separate providers, models, and defaults.
- Voice unifies speech recognition, synthesis, microphone input, playback state, and direct voice requests in the current Conversation.

### Cyrene Doctor and safe recovery

- Cyrene Doctor checks configuration, model connections, plugins, conversation runs, project memory, and learning from Settings, Help, error, and failure entry points, without requiring a model for basic evidence.
- Reports can be saved, refreshed, and exported without collecting credentials or conversation/request/response bodies. An isolated Doctor Agent can analyze the redacted report without inheriting ordinary memory, Skills, MCP, files, or terminals.
- Doctor can investigate a selected local plugin in a copy, show a proposed repair and its validation, and apply only after confirmation and a fresh file check. Failed apply, reload, or validation attempts preserve rollback and partial status.
- A failed desktop Python backend opens an offline recovery page instead of closing the app; offline Doctor is also available from the command line.

### Updates, backups, settings, and data safety

- Updates add release notes, progress, resume, package verification, restart installation, and a separate proxy choice. Failures distinguish network, proxy, server, disk, permission, and file-lock causes.
- Windows waits for the app and terminal service to exit before replacement and preserves a downloaded installer for retry; the next launch retains the failed stage, reason, and log location.
- Application data can be backed up and safely restored after version, content, and free-space checks. Import, export, and cleanup are consolidated in Settings.
- Settings now consistently covers language, theme, text size, models, media, browser, search, proxy, notifications, voice, maps, plugins, tools, shortcuts, data, updates, and Doctor. Saved secrets are never shown again in the interface, reports, or Agent context.

### Android local workspace

- A single ARM64 APK now runs the Cyrene workspace locally on Android with the same projects, model settings, Conversations, Agents, tools, memory, knowledge, Schedule, and Settings as desktop; no separate runtime app or computer backend is required.
- Startup shows real preparation stages and measurable progress, reuses healthy prepared resources, coordinates reconnects, and provides retry on failure.
- User-triggered hibernation saves project files, services, terminal programs, and unfinished state before stopping the environment, then safely resumes once on the matching version without overwriting newer files.
- The native full-screen browser lets users and Agents share tabs, login state, cookies, touch, system keyboard, file picker, navigation, reading, clicking, typing, scrolling, waits, and viewport captures.
- Phone toolbars, tab center, swipe-in side cards, Schedule, Board, Memory, Knowledge, project tools, Terminal, Settings, Doctor, Personal info, version pages, soft keyboard, and dark surfaces now use responsive layouts.
- Android remains experimental: first startup needs substantial time and storage, old two-app builds are not migrated automatically, and not every desktop external tool is verified on phones.

### Desktop interface, accessibility, performance, and reliability

- Windows and Linux use a consistent native-style title bar; Linux detached panes regain native dragging, maximize/restore state, and merge-back behavior.
- Floating cards, headings, tabs, icons, buttons, forms, empty/error states, themes, Chinese/English typography, keyboard focus, Escape behavior, touch targets, narrow layouts, selection, and reduced motion are more consistent across Workbench.
- Long Conversation history and live events merge in order without changing message order or deduplication. Streaming, expanded cards, pane resizing, terminal history, diagnostics, plugins, projects, and unchanged resources avoid unnecessary refresh work.
- Separate conversations no longer block one another on context or cache reads. Concurrent saves across conversations, Schedule, analytics, projects, memory, knowledge, events, and background results are more reliable.

### Stable platform and release coverage

- 0.9.0 ships together for macOS, Windows x64, Windows ARM64, Linux, and Android with one version and these release notes.
- Release assets include macOS DMG; Windows x64 installers and portable packages; Windows ARM64 plus compatibility components; Linux AppImage, Debian, and RPM packages; and an Android ARM64 APK with SHA-256 checksum.
- A release is complete only after version, tag, main-branch, CI, build, install, startup, basic-use, and upload checks pass for every platform; any failed platform prevents an all-success result.

## [0.9.0-beta20] - 2026-09-11

beta20 adds user-controlled full hibernation and recovery for the Android local workspace, while tightening the mobile presentation of the browser and Workbench. Reopening the app can continue the previous local environment, files, and terminal state; a forced exit, upgrade, or invalid recovery state safely starts again from current data. DeepSeek thinking-model and tool-call compatibility is improved, alongside visual fixes for the composer, dark side rails, Board, and mobile message actions.

### Android workspace hibernation and recovery

- The Android persistent notification now includes Hibernate. After the current task finishes, users can save the entire local workspace and stop its background environment; the next launch restores the saved working state instead of performing a complete cold start.
- Hibernation preserves project files, running local services, and programs that are still active inside terminals. Restored terminals can accept new commands, and data written before the save remains available.
- A recovery state is used only once and is tied to the current installation and workspace resources. After an app upgrade or when recovery data is missing or incompatible, Cyrene falls back to an ordinary startup instead of forcing an outdated state to load.
- If the app is force-stopped after a normal hibernation, Cyrene starts from the current on-disk data rather than returning to the earlier hibernation point and overwriting later saves. Consumed or invalid recovery states are never reused.
- The local environment remains stopped after hibernation and cannot quietly resume work after saving. Reopening reconnects the interface, corrects the time, and confirms that the environment is ready.
- Results for large, unchanged application resources are reused to reduce repeated checks during normal recovery, while integrity and safety checks still run on every entry.
- Moving the app to the background does not hibernate it automatically, so existing background behavior is unchanged. Hibernation happens only when the user explicitly selects it; active network requests should still be allowed to finish first.
- Visible Chinese and English status messages cover hibernating, saving, restoring, falling back to a normal start, and failures, so users can tell which recovery path is active.

### Android browser and mobile interface

- Android's native browser now always uses the full-screen presentation instead of exposing the desktop picture-in-picture window or Restore size button. Back, tab switching, refresh, mute, and page interaction remain available, avoiding a floating browser state that cannot be sized appropriately on phones.
- Guidance and action overlays above the conversation composer now sample the page separately from the input surface. Translucent layers no longer stack or pull underlying text into the composer, with more consistent glass treatment in light and dark themes.
- Conversation, Schedule, Library, and Memory side rails share the same opaque surface in dark mode, removing color shifts caused by the page underneath when switching modules.
- Board's left card now reserves the correct clearance below the fixed toolbar, keeping Search and tool controls fully visible while preserving the standard floating-card margins.
- With performance mode enabled, Scroll to bottom uses a clear solid background instead of allowing conversation text to show through after blur is disabled.
- Message timestamps, status, and actions wrap reliably on phones. Action buttons retain a consistent 32-pixel touch area instead of crowding one another with long status text or on narrow screens.

### DeepSeek conversations and tool use

- Improved multi-turn compatibility for DeepSeek thinking models. Cyrene preserves the information DeepSeek needs to continue the current conversation, reducing rejected follow-up requests.
- DeepSeek conversations now retain the continuity needed when tools are available. A tool call can continue the same conversation even after an ordinary assistant answer instead of requiring a new chat.
- When the user or Agent explicitly requires a tool call, Cyrene automatically selects a response mode compatible with that requirement, avoiding failures from combining forced tool use with thinking mode. Tool permissions, the selected tool, and the meaning of existing features are unchanged.

## [0.9.0-beta19] - 2026-09-11

beta19 moves Cyrene for Android beyond simply opening the desktop Workbench and toward a workspace that can be used continuously. Startup now reports its current stage and measurable progress, an in-app native browser shares pages with the Agent, and recovery, reconnection, and long-running stability have been improved throughout. Web Search adds per-engine selection and custom sources, while the mobile toolbar, side cards, Schedule, Board, project tools, composer, and Doctor receive another focused interface pass. Desktop and Android continue to use the same projects, conversations, features, and settings; the reliability work in this release does not change the meaning or entry points of existing features.

### Android startup, workspace, and runtime stability

- Android's startup screen now follows the real preparation sequence: preparing application resources, verifying resources, unpacking, creating the workspace, starting the environment and services, preparing tools, connecting services, and loading the interface. A percentage is shown when progress can be measured, replacing a generic wait through long first-time preparation.
- First launch still prepares the complete local workspace. Later entries reuse prepared resources and a healthy running connection instead of starting the same workspace again. Resource verification, unpacking, disk creation, and service preparation avoid unnecessary repeated reads and waits.
- A brief failed health check no longer immediately clears the current page or tears down a connection that can recover. If the backend is genuinely unavailable, the app performs one coordinated reconnect, while simultaneous entries share the same startup or recovery rather than competing with one another.
- Explicitly stopping the workspace cancels preparation without allowing it to reappear later. It can be started normally on the next entry, with more stable connections across foreground/background transitions, recovery, and consecutive requests.
- Improved uploads, form submissions, consecutive requests, and live bidirectional connections between the phone and local workspace. Larger bodies, chunked transfers, and back-to-back operations are less likely to be truncated or attached to the following request.
- The default Android project is now consistently named “Cyrene,” including automatic correction of the internal directory label shown by early experimental builds. This changes only the default project's title: it does not move the workspace, change its identity, or rename user-created projects.

### Android native browser and shared Agent pages

- Android Workbench now has an in-app native browser. Tabs, address bar, Back, Forward, Refresh, Close, Switch, Maximize, and page previews use the existing Workbench entry points without requiring a desktop browser or a browser service on another computer.
- Users can touch pages directly, type with the system keyboard, and use Android's file picker when a web page requests a file. The user and Agent operate the same pages and share their sign-in state and cookies.
- The Agent can open pages in the browser tabs belonging to the current conversation, read page text and interactive elements, click, type, scroll, wait for changes, and capture the current viewport. A page opened by the Agent appears directly in Workbench, and content changed manually by the user can be read and handled by the Agent afterward.
- Browser tabs remember their conversation, address, and selection and can be reloaded as needed after the Activity is recreated. Returning to an app that is still running reuses its existing pages. Tabs remain grouped by conversation, with up to 12 retained tabs.
- Navigation is limited to ordinary HTTP and HTTPS pages. Local addresses, internal application files, and other privileged links are blocked from ordinary web content, which also cannot directly invoke Workbench browser controls.
- The native browser currently covers everyday top-level page interactions. Cross-origin embedded pages, complex web components, Agent-driven file upload and download management, full-page screenshots, and some desktop-only features remain limited. Unsupported operations are reported explicitly instead of being presented as successful, and some sites may require signing in again on Android.

### Web Search and custom sources

- Settings → Web Search → SimpleXNG now has an expandable Search engines area that shows the available-engine count and lets users enable or disable each built-in engine. The default selection can be restored in one action, and changes apply to the next search.
- Added custom SimpleXNG sources for JSON search APIs and HTML results pages parsed with XPath. Users can configure a name, search address, result collection, title, link, optional snippet, and relative-link prefix, then edit, remove, or independently disable each source.
- Custom sources support GET, POST JSON, and POST form requests, including request content type and query placement. Authentication headers such as `Authorization` and `X-API-Key` are supported. Saved secrets are never shown again and can be kept, replaced, or explicitly cleared.
- Adding, editing, or removing a custom source reloads the local search service automatically. If reload does not complete, the interface shows a visible warning instead of presenting the saved source as fully active. Sources for an external SimpleXNG instance remain managed on that server.
- Search results continue to preserve source ordering and evidence links, with a clearer distinction between result previews and full-page reading. When a proxy is configured, searches keep that selected route instead of being unexpectedly replaced by another proxy from the system environment.

### Mobile interface, Settings, and Doctor

- The phone toolbar now uses a fixed-width project icon, a centered current-conversation control, and More. The project name no longer pushes the conversation title off center, while the original project icon and project-selection menu remain available.
- Side cards, bottom navigation, and detail cards now share the desktop floating-card background, radius, and shadow. Right-side details no longer paint a second border or background, and bottom navigation is no longer clipped by an extra moving container.
- Selecting a Settings section from the left mobile card now closes navigation and reveals the chosen page automatically. Drawer gestures and layout synchronization are also smoother while pages change or card content updates frequently.
- Schedule rearranges its date heading, Today, previous/next, Day/Week/Month, and New controls for narrow screens, with tighter and more consistent button sizing and readable long dates. Board gives Search its own row and places Tools and New on the following row so they no longer crowd one another.
- Expanded project tools use a more compact mobile header with consistent Back, title, and action placement. Tools such as Terminal retain their complete extra controls without duplicated backgrounds or clipping as the floating card moves.
- The mobile conversation composer reserves a taller multi-line area even while empty, making longer requests easier to review and edit. Guidance and action rows inside the composer are more compact.
- Doctor's dialog is narrower and adds consistent icons to its heading, Check again, Stop, Connection, Export, description, and details controls. Connection state and failure progress are easier to distinguish, and mobile actions retain comfortable touch height. Analysis, repair, stop, export, and technical-detail capabilities are all preserved.
- Model IDs can now be fully edited before committing with Enter or by leaving the field. Clearing, replacing, or typing an intermediate value no longer triggers autosave mid-edit. Escape discards the uncommitted change, while choosing a discovered model still applies immediately.

### Conversations, background work, and overall reliability

- Live conversation refreshes are now merged in order. When replies, activity, and session summaries change rapidly, an older refresh cannot overwrite a newer view, and refresh work stops after the page or event stream closes.
- If application shutdown exceeds its wait period, an unfinished conversation is saved with an explicit cancelled state and will not appear to still be running after restart. Retrying an interrupted run safely settles the old state and starts a new attempt while preserving history, preventing the old run from later resuming on top of the retry.
- Failed, cancelled, and completed runs remain terminal. Late background messages and queued results cannot reactivate them or prevent a new turn. If part of result persistence fails, already completed parallel results and a generated final answer remain available rather than causing completed actions to run again.
- Conversation lists, context summaries, and detail views reuse unchanged data, making projects with many conversations or long contexts lighter to open, refresh, and update live. Clearing or exporting a conversation still includes its associated context.
- Concurrent saving by Schedule, analytics, projects, and background results is more reliable, reducing database-busy errors, delayed results, and failed page refreshes during long use or when the Android local workspace is under load.
- Plugin startup and validation avoid rereading unchanged files and rules. Disabled choices, custom settings, and failed-source visibility remain intact; the startup optimization does not re-enable, overwrite, or hide them.

### Downloads and prerelease delivery

- The Android APK now joins macOS, Windows x64, Windows ARM64, and Linux in one GitHub prerelease with the same version tag and release notes, instead of requiring users to find a separate Android build location.
- The Android download includes its SHA-256 checksum. The package is published only when its version, source, and checksum match the current tag, and a failed build or upload for any target platform prevents the overall release from being reported as fully successful.

## [0.9.0-beta18] - 2026-09-10

beta18 brings Cyrene's desktop Workbench to Android and improves the responsive experience across phones, narrow windows, and desktop displays. Mobile uses the familiar projects, conversations, schedule, board, knowledge, memory, and settings pages, with swipe gestures for side cards. This release also aligns Doctor with the rest of Settings, improves scheduled-result delivery, and makes model connection checks and system Hook status clearer.

### Cyrene for Android

- Added an experimental ARM64 Android build, named Cyrene and sharing the desktop version number. A single APK starts the app without a separate runtime application or a Cyrene backend running on a computer.
- Android reuses the existing Workbench and local workspace experience. Projects, model configuration, conversations, Agents, and tool entry points follow the desktop application; the separate legacy mobile chat UI, model settings, and updater have been removed.
- Startup now presents a Cyrene welcome and preparation screen, with a retry action on failure. Experimental start/stop backend controls are no longer exposed as the application's main screen.
- Workbench supports the system keyboard, with improved viewport and input positioning when the soft keyboard opens or closes. Opening and saving files and following external links use Android system entry points.
- Packages contain no developer conversations or model credentials; users configure their own model service. First startup takes several minutes, with at least 12 GB of free storage recommended. Data from the old two-app version and different experimental images is not automatically migrated or deleted.
- Android remains experimental. Desktop-browser features and some external tools still have compatibility limitations; availability and performance of every desktop tool have not yet been verified on phones.

### Responsive toolbar, project menus, and Tab Center

- The mobile toolbar now has three main entry points: project selection, the current conversation, and More. Desktop keeps its full tab strip. The conversation button is centered across the entire toolbar instead of shifting with the project-name width; long project and conversation titles are ellipsized.
- Project names open the project list, and the current conversation opens Tab Center. On phones, Tab Center includes both visible and overflow conversations, retaining separate exceptional and regular groups for running, waiting, failed, and completed tasks.
- More groups Search, Help, Notifications, and Personal info with aligned icons, avatars, and labels, removing the unnecessary theme-control space. Selecting an action closes More while keeping the selected Help or Notifications content usable.
- Project editing, memory editing, and deletion use a true floating menu. Opening it no longer expands the project list or clips actions at the list's edges, and its position adapts to available screen space.
- Removed the harsh blue rectangular tap highlight from mobile controls. Toolbar controls, composer buttons, and floating menus share softer press feedback while retaining visible keyboard focus.

### Side cards and swipe gestures

- Phones initially show the central page. Horizontal swipes reveal the side cards, without dedicated Left cards, Right cards, or Swipe to close bars taking up page space.
- Swipes can start in the middle of a page as well as at its edges. Settings can reveal left navigation. A right card opens only when the page actually has right-side content, preventing empty shadows on pages such as the board or an empty knowledge library.
- Opening a side card dims the toolbar, Android status area, and bottom system area together with the central content. Closing it restores them, avoiding a backdrop that covers only the middle of the screen.
- Open cards align with the main conversation card's edges. Opening and closing follow the same path in reverse, preserving position when direction changes quickly. Bottom navigation moves together with the left card instead of jumping or drifting.
- Removed duplicate spacing between left-side tools, memory-source information, and the module dock. The right conversation inspector fits its content instead of leaving an otherwise empty full-height surface.
- Inputs, editors, terminals, code blocks, and horizontally scrollable content retain their own interactions, reducing conflicts with sidebar gestures. Trackpad, mouse-drag, and wheel handling is also improved, avoiding repeated errors when gestures try to prevent default scrolling.
- Open cards continue to support Escape and keyboard focus navigation, restoring the previous focus when closed.

### Schedule, Memory, Knowledge, and Personal info

- On narrow screens, the schedule toolbar separates date navigation from Day/Week/Month and New controls. Today and previous/next-date buttons no longer get squeezed out or hidden.
- Memory keeps its full search, type/source filters, sorting, category statistics, source information, and skill-learning entry points. Doctor no longer occupies a permanent button in the normal Memory toolbar.
- Memory search and filters fit phone widths without horizontal overflow or cramped labels. Detail views retain their right card, and error states still provide access to Doctor.
- Spend, requests, tokens, streaks, and activity-insight cards on Personal info adapt to screen width instead of requiring horizontal scrolling to reach clipped cards. Long labels and values are easier to read.
- Settings pages have improved mobile widths and scrolling, reducing content overflow while retaining swipe access to left-side module navigation.

### Consistent Settings and Doctor experience

- Language, theme, text size, map provider, and export-format segmented controls fit their choices instead of leaving a long empty track. They can wrap when a narrow screen cannot fit all options.
- Standalone actions such as Import into current project, Test connection, and Save stay compact instead of stretching across the entire row.
- Search-provider settings no longer leave large blank areas between a provider's name, description, and actions. Ordering buttons, enable switches, and required credentials remain close to their provider.
- Version information uses a tidy two-column grid on phones. Current version, latest version, release branch, and publication time have thin separators instead of a thick gray band, and long version numbers can wrap.
- Doctor now follows the same title, form, card, and button conventions as other settings pages on both desktop and mobile, including the embedded settings view and the standalone diagnostic dialog.
- Removed Doctor's oversized icon/title treatment, duplicate internal padding, and special button colors. Actions fit their content and wrap, leaving a more compact layout for findings and descriptions.
- Problem description (optional) appears only once, and its text area shares standard input and focus styling. Description disclosure, character counting, connection checks, analysis, stopping, report export, repairs, and technical details remain available.

### Background tasks, model checks, and system Hooks

- Scheduled tasks created from an existing conversation now return their results to that conversation instead of opening another conversation for every completion. A result conversation is still created when the original is unavailable, preventing lost results.
- Scheduled results coordinate with ongoing work before being appended, preserving conversation state. Redelivery of the same result does not add duplicate messages, and notifications still lead to the relevant conversation.
- Model connection and capability checks allow more room for models that reason before answering, reducing false failures caused by checks cutting off a usable model too early.
- System Hooks distinguish loading, not yet initialized, genuinely empty, and failed-to-read states. Read failures show an explanation and Reload action instead of appearing as no Hooks.
- Failed Hook-list requests no longer show a misleading normal count. Inspecting persisted system Hook status does not start an extra Agent session merely to display the list.

## [0.9.0-beta17] - 2026-09-09

beta17 focuses on context management for long tasks and parallel workstreams. Separate goals or substantial subtasks now have isolated conversation histories that can be paused and resumed independently, and work can continue in a fresh segment near the context limit without losing source material or mixing in another task. This release also improves recovery from temporary model failures, mid-generation guidance, failed runs, and subagent shutdown, while fixing practical issues across model settings, notifications, the conversation rail, and split agents.

### Long tasks, context isolation, and capacity protection

- The Agent now manages substantial workstreams with independent progress, evidence, and decisions separately, such as frontend, backend, or security work within one request. Closely related explanations, corrections, tests, and reports remain together instead of splitting every checklist item mechanically.
- After switching workstreams, user messages, replies, and tool results from inactive tasks no longer remain in the current model input. Resuming restores only the matching task and its material, reducing cross-task contamination, accidental reuse of obsolete requirements, and exposure of unrelated results.
- The current user request remains available exactly as written through switches and restores. A paused task restores its user and assistant messages in order; historical calls retain only the tool name and a shortened argument preview, so old results are not treated as pending work or reintroduced as bulky output.
- Reopening the app restores the correct active task. Context records created by older versions are read under the new isolation rules without manual migration, and missing legacy tool attachments no longer block a resume because discarded results are not injected again.
- When a task approaches the model's available context capacity, Cyrene warns the Agent before the next model step to save unfinished progress and evidence paths, then continue the same task in a fresh segment. This is a continuation rather than completion and does not require the user to restate the goal.
- An oversized historical task is not forced wholesale into the current working context. Loading leaves the current state unchanged and provides a complete read-only snapshot for bounded reading. The snapshot keeps the task document and necessary conversation evidence without restoring discarded tool results or full oversized arguments.
- Large cross-task shared material is automatically preserved in a verifiable read-only snapshot while the active input keeps its location and usage guidance. Editing shared material creates a new complete snapshot without deleting older evidence; a missing or damaged snapshot is repaired from the still-authoritative content instead of silently hiding constraints.
- Capacity checks, task switches, and deep reflection affect only their relevant workstream; other tasks and shared agreements remain unchanged. Short conversations and models without a known context limit continue normally without unnecessary switching.

### Model replies, retries, and run recovery

- If a model service has a temporary server failure before returning any content, Cyrene now performs the same bounded connection retries used for transient network failures and keeps the retry status visible in the conversation. Definite configuration, authorization, and request errors are not retried pointlessly.
- Once a model has emitted content, a later connection error does not automatically replay the whole request, avoiding duplicate replies, tool calls, or external actions. Retries remain strictly limited, and a final failure settles normally so a new turn can begin.
- When the user adds guidance while the model is reasoning or replying, partial output from the superseded attempt is immediately marked cancelled and no longer leaves a stale thinking animation. Tools already running are not cancelled by mistake, and the revised answer continues from the new guidance.
- Failed and cancelled runs are now firm terminal states. Late subagent messages, queued results, or background events remain auditable but cannot overwrite the failure, revive the old run, or return the conversation to a processing state; a new user run can still start normally.
- If the main Agent fails, remaining subagents from that run are stopped instead of allowing a late result to turn the failure into an intermediate state. Reopening the conversation also restores the true failure or cancellation node rather than a later invalid background message.
- After a failure, Retry shows that it is waiting while the original run is still settling. Trying again during an active run or while another retry is already being prepared produces a clear explanation instead of starting overlapping requests; normal retry behavior is unchanged once settlement completes.

### Settings, notifications, and conversation UI fixes

- The Model ID selector in model settings now follows the current interface language, so search prompts, loading text, empty results, and selection guidance no longer unexpectedly appear in English in the Chinese interface.
- Fixed the notification center failing to open because of a missing UI dependency. Opening it refreshes current notifications, Escape, outside click, and page exit close it reliably, and any browser window temporarily obscured by the popover is restored correctly.
- Fixed missing dependencies that could crash or disable controls in certain conversation, rail, split-pane, and top-bar entry paths. Unclassified errors again use the shared localized error presentation.
- Dragging a conversation group immediately persists the new order and announces the moved group to assistive technology; the order remains after returning to the project.
- A split Agent opened from selected text now always binds to its own conversation, so its files, messages, and live state cannot accidentally reference the main conversation or another split Agent.
- The Agent selected for a new conversation is now saved correctly with its draft. Existing notification, group movement, split-question, and error-retry entry points remain usable in packaged builds.

## [0.9.0-beta16] - 2026-09-08

Beta16 focuses on dependable long-running work, tool execution, app shutdown, and failure recovery. A disconnected client, a local plugin failure, or a result-saving problem is far less likely to strand a Conversation, and Cyrene no longer blindly repeats an operation whose outcome is uncertain. The Agent now follows the app's current language on every turn. Cyrene Doctor can gather local run evidence, investigate the actual plugin involved, and resume verification after a restart, while its interface presents the problem and next steps in clearer language. Plugin installation, activation, application-service state, and source validation are also more consistent without changing existing features, permissions, or normal workflows.

### Conversations, tool execution, and failure recovery

- When a model returns tool requests with duplicate identifiers, a missing name, malformed arguments, or another invalid shape, Cyrene asks for a corrected request before executing anything. Repeated invalid responses stop after a bounded number of attempts instead of running partial operations or retrying forever.
- If one local plugin cancels its own operation, only that tool call becomes a retryable failure; it no longer cancels the entire Conversation. An explicit user stop or task cancellation still ends the active run as before.
- If Deep Reflection is unavailable, raises an error, returns empty material, or cancels itself, Cyrene keeps the original task context and lets the Agent continue or retry. Only cancellation of the whole user task stops the run, so an auxiliary organization failure no longer discards working material.
- If required context, permission rules, or system guidance cannot be prepared, the current run ends clearly and a later user request can try again. Cyrene no longer remains indefinitely pending or calls the model without essential context.
- If a tool ran but its result could not be saved, its output could not be recorded normally, or the app exited at a critical point, Cyrene retains the honest “executed, outcome unconfirmed” state and prevents automatic re-execution. Users can check the external result before deciding whether to retry, reducing duplicate mail, file, or remote operations.
- A result-saving problem in one parallel tool no longer discards other completed results or causes the whole batch to run again. Failures in resource previews, file presentation, or timing information also cannot replace the confirmed outcome of the underlying tool.
- Once a complete answer has been produced, a failure in final processing, an automatic Hook, or the last save no longer replaces that answer. Recovery continues only work that had not started and does not repeat completed or uncertain post-processing operations.
- Even if Cyrene encounters another error while recording a run failure, the Conversation returns to a usable state and preserves as much diagnostic detail as possible instead of requiring an app restart to clear an endless run.
- When a Conversation continues working after an earlier reply segment, its activity label is shortened from “Continuing to process” to “Processing.” Context-usage details add a “Task context management” category and correctly place ordinary behavior rules that follow tool guidance under “Behavior rules,” rather than mixing different kinds of instructions in one item. All of these labels have matching English and Chinese text.
- On every turn, the Agent reads Cyrene's current Simplified Chinese or English setting and uses it for progress updates, questions, explanations, and final replies. A language change takes effect on the next turn without reopening the Conversation. An explicit request for another language still takes priority for its stated scope, while code, commands, paths, identifiers, and exact quotations remain unchanged where needed.

### Long tasks, app shutdown, and local Agent stability

- When the app closes, it first stops accepting new runs and gives an in-progress reply or result commit a grace period to finish. Unacknowledged commits and recoverable runs remain available, reducing cases where the window closes while background state is unclear.
- A browser page, HTTP request, or other waiting client disconnecting no longer releases the Conversation or closes the Agent connection that still owns the work. The same run can recover, while a conflicting new run is rejected explicitly instead of silently cancelling the original.
- Synchronous plugins without a configured timeout now run away from the Conversation's main loop, so a long operation does not freeze other run handling. If waiting times out or is cancelled, the result is shown as unknown and the same plugin cannot overlap in the same workspace until the original thread actually finishes.
- A Bash timeout becomes retryable only after its complete process tree is confirmed stopped. A synchronous plugin that cannot be confirmed stopped remains unknown, so these two cases no longer share an ambiguous result.
- If an automatic Hook worker exits unexpectedly, both the active request and queued requests receive a clear failure. Later requests can start a fresh worker instead of remaining blocked behind an abandoned wait.
- Slow, disconnected, or failing consumers of live progress, tool activity, or timing events no longer hold up the real task or turn a business success into failure. Missing transient UI progress can be recovered from the saved Conversation state.
- For local ACP Agents, input backpressure, a write timeout, or cancellation retires an untrustworthy connection and clears its waiters rather than continuing to send commands that may duplicate work. Long Agent prompts may still wait indefinitely for a response, but sending the request itself always has a finite deadline.
- If a local Agent produces more events than can be handled safely, Cyrene reports a connection-capacity failure instead of silently dropping an earlier reply delta or permission request. History replay also retains peer requests that still need a Cyrene response, reducing Agents left waiting for a lost confirmation.

### Model connections, Agent behavior, and proactive work

- Consecutive requests through the same model connection now reuse an existing network connection, reducing repeated connection setup. A change to the model address, key, proxy, or timeout uses a fresh connection without interrupting an active old request, and idle connections close automatically.
- When a model has sent a complete terminal signal but the service keeps its data stream open, Cyrene preserves the complete reply and stops waiting promptly instead of leaving a finished answer marked as processing. When the service closes normally, the necessary tail is still consumed so later requests can reuse the connection reliably.
- Tool discovery guidance now belongs to Toolbox itself. The Agent chooses a capability from concise PluginPack purposes, reads its current input requirements, and then invokes it; a malformed discovery request is corrected and retried instead of making the whole capability appear unavailable.
- Safe chunking guidance now belongs to the Write tool: the first segment overwrites, later segments append, chunks end at stable boundaries, and the assembled result is checked before completion is reported. The existing absence of a fixed character limit remains unchanged.
- Task-context guidance is consolidated so the Agent silently continues the same goal, saves current work before genuinely beginning an independent goal, and resumes by matching the requested outcome rather than the most recent record. Cross-task agreements are saved only when supported and truly shared; acknowledgments, brief topic changes, and a report alone do not cause a switch.
- Proactive background work is further limited to one explicit listed task and incremental operations; it cannot modify, overwrite, move, rename, or delete existing files. It stays quiet without a material result and sends only one concise notice for a result or concrete blocker, without greetings, guesses about the user's current state, or internal scheduling language.
- A newly created default persona now describes Cyrene as a “universal assistant,” removing the conflicting “not an assistant” wording while keeping its friendship and companionship goals. An existing custom `SOUL.md` is preserved exactly and is not rewritten during upgrade.
- The plugin authoring guide now explicitly excludes legacy activation entry points and keeps current Toolbox, Write, and verification guidance with the capabilities that own it. The Agent reads those current rules before creating and validating a plugin; existing installed-plugin behavior is unchanged.

### Cyrene Doctor investigation, repair, and interface

- Opening Doctor from a failed message now gathers the matching run's terminal state, saved events, traces, and bounded local-log metadata, adding evidence already available on the device. Reads are restricted to that run and never send full Conversations, tool arguments, results, or log bodies.
- Doctor recognizes failures saved by older versions as error-marked terminal records and brings model connectivity, general run problems, and plugin failures into the same check. Successful tools are grouped so they do not bury the failure evidence, and missing or out-of-range evidence is stated explicitly.
- A new read-only plugin investigation capability can list the real identities and current state of built-in and third-party plugins, search relevant source within strict limits, and read selected files. Doctor chooses a repair target only after obtaining source evidence and respects the user's activation setting for the investigation tool.
- When the original error does not identify a plugin, Doctor can investigate before selecting the responsible source. If the report already contains an applicable recovery action, it prepares that action for review instead of generating an unnecessary source patch.
- Plugin repair now supports existing JSON, TOML, Markdown, text, JavaScript, JSX, HTML, and CSS source or configuration files in addition to Python. It still does not create or delete files, install dependencies, or exceed the existing file-count, content-size, and scope limits.
- Packaged macOS builds can use an existing Python supplied through the environment plugin to run an isolated reproduction. When no suitable interpreter or isolation facility exists, Doctor clearly falls back to static checks; it does not install Python or execute generated code outside isolation.
- When applying a repair, Doctor resolves the actual PluginPack from its source and checks load, setup, and startup results. A change that needs a restart says so, and after reopening the app the user can verify the same repair without applying it twice; lifecycle failures still restore the original files and retain the reason.
- The Doctor page now combines progress, a user-readable conclusion, next steps, and repair status in one “Help with this problem” card. The problem description is collapsed by default, while the original report, errors, and repair controls share an “Error details” section. Primary views no longer expose raw internal errors, and connection, failure, and retry guidance has clearer English and Chinese wording.

### Plugin management, installation, and consistent runtime state

- Plugin switches in Settings and Agent tools now use the same incremental update flow: only the user's chosen items change, and runtime state plus UI notifications update after the settings are successfully saved. A save failure no longer leaves the UI or in-memory state ahead of the real setting.
- A PluginPack's main switch remains separate from the switches for its individual tools. Even when every tool in a pack is disabled, an enabled pack can still provide its application services; status views separately report pack activation, enabled-tool count, and whether its application portion is running.
- Changes to Python plugin source or the shared English and Chinese catalog now trigger the correct reload decision, reducing stale descriptions or tool names after an edit. Management operations that make no actual change no longer produce unnecessary refreshes.
- Plugin installation, authoring, Settings, and Agent tools now share the same source identification, static validation, installation, and deletion rules, reducing inconsistent load state, restart guidance, and error reporting between entry points.
- Plugin setup entry points must complete synchronously during loading. A plugin that declares asynchronous setup, or appears synchronous but returns unfinished work, is rejected clearly during validation or loading instead of appearing active with incomplete services. Ordinary tool handlers, Hooks, and application-start tasks may still be asynchronous.
- Before installing from the authoring area, Cyrene checks whether a draft changed after the user reviewed it and requires validation again when necessary. A partially failed load also cannot publish incomplete application services or claim that they are running.
- Plugin source deletion remains restricted to real top-level entries in the managed plugin directory, with consistent protection against symbolic links and escaping paths from Settings, Agent, or Doctor entry points.
- The new “Investigate plugin problems” tool has complete English and Chinese names and descriptions in activity history and tool lists. Doctor and plugin guidance also use more approachable labels such as “Extensions,” “App settings,” and “Check connection.”

## [0.9.0-beta15] - 2026-09-08

beta15 expands Cyrene Doctor from identifying and explaining problems into a reviewable, verifiable, and reversible plugin repair workflow, while failed messages can now carry precise run context directly into diagnosis. The Plugin Center adds local file installation, and the Agent's plugin authoring flow now provides clearer installation state, recovery from failed sources, and real host verification. Long replies, larger file writes, and long-running commands are no longer constrained by hidden limits, malformed model output receives more robust staged recovery, and both long-Conversation disclosure performance and Plugin Center presentation have been refined.

### Cyrene Doctor diagnosis, generated repair, and rollback

- Doctor can investigate a selected local plugin and generate candidate repairs. Users can describe symptoms and reproduction steps; generation reads the selected plugin and relevant host rules, builds a reproduction, edits a copy, and validates it without changing installed source during planning.
- Before applying a repair, the interface shows the complete file diff, reproduction, validation result, and the exact scope covered. “Applied,” “verified,” “static checks only,” “needs review,” “rolled back,” and “partially completed” are reported separately so a successful write is not presented as proof that the original problem is solved.
- In a macOS source environment, generated reproductions run in an isolated environment with bounded file access, networking, duration, and output, and the same frozen reproduction is used before and after the change. Other platforms or packaged environments clearly fall back to static validation instead of presenting an unexecuted check as passed.
- After the user confirms an exact repair, Doctor rechecks the reviewed plan, current plugin files, and application state, then preserves the originals before applying it. A plan becomes stale if the plugin changes after generation, preventing newer edits from being overwritten.
- If applying, reloading, or validating fails, Doctor attempts to restore the original files. When automatic recovery is no longer safe, it retains a clear partial-completion state and rollback option. Plans, originals, and execution records are stored separately, remain available after reopening Doctor, and can support rollback after an interrupted application stage when files still match.
- Repair generation can be stopped and has explicit limits on candidates, duration, model calls, files read, and edit scope. The current flow only edits existing Python files inside the selected plugin; it does not create or delete files, install dependencies, change business databases, or replay the original Conversation.
- Opening “Cyrene Doctor” from a failed message now carries the corresponding run and failure context and reads a bounded projection of that run to locate the final failing stage. Older failures stored as a completed run with an error outcome are recognized as well.
- Successfully completed tools are never replayed during direct failure diagnosis. When one responsible plugin can be identified and the candidate demonstrably changes a failing check into a passing one, the workflow can proceed to apply it; static-only candidates stop for review instead of editing automatically.
- Model failures are routed to a connection probe, pending questions or permission confirmations are returned to the user rather than answered automatically, and ambiguous ownership preserves the diagnosis without modifying unrelated plugins. Reopening the same failure reconnects to its existing workflow; only “Check again” starts a new one.

### Plugin installation, authoring, and runtime state

- The desktop plugin management page adds “Install from file,” allowing selection of a local plugin folder or ZIP archive. Installation validates archive paths and boundaries, refuses to overwrite an existing plugin, refreshes runtime state afterward, and clearly reports when an application restart is required.
- The plugin management page refreshes current state when opened, with complete English and Chinese loading, success, and restart messaging. Existing Plugin Center, creation, enable/disable, deletion, and detail controls remain available.
- When creating a plugin, the Agent now reads the authoring guide for the current host rather than inferring a contract from old workspace examples. Legacy `plugin.json`, activation entry points, and tool indexes are explicitly identified as obsolete with migration guidance to the current plugin format.
- The authoring workflow now distinguishes workspace drafts from installed source: drafts use regular file tools, while source management is reserved for installed plugins. After static validation and installation, the Agent verifies actual tool invocation, Context behavior, application services, UI connectivity, or model behavior as appropriate instead of treating a simulated call as host acceptance.
- Invalid, unavailable, or missing tool names now return a correctable discovery message and allow the Agent to list and select a current tool again. One naming mistake no longer disables the entire tool discovery path for that run.
- Installation results separately report loaded, enabled, application-running, restart-required, setup-error, and startup-error state. An existing disabled choice is preserved across reinstall instead of being unexpectedly enabled by a successful install.
- When installation fails, problems belonging to the target are separated from failures in other plugins. Failed installed source remains discoverable for repair and can be removed through a constrained failed-source action before reinstalling; that action only accepts an actual top-level failed plugin and cannot delete unrelated files.
- Installed-source management now resolves editable core tools correctly and reports the real restart state after an ordinary application plugin changes. Plugin listings continue to expose application runtime, restart, and startup failure information, reducing cases where “enabled” is mistaken for operational.
- The authoring guide now covers tool inputs, persistent data, use of configured models, concurrency and timeouts, permission review, source-change confirmation, and verification for each contribution type, making the full create-install-invoke-recover workflow more reliable.

### Long tasks, model responses, and command reliability

- File writing no longer has a fixed 8,000-character tool limit. Complete content that fits in one model response can be written directly, while genuinely large files can still be assembled safely by overwriting the first chunk and appending later chunks.
- Anthropic-protocol connections no longer apply an implicit 4,096-token response cap to compatible services. Known Claude models use an output range appropriate to the model, while explicitly configured limits continue to take precedence, reducing premature truncation of long replies and large tool arguments.
- Recovery attempts for incomplete tool arguments, empty responses, or truncated model output increase from one to as many as three. Recovery requests a complete regenerated call, progressively reduces a repeatedly truncated chunk, and preserves earlier successful tool results and file segments to reduce duplicate writes and abandoned work.
- Command execution honors explicitly requested longer timeouts instead of being cut off by a second fixed deadline. A timeout or task cancellation now stops the complete child-process tree, preventing descendants from continuing in the background or keeping output pipes open.
- Permission review can use the user's short reply to the preceding proposal to understand responses such as “yes,” “continue,” or an option letter, while still separating the assistant's claims from actual user authorization. This reduces both incorrect denial of approved work and incorrect approval based only on assistant text.
- Failed runs and permission reviews have more consistent timeline state: denied permission reviews appear as failed, legacy completed-with-error runs are treated as errors, and failure diagnosis can be associated with the user message that actually started the run.

### Conversation performance, Plugin Center, and interface details

- Expanding or collapsing reasoning, tool calls, and activity groups in a long Conversation now avoids repeatedly laying out the full message history. Main and split Conversations both benefit while preserving message widths, spacing, empty states, and loading behavior.
- The Plugin Center uses a more readable content width with denser tabs, headings, back controls, cards, icons, typography, and action areas. Wide windows show more useful content, while narrow windows and touch devices retain accessible control sizes and responsive wrapping.
- Python, Node.js, and uv now use corrected brand artwork and colors, avoiding missing or distorted shapes caused by uniform icon filling. Long plugin identifiers wrap cleanly and empty action areas no longer consume space.
- Local model service labels, core tool labels, plugin installation, and Doctor repair flows have complete and consistent English and Chinese text across model settings, the Plugin Center, and failure handling.

## [0.9.0-beta14] - 2026-09-07

beta14 improves application updates, Windows web search, panel resizing, and browsing activity details in long Conversations. Updates can now use a separately selected proxy and provide clearer failure information. Windows updates wait for the application to exit and handle temporary file locks, while built-in search fixes startup and unexpected-exit problems. This release also fixes Agent question option compatibility, application status refreshes, image capability checks, and damaged model responses, while preserving the existing chat, split-view, tool, model settings, and desktop workflows.

### Application updates and proxy settings

- The proxy settings section now includes a separate “Cyrene updates” switch for version checks and update downloads, helping users on networks that cannot reach the update service directly. Search, the browser, and extension integrations retain their independent proxy choices.
- Update proxy changes apply to the next request without interrupting a download already in progress. Existing update checks, download progress, resumable downloads, package verification, and “Restart to update” remain available.
- The About page now shows the actual reason when an update check fails. Timeouts, connection failures, server errors, and update package permission or file errors provide more specific guidance for checking the network, proxy, disk space, or directory permissions.
- After a failed Windows installation, the next launch shows a notification explaining that the previous update did not finish, including its failed stage, reason, and log location. The same failure is not repeatedly reported, and reporting it does not require contacting the update server again.

### Windows updates, startup, and web search

- “Restart to update” now waits for the application to actually exit before installing on Windows, avoiding file replacement while an exit confirmation is still pending. If the application does not exit in time, installation stops instead of continuing over a running application.
- Updates close Cyrene’s terminal service after the main window exits, reducing cases where the installer still reports that the application is running. Updating ends commands running in those terminals; ordinary application exits retain the existing terminal persistence behavior.
- Portable Windows updates wait and retry when exit cleanup or temporary file locks prevent replacement. If replacement ultimately fails, the downloaded package is retained for another attempt.
- Background process window handling during Windows startup and updates has been adjusted to reduce unnecessary command window flashes. Normal terminals and installation authorization prompts remain available.
- Built-in Windows web search fixes compatibility problems, including a process check that could unexpectedly terminate the main application after search started. ARM64 search also fixes cases where the component could load but fail to start an actual search, or close itself after incorrectly deciding that the main application had exited. Stopping search also closes its launcher and calculation processes, avoiding leftover search processes after a restart. Search startup errors in desktop packages retain logs for troubleshooting.
- Windows search retains calculator answers, including arithmetic, comparisons, and mathematical constants. Excessively long calculations are still stopped; restoring web search does not disable calculator functionality.

### Conversations, split views, and interface details

- Expanding or collapsing reasoning, tool calls, and activity groups in long Conversations refreshes only related cards and groups, reducing stalls caused by refreshing unrelated history. The same content retains synchronized expansion state across split views.
- Conversation navigation defers repeated measurements during activity expansion and collapse animations, then updates when the animation finishes or is cancelled, making activity details smoother to browse in long chats.
- Fixed Agent questions rejecting options supplied with labels, descriptions, or identifiers. These options can be mixed with plain text choices while the interface continues to show readable option labels.
- Resizing the right panel, split-view columns, or vertically stacked panes in a long Conversation reduces repeated layout work for distant history. Both the main chat and split chats protect the current reading position and retain following of the latest response when already at the bottom.
- When closing a pane promotes a split Conversation into the main chat, previously measured history sizes are carried across the transition, reducing concentrated layout work and jumps in long chats.
- Chat content returns to normal display when a separator is held, a drag is cancelled, or focus leaves the window during resizing. Scrolling, text selection, keyboard interaction, and editing remain available.
- The bottom shortcut area in the collapsed sidebar has adjusted spacing and alignment for more consistent side and bottom margins.
- Fixed missing application status responses affecting the chat page and command-line status queries. Model information and conversation message counts can be read and refreshed normally. Connection checks also distinguish Cyrene from other local services and recognize expired application credentials.
- Live conversation-list and application-status refreshes make fewer duplicate requests. Older responses cannot overwrite newer state, and a failed status read does not discard a successfully loaded conversation list.

### Model connections and response reliability

- Fixed an invalid test image that could cause image capability checks to fail for models that actually support images. Checks continue to use independent test content rather than images or text from real Conversations.
- Damaged text encoding in a streamed model response is now recognized as a response-format failure and handled by the existing error and recovery flow, instead of silently saving damaged text as a normal reply. Valid Chinese text, characters split across chunks, and different line endings remain supported.
- Fixed rejected chat timing submissions so performance diagnostics can record the relevant stages and help distinguish local processing from time spent waiting for a model.

## [0.9.0-beta13] - 2026-09-07

Beta13 introduces Cyrene Doctor, a unified place to inspect, explain, and safely recover from configuration, Plugin, Conversation, and project-memory problems. Basic checks remain available even when the Agent or model is unavailable, and a separate recovery page now opens when the desktop backend cannot start instead of showing an error and immediately quitting. Error messages can carry their supporting evidence directly into diagnostics, and failed project-memory work can be retried against its original material. Long Conversations also open, expand activity details, and animate sidebar changes with less work while preserving the existing reading position and interaction state.

### Cyrene Doctor and diagnostic entry points

- Settings now includes a Cyrene Doctor page that can check application configuration, Plugins, Conversation failures, and project-memory state. Results clearly distinguish healthy checks, detected problems, unavailable checks, normal skips, and informational notes instead of treating an incomplete check as proof that everything is healthy.
- Help & Support also includes a prominent diagnostics entry point. Settings, Help, and the modal now use complete Chinese and English copy, a distinct rose-colored identity, and a layout that adapts to narrow windows, making it easier to start troubleshooting from the current workspace.
- Failed Conversation runs, errors on project-memory or learning pages, and ordinary error notifications now offer a Cyrene Doctor action with the relevant project, Conversation, or incident context already attached. Existing retry, copy-details, and other actions remain available.
- Basic checks do not depend on a model. Confirmed results and next-step guidance remain available when the Agent cannot run, no model is configured, or the network is unavailable. Doctor does not need to read full Conversation text, memory content, credentials, or sensitive error text to perform these checks.
- Each result can reveal its supporting evidence. Reports receive a separate identifier and can be exported as JSON so the state of a diagnosis can be retained. If the report cannot be written to disk, the current basic findings still appear with a clear warning to address the storage problem.
- Completed checks first show issue, passed, and total counts. Findings that need attention remain immediately visible, while healthy and informational results are grouped under a collapsed section; report identifiers are also moved into separate details so the main conclusion is easier to scan.
- Results for the same project or Conversation are retained briefly within the current app session. Reopening Doctor shows the existing findings immediately while refreshing them, and preparing to open it from Help begins loading early without creating duplicate checks. Different Conversations and languages remain isolated, and diagnostic evidence is not placed in persistent browser storage.
- Configuration, Plugin loading, Conversation execution, model failures, memory-processing stages, and project-learning jobs can now be related in one report instead of every problem collapsing into a generic “Agent run failed” or “memory save failed” message.

### Agent analysis, repairs, and offline recovery

- Users can optionally ask the Agent to analyze a basic report. This analysis is limited to the evidence in that report; it does not inherit the user's SOUL, memories, Skills, MCP access, or ordinary file and terminal tools, and it cannot independently perform work actions or widen the repair scope.
- Before requesting Agent analysis, users can optionally describe the symptoms, reproduction steps, and recent changes. The description is supplied to the model alongside redacted findings and remains clearly separate from verified evidence; the field warns against entering credentials and has a length limit so a clean basic check does not conceal the problem the user actually experienced.
- Agent analysis can be stopped. Interrupted, malformed, or timed-out model responses receive a limited number of automatic recovery attempts with progress shown in the interface. Existing evidence is retained and the work operations behind the original failure are never replayed; if the model remains unavailable, the basic report and manual guidance stay intact.
- “Test model” sends one minimal request without real Conversation content and warns that a small amount of model usage may be incurred, helping separate a model-connection problem from other application failures.
- Repairable findings show a concrete preview before the user decides whether to apply anything. Supported actions include restoring one built-in Plugin to its shipped files, removing one tool name, description, visibility, or deletion override, and precisely retrying one failed or conflicting project-memory learning job.
- Plugin and configuration repairs retain the previous state for rollback and automatically run a verification check afterward. If the target changes after the preview was created, the stale plan is rejected instead of overwriting newer user edits. Repairs wait until related runs are idle and do not interrupt an active Conversation or memory-learning task.
- A project-memory retry uses the exact original evidence and source Conversation saved with the failed job. Only that job is retried; newer chat content does not replace its evidence, and other jobs or already successful learning work are not replayed in bulk.
- When the Python backend fails to start, exits unexpectedly, or times out during desktop startup, Cyrene now opens an independent local recovery page instead of immediately quitting. Users can run offline checks or retry startup, and the page still provides installation, runtime-file, and local-log guidance when Python itself is unavailable.
- A new `cyrene doctor --offline` command performs read-only checks without starting the main service or editable Plugins. It can target a project or Conversation, switch between Chinese and English, and return structured output.

### Error diagnosis and project-memory reliability

- Model failures in Conversations and project memory preserve their real authentication, quota, rate-limit, network, timeout, context-size, and incomplete-response categories as they pass through the application instead of degrading into an unclassified generic error.
- Failures in Conversation runs, background Plugins, and shared application requests receive content-free incident identifiers with the stage and related object. Error cards and Doctor can use the same identifier to locate evidence, while user cancellations, external requests, and Doctor's own requests do not create repeated diagnostic prompts.
- Frontend network errors, failed application requests, and unhandled interface errors offer a persistent Doctor action, with repeated instances of the same problem combined for a short period. Records do not collect URLs, request or response bodies, exception text, credentials, or Conversation content.
- Project-memory processing now records whether a turn was triggered, obtained its material, skipped normally, completed, or failed. Normal reasons such as memory writing being disabled, ineligible content, an unmet threshold, or missing committed material are separated from actual save failures.
- Failed project-memory learning retains a more accurate model cause, and interrupted work or removed source material receives wording that better reflects what happened. A Conversation legitimately using an older frozen memory snapshot is reported as information rather than prompting the user to clear or forcibly replace memory.
- Doctor checks and repairs do not weaken existing data validation, model permissions, or tool permissions. They do not guess how to rebuild a damaged database, missing encryption key, or unavailable historical learning material; when recovery cannot be performed safely, Doctor provides guidance only.

### Long-Conversation rendering and sidebar motion

- Collapsed historical reasoning and tool activity no longer builds all of its details when a Conversation first appears. Details are created on the first expansion and then retain normal opening and closing animation, making old Conversations with extensive tool output faster and lighter to open.
- Before the sidebar opens or closes, Cyrene protects offscreen content using the stable layout from before the change, avoiding an extra full-history layout at the beginning of the animation. Restoring the right-side panel from its menu uses the same preparation.
- A single reply spanning many screens can temporarily simplify only distant paragraphs, code blocks, and tables instead of freezing the entire visible message. Streaming content, selected text, editors, retry controls, and picture-in-picture avoidance remain live and usable.
- After the sidebar animation, very large Conversations restore offscreen content in bounded batches instead of placing hundreds or thousands of messages into one frame. The current reading paragraph or live-tail position is preserved throughout restoration to prevent sudden jumps.
- Conversation navigation and location data pauses repeated measurement until the sidebar layout is fully restored, then refreshes once. Existing message order, disclosure state, browser picture-in-picture position, and user layout choices remain unchanged.

## [0.9.0-beta12] - 2026-09-06

Beta12 improves image and screenshot handling, automatic vision-model recovery, and sidebar responsiveness in long Conversations. Image requests are no longer mistaken for exceeding a model's capacity because of their transfer size, and Cyrene can safely try a compatible model already selected for the current Conversation when the dedicated vision model is unavailable. Opening or closing the sidebar in a long chat now avoids repeatedly laying out unrelated history while preserving the reading position and browser picture-in-picture layout. Internal task-context saving and switching is also quieter and more accurate.

### Images, screenshots, and vision models

- When an image or screenshot is sent, Cyrene now judges the required capacity from the image's actual dimensions and the model's capabilities instead of treating its encoded transfer size as context usage. This reduces cases where an image that the model could handle was rejected before processing began.
- If the configured vision model is unavailable, lacks capacity, returns no usable content, or fails while processing, Cyrene can automatically try a compatible image-capable model from the current Conversation instead of ending the entire task after one vision-model failure.
- Automatic recovery prioritizes the primary model selected for the current Conversation and only considers candidates from the same model service that genuinely support images. Text-only models never receive the image, and existing model choices, service settings, and permissions are not changed.
- Before trying a vision model, Cyrene accounts for the image, accompanying text, and room for the reply together. Candidates without enough capacity are skipped without preventing a larger compatible model from continuing, reducing futile retries with long prompts, multiple images, or high-resolution screenshots.
- If no compatible model can safely handle the request, the Conversation still shows a clear failure reason instead of silently switching to a model outside the current settings or presenting an answer that appears successful without actually understanding the image.

### Long Conversations, the sidebar, and browser picture-in-picture

- In very long Conversations, history far outside the visible area no longer participates in every frame of layout work while the sidebar opens or closes. Sidebar motion, message-width changes, and composer movement are noticeably smoother.
- Temporarily simplified history is restored as soon as the sidebar transition finishes, is canceled, times out, or the user starts scrolling or interacting with messages. Restoring it preserves the measured message heights and the previous reading position instead of jumping elsewhere.
- Users following the newest reply remain at the live tail, while users reading earlier messages keep their current anchor. Selected text, active editors, retry controls, and messages that must avoid picture-in-picture remain fully usable throughout the sidebar transition.
- When browser picture-in-picture is active, opening or closing the sidebar preserves the height and vertical position chosen by the user instead of resizing the window or making it drift as the Conversation is laid out again.
- A hidden browser side card no longer continues pushing picture-in-picture away from its original position. After the full message layout is restored, Cyrene recalculates only the avoidance that is still needed so the picture-in-picture window neither covers messages nor leaves unnecessary empty space.

### Task contexts and progress communication

- Saving, loading, or pausing task contexts now stays quiet instead of proactively exposing internal identifiers, states, and housekeeping steps. Cyrene still provides those details when asked, and normal work progress updates remain visible.
- Finishing work, reporting a result, waiting for the next step, or merely saving progress no longer causes the active task context to be unloaded for internal housekeeping, reducing pointless pauses and resumptions within the same task.
- When resuming work, Cyrene matches the specific goal the user wants to complete instead of defaulting to the most recently saved material. Unrelated tasks and empty placeholder contexts are not loaded by mistake.
- If an implementation task still needs to continue after research or an explanation, the Agent returns to that task for the remaining work. When the user explicitly asks to split work into separate tracks, each track keeps its own progress and material, while only genuinely shared agreements are carried across them.

## [0.9.0-beta11] - 2026-09-06

Beta11 makes long Conversations, proactive background work, and recovery from model problems more stable and easier to understand. Streaming replies no longer make unrelated parts of the interface refresh repeatedly, and reasoning, tool activity, and final replies no longer reappear as duplicates after saving, recovery, or reconnection. Proactive work is limited to tasks the user explicitly recorded instead of guessing work from memories or old chats. When model output is truncated, incompletely received, or explicitly rejected by a provider, Cyrene now presents a more accurate cause and next step.

### Live Conversation content and interface responsiveness

- While a long reply streams token by token, only the messages that actually change are updated. The composer, browser, sidebar, and neighboring panels no longer refresh for every small text delta, reducing flicker, stalls, and layout movement during fast output, sustained reasoning, and split-view use.
- When the Conversation sidebar opens or closes, the message area, composer, and related panels now use the same movement duration and rhythm instead of visibly finishing at different times.
- Dragging a horizontal or vertical split divider now previews the size directly under the pointer and saves the final layout once when released. Continuous dragging no longer repeatedly refreshes the full Conversation or rewrites settings, making split adjustments smoother in long chats.
- Without a browser picture-in-picture window, sidebar resizing no longer repeatedly examines the entire transcript or rewrites message layout. With picture-in-picture active, only messages that need to make room are moved, and closing it correctly restores the reading position and live-tail behavior.
- Running reasoning and tool activity keeps the same identity from live display through saving, refresh, and recovery. The interface no longer shows two matching activity cards merely because both a live and saved representation exist.
- After answering a pending confirmation, reloading midway through a turn, or recovering a Conversation from its run record, Cyrene uses one complete timeline. Completed tools, final replies, and content on either side of the confirmation are not appended a second time.
- Historical duplicate activity or replies are combined for display, preferring the version with fuller information and more accurate ownership. Genuinely separate repeated tool calls, independent repeated replies, and different user turns remain distinct.
- Live activity, saved history, reconnected pages, and public Conversation data now use consistent ordering and deduplication, and the message count agrees with what the user can actually see.

### Model responses, error guidance, and automatic recovery

- Reaching a model output limit, receiving only part of a model response, and receiving an invalid response are now treated as different problems. The Conversation shows matching English and Chinese titles, causes, and guidance instead of grouping them all under a vague invalid-response message.
- When a model provider explicitly reports failure, Cyrene can distinguish service overload, rate limiting, exhausted quota, an invalid key, an oversized request, a rejected request format, or an unavailable model whenever the provider supplies that cause.
- If a model has conclusively finished its answer but the connection closes imperfectly at the end, Cyrene preserves the completed text, tool operations, and usage information instead of misreporting a successful answer as a network interruption.
- If the connection ends before model completion, or the provider explicitly says the response is incomplete, Cyrene still reports failure and offers a retry rather than accepting partial text or an unfinished operation as successful.
- A complete and valid tool operation returned exactly at the model's output limit can proceed normally. Cyrene stops only when the arguments are genuinely incomplete, then performs a bounded correction or retry instead of discarding valid work or executing truncated content.
- When excessive output requires another attempt, the Agent receives clear guidance to split the work into smaller steps. The same problem cannot retry forever, and existing tool permissions, confirmations, and behavior remain unchanged.
- Writing a long block of text is no longer rejected before it begins solely because it exceeds the recommended single-call size. Complete content can be preserved exactly, while the Agent still prefers safer chunks for especially large files.
- Connection-cleanup problems cannot replace a confirmed success, the real model error, or a user cancellation with a misleading final status.

### Proactive work, reminders, and task sources

- Proactive background work now handles only active tasks or problems explicitly recorded by the user or Agent in the current project. Memories, old Conversations, knowledge, project files, and inferred interests may support verification but cannot create unsolicited work on their own.
- Tasks created in the interface or deliberately tracked through a tool are marked as authoritative work. Automatically extracted candidate information cannot trigger proactive execution or notifications without explicit confirmation.
- When several authoritative items exist, approaching due dates and higher priorities are considered first, always within the current project so work from one project is not carried into another.
- Before beginning proactive work, Cyrene checks the selected item against recent public chat and current project state. If it is already completed, superseded, canceled, or no longer applicable, its state is updated silently instead of continuing the work or sending an outdated reminder.
- After proactive work completes, its item is marked done. If user input is genuinely required, the item is paused and one specific blocker is delivered instead of repeated generic greetings or prompts.
- An unchanged revision of a task is evaluated only once. A lack of user reply does not make old work reappear on every background check; a change to its content, status, due date, or priority makes the updated state eligible for a fresh decision.
- Scheduler requests and their own outputs are not written into short-term memory, project memory, or Conversation archives, preventing one background check from becoming evidence for the next and producing repetitive or self-reinforcing reminders.

### Task contexts and shared agreements

- Task contexts now follow the outcome the user is trying to achieve rather than individual messages, keywords, tools, or files. Explanations, corrections, tests, progress questions, and later steps toward the same outcome remain in the active task without unnecessary saving and switching.
- Merely changing topics or saying “also” or “back to” does not force a switch. Cyrene saves and changes context only when the user starts a separately completable goal or genuinely returns to an earlier goal listed in saved task material.
- The first task uses its prepared context directly, and returning to earlier work still restores the exact context and rechecks evidence that may have changed. Users do not need to understand or manage context IDs, and no extra operation is shown merely to confirm that no switch is needed.
- Shared Conversation agreements more strictly retain their source, applicable tasks, and whether they constrain the Agent or the user. A requirement about Agent replies is not rewritten as a restriction on the user, and Cyrene does not invent unstated dates, versions, obligations, examples, or broader scope.
- New cross-task agreements are appended to shared material, while outdated or incorrect agreements are fully corrected without discarding other valid information. Accurate existing content is not written again, and local conclusions or uncertain inferences remain with their own tasks.
- English and Chinese descriptions for context tools have been updated together to explain more clearly when to continue, pause, or resume a task and how shared agreements should be maintained.

## [0.9.0-beta10] - 2026-09-06

Beta10 makes Cyrene more dependable during long conversations and hands-on work. The Agent can ask you directly when it needs more information, is less likely to mix up earlier and current work when a task continues or changes, and is less likely to lose long content or complete inputs when using tools with different models. After a refresh, reconnection, or Conversation recovery, reasoning, tool activity, and replies continue in the right place. Existing features, permission settings, and your tool choices remain unchanged.

### Agent questions and tool settings

- “Ask user” is now an independent built-in tool instead of belonging to the Control tools pack. The main Agent can still request missing details, distinguish between reasonable approaches, or confirm a risky action when planning, reflection, and progress controls are disabled.
- The question tool can be enabled or disabled on its own without changing plan mode, reflection, plan progress, or other Control tools. Existing saved tool selections continue to apply.
- Questions support either a direct written answer or up to six short options, and a custom answer remains available when options are shown. Option labels are presented normally instead of exposing their internal structure in the interface.
- Only the main Agent in the active Conversation turn can open a question that waits for the user. Side Agents and inactive turns cannot unexpectedly display one, while the existing wait-and-resume flow remains unchanged.

### Model tool operations and failure recovery

- Tool requests made through OpenAI and compatible models now better match the strict formats those models support, reducing cases where the correct tool is selected but cannot run because of optional fields or formatting differences. Required inputs, optional inputs, permissions, and the tool's actual behavior do not change.
- When a model returns an empty placeholder for an optional input it did not fill in, Cyrene treats that input as omitted. Explicitly supplied empty values, required inputs, and all other content still follow the existing checks, so compatibility does not loosen feature constraints.
- During streamed tool generation, Cyrene now uses the complete operation confirmed by the model at the end. Long arguments, successive updates, and content completed during the closing stage are less likely to be left as partial commands, file content, or other incomplete tool inputs.
- If a tool request is incomplete or too long, automatic correction asks for the complete operation again and guides large file content into safe consecutive steps. A rejected partial operation is not treated as executed and is not retried unchanged.
- When several model connections have been attempted and all fail, the final message retains the diagnostics belonging to the error actually shown. This reduces mismatches between the reported cause and the underlying connection, streamed response, or tool-content problem.

### Task contexts and cross-task agreements

- Before each new request, the Agent proactively decides whether it is the first task, a continuation of the current task, a return to earlier work, or a separate new task. This also applies to text-only requests, without asking the user to mention contexts or manage context IDs.
- The first task uses the prepared initial context directly instead of performing an unnecessary switch. Corrections, progress questions, and later steps toward the same outcome stay with the current task and do not repeat context operations when nothing changed.
- Starting independent work first saves and pauses the current task before using separate material. Returning to earlier work restores the exact saved task instead of assuming that public chat history or rereading a file is enough, reducing accidental mixing of execution details between tasks.
- Explicit agreements that apply to all later tasks are saved to the Conversation's shared material before the current request finishes, together with their source and scope. Task-only results and uncertain inferences are not promoted into common requirements.
- When temporary files are needed during work, the Agent keeps them separate from user deliverables and removes them before finishing. Existing user files, finished deliverables, and content required by the project are preserved.

### Live Conversation activity and recovery

- When a Conversation is opened or recovered, reasoning, tool operations, and reply activity produced from the start of execution is received completely instead of losing the earliest progress because the interface began listening slightly later.
- If recovery proceeds into a later execution stage within the same turn, new activity continues to belong to the currently visible run instead of disappearing when the internal stage changes. The user sees one continuous, recoverable work sequence.
- A Conversation replays only history belonging to the current task and run. Events from an earlier run or a different execution tree do not enter the new turn, reducing stale, duplicate, or misassigned activity after refresh, reconnection, recovery, or a quickly submitted next request.
- Activity saved to history and delivered live to the interface now uses the same current-run scope. The main Conversation, a reconnected page, and later recovery therefore show more consistent content while retaining each activity's original execution source for correct status updates.

## [0.9.0-beta9] - 2026-09-06

Beta9 brings together all changes since beta8 to task contexts, shared agreements, conversation interactions, local web previews, PowerPoint operations, files and memory, and performance during long conversations and background work. A conversation can now keep several sets of task material and let the Agent switch between them: public messages and common requirements remain available while execution details follow the active task. Saved evidence can be read again when returning to earlier work.

### Multiple task contexts and shared agreements

- One conversation can retain several independent task contexts. When work changes to a different kind of task, the Agent can pause the current task and switch its working material, keeping unrelated tool calls and large results out of the current task's input. User messages and Agent prose remain in the same readable conversation.
- Context management is part of the built-in core tool pack. The Agent can load, unload, append to, and replace task material. Unloading saves automatically and means paused, not completed or canceled; continuing ordinary work after unloading creates a new context automatically.
- Every unload requires a summary covering current progress, unfinished work, and useful references, including progress not yet written into the task document. Summaries retain at most 200 characters, preserving the beginning and end when shortened so the Agent can identify work to resume.
- Existing context IDs, active status, and unload summaries stay available to the Agent. It can select a task directly or append to and replace any saved task's body without switching first. Edits update the current material without creating extra versions, generated titles, or a naming workflow.
- Each conversation automatically receives an initially empty, always-loaded shared document for overall goals, acceptance criteria, common constraints, interface agreements, and confirmed decisions spanning tasks. The Agent can maintain it with sources and scope, distinguishing agreements for all tasks from decisions applying only to selected tasks.
- Shared material remains loaded through task switches and is not changed by ordinary task reflection or compaction. Task material is separate from the system prompt, long-term memory, pinned resources, current input, and project environment information, so switching tasks does not treat these as removable execution history.
- Within an active task, tool calls and complete results continue accumulating in their original order. Without switching or explicitly rewriting context, subsequent requests retain the established ordering and append behavior, preserving input-prefix reuse rather than disrupting it merely because multiple contexts are available.
- Returning to an earlier task provides path references to previously loaded material, with saved snapshots available to read again. An original file path means the file as it exists now; a snapshot means the content read at the time. Switching does not restore the working directory, disk files, or external systems, so the Agent must recheck important evidence that may have changed.
- Contexts and their referenced material remain with the conversation. Unloading or clearing temporary caches does not delete them; deleting the conversation removes them together. At unload boundaries, lengthy early public messages can also be retained as readable historical material to reduce input growth across repeated task switches.

### Context recovery, DeepReflect, and compaction

- DeepReflect and conversation compaction now organize only the active task, leaving other tasks and shared material intact. Appends, replacements, reflection, and compaction do not overwrite one another's newly saved work. Organizing task input also preserves the original messages and activity visible in the interface.
- DeepReflect receives a clearer request to organize existing progress around the current reflection objective, reducing cases where it continues the source conversation as ordinary chat. If valid reflection material cannot be produced, the original task material remains available instead of being replaced with an invalid answer.
- Multi-step context operations retain their successful and failed results for the current request, reducing repeated appends, duplicate shared constraints, and repeated switch sequences after the Agent changes tasks.
- Unknown context IDs and missing, unreadable, or unverifiable referenced material produce explicit errors while preserving the current valid state. They do not silently create a task with the requested ID. Correcting the target or restoring the material allows loading to continue in the same turn.
- Reopening a conversation restores saved tasks, shared material, and compaction progress. Editing an earlier message to create a branch uses the task state and material available at that point, without importing decisions made later in the original conversation.
- Side Agents use independent task contexts and shared material instead of directly inheriting or modifying the main conversation's task documents. Memory processing also follows the effective task input, avoiding the return of obsolete execution content already replaced by reflection or compaction.

### Conversation interface, sending, and confirmations

- Fixed a case where sending the first message from a blank conversation did not actually create the conversation or submit the message. Typing and sending from the new-conversation page now starts work normally.
- Questions awaiting permission or user input retain their related messages and answer controls. Refreshing, reconnecting, or reopening the conversation allows the original pending question to be handled.
- While the built-in Agent awaits confirmation, the user can send a new message to change direction. The pending operation is denied before the new request starts; the new message is not treated as approval. External Agents retain their existing answer flows.
- Collapsed running activity groups show the current action name and its icon directly, with a thinking icon during reasoning. This removes repeated “Running” wording and spinner clutter; simultaneous tool and thinking activity contributes to the active count.
- Long commands, paths, and multiline activity details preserve line breaks and fit the panel width, reducing horizontal overflow and awkward word breaks in narrow splits.
- The context-usage panel now reports “Compacted N times,” making accumulated compaction easier to understand.
- The application version shown in the interface agrees with the release version, including full beta, alpha, or rc labels when running from source or a Python installation.
- Live delivery is lighter during long answers and sustained reasoning. Slow connections, temporarily offline pages, and clients reconnecting later can still recover complete current content, with less memory pressure and repeated transmission during extended generation.
- Updating conversation titles, settings, status, or plans is lighter for long conversations and no longer repeatedly reloads the entire history. Settings updated while replies are being saved also preserve the latest messages.

### Interactive local HTML previews

- In the desktop app, the Agent can open workspace HTML directly in the built-in browser and use browser snapshots, screenshots, clicks, and typing to inspect the real page. This supports functional walkthroughs of generated websites, demos, and interactive prototypes.
- Previews support relative stylesheets, scripts, images, and fonts in the HTML file's directory and subdirectories, along with isolated page storage. Refreshing loads file edits, and opening another local HTML file replaces the previous local preview.
- Local previews are isolated from normal browser sign-ins. External network access, pop-ups, hidden files, and resources outside the preview directory are unavailable, and temporary preview resources are cleared when closed. Dependencies must be stored locally; non-desktop environments explicitly report that this preview mode is unavailable.

### Live PowerPoint operations

- Creating, replacing, applying templates to, and rearranging slides now completes a whole slide at once by default, reducing the wait from showing individual elements. The existing staged and element-by-element modes remain available when the user explicitly wants to watch construction.
- Independent slide reads and previews can finish sooner without every request waiting behind one slow render. Edit acknowledgments are also more prompt, reducing unnecessary waiting after a change has completed.
- Slide previews default to a faster 960-pixel width, while higher resolution remains available for detailed inspection. Complex edits and image rendering also receive more appropriate time allowances, reducing premature timeouts during valid work.

### Files, behavior material, memory, and background performance

- Reading an image, PDF, binary file, or other non-UTF-8 text produces a clear format explanation and guidance toward attachment analysis or the correct text encoding, instead of repeated identical reads or requests to upload the same file again.
- Behavior learning and action records more reliably retain files and images explicitly provided by tools. Paths with spaces, long filenames, and image previews after a restart are more reliable; path-like text in commands, ordinary output, or descriptions is not mistaken for an attachment.
- Project-memory learning checks whether the complete request exceeds the selected model's context capacity and reports insufficient capacity before submitting material that cannot fit.
- macOS application inspection, media-generation jobs, and background wakeups perform less repetitive idle work while continuing to respond to new jobs and completed results, reducing extra background CPU use.
- Workspace change tracking focuses more closely on files that actually changed, reducing repeated scanning, copying, and counting of unchanged material in large projects and making consecutive file operations and change inspection smoother.

## [0.9.0-beta8] - 2026-09-05

Beta8 completes the work since beta7 on live conversation content, tool activity, failure recovery, Side Agents, and Quick Chat, while making project-file operations and malformed model tool requests more reliable. Replies in progress, reasoning, tool operations, user steering, and saved history now share one recoverable timeline: content keeps its order through saving, reconnecting, and switching surfaces, without being duplicated or disappearing, and the main conversation, split conversations, Side Agents, and Quick Chat provide the same reading experience.

### Conversation timeline, live replies, and recovery

- Replies in progress, reasoning, tool operations, attachments, intermediate messages, notifications, and user steering now appear in the order they actually occurred and remain in those positions after the run is saved. Content visible during a run no longer rearranges when the reply finishes, the page refreshes, or the conversation is reopened.
- The main conversation, conversations in split panes, Side Agents, and Quick Chat now follow the same message presentation rules. The same run shows the same messages, activity cards, completion states, and ordering on every surface, avoiding views that previously showed an extra item, omitted one, or arranged the same work differently.
- Two consecutive replies with identical text remain two distinct messages instead of one being removed because their content matches. Repeated delivery of the same network update likewise does not create duplicate messages or duplicate tool activity.
- When a user adds steering while a reply is being generated, the steering remains where it occurred and later reply text continues updating the original answer instead of becoming a duplicate below the steering. Ongoing reasoning and tools that finish later also return to their original activity cards.
- If the model or connection fails partway through an answer, readable text, completed tool results, and attachments already shown remain available and are saved with the failure state. Reconnecting or restoring the conversation no longer leaves only the error or repeats operations that already completed.
- After a brief disconnect, a gap in live updates, or a return from the background, the interface retrieves the complete current state. Older updates cannot overwrite newer content, and messages already completed and saved do not revert to an in-progress state.
- “Continue working” now appears only while the Agent is still running with no reply or activity currently in progress. It disappears as soon as new reasoning, a tool, or a reply starts, and it is not shown while waiting for the user, reconnecting, or after the run has ended.
- Goal milestones, questions waiting for user input, and attachments produced during a run now follow the unified timeline, preserving their positions and actions across live display, saving, recovery, and the different conversation views.

### Tool activity, progress, and the Side Agent interface

- Consecutive tool and reasoning activity stays grouped with the work it belongs to. A reply or user steering clearly separates earlier and later activity, while a tool that completes late still updates its original group instead of moving beside whatever is currently being generated.
- A collapsed active group now names the current tool or shows that the Agent is thinking; when several operations are active, it also shows their count. After completion, it reports the real elapsed time from that group's start to finish instead of borrowing the duration of the entire conversation turn.
- Failed tools remain visible in the activity history while their group can still settle normally instead of appearing to run forever. Background records used only for usage accounting no longer create a second empty tool card.
- Choices to expand or collapse reasoning, tool details, and activity groups survive new events, activity completion, remounting, and refresh. If individual activity is open when several cards become a group, grouping no longer hides the content being read.
- The Side Agent panel now uses a simpler single-layer layout. Its header brings together the Side Agent count, number currently working or completion status, and close action; multi-round work uses clear “Round N” labels instead of exposing internal round titles as the page heading.
- Side Agent selection now has explicit selected and keyboard-focus states. The member strip, task details, results, and message area use fewer repeated borders and nested cards, making the panel more compact and the current selection easier to identify in narrow splits.

### Agent file operations and model tool-call reliability

- When reading a large text file, the Agent can request a specific inclusive line range or continue from a chosen line instead of repeatedly loading the whole file. Omitting a range keeps the existing full-file behavior.
- Large text writes are now divided into safe chunks: the first chunk creates or replaces the file, later chunks append reliably, and the assembled result is verified afterward. This reduces the risk of a long request being truncated or a later chunk accidentally replacing earlier content.
- Edit now accepts more common model conventions for naming the old and new text fields. When a supplied field can be mapped unambiguously to the tool's requirement, Cyrene corrects it automatically instead of failing solely because of the naming variation.
- If a model's tool request was cut off by an output limit, Cyrene stops it before execution rather than treating truncated code, commands, or file content as complete. Any readable reply already produced is still retained by the existing failure-recovery behavior.
- When tool arguments genuinely need to change, Cyrene no longer retries the same invalid request unchanged; temporary response-format failures can still receive one bounded recovery attempt. Unavailable or hidden tools cannot become callable through argument repair, so existing permissions and tool visibility remain unchanged.

### Web search

- Bing searches on mainland China networks now use the official endpoint that currently returns results, avoiding redirects to the home page that silently produced an empty result set. Baidu, Sogou, and the other existing search sources continue to work as before.

## [0.9.0-beta7] - 2026-09-05

Beta7 brings together every user-visible change since beta6 across model connections, streaming replies, per-conversation memory controls, attachment understanding, the browser, search, workspace change tracking, terminals, and Linux startup. The focus is preserving useful results through malformed model responses, transport interruptions, page reconnects, and continuous project work, while giving users explicit control over the memories used by each conversation and making live answers smoother and more stable.

### Model connections, discovery, and selection

- Model settings now distinguish a missing API key, an invalid or unauthorized key, a missing model-list endpoint, a timeout, an unparseable response, a connection failure, and a temporarily unavailable service instead of presenting them as the same discovery failure.
- The API-key field clearly shows whether no key is configured, a saved key is hidden, or a new key is waiting to be saved. Existing keys stay hidden and leaving the field blank keeps the saved value, reducing accidental replacement and repeated entry.
- When model discovery fails, users can copy secret-free technical details for troubleshooting the service address, permission, or upstream status while retaining a concise localized explanation in the interface.
- Custom compatible models, generic OpenAI-compatible connections, and connections with provider presets now retain the identity of the service that actually answered. Reopening, retrying, or restoring a conversation more reliably returns to the selected model instead of matching a similarly named connection.
- Invalid model responses are now recognized explicitly. Recoverable failures receive one bounded automatic retry and cannot loop indefinitely. When useful output was already received, Cyrene no longer blindly switches models and creates a duplicate answer because later response parsing failed.

### Streaming replies, recovery, and conversation flow

- Completed paragraphs, lists, and code blocks in a streaming answer now remain mounted while only the active final block updates. Existing content no longer repeatedly reflows as each batch of text arrives, making long answers, text selection, scrolling, and code reading more stable.
- Newly arrived text uses a lighter, continuous fade. Fast models no longer create dense flashing while slower models still show progress promptly; the animation is disabled automatically when the system prefers reduced motion.
- If a model has already produced readable text but fails while finalizing tool arguments or the response ending, the visible text is saved and remains available after reconnecting or reopening the page, while the run is still honestly shown as incomplete.
- Incomplete events, invalid data, abnormal endings, and interrupted transports now receive more accurate error categories and recovery guidance. Multi-line streaming events are also combined correctly instead of silently losing valid fragments.
- Sending another message, answering a question, or retrying no longer waits for the previous turn's durable bookkeeping; queued conversation results finish reliably in the background, and shutdown waits for already queued results to settle, reducing the chance that a visible reply is missing from history.
- Activity cards summarize completed work as “Executed N tool calls.” Labels for understanding, thinking, and execution are simpler, and completed tools no longer continue to look active.

### Per-conversation memory controls

- The conversation content menu now includes independent Short-term memory and Project memory switches. Users can decide whether the next reply receives recent context carried across conversations, durable memories for the current project, both, or neither.
- Both switches preserve the existing enabled-by-default behavior and are saved independently on the current conversation. New, updated, and forked conversations, follow-up answers, and Side Agent runs consistently use the selected preferences without requiring per-turn changes.
- Turning off a memory source only stops injecting that source into future replies; it does not delete saved memories. Either source can be enabled again at any time, and a failed preference update restores the visible switch and shows a clear error.
- Structured project-memory learning now begins when a conversation has used roughly 5% of its context, allowing preferences, project facts, and key decisions to be retained earlier and making persistent project memory more useful in shorter conversations.

### Image attachments, browser, and live interface

- When no dedicated Vision route is configured, image attachments can now use the user-selected primary model for that conversation when it is confirmed to support images. Model choices and analysis caches remain isolated between conversations.
- Attachment analysis follows the actual conversation context and model identity, so switching models does not reuse analysis produced by a different model. Existing local recognition and guidance remain available when no image-capable model can be used.
- When an Agent opens a browser page, the browser surface appears as soon as that conversation owns a page. Slow or still-navigating pages no longer remain hidden merely because a later browser event has not arrived.
- First-content display, follow-scroll behavior, and live interface updates are steadier, with fewer unnecessary redraws and jumps during fast continuous output.

### Workspace changes and project files

- Workspace files are now watched continuously, allowing each run to obtain the latest state immediately at its boundaries. Large projects and consecutive runs no longer need a complete rescan every time, so change summaries become available sooner.
- Writes, renames, and deletions that happen around run startup are included in the correct change result. Multiple conversations or overlapping runs using the same workspace no longer overwrite each other's view of the latest files.
- Workspace changes now honor `.gitignore` rules at the root and in nested directories, including directory-scoped rules and re-inclusion exceptions. Dependencies, build output, caches, and files users explicitly ignored stay out of visible change summaries.
- When `.gitignore` changes during a run, subsequent tracking refreshes to the new rules and newly ignored content does not remain in the visible result.

### Search, terminals, and desktop startup

- Built-in web search now enables Baidu, Sogou, and China Bing as keyless sources for mainland China networks while retaining the existing global source pool.
- If the system retains a stale proxy that is no longer usable, the search service no longer inherits and repeatedly retries it. An explicitly configured working proxy continues to be applied normally.
- Deleted or closed terminals no longer reappear in the terminal list or return as the project's active terminal. Stale selections left by an interrupted shutdown are repaired automatically.
- Terminal recovery and connection-restored notices now appear only for the visible, still-running session that has just recovered. Opening an old terminal or leaving one in the background no longer produces stale success notices; shortcuts, input, history, and Agent status are unchanged.
- System commands launched from the Terminal, code tools, or extensions in packaged Linux builds no longer load Cyrene's bundled system libraries by mistake, reducing startup failures and abnormal exits in Git, shells, CLI Agents, and plugins.
- Linux packages now include the desktop accessibility runtime needed for semantic desktop reading and actions, avoiding an extra manual dependency step before Agents can use those capabilities.
- Linux Wayland keeps the application's main window on the current desktop session while remote-desktop compatibility is scoped to the component that needs it. On desktop combinations that omit the usual ready-to-show event, the main window is still revealed and focused reliably after its page loads.

## [0.9.0-beta6] - 2026-09-02

Beta6 focuses on model availability after upgrades, reliable long-running replies, clearer Agent tool discovery, and more readable Workbench lists. It restores built-in model services omitted by older settings, keeps each conversation on the model the user explicitly selected, and helps the Agent find persistent terminals, remote-device operations, knowledge, Goals, and plugin-development capabilities. Cross-device Remote Desktop is now enabled only when requested.

### Model services, conversation selection, and long replies

- Fixed an upgrade and reinstall issue where an old empty or partial model configuration could leave Model Services showing only the onboarding provider and Alibaba Cloud Model Studio. The next launch restores the built-in model services available in the current version while preserving existing credentials, model profiles, routes, and services the user intentionally removes afterward.
- A model explicitly selected for a conversation now always takes priority over the automatic primary route, even when it is not in the current default candidate list. If that model is temporarily unavailable, the existing automatic route remains available as fallback without rewriting the user's global settings.
- Long replies that are still producing content, including slower local-model work, are no longer stopped merely because a simple fixed duration has elapsed. User cancellation, connection failures, and genuine service timeouts still end the request normally.
- Genuine model timeouts now show the correct bilingual timeout explanation and recovery guidance instead of a generic model-call failure. When several fallback models are attempted, Cyrene also retains the most useful underlying cause.

### Agent tool discovery and persistent terminals

- When listing tool packs, the Agent can now see directly that `cyrene_code` provides persistent terminal sessions, durable command jobs, workspace build/test actions, code analysis, Git, and symbol indexing. This makes it easier to choose the correct tools for commands that must keep running or be read again later.
- The Goal pack now accurately explains that it proposes durable Goals and submits completed results and evidence for independent review, rather than implying direct execution or editing tools that it does not expose.
- The Knowledge pack now clearly identifies listing and searching project knowledge and literature plus maintaining verified library metadata, avoiding confusion with general file management or indexing controls.
- The Remote pack now advertises paired-device inspection, file transfer, remote jobs, granted Plugin invocation, and starting or controlling remote Agent work.
- Plugin Development is no longer summarized only as creating PluginPacks. Its description now exposes standalone tools, providers, application integrations, source files, Hooks, and the available scaffold, validation, installation, reload, management, and editing operations.
- These tool-pack descriptions are aligned in Chinese and English across Agent discovery, Plugin Center, and related details.

### Remote Desktop activation

- Cross-device Remote Desktop remains included with Cyrene, but is now disabled by default for new installations or when the user has not made an explicit choice. This keeps an extra remote-control entry out of the interface for users who do not use it. It can be enabled from Plugin Center at any time, and previously saved enable or disable choices remain respected.

### Workbench recent-item lists

- Long titles for recent conversations and Workspace items now shrink reliably inside their cards instead of pushing status, drag handles, or other actions out of view.
- The complete title remains available on hover, while titles, status text, and controls stay aligned in compact windows and lists with many items.

### Conversation activity status

- When the Agent keeps processing after completing a tool action, the conversation now shows a separate “Continuing to process” state. Completed actions remain visibly settled, and the interface no longer leaves an unexplained quiet gap before the next event or reply.
- Guidance added by the user while the Agent is running is now identified as “Steering” in the activity record, distinct from ordinary tool actions and unknown Agent events.

## [0.9.0-beta5] - 2026-09-01

This release adds cross-device Remote Desktop directly to Workbench and completes a broad pass over conversation recovery, memory learning, model setup, browser actions, tool calls, terminal state, and proactive delivery. Long-running work now keeps a more reliable state through retries, reconnects, model changes, and partial service outages, with clearer feedback the user can act on.

### Remote Desktop and cross-device control

- A built-in Remote Desktop plugin now lists paired Cyrene devices in Project tools and opens a target desktop as a restorable Workspace pane. Device cards show connection state, platform, connection mode, transport, latency, quality, and clipboard availability.
- Users can view and control the other device's current desktop or, where the platform supports it, start a separate system-login desktop session. Connection-mode and quality preferences are saved per device and can be set before connecting.
- The remote view supports mouse, keyboard, shortcuts, IME text, wheel, and trackpad input. Windows hosts now use a global input path for more reliable clicks, drags, and keystrokes across complex window layers and high-DPI displays.
- Auto, Smooth, Balanced, and Clear quality modes are available, with resolution synchronized to the current viewport. Video keeps the correct aspect ratio through resizing, reconnects, and network changes, while a backdrop reduces black bars and visual jumps.
- Remote sessions support display discovery and switching, remote system audio, local microphone sharing, and sending multiple files or complete folders through the existing encrypted file channel.
- Connection failures and network changes now show a clear reason and a retry action. A configured relay can be used when a direct connection is unavailable, and reconnect restores the device, display, quality, and Workspace layout.
- System-login sessions use a separate credential window, and credentials are limited to that connection. The host always shows a persistent sharing indicator and can stop the session at any time.
- Permissions are granted per paired device and capability; expired or revoked grants stop working. Only one controller can hold a desktop at a time, protected surfaces cannot be inspected by the Agent, and the Agent cannot approve its own control permission.
- Linux hosts now recognize Wayland environments and explain the available capabilities, while remote login can use the system RDP service. macOS, Windows, and Linux show platform-appropriate permission, component, and connection guidance.
- With explicit permission, the Agent can list remote sessions and inspect a desktop; user takeover, display selection, connection mode, and security state continue to follow the current user's choices.

### Conversations, retries, and context recovery

- A public Agent reply is considered complete only after the conversation has been saved reliably. Closing the app, interrupting the backend, or reopening a chat resumes from the last fully committed state instead of leaving a visible answer missing from history.
- Retrying the same message replaces the previous answer branch without appending duplicate messages. A failed retry keeps the old result, and a successful retry switches to the new result in one step.
- Questions waiting for user input resume at their original position, without repeating completed work or adding an extra turn count.
- Every run keeps using the exact model the user selected. Recovery, retries, and background context refreshes no longer switch silently to a similarly named or default model.
- The Context panel retains its visible content and sources while refreshing, avoiding a brief empty state or an older request replacing newer details. Pinned topbar resources remain conversation-scoped and use the latest selection on each turn.
- Goal milestone cards are now centered in the conversation lane and remain easier to read in narrow windows and split layouts.

### Memory and long-term learning

- Memory, project summaries, and conversation archives learn only from answers that were successfully displayed and saved. Cancelled, failed, or uncommitted content does not become long-term memory.
- Retrying a turn supersedes that turn's previous project memory, structured memory, and archive evidence, preventing contradictory or duplicate conclusions from remaining durable.
- Fixed a configuration conflict when memory was enabled again or updated in an existing conversation. Existing trigger settings are updated in place without losing saved memories or configuration.
- A context learning threshold is marked complete only after learning succeeds. Temporary failures can retry later instead of permanently skipping that stage.
- Long-term context still prioritizes repeatedly reinforced memories while also sampling a wider range of other memories, reducing repetition of the same small set over time.

### Model selection, configuration, and error messages

- Rapid model switching now accepts only the latest server-confirmed selection, so an older request cannot overwrite a newer choice. Invalid or unknown models are rejected without changing the current working model.
- New model connections, service addresses, and profile edits remain drafts until explicitly saved. Missing preset values no longer make an untouched page appear to have unsaved changes.
- Custom OpenAI-compatible models remain selectable without a separate provider label and preserve request token and cache usage during streaming replies.
- Model failures now use structured, bilingual, actionable cards for missing configuration, authentication, quota, rate limits, unavailable models, excessive context, invalid requests, timeouts, certificates, network connection, unavailable services, and invalid responses.
- Error cards provide cause-specific guidance without exposing keys, full requests, or other sensitive data. When several fallback attempts fail, Cyrene preserves the most useful underlying cause.

### Browser, search, and content handling

- Browser snapshots and targeting can continue into open component roots and nested pages. Click, type, wait, and scroll actions now try to operate in the correct child page and container.
- References inside nested pages retain their origin, scrolling chooses the actual scrollable region, and tab listing, creation, switching, and closing are more reliable on complex sites.
- Trusted clicks recheck target position, movement, and occlusion immediately before pressing, reducing accidental clicks caused by animation or overlays.
- Concurrent requests to open the Electron main window now share one startup. A superseded navigation is ignored only when its replacement actually succeeds; otherwise the real error remains visible.
- Failure of the local search service no longer disables attachment analysis, web reading, or tool-result reading. Web search reports its own outage while the other content features continue working.
- Search temporarily avoids repeatedly unhealthy sources and uses them again after recovery. An ordinary no-results response is not treated as a service failure.

### Tools, plugins, and proactive work

- When a package name uniquely identifies one concrete tool, Cyrene can resolve it automatically and repair common operation-name, wrapper, number, and boolean formatting mistakes. Ambiguous requests still stop for clarification instead of guessing.
- Tool validation failures, allowed values, and invoked operation names now have complete Chinese and English descriptions in activity traces and error messages.
- Repeated failures from the same plugin during one run stop further attempts instead of looping indefinitely. The protection survives conversation recovery, while normal outcomes such as empty search results do not trigger it.
- Updating an existing plugin trigger preserves its binding. If the new setup fails, Cyrene returns to the previous working state instead of deleting the existing trigger.
- Every proactive run now explicitly chooses either Deliver or Suppress. Ordinary assistant text cannot accidentally create a notification or conversation, and delivery happens only when there is a concrete result.
- Proactive work records input, output, cache, and total tokens for its latest request, and usage details and notifications link back to the corresponding conversation.

### Terminal, Workspace, and interface details

- Terminal recognizes Codex, Claude Code, Gemini CLI, Kimi, OpenCode, Aider, Qwen, Copilot, Goose, Amp, and MiniMax command-line agents and shows Working, Waiting, Completed, Failed, or Interrupted state.
- Agent state and unread terminal output are tracked separately. Opening a terminal clears unread output without changing the Agent state, while app or terminal-service restarts preserve the terminal name, directory, scrollback, and latest Agent state.
- Project Workspace panes, tabs, current selection, and user-adjusted layouts restore more reliably. Agent activity does not replace a pane the user has pinned, edited, or taken over.
- Recent conversations, Workspace tabs, Remote Desktop cards, and plugin views now share consistent restore and close behavior, reducing duplicate tabs and lost selection after navigation.
- Plugin Center tool menus render fully above cards instead of being clipped. Spacing, corner radii, and boundary colors are also more consistent across Context, Workspace, goal cards, and compact windows.
- Routine logs contain far less repetition and redact prompts, messages, attachments, commands, workspace paths, local usernames, and other sensitive values. Important warnings remain available, and a single unusual event cannot grow without limit.

## [0.9.0-beta4] - 2026-08-31

This release moves project work completely into conversations. It integrates the separate Task product's capabilities into conversations and adds persistent goal loops, an on-demand file workspace, plugin-provided project types, and shared one-click build, test, run, and preview actions. The interface, restoration, terminals, diff review, project settings, and notifications have been unified around that workflow.

### Conversations, goals, and plans

- Workbench no longer separates Chat and Task and no longer includes a Task Board, Create Task dialog, or separate Task detail page. Start a conversation for project work; its history, run state, results, and follow-up discussion remain together.
- Entering `/goal` starts research and discussion before the Agent proposes an editable objective and acceptance criteria. The Goal tab appears only while a goal exists and contains the objective, maximum duration, confirmation, manual acceptance, and stop controls.
- After confirmation, the Agent continues planning, working, testing, and repairing instead of exiting when one reply ends. A separate Reviewer compares the candidate result with the goal and reports pass/fail plus critical gaps; a failed review automatically starts another reflection and repair round.
- You can edit an unconfirmed goal, guide an active goal, manually accept the current result, or stop the loop at any time with an always-available control. Waiting for an answer or permission, reaching a safety limit, or becoming genuinely blocked produces a clear state instead of a false completion.
- Conversation plans and step progress use the same split-pane experience. The current step, completed steps, and restored progress stay synchronized, and a goal completion uses the shared notification experience.
- Publishing, deployment, sending, and other external actions inside a goal still use the unified permission review and are not repeated automatically simply because the goal loops.

### File, terminal, and review workspace

- When you explicitly ask to edit or show a named file or inspect a directory structure, the conversation opens a shared workspace beside the chat. Ordinary reads, searches, and background activity do not continually take over the split.
- The workspace provides Editor, Terminal, Problems, Review, Preview, and Files. Tabs with no content are hidden, the active tab uses the shared accent in the bottom bar, run and review controls remain at the top, and the drag handle has stable reserved space.
- The editor follows Agent changes to the current file while protecting unsaved user work. Repeated edits reuse the same view, and refresh, conversation switching, and application restart restore the correct file and view instead of allowing a stale terminal to take over.
- Files uses the same background, spacing, and hierarchy as the conversation panel and loads directories on demand. Workspace path selection is fixed and uses the available native path picker on macOS, Windows, and Linux.
- Terminal lists reuse the file-row design. Finite Build/Test commands preserve output and diagnostics when they finish or fail without being reported as a crashed terminal. A long-running terminal can reconnect after a short interruption and becomes clearly interrupted if it is permanently unavailable instead of polling forever.
- Review reuses Cyrene's established diff design, including line numbers, unchanged-section folding, add/remove colors, and file navigation. Conversation snapshots and the Git working tree remain distinct review sources but now use consistent file baselines, avoiding mismatched counts and newline-only differences.
- Empty Preview, Problems, Terminal, and related views disappear from navigation and return only when an endpoint, artifact, diagnostic, or running instance is actually available.

### Shared project actions and project plugins

- The project editor now includes optional project-action information. Cyrene can detect it from the workspace, and users can fill in or repair the result manually. TeX and application development no longer require separate workspace systems.
- The editor toolbar presents an action selector and one Run button for Build, Run, Test, or Preview. Long-running processes can be stopped, and running again correctly reuses or replaces the current instance without a duplicate Restart button.
- JavaScript and TypeScript support common development, start, build, test, and preview scripts through Node.js, Bun, npm, pnpm, Yarn, and Deno. Python/uv supports running the current file and tests; TeX builds PDF output; Go, Rust, Java with Maven or Gradle, and Make contribute recognized run, build, and test actions; GitHub repositories can activate their matching project capability.
- Supported project types are plugins. Installing Python, uv, TeX, Node.js, Bun, Deno, Go, Rust, Java, GitHub CLI, or another matching Extension automatically installs or enables its project plugin. A runtime already installed on the system enables the same plugin without requiring users to find it separately.
- TeX builds, web development servers, Python programs, and other application projects share one Terminal, Problems, Artifact, and Preview experience. PDFs open in Preview, web endpoints can be viewed directly, and compiler or test failures appear in Problems.
- Each project action uses a stable project/action/scope identity, so a same-named manual terminal or an orphaned previous instance no longer prevents an action from starting.

### Conversation context and restored work

- Plugins can now contribute controlled conversation split cards, file types, project actions, and project types. A pane that the user edits, pins, or takes over remains user-owned and is not replaced by Agent activity.
- Conversation file changes form a restorable snapshot for Review and remain available after restarting the app. Paths outside the project workspace are never exposed through this surface.
- Context, pinned topbar resources, and plugin-provided context remain isolated per conversation. Pinned topbar context is now a built-in editable plugin that mounts the latest pins on each turn, while the split-context example shows how plugins can present consistent information in different Workbench locations.
- Chat groups, recent conversations, and local interface preferences are retained during upgrades. Existing source-development data is copied into a separate development data directory so it no longer overwrites the installed app's state.

### Unified interface and interaction

- Workspace headers, tabs, lists, empty areas, diffs, and conversation panes share the same background and border system instead of separating layers with large blocks of unrelated color. Selection uses one restrained accent treatment.
- Review keeps source, scope, add/remove totals, and refresh controls at the top, while the selectable file row stays at the bottom, reducing nested cards and repeated headings.
- The run toolbar has improved widths, wrapping, and status placement in both English and Chinese. Success, failure, idle, and interrupted states now match the real process lifecycle.
- Project actions, goals, review sources, terminals, problems, previews, files, and new error states have complete English and Chinese labels and guidance.
- Backend errors, goal completion, and execution interruptions use the shared lower-left toast instead of page-specific top banners or misleading terminal-exit alerts.

### Reliability and fixes

- Fixed cases where the Cyrene icon could be missing from Linux application launchers after installing the AppImage.
- A failed `/goal` start no longer leaves a half-created running message, and retrying does not create duplicate goals or inconsistent conversation state.
- Fixed repeated failures to pass the reveal intent when an Agent was asked to edit and split-show a named file, schema calls being rejected because object fields arrived in a different order, and successful tools failing to return a reliable display location.
- Fixed stale terminals becoming the default view after restart, empty tabs remaining visible, execution polling forever, same-title terminal conflicts, false terminal-exit warnings, and an empty Preview occupying navigation.
- Fixed conversation snapshots and Git diffs using different text baselines, which caused newline-only changes and inconsistent add/remove counts, and improved single-file navigation for large diffs.
- Fixed an unclickable project path selector, inconsistent path selection across platforms, manually corrected project actions not saving, and project plugins not enabling when their runtime was already installed by the system.
- Fixed duplicated or inconsistent transitions during streaming retry, reply completion, and usage restoration so a conversation continues to show one reliable result after reconnect, retry, or restart.

## [0.9.0-beta3] - 2026-08-29

This update adds a complete automatic-trigger experience, expands the Agent's plugin-management abilities, and improves plugin refresh reliability, run statistics, and interface details.

### Automatic triggers and Hook management

- Settings now includes an Automatic Triggers page where system Hooks, user Hooks, and pending proposals appear together with search, status filters, expandable details, and execution history.
- Each trigger shows its event, source, target, scope, matcher, priority, timeout, failure behavior, session usage, and creation time. Names, states, descriptions, and actions are available in English and Chinese.
- User triggers can be created directly: describe the desired behavior and choose an event, and a background Agent generates and validates the configuration. The trigger stays disabled while configuring and can be retried after a failure.
- User Hooks can be edited, tested, enabled, disabled, and deleted. Changing behavior regenerates the action, while timeout and priority can also be tuned independently.
- `PreToolUse` and `PostToolUse` events now provide a tool selector for every tool or one exact tool. Editing and regeneration preserve the selected matcher.
- System Hooks can be overridden after explicit warning and confirmation, including event, scope, matcher, failure policy, and plugin-handler, command, or script configuration.
- Pending Hook proposals can be inspected, approved, or rejected. Execution history records results, duration, and errors to make missed or failed triggers easier to diagnose.

### Plugin creation, management, and review

- The Agent can now manage plugins, plugin source, and automatic triggers: list, enable, disable, or remove plugins and packs, and read or precisely edit editable plugin source.
- Changes to built-in or system plugin source and overrides to system Hooks show the complete diff and require one-time confirmation. A changed proposal must be reviewed again.
- Plugin Center more clearly reports whether the user plugin directory exists, is readable and writable, and has its built-ins prepared. Creating a plugin guides the user to describe it in a new chat.
- Plugin authoring guidance now covers standalone triggers, tool matching, source review, and the unified installation flow. Agent-created plugins include complete English and Chinese names and descriptions.
- Web Search and the in-run messaging tool are directly available to the Agent, helping it verify changing external information and report long-running work, important milestones, or blockers promptly.

### Run information and interface improvements

- Conversation Overview now shows cache hit rate for the latest model request only, avoiding a confusing mixture of per-request and cumulative values. Historical chats retain and restore the actual latest-request statistics.
- The Agent gives a short update before beginning tool work and reports important milestones, long-running steps, and blockers that need user attention.
- The Automatic Triggers page, plugin-management tools, tool-matcher menu, and new states and errors have complete English and Chinese translations.
- Terminal background color is better aligned with the Workbench dark theme, reducing the visible seam between terminal and surrounding panels.

### Reliability and fixes

- Plugin refresh reuses plugins whose source has not changed, reducing unnecessary reloads, while translation-catalog changes still update names and descriptions immediately.
- After a plugin update, already-running services, Hooks, and pages retain the code they need instead of failing when a relative import is cleaned up.
- Backend startup logs now report time spent preparing, scanning, loading, attaching, and starting plugins, making slow installed-build startup and timeout reports easier to locate.
- Fixed user Hook regeneration losing its tool matcher, non-tool events retaining an invalid matcher, and new plugin-management tools missing from localized tool lists.
- Fixed names and descriptions not refreshing when only `i18n.json` changed, and expanded contract coverage for the new Hook endpoints.

## [0.9.0-beta2] - 2026-08-28

`0.9.0-beta2` contains only user-visible changes since `0.9.0-beta1`. It focuses on multi-turn context, streaming replies, memory reliability, Plugin Center, and Knowledge workflows in the plugin-native Agent.

### Multi-turn context and model caching

- System instructions, `SOUL.md`, memory, and learned skills are now kept as a reusable conversation prefix. Each message adds only that turn's selected workspace, MCP, attachments, runtime state, and other dynamic context, improving cache reuse in long conversations and follow-ups.
- Composer context changes affect the next turn without rewriting earlier conversation state. Retry, recovery, and reopening a chat preserve the context ordering actually used at the time.
- Changes to personality, memory, learned skills, plugin versions, or related settings refresh the stable context when needed, while unchanged content continues to be reused.
- The Context panel now identifies system instructions, personality, memory, learned skills, plugin session contributions, and per-turn context by their actual contributor. Unknown third-party context receives a readable generic label.
- Context accounting no longer assigns message-format overhead to plugin blocks, and dynamic turn context is measured separately from the ordinary user message.

### Streaming replies and run metrics

- More OpenAI Chat-compatible models now stream answer text, reasoning, tool calls, and usage live instead of showing the entire response only after completion.
- When a streaming connection falls back to another endpoint or model candidate, partial output from the failed attempt is cleared to avoid duplicated, mixed, or stale text.
- Recovered streams no longer replay the complete response after already displaying its deltas, and completion does not create a duplicate message.
- Conversation Overview now shows cache hit rate for the latest request alongside the conversation total, while retaining cumulative input, output, and total token counts.
- Per-message request usage is stored separately from lifetime chat usage, keeping step tokens and output speed correct after reopening conversation history.
- Compaction decisions, model routing, and final metrics now use the same request snapshot, reducing inconsistent counts near context limits.

### Memory and learning reliability

- Each chat freezes the project memory, cross-session short-term memory, and structured memory it started with. Background learning no longer silently changes context already used by an older chat.
- Existing beta1 chats automatically receive a pinned memory snapshot the first time they continue, with no manual migration required.
- Structured-memory checks begin at 10% context use and advance in 5% increments, with each threshold handled once for smoother learning and background activity.
- Automatic memories must cite exact user text or verified tool evidence. Content inferred only from the Agent's own summary is no longer written as durable memory.
- Project memory, short-term memory, and learned skills follow the active application language and refresh future context after a language change.

### Plugins, tools, and subagents

- Plugin packs are collapsed by default in Plugin Center. Cards and dedicated disclosure buttons open their members without switches, tool menus, or other controls accidentally toggling the disclosure; keyboard and accessibility state stays synchronized.
- “Used plugins” in the conversation panel includes both tool packages and successfully invoked standalone tools, including directly visible tools.
- Every built-in model-visible tool now has readable Chinese and English names, and former tool-group identifiers are shown with localized labels.
- Required plugin members follow their parent pack switch. They remain protected from individual deletion, but disabling the pack removes them from the Agent.
- The Subagent plugin now exposes a clear spawn policy. With spawning off, the Main Agent continues in single-Agent mode; when enabled, spawn guidance is provided only to the Main Agent and is not inherited by children.
- Subagent tools use the same list, describe, and invoke experience as other on-demand tools, with a clear localized explanation when policy disables spawning.
- Channel runtime is represented by one fixed plugin member so Telegram, WeChat, and related channel availability always follows the parent plugin pack.

### Knowledge, Memory, and Schedule interfaces

- The Knowledge table header now has a right-click column menu for Author, Year, Source, Added, and Tags. Title always remains visible, and the choice persists locally.
- Knowledge columns distribute available width responsively, with dates and text staying on one ellipsized line instead of squeezing or wrapping unpredictably.
- Table and card view selection is saved immediately and restored on the next visit.
- Opening a Knowledge result from global search, a citation, or another page now waits for slow list loading and reliably selects the requested item instead of being overwritten by an older request or default selection.
- Memory deep links likewise wait for the current project's data and no longer carry a pending item from another project.
- Knowledge, Memory, and Schedule now share responsive main-content and inspector widths, reducing gaps, clipping, and horizontal pressure across normal and compact desktop windows.
- Global search now checks the correct Work module switch when opening a conversation, fixing navigation that could be rejected because of an internal page-name mismatch.
- Storage Settings now reports Extensions and Media as their own localized, color-coded categories.

### Fixes and compatibility

- Windows installed and portable builds now allow up to 120 seconds for the Python backend to start, avoiding premature 30-second exits on ARM64 devices or slower first-run migrations.
- Fixed missing text, reasoning fragments, incremental tool arguments, finish reasons, returned model names, or usage in some provider streams.
- Fixed Context panel cases that merged separate plugin contributors, omitted standalone tools, or injected turn context into the system message more than once.
- Fixed memory learning that could repeat after context updates, recovery, or language changes, or read live project memory instead of the current chat's snapshot.
- Fixed Plugin Center card clicks conflicting with switches and menus, and collapsed members remaining exposed to assistive technology.
- Fixed stale Knowledge details overriding a newer selection, lost cross-page targets, and inconsistent table widths in responsive layouts.

## [0.9.0-beta1] - 2026-08-28

`0.9.0-beta1` brings together every user-visible feature and interface change since `0.7.13`. This release completes Cyrene's plugin transformation: Agents, context, tools, Knowledge, schedules, proactive work, channels, and Workbench extensions now come from one plugin framework, while PowerPoint, media generation, model services, search, browser automation, terminals, memory, remote collaboration, and desktop capabilities remain available and continue to improve. This section contains only changes users can use or see, without internal implementation details.

### The new plugin framework and Plugin Center

- Cyrene now has one extension experience for toolboxes, standalone tools, context capabilities, background work, application pages, Settings, channels, schedules, proactive work, and Knowledge.
- Except for the required Bash, Read, Write, and Toolbox kernel tools, every built-in tool is supplied as an editable plugin. Installed builds automatically prepare these implementations under the user data `plugin_impl/` directory.
- Plugin Center lists plugin packs and standalone tools together and labels kernel, editable built-in, and user-directory sources. Search, counts, enabled state, and errors update live.
- Every tool has a menu for editing its display name and Agent-facing description, choosing direct visibility or on-demand discovery, and deleting tools that are allowed to be removed.
- Tool names, descriptions, categories, states, menus, confirmations, and errors are available in Chinese and English, and plugin-contributed pages and Settings follow the active language.
- Toolboxes and standalone tools use one catalog flow: the Agent can list everything, inspect a specific tool, and invoke it without a fuzzy-search entry point.
- Visibility is configurable per tool, so frequent tools can be immediately callable while large or infrequent capabilities remain discoverable on demand.
- Disabling or removing a plugin stops its tools, context, background work, and pages together. Re-enabling restores saved settings without leaving hidden capabilities active.
- Plugins can contribute project pages, additional models, and slash commands. Pages retain split panes, fullscreen, detached windows, and restoration.
- User changes to tool names, descriptions, and visibility persist across app restarts and plugin reloads.

### Continuous Agent runs, context, and subagents

- The Agent now uses one continuous run for replies, tool work, user questions, live guidance, retries, cancellation, recovery, and final delivery instead of handing work between separate stages.
- Chat can reply directly, while tool work continues until there is an explicit result. Plans, attempts, and tool activity remain visible without being mistaken for the final answer.
- When the Agent waits for information, it resumes at the original point without redoing completed work. Cancellation, failure, recovery, and interruption all leave a clear final state.
- Context is now an inspectable tree. Personality, project, workspace, memory, tool guidance, run state, and other capabilities are mounted by their owning plugins.
- Composer choices for Personality, default workspace, selecting a directory, MCP servers, Skills, and other capabilities are owned by a dedicated composer-context plugin and directly control the context built for that chat.
- Choices persist per chat and project. Switching chat, Agent, or project cannot leak another scope's selections, and removed or disabled capabilities are cleaned up.
- `SOUL.md` is its own plugin. When enabled, personality appears immediately below the system instructions; when disabled, it is not injected. Editing, long-term memory, and first-run setup remain available.
- Long conversations retain the existing compaction experience, reducing history sent to the model while preserving the complete transcript, final artifacts, and continuation state.
- A subagent starts with the same initial context tree as the main Agent plus its assignment, then keeps independent context.
- Main Agents and subagents continue to communicate through the Inbox. Waiting, wake-up, recovery, and completion preserve already-read boundaries to reduce duplicates and omissions.
- Permission review, sensitive-data filtering, argument validation, and final-answer checks still apply to main Agents and subagents.
- Unchanged context remains reusable, while model or plugin changes update only affected parts for more stable long tasks and follow-ups.

### Workbench Chat and run information

- Workbench Chat is fully connected to the new Agent runtime, with sending, streaming, tool traces, user questions, recovery, and cancellation driven by one run state.
- Conversation Overview shows status, Agent, model, session ID, message count, creation time, input/output/total tokens, context usage, and compaction threshold.
- Context shows the active composition, Agent Inbox events, and toolboxes used during the run, with clear empty states.
- The action row under each running message again shows current-step tokens and now adds token output speed alongside duration, read-aloud, copy, and regenerate.
- Tokens and output speed update while streaming and remain visible after completion, reconnection, or reopening history.
- Active reasoning and tool traces add a one-way shimmer and respect Reduce Motion.
- Duplicate intermediate messages, repeated questions, blank recovered messages, and completed replies stuck as responding have been corrected.
- Terminal recovery, SSH reconnection, and background terminal events no longer steal composer focus.
- Stopping generation promptly restores edit, retry, resend, and navigation.
- Workbench, Quick Chat, browser, and desktop surfaces use the same run and message data.

### Knowledge, schedules, and proactive-work migration

- Knowledge and Literature are fully plugin-delivered while retaining import, attachments, extraction, OCR, vectorization, hybrid retrieval, collections, tags, notes, annotations, citations, and Zotero.
- Upgrading automatically migrates existing Knowledge content and attachments into plugin storage. Installed builds run the same migration, reruns avoid duplicates, and source data remains recoverable.
- Existing project entries, uncategorized state, favorites, recent reads, tags, attachments, and index relationships remain visible and project-isolated.
- Chat attachments, generated files, and completed task artifacts continue into the same project Knowledge service for Knowledge, global search, and Agent retrieval.
- Scheduling is plugin-owned while preserving create, edit, pause, resume, cancel, run history, project assignment, notifications, and existing schedules.
- The proactive Agent is plugin-owned and continues running in the background with selected project context, delivering results to Workbench and enabled channels.
- Disabling Schedule or proactive work stops background execution; re-enabling resumes durable state without a second legacy scheduler.
- Telegram and WeChat use the same plugin-native Agent, tools, context, and delivery flow, with configuration and status in Workbench.
- Knowledge, Schedule, Proactive, Memory, and Channels pages, search, and Settings stay aligned with plugin enablement.

### Tools, browser, code, and desktop control

- Glob, Grep, Edit, and similar filesystem capabilities are standalone catalog tools and do not need a toolbox to be listed, described, and invoked.
- Browser, code analysis, Git, terminals, files, search, attachment analysis, memory, Knowledge, entities, maps, tasks, delivery, Skills, MCP, and Cyrene self-control are plugin-delivered with existing entry points and permissions.
- The Agent can still create, read, and edit files; run shell and Git operations; analyze code; operate shared terminals; control the browser; and use desktop applications.
- Tool arguments are checked against the active plugin declaration, while different object-field ordering is accepted when all items and values map correctly.
- Browser live view retains clicking, typing, scrolling, uploading, tabs, screenshots, and login takeover.
- Cyrene self-control still acts only on visible, authorized elements, with existing permission requirements for Settings, sending, and higher-risk actions.
- MCP servers, Skills, custom plugins, and user tools remain in Settings and composer selections and leave active Agent capabilities immediately when disabled.
- Tool errors, activity traces, permission cards, and result attachments use consistent localized names.

### Image, video, and music generation

- Added an independent media-generation tool package for creating and editing images and generating videos or music directly from a conversation. Jobs continue in the background without occupying the chat, so users can keep working or navigate elsewhere.
- When a media job finishes, Cyrene wakes the originating conversation and adds the result directly as an image, video, or audio attachment. Repeated notifications do not create duplicate attachments, and a busy conversation waits for a safe delivery opportunity.
- Media jobs support parallel execution, retries, progress checks, timeouts, and file-size limits. After an app interruption or restart, Cyrene can resume checking jobs already submitted to a provider instead of submitting and charging for them again.
- Added OpenAI GPT Image generation and editing, including reference images, masks, and common output formats, together with a GPT Image model catalog and recommended choices.
- Added Seedream image generation with reference images and Seedance text-to-video, image-to-video, and provider-supported reference-video workflows.
- Added MiniMax video and music generation, including both downloadable results and directly returned audio data, with asynchronous result retrieval.
- Added Google Gemini image generation, Gemini Omni generation from image or video references, and Veo video generation. Reference combinations, duration, resolution, and output counts are checked against model capabilities before submission.
- Added support for compatible ComfyUI MCP workflows, including prompt, reference media, mask, aspect ratio, resolution, duration, and custom parameter injection. Advanced ComfyUI settings stay hidden from the normal Settings experience to avoid unnecessary configuration complexity.
- Generation requests can reference images or videos from the current conversation while preserving reference order and purpose. Unsupported media types, combinations, and cross-conversation attachments are rejected with a clear explanation before submission.
- Images, videos, and audio can all be displayed directly as chat messages. Images keep the existing preview experience, videos play inline, audio uses native playback controls, and every result remains available as a normal downloadable attachment.

### Media Settings and model selection

- Added a dedicated Media Generation page in Settings with a clear photo-and-video icon, centralizing service connections, preferred image/video/music services, and background job limits.
- The page uses a user-oriented “connect services → generate in the background → receive attachments” explanation and hides implementation terms related to queues, polling, and internal wakeups.
- OpenAI, Seedream, Seedance, MiniMax, and Google use consistent expandable connection cards that show supported media types, connection state, and whether each service is enabled.
- Model fields are now dropdowns that can discover models available to the current account while also offering common choices, recommendation labels, and manual refresh. A safe common catalog remains available when live discovery is unavailable.
- A saved model that no longer appears in the current catalog remains available as the current configuration instead of being overwritten. Users can also choose Custom Model and enter a newly released provider model name.
- Updating an API key or service address automatically refreshes available models. Saved keys are represented only by their saved state and are never shown again.
- Service switches, preferred services, models, connection details, and advanced job controls all save automatically. The page no longer has a Save button and clearly shows saving, saved, conflict, and retry states.
- Fixed duplicate separators in expanded service cards, descriptions collapsing into vertical text, and narrow-window overflow. Fields and touch targets now remain clear on desktop and mobile widths.

### Model services and network connections

- Model Settings now includes presets for MiniMax, DeepSeek, Kimi, GLM, OpenCode Go, Gemini, OpenRouter, AMD GPU Cloud, Codex OAuth, and Local ONNX, with more recognizable icons for the newly added services.
- Model lists are fetched dynamically from providers whenever possible instead of relying on fixed built-in names. OpenRouter uses catalog metadata to present more accurate choices.
- OpenCode Go automatically selects the appropriate Chat, Responses, or Anthropic Messages connection style for the chosen model, reducing manual protocol decisions.
- Thinking models from Kimi, GLM, DeepSeek, and MiniMax keep context more reliably across multi-step tool work, while aggregating services that do not support private model fields no longer receive incompatible requests.
- Official DeepSeek models continue to enable web search automatically with the newer model-service configuration, without requiring users to recreate existing connections.
- Each model connection now has its own proxy switch, allowing selected services to use the proxy without affecting other model connections.
- Settings now provides one Network Proxy area for a local or remote HTTP proxy, with separate scopes for external Agents, Cyrene search, the in-app browser, and extension downloads.
- Turning off the proxy master switch pauses every scope and per-model proxy choice. Local Cyrene services and loopback traffic always remain direct so a proxy cannot disrupt internal app communication.
- Authentication, quota, and provider errors now produce clearer privacy-safe messages. Cyrene no longer hides a real account or configuration problem by silently switching across incompatible provider families.
- Removed the obsolete Economy mode configuration so the same task is not affected by a hidden behavior tier.

### Composer, context capabilities, and slash commands

- The built-in Cyrene Agent composer now offers per-chat Context Capabilities for MCP servers, skills, tool packages, and Custom Tools. Disabled or unavailable entries are clearly identified.
- Context selections stay within the current conversation and project. Switching Agents or projects does not carry unrelated choices into another chat, and stale capabilities are pruned automatically.
- Typing `/` opens a searchable, keyboard-accessible command menu containing built-in commands, skill commands, and commands contributed by project plugins, with optional arguments entered directly after the command.
- A selected command can be sent without ordinary message text. Skill and plugin commands can activate the context they require at send time while continuing to follow normal permission reviews.
- Project plugins can now contribute slash commands using a fixed instruction or dynamically prepare one from the current conversation. Name conflicts with built-in commands receive stable, recognizable names automatically.
- The composer adds a Reference Media group so image and video attachments can be explicitly used for media generation, with the same add, preview, and remove experience as other attachments.

### Terminals, managed SSH, and sustained output

- Added managed SSH terminal sessions with a selectable remote directory and tmux session. One authentication flow connects, installs the needed shell integration, and attaches to a recoverable remote session.
- Remote terminals report the correct remote working directory, title, connection state, and exit reason. Temporary transport loss can reconnect, while an intentional exit or tmux detach does not trigger an unwanted reconnection.
- The Agent waits until a remote connection is genuinely ready before sending its first command, preventing input from landing in an authentication prompt, startup script, or incomplete environment.
- Bash, Zsh, Fish, PowerShell, and CMD integration is more reliable, with command boundaries, working directory, title, and run state preserved through child shells and tmux.
- Large plain-text streams, colored build logs, and continuously repainting terminal interfaces are handled more smoothly. One noisy terminal is less likely to slow another interactive terminal or the overall Workbench, and Windows continues draining buffered ConPTY output after a command exits so the end of a log is not lost.
- Long terminal history uses continuous searchable segments that preserve order and recovery when retention limits are crossed, multiple viewers are attached, background storage is slow, or the app restarts.
- When the Agent reads a terminal, it can use detected commands and their matching output instead of repeatedly scanning unrelated parts of a very large scrollback.
- When a split terminal is already open beside the conversation, the Agent can identify its visible name, position, and connection state. References such as “the current terminal,” “the left terminal,” or “the right terminal” can resolve directly to the matching session, including an SSH terminal that is not bound to the current chat.
- Installed and portable Electron builds now settle terminal processes more completely during quit, restart, terminal deletion, and session recovery, reducing orphaned processes, stale state, and incorrect recovery on the next launch.
- Windows terminals now recover from temporary background read interruptions instead of treating a live CMD or PowerShell session as exited. Consecutive background terminal creation no longer stops because of invalid system-console state, large pastes and command bursts are delivered completely, slower Windows ARM devices receive enough recovery time during background restarts, and genuine creation failures report their actual cause.

### PowerPoint creation improvements

- PowerPoint slide creation accepts richer semantic descriptions. The Agent can provide titles, body text, bullets, sections, columns, images, and themes while Cyrene generates stable layouts instead of requiring coordinates for every element.
- Live creation now previews work in stages such as background and layout, text, media, and decoration. This is faster while preserving a visible construction process, and an element-by-element mode remains available when explicitly desired.
- Editing switches the foreground PowerPoint slide only when needed, and related changes are applied in a safe grouped order, reducing frequent slide jumps and visible flicker.
- Semantic layout preserves specified images and chooses a media-compatible layout instead of silently dropping them in a text-oriented design. Slide, shape, and edit references stay stable across consecutive operations.
- Direct creation, template composition, live mode, and file mode share the same slide description. File editing remains atomic rather than pretending to be a live construction process.
- PowerPoint failures now expose the actual user-facing reason instead of returning only a generic generation error.

### Search, chat streams, and desktop experience

- Web search adds quick preview and full-content modes. Preview prioritizes a small number of the most relevant pages, while full mode retrieves more content only when needed, preventing one slow page from blocking the entire task.
- After the first useful page arrives, remaining search candidates receive a bounded time to finish. Proxy, search-service, and page-fetch failures move to later candidates sooner while retaining an understandable explanation.
- Chat text, tool calls, and completion states connect more reliably. After a reply has been saved, a late terminal cleanup event or status update cannot revoke it or contaminate the next turn.
- Historical reasoning and tool activity continue to appear as activity cards after reloading a conversation, through control clients, and in split chats, side Agents, and quick views. Empty messages without text, attachments, or meaningful activity are hidden instead of appearing as blank or footer-only assistant messages.
- User-input prompts are deduplicated between live events and page hydration. Stop, reconnect, and background completion are owned by one task state, reducing repeated questions, duplicate completion, and stuck replies.
- Stopping a reply during a network reconnect gap now restores the conversation to an interactive state immediately, so retry, edit, and send actions are no longer disabled by a stale generating state.
- Notifications, message attachments, and background media results remain consistent across several windows and rapid navigation. Slow background storage no longer blocks visible replies or live terminal output.
- HTML previews can now run single-file apps and small games that depend on browser local or session storage while remaining sandboxed. Preview data stays within that preview and cannot access Cyrene's own stored data.
- Removed the old Welcome/Get Started page and its automatic startup entry. Cyrene now opens directly into the unified Workbench, while required first-use model and personality setup remains in the supported onboarding flow.
- Completing first-use setup now creates and opens the first conversation immediately, so users can begin typing instead of landing on an empty page without an active chat.
- Settings further unifies cards, fields, dropdowns, status labels, autosave feedback, keyboard focus, and narrow-window layouts so model, proxy, and media configuration behave consistently.

### Live PowerPoint creation and file editing

- Added live PowerPoint control that can inspect the open presentation, slides, selection, text, shapes, theme, masters, and layouts, allowing the Agent to understand and continue editing the real deck.
- Text, shapes, lines, images, tables, and charts can be created and edited, with control over position, size, styling, stacking, and grouping. Generated native tables and charts remain editable in PowerPoint.
- Slides can be created, duplicated, moved, replaced, and deleted, while existing templates, layouts, and content from other decks can be reused to preserve the presentation's design.
- PowerPoint automatically switches to the slide currently being edited so every change is visible in the foreground. A slide that was originally in the background can still be targeted precisely and is brought forward when its edit begins.
- Live creation now appears strictly page by page and component by component. The background, title, body, media, and other elements arrive in order, and multi-slide work visibly progresses one slide at a time.
- PowerPoint changes run exclusively in sequence, preventing simultaneous operations from overwriting one another or leaving a slide mixed, reordered, or incomplete.
- Component-level changes made by Cyrene are no longer mistaken for external edits. Genuine outside changes are still detected so the Agent cannot continue writing against stale content.
- If a task fails partway through, its completed changes are automatically rolled back, including components placed on the current slide and slides created earlier in the same task, restoring the pre-task state wherever possible.
- New rendering and layout checks identify content outside the slide, accidental overlaps, text overflow, and contrast problems, and allow focused corrections based on the actual before-and-after appearance.
- Supported Cyrene edits can be undone to return quickly to the previous state during live collaboration.
- When PowerPoint is not connected, `.pptx` files can still be edited directly, including notes, masters, layouts, cross-presentation imports, native charts, and native tables, with undoable edits retained.
- Settings now includes PowerPoint service integration and add-in installation. The task pane shows connection and reconnection status, the current slide, revision state, and capability guidance, with Chinese and English interfaces and upgrade notices for outdated add-ins.
- When several presentations are open, the Agent requires an explicit live session selection before editing. An outdated add-in can still provide status and upgrade guidance, but unsafe writes are blocked.

### Models, Codex, and search services

- The model-service list now restores the Cyrene-managed local connection automatically. The existing local Qwen3 Embedding capability is integrated into the unified connection and Knowledge settings flow without requiring a separate address or credential.
- Codex and local model connections can both be removed by the user and then added again from the available services instead of remaining permanently fixed in the model list.
- The Codex sign-in page can download the required Codex CLI runtime automatically and shows progress, timeout, retry, and redownload states, reducing manual first-time setup.
- Codex connections provide clearer recovery paths for expired sign-in, exhausted quota, unavailable models, and missing runtime files, together with more complete model and reasoning-effort choices.
- Model retries and fallbacks remain visible in one durable conversation status, including the current attempt, next target, and final result, instead of being overwritten by later states.
- Retries and fallbacks follow the saved model order with consistent timing. Explicit refusals and unrecoverable conditions stop promptly and show their actual cause.
- The Agent initially loads only the tools relevant to the current need, expanding the full operation surface after a capability is selected. This makes the first response lighter and faster while retaining all existing tool capabilities.
- Added a Search Services Settings page with a master web-search switch and independent enabling, ordering, and configuration for SearXNG, DeepSeek, Tavily, and Brave.
- Search settings save automatically, conceal credentials by default, and support explicit credential removal. If another window changes the same settings, the page offers to reload instead of silently overwriting them.
- When the preferred search provider is unavailable, empty, or unusable, subsequent providers are tried in the user's order, with a clear distinction between no results and every provider failing.

### Agent, chat, and messaging experience

- Agent capabilities are supplied on demand, so large tool packages load only when needed and uninstalled capabilities do not distract from the current task.
- Model switching, retries, and fallbacks remain in the timeline as durable run states and are still visible after reconnecting or reopening the conversation.
- Background runs, remote edits, and chat changes from other windows update list summaries in real time without reloading the active transcript.
- Reconnection resumes from the correct timeline position, preventing text, status updates, and tool results that were already received from appearing twice.
- Conversation cards can be pinned with stable ordering, while board cards use a more compact and consistent layout for status and action menus.
- Tool failures appear as concise error cards instead of large code-styled blocks that interrupt reading.
- Failed project-memory writes show the attempted operation and an actionable cause instead of a vague failure message.
- Global chat, mentions, and background-message delivery preserve their correct order and conversation ownership during rapid consecutive activity.
- Voice-reply run state no longer refreshes on every text fragment, making playback and streamed output steadier.
- Added a background skill-learning switch so users decide whether reusable working methods may be organized automatically in the background.
- Image messages automatically use the configured vision model when the primary model cannot accept images. Missing attachments now stop with a clear result, and chat exports with Chinese or other Unicode filenames download correctly.
- Interrupting a run waits for the active conversation to finish cleanup before updating its visible state. Answering an Agent question and then navigating no longer duplicates the same user answer.

### Terminals, project tools, and desktop interaction

- New terminals inherit the current terminal's working directory, so work can continue inside a subfolder without repeating path changes.
- Bash, Zsh, Fish, PowerShell, and CMD more accurately distinguish commands, prompts, and output and record exit status and elapsed time.
- Terminals add prompt-to-prompt navigation, searchable persistent command history, and more accurate final output that remains available after reconnection.
- Long-running terminal sessions with heavy output are smoother and more reliable during live display, history restoration, and reconnection.
- Project tools remember the last open view and terminal list, restoring the previous workspace when the project is reopened.
- Popovers, context menus, and status markers use more consistent layering, colors, and click behavior across chats, boards, terminals, and project tools.
- The Agent's desktop cursor now uses a rounded triangular design with smoother movement, clicks, and fade-out, while remaining correctly positioned when browser zoom changes.
- Browser and user-action events can contribute to behavior learning within the user's permissions, preserving existing privacy and authorization boundaries.
- Under heavy load, desktop streaming prioritizes the newest frame instead of accumulating stale frames that leave the visible interaction far behind.

### Knowledge, memory, skill learning, and schedules

- Knowledge bases can extract body text from Word `.docx` files, and changed documents are reliably marked for reindexing so stale content is not returned.
- Embedding-coverage status and re-embedding flows are clearer and more reliable when changing models or filling missing vector data.
- Large knowledge listings, file scans, and Zotero updates are more efficient and avoid repeatedly processing unchanged entries.
- Creating, editing, deleting, reviewing history, and resolving conflicts in project memory is more reliable, and a stale page cannot silently overwrite newer content.
- Skill learning can organize reusable tool sequences from completed tasks, with a separate user-controlled switch for automatic background scanning.
- Schedule creation, editing, deletion, notifications, run history, and project ownership are more reliable, including when multiple projects run in parallel.
- Project deletion and archiving use clearer boundaries for chats, memory, schedules, terminals, and plugin data, reducing both leftovers and unintended cleanup.
- Knowledge, files, and memory remain strictly isolated by project: an empty workspace or unknown project is never treated as the default project and cannot accidentally create, read, or write another project's data.

### Performance improvements

- Initial Agent context no longer carries every large tool guide in advance, and later turns reuse unchanged context more effectively, reducing unnecessary waiting and input overhead.
- Conversation lists, summaries, the active transcript, and run state use more precise partial updates. Opening one chat no longer loads every sibling transcript in full.
- Workspace state is prepared when a chat opens and reused by the first Agent turn. Later file scans process only content that was actually created, edited, moved, or deleted.
- Chat streams, tool results, global messages, and background events fan out reliably to several windows. A lagging window requests a precise resync instead of allowing an event queue to grow without limit.
- Live terminal output, screen parsing, and history persistence use bounded incremental work, keeping the interface responsive under heavy output without losing searchable durable history.
- Large knowledge listings and counts, file-change detection, Zotero copies, and re-embedding avoid repeated reads and calculations for unchanged content.
- Remote file synchronization, uploads, and update downloads confirm integrity during transfer instead of rescanning an entire large file after completion.
- Search moves quickly to later candidates when one engine or provider times out, disconnects, or returns empty content, preventing a single failed source from delaying the whole search.
- Data requests in Settings, Knowledge, Schedule, and project details cancel obsolete loads and prioritize the latest event, reducing stalls and visible state jumps during rapid navigation.
- Desktop streaming, the Agent cursor, and browser interaction prioritize the newest state under load, reducing frame backlog, fixed waits, and unnecessary redraws.
- Added a unified performance baseline covering Agents, chats, search, terminals, knowledge, schedules, file processing, and concurrent work to catch meaningful regressions in future releases.

### Refactoring, compatibility, and reliability

- Workbench is reorganized around chat, task, terminal, Settings, Knowledge, Memory, Schedule, and desktop-shell modules, giving navigation, split panes, status, and errors more consistent behavior across pages.
- Chat, project, task, schedule, knowledge, memory, and workspace-change responsibilities are more clearly separated so one feature's loading or failure is less likely to disrupt the entire workspace.
- Existing entry points and workflows for chats, tasks, splits, search, voice, PDFs, terminals, and Settings are preserved, so the refactor does not require users to relearn the application.
- Legacy databases, knowledge indexes, model configurations, shortcuts, chat exports, and project state continue to migrate and load after upgrading instead of being lost when internal structures change.
- Model connections, candidate order, credentials, capability checks, and upgraded legacy settings now follow one set of rules, reducing mismatches between what Settings shows and what runs.
- Extensions, skills, Custom Tools, and project plugins now use more consistent installation, enablement, reload, permission review, and removal lifecycles. Disabling one also stops its related background watchers and resources.
- Live updates for chat messages, run state, tool results, and background notifications use one consistent shape, reducing duplicates and omissions during navigation, reconnection, and multi-window use.
- Refactored desktop actions still operate only on visible, authorized interface elements and wait for cursor and interface animations to finish before continuing.
- WebUI source, built-in application pages, and desktop release packages remain synchronized so installed builds match the features and interface used during development.
- Interrupting, deleting, reconnecting, closing projects, and quitting now settle background runs, terminals, plugins, subscriptions, and temporary resources more reliably, reducing stale state on the next launch.

### Settings, data, updates, and the overall interface

- Settings is reorganized into more focused modules with consistent hierarchy and spacing for cards, headings, descriptions, switches, and error states.
- Service integrations, PowerPoint, the local embedding model, the Codex runtime, search services, and custom plugins now have fuller setup, status, and recovery surfaces.
- More lists and detail views update from live events and cancel older loads superseded by newer requests, reducing flicker, redundant refreshes, and stale-data overwrites.
- Backup and restore now use native system file pickers, with improved density, path presentation, and action feedback.
- App updates show verifiable download progress and check downloaded-file integrity before installation, with clearer failure states.
- Windows releases now include complete workspace file-change watching so conversation change records update correctly in installed Windows builds.
- Chats, tasks, Settings, knowledge, memory, schedules, and project tools use more consistent navigation, shortcuts, split panes, dragging, detached windows, selection states, and empty states.

### Version and release surfaces

- The README, built-in documentation site, application UI, web assets, channel identity, and desktop packages now present `0.9.0-beta1` consistently.
- macOS, Windows x64, Windows ARM64, and Linux continue to receive prerelease packages with the same feature set, plugin catalog, and Workbench interface.



This English edition preserves the release history of the Chinese changelog.
The Chinese edition remains the most detailed record for older releases.

## [0.8.0-beta4] - 2026-08-26

`0.8.0-beta4` brings together every feature and interface change since `0.8.0-beta1`, led by independent image, video, and music generation, reference media and rich media messages, per-chat context capabilities and slash commands, unified proxy controls, and managed remote terminals. It also improves model services, continuous Agent execution, PowerPoint, search, terminal performance, Settings, and desktop startup. This section contains user-visible capabilities and experience changes only.

### Image, video, and music generation

- Added an independent media-generation tool package for creating and editing images and generating videos or music directly from a conversation. Jobs continue in the background without occupying the chat, so users can keep working or navigate elsewhere.
- When a media job finishes, Cyrene wakes the originating conversation and adds the result directly as an image, video, or audio attachment. Repeated notifications do not create duplicate attachments, and a busy conversation waits for a safe delivery opportunity.
- Media jobs support parallel execution, retries, progress checks, timeouts, and file-size limits. After an app interruption or restart, Cyrene can resume checking jobs already submitted to a provider instead of submitting and charging for them again.
- Added OpenAI GPT Image generation and editing, including reference images, masks, and common output formats, together with a GPT Image model catalog and recommended choices.
- Added Seedream image generation with reference images and Seedance text-to-video, image-to-video, and provider-supported reference-video workflows.
- Added MiniMax video and music generation, including both downloadable results and directly returned audio data, with asynchronous result retrieval.
- Added Google Gemini image generation, Gemini Omni generation from image or video references, and Veo video generation. Reference combinations, duration, resolution, and output counts are checked against model capabilities before submission.
- Added support for compatible ComfyUI MCP workflows, including prompt, reference media, mask, aspect ratio, resolution, duration, and custom parameter injection. Advanced ComfyUI settings stay hidden from the normal Settings experience to avoid unnecessary configuration complexity.
- Generation requests can reference images or videos from the current conversation while preserving reference order and purpose. Unsupported media types, combinations, and cross-conversation attachments are rejected with a clear explanation before submission.
- Images, videos, and audio can all be displayed directly as chat messages. Images keep the existing preview experience, videos play inline, audio uses native playback controls, and every result remains available as a normal downloadable attachment.

### Media Settings and model selection

- Added a dedicated Media Generation page in Settings with a clear photo-and-video icon, centralizing service connections, preferred image/video/music services, and background job limits.
- The page uses a user-oriented “connect services → generate in the background → receive attachments” explanation and hides implementation terms related to queues, polling, and internal wakeups.
- OpenAI, Seedream, Seedance, MiniMax, and Google use consistent expandable connection cards that show supported media types, connection state, and whether each service is enabled.
- Model fields are now dropdowns that can discover models available to the current account while also offering common choices, recommendation labels, and manual refresh. A safe common catalog remains available when live discovery is unavailable.
- A saved model that no longer appears in the current catalog remains available as the current configuration instead of being overwritten. Users can also choose Custom Model and enter a newly released provider model name.
- Updating an API key or service address automatically refreshes available models. Saved keys are represented only by their saved state and are never shown again.
- Service switches, preferred services, models, connection details, and advanced job controls all save automatically. The page no longer has a Save button and clearly shows saving, saved, conflict, and retry states.
- Fixed duplicate separators in expanded service cards, descriptions collapsing into vertical text, and narrow-window overflow. Fields and touch targets now remain clear on desktop and mobile widths.

### Model services and network connections

- Model Settings now includes presets for MiniMax, DeepSeek, Kimi, GLM, OpenCode Go, Gemini, OpenRouter, AMD GPU Cloud, Codex OAuth, and Local ONNX, with more recognizable icons for the newly added services.
- Model lists are fetched dynamically from providers whenever possible instead of relying on fixed built-in names. OpenRouter uses catalog metadata to present more accurate choices.
- OpenCode Go automatically selects the appropriate Chat, Responses, or Anthropic Messages connection style for the chosen model, reducing manual protocol decisions.
- Thinking models from Kimi, GLM, DeepSeek, and MiniMax keep context more reliably across multi-step tool work, while aggregating services that do not support private model fields no longer receive incompatible requests.
- Official DeepSeek models continue to enable web search automatically with the newer model-service configuration, without requiring users to recreate existing connections.
- Each model connection now has its own proxy switch, allowing selected services to use the proxy without affecting other model connections.
- Settings now provides one Network Proxy area for a local or remote HTTP proxy, with separate scopes for external Agents, Cyrene search, the in-app browser, and extension downloads.
- Turning off the proxy master switch pauses every scope and per-model proxy choice. Local Cyrene services and loopback traffic always remain direct so a proxy cannot disrupt internal app communication.
- Authentication, quota, and provider errors now produce clearer privacy-safe messages. Cyrene no longer hides a real account or configuration problem by silently switching across incompatible provider families.
- Removed the obsolete Economy mode configuration so the same task is not affected by a hidden behavior tier.

### Composer, context capabilities, and slash commands

- The built-in Cyrene Agent composer now offers per-chat Context Capabilities for MCP servers, skills, tool packages, and Custom Tools. Disabled or unavailable entries are clearly identified.
- Context selections stay within the current conversation and project. Switching Agents or projects does not carry unrelated choices into another chat, and stale capabilities are pruned automatically.
- Typing `/` opens a searchable, keyboard-accessible command menu containing built-in commands, skill commands, and commands contributed by project plugins, with optional arguments entered directly after the command.
- A selected command can be sent without ordinary message text. Skill and plugin commands can activate the context they require at send time while continuing to follow normal permission reviews.
- Project plugins can now contribute slash commands using a fixed instruction or dynamically prepare one from the current conversation. Name conflicts with built-in commands receive stable, recognizable names automatically.
- The composer adds a Reference Media group so image and video attachments can be explicitly used for media generation, with the same add, preview, and remove experience as other attachments.

### Continuous Agent execution and reply reliability

- OpenAI-compatible models now keep understanding and routing separate from continuous tool execution. Complex tasks, follow-ups, and long tool runs retain more stable context while unrelated history no longer has to be repeated in every step.
- Pure conversation returns directly, while real work enters a continuous execution path. Plans, attempts, and raw tool output do not crowd later conversation, but final results, created artifacts, and unresolved items remain available for follow-ups such as “continue” or “change the file you just made.”
- The Agent must explicitly finish a task before the final reply is published, preventing an intermediate explanation or progress note from being mistaken for completion. A missing conclusion receives one self-contained finalization attempt.
- When the Agent needs user input, the answer returns to the execution stage that asked the question. Work resumes directly without repeating intent routing or redoing completed steps.
- Failure, cancellation, retry, process recovery, and unexpected interruption now produce a clear terminal state instead of leaving a chat permanently generating. Retries preserve the original task identity to avoid duplicate user messages and repeated side effects.
- Reused tool-call identifiers, missing thinking segments, and incomplete history are recovered safely, reducing interruptions during long DeepSeek, MiniMax, Kimi, and GLM tool chains.
- During long tasks, wake-ups, and resumed execution, sub-Agents retain the collaboration state, inbox guidance, and execution checkpoints they have already seen in order, appending only later changes to reduce forgotten context, repeated work, and inconsistent decisions. Once finalization begins, they submit the final result without continuing to use work tools.
- Codex OAuth authentication and quota failures now show actionable notices and preserve the selected service instead of silently moving to another model family.
- Internal tool markup, private reasoning, credentials, absolute paths, and sensitive provider details are removed before a final reply reaches the chat, while errors retain enough information to remain useful to users.
- Large tool results and PowerPoint results are stored as recoverable references so long tasks can continue using their outputs without filling the conversation context with entire payloads.
- Agent routing, execution finalization, and project-memory tasks now use stable structured tool protocols. Required tool selection also participates in cache decisions, reducing extra model calls at task completion, prompt-cache invalidation, and incomplete final replies.

### Terminals, managed SSH, and sustained output

- Added managed SSH terminal sessions with a selectable remote directory and tmux session. One authentication flow connects, installs the needed shell integration, and attaches to a recoverable remote session.
- Remote terminals report the correct remote working directory, title, connection state, and exit reason. Temporary transport loss can reconnect, while an intentional exit or tmux detach does not trigger an unwanted reconnection.
- The Agent waits until a remote connection is genuinely ready before sending its first command, preventing input from landing in an authentication prompt, startup script, or incomplete environment.
- Bash, Zsh, Fish, PowerShell, and CMD integration is more reliable, with command boundaries, working directory, title, and run state preserved through child shells and tmux.
- Large plain-text streams, colored build logs, and continuously repainting terminal interfaces are handled more smoothly. One noisy terminal is less likely to slow another interactive terminal or the overall Workbench, and Windows continues draining buffered ConPTY output after a command exits so the end of a log is not lost.
- Long terminal history uses continuous searchable segments that preserve order and recovery when retention limits are crossed, multiple viewers are attached, background storage is slow, or the app restarts.
- When the Agent reads a terminal, it can use detected commands and their matching output instead of repeatedly scanning unrelated parts of a very large scrollback.
- When a split terminal is already open beside the conversation, the Agent can identify its visible name, position, and connection state. References such as “the current terminal,” “the left terminal,” or “the right terminal” can resolve directly to the matching session, including an SSH terminal that is not bound to the current chat.
- Installed and portable Electron builds now settle terminal processes more completely during quit, restart, terminal deletion, and session recovery, reducing orphaned processes, stale state, and incorrect recovery on the next launch.
- Windows terminals now recover from temporary background read interruptions instead of treating a live CMD or PowerShell session as exited. Consecutive background terminal creation no longer stops because of invalid system-console state, large pastes and command bursts are delivered completely, slower Windows ARM devices receive enough recovery time during background restarts, and genuine creation failures report their actual cause.
- The Windows development desktop app now starts reliably from the repository virtual environment and correct working directory. Terminal connection, reconnection, and restart no longer steal the current input focus automatically.

### PowerPoint creation improvements

- PowerPoint slide creation accepts richer semantic descriptions. The Agent can provide titles, body text, bullets, sections, columns, images, and themes while Cyrene generates stable layouts instead of requiring coordinates for every element.
- Live creation now previews work in stages such as background and layout, text, media, and decoration. This is faster while preserving a visible construction process, and an element-by-element mode remains available when explicitly desired.
- Editing switches the foreground PowerPoint slide only when needed, and related changes are applied in a safe grouped order, reducing frequent slide jumps and visible flicker.
- Semantic layout preserves specified images and chooses a media-compatible layout instead of silently dropping them in a text-oriented design. Slide, shape, and edit references stay stable across consecutive operations.
- Direct creation, template composition, live mode, and file mode share the same slide description. File editing remains atomic rather than pretending to be a live construction process.
- PowerPoint failures now expose the actual user-facing reason instead of returning only a generic generation error.

### Search, chat streams, and desktop experience

- Web search adds quick preview and full-content modes. Preview prioritizes a small number of the most relevant pages, while full mode retrieves more content only when needed, preventing one slow page from blocking the entire task.
- After the first useful page arrives, remaining search candidates receive a bounded time to finish. Proxy, search-service, and page-fetch failures move to later candidates sooner while retaining an understandable explanation.
- Chat text, tool calls, and completion states connect more reliably. After a reply has been saved, a late terminal cleanup event or status update cannot revoke it or contaminate the next turn.
- Historical reasoning and tool activity continue to appear as activity cards after reloading a conversation, through control clients, and in split chats, side Agents, and quick views. Empty messages without text, attachments, or meaningful activity are hidden instead of appearing as blank or footer-only assistant messages.
- User-input prompts are deduplicated between live events and page hydration. Stop, reconnect, and background completion are owned by one task state, reducing repeated questions, duplicate completion, and stuck replies.
- Stopping a reply during a network reconnect gap now restores the conversation to an interactive state immediately, so retry, edit, and send actions are no longer disabled by a stale generating state.
- Notifications, message attachments, and background media results remain consistent across several windows and rapid navigation. Slow background storage no longer blocks visible replies or live terminal output.
- HTML previews can now run single-file apps and small games that depend on browser local or session storage while remaining sandboxed. Preview data stays within that preview and cannot access Cyrene's own stored data.
- Removed the old Welcome/Get Started page and its automatic startup entry. Cyrene now opens directly into the unified Workbench, while required first-use model and personality setup remains in the supported onboarding flow.
- Completing first-use setup now creates and opens the first conversation immediately, so users can begin typing instead of landing on an empty page without an active chat.
- Settings further unifies cards, fields, dropdowns, status labels, autosave feedback, keyboard focus, and narrow-window layouts so model, proxy, and media configuration behave consistently.
- Running reasoning and tool traces now use a one-way shimmer to make the active step and overall running state easier to recognize, while respecting the system reduced-motion preference.
- Current version presentation across the README, application, web assets, and desktop packages is unified as `0.8.0-beta4`.

## [0.8.0-beta1] - 2026-08-24

`0.8.0-beta1` brings together every feature and interface change since `0.7.13`, led by live PowerPoint creation, project plugins, a local embedding model, configurable search services, and a more complete Codex experience, alongside broad improvements to Agents, chats, terminals, knowledge, memory, schedules, Settings, and desktop interaction. This section contains user-visible capabilities and experience changes only.

### Live PowerPoint creation and file editing

- Added live PowerPoint control that can inspect the open presentation, slides, selection, text, shapes, theme, masters, and layouts, allowing the Agent to understand and continue editing the real deck.
- Text, shapes, lines, images, tables, and charts can be created and edited, with control over position, size, styling, stacking, and grouping. Generated native tables and charts remain editable in PowerPoint.
- Slides can be created, duplicated, moved, replaced, and deleted, while existing templates, layouts, and content from other decks can be reused to preserve the presentation's design.
- PowerPoint automatically switches to the slide currently being edited so every change is visible in the foreground. A slide that was originally in the background can still be targeted precisely and is brought forward when its edit begins.
- Live creation now appears strictly page by page and component by component. The background, title, body, media, and other elements arrive in order, and multi-slide work visibly progresses one slide at a time.
- PowerPoint changes run exclusively in sequence, preventing simultaneous operations from overwriting one another or leaving a slide mixed, reordered, or incomplete.
- Component-level changes made by Cyrene are no longer mistaken for external edits. Genuine outside changes are still detected so the Agent cannot continue writing against stale content.
- If a task fails partway through, its completed changes are automatically rolled back, including components placed on the current slide and slides created earlier in the same task, restoring the pre-task state wherever possible.
- New rendering and layout checks identify content outside the slide, accidental overlaps, text overflow, and contrast problems, and allow focused corrections based on the actual before-and-after appearance.
- Supported Cyrene edits can be undone to return quickly to the previous state during live collaboration.
- When PowerPoint is not connected, `.pptx` files can still be edited directly, including notes, masters, layouts, cross-presentation imports, native charts, and native tables, with undoable edits retained.
- Settings now includes PowerPoint service integration and add-in installation. The task pane shows connection and reconnection status, the current slide, revision state, and capability guidance, with Chinese and English interfaces and upgrade notices for outdated add-ins.
- When several presentations are open, the Agent requires an explicit live session selection before editing. An outdated add-in can still provide status and upgrade guidance, but unsafe writes are blocked.

### Project plugins and extension management

- Added trusted local project plugins, managed separately from Custom Tools and the Extension Center, so individual projects can have dedicated tools and work surfaces.
- A new Custom Plugins Settings page installs plugins from a local folder, searches and reloads them, and enables or disables each plugin independently for each project.
- Enabled plugins appear under Tools in the current project's sidebar without appearing in projects where they are not enabled.
- Plugin views support split panes, fullscreen, detached windows, and restoration like built-in workspaces, and can be arranged alongside chats, files, and terminals.
- Plugin removal can preserve data and logs or remove everything after explicit confirmation, reducing the chance of accidental work-data loss.
- Project plugins can contribute additional chat models that become selectable alongside configured models in the relevant project.
- The Agent can create project plugins on demand through a complete guided flow covering starter structure, checks, installation, enabling, reloading, calls, logs, and removal.
- The Extension Center can install skills from a local path, and skill management is consolidated there instead of being duplicated in a separate page.

### Models, Codex, and search services

- The model-service list now restores the Cyrene-managed local connection automatically. The existing local Qwen3 Embedding capability is integrated into the unified connection and Knowledge settings flow without requiring a separate address or credential.
- Codex and local model connections can both be removed by the user and then added again from the available services instead of remaining permanently fixed in the model list.
- The Codex sign-in page can download the required Codex CLI runtime automatically and shows progress, timeout, retry, and redownload states, reducing manual first-time setup.
- Codex connections provide clearer recovery paths for expired sign-in, exhausted quota, unavailable models, and missing runtime files, together with more complete model and reasoning-effort choices.
- Model retries and fallbacks remain visible in one durable conversation status, including the current attempt, next target, and final result, instead of being overwritten by later states.
- Retries and fallbacks follow the saved model order with consistent timing. Explicit refusals and unrecoverable conditions stop promptly and show their actual cause.
- The Agent initially loads only the tools relevant to the current need, expanding the full operation surface after a capability is selected. This makes the first response lighter and faster while retaining all existing tool capabilities.
- Added a Search Services Settings page with a master web-search switch and independent enabling, ordering, and configuration for SearXNG, DeepSeek, Tavily, and Brave.
- Search settings save automatically, conceal credentials by default, and support explicit credential removal. If another window changes the same settings, the page offers to reload instead of silently overwriting them.
- When the preferred search provider is unavailable, empty, or unusable, subsequent providers are tried in the user's order, with a clear distinction between no results and every provider failing.

### Agent, chat, and messaging experience

- Agent capabilities are supplied on demand, so large tool packages load only when needed and uninstalled capabilities do not distract from the current task.
- Model switching, retries, and fallbacks remain in the timeline as durable run states and are still visible after reconnecting or reopening the conversation.
- Background runs, remote edits, and chat changes from other windows update list summaries in real time without reloading the active transcript.
- Reconnection resumes from the correct timeline position, preventing text, status updates, and tool results that were already received from appearing twice.
- Conversation cards can be pinned with stable ordering, while board cards use a more compact and consistent layout for status and action menus.
- Tool failures appear as concise error cards instead of large code-styled blocks that interrupt reading.
- Failed project-memory writes show the attempted operation and an actionable cause instead of a vague failure message.
- Global chat, mentions, and background-message delivery preserve their correct order and conversation ownership during rapid consecutive activity.
- Voice-reply run state no longer refreshes on every text fragment, making playback and streamed output steadier.
- Added a background skill-learning switch so users decide whether reusable working methods may be organized automatically in the background.
- Image messages automatically use the configured vision model when the primary model cannot accept images. Missing attachments now stop with a clear result, and chat exports with Chinese or other Unicode filenames download correctly.
- Interrupting a run waits for the active conversation to finish cleanup before updating its visible state. Answering an Agent question and then navigating no longer duplicates the same user answer.

### Terminals, project tools, and desktop interaction

- New terminals inherit the current terminal's working directory, so work can continue inside a subfolder without repeating path changes.
- Bash, Zsh, Fish, PowerShell, and CMD more accurately distinguish commands, prompts, and output and record exit status and elapsed time.
- Terminals add prompt-to-prompt navigation, searchable persistent command history, and more accurate final output that remains available after reconnection.
- Long-running terminal sessions with heavy output are smoother and more reliable during live display, history restoration, and reconnection.
- Project tools remember the last open view and terminal list, restoring the previous workspace when the project is reopened.
- Popovers, context menus, and status markers use more consistent layering, colors, and click behavior across chats, boards, terminals, and project tools.
- The Agent's desktop cursor now uses a rounded triangular design with smoother movement, clicks, and fade-out, while remaining correctly positioned when browser zoom changes.
- Browser and user-action events can contribute to behavior learning within the user's permissions, preserving existing privacy and authorization boundaries.
- Under heavy load, desktop streaming prioritizes the newest frame instead of accumulating stale frames that leave the visible interaction far behind.

### Knowledge, memory, skill learning, and schedules

- Knowledge bases can extract body text from Word `.docx` files, and changed documents are reliably marked for reindexing so stale content is not returned.
- Embedding-coverage status and re-embedding flows are clearer and more reliable when changing models or filling missing vector data.
- Large knowledge listings, file scans, and Zotero updates are more efficient and avoid repeatedly processing unchanged entries.
- Creating, editing, deleting, reviewing history, and resolving conflicts in project memory is more reliable, and a stale page cannot silently overwrite newer content.
- Skill learning can organize reusable tool sequences from completed tasks, with a separate user-controlled switch for automatic background scanning.
- Schedule creation, editing, deletion, notifications, run history, and project ownership are more reliable, including when multiple projects run in parallel.
- Project deletion and archiving use clearer boundaries for chats, memory, schedules, terminals, and plugin data, reducing both leftovers and unintended cleanup.
- Knowledge, files, and memory remain strictly isolated by project: an empty workspace or unknown project is never treated as the default project and cannot accidentally create, read, or write another project's data.

### Performance improvements

- Initial Agent context no longer carries every large tool guide in advance, and later turns reuse unchanged context more effectively, reducing unnecessary waiting and input overhead.
- Conversation lists, summaries, the active transcript, and run state use more precise partial updates. Opening one chat no longer loads every sibling transcript in full.
- Workspace state is prepared when a chat opens and reused by the first Agent turn. Later file scans process only content that was actually created, edited, moved, or deleted.
- Chat streams, tool results, global messages, and background events fan out reliably to several windows. A lagging window requests a precise resync instead of allowing an event queue to grow without limit.
- Live terminal output, screen parsing, and history persistence use bounded incremental work, keeping the interface responsive under heavy output without losing searchable durable history.
- Large knowledge listings and counts, file-change detection, Zotero copies, and re-embedding avoid repeated reads and calculations for unchanged content.
- Remote file synchronization, uploads, and update downloads confirm integrity during transfer instead of rescanning an entire large file after completion.
- Search moves quickly to later candidates when one engine or provider times out, disconnects, or returns empty content, preventing a single failed source from delaying the whole search.
- Data requests in Settings, Knowledge, Schedule, and project details cancel obsolete loads and prioritize the latest event, reducing stalls and visible state jumps during rapid navigation.
- Desktop streaming, the Agent cursor, and browser interaction prioritize the newest state under load, reducing frame backlog, fixed waits, and unnecessary redraws.
- Added a unified performance baseline covering Agents, chats, search, terminals, knowledge, schedules, file processing, and concurrent work to catch meaningful regressions in future releases.

### Refactoring, compatibility, and reliability

- Workbench is reorganized around chat, task, terminal, Settings, Knowledge, Memory, Schedule, and desktop-shell modules, giving navigation, split panes, status, and errors more consistent behavior across pages.
- Chat, project, task, schedule, knowledge, memory, and workspace-change responsibilities are more clearly separated so one feature's loading or failure is less likely to disrupt the entire workspace.
- Existing entry points and workflows for chats, tasks, splits, search, voice, PDFs, terminals, and Settings are preserved, so the refactor does not require users to relearn the application.
- Legacy databases, knowledge indexes, model configurations, shortcuts, chat exports, and project state continue to migrate and load after upgrading instead of being lost when internal structures change.
- Model connections, candidate order, credentials, capability checks, and upgraded legacy settings now follow one set of rules, reducing mismatches between what Settings shows and what runs.
- Extensions, skills, Custom Tools, and project plugins now use more consistent installation, enablement, reload, permission review, and removal lifecycles. Disabling one also stops its related background watchers and resources.
- Live updates for chat messages, run state, tool results, and background notifications use one consistent shape, reducing duplicates and omissions during navigation, reconnection, and multi-window use.
- Refactored desktop actions still operate only on visible, authorized interface elements and wait for cursor and interface animations to finish before continuing.
- WebUI source, built-in application pages, and desktop release packages remain synchronized so installed builds match the features and interface used during development.
- Interrupting, deleting, reconnecting, closing projects, and quitting now settle background runs, terminals, plugins, subscriptions, and temporary resources more reliably, reducing stale state on the next launch.

### Settings, data, updates, and the overall interface

- Settings is reorganized into more focused modules with consistent hierarchy and spacing for cards, headings, descriptions, switches, and error states.
- Service integrations, PowerPoint, the local embedding model, the Codex runtime, search services, and custom plugins now have fuller setup, status, and recovery surfaces.
- More lists and detail views update from live events and cancel older loads superseded by newer requests, reducing flicker, redundant refreshes, and stale-data overwrites.
- Backup and restore now use native system file pickers, with improved density, path presentation, and action feedback.
- App updates show verifiable download progress and check downloaded-file integrity before installation, with clearer failure states.
- Windows releases now include complete workspace file-change watching so conversation change records update correctly in installed Windows builds.
- Chats, tasks, Settings, knowledge, memory, schedules, and project tools use more consistent navigation, shortcuts, split panes, dragging, detached windows, selection states, and empty states.
- Version presentation across the README, website, application, and release packages is unified as `0.8.0-beta1`.

## [0.7.13] - 2026-08-22

`0.7.13` brings together every feature and interface change since `0.7.12`, led by faster long conversations, large workspaces, and continuous Agent runs, together with improved terminal continuation, model connectivity, and message presentation. This section contains user-visible capabilities and experience changes only.

### Features and interface changes

- Chat lists, chat details, message appends, and run-state saves are substantially faster. Projects with long histories or many conversations feel smoother when opening, sending, reconnecting, and completing replies.
- Context reporting, token estimation, and automatic compaction checks are faster for long conversations while preserving the existing counts, context boundaries, and compaction behavior.
- Conversation, project, behavior-learning, and skill context is prepared more efficiently before each Agent turn, with one consistent conversation scope used throughout the turn.
- File-change tracking in large workspaces reuses the latest snapshot and refreshes only files that actually changed. Created, edited, replaced, moved, and deleted files still appear accurately in conversation changes.
- Conversation history and file-change history are more reliable under frequent saves, long-running use, and app restarts, with faster lookup and recovery as history grows.
- Reconnection and event replay are more stable for very long streamed replies, while accumulated run history remains bounded to reduce slowdowns during extended use.
- When a background terminal exits, the Agent receives a clear continuation notice in the original conversation and reads the latest terminal state before resuming. Terminal titles, notes, and project ownership are retained correctly.
- Official DeepSeek and MiniMax connections consistently use the correct versioned endpoint. Initial setup, connection tests, model discovery, and real conversations now follow the same connection rules so an incorrect fallback cannot hide the real issue.
- Model connections and primary, vision, and secondary routes now follow the exact order saved in Settings for conversations, retries, fallbacks, and task runs. Credentials remain isolated between services, and upgraded legacy settings are cleaned up so the selected model matches the model actually used.
- Image-preview bubbles in user messages keep a compact width and align correctly to the right instead of stretching across a wide message lane, while still adapting to narrow windows.
- Workbench frontend and conversation services have been reorganized without changing the existing entry points or workflows for chats, tasks, split panes, search, PDF, voice, and Settings, providing a more stable foundation for future updates.

## [0.7.12] - 2026-08-21

`0.7.12` brings together every feature and interface change since `0.7.11`, led by shared persistent terminals, a unified Work rail and mixed board, global browser and download management, and more reliable task, schedule, and split-pane workflows. This section contains user-visible capabilities and experience changes only.

### Shared persistent terminals and project tools

- Workbench adds shared persistent terminals. Users and the Agent can view and operate the same terminal, and active sessions can be reattached after switching conversations, refreshing the interface, or reopening the app.
- The Agent can create, type into, read, show, interrupt, and delete terminals. The former Claude Code shortcut is replaced by a general Terminal entry, so command-line, Git, and coding work are no longer tied to one external tool.
- Terminals can open as workspace splits with the same selection, dragging, resizing, and restoration patterns as conversations and files. The terminal list supports creation, search, pinning, renaming, deletion, and live process state.
- Files and Terminal are grouped under Project tools in the rail. Expanding either promotes it to the full rail content area, keeping search, directory browsing, and long terminal lists clear and usable.
- File navigation moves the current directory and Back action into the header. The project root shows a folder and project name; child folders use the same position for Back and the current path.
- Rail search becomes a unified project search that finds chats, tasks, files, and terminals together and groups the results by type.
- Terminal input marked as sensitive is not stored in plain text in conversation or tool history, and common password expressions are hidden from related review information.

### Work rail, mixed board, and task workspaces

- Primary navigation is organized as Schedule, Board, Work, Knowledge, and Memory. Work uses one shared rail that switches directly between chats and tasks, with task rows matching chat density, status, and selection feedback.
- Board becomes a mixed work board for both tasks and conversations. Tasks follow their real status by default while retaining a manual placement until that status changes; conversations can be arranged freely.
- Board adds chat-and-task search alongside Sort and New. Column counts and empty states update with the filtered results.
- Task cards gain Pin, Unpin, and Rename and now share the same background, menus, icons, spacing, and feedback as conversation cards. Pinned state and custom ordering persist.
- Tasks can open in a full workspace or in left, right, top, and bottom splits just like conversations, including move, replace, close, resize, detach, and merge-back flows.
- A resizable Task panel returns for single-task workspaces, while split tasks can open their own floating details. Titles, collapsing, cards, and minimum widths now match the conversation side panel.
- Horizontal chat and task switching is more stable: one trackpad swipe no longer skips multiple sessions because of momentum, and scrolled task content no longer paints above the floating header edge.

### Browser pages, downloads, and webpage interaction

- The top bar adds a global browser-page manager with site icons for pages opened by every project. Its expanded view groups pages by project and can activate, reload, mute, unmute, or close them.
- Browser pages can be pinned to or removed from the top bar and restored accurately even when their conversation is outside the recent-session list. Pinned resources use each site's real favicon.
- A global download center shows filename, progress, transferred and total size, and source page, with Pause, Resume, and Cancel controls.
- Webpage context menus add Back, Forward, Reload, link copying, opening links in a new tab, saving images or media, text editing, and spelling actions.
- New-window requests are handled as normal tabs or separate popups according to the page's intent. Pointer-lock requests show the requesting source and risk explanation and require an explicit Allow or Block decision.
- The browser tab picker removes extra shadow and scrollbar chrome while keeping scrolling and keyboard interaction, with matching styling in split and maximized browser views.

### Schedules, task execution, and result continuity

- Creating or editing a scheduled task now offers Run Agent task or Send message. Message mode delivers the entered text unchanged at the scheduled time without starting an Agent run.
- Scheduled tasks remember their originating conversation and project. Results, failure notices, and notifications return to the correct original chat, while Schedule history and other channels show the same user-visible result.
- The Agent can edit scheduled tasks, including their content, action type, timing, time zone, and permission. The next run updates with the revised schedule.
- Conversation runs, task runs, and run-until-pass mode now share consistent ownership, stop, and recovery behavior. Repeated actions cannot start overlapping runs, and pause, cancel, failure, and reopened states are more dependable.
- If the originating conversation is already running, a scheduled task waits for an appropriate time to continue instead of interleaving with or replacing the active response.

### Interface and experience refinements

- Model Services now includes an OpenAI Codex OAuth sign-in connection automatically. Upgrading keeps existing models, routes, and any Codex connection already in place without adding a duplicate.
- DeepSeek connections honor the saved address first and can fall back to the more reliable versioned address when needed, with older configurations migrated automatically. Model connection tests use the selected model's actual connection path.
- Conversation execution summaries now give application tools a clear action phrase, such as “Used Cyrene application tools,” matching the wording used for reading, search, and browser activity.
- Older workspaces upgrade more reliably: an interrupted or failed migration no longer leaves a half-finished state, a later launch can recover or retry safely, and user-owned files and folders with matching names remain untouched.
- Once an update package is downloaded and verified, the About page progress reliably reaches 100% instead of appearing slightly incomplete because of a late final progress event.
- Files that cannot be previewed inside Cyrene now explain that they can still be opened with a compatible application, replacing a dead-end unsupported state.

## [0.7.11] - 2026-08-19

`0.7.11` brings together every feature and interface change since `0.7.10`, with major improvements to spoken replies, skill learning, usage analytics, guided tours, model settings, and the speed and clarity of Settings. This section contains user-visible capabilities and experience changes only.

### Spoken replies and conversation export

- Spoken replies now support MiniMax cloud speech. Voice Settings can select MiniMax Speech 2.8 Turbo or Speech 2.8 HD while continuing to support local Kokoro and ZipVoice models.
- A new Automatic option prefers MiniMax when a configured MiniMax model service is available, then falls back to a ready local voice if the cloud service is temporarily unavailable so playback can continue.
- Voice Settings clearly show the speech model actually in use, its provider, readiness, and the MiniMax system voice. When cloud speech is selected, the interface explains that reply text is sent to MiniMax and billed under that account.
- Local reference voices, voice profiles, and custom-voice controls appear and apply only to local speech models. MiniMax instead shows its cloud voice information, removing controls that do not affect the selected provider.
- Automatic-reading availability now considers both local models and the MiniMax connection. Long replies use more continuous grouping with cloud speech to reduce pauses caused by overly frequent requests.
- Conversation export has been reorganized with a clear selected-session count, session update dates, select-all state, a dedicated Markdown / JSON format selector, and an icon-labeled export action.
- The export layout remains readable in narrow windows and long lists, keeping selection, format, and the primary action from crowding one another.

### Skill learning, conversations, and Workbench

- Skill Learning is now a unified list-and-detail workspace. Candidate skills, learned skills, and tool-call rounds use consistent cards, status chips, counts, and selection feedback for easier navigation.
- Candidate skills can open a complete detail view showing purpose, occurrence count, parameter count, risk, the user's decision, linked skill, related conversation rounds, the recommended next step, and the reusable workflow before choosing Learn now, Learn on third, or Ignore.
- Tool-call round details now show the topic, learning state, every tool and parameter, success state, the Agent answer, screenshots, and file results. Long parameters, complete step lists, trigger examples, and file lists are no longer prematurely shortened.
- Learned-skill details consolidate status, type, usage count, trigger examples, and steps. Delete moves to the detail header, while errors and action results remain visible at the bottom of the detail panel.
- The conversation composer grows naturally with its contents and reserves the correct amount of space in the main conversation, split conversations, and detached windows, so multiline drafts no longer cover the latest message.
- Draft retention is more reliable without making continuous typing feel heavy. Current text is preserved when switching conversations, losing window focus, hiding the page, or recovering from a failed send.
- Dragging a detached conversation back to the main window now shows a clear “Release to merge back into the main window” cue, making the merge action easier to predict.
- Knowledge, Schedule, Memory, and the main module area now share a restrained entry transition while retaining their page state, making navigation feel more continuous.

### Usage, budgets, and provider quotas

- The current Usage period is now the natural calendar month and is presented separately from the configurable budget cycle, preventing analytics dates from being confused with budget-control dates.
- A new daily trend chart shows tokens, requests, and cost for every day in the current month. Legends, axes, tooltips, and colors remain legible in both light and dark themes.
- The monthly overview adds average tokens per request, maximum tokens in one request, average cost per request, highest single-request cost, peak usage date, and peak request-volume date, alongside totals and per-model details.
- Budget limit, budget-used percentage, and progress are grouped into a dedicated budget overview instead of being mixed into usage metrics, giving analytics and budget control clearer visual hierarchy.
- Provider balance and quota cards now appear only for fully configured services that can report account data. Disconnected Codex no longer occupies an empty card, and unrelated MiniMax video quota is omitted from the model-usage view.
- DeepSeek, MiniMax, and Codex balance or quota data are refreshed when the page opens, and the empty state now describes every supported provider instead of naming only a subset.

### Tour Center and accessibility

- Tour Center adds overall completion progress with completed and total guide counts plus a percentage bar. Completing or resetting a guide updates it immediately.
- Tour details have been reorganized around title, description, estimated time, step count, completion state, and the start action. Steps use an ordered list, and completed guides can be reset in the same area.
- Mobile and narrow layouts gain a module-grouped guide picker. The detail, action, and guide-list areas adapt independently to available height instead of relying on a wide two-column layout.
- The tour dialog adds modal semantics, an accessible close label, current-guide selection state, and screen-reader information for progress, improving keyboard and assistive-technology use.

### Model settings, Agent control, and Settings UI

- Within authorization and risk-confirmation boundaries, the Agent can now inspect model connections, profiles, and routes and assist with model credentials and OpenAI sign-in. Model Settings is no longer an opaque area of the interface.
- Model API keys use a write-only interaction: the Agent can enter or replace a key when requested but cannot read a saved value from the interface. These actions are presented as high risk and sensitive values remain hidden in records.
- Model name, model ID, context limit, pricing, connection URL, protocol, and credential fields now have explicit accessible names for more reliable semantic and keyboard control.
- Settings navigation and model-provider marks use crisp, consistent inline icons. Gemini, DeepSeek, MiniMax, Ollama, and other providers render more reliably across installations with more consistent size and color.
- The Data page starts preparing storage usage when Settings opens. Returning to Data or reopening the interface can show the most recent valid result immediately while it refreshes, and a temporary refresh failure no longer clears useful information.
- Rapid Settings tab changes no longer repeat the same storage scan, substantially reducing Data-page waiting and visual flicker.

## [0.7.10] - 2026-08-19

`0.7.10` brings together every feature and interface change since `0.7.9`, including all four beta releases and final stabilization work. This section describes user-visible capabilities and experience changes only; the original beta notes remain below.

### Model services, routing, and usage

- Model Settings is split into complete Model Services and Model Configuration workspaces: one manages connections, authentication, and profiles, while the other assigns default, fallback, vision, and embedding roles.
- Primary, fallback, vision, and embedding models can have independent ordered candidates, so Cyrene can continue with the next configured model without repeatedly changing one global selection.
- Model profiles can define their own name, capabilities, context size, reasoning effort, concurrency, and input, output, and cache pricing.
- OpenAI Compatible, OpenAI, Anthropic, Gemini, DeepSeek, MiniMax, Ollama, Codex account models, and local models share one configuration experience while retaining their provider-specific options.
- Custom connections can explicitly choose OpenAI, OpenAI Responses, Anthropic, or Gemini compatibility instead of forcing different services through one request format.
- Model Services adds provider brand icons, connection state, model counts, search, filtering, and clearer messages for connection tests, discovery, timeouts, rejection, and unavailable services.
- Model configuration now saves automatically. Rapid edits and deletes are coalesced in order, failed saves preserve the pending work, and a visible Retry action prevents temporary network errors from losing changes.
- Concurrent edits from another window prompt a reload of the latest configuration. Delete actions remain available through a mouse- and keyboard-accessible menu to reduce accidental removal.
- Local models restore their complete type, name, description, runtime state, download progress, retry, and delete actions in a simpler flat list.
- DeepSeek and MiniMax are available as ready-to-configure services. Configured accounts using official provider endpoints can show DeepSeek balance or MiniMax interval and weekly quotas with reset times; existing data stays visible while it refreshes in the background.
- Usage now compares the last four weeks with the current billing period, including requests, input/output tokens, total and average cost, budget use, and per-model cards.
- Conversation model choices react to configuration changes, while names, capabilities, and context limits are more accurate. DeepSeek versioned endpoints, web search, tool calls, and empty reasoning fragments are handled more reliably.
- Switching models refreshes conversation context use and limits immediately, and an empty chat also shows the selected model's capacity and automatic-compression threshold.
- MiniMax reasoning is separated from the final answer, legacy reasoning tags no longer leak into visible replies, continued tool calls preserve the preceding reasoning correctly, and an authentication failure is no longer hidden by a later connection error.

### Custom tools and Agent capabilities

- Added fully file-based custom tools. Users can create individual tools or multi-tool packages in the system user-data directory, with the same location rules for installed and portable editions.
- Custom tools behave like Cyrene's built-in tools and inherit the current Agent round's context, permissions, confirmations, timeouts, progress, and result presentation.
- The Agent can create, modify, or delete custom tool files with its existing read, write, edit, search, and command capabilities; there is no separate publishing screen or protocol.
- Custom tools are discovered and hot-reloaded automatically after files are added, edited, renamed, or removed, while older conversations cannot invoke a changed or deleted implementation.
- Every custom tool package has an independent switch. Disabled packages disappear from Agent discovery and do not run code merely to populate Settings; enabling a package loads its latest files.
- A uniquely named custom tool can replace a built-in tool while the original system tool remains explicitly available. Names in different packages remain isolated and never take over MCP or integration tools.
- Custom tools are fully trusted local capabilities with the same system access as Cyrene. Cyrene does not sandbox them, install their dependencies, review their code, or add another publishing confirmation.
- Large tool results are retained in full and can be read again on demand, reducing context pressure without losing the original output needed by later steps.

### Workbench, conversations, and multi-window workflows

- Chat, Tasks, Knowledge, Schedule, Memory, and Settings now share the same floating sidebar, module Dock, account entry, and collapsed state, so switching modules no longer feels like changing layouts.
- Project selection is centralized in the top Cyrene entry. The chat navigator uses clearer grouped and flat rows with recent-chat overview, Show all, group expand/collapse, drag operations, and existing menus.
- Sidebars now share width, color, radius, shadow, header geometry, and the bottom Dock. Expanded and collapsed motion is consistent, and the collapsed rail still supports module switching and account access.
- The account entry keeps personal information available everywhere and shows quota or budget state when available, with direct Settings and Profile access from every major module.
- Chats, files, Browser, Maps, Changes, and side Agents can still form split layouts. A content card can now be dragged into a separate desktop window and returned to the original window later.
- File drops can choose a clear left or right position. Split cards support swap, replace, close, and restore with clearer drag previews, return targets, and edge-placement feedback.
- Consecutive thinking, command, permission, search, file, browser, subagent, and tool activity is grouped into expandable execution summaries with running/completed state and duration.
- Code blocks add Copy and Open in editor actions. Selected answer text can be sent directly to “Ask in sidebar” without manually copying it into another conversation.
- Multi-line selection actions follow the complete selection and appear below it, while a single tilde used in a numeric range is no longer misread as strikethrough.
- When a chat or task is waiting for the user's answer, its composer is temporarily disabled to prevent an unrelated message from being sent first.
- Conversation model state, context usage, errors, and budget notices update live. Background completions update only their own chat and no longer replace the currently viewed session or leak notices into another chat.
- Questions, attachments, tool calls, reasoning, and final replies retain their real order when saved and reopened, keeping the restored execution timeline consistent with the live run.

### External Agents, desktop control, and runtime components

- Codex model and OCR runtime components now download on first use. Settings exposes download, verification, failure, and retry state, while installers no longer bundle unnecessary large runtimes.
- External coding Agent installation, startup, connection, recovery, and failure guidance are more reliable. Pi ACP can discover common Node environments and keeps model-specific configuration and login state separate.
- External Agents no longer stop unexpectedly when local extensions or runtime discovery changes, and dependency, login, protocol, model, and recovery problems provide clearer next steps.
- Desktop semantic snapshots can find controls by role, name, and text. When semantic information is unavailable, control falls back to visual operation instead of repeatedly attempting an invalid action.
- The Agent pointer transfers correctly among Browser, desktop apps, and Cyrene, and fades after pointer activity ends instead of leaving an old target visible throughout a run.
- macOS app control discovers windows much faster and recognizes minimized, cross-desktop, and changed windows more accurately. Multiple same-sized Safari windows can also be matched to the correct target.

### Knowledge, memory, search, and data reliability

- Documents, images, and other chat uploads are automatically registered in the current project Knowledge base with content deduplication, making them available to later questions.
- Long-term project memory is more concise and keeps goals, stable conclusions, important habits, explicit requirements, and personal information instead of code-level implementation notes or temporary steps.
- Backup restore places conversations, plans, personality, project data, and workspace state back in the correct locations, reducing loss or mismatch after migration.
- Web search avoids repeated internal decisions and page opens, and fetched source content flows directly into the answer. Chinese pages without an explicit character encoding now decode correctly.
- An already available local OCR runtime is used immediately rather than downloaded again, while model and runtime readiness can still be inspected and retried independently.
- A newly downloaded OCR runtime is verified before activation, and an unusable newer component does not replace an existing working version.
- Usage accounting, post-reply bookkeeping, and context data refresh sooner, and user-requested extension installs are no longer blocked by the normal weekly download limit.

### Settings, budget, updates, and interface changes

- Settings is reorganized into General, Intelligence, Connections, Extensions & system, Data, and Other groups, with dedicated destinations for Model Services, Custom tools, Extension Center, Integrations, Budget, and Usage.
- Settings is now a full Workbench page instead of a temporary overlay, Personal information is a first-class destination, and the Settings sidebar can expand or collapse like other modules.
- Model Services uses a clear list-and-detail layout with independent scrolling in short windows and a single-column narrow layout. Personal information retains identity, usage, activity heatmap, and insights without duplicating the old budget rail.
- Extensions & system → Custom tools shows one section per package with an independent switch. Each tool uses an Extension Center-style card that expands to show its source, input requirements, and execution properties, while load errors stay with their package.
- Extension Center and Custom tools are now distinct destinations with dedicated navigation icons, titles, search indexing, and clearer English and Chinese labels.
- Budget calculations reset correctly when currency or billing-cycle start day changes. Monthly, weekly, and five-hour remaining amounts and refresh times no longer reuse an incompatible previous limit.
- Budget Warning mode explains an exhausted limit but allows the request to continue, while Block mode stops new model requests. Codex quotas remain separate from currency budgets for API models.
- When budget usage cannot be verified, Cyrene gives a clear message. Budget notices remain scoped to the relevant chat instead of appearing in unrelated conversations.
- Update downloads now share progress between background and manual actions. A verified download moves directly to Restart to update without concurrent downloads or stale failure messages.
- A downloaded update is verified again after application restart, so damaged, replaced, or incomplete files are not treated as installable.
- An already available system Codex CLI is used directly instead of downloaded again, while Settings still shows its source, version, path, and download state.
- Added diagnostic log export. About now brings version, update status, documentation, releases, support, and diagnostics into one destination.
- Added guided tours accessible from Welcome and Help for Chat, Tasks, Knowledge, Memory, Schedule, and Browser, with more consistent spotlight rounding, narrow-screen behavior, keyboard focus, and reduced motion.
- Settings, Model Services, Usage, Budget, activity cards, sidebar Dock, and menus now share more consistent typography, spacing, state colors, and responsive behavior, with clearer bilingual labels and execution summaries.

## [0.7.10-beta4] - 2026-08-17

### Features and interface changes

- Long-term memory is more concise and focused: the memory steward now records only a brief summary of what each project is about, never implementation details, code-level changes, or step-by-step procedures; the focus is on your important habits, explicit requirements, and personal information, with short entries and no examples.
- Attachments uploaded in Workbench chats are now registered into the current project's knowledge base: uploaded documents and images are deduplicated by content and indexed alongside agent-generated outputs, so later questions can reference the uploaded content directly.
- Knowledge-base OCR works more smoothly: when a usable OpenCV is already available on the machine, the managed runtime download is skipped and the local environment is used instead.
- Update downloads in Settings are more reliable: background auto-download and manual download no longer conflict — triggering a download while one is already running follows and shows the in-progress progress, and the button turns into "Restart & Update" when complete; stale failure messages are cleared once verification passes.
- Execution-timeline labels are simplified: "Created or processed media" and "Sent a message or notification" are now the shorter "Processed media" and "Sent content".

## [0.7.10-beta3] - 2026-08-17

### Features and interface changes

- External coding agents are hardened across the board for more reliable integration:
  - Pi ACP connections are more reliable: each model gets its own isolated config directory, config writes can no longer leave torn or corrupt files behind, and leftover corrupt configs are repaired automatically; when the config directory cannot be written, the binding falls back cleanly to your own Pi configuration instead of failing or misrouting credentials.
  - Pi ACP's runtime component is installed together with the adapter and validated before launch; if the component is missing, you get a clear prompt to reinstall instead of a cryptic startup failure.
  - Desktop launches now merge the login shell's PATH, so Node runtimes managed by nvm, Homebrew or mise are discoverable by external agents, and multiple nvm versions are picked in numeric order.
  - Running external agent sessions are no longer interrupted by environment changes mid-session (such as enabling an extension or installing a new Node version), and runtime discovery results are reused within the process so repeated launches respond faster.
- The desktop semantic UI snapshot gains a "find" operation: locate interface elements directly by role, name, or text, with pagination for large element sets; when the semantic snapshot is unavailable, the agent automatically falls back to visual handoff instead of attempting unsupported operations.
- The model candidate list now carries a display name, so choosing a model shows more accurate names.
- Tutorial spotlight highlights keep a minimum corner radius on square elements, so the highlight looks softer and consistent instead of sharp-edged.

## [0.7.10-beta2] - 2026-08-16

### Features and interface changes

- Added in-app tutorials and guided walkthroughs: step-by-step guides open from the welcome page and the help menu, covering chat, tasks, knowledge, memory, schedule, and the browser, so new users can quickly learn each feature and existing users can revisit key operations.
- Backups and restores are more reliable: conversations, plans, persona, and project data are all restored to their correct locations, so nothing is lost or misplaced after moving between devices.

## [0.7.10-beta1] - 2026-08-16

### Features and interface changes

- The Codex model now downloads the components it needs on first use, with download progress shown in Settings; failed downloads can be retried, and protocol incompatibilities are resolved automatically by switching to a compatible version.
- Settings gains a Codex CLI status panel: install, download, and failure states are clearly shown, and a broken component can be redownloaded with one click.
- Knowledge-base OCR models and runtime components are now downloaded on demand; the model panel shows the download and readiness state of each component, and the model and runtime can be retried independently.
- Desktop app control on macOS is much faster: the target window list refreshes instantly instead of taking seconds, minimized and off-screen window states are recognized accurately, Safari browser actions target the right window, and clear messages are shown when a window state changes.
- The installer is significantly smaller: large runtime components (Codex CLI, OpenCV) are no longer bundled and are downloaded on first use.
- Log export is now available: run logs can be exported to a file from Settings for troubleshooting and feedback.
- Conversation transcripts and execution timelines are more accurate: question-prompt rows no longer appear inside execution segments, and the ordering of attachments and tool calls is more reliable.
- The search overlay and Settings panel received a visual refresh with unified styling and finer interaction details.
- Fetching Chinese web pages is more reliable, including pages without a declared character set.
- Extension installs are no longer limited by the weekly download gate.
- Usage statistics are reported more promptly, and conversation context tab switching is smoother.

## [0.7.9] - 2026-08-15

### Features and interface changes

- Web search is faster and returns fuller evidence: search results and fetched page content go straight into the conversation for synthesis without an extra internal pass. On Windows, search prefers the official DeepSeek backend and automatically falls back to the local search service when unavailable.
- The execution timeline in conversations is more precise: reasoning, replies, and tool calls appear in their true execution order, and tool summaries distinguish read from update operations, with dedicated icons and labels for memory, knowledge, maps, tasks, system settings, and media analysis.
- Saved conversations keep their complete execution history: reopening a conversation shows the same activity cards seen live, including mid-run tool calls and their status.
- Message and execution order stay consistent in long conversations, so process entries no longer drift out of place next to replies.
- The task page header stays visible while scrolling, keeping the title and action buttons pinned to the top of the page.
- A conversation in a split can be dragged back onto the conversation list to close the split, with a preview that switches smoothly between the list and the split content.
- Retrying a message now collapses the old answer more smoothly, without a second jump.
- "Entity tools" is now called "User database tools" across tool names, descriptions, and execution summaries.
- Conversation status preview cards are no longer hidden behind split content and stay fully visible.

## [0.7.8] - 2026-08-15

### Features and interface changes

- Workbench now uses a solid main panel with multiple floating cards. The conversation directory, content cards, conversation panel, and browser window share consistent color, depth, corner radius, shadow, and 12 px spacing aligned with the top bar and page edges.
- Conversations and files can now form left/right splits, and either side can contain an additional top/bottom split. Conversation/conversation, file/file, and mixed conversation/file layouts are supported up to two levels; dropping onto a full target clearly replaces that split.
- Split drag feedback and spring animations are now consistent: the hint appears only on the targeted card and the drag ghost starts from its original position. With no split open, content can be dropped above, below, or to the right, or used to replace the current conversation.
- Every content card has a direction-aware grip and menu for resizing width or height, swapping positions, closing the split, and opening the conversation panel or creating a conversation as appropriate. Grips always sit in the gap between cards.
- Outside split mode, hover-only grips between the conversation, context panel, and browser area now resize the panel width. Expanded panels no longer show unnecessary grips, while a collapsed panel can be reopened from the content-card menu.
- The browser mini-window is anchored beneath the conversation panel with matching width and bottom alignment, a complete title bar, and a maximize action. Its vertical position and height are adjustable; until height is manually changed, it follows panel width at a 4:3 ratio without lag during fast resizing.
- Browser notifications now overlay the browser content without hiding the title bar or turning the page blank, and browser split views also expose a maximize action.
- The project rail can switch among conversations, tasks, and files and search the current project. Both files and conversations can be dragged directly into the workspace or resource shelf.
- Project files now have a complete in-app viewing and editing flow with source and live Markdown modes, save-state feedback, external-change conflict handling, downloading, and opening in another application.
- DOCX and PPTX files can now be previewed in the app, with clear messages and original-file fallbacks for oversized, invalid, or timed-out Office documents.
- The resource shelf can now pin conversations, files, selected text, browser items, and knowledge entries. Pinned conversations are shared with other agents as read-only summaries.
- Persona and workspace context can be controlled independently for each conversation without affecting concurrent chats. Editing, reading, searching, browser, desktop, and other activity is summarized in compact natural language.
- Local voice adds the bilingual Kokoro preset model with 103 selectable voices. ZipVoice supports both its bundled default voice and fully on-device custom voice cloning, with Settings showing options based on downloaded models.
- The composer now shows how many persona, workspace, and device sources are enabled, makes tool and command selection clearer, and enables automatic reading only when the selected voice is ready.
- Continuous agent runs, search, and reply recovery are more reliable in long conversations and tool-heavy work, reducing repeated work, unnecessary waits, and search stalls while showing clearer recoverable connection notices.
- Linux desktop rendering is smoother across large cards, overlays, animations, scrolling, typing, and window resizing, while retaining a compatibility mode for exceptional graphics environments.

## [0.7.7] - 2026-08-14

### Feature changes

- Linux desktop now keeps hardware acceleration enabled by default, preventing full-surface glass, mask, and animation effects from making scrolling, typing, and window resizing sluggish under software rendering. Incompatible Wayland, Mesa, or virtual-GPU systems can opt into the compatibility renderer with `CYRENE_DISABLE_HARDWARE_ACCELERATION=1`.
- Fixed the local Qwen3 Embedding runtime in Apple Silicon desktop packages by explicitly bundling MLX and MLX-LM, preventing downloaded and enabled models from failing connection tests and blocking Knowledge Library vectorization.
- Local Qwen3 Embedding now falls back to an existing ONNX pack when MLX initialization or inference fails; when both paths are unavailable, both failure causes are retained for better diagnostics and resilience.
- Local embedding connection tests now return actionable failure details instead of the generic `connection test failed`, making missing dependencies, unavailable weights, and inference failures easier to distinguish.
- Workbench inbox telemetry and result acknowledgements now use serialized short transactions, preventing concurrent SQLite writes from blocking Agent tool-result processing.

### Interface changes

- Removed the redundant top divider from model settings sections for a cleaner, more consistent Embedding layout.

## [0.7.6] - 2026-08-14

### Feature changes

- Windows x64 and Linux now automatically use GPU acceleration when a compatible NVIDIA CUDA environment is detected, while falling back to CPU on other devices; the Windows on ARM QNN/NPU path is unchanged.
- Linux adds accessibility-based App Use for reading and operating compatible applications without taking focus, with clear capability status when the service is unavailable or still initializing.
- Desktop App Use is now split into disjoint visual and semantic schemes. Visual mode uses only captures and coordinates, while semantic mode uses only the system accessibility tree. Agents can switch after a definite failure, while uncertain results require verification to prevent duplicate actions.
- Semantic control on macOS and Windows now traverses the complete native accessibility tree and presents layered snapshots with on-demand inspection. Generic labels or incomplete coverage produce an explicit recommendation to switch to visual mode.
- Added external Agent support, allowing Cyrene to act as a unified conversation frontend for compatible ACP Agents. The initial recommended catalog includes OpenCode, Codex ACP, and Pi ACP, while a public installation endpoint supports other compatible Agents.
- External Agents use a universal capability protocol instead of Agent-specific screens. Compatible Agents can declare session, input, output, permission, model, and interaction capabilities without requiring a new frontend integration each time.
- External Agents can share Cyrene's model configuration or use their own login, API key, or environment configuration. Cyrene-managed access follows the exact model selected for the conversation.
- When sharing Cyrene's model configuration, an external Agent receives only the model access needed for the current session and never receives or stores Cyrene's long-lived model credentials.
- Each external Agent keeps its own security restrictions, permission choices, and input requests. Cyrene presents the Agent's actual options and returns the user's original selection.
- External Agent installation validates source, version, executable, and capability declarations before user confirmation, with recommended, externally verified, and unverified sources clearly distinguished.
- External Agents support continuous conversations and context recovery. If an old session cannot be restored or its process exits, Cyrene can safely open a replacement session with the visible conversation history.
- External Agents start on demand and support stop, restart, connection probing, and diagnostics. Process exits no longer retract completed replies or repeat an old reply in the next turn.
- External Agent replies, reasoning, tool activity, files, images, usage, plans, commands, and runtime status can stream into Cyrene conversations.
- Audio, video, and other external Agent attachments now use the shared file and viewer flow, while unknown but valid Agent events remain available instead of being silently discarded.
- Added opt-in proxy settings for external Agents with a configurable local port. When disabled, Agents do not receive that proxy configuration.
- Transport fallback, timeouts, and certificate warnings are separated from reply text and retained as standalone notices. Failures provide clearer causes and recovery guidance.
- Empty conversations can switch Agents in place. Conversations that already contain messages prompt the user to continue with the Agent in a new conversation, preserving the existing binding.
- External Agent model and reasoning choices now follow reported capabilities instead of inheriting fixed choices from Cyrene's built-in models.
- WebSearch now includes already-read source evidence in a single result to reduce duplicate page opening, while page retrieval and result filtering can run together for shorter waits.
- The Windows on ARM backend now runs natively on ARM64 instead of relying on a full x64 backend compatibility layer. Local models prefer available Qualcomm NPU acceleration and fall back safely when a model is not supported.
- Windows on ARM retains OCR and local search through bundled compatibility components in both installer and portable packages.
- Knowledge Library PDF details retain accurate page counts, with improved status and failure reporting for local models, OCR, and extension installation.
- Every completed root-conversation turn again feeds editable structured project memory for immediate same-session recall. Soul learning output is normalized before application so extracted entities cannot be written into Soul accidentally.

### Interface changes

- The composer model menu now includes Agent selection and presents Agent, model, and reasoning controls in a unified single-row settings panel.
- Conversation Overview now shows the Agent identity, connection state, model source, session details, and capability status.
- The Extension Center adds an Agent tab containing the recommended catalog and installation entry. Agents installed through the external endpoint also appear in Installed.
- The Agent tab keeps a focused no-search layout, with recommendation status, installed count, source trust, version, protocol, and availability visible at a glance.
- Installed Agent details add enable, uninstall, connection test, diagnostics, login, and model-source controls, with explicit availability and failure reasons.
- The Install Other Agent dialog now includes the full endpoint, request example, Manifest template, and copy actions for developers or other Agents.
- Permission prompts and information forms are generated from each external Agent's declarations. Unsupported inputs, commands, models, and tool capabilities are not presented as available.
- The Composer dynamically exposes text, image, file, model switching, reasoning effort, and stop controls from the selected Agent's capabilities, with model and reasoning choices coming from that Agent's actual list.
- Main conversations, Quick Chat, split conversations, and side Agents now share streaming replies, reasoning, tool progress, files, images, notices, and dynamic permission requests.
- Images and files produced by external Agents can open directly in Cyrene's viewer or download flow, while unknown events remain available in expandable diagnostic cards.
- Network, certificate, login, dependency, protocol, model configuration, session recovery, and process-exit failures use dedicated cards instead of appearing as ordinary reply text.
- Settings → General adds the external Agent proxy switch and port. Settings → Appearance adds Performance Mode to reduce animation, blur, and shadow overhead.
- Extension installation failures now show user-facing causes and recovery guidance with expandable technical details. MCP details show discovered tools or explain why tools cannot currently be read.
- Browser tabs, fullscreen playback, takeover, separate-window verification, sign-in, and retry states are localized, alongside task-step fields, statuses, actions, and empty states.
- Browser controls, task-step states, Agent permission semantics, and extension failure messages receive more complete English and Chinese localization.
- Desktop App Use progress cards now localize target discovery, connection, snapshots, visual location, clicks, typing, scrolling, dragging, key input, and disconnection instead of exposing internal operation codes.
- External Agent context-source notes now live behind an information button beside the token count, while the Cyrene-only inbox and tool-package summary are hidden for external Agents.

## [0.7.5] - 2026-08-13

### Feature changes

- Web reading now extracts readable page content and keeps useful links, giving Agents cleaner results for continued browsing and reference.
- The Extension Center improves discovery and installation of runtimes and command-line tools, with more accurate search results, version detection, progress, and failure reasons.
- Extension installation more reliably recognizes existing system programs and adds stronger download safety checks and protection for sensitive information.
- Agents can discover and use enabled extension environments more consistently, with clearer tool guidance and broader runtime support.
- Usage costs now follow the selected display and budget currency, with more accurate USD pricing, custom prices, and billing-period start dates.
- Project memory retains more complete reusable context and is less likely to omit important information through early compression.
- Knowledge search first matches all query terms and automatically broadens to related terms when needed, improving mixed-language and natural-language searches.
- Knowledge documents remain searchable when vector generation is temporarily unavailable, with failures surfaced for follow-up.

### Interface changes

- Skill details now present formatted instructions beside a file directory, including headings, lists, code blocks, tables, entrypoint markers, and file sizes; narrow windows switch to a single-column layout.
- The Extension Center adds clearer search, installation, and error messages with improved English and Chinese localization.
- Saving budget settings now immediately refreshes current-period totals in the selected currency.
- The Soul editor in Agents settings once again uses the consistent input style.
- The Knowledge Library adds a Vectorize All action with pending status, batch processing, and completion or failure feedback.

## [0.7.4] - 2026-08-13

### Unified Extension Center

- The former Skills page is now a unified Extension Center for Skills, MCP servers, command-line tools, and runtime environments, while each type keeps its own installation, activation, and removal behavior.
- Added Recommended, Skills, MCP, Command-line Tools, and Runtime Environments tabs, with installed-item filtering and direct search and installation from the relevant source.
- Recommended now brings Python, uv, TeX, Node.js, GitHub CLI, and Bun together. Existing system programs are detected automatically with version, path, source, and health information.
- When Python is missing, the Extension Center offers an installation path without blocking the rest of Cyrene. Go, Java, Rust, Deno, and other runtimes can be searched and installed as needed.
- Command-line search covers the mise catalog plus npm, pipx, RubyGems, Cargo, and Go sources, allowing tools such as fd, ripgrep, and RTK to be resolved to exact versions and installed.
- MCP supports the official Registry as well as manually configured remote URLs or local commands. Multiple MCP servers can coexist, each with its own address, command, and enabled state.
- Skill installation supports GitHub repository inspection, selecting multiple Skills from one repository, and importing a local snapshot. Installed Skills can be enabled or disabled globally.
- Every installed extension exposes an enabled switch in its details. Disabling hides the corresponding Skill, MCP tools, CLI, or runtime from Agents without uninstalling local content.
- System tools can use an “existing local program” binding. Cyrene records only the path and never changes or removes the user's installation, and automatic detection can be restored at any time.
- Installation tasks continue in the background and show waiting, installing, cancelling, failed, interrupted, and completed states, with clear return and retry paths.
- Added source settings for network mode, GitHub download mirrors, npm registries, pip indexes, the MCP Registry, Skill catalogs, GitHub credentials, and integrity verification, including direct connection tests.
- Extension installs, removals, activation changes, version selection, and Agent-requested mutations pass through the existing review flow and remain visible in an audit history.

### Skills and Agent environment discovery

- External Skills now use progressive disclosure. Agents initially receive only enabled Skill names and a compact catalog, then load full instructions and required resources only when needed.
- Agents can search Skills by name, description, and tags, load a complete Skill, and read declared text resources on demand. Disabled Skills cannot be discovered or loaded.
- When an Agent creates a reusable Skill, it finishes the complete Skill directory before reviewed installation and registration. Creating `SKILL.md` alone is no longer reported as an installed Skill.
- Agents can inspect available MCP servers, CLIs, and runtimes and search installable candidates. Search remains read-only, while installation still requires review.
- CLIs and runtimes installed by Cyrene are automatically available to Agents and the built-in Bash environment without manual PATH setup. Disabling an extension removes it from that environment.
- File delivery registers real generated files as conversation or task artifacts, including files saved to an explicitly requested location, instead of returning only a non-downloadable path.

### General Agent Hooks

- Added global Hooks for `PreToolUse`, `PostToolUse`, `SessionStart`, `SessionEnd`, and `Stop`, running approved user programs or scripts when matching events occur.
- Hooks can match tool names and define priority, timeout, and failure behavior. Pre-tool Hooks can allow a call, modify its arguments, or block it.
- Hooks cover the main Agent, side Agents, built-in tools, and MCP tools. Context returned at session start can be supplied to the corresponding Agent.
- After a CLI installation, a background configuration Agent checks whether the tool explicitly supports a compatible Hook workflow. It proposes integration only when useful and does not force Hooks onto ordinary search or compiler tools.
- Agent-generated Hook proposals never activate automatically. The notification center sends an approval notice that opens Hook management with the exact program, arguments, event, matcher, and rationale for approval or rejection.
- CLI details add a “Let Agent configure” action so any installed tool can be reassessed for Hook integration.
- The Extension Center now includes Hook management for adding, editing, testing, enabling, disabling, and deleting Hooks, with execution and approval history.

### Conversations, tasks, and Agent experience

- Conversation sidebars now separate user-provided files from Agent-generated artifacts, with more accurate file-type names, icons, and colors.
- Duplicate delivery of the same file within one round is merged, while files with the same name from different rounds remain separate.
- Outputs reported by older tasks but not previously registered can reappear as artifacts, reducing missing historical file entries after upgrading.
- Task and delete menus use corrected layering and click-away behavior, avoiding blocked controls or menus hidden under a scrim.
- The composer tools menu brings content actions and workspace selection together, with long workspace paths remaining readable.
- Agents operating the visible interface in the background can distinguish the calling session from the session currently shown, avoiding false failures after the user changes pages.
- Agent-generated conversation titles retain the full candidate instead of being shortened unexpectedly. Project-memory learning adapts its cadence to available content to avoid early or repeated writes.
- Model authentication failures provide clearer reconnection guidance, and permission prompts focus more directly on the real action that needs confirmation.
- Agent tool use and context handling are more stable in long-running work, parallel tasks, and conversations containing large tool results.

### MCP, voice, and reliability

- MCP connections support Streamable HTTP, with improved local-process startup, cancellation, timeout, and disconnect behavior so stopped connections do not leave child processes behind.
- MCP configuration rejects unsafe remote addresses and dynamic launch methods without a fixed source. Secret fields remain hidden in the interface, backups, and exported state.
- Custom voice profile save, synthesis, replacement, and deletion flows are more complete. A failed save restores the previous reference audio instead of leaving a partial profile.
- Message merging repairs rare historical ordering issues and keeps live replies consistent after durable records are reloaded.
- Database upgrades, backup restore, and runtime migration preserve existing data more reliably and do not replace populated state with an empty legacy database.

### Interface changes

- The Settings navigation item formerly named Skills is now Extensions. The page uses the same fixed Settings geometry as other sections, so switching tabs no longer expands the whole window.
- Recommended extension names, descriptions, states, sources, and health information are fully localized in English and Chinese. GitHub CLI now uses the correct GitHub mark with theme-aware color.
- Install buttons use consistent sizing across tabs and card states, and the install and expand controls keep a consistent position and interaction order.
- Extension cards use a more compact information hierarchy, with source, version, path, health, enabled state, and relevant actions shown after expansion.
- Source settings are reorganized into Network & Downloads, Extension Catalogs, and Credentials & Integrity, with less unused space and clearer guidance.
- The Hook management dialog is narrower and centered, showing configured items by default. Editing uses a compact two-column form, moves infrequent controls into Advanced Options, and increases supporting text readability.
- Project selector, collapsed state, and hover feedback are more stable, with clear clickable targets retained in narrow rails.

### Desktop installation and updates

- Windows adds a portable edition that can be run without installation while retaining the installed edition's capabilities.
- Windows installed and portable packages include the runtime installation tools required by the Extension Center, enabling in-app installation of Python, CLIs, and other runtimes.
- Windows updates detect whether the current app is installed or portable and select the matching update package.
- macOS packages also include Extension Center runtime tools, while app-managed installations remain isolated in Cyrene's own directory.

## [0.7.3] - 2026-08-12

### Data reset and settings

- Clear All App Data now restores a genuine first-run state instead of removing only selected conversations and settings.
- The reset covers conversations, tasks, Cyrene-managed projects, memories, knowledge, schedules, notifications, uploads, backups, generated files, diagnostics, and onboarding state.
- Installed skills and all local embedding, OCR, speech-recognition, and speech-generation models are removed, and active model downloads are stopped.
- Embedded-browser tabs, sign-ins, cookies, caches, and authentication data are cleared together with the separate browser profile.
- Model, integration, map, remote connection, and Channel credentials return to empty defaults and no longer remain active in the current session.
- Launch at login, background residency, the Quick Chat shortcut, tray behavior, and other desktop preferences return to their defaults.
- Local interface caches and temporary state are removed after a successful reset before Cyrene returns to the first-run flow, preventing deleted content from briefly reappearing.
- A destructive confirmation dialog now lists the main categories that will be deleted and requires an explicit confirmation before reset begins.
- A failed reset keeps the current page open and shows the actual failure instead of reporting an incomplete reset as successful.
- The command-line reset uses the same explicit confirmation requirement to prevent accidental irreversible deletion.
- Saved model settings now take effect immediately, so new conversations do not continue using an old model, endpoint, or previous failure state.
- When no model is configured, chat shows a localized prompt directing the user to Settings → Models instead of returning an empty reply.
- The Custom Model and OpenAI OAuth choices in first-run setup now expose their selected state clearly to accessibility tools and Agent control.
- The Soul editor is taller so more of a long personality definition remains visible while editing.

### Voice and conversation experience

- The task-detail composer now provides the same local voice input as regular chat, allowing task instructions and follow-up guidance to be dictated directly.
- Task voice input follows the existing automatic-stop and send-after-recognition preferences; when automatic sending is off, recognized text remains editable in the composer.
- Chat and task composers now show distinct starting, listening, recognizing, completed, no-speech, and failure states throughout voice input.
- Silence, empty recordings, and silence-only recognition results leave the existing draft unchanged and never trigger automatic sending.
- Switching conversations or tasks during recording safely ends the old recording so its result cannot appear in the newly selected composer.
- The microphone control gains clear recording animation, busy state, and pressed state; the animation is disabled when reduced motion is preferred.
- Scrolling upward to read earlier messages immediately stops automatic following of a streaming reply instead of pulling the reader back to the bottom.
- Automatic following resumes only after reaching the bottom again or explicitly choosing the scroll-to-bottom action.

### Task details and interface changes

- Task details now use the same inset floating glass card as Memory, Knowledge, Schedule, and Skill Learning, with consistent spacing, corners, and visual depth.
- Context, File Changes, Run Logs, Acceptance, and Artifacts are now vertical accordion sections that can be expanded independently or collapsed with a second click.
- Opening a detail section starts its content at the top instead of retaining a stale scroll position from the previous section.
- Task Overview presents status and priority as side-by-side summary cards and gives the task goal a clearer visual hierarchy.
- Project context, reflection, constraints, task relations, and step dependencies use lightweight information cards that become two columns in a wider inspector and return to one column when narrow.
- Long project paths and text wrap inside their cards, while empty constraints, relations, and dependencies share the same neutral empty-state surface.
- File Changes, Run Logs, Acceptance, and Artifacts no longer repeat their section heading after expansion, leaving more room for the actual content.
- File diffs still expand directly in the list, while acceptance-item hover feedback now uses a neutral surface instead of a strong purple block.
- Task artifacts now use the same file-row design as conversation artifacts, showing the file name, path, and navigation affordance with direct download support.
- With no task selected, the inspector shows a complete empty state; resizing is aligned with the floating card edge.
- The task composer now uses the same translucent glass material as the chat composer and blends smoothly into the bottom background.
- Local embedding, OCR, speech-recognition, and speech-generation models now have distinct identifying icon colors in both light and dark themes.
- In dark mode, the Workbench filter bar and Knowledge command bar use a flatter fading glass layer without the previous circular glow or separated edge.

### Windows and Linux desktop experience

- Windows x64 and Windows ARM64 installers now include the components required by local-model and media features, fixing the missing-NumPy startup error that prevented the app from opening.
- The installed Windows backend and desktop interface now share the complete runtime available to the packaged application, avoiding cases where a portable build worked but the installed app did not.
- Linux desktop windows now display the correct Cyrene application icon instead of relying on the desktop environment to infer one.
- In-app updates for the Linux AppImage now update the original AppImage rather than attempting to replace the read-only executable inside its temporary mount.

## [0.7.2] - 2026-08-12

### Local voice interaction

- A microphone action now appears between the model selector and Send when the local speech-recognition model is ready; unavailable voice input is not presented as an active control.
- The microphone distinguishes microphone access, recording, and recognition states so voice activity is visible at a glance.
- After speech begins, about 1.6 seconds of silence can stop recording and begin recognition automatically; automatic stop can also be disabled for manual control.
- Recognized text can be sent immediately or inserted into the current composer for review while preserving the existing draft.
- Empty audio, silence-only recordings, and recordings without usable recognized text show a clear message and never send an empty chat message.
- A titlebar voice-command action and shortcut can send spoken requests to a new background conversation in the default project.
- Voice Command shows starting, listening, and recognizing states; no empty conversation is created when no usable speech is recognized.
- Each Agent reply gains a Read Aloud action beside Copy, hidden automatically until speech generation and the selected voice are ready.
- Replies can be read automatically in the active conversation, with streaming text spoken in natural sentence-sized segments before the full reply finishes.
- Speech output removes display-only markup and smooths audio boundaries to reduce abrupt pauses, clicks, and unnatural segmentation.
- The active spoken message has a clear state and playback can be stopped from the message action or global voice state.
- Voice settings add separate controls for automatic send, silence-based stop, and automatic reply reading.
- A bundled Chinese-English preset voice can be selected directly from Voice settings.
- A custom voice can be created from a 1–15 second WAV, FLAC, or OGG reference plus its exact transcript; reference audio stays local and can be replaced or deleted.
- The local-model area adds dedicated speech-recognition and speech-generation cards with model size, runtime, download progress, and readiness.
- Downloads prefer a source suitable for the current network while retaining fallbacks; network, integrity, extraction, and other failures receive localized actionable messages.
- Stale local-model errors disappear after recovery instead of remaining visible after the model becomes healthy.
- Local voice automatically uses available NVIDIA or Apple acceleration and falls back to a compatible runtime when acceleration is unavailable.

### Agent control of Cyrene

- The main Agent can read the currently visible Cyrene interface and, with appropriate permission, click, double-click, type, select, scroll, and drag.
- Interface reads include only the current layer and visible viewport, excluding hidden pages, passwords, secret fields, and file pickers.
- New Chat, Search, Settings, project switching, the conversation list, and the active composer expose stable actions that do not expire on ordinary streaming-text updates.
- Conversation context actions appear only after their menu is actually opened, and closing the menu restores the main interface scope.
- Long conversation lists and other scroll regions continue through real scrolling instead of a fixed item cap.
- An inspected component can remain usable across unrelated interface refreshes when the target itself is unchanged; a disappeared or changed target requires a fresh interface read.
- Retrying the exact same completed interface action returns its prior result, reducing duplicate clicks or edits after a connection retry.
- The Agent can inspect and adjust non-model settings across appearance, desktop behavior, Profile, Soul, Voice, Remote, channels, integrations, MCP, and shortcuts.
- Settings changes update only named fields. When the user has made a newer concurrent edit, Cyrene reports a conflict and preserves the user's value.
- Models, account sign-in, OAuth, QR scanning, secrets, file selection, system permissions, and destructive reset remain user-controlled.
- The Agent can read Cyrene runtime and window state and control the main or Quick Chat window's visibility, focus, minimize, maximize, restore, fullscreen, position, and size.
- Browser frame titlebars, window controls, and drag regions use the same experience and can be moved, maximized, or restored without relying on keyboard focus.
- Double-click is a separate gesture accepted only on a titlebar or other surface that explicitly supports it, preventing accidental activation of ordinary buttons.
- A purple-blue Agent cursor moves smoothly to inspected, clicked, or dragged targets and shows press feedback.
- The cursor remains visible and continues moving while the Agent is active, fades after inactivity, and clears when the page changes, the target disappears, or the window is hidden.
- Browser zoom no longer makes the Agent cursor visually tiny or oversized.
- App Use uses the same Agent cursor in other desktop applications: clicks move before pressing, hover, scroll, and drag show their paths, and keyboard-only actions do not create misleading pointer feedback.
- The App Use cursor disappears immediately when its target is minimized, closed, or disconnected instead of leaving a stale desktop indicator.
- Cyrene components inspected or operated by the Agent receive a brief animated glint; a newly created conversation also highlights its composer and rail card.
- Target feedback does not change layout or block input and becomes a subtle static cue under reduced-motion preferences.

### Permissions and user control

- Explicit local requests continue through permission review even for legacy desktop turns or turns without a request identifier.
- The original request and later clarification in the same turn are considered together, so a short clarification does not discard the user's earlier intent.
- When the Agent does not quote the user, the complete current request is reviewed instead of guessing authorization from fixed keywords.
- A clearly requested batch can be reviewed once and executed in order; changed operations, arguments, or ordering require fresh authorization.
- One-time authorization applies only to its matching operation, and wording changes in a retry reason do not create duplicate approval prompts.
- Remote messages, forwarded text, system guidance, and Agent-generated content cannot impersonate local-user authorization.
- Permission cards localize tool, operation, target, reason, and choices while hiding risk suffixes and internal correlation identifiers.
- Sending from the active composer or sending guidance must match a real user request or confirmation, while stopping the active run remains immediately available.

### Agent, context, and conversation reliability

- New user guidance can be applied immediately while a conversation is running, interrupting an unfinished model wait and continuing in the same turn.
- Guidance arriving at the completion boundary is coordinated with the final state, closing the former window where accepted guidance could be saved but missed by the active run.
- Guidance that arrives after a run has stopped accepting it becomes a follow-up message rather than being lost or attached to a finished reply.
- New guidance received by the main Agent is shared with relevant side agents that are still working, reducing continued work against an outdated goal.
- Stopping a reply waits for server-side cancellation, persistence, and cleanup before the frontend stream settles.
- Answering a pending question can resume, complete, or remain waiting correctly; cancellation records the right terminal state without leaving an obsolete question behind.
- Cancelling a Workbench task preserves the correct resumable paused state and does not surface user cancellation as an ordinary failure.
- Deleting an active conversation first cancels and awaits its background work, then removes retained run state so late replies or subscriptions cannot reappear.
- Project goals, outcomes, plans, memories, and execution state are composed and reused according to each task while conversation histories remain isolated.
- Tasks and side agents receive a shortlist of context relevant to their assignment, reducing unrelated history and improving assignment accuracy.
- Project-memory edits follow the current application language and stay concise; after the application language changes, the same context can learn again in the new language.
- Completing onboarding enters the conversation directly instead of briefly returning to Welcome.
- When schedules, Knowledge items, or conversations are switched quickly, late results from an older selection no longer replace the active one.
- Browser pages are created, reused, and closed with the correct Agent run, and finishing one requested run does not close another run's page.
- Browser page structure filters non-interactive nodes so decoration or hidden content is less likely to be mistaken for a clickable target.
- Screenshots accept ordinary bare domains and clearly reject empty, malformed, or damaged image results.
- Large tool results no longer have a default global character cut-off. Historical saved defaults are migrated back to complete output while structured lists remain pageable.

### Profile, Settings, and Workbench interface

- The Profile rail adds a Codex quota card with plan, five-hour and weekly windows, remaining percentages, and reset times.
- A separate API budget card shows monthly remaining, monthly limit, weekly remaining, and five-hour remaining, with a clear disabled state when no budget is configured.
- Quota and currency budget use separate cards and progress bars instead of mixing different billing sources.
- Collapsing the Profile rail hides budget cards to keep the narrow rail uncluttered.
- Primary Settings actions use accent glass, secondary actions use neutral glass, and destructive actions use red danger treatment.
- Inputs, selects, buttons, segmented controls, and channel switches now share consistent height, radius, borders, inset highlights, and keyboard focus feedback.
- Channel cards, WeChat status, and inset status areas use one glass hierarchy instead of isolated solid panels.
- Settings loading, saving, pairing, WeChat, and model requests consistently surface failed responses instead of reporting unsuccessful changes as saved.
- Model deletion is visibly classified as a red destructive action instead of a purple secondary action.
- Conversation-attention cards now use the shared floating-glass controls for option buttons, custom replies, and Send, including hover, focus, active, and disabled states.
- Conversation overflow and activity-menu headings use clearer consistent weights for a more stable information hierarchy.
- The local-model list becomes a compact set of transparent rows with lightweight dividers, smaller icons, tighter copy, and smaller actions so all four models fit more comfortably.
- Model names, sizes, runtime state, Download, and Delete remain available, with narrow-window realignment that does not remove actions.
- The composer microphone is equally spaced between the model selector and Send, with one compact spacing rule at narrow widths.
- The task-board canvas extends behind the floating rail with stable gutters, removing the empty strip during horizontal scrolling.
- The floating task rail is more translucent and uses stronger background blur, blending with the underlying canvas while preserving readability.
- Long notification titles and body text wrap instead of creating horizontal scrolling.
- The onboarding timezone row remains aligned on one line, and completing onboarding moves directly into the workspace.

### Scheduling and desktop updates

- Creating or editing a schedule now retains the selected IANA time zone, and schedule details and calendar previews show the same local time.
- Recurring schedules calculate future runs by local wall-clock time, preserving the chosen hour and minute across daylight-saving changes.
- Schedule creation, editing, background execution, and calendar expansion share one time-zone interpretation, preventing preview and execution drift.
- Existing schedules without an explicit time zone retain their previous default behavior after upgrading.
- Quickly switching schedules or Knowledge items no longer allows an older background result to overwrite the current detail view.
- Desktop updates complete preparation and verification before installation and restart, and the app exits only after the desktop host confirms takeover.
- Update actions remain tied to their originating window and request, so retries or stale state cannot launch a second installation accidentally.
- Desktop-to-local-service reconnection is more stable, and a page holding stale connection information stops repeated requests until refreshed.
- Desktop authentication is sent only to the active Cyrene service port and is not exposed to another local page after a port change.

## [0.7.1] - 2026-08-11

### Remote collaboration and file workflows

- Paired devices now have a complete project file channel for listing files and folders, uploading, downloading, resuming transfers, synchronizing directories, creating, copying, moving, patching, and deleting content, with conflict handling and transfer progress.
- Long-running remote jobs can be started on another Cyrene, followed through live logs, waited on, interrupted, or cancelled; selected artifacts are collected at completion and the originating conversation receives a status notification.
- Remote files, jobs, and tool calls follow the current conversation's permission mode. Access outside the project and risky writes, overwrites, or deletions request the appropriate confirmation, and remote Shell can no longer be used to bypass the file channel.
- Pairing, grant changes, and revocation now refresh the conversation's remote-device picker immediately. Devices that are synchronizing or temporarily offline show a clear state, while invalid selections are removed automatically.

### Agent, conversations, and workspaces

- Each conversation can use a workspace separate from the project's default path. The selection is saved with the conversation and inherited by branches, side agents, attachment access, resumed background Shell work, and later runs.
- User messages that are being sent or have just been confirmed are no longer lost when a slightly older conversation refresh arrives; stale loads also cannot replace the active conversation after rapid switching.
- After answering a paused question, the conversation returns to the correct completed or waiting state instead of remaining stuck on an obsolete “waiting for user” status.
- Running conversations and tasks have a clearer animated status, and Workbench surfaces remote-job completion notifications.

### Project memory, knowledge search, and local models

- Older conversations can generate project memory from recoverable session history; clear errors explain when no context is recoverable or the conversation belongs to another project.
- Project-memory learning is more reliable, with fewer generation failures.
- Agent-written project memories are no longer rejected when their language differs from the interface language. The original is kept when translation is unavailable, and technical content containing code, paths, or model names is not misclassified.
- When the local Qwen embedding model has not been downloaded or is temporarily unavailable, the knowledge base continues with keyword search, clearly reports the active search mode, and no longer incorrectly asks for vector rebuilding.
- Local embedding and OCR models now use dedicated management cards with runtime state, download progress, and direct download, retry, and delete actions.

### Workbench and desktop experience

- The Changes view has a more compact, readable run selector, making it easier to browse edits produced by different runs.
- Code previews now use a stable dark syntax palette so keywords, strings, numbers, comments, and added or removed content remain distinct in both app themes.
- Windows low-DPI and 1080p displays use clearer font weights and fallbacks across Workbench, browser controls, and the tab picker.

## [0.7.0] - 2026-08-11

### Knowledge, literature, and local search

- Added a project-isolated Knowledge and literature workspace for files, papers, collections, tags, notes, attachments, relations, reading status, favorites, and citekeys.
- Added imports for regular files, PDFs, CSL JSON, RIS, BibTeX, and Zotero libraries, including metadata, collections, notes, annotations, attachments, and deletion state.
- Added IEEE, APA, MLA, Chicago, and BibTeX citations with direct plain-text or BibTeX copy actions.
- Added table and card views. Narrow windows retain two columns, wide windows add three or more, and the chosen view persists.
- Card titles, descriptions, tags, type, size, and updated time now wrap or truncate safely without overflowing neighboring cards.
- Added safe previews or open actions for images, audio, video, PDF, Markdown, HTML, and other attachments, with reading-state updates.
- Added local Qwen embeddings, hybrid keyword/vector ranking, OCR, structure-aware content processing, model downloads, and embedding coverage status.
- Knowledge search, attachment analysis, project memory, and Agent evidence gathering now share project material and rely less on remote embedding or vision services.
- Permanent deletion removes exclusive indexes, relations, and managed files while preserving shared content, and deleted items no longer reappear after sync.
- The Knowledge command area is now a responsive two-row layout so search, filters, view controls, and add/import/export actions remain visible in narrow windows.
- Item-level top navigation has moved into the right detail workspace, leaving more width for the library itself.

### Memory, project memory, and Skill Learning

- Memory now exposes type, tags, source, created and updated time, confidence, reference count, content, citations, related memories, and history.
- Added a project-specific memory prompt with versions, editing, restore, automatic learning, and learning from completed conversations.
- The main Agent can learn durable project knowledge from stable conclusions, user habits, successful work, recovered failures, and explicit corrections.
- Skill Learning details include behavioral steps, user actions, success rate, repeat detection, screenshots or artifacts, and Save as Skill.
- Memory, Knowledge, Schedule, and Skill Learning details now share one floating-glass card instead of edge-attached split panels.
- All four detail surfaces share expandable vertical tabs, matching expand/collapse motion, adaptive height, bottom tab placement, and content scrolling.
- Expanded tabs remain transparent instead of showing a heavy selected fill, and content is separated from lower tabs by a clear divider.
- Delete actions are red and fixed to the top-right corner with matching position, sizing, and spacing across Memory and Knowledge.
- Knowledge and Memory empty states now use matching icon treatment, typography, placement, and card dimensions.

### Agent, task, and conversation workflows

- Proactive Agent runs prioritize grounded, verifiable work instead of social greetings while respecting project scope and the user's language.
- Long Agent runs no longer stop at a fixed tool-round limit and can continue until completion, cancellation, or an unrecoverable error, with progress and completion notifications.
- Added planning, step progress, pending questions, guidance, interrupt, resume, cancel, and wake-on-shell-exit workflows.
- Added project chat groups with drag-to-group, rename, move in or out, dissolve, and selective access to completed peer-conversation context.
- Chats and tasks receive a one-time generated title after the first message; per-session model, reasoning effort, and permission choices persist.
- Recent-session tabs accurately show running, awaiting, failed, cancelled, planning, and completed state without background replies overwriting the current selection.
- Chats can open as floating panels or alongside Browser, files, Maps, and Changes; split resources can be swapped and restored, and pending questions can be answered in place.
- Answers can include safe charts, buttons, action groups, and grids, with one-shot actions remaining disabled after use.
- Generated images and attachments appear as draggable preview cards with view, open, download, and Knowledge actions; nested generated files can also be indexed and downloaded.
- Chat lists support drag and keyboard sorting, drop-to-open, branch source metadata, and cleanup of orphaned branch information.
- Added an interactive CLI for creating, selecting, and continuing Workbench chats with attachments, context, approvals, and run recovery.
- The top bar retains up to three work tabs and adds a persistent resource Shelf for files, Knowledge items, selected text, and browser pages.
- Tool results and final replies now prevent internal protocol markup from leaking into streaming UI or saved messages.

### Models, search, and tools

- Added OpenAI account login for Codex OAuth models without copying an API key, plus available-model, reasoning-effort, and quota displays.
- Codex OAuth supports native image input and isolated image generation, while custom OpenAI-compatible models retain separate configuration and credentials.
- Custom and Codex model sources are stored independently, so switching sources does not overwrite the other configuration.
- Official DeepSeek Pro/V4 models support native web search, source presentation, safe fallback, usage accounting, and secret redaction.
- Expanded compatibility with structured arguments, legacy function calls, Hermes/Qwen XML, streamed objects, fenced JSON, and common local-model tool formats.
- Agent tools are progressively grouped into code, browser, desktop, memory, knowledge, task, entity, map, subagent, delivery, skills, and integrations; Settings package toggles control availability.
- The conversation Context panel lists only tool packages actually used in that run, with complete English and Chinese names and descriptions.
- Entity queries now include type, title, full ID, and content rather than degrading to type and title only.

### Remote control, mobile, and notifications

- Added encrypted Cyrene-to-Cyrene pairing, trusted devices, scoped grants, revocation, auditing, and replay protection.
- Added LAN, WSS Relay, and Tailscale connections with clearer messages for incompatible peers, port conflicts, and missing grants.
- Trusted devices can manage authorized projects, chats, tasks, approvals, artifacts, settings, models, skills, attachments, Maps, Changes, and Shell sessions.
- Remote Harness can discover and invoke explicitly granted capabilities on another device without creating a second remote Agent conversation.
- Large attachments and artifacts use chunked transfer with live progress; remote Shell supports incremental reads, writes, interrupt, and continued use.
- Mobile-created or updated chats refresh in the correct desktop project, and notifications can navigate to a target conversation that is not yet in the local list.
- Notifications return to the relevant project, chat, task, or resource, while background views refresh less often to reduce resource use.

### Workbench and interface experience

- Schedule, Tasks, Chat, Knowledge, and Memory now share a floating sidebar, bottom module Dock, account entry, collapsed state, and responsive geometry.
- The project switcher supports create, edit, delete, path information, project search, and context entry points.
- Search fields, inputs, selects, segmented controls, switches, filters, and view toggles now use the same glass treatment as Memory.
- Add, Save, Import, Test Connection, and calendar New actions use accent glass while button labels retain the normal foreground color.
- Dark mode has revised glass surfaces, borders, shadows, and background blending to reduce harsh or glowing edges.
- The task-detail rail owns real layout space instead of covering content, keeps consistent width at compact sizes, and precisely centers its collapsed control.
- The no-task state is now a complete card with icon, guidance, and New Task action; long lists still scroll while hiding visual scrollbars.
- The conversation-side menu is consolidated into one vertical card; Detail and History icons were redesigned and tab type and spacing are more compact.
- Native browser tabs support create, select, reload, mute, close, and keyboard use, and native pages follow split resizing live.
- Conversation images, Knowledge cards, detail panels, and Settings controls improve keyboard focus, reduced motion, large text, bilingual wrapping, and narrow-screen behavior.
- Bundled Manrope, Noto Sans SC, and IBM Plex Mono fonts provide consistent English, Chinese, and monospace typography.

### Settings, data, and desktop releases

- All Settings inputs, selectors, segmented controls, switches, and buttons now use the shared glass style, with wider path fields and conversation selection areas.
- Removed the density setting. The interface always uses comfortable density, clears old compact preferences, and no longer allows changing it.
- Create Backup now asks for a destination; Restore Backup lets the user choose any `.zip` backup and explains that a restart is required.
- Backup/restore and conversation export include explanatory copy. Conversation export loads the complete Workbench conversation list, supports multi-select and select-all, and downloads Markdown or JSON.
- Light and dark backgrounds can be customized separately, while accent and background colors share a consistent picker experience.
- Codex quota is separated from currency budgets for custom/API models.
- Installation-level local key protection improves configuration reliability between development and installed builds, and sensitive logs can be redacted before storage.
- Linux gains a more compatible rendering path plus AppImage, Debian `.deb`, and Red Hat/Fedora `.rpm` packages; Windows startup, model components, and event-loop compatibility are improved.
- Improved reliability across conversations, databases, Knowledge sync, background work, caching, update checks, and cross-platform releases.

## [0.7.0b14] - 2026-08-10

This is the fourteenth `0.7.0` beta and includes every code change after `v0.7.0-beta.13`. It focuses on the Workbench task-detail rail: the expanded rail now owns a dedicated grid lane instead of covering the task canvas, the no-task experience is a complete actionable empty state, task-list scrollbars are visually suppressed without removing scrolling, collapsed headers align precisely, and bilingual copy plus structural regression contracts cover the full change. Before release, the complete `query_entities` output path was also re-inspected and exercised, and an explicit `content` regression contract was added so entity queries cannot silently regress to type-and-title-only output.

### Release highlights

- **The expanded task rail no longer covers task details** — task-detail mode explicitly reserves a `300 px` grid lane for the left rail, allowing the central task canvas to reflow within the remaining width.
- **Compact desktop widths use the same rail contract** — the responsive branch below `1320 px` also retains a `300 px` rail, eliminating the previous width jump between regular and compact layouts.
- **An actionable no-task experience** — the former muted text is now a complete card with an icon, title, guidance, and a direct New Task action.
- **Scrolling remains available without a visible scrollbar** — Firefox and WebKit/Chromium-specific rules reduce visual noise in the narrow rail while preserving long-list scrolling.
- **Collapsed rail headers are precisely centered** — clearing the inherited flex gap works with the existing centered, zero-padding header contract to keep the expand control optically stable.
- **Bilingual guidance ships together** — the new `rail.emptyTasksHint` copy is provided in English and Simplified Chinese.
- **Entity-query completeness is now a release gate** — real `query_entities` tool output must contain each entity's type, title, full ID, and non-empty `content`, rather than testing only that IDs happen to appear.

### Detailed changes and compatibility notes

#### Task-rail empty state

- Loading and empty states now live inside `.workbench-task-list`, sharing the same content boundary, collapse visibility, and scroll ownership as real task cards instead of rendering outside the list.
- The list receives `is-empty` only after loading has completed and `sessions.length === 0`, preventing the empty card from flashing while tasks are still being fetched.
- The empty card uses an inline, dependency-free task-list SVG. It is marked `aria-hidden`; the visible heading and button retain the meaningful accessible text.
- The heading reuses `rail.noTasks`, while the guidance uses the new `rail.emptyTasksHint`. The call retains an English fallback so a downstream translation bundle that lags behind does not render blank guidance.
- The New Task button reuses the existing `onCreateSession` callback and `rail.newTask` label rather than introducing a second creation path. It remains disabled without a valid project, preventing unscoped task creation.
- Border, background, text, accent, and hover colors derive from existing Workbench theme tokens, preserving light mode, dark mode, and user-defined background compatibility.
- The action adds explicit pointer, hover, and disabled feedback. Guidance uses a constrained width and `1.55` line height so both English and Chinese wrapping remain stable in the narrow rail.
- Loading copy receives dedicated padding and type sizing instead of relying on incidental spacing outside the list container.

#### Layout, responsiveness, and scrolling

- `.workbench-grid.integrated-sidebars.is-task-detail` now uses `300px minmax(420px, 1fr) var(--wb-right-w, 350px)`: the left rail occupies a real column, the central detail canvas keeps its `420 px` minimum, and the right panel continues to honor its configurable width.
- The `@media (max-width: 1320px)` branch now uses `300px minmax(360px, 1fr) var(--wb-right-w, 280px)`, compressing the central and right areas at compact widths without toggling the task rail between `280 px` and `300 px`.
- Collapsed task-detail mode retains the existing `64 px` rail lane, so the expanded-layout fix does not alter collapsed width, the central minimum, or right-panel sizing contracts.
- Task lists retain `overflow-y: auto`, so long lists are not clipped. Firefox uses `scrollbar-width: none`, while Chromium/WebKit use a zero-sized scrollbar pseudo-element to hide the visual track.
- Empty lists use a top-aligned flex container. The guidance remains naturally connected to the rail header rather than drifting to an unpredictable vertical center in tall windows.
- Collapsed headers explicitly set `gap: 0` in addition to their existing centered alignment and zero padding, preventing a shared header gap from offsetting the single expand control.

#### Regression coverage and release consistency

- A structural contract verifies that the empty state is nested inside the integrated rail body and that collapsed bodies stay hidden, preventing the empty card or copy from leaking into collapsed rails.
- A header contract requires centered alignment, zero gap, and zero padding together, protecting the expand button from later shared-style regressions.
- Grid assertions cover regular expanded mode, compact expanded mode below `1320 px`, and the existing `64 px` collapsed mode across the task rail, center canvas, and right panel.
- Regression coverage confirms the rail retains its existing z-index and internal width calculation; the fix changes grid allocation without altering the floating border and inset geometry.
- Scroll contracts lock the list's vertical scrolling, Firefox scrollbar suppression, and the WebKit scrollbar pseudo-element so future visual cleanup cannot accidentally remove real scrolling.
- The entity-tool regression queries two real rows with the same title and different `content`, then independently asserts both full UUIDs, both content bodies, and the `[type] title` structure in the exact text exposed to the assistant.
- Tool registration continues to resolve `cyrene.tool_impl.entity.query_entities`; the store selects complete entity rows, `_row_to_entity` retains `content`, and the formatter appends each non-empty body. The new end-to-end contract fails if any layer drops that field.
- README badges, the documentation sidebar, WeChat client, WebUI cache keys, Python/UV metadata, Electron package/lock, and version contracts now consistently use `0.7.0b14` / `0.7.0-beta.14`; the Git release tag is `v0.7.0-beta.14`.

## [0.7.0b13] - 2026-08-10

This is the thirteenth `0.7.0` beta and includes every commit and release fix after `v0.7.0-beta.12`. It adds a local knowledge/OCR inference pipeline, native DeepSeek web search, constrained interactive charts and actions, a unified Workbench navigation and sidebar system, richer session activity and split workflows, and reliability fixes for permanent knowledge deletion, background chat merging, long-running jobs, native browser tabs, and live split resizing.

### Release highlights

- **Local knowledge inference can run offline** — local Qwen embeddings, ONNX inference, OCR, structure-aware splitting, model downloads, and coverage reporting remove the hard dependency on remote embedding or vision services.
- **Native DeepSeek web search** — supported official DeepSeek Pro/V4 candidates prefer versioned Chat Completions with native `web_search`, while preserving source parsing, usage accounting, safe fallback, and credential redaction.
- **Safe interactive answers** — Markdown now supports `:::chart`, `:::button`, `:::actions`, and `:::grid` with bundled ECharts, bounded payloads, whitelisted bindings, and persistently disabled one-shot actions.
- **Unified Workbench navigation** — Schedule, Tasks, Chat, Knowledge, and Memory share one floating sidebar, bottom module dock, account surface, collapse state, responsive geometry, and a complete top project switcher.
- **Accurate session activity** — recent-session tabs distinguish running, awaiting-user, failed, cancelled, and completed states; background completions, reasoning, live user turns, and current selection no longer overwrite one another.
- **Complete conversation splits** — chats can open in a centered floating panel or replace and restore Browser, Viewer, Map, and Changes splits; pending questions are answerable inside split conversations.
- **Native browser tab and resize fixes** — the tab list is a native Electron surface with full tab actions and keyboard support; title clicks are debounced, the focus race is removed, and the native page follows split bounds live during dragging.
- **One-shot naming, generated files, and background jobs** — Chat and Task sessions are named once after their first user message, nested outputs can be indexed and downloaded, and a watched initial shell command reliably wakes the original conversation when it finishes.
- **Permanent Library deletion stays permanent** — exclusive knowledge rows, chunks, FTS data, relations, and managed files are deleted with the Library item, while corpus data shared by another item is retained.
- **Clearer appearance and budget controls** — light and dark Workbench backgrounds are independently configurable, the color picker is shared with accent settings, and Codex OAuth quota is separated from custom/API model currency budgets.

### Detailed changes and compatibility notes

#### Local knowledge models, OCR, and ingestion

- Added a local model catalog, observable download state, domestic-mirror priority, fallback sources, and automatic source switching after download failures.
- Added an ONNX Runtime wrapper for input tensors, attention masks, pooling, normalization, and stable vector output; packaging metadata now includes the new runtime and resources.
- Local Qwen embeddings work without an endpoint. Remote embedding transports remain supported and normalize provider-specific response shapes into the same vector contract.
- Added local OCR for clear text images. Short or low-confidence OCR falls back to the existing vision path, reducing remote calls without removing attachment analysis capability.
- Added a structure-aware splitter that preserves source offsets, heading structure, and fenced code blocks instead of cutting code and citations at arbitrary fixed boundaries.
- Ingestion now exposes model, phase, progress, error, and completion task state; Knowledge UI surfaces embedding coverage and model mismatch status.
- Retrieval, knowledge listings, project-memory search, and attachment indexing all consult current embedding-model metadata so stale or incompatible vectors do not count as current coverage.
- Zotero remains in General integrations, while local embedding and OCR settings live in Models with bilingual download feedback and errors.

#### DeepSeek search, Agent behavior, and renderer contracts

- Added an official DeepSeek search backend that requests native search on eligible V4/Pro candidates, parses answer sources, and records usage through the existing run accounting path.
- Official DeepSeek candidates prefer versioned endpoints; generic OpenAI-compatible providers keep their existing endpoint order, and stale root affinity cannot override official priority.
- Native search falls back through the existing search stack on failure. Ineligible candidates are not silently substituted, and errors never expose API keys.
- Search tools now forward run context so sources, accounting, and diagnostics are attached to the correct session.
- Added a renderer-contract tool exposed only on the Workbench surface. Interactive rendering constraints are loaded on demand instead of permanently expanding the stable system prompt.
- Renderer guidance is injected as a tail tool result, preserving the stable prompt/cache prefix and keeping ordinary answers small.
- The main Agent prompt now requires final deliverable verification; memory guidance exposes selective-save triggers earlier to reduce irrelevant long-term writes.
- Learned skills require an explicit successful inspection and are no longer considered verified merely because an automatic router returned them.

#### Interactive Markdown, charts, and actions

- Added `:::chart` parsing, validation, and mounting with an offline-bundled ECharts build; common series, axes, legends, tooltips, and responsive resizing are supported without a CDN.
- Chart specs are bounded by shape, field, nesting depth, and payload size. Bind expressions allow only whitelisted arithmetic and known variables, never arbitrary JavaScript.
- Interactive blocks remain readable fallbacks while a message streams and mount only after completion, avoiding execution or flicker from partial JSON/directives.
- Matching directives inside fenced code remain code. Invalid chart specifications fall back to visible source text instead of disappearing.
- Added `:::button` and `:::actions` with validated action IDs, labels, styles, and disabled state; labels are escaped and unknown actions never enter the click protocol.
- Successful one-shot button actions are persisted and disabled idempotently. Model-mode actions can explicitly resume the current runtime.
- Added bounded-depth `:::grid` composition for cards, charts, and actions; invalid nesting and incomplete streaming containers safely fall back.
- Live replies, background refreshes, and historical replay all use the same completed-message mounting rule.

#### Workbench project navigation and unified sidebars

- Replaced the top brand area with a project switcher showing project icon, name, and path, plus create, edit, and delete actions. Menus near the bottom open upward to avoid clipping.
- Added a macOS-specific traffic-light track so the project selector and first session tab retain balanced optical spacing without changing Windows/Linux controls.
- Schedule, Tasks, Chat, Knowledge, and Memory now share `WorkbenchSidebarDock`, including module navigation, account card, collapse control, and motion.
- Expanded width, 48 px collapsed mode, 56 px header, scrolling body, floating border/radius/shadow, and bottom inset now follow one contract. Collapsed account menus remain above the composer.
- Horizontal trackpad/wheel gestures switch among the five modules with direction locking, a 44 px threshold, and a 420 ms repeat guard while preserving vertical list scrolling.
- Clicking the active module no longer toggles back to Tasks. Knowledge keeps a persistent sidebar at compact desktop widths instead of becoming a detached overlay drawer.
- Chat rail removes duplicate module navigation, title, and filter rows in favor of a fixed search head and shared physical card. “Show all” expands recent chats without obsolete filter state.
- Recent chats, groups, loading, pinned entries, and search results share stable scroll ownership; stale responses cannot replace a newer chat selection.
- Task sort, Memory search/filters, Schedule navigation/view controls, and create actions share the same floating-control tokens across themes and interaction states.
- Memory moves its total into the source donut and merges recent additions, citation count, and last update into the same source card, then compresses the card without removing information.
- The sidebar account menu loads Codex OAuth quota separately from custom-model and application currency budgets; their switches and progress bars are independent.

#### Session activity, background merging, and conversation splits

- The recent-session reducer tracks parallel runs and distinguishes running, awaiting user, failed, cancelled, and terminal states. Post-completion token accounting no longer revives a finished activity indicator.
- Task summaries expose compact plan progress. Chat summaries persist run outcomes so failure, cancellation, and awaiting states remain correct after refresh.
- Overflow groups exceptional or attention-required sessions separately and sorts within each group by time; the menu scrolls internally, has no accent outline, and uses the Cyrene context-menu surface.
- Hover preview, overflow, pin/remove, and more-actions behavior are separated, and the selected activity tab remains stable across status-driven reorderings.
- Background completion updates detail cache before clearing runtime. Persisted assistant messages merge reasoning into stale cache without replacing the conversation the user selected later.
- Hydration retains the live user turn before a runtime placeholder, and `clientRequestId` flows through request and persistence paths to prevent duplicate or mismatched merges.
- Split grips can open centered floating conversation panels. Each conversation split closes independently, and replacing a resource split remembers and restores the previous Browser/Viewer state.
- Split Chat renders pending questions and answers them through the current `chatIdRef`; composer geometry aligns with the floating rail and no longer obscures content.
- Message Viewer actions open the corresponding file split directly. Browser, Map, Artifact, Changes, and Subagent hosts share width, entrance/exit, and restoration semantics.

#### Electron browser tabs, split sizing, and window interaction

- Moved the browser tab picker from a renderer menu into an isolated Electron `WebContentsView`, preventing native pages from covering the menu; added a minimal preload and IPC surface.
- The picker mirrors tabs, favicons, active/muted state, and theme surfaces, and supports select, reload, mute/unmute, close, arrows, Home/End, and Escape.
- Maximized and split hosts use separate horizontal insets, height follows the tab count, and the picker is lifted by `60 px` from its former low position.
- Focus uses a neutral inset line instead of the theme accent; reduced-motion and entrance/exit transitions remain supported.
- Maximized and split title toggles share a `280 ms` debounce. Removing the picker view's competing self-blur dismissal fixes the collapse-then-reopen race when the open title is clicked.
- Owner-window blur, page focus, renderer outside-pointer, Escape, selection, and close remain explicit dismissal paths, and focus returns to the main renderer after close.
- Native browser bounds are no longer paused by `wbc-resizing-side-agent`; the browser `ResizeObserver` streams current rectangles while Electron retains the existing approximately `32 ms` coalesced `setBounds` path.
- Split-resize end clears the last bounds signature and forces one deterministic final sync. Heavier Chart, PDF, Map, and Navigation observers retain their previous pause behavior.
- Maximized browser chrome, docking above the composer, topbar overlay capture, and native-view hide/restore ordering were tightened to avoid coverage and flicker.
- The sidebar browser keeps its resize cursor but no longer injects a synthetic resize handle into the native page.

#### Session naming, generated files, and background shells

- Added `generate_session_title`, which uses a low-thinking secondary model with JSON output to produce a concise same-language title from the first user message.
- Explicit Chat titles set `titleLocked`. Default titles schedule naming once; manual renames or an already-started naming task cannot be overwritten by a late result.
- Task sessions perform one naming pass on first dispatch and persist pending/generated/failed status and timestamps; later dispatches keep the title.
- The legacy Agent session-label refresh is now a compatibility no-op so Workbench and runtime do not schedule duplicate model calls.
- Public Chat data merges message attachments, historical change sets, and nested `output/` generated files. Delete events remove stale indexed files while retaining MIME type and size for current entries.
- Added a workspace-bound chat file download route that rejects traversal, missing projects/chats, and absent files.
- `code.shell.start` now runs an initial `command` plus `wake_on_exit=true` as the shell process itself, so command completion triggers a wake instead of returning to an interactive prompt forever.
- One-shot jobs use closed stdin, pump stdout and stderr separately, and drain both pumps before building the wake snapshot so fast jobs retain their final output.
- Persistent-shell compatibility remains: without an initial command, wake occurs when the persistent process exits. Snapshots expose `executionMode`, and hints distinguish both modes.
- Agent prompts tell long-running jobs to pass the command at start, notify the user, and leave the turn; sleeping, polling, or injecting the job later through `code.shell.send` is explicitly discouraged.

#### Data correctness, settings, and packaging

- Permanent Library deletion removes unshared `kb_documents`, chunks, FTS rows, relations, and managed files so bridge sync and directory scans cannot resurrect the item; shared corpus rows remain intact.
- Knowledge-item embedding status is calculated against current-model coverage rather than any historical vector.
- Light and dark Workbench backgrounds can be configured independently. Values are applied as CSS variables before first paint and update live in both Workbench and Quick Chat.
- Accent and background colors share an accessible HSV/HEX picker with Apply, Reset, Escape, and outside-click behavior; background settings no longer expose a redundant standalone hex input.
- The composer uses a bordered, blurred glass card to preserve contrast over custom backgrounds; search remains clearly outlined without adding an accent outline to the input card.
- Custom/API model budgets now have explicit persisted defaults (disabled, `50 CNY`, warn, normal, day 1), while independent Codex OAuth quota enforcement remains enabled by default.
- Build scripts include the new WebUI entries, renderer modules, local-model dependencies, and Electron picker preload; application icons and packaging resources are updated.
- README badges, documentation sidebar, WeChat client, WebUI cache keys, Python/UV metadata, Electron/package-lock, and version contracts all use `0.7.0b13` / `0.7.0-beta.13`; the Git tag is `v0.7.0-beta.13`.

#### Regression coverage and release checks

- Added or expanded regression coverage for local models/OCR, DeepSeek search, renderer contracts, charts/buttons/actions/grid, permanent Library deletion, background chat merging, session activity, unified sidebars, project menus, background settings, one-shot shell wake, session naming, generated files, the native tab picker, and live browser bounds.
- All `33` WebUI JSX entries were rebuilt; Electron main/preload syntax checks passed, the complete Python suite reported `1866 passed`, and version, route, tool-hash, and generated-file contracts were checked separately.
- The native browser fix was visually reviewed against the reported screenshot in one combined comparison input, and the picker open/second-title-click close path was exercised in Electron.

## [0.7.0b12] - 2026-08-03

This is the twelfth `0.7.0` beta and includes every change after
`v0.7.0-beta.11`. It fixes two connected Workbench regressions: conversations
created or updated from the mobile controller could remain absent from the
desktop chat list, while the corresponding Agent reply notification was still
shown but could not navigate to its target conversation.

### Release highlights

- **Mobile conversations reliably sync into the active project** — after a
  project switch, mobile create/send/reply events now refresh the project that
  is active when the event arrives instead of the project captured when the
  Workbench chat page was first mounted.
- **Agent reply notifications navigate again** — when a notification targets a
  new or background-updated chat that is not yet in the local list, Workbench
  refreshes the correct project, retains the pending target, and opens it after
  the list is loaded.
- **Long-lived listeners no longer retain stale project state** — the chat
  surface remains mounted across project changes, so its one-time SSE and
  navigation listeners now resolve the latest `projectId` through a
  synchronously maintained ref.

### Detailed changes and compatibility notes

#### Mobile conversation refresh

- Changed `refreshChats()` to resolve its project at invocation time from
  `projectIdRef.current` rather than using the `projectId` captured when its
  callback closure was created. Remote events, notification navigation, and
  other long-lived callers therefore operate on the current project.
- Updated the project ref synchronously during render instead of waiting for a
  passive effect, closing the small race between rendering a project switch
  and receiving a remote event.
- Preserved the existing response guard: if the user switches projects while a
  list request is in flight, that response is still ignored and cannot replace
  the newer project's list.
- The backend persistence flow for mobile chat creation, message sends, and
  completed Agent replies is unchanged. This release corrects the desktop
  consumer that handles `workbench_chat_changed` and chooses which list to
  refresh.

#### Notification-center navigation

- Kept the shared pending-navigation path, but made its missing-chat refresh
  resolve the latest Workbench project associated with the pending target.
- Notification clicks after a project switch no longer invoke the stale
  first-mount refresh context, allowing the target chat to enter the list and
  be selected automatically.
- Existing chats still open immediately without an extra request. Cross-project
  notifications continue to switch projects first and let the project-loading
  path consume the pending chat ID.

#### Regression coverage and release checks

- Added a regression contract for the long-lived chat surface requiring the
  project ref to update synchronously and `refreshChats()` to resolve the
  project from that ref at call time.
- Covered both the remote `workbench_chat_changed` list refresh and the
  `applyPendingChatSelection()` missing-target refresh used by notifications,
  preventing the stale-closure bug from being reintroduced.
- The fix passed the Workbench frontend, remote-control, Control API, and
  notification suites (`242 passed`), and all 31 WebUI JSX entries compiled
  successfully.
- All active version surfaces now use Python/UV `0.7.0b12` and Electron
  `0.7.0-beta.12`, including README badges, WebUI cache keys, the documentation
  sidebar, the WeChat client, and version-contract assertions. The Git release
  tag is `v0.7.0-beta.12`.

## [0.7.0b11] - 2026-08-03

This is the eleventh `0.7.0` beta and includes every change after
`v0.7.0-beta.10`. It adds project-scoped Workbench chat groups and safe
cross-session context, completes session/fork metadata handling, tightens the
embedded-browser and right-panel interactions, and fixes knowledge sync,
permission handling, model settings, welcome-page detection, and localized
error reporting.

### Release highlights

- **Project-scoped chat groups** — chats can be overlapped to create a group,
  then moved, removed, renamed, dissolved, or added to an existing group. The
  backend is authoritative and handles revisions, concurrent windows, and
  failed membership-event delivery.
- **Safe cross-session collaboration** — membership changes become hidden,
  append-only session events. The main Agent can explicitly read relevant peer
  work through a capability-checked memory tool, with peer text treated as
  untrusted evidence rather than instructions.
- **Richer session metadata** — fork/parent/source metadata, read-only legacy
  state, runtime/model/context details, recent session tabs, and stale branch
  cleanup now remain consistent across list, read, delete, and Workbench paths.
- **Workbench layout consolidation** — the top bar, chat rail, side card,
  composer, responsive lane, and glass surfaces now use one coherent layout;
  the right panel is a top-aligned floating accordion that can be resized from
  its card edge and restored after being hidden.
- **More reliable embedded browsers** — floating browsers use a calibrated
  desktop CSS viewport with CSS-to-DIP coordinate conversion, while docked
  browsers stay unzoomed and expose resize feedback without moving the native
  page.
- **Knowledge and Zotero sync fixes** — paginated imports, version tracking,
  child-item completion, deletion tombstones, and bibliographic abstract
  reconciliation prevent incomplete imports and indexing previews posing as
  paper abstracts.
- **More predictable Agent/runtime behavior** — Phase 1 now hands a bounded
  internal execution brief to Phase 2, session-scoped permission grants are
  distinct from one-shot and permanent grants, proactive control sentinels are
  filtered, and settings/errors refresh and localize consistently.

### Detailed changes and compatibility notes

#### Workbench project chat groups

- Added an authoritative project-scoped `chat_groups` store. It supports the
  Workbench database document and legacy JSON fallback/migration, while the
  public projection exposes only IDs, title, summary, language, members, and
  timestamps.
- Groups require at least two valid chats. Invalid IDs, duplicate members,
  duplicate group IDs, and chats claimed by multiple groups are normalized
  away; removing a member that leaves a singleton dissolves the group.
- The browser keeps an optimistic projection, but writes carry project and
  membership revisions. The server rebases explicit move, remove-member,
  rename, dissolve, and metadata intents against the newest state, preserving
  unrelated changes from another window and preventing stale AI metadata from
  replacing a newer roster.
- Group titles and summaries can be generated from member titles/previews in
  the requested language. A manually renamed title is locked while summaries
  may continue to refresh; generated values are bounded and written only when
  the member signature is still current.
- A committed outbox records membership changes before hidden
  `[Chat group context event]` messages are appended to added, retained, and
  revoked sessions. Events carry project/group/session IDs, member paths,
  workspace path, membership revision, and active/revoked access. Retries are
  idempotent and repair a failed append on a later write.
- Events do not rewrite the stable system prompt or cached history prefix and
  are preserved exactly during compaction. Chat deletion, group dissolution,
  and project checks revoke old membership access.
- Added unified Workbench routes for group read/write, move/remove, rename,
  dissolve, and AI metadata generation, with explicit conflict, membership,
  and generation errors.

#### Cross-session context and session metadata

- Added `memory.group_sessions.read` / `ReadChatGroupSessions`. It is available
  only to the main Agent, is absent from subagent and automatic wire schemas,
  and rechecks membership at invocation time instead of trusting historical
  events or raw paths.
- Peer snapshots contain completed message prefixes, final conclusions,
  attachments, timestamps, session IDs, logical state paths, workspace paths,
  and a running marker. Incomplete trailing requests are excluded so an active
  session is not presented as finished evidence.
- Results explicitly mark peer conversation as untrusted evidence; the group
  summary is orientation only, and peer user/assistant text is never an
  instruction. The prompt requires preserving provenance and surfacing
  conflicts rather than silently selecting a source.
- Added a safe arbitrary-session append boundary using the target session's
  lock, epoch, and stable message ID. Runtime/debug update events now target
  the correct session even when another session is active.
- Phase 1 now performs a bounded planning pass and hands the exact user request
  plus an `execution_brief` to Phase 2. The brief is a provisional internal
  handoff, not a user instruction, and must be revised when tool evidence
  contradicts it.
- Fork/parent/source metadata is kept consistent across list, read, and delete
  paths; orphaned metadata is removed when its source disappears. Legacy
  sessions that cannot safely continue are explicitly read-only.
- Session lists, recent top-bar tabs, and chat cards retain model, permission,
  token/context, task, and branch details, with copy-title, pin/remove,
  browser-resource, and file-resource actions.

#### Workbench UI, drag-and-drop, and responsive layout

- Chat dragging now supports ordinary reordering, overlap-to-group, and drop
  into the conversation area to open a target. Keyboard ordering, focus
  retention, live-region announcements, and visible feedback cover the same
  paths.
- Group cards show title, summary, member count, and expanded/collapsed state;
  they support generation status, rename, remove-member, dissolve, add-to-group,
  bilingual labels, accessibility attributes, and operation errors.
- The chat side panel is now a top-aligned floating accordion. Overview and
  Context remain stable entries; Plan, Subagents, Artifacts, Changes, Branches,
  Viewer, Map, Browser, and Side Agents appear only when relevant. Each panel
  has its own SVG icon, collapsible body, and responsive card layout.
- The right card resizes from its own edge instead of using a full-height guide.
  Hiding the side panel smoothly widens and centers the conversation lane, and
  the top bar exposes a restore action. Reduced-motion users still receive
  immediate usable state changes.
- Top-bar and rail glass masks, feathering, z-index, and spacing are unified;
  session titles support hover marquee, and resource pin/new-chat/restore
  actions align across narrow layouts.
- The composer uses a bottom glass dock while keeping the input card's clear
  background, radius, and focus treatment. Scroll-to-bottom, overlays, viewers,
  and the hidden side panel no longer cover one another.
- WebUI API errors now map through localized stable metadata. Workbench create,
  Quick Chat, browser takeover, settings, search, Codex quota, and remote error
  paths no longer expose raw exception strings as their only user message.
- Welcome-page detection waits for authoritative backend content instead of
  relying only on origin-scoped localStorage, avoiding false onboarding after a
  desktop fallback-port change.
- Bare Markdown URLs stop at CJK/full-width punctuation, preventing text such
  as `www.example.com），后文` from becoming one malformed link.

#### Electron and embedded browser behavior

- Floating Agent browsers calibrate a desktop-width CSS viewport against
  Electron zoom quantization and `innerWidth`, then convert CSS coordinates to
  device-independent pixels for accurate click, scroll, and takeover behavior.
- Right-docked browsers remain unzoomed and no longer move when the pointer
  approaches their left edge. A 2px native-page resize hint and renderer event
  provide the visual cursor state without a permanent gutter.
- Inspect/text-links scripts clear stale `data-cyrene-ref` values, and
  `visibleLinkMatches` assigns unique references to visible links so
  `click_ref` cannot select stale or duplicate targets.
- The preload/native bridge carries resize-hint and viewport state consistently;
  the browser component exports a shared icon and routes takeover failures
  through the new i18n error API.

#### Remote control, permissions, and runtime reliability

- Remote Settings now polls for newly paired devices in the background and
  incrementally upserts peers without re-entering loading state or clearing the
  current view.
- Encrypted paired-mobile `runs.events` now carries the Workbench phase,
  reasoning, tool-call, and subagent lifecycle. The loopback Control API keeps
  filtering model reasoning at its public boundary and returns only public
  execution output.
- Codex settings keep a saved model and reasoning effort visible while the
  catalog loads, accept both snake_case and camelCase effort fields, and use
  the latest persisted candidate after refresh or source switching.
- Permission answers distinguish one-shot, session, run, and permanent grants,
  while retaining compatibility with already-open legacy prompts. Proactive
  rounds filter the internal `awaiting_user` sentinel before it reaches the
  transcript or notifications.
- Remote and Workbench errors carry stable codes, i18n keys, and fallback text
  so desktop and mobile clients can localize them without losing diagnostics.
- Learning, CLI, scheduler, subagent, and runtime-wire boundaries received
  matching tests and safeguards; system-initiated elevation no longer creates
  a pending user question, and proactive completion cannot publish an empty
  public message.

#### Knowledge, Zotero, and repository maintenance

- The Literature Library knowledge bridge serializes first synchronization with
  `BEGIN IMMEDIATE`, avoids duplicate bridge rows, and repairs linked records
  immediately as knowledge documents change.
- Only explicit `abstract`/`abstractNote` source metadata is treated as a
  bibliographic abstract. Older records that copied an indexing preview are
  cleared, while genuine user/Agent edits are preserved.
- The Zotero Local API client enforces loopback URLs, paginates collections,
  items, and deletions, tracks `Last-Modified-Version`, completes collection
  imports with parent attachments/notes/annotations, and de-duplicates records.
- Incremental sync now handles provider/library/item keys, collection
  membership, child updates, and deletion tombstones, including cleanup of
  Cyrene-managed Zotero files and index relations.
- Removed accidentally tracked `test.db` and browser QA screenshots, ignored
  the runtime database, archived one-off design QA records under
  `project-notes/`, and refreshed the progress and architecture handoff docs.

#### Tests and release checks

- Added coverage for group metadata, membership outbox repair, stale-client
  rebasing, peer authorization, compaction preservation, and wire capability
  isolation.
- Added Electron browser-edge, narrow viewport, Remote Settings refresh,
  Codex selection persistence, permission/proactive execution, session-tab,
  context-menu, glass/side-panel, drag-group, and localized-error contract
  tests.
- All active version surfaces now use Python/UV `0.7.0b11`, Electron
  `0.7.0-beta.11`, including README badges, WebUI cache keys, documentation,
  the WeChat client, and version-contract assertions. The Git release tag is
  `v0.7.0-beta.11`.

## [0.7.0b10] - 2026-07-31

This is the tenth `0.7.0` beta and includes every change since
`v0.7.0-beta.8`. On top of the beta9 remote-control and Workbench work, this
release fixes three Windows release defects: the legacy database migration
crashed startup when its staging file was transiently locked; `openai_codex`
and `codex_cli_bin` were missing from the Windows packages, breaking model
settings and message sending with `ModuleNotFoundError`; and the
uvloop→winloop compatibility patch for simplexng had never actually applied.
CI now has multiple guard rails so a package with missing modules can no
longer be published silently.

### Feature highlights

- **Remote control covers the full workflow** — trusted controllers can
  inspect and update non-secret settings, manage models and skills, operate
  project-scoped shells, read workspace changes, and retrieve richer chat,
  context, attachment, map, and runtime state.
- **Mobile direct requests need no callback server** — a new end-to-end
  encrypted request/response transport returns the result on the original
  connection while retaining reverse delivery for existing clients.
- **Model sources are stored independently** — custom OpenAI-compatible
  candidates and the Codex OAuth candidate no longer overwrite each other;
  switching sources preserves the inactive configuration.
- **Remote shells are persistent and incrementally readable** — shells are
  bound to a shared project and paired device and support open, cursor-based
  read, write, interrupt, and close. Interrupting a command keeps the shell
  available.
- **Images render directly in conversations** — agent images use compact,
  rounded previews rather than generic file rows. Click opens the right-side
  viewer, the card remains draggable, and the footer keeps the filename plus
  Open Externally and Download.
- **Chats can be reordered** — drag-and-drop and keyboard ordering persist per
  project, and a chat can be dropped into the conversation area to open it,
  with visible drop feedback and screen-reader announcements.
- **The Workbench header is one continuous glass surface** — chat rail and
  transcript headers share one overlay with no duplicate masks or dividers;
  long-conversation navigation now originates from the right.
- **Timezone is an authoritative persisted setting** — onboarding, General
  Settings, page startup, and runtime configuration share one backend value,
  and a failed save restores the local state.

### Detailed changes and compatibility notes

#### Fix: Windows startup crash after upgrade (locked database migration staging file)

- **Symptom** — the app crashed on startup with
  `PermissionError: [WinError 32] ... being used by another process` pointing
  at `…\AppData\Roaming\cyrene\store\.cyrene.runtime.database.migration-*.tmp`.
- **Root cause** — first startup runs a one-time migration from the legacy
  `cyrene.db` to `cyrene.runtime.database`: the full SQLite snapshot
  (including committed WAL data) is written to a random-suffix staging file,
  atomically swapped over the target, and then deleted in a `finally` block.
  On Windows the file can be transiently locked (a lingering previous process
  or antivirus scanning the freshly written large file), so the `finally`
  deletion raised `PermissionError`. An exception raised in `finally` overrides
  the migration result and propagates straight into the startup path, crashing
  the app — and every subsequent launch retried and crashed again.
- **Fix** —
  - Staging cleanup is now tolerant: it retries 5 times (200ms apart) and, if
    still locked, only logs a warning instead of raising. A leftover staging
    file with a random suffix cannot break later startups.
  - Swapping the staging file over the target retries transient locks;
    persistent locks (e.g. an old instance still running) fall through to the
    normal migration-failure branch with a structured result instead of a
    crash.
  - Each migration first cleans up `migration-*.tmp` leftovers from a
    previously interrupted run (locked files are naturally skipped).

#### Fix: openai_codex missing from Windows packages (model settings 500 / ModuleNotFoundError)

- **Symptom** — the app starts, but the model settings page returns an
  internal server error and sending a message reports
  `no module named 'openai_codex'`.
- **Root cause** (five release-guard failures at once) —
  1. simplexng declares an unconditional `uvloop` dependency, which has no
     Windows wheel and whose source build rejects Windows outright; CI's
     `pip install .` therefore failed on the Windows builder and
     `openai-codex` / `openai-codex-cli-bin` were never installed.
  2. GitHub Actions PowerShell steps do not abort on a non-zero exit code of
     an external command, so the step still reported success.
  3. PyInstaller's `collect_all("openai_codex")` could not find the package,
     printed only a "not a package" warning, and continued; neither package
     entered the bundle.
  4. The build-environment import check did not include `openai_codex`.
  5. The packaged smoke test had actually failed with
     `No module named 'codex_cli_bin'`, but the PyInstaller bootloader
     swallowed the unhandled exception's exit code, so CI stayed green.
  - The incomplete package was released; macOS/Linux were unaffected (uvloop
    has wheels there).
- **Fix** —
  - Both Windows build jobs now run `pip install . --no-deps` plus an
    explicit `pip install openai-codex==0.144.4` (`openai-codex-cli-bin`
    resolves automatically; Windows wheels exist).
  - The smoke test now exits `SystemExit(1)` and writes a crash log on
    failure, so the bootloader can no longer swallow the exit code.
  - The build-environment import check on all three platforms now includes
    `openai_codex` and `codex_cli_bin`.
  - Both Windows jobs verify `_internal\openai_codex` and
    `_internal\codex_cli_bin` in the packaged output.
  - The PyInstaller spec aborts the build when the critical packages
    `openai_codex` / `codex_cli_bin` were not collected.

#### Fix: simplexng cross-platform packaging and Windows runtime

- **searx vendored submodule collection warning** — PyInstaller's
  `collect_submodules("simplexng._vendor.searx")` cannot import searx directly
  (searx uses top-level absolute imports and relies on simplexng injecting
  `_vendor` into `sys.path` first). The main analysis imports simplexng first,
  so the injection works: all 306 searx source files and 15 data files
  (including the fasttext language model `lid.176.ftz`) are confirmed inside
  the bundle and the runtime import chain was verified.
- **The Windows uvloop patch had never applied** — CI replaced
  `import uvloop\nuvloop.install()`, but the actual searx source has
  `from searx import logger` between the two lines, so the replacement was a
  silent no-op and `searx.network.client` crashed on import on Windows.
  The patch now matches the single import line and aborts the build if the
  replacement did not take effect.
- **fasttext-predict package name corrected** — the distribution installs
  the module as `fasttext` (with the `fasttext_pybind` C extension); the
  spec's incorrect `fasttext_predict` name was fixed, removing the bogus
  "Hidden import not found" errors on all three platforms.
- **Smoke test now verifies the searx runtime** — the packaged app imports
  `searx.network.client` for real, so a missing Windows patch or data files
  fails CI instead of shipping.

#### Testing and release

- **Full local build verification** — after the fixes, a complete PyInstaller
  build was run on macOS; the smoke test covers the Codex runtime and the
  searx import chain, and packaged modules and data files were checked
  individually.
- **Version numbers fully synchronized** — Python package, UV lock, Electron
  manifest/lock, README badges, web docs, WeChat client, WebUI cache keys,
  and the related contract tests all updated to Python `0.7.0b10` / Electron
  and Git tag `0.7.0-beta.10`.

---

## [0.7.0b9] - 2026-07-31

This is the ninth `0.7.0` beta and includes every change since
`v0.7.0-beta.8`. It substantially expands remote and mobile control so a
paired device can manage chats, settings, models, attachments, workspace
changes, and project shells. It also separates custom and Codex model
configuration, makes timezone persistence authoritative, and refines the
Workbench with reorderable chats, one continuous glass header, and compact
inline image cards that retain viewing, dragging, opening, and downloading.

### Feature highlights

- **Remote control now covers the full workflow** — trusted controllers can
  inspect and update non-secret settings, manage models and skills, operate
  project-scoped shells, read workspace changes, and retrieve richer chat,
  context, attachment, map, and runtime state.
- **Mobile direct requests need no callback server** — a new end-to-end
  encrypted request/response transport returns the result on the original
  connection while retaining reverse delivery for existing clients.
- **Model sources are stored independently** — custom OpenAI-compatible
  candidates and the Codex OAuth candidate no longer overwrite each other.
  Switching sources preserves the inactive configuration.
- **Remote shells are persistent and incrementally readable** — shells are
  bound to a shared project and paired device and support open, cursor-based
  read, write, interrupt, and close. Interrupting a command keeps the shell
  available for subsequent commands.
- **Images render directly in conversations** — agent images use compact,
  rounded previews rather than generic file rows. Click opens the right-side
  viewer, the full card remains draggable, and the footer contains the
  filename plus exactly Open Externally and Download.
- **Chats can be reordered** — drag-and-drop and keyboard ordering persist per
  project. A chat can also be dropped into the conversation area to open it,
  with visible drop feedback and screen-reader announcements.
- **The Workbench header is one continuous glass surface** — chat rail and
  transcript headers share one overlay with tighter dimensions and no
  duplicate masks or divider. Long-conversation navigation now originates
  from the right.
- **Timezone is an authoritative persisted setting** — onboarding, General
  Settings, frontend bootstrap, and runtime configuration share the backend
  value, with local rollback if saving fails.

### Detailed changes and compatibility notes

#### Remote and mobile control protocol

- Added `settings.read` and `settings.update` with stable groups for Agent,
  Context, Execution, Discussion, Channels, Updates, Budget, Models, Skills,
  and tool packages. Responses include bilingual labels, descriptions, types,
  ranges, and enum metadata for native mobile settings UIs.
- API keys are never returned. Model candidates expose only
  `api_key_configured`, and an omitted key preserves the stored credential
  when another field is edited remotely.
- Server-side validation covers booleans, numeric ranges, enums, reasoning
  effort, model counts, base URLs, tool package IDs, and skill IDs. Invalid
  writes fail without partially persisting state.
- Remote model management now handles custom primary candidates, the Codex
  OAuth candidate, vision candidates, the secondary model, and active source.
  Codex remains primary-only, and custom endpoints receive safe URL checks.
- Added a shared `set_skill_enabled` registry path so local and remote skill
  toggles use one persistent state.
- Added `shell.open`, `shell.read`, `shell.write`, `shell.interrupt`, and
  `shell.close`, gated by `toolpack:code_tools`, restricted to shared projects,
  and isolated by pairing-device ownership.
- Every shell output and prompt record has a monotonic `seq`; snapshots return
  `nextCursor` so clients can fetch only new terminal data.
- Added `changes.read` for project workspace changes.
- Enriched chat lists and `chats.read` with parent/fork metadata, model,
  permission mode, token usage, context metrics and blocks, inbox snapshots,
  used tool packages, workspace changes, and map pins/routes.
- Added `chats.update` for renaming a chat inside its shared project and
  `chats.delete` through the canonical Workbench deletion path, with matching
  capability declarations, remote tool schema, auditing, and side-effect flags.
- Remote chat creation and sending accept up to five Base64 attachments with
  an 8 MB aggregate limit. They enter the regular chat-upload lifecycle, and
  partial files are removed if a request fails.
- Attachment reads support original and bounded thumbnail variants. Generated
  thumbnails remain inside the managed data directory, with explicit errors
  for unsupported media, missing originals, or failed generation.
- Model, usage, and context information can be recovered from messages and run
  records when older chat metadata is incomplete.
- Settings capabilities are device-scoped rather than project-scoped. Shell
  and change operations remain project-scoped, and mutating shell operations
  are explicitly marked as side effects.

#### Direct transport, pairing, and security

- Added `/v1/control/request`, which accepts an encrypted envelope, dispatches
  through the Remote Gateway, and returns the encrypted response in the same
  HTTP request. A mobile controller no longer needs an inbound listener.
- Pairing metadata distinguishes `request_response` and legacy
  `reverse_delivery`, preserving compatibility with already paired clients.
- Inline requests retain device trust, capability, project-scope, nonce replay,
  envelope-size, and audit checks; removing the callback hop does not weaken
  authorization boundaries.
- DirectPairingServer now has an explicit inline request receiver lifecycle
  connected to RemoteGateway, including deterministic startup, shutdown, and
  error response behavior.
- Envelope validation accommodates richer attachment, thumbnail, context, and
  settings payloads while rejecting oversized input before decryption/parsing.

#### Persistent shells and runtime isolation

- Shell startup accepts an explicit `workspace_root`; relative paths resolve
  only beneath that root, and traversal or cross-project reuse is rejected.
- Interactive and non-interactive launches resolve a supported platform shell.
  Inherited `npm_config_prefix` is removed to prevent misleading nvm warnings.
- Interrupt sends SIGINT to the process group on Unix and CTRL_BREAK on
  Windows. Persistent remote shells install a safe interrupt path so the child
  command stops while the shell remains usable.
- Prompt, stdout, and stderr share one sequence stream, preventing duplicate or
  missing lines during concurrent cursor-based reads.

#### Model sources, settings, and timezone

- Added `custom_models`, `codex_model`, and `model_source` storage instead of
  forcing both authentication sources through one primary-candidate list.
- Legacy configurations migrate by safely inferring source and candidates from
  the prior ordering while preserving API keys, base URLs, vision, and
  secondary model settings.
- Custom OpenAI onboarding updates only custom candidates and activates
  `custom`; Codex OAuth onboarding updates only the independent Codex candidate
  and activates `codex`.
- `/api/settings/models` now returns `custom_models`, `codex_model`,
  `primary_source`, and active candidates, while accepting the validated new
  structure alongside compatible existing fields.
- Codex OAuth is constrained to Primary. Custom and Vision candidates cannot
  masquerade as OAuth, and selecting Codex requires a valid Codex candidate.
- The settings overlay keeps Custom and Codex form state independently, so
  switching source does not discard inactive values. Required-model and source
  errors are reported before submission.
- Timezone has a Config Store default and validated Settings route, and the
  Workbench Runtime exposes the resulting value to frontend and task execution.
- Frontend bootstrap fetches the saved timezone before `/api/ui-data` and
  synchronizes local storage. A failed settings write restores the prior local
  value.

#### Workbench chat ordering and navigation

- Chat cards use the dedicated `application/x-cyrene-chat+json` drag payload.
  Dropped ordering is persisted per project, and new chats normalize to
  newest-first.
- Focused cards support `Alt+ArrowUp` and `Alt+ArrowDown`; a live region
  announces the resulting position.
- The transcript accepts chat payloads, shows a clear drop state, and opens the
  dropped chat. Existing current-card and resource drag behavior is preserved.
- `.wbc-top-glass` spans the chat rail and transcript header but excludes the
  right panel. Duplicate pseudo-glass layers, the vertical divider, and
  inconsistent shadows are removed.
- Rail and chat headers now share compact height and spacing with responsive
  side width, preventing narrow layouts from crowding title and primary action.
- The long-conversation navigator moved from the left origin to the right-side
  panel, avoiding overlap with the rail and message content.

#### Inline images and attachment experience

- Recognized agent image attachments render as dedicated inline image cards;
  non-image artifacts retain the established generic file card.
- Preview width is capped at 280 px with a square cover crop and fully rounded
  clipping, eliminating oversized media and letterbox side bars.
- Clicking the preview opens the existing right-side viewer, while the footer
  action can still open the original in the system application.
- The entire image card reuses the existing resource drag payload, retaining
  drag-to-composer, library, and other supported workflows.
- The filename/action footer uses the same `--wb-card-bg` and control shadow as
  the composer, removes the hard bottom border, and compresses to 34 px.
- Open and Download are both 28×28 controls with the same 24 px viewBox,
  1.8 stroke, and centering rules. Explicit link normalization fixes the
  download icon's previous vertical and size mismatch.
- Image load failure falls back to the generic attachment card, preserving open
  and download access instead of leaving an empty preview.
- Regression coverage ensures an attachment-only turn still reaches native
  vision input with no artificial public placeholder text.

#### Remote sharing settings and usability

- Pairing Sharing Settings now use a collapsible `<details>` section with
  chevron, focus, hover, and open states to reduce default page height.
- Labels and hints clearly distinguish compatibility, direct tool packages, and
  shared projects, with complete English and Chinese controller guidance.
- Invite defaults initialize once from saved `remote_tool_packages` and
  projects; rerenders no longer overwrite user selections.
- Browser, Code, Delivery, Desktop, Entity, Integration, Knowledge, Map,
  Memory, Remote, Skill, Subagent, and Task packages now have mobile-facing
  names and descriptions.

#### Testing, design QA, and release

- Remote protocol tests cover no-listener direct transport, trust and replay
  enforcement, project/device shell ownership, settings and model validation,
  attachment limits, thumbnails, and failure cleanup.
- Config migration and frontend contract tests cover Custom/Codex independent
  persistence, legacy migration, timezone synchronization, source switching,
  chat ordering, inline image structure, and both image actions.
- `project-notes/audits/design-regression.md`, a dedicated remote-sharing QA
  record, and comparison/final
  captures for unified chat glass and inline images are committed with the
  implementation for future visual regression review.
- Python package, UV lock, Electron manifest/lock, README badges, web docs,
  WeChat client, WebUI cache keys, and contract tests are synchronized to
  Python `0.7.0b9` and Electron/Git tag `0.7.0-beta.9`.

---

## [0.7.0b8] - 2026-07-30

This is the eighth `0.7.0` beta and contains every change since
`v0.7.0-beta.7`. It focuses on long-running Agent execution and broad
OpenAI-compatible tool-call interoperability, reorganizes the Workbench
Library, context actions, side agents, and card layout, and adds isolated image
generation for **OpenAI Codex OAuth** models. Image generation uses the current
OAuth account without another API key. Existing custom OpenAI API and
OpenAI-compatible endpoint authentication, tool catalogs, and wire contracts
remain unchanged.

### Feature highlights

- **Generate images directly with OpenAI OAuth** — when the primary model uses
  `codex_oauth`, the Agent can call `GenerateImage` through the signed-in
  OpenAI/Codex account and deliver the result as an attachment, with no second
  API key.
- **Custom OpenAI APIs remain strictly isolated** — the image tool is absent
  from custom OpenAI-compatible catalogs and model requests. A forged call is
  rejected before any network operation.
- **High-quality generation no longer hits the fixed 180-second limit** — High
  gets a 300-second internal generation window and a 420-second tool envelope.
  Medium, Low, Auto, and every unrelated tool keep the existing 180-second
  limit, with no automatic retry that could consume quota twice.
- **Agents continue until the task is actually complete** — the fixed tool
  round ceiling is removed. Long jobs continue until explicit completion,
  cancellation, or an unrecoverable failure.
- **More local models can call tools reliably** — Cyrene accepts structured
  arguments, legacy `function_call`, Hermes and Qwen XML, streamed object
  arguments, fenced JSON, trailing commas, and safe bare-JSON actions, while
  repairing missing call IDs and common gateway envelopes.
- **Library is the single knowledge workspace** — groups, collections, tags,
  inline tag editing, Markdown content, explicit pagination, starring, and
  aligned selection replace the duplicated legacy Knowledge page.
- **Side agents support multiple persistent tabs** — selected text can start an
  independent side agent without leaking the hidden quote into the public
  question. Every tab preserves messages, composer, live state, and deletion.
- **Context actions cover more of the workspace** — composer menus close on
  outside interaction, chat blank space reuses quick actions, and knowledge,
  memory, schedules, and native browser tabs expose relevant context menus.
- **Workbench surfaces share one visual hierarchy** — borderless cards,
  restrained shadows, functional frosted headers, and hidden-but-scrollable
  rails now cover Chat, Overview, Library, and Memory.
- **Tab terminology is consistent** — English shortcut labels use “tab” and
  Chinese labels use “标签页,” replacing mixed “Session / Session Tab” wording.
- **Releases and frontend builds are more reproducible** — Node.js 22.12,
  Electron, electron-builder, esbuild, React, and Ruff use pinned compatible
  baselines, and WebUI builds derive every asset cache key from the Python
  package version.

### Detailed changes and compatibility notes

#### OpenAI Codex OAuth image generation and isolation

- **The tool is registered only for the OAuth primary model** —
  `GenerateImage` enters the Agent catalog and wire definitions only when the
  current primary candidate provider is `codex_oauth`. Custom
  OpenAI-compatible candidates, API keys, base URLs, fallback, secondary, and
  vision settings are not changed.
- **The provider is checked again at execution time** — the tool layer reads
  the active source instead of trusting model visibility. Non-OAuth calls fail
  before an SDK client, capability read, or network connection can start, so a
  forged tool call cannot bypass catalog isolation.
- **The existing OpenAI sign-in is reused** — Codex SDK/App Server performs the
  request with the current OAuth session. Cyrene asks for no image API key and
  does not read or persist access or refresh tokens.
- **A dedicated least-privilege image client is used** — each generation runs
  in an isolated ephemeral client with `features.image_generation=true` while
  plugins, apps, shell, unified exec, browser, computer use, multi-agent, web,
  view-image, and host skills are disabled. The sandbox is read-only and
  approval policy is `never`.
- **Capability is verified at call time** —
  `modelProvider/capabilities/read` confirms image support. Exhausted quota,
  expired authentication, model unavailability, and missing capability become
  actionable errors instead of falling through to a custom endpoint.
- **All supported result events are collected** — both `imageGeneration` and
  `image_generation_call` are handled, including revised prompt, Base64 image
  data, and SDK-saved paths, then normalized into a Cyrene attachment.
- **Inputs and outputs are validated** — prompt, size, quality, output format,
  maximum 30 MB size, and actual image bytes are checked before delivery.
- **Temporary files have a bounded lifecycle** — output is written to a
  controlled temporary path, delivered through the registered `send_file`
  channel, and removed after either success or failure.
- **High quality uses layered timeouts** — High allows up to 300 seconds inside
  the SDK and 420 seconds around the tool. Other image qualities and all
  non-image tools stay at 180 seconds. Timeout does not trigger an automatic
  duplicate generation.
- **Native OAuth image input remains available** — uploaded images still become
  native Codex image turn input. This release adds image output without
  changing existing vision input or OpenAI-compatible image-input behavior.

#### Agent tool protocols, gateway repair, and continuous execution

- **Runs end on explicit outcomes** — the Agent loop keeps processing tool
  results, guidance, and model turns until a normal final reply/`quit`, user
  cancellation, or an unrecoverable error, rather than an arbitrary counter.
- **Structured argument objects are accepted** — OpenAI-compatible providers
  handle JSON strings and already-parsed objects. Stable IDs are synthesized
  when a provider omits the tool-call ID.
- **Legacy `function_call` works in both modes** — non-streaming and streaming
  responses are promoted to standard `tool_calls`, including fragmented names,
  arguments, and IDs.
- **Common local-model formats are parsed** — Hermes `<tool_call>` JSON, Qwen
  XML functions and parameters, fenced JSON, and trailing commas are
  supported. A bare JSON action is executable only when its action name is an
  available tool, so ordinary JSON prose is not misclassified.
- **Streaming argument assembly is safer** — string fragments, object fragments,
  and single complete objects follow separate paths, preventing invalid string
  concatenation or overwriting received data.
- **Gateway aliases remain hidden** — deferred capability IDs can execute
  directly without expanding into model wire definitions. Schemas and package
  guards remain enforced, and discovery explains capability IDs and gateway
  invocation.
- **Nested invocation envelopes are repaired** — double-nested, fully nested,
  and commonly malformed wrappers are normalized. Required fields are
  projected through wrapper layers and invalid values can be reconstructed
  from schema-valid inputs.
- **DeepSeek reasoning effort is normalized** — UI and session values map to
  provider-supported API values rather than sending presentation labels.
- **Attachment-only turns preserve their meaning** — a turn containing only an
  image keeps an empty public message while the native image content reaches
  the model, avoiding invented visible placeholder text.
- **Onboarding uses canonical settings** — only supported time zones are saved
  through the general time-zone path, and the welcome import panel exposes
  exactly the three supported choices.

#### Workbench Library, side agents, and context actions

- **Library replaces the duplicated Knowledge page** — Workbench Library is the
  sole knowledge-management surface and the old `workbench-knowledge`
  implementation is removed.
- **Grouping and filtering are complete** — groups, collections, tags, inline
  tag editing, starring, aligned selection controls, and explicit pagination
  are available with localized labels and empty states.
- **Content reading uses the shared Markdown renderer** — the Content tab
  renders complete document bodies while list/detail selection remains stable,
  and the star control precedes the aligned selector.
- **Side-agent sessions persist independently** — multiple side agents can be
  maintained without appearing in the main chat list; their tabs, messages,
  running state, and composer survive workspace switches.
- **Quoted context does not pollute the public question** — selected text is
  supplied as hidden context, while the visible user message contains only the
  user's actual prompt. Each selected-text agent owns its own composer, live
  state, and delete confirmation.
- **Users control right-column card order** — Chat and Overview cards are
  sortable and persisted. Pinned sessions are not removed by the three-recent
  limit.
- **The composer remains stable at narrow widths** — the model picker compacts
  without covering Send, and menus close correctly on outside pointer-down,
  Escape, and scene changes.
- **Chat blank-space actions are reused** — quick actions share existing
  command and permission entry points, while Quick Rename uses the standard
  dialog instead of native browser `prompt`.
- **Knowledge and Memory reuse established operations** — knowledge items can
  Reveal in Folder and memory items keep their existing actions without a
  second inconsistent menu.
- **Schedule actions work across calendar views** — context operations are no
  longer limited to one list presentation.
- **Native browser tab actions are complete** — Reload, Mute, and Close are
  available. Cyrene snapshots and hides the native content surface before the
  menu appears, then restores it, preventing browser content from covering the
  overlay.
- **Shortcut wording is consistent** — Open, Next, Previous, and Remove tab
  actions use “tab” in English and “标签页” in Chinese throughout labels and
  descriptions.

#### Workbench visual and interaction polish

- **Cards use a borderless surface hierarchy** — conversation and Overview
  cards drop hard borders and focus outlines; active state uses a subtle tint.
  Search, composer, share, and card surfaces use restrained two-layer shadows.
- **Focus no longer recolors the whole surface** — search and composer
  backgrounds remain stable, avoiding visual jumps during typing.
- **The conversation header is a functional frosted overlay** — it is
  positioned above scrolling content, using 46 px blur, 165% saturation, and a
  staged gradient derived from `--wb-main-bg` in light and dark themes.
- **Chat rail and Overview share the same glass language** — blur, fade, and
  control readability are consistent instead of being tuned as unrelated
  regions.
- **Library and Memory overlays participate in scrolling** — redundant top
  spacing is removed, sidebar overlays are shorter, and content visibly passes
  under the glass treatment.
- **Scrollbars are hidden without disabling scroll** — conversation transcript,
  rail, Overview, Library, and Memory continue to support mouse, trackpad, and
  keyboard scrolling without visually heavy scrollbars.
- **Design regression evidence is checked in** —
  `project-notes/audits/design-regression.md` and screenshots
  record light, dark, scroll, and overlay iterations for later verification.

#### Build, dependency, quality, and release changes

- **Node.js 22.12 is the shared baseline** — CI, release workflows, and source
  build documentation now require the same minimum version.
- **The desktop toolchain is pinned** — Electron is `43.2.0` and
  electron-builder is `26.15.7`, with trusted build scripts configured. The
  Electron 43 `console-message` details API is reflected in the main process
  and smoke tests.
- **WebUI ships production React assets** — React and ReactDOM are pinned to
  `18.3.1` and production bundles are copied during build; obsolete development
  assets are removed.
- **Frontend compilation is reproducible** — esbuild is pinned to `0.28.1`.
  The build reads `pyproject.toml` and rewrites cache keys for CSS, JavaScript,
  PDF.js, and its worker from one version source.
- **Dynamic routes do not carry stale versions** — PDF asset routes use runtime
  `get_version()` instead of a historical hard-coded cache key.
- **Ruff is an explicit CI contract** — the development dependency is bounded
  to `>=0.15,<1`, CI runs locked `ruff check src tests`, and only compatibility
  facades and deliberate test-time imports receive narrow exceptions.
- **Release installation commands are shell-safe** — pip specifiers containing
  version comparisons are quoted so shells cannot interpret them as
  redirections.
- **Runtime databases are excluded from distributions** — wheels and Git ignore
  SQLite database, SHM, and WAL files to keep local state out of source and
  packages.
- **Contracts and packaging tests cover the new behavior** — OpenAPI, routes,
  WebUI assets, Electron runtime, OAuth image isolation, tool protocols,
  timeouts, and localized shortcut wording are updated. This release is
  versioned as Python `0.7.0b8` and Electron/Git `0.7.0-beta.8`.

---

## [0.7.0b7] - 2026-07-29

This is the seventh `0.7.0` beta and contains every change since
`v0.7.0-beta.6`. It brings OpenAI Codex OAuth into model setup, onboarding,
Workbench conversations, and task execution; adds per-session model and
reasoning-effort selectors; and systematically strengthens Agent streaming,
termination semantics, tool routing, model fallback, and the interactive CLI.
The provider layer now uses a pinned Codex SDK without asking Cyrene to hold
OAuth tokens, and Codex quota is presented separately from currency budgets.

### Feature highlights

- **Use Codex models from your OpenAI account directly** — sign in during
  onboarding or under Settings → Models. Cyrene lists the models available to
  that account without requiring an API key or storing the OAuth token itself.
- **Choose a model before sending** — both chat and task composers now have a
  compact model button that lists every configured model and lets you choose
  the reasoning effort for the current one.
- **Different conversations can use different models** — changing the model in
  one Chat or Task does not alter other conversations or the global default.
  The choice is restored after reopening, refreshing, or forking a chat.
- **Reasoning choices stay realistic** — Codex shows the efforts supported by
  that exact model. Custom models without capability metadata offer only
  Low/Medium/High rather than presenting unsupported extreme levels.
- **The task selector appears immediately** — the control renders as soon as
  configured models load and fills in detailed Codex capabilities afterward,
  instead of leaving a temporary empty space.
- **Codex OAuth models understand images directly** — Workbench converts
  uploads to native Codex App Server image turn inputs. Capability flags saved
  as unsupported by older versions are upgraded at runtime without requiring
  users to remove and re-add the model.
- **Codex quota is visible where you need it** — Settings and the account menu
  show the five-hour or weekly windows actually provided by the account,
  including remaining percentage and reset time, separately from API spending.
- **Model problems are actionable** — Workbench distinguishes exhausted quota,
  expired sign-in, and unavailable models, explains what to do, and continues
  to a configured fallback instead of appearing frozen.
- **Long replies and tool-heavy tasks run more smoothly** — streaming saves
  with less overhead, while cancellation, recovery, parallel tools, and new
  instructions arriving near completion are handled more reliably.
- **Reasoning is easier to follow** — Workbench separates request understanding
  from later tool execution and shows total processing time. Codex no longer
  presents an expandable internal-detail area that does not apply to it.
- **The terminal app feels closer to the desktop app** — localized model,
  project, workspace, input, and permission context; clearer session cards;
  left/right settings categories; and a temporary `Ctrl+O` reasoning viewer are
  now available without polluting shell scrollback.
- **Small Workbench layouts are steadier** — clicking an already visible work
  tab no longer reshuffles the topbar, and compact Memory tabs plus long-content
  alignment are improved.
- **A fresh install can open Knowledge immediately** — startup creates the
  required knowledge-data directories automatically, so chats, tasks, and
  Knowledge initialization no longer depend on files left by an earlier Cyrene
  run.
- **Ubuntu packages no longer crash on sandbox permissions** — `.deb` and
  `.rpm` installs configure Chromium's sandbox correctly, while AppImage or
  manually copied builds use a compatible fallback when the helper is
  unavailable instead of exiting with `SIGTRAP` or “crashed unexpectedly.”
- **A missing local configuration key no longer blocks startup** — if an
  upgrade, copied data directory, or partial cleanup leaves `config.enc`
  without its installation-local key, Cyrene preserves the unreadable file and
  starts with default settings instead of terminating the desktop backend.
- **Installed builds can sign in to OpenAI** — desktop packages now include the
  pinned Codex App Server executable and all companion resources, and the
  release smoke test executes that runtime so the OpenAI login button is not
  disabled by a missing OAuth backend.
- **Browser content no longer covers overlays** — the embedded native browser
  temporarily yields while model/reasoning menus, confirmation prompts, or
  topbar tab context menus are open, then restores automatically.
- **Common items expose their actions on right-click** — project, task, chat,
  and knowledge cards can now open their existing action menus directly,
  without first finding the small overflow button.

### Detailed changes and compatibility notes

#### OpenAI Codex OAuth, model discovery, and quota

- **The official Codex SDK runtime is pinned** — the core dependency adds
  `openai-codex==0.144.4`; `uv.lock` pins both the Python adapter and
  platform-specific `openai-codex-cli-bin`, keeping development, installation,
  and release builds on the same protocol version.
- **OAuth credentials remain owned by the Codex App Server** — Cyrene performs
  login, logout, account, model discovery, turns, and rate-limit calls through
  the SDK/App Server. It neither reads `~/.codex/auth.json` nor directly stores
  access or refresh tokens.
- **A complete settings API is available** —
  `/api/settings/openai-oauth` reports connection, account, and models;
  login/logout routes manage authentication; a separate `/limits` route keeps
  slow quota requests from delaying connected state and model choices.
- **Onboarding supports OpenAI sign-in** — setup can choose between a custom
  OpenAI-compatible endpoint and OpenAI OAuth. Saving validates login, model
  availability, and reasoning effort before writing the canonical candidate
  and onboarding state.
- **The Codex adapter forwards images natively** — OpenAI-compatible
  `image_url` content is converted to Codex App Server `image` turn input,
  while conversation replay keeps only a matching placeholder instead of
  embedding Base64 image data as ordinary JSON text.
- **OAuth capability flags are backward compatible** — Codex OAuth candidates
  are consistently treated as vision-capable. Workbench and attachment
  analysis use the active OAuth model even when an older configuration
  persisted `vision_capable: false`.
- **Custom and OAuth models coexist** — existing OpenAI-compatible candidates,
  endpoints, API keys, fallback, secondary, and vision flows remain intact,
  while candidates gain `provider` and `reasoning_effort` metadata.
- **The primary source switcher is streamlined** — one compact menu switches
  between Custom and OpenAI OAuth. Selected, hover, focus, Escape, and
  click-outside states follow the existing settings visual language without
  redundant nested cards.
- **Model layout is denser without losing editability** — Primary stays
  directly editable; fallback, secondary, and vision move into summarized
  collapsible sections; Save and Apply remains in document flow and the fixed
  settings height, responsive labels, and accessible states are preserved.
- **Reasoning efforts come from the selected model's capabilities** — Low,
  Medium, High, Extra High, and other values are filtered from
  `supportedReasoningEfforts` instead of exposing one global hard-coded set.
- **Quota windows share one parser** — a 300-minute window is the five-hour
  quota and 10080 minutes is weekly. Missing windows are omitted, while
  remaining percentage, progress, and reset time are normalized once for both
  Settings and the account menu.
- **Quota reads use stale-while-revalidate** — fresh cache is returned directly;
  stale usable data returns immediately while refreshing in the background.
  Temporary query failure does not disable a model, but a cached exhausted
  state remains conservatively enforced to prevent retry storms bypassing quota.
- **The existing account menu structure is preserved** — the Codex summary
  appears above existing actions only when the primary provider is
  `codex_oauth` and the account is connected; spacing, icons, radius, actions,
  and footer remain unchanged.
- **Codex quota monitoring is persisted independently** —
  `codex_budget_enabled` is separate from currency budgets. Login enables plan
  quota monitoring without mutating ordinary API budget settings.

#### Codex provider, tool routing, and recoverable fallback

- **The provider uses an isolated SDK client** — Codex turns run in ephemeral
  threads with a read-only sandbox and `approvalPolicy=never`. Cyrene's own
  Agent loop still owns permissions, tool execution, and user confirmation;
  host tools are not directly exposed to the Codex App Server.
- **Conversation replay is thread-correct** — system/developer instructions are
  assembled separately from conversation messages without duplicating the
  system prompt. Concurrent sessions use independent thread/turn notification
  queues and cannot cross-stream events.
- **Transport honors the system proxy and fails early** — connection failure,
  provider stop, or a long absence of upstream signals interrupts the turn and
  advances fallback instead of waiting for a generic request timeout.
- **Reasoning summaries and usage are preserved** — public reasoning, effort,
  input/output/total tokens, and prompt-cache hits flow to CLI, Workbench, and
  budget/diagnostic consumers.
- **Host plugins and skills cannot contaminate provider behavior** — provider
  startup isolates its working directory and disables host plugins, apps,
  Browser, Computer Use, Image Generation, Shell, Unified Exec, Web Search,
  multi-agent, and discovered skills.
- **Actions use a structured contract** — JSON Schema carries visible content
  and one or more tool calls; strict `arguments_json` validation rejects
  malformed arguments, unknown tools, and tool markup leaking into user text.
- **Phase 1 and execution tools have explicit boundaries** — the understanding
  phase receives only enter-execution/finish control actions. Authorized Cyrene
  catalog tools are exposed after execution begins, reducing premature or
  impossible tool choices.
- **Tool discovery understands more natural intent** — capability search ranks
  detailed Browser intents more effectively and falls back to the package
  catalog for Chinese shorthand or unknown terms instead of returning an empty
  discovery result.
- **Codex failures become actionable states** — quota exhausted,
  authentication expired, and model unavailable are conservatively classified
  from SDK ErrorInfo, HTTP context, and messages. Ambiguous 401/403 values are
  not guessed, and explicit model errors override status-code heuristics.
- **Workbench surfaces provider-specific warnings** — failures publish phase
  events carrying provider, failure kind, translation key, and model
  parameters, so the UI can explain the corrective action before continuing to
  the next candidate.
- **Cooldown is limited to persistent failures** — quota exhaustion may
  temporarily suppress a candidate, while immediately recoverable
  authentication or model-selection errors do not incorrectly keep it cold.
- **Stop and cancellation cleanup is explicit** — provider-stop notifications,
  turn interruption, reader termination, pending requests, and notification
  queues are settled so canceled turns cannot leak work into the next run.
- **Model events retain provider identity** — LLM start/delta/done and failure
  events carry provider, model, phase, and usage, allowing Workbench to render
  Codex and OpenAI-compatible activity correctly.

#### Agent streaming, termination semantics, and run recovery

- **Delta persistence is batched** — `reasoning_delta` and `reply_delta` are
  grouped for up to 50ms/128 events per SQLite transaction while retaining
  every sequence number and cursor. Replay semantics remain unchanged while
  token-stream database backpressure drops.
- **Terminal states force persistence** — finalize, interrupt, error, and run
  completion flush pending batches first. Writes canceled while in a worker
  thread are safely re-queued using idempotent `(run_id, seq)` keys.
- **The reasoning lifecycle is complete** — Workbench and CLI consume
  `reasoning_start/delta/done`; Phase 1 reasoning merges into the matching LLM
  activity instead of creating flickering or duplicate cards.
- **Execution cards distinguish understanding from tools** — Phase 1 shows
  “Understanding/Understood the request” with a compact reasoning preview.
  Later summaries use the real tool-call count, and Codex does not expose an
  irrelevant expandable internal trace.
- **Replies show total processing duration** — one formatter covers subsecond,
  second, minute, and hour values without excluding reasoning, tools, or queue
  time.
- **`quit` is an irreversible terminal signal** — the complete answer belongs
  in normal assistant content and quit is control-only. If a batch mixes quit
  with other tools, all siblings are skipped and the run cannot re-enter
  execution.
- **Post-termination reply recovery is safe** — empty, placeholder, or
  tool-markup replies can only be repaired through the no-tool final-reply
  path; completed tool work is never followed by a fabricated answer the model
  did not write.
- **Legacy/DSML tool markup no longer leaks** — terminal replies and Workbench
  messages suppress old tool blocks, DSML markers, and pseudo-replies hidden in
  quit arguments; only normal assistant content is accepted, and empty Enter
  does not create a meaningless turn.
- **Late guidance is preserved** — finalization waits for active tools and then
  checks the Inbox. New guidance creates a continuation rather than reviving a
  terminated tool batch.
- **Hidden session-naming work is removed** — chat runs no longer schedule
  invisible title-generation calls. The compatibility label refresh is a no-op,
  avoiding extra model calls, crossed events, and completion latency.
- **Agent prompts use one lifecycle contract** — main agent, subagent, deep
  reflection, and runtime guidance now agree on tool entry, progress updates,
  and termination, fixing quit/tool-result pairing, search, and stop regressions.

#### Composer model selection and session preferences

- **Chat Composer gains a compact model button** — it shows a friendly model
  name, current effort, and chevron. Root/model/effort menus support Escape,
  click-outside, ARIA expanded state, and checked current items.
- **Task Composer uses the same component language** — it lists every
  configured candidate with the same menu width, row density, typography,
  icons, interaction, and bilingual text as Chat.
- **Light and dark states are calibrated separately** — light normal uses
  `#eaf0f4` with clearer hover/active states; dark normal is lighter than the
  previous attempt while hover/active retain hierarchy without a teal cast.
- **Menu density matches the reference UI** — the panel is tightened to about
  `260px`, long model names truncate safely, secondary values and chevrons
  align, and the button sits closer to the composer edge without crowding Send.
- **Efforts are normalized per model** — Codex uses the current model's declared
  capabilities ordered Low → Medium → High → Extra High → Max → Ultra. Custom
  models without a capability catalog fall back only to Low/Medium/High rather
  than exposing undeclared Max/Ultra levels.
- **The Task selector no longer appears late** — the button renders as soon as
  `/api/settings/models` returns; the slower OAuth capability catalog enriches
  it asynchronously instead of blocking the entire control.
- **Request contracts carry model preferences** — Chat/Task bodies accept
  optional `model` and `reasoningEffort`; routes validate the candidate,
  normalize effort, and set session preferences before the Agent starts.
- **Runtime resolves candidates per session** — each session may override
  candidate ID, model, base URL, and effort while unset sessions continue using
  global ordering, preventing one conversation's choice from changing others.
- **Session payloads restore the choice** — Chat/Task responses include
  `modelSelectionId` and `reasoningEffort`, preserving composer state across
  refreshes, switches, and forks.
- **Authentication fallback does not create a long cooldown** — selecting a
  Codex model that needs reauthentication may fall back to the next candidate
  while remaining immediately retryable after sign-in.

#### Interactive CLI, Workbench tabs, and UI details

- **The CLI header carries complete context** — model, project,
  workspace/Git branch, and version appear below a single-line brand mark, with
  terminal-display-width-aware clipping for long paths.
- **The input area is fully localized** — placeholders, bottom toolbar,
  permission mode, exit hint, settings labels, and value previews follow the
  selected language.
- **Resume uses two-line session cards** — title/project appear on the first
  line and preview on the second, with blank lines between cards and safe
  clipping for both CJK and Latin display widths.
- **`/config` has two-axis navigation** — Left/Right moves across General,
  Models, Tools, Connections, Data, and About; Up/Down selects a setting and
  Enter opens it. General and CLI-preference field lists use the same keyboard
  model.
- **Reasoning details use a temporary viewer** — `Ctrl+O` opens a full-screen,
  scrollable public-reasoning view; Ctrl+O, Escape, Q, or Ctrl+C closes it,
  restores the prompt, and leaves no reasoning text in shell scrollback.
- **Thinking activity reuses the app phrase pool** — a different localized
  phrase is selected about every four seconds without consecutive repetition,
  while completion retains the compact “Thought for Ns” summary.
- **Ctrl+C and Escape have distinct jobs** — Ctrl+C keeps the global
  double-confirm exit behavior, while Escape cancels the current modal/editor;
  closing Settings or the viewer cannot accidentally stop the CLI or run.
- **Recent Workbench tab ordering is stable** — selecting an already visible
  session no longer reorders the entire topbar. Only opening a hidden session
  updates the recent list, which keeps up to 20 stable keys.
- **Memory compact labels are complete** — Related/History use shorter English
  and Chinese labels on narrow layouts, with improved grid, padding, and
  long-content alignment in the detail hero.

#### Contracts, tests, versioning, and beta7 publication

- **The OpenAPI contract includes model fields** — the schema SHA256 is
  intentionally refreshed after adding optional Chat/Task fields, while the
  operation count and locked FastAPI/Pydantic generator versions remain fixed.
- **Codex provider regression coverage expands** — login, account, models,
  limits, turn streaming, usage, tool actions, cancellation, provider stop,
  host isolation, quota/auth/model classification, and cooldown are covered.
- **Model selection is tested end to end** — frontend menus, session
  preferences, chat forks, task dispatch, route validation, candidate override,
  reasoning effort, and asynchronous capability enrichment have regression
  coverage.
- **Agent and CLI regressions are locked down** — durable delta batches, cursor
  replay, phase activity, total duration, mixed quit batches, late guidance,
  no-tool reply recovery, CLI localization, viewer behavior, config navigation,
  and session cards are covered.
- **Clean CI now matches local results** — the Python job builds WebUI fixtures
  before contract tests, while CLI help, temporary knowledge databases, and
  local-time tests no longer depend on a developer machine's existing setup,
  data directories, or timezone. Strict thread-warning mode is stable.
- **Linux packages receive a real installation smoke test** — the release gate
  now installs the `.deb` on an Ubuntu runner, verifies root/4755 ownership for
  `chrome-sandbox`, and launches the app from its installed location, covering
  the same executable used by the desktop entry. The test also seeds an
  encrypted config without its local key and verifies that the backend
  preserves it and still starts successfully.
- **The complete local suite passes** — all `1,611` pytest tests pass in the
  project `.venv` with no pre-existing Cyrene data directories; the beta7
  frontend production build, OpenAPI contract, focused Codex/Workbench
  regressions, and `git diff --check` also pass.
- **Every version surface moves to beta7** — Python package/`uv.lock` use
  `0.7.0b7`; Electron package/lock use `0.7.0-beta.7`; README badges, docs
  sidebar, WeChat header, Workbench/PDF cache keys, and version-contract tests
  agree.
- **Tag-driven prerelease** — `v0.7.0-beta.7` triggers the existing release
  workflow to build macOS DMG, Windows x64/ARM64 installers, and Linux
  AppImage/deb/rpm, run frozen and real-desktop smoke tests, and extract this
  section as GitHub prerelease notes.

---

## [0.7.0b6] - 2026-07-28

This is the sixth `0.7.0` beta and includes every change since
`v0.7.0-beta.5`. It adds an interactive CLI, Workbench work tabs, and a pinned
resource shelf; improves memory, configuration, and notifications; and fixes
the Linux AppImage white-window issue. Linux prereleases now include AppImage,
Debian `.deb`, and Red Hat/Fedora-family `.rpm` packages.

### Features

- **Interactive CLI** — run `cyrene` to create, select, and resume Workbench
  conversations from the terminal, including attachments, context, settings,
  permission prompts, and run recovery.
- **Upgraded Workbench topbar** — keep up to three task/chat work tabs and pin
  files, knowledge items, selected text, or Browser pages in a durable resource
  shelf for reuse across conversations.
- **More reliable memory and configuration** — improved project memory,
  entity capture, search scope, and history compatibility; installation-local
  encryption keys prevent development and packaged apps from losing access to
  the same configuration.
- **Better notifications and UI behavior** — notifications return to the
  relevant project, chat, task, or resource, with improved keyboard access,
  localization, fallback progress, background efficiency, and memory-detail
  wrapping for long text.
- **Linux AppImage white-window fix** — Linux now uses the more compatible
  software-rendering path by default and includes window diagnostics plus a
  real UI smoke test.
- **More Linux packages** — prereleases now ship AppImage, Debian `.deb`, and
  Red Hat/Fedora-family `.rpm` packages together.

### Technical details

#### First-class interactive CLI shared with Workbench

- **Bare `cyrene` is the recommended terminal entry point** — it discovers a
  healthy daemon, starts and waits for one when necessary, then enters chat.
  `cyrene chat` is the equivalent explicit entry point; existing
  `start/status/stop/do/session` commands remain compatible.
- **Real Workbench conversations are reused** — the CLI creates, lists,
  selects, and resumes durable chats with project names. It does not create a
  third Agent loop or an isolated session, so Web, Electron, and terminal share
  messages, tasks, memory, and run state.
- **Per-run NDJSON replaces global-event competition** — the Workbench route
  streams public run-start, phase, tool, plan, reasoning, reply,
  pending-question, finalizing, interrupt, and error events for one run. The
  CLI neither competes with Web clients for the global SSE queue nor receives
  unrelated session events.
- **Cursor-based reconnect is durable** — `cyrene chat --chat <id> --resume
  --cursor <n>` continues a current or recent run from an event sequence;
  `--list` exposes resumable conversations, and one-shot calls target an actual
  chat instead of only appearing to support arbitrary legacy sessions.
- **The line-oriented Rich UI shows the full public lifecycle** — randomized,
  non-repeating `✶ ✸ ✹ ✺ ✷ ◌` activity marks accompany phase transitions, tool
  start/progress/finish, plans, steps, streaming replies, and final elapsed
  time while retaining normal shell scrollback instead of using a full-screen
  TUI.
- **Reasoning is compact by default** — public reasoning displays as “Thought
  for Ns”; `Ctrl+O` toggles the current turn, and `/config` persists
  `thinking=compact|expanded`. Hidden reasoning, credentials, and unredacted
  tool arguments remain excluded.
- **Permissions and questions complete in the terminal** — pending questions
  pause dynamic status, show choices or a text prompt, and continue through the
  canonical answer route. The CLI never auto-approves; non-interactive mode
  returns a clear machine-readable failure when input is required.
- **Attachment drafts are manageable** — `/attach`, `/attachments`, and
  `/detach` queue, inspect, and remove files through the Workbench attachment
  contract. Size errors, invalid files, and server rejection remain visible.
- **The interactive command surface is complete** — `/new`, `/resume`, `/mode`,
  `/status`, `/deep-reflect`, `/deep-research`, `/context`, `/config`, `/mcp`,
  `/help`, and `/exit` are supported. The conversation CLI uses `/new` rather
  than inheriting the legacy in-process REPL's `/clear` semantics.
- **`/context` matches the app Context card** — it reads the same composition
  data and blocks, showing tokens, a semantic color bar, and System Prefix,
  Ephemeral Injection, and Conversation Message groups with consistent user,
  assistant, tool, and system indentation.
- **`/config` covers common administration** — backend settings, models,
  capability packages/tools, keys, SOUL, integrations, MCP, skills, remote
  control, profile, budget, data, and CLI preferences can be inspected or
  updated without opening a browser for basic setup.
- **Terminal behavior remains safe and asynchronous** — Prompt Toolkit provides
  history, completion, arrow-key selection, and `Alt/Esc+Enter` multiline
  input. The first `Ctrl+C` arms an exit warning and a second press within two
  seconds exits; leaving the CLI does not kill a daemon-owned background run.
- **Automation is supported** — `cyrene chat --json <text>` emits stable public
  events one per line, non-TTY mode avoids ANSI Live output, and the decoder
  handles split records, multiple records per chunk, and a final record without
  a newline.
- **Electron and CLI reuse one backend** — Electron atomically publishes URL,
  token, Electron PID, and backend PID in an isolated temp directory with Unix
  mode `0600`, then removes the capability when its owning process exits. The
  CLI no longer starts a second service that competes for the runtime database,
  scheduler, or port.
- **Authentication is connected automatically** — standalone daemon clients
  use explicit `CYRENE_AUTH_TOKEN`; Electron clients use the local connection
  capability. Both send `X-Cyrene-Token`, and authentication errors explain
  how to connect instead of returning only a generic HTTP failure.
- **Terminal dependencies are locked product dependencies** —
  `prompt-toolkit>=3.0.52` and `rich>=15.0.0` are in the core package and
  `uv.lock`, keeping regular installs, PyInstaller, and development consistent.

#### Workbench topbar work set and pinned resources

- **The breadcrumb becomes up to three live task/chat work tabs** — opening,
  creating, or switching a session updates the MRU. Refreshes preserve the
  current selection and mixed task/conversation ordering.
- **Tabs can be pinned or removed without changing underlying work** — the
  context menu supports pin/unpin, title copy, browser/file inspection, and
  topbar removal. Removal neither deletes a chat nor stops a run or task.
- **A separate Pinned Resource Shelf accepts multiple sources** — chat file
  cards, Knowledge/Library rows and cards, native macOS selected text, and
  floating or minimized Electron Browsers can be pinned.
- **Resources stay compact and keyboard-accessible** — file/browser chips are
  SVG-only until hover or focus reveals a label. Search is reduced to `168px`,
  a `10px` action gap is preserved, and the empty `+` has a hover hint.
- **Selected text and attachment-free knowledge become Markdown** — new exports
  use ASCII storage keys while routes retain compatibility with old Unicode
  export names.
- **Files and text can be delivered to another chat draft** without automatic
  send or source mutation.
- **Browsers can be copied across conversations** — dropping a PiP, minimized
  favicon, or pinned Browser on another tab creates the same URL in that
  session's independent `BrowserTabManager`. Login partition is shared; page
  state and control are not.
- **Native-view drag hit testing is reliable** — Browser pinning compares
  directly with the shelf rectangle instead of depending on
  `elementFromPoint` beneath a `WebContentsView`; a body-level proxy crosses
  titlebar and transcript clipping boundaries.
- **Minimized Browser becomes a favicon-only round button** with immediate
  Browser-SVG fallback. Click restores; threshold dragging moves, pins, or
  delivers it while retaining PiP transcript avoidance.
- **Pinned files enter later Agent context as compact global indexes** and load
  content only on demand.
- **Pinned Browsers enforce ownership in the execution layer** — only the owner
  has full control; other sessions are limited to snapshot/screenshot and
  cannot navigate, click, type, reload, upload, or take over the page.
- **The resource registry is durable and deduplicated** — removal, Library
  source metadata, selected-text materialization, global file context, and
  Browser read-only resolution have dedicated storage and APIs.
- **Keyboard operation is complete** — arrows/Home/End traverse,
  Enter/Space opens, Delete/Backspace removes, `Cmd/Ctrl+1…3` opens a work tab,
  `Ctrl+Tab` cycles, and `Cmd/Ctrl+W` removes the current tab. Project moves to
  `Cmd/Ctrl+Shift+1`.

#### Memory capture, entities, and configuration reliability

- **Run completion carries verified evidence** — memory capture now receives
  session/chat, user language, and current successful tool evidence. Failed,
  stale, and incomplete tool results are excluded before long-term facts are
  written.
- **Project memory follows the user's language** — `SaveProjectMemory` requires
  the target language, English-dominant mixed content is normalized, and
  neutral paths/identifiers avoid pointless translation.
- **Default-project scope no longer aliases global short-term memory** — the
  resolver distinguishes default project, explicit workspace, and global
  storage.
- **Memory search is more accurate and bounded** — multiple terms use OR
  retrieval, stale items are excluded, large results have row/character limits,
  external search hides internal history, and Workbench hides task reports.
- **Citation and history backfill safely** — old records derive created/updated
  history from timestamps without a destructive migration.
- **Steward reads both legacy and Workbench archives** — it scans default and
  project session Markdown with file-count, per-file, and total-character
  bounds, while legacy daily archives remain on their existing path.
- **Foreground entity extraction takes priority** — definite entities are
  captured during the current turn, with Steward retained as a safety net.
  Source, confidence, update, and deduplication behavior are tested.
- **Capture scheduling accepts evidence, language, and session metadata**
  through compatible keyword arguments.
- **Configuration no longer breaks across process identities** — development
  and packaged processes can see different OS-keyring identities while sharing
  `DATA_DIR`. Cyrene now uses an installation-local Fernet key beside the
  config with mode `0600` and exclusive creation for first-launch races.
- **Decrypt failures preserve current data** — a missing/invalid key or
  `InvalidToken` fails explicitly; no replacement key is generated and no
  stale legacy backup overwrites `config.enc`. Portable backups still export a
  logical snapshot and re-encrypt at the destination.
- **Unused keyring packaging is removed** from Python dependencies, `uv.lock`,
  and PyInstaller, eliminating headless Linux Secret Service tracebacks.

#### Notifications, Agent responsiveness, and smaller UI fixes

- **Notifications return to their precise context** — project, chat, task, or
  resource metadata navigates to the associated workspace/session instead of
  only marking a row read; workspace display names use a shared helper.
- **Notification accessibility is complete** — bilingual action text,
  hover/focus states, clickable semantics, and keyboard paths remain clear at
  high contrast and larger text.
- **Agent waiting prefers Inbox wakeups** — prompts and subagent monitoring
  avoid fixed sleeps and busy polling, reducing idle work and latency.
- **Learned skills retain progressive disclosure** — they are not injected as
  an automatic router; package/member metadata stays out of model context and
  each turn's catalog snapshot remains frozen.
- **Background Electron renderers remain throttled**, and model-fallback
  progress is localized in English and Chinese.
- **Long memory details no longer widen or clip the panel** — detail, tabs,
  metadata, body text, citations, and footer buttons combine `min-width: 0`,
  horizontal-overflow isolation, and anywhere wrapping. Long URLs, paths,
  identifiers, and larger text remain inside the panel.
- **Project rail “New project” is shortened to “New”** for narrow layouts, and
  README links to the canonical Current Limitations document are restored.

#### Electron Browser views and Linux white-window fix

- **Native Browser viewport converges after PiP restoration** — Electron 35 can
  accept hidden `WebContentsView.setBounds()` without resizing Chromium. The
  old behavior left a PiP-sized page in a full-size shell and exposed a white
  transition surface.
- **Transitions are verified against `window.innerWidth/Height`** — a miss
  triggers a one-pixel geometry pulse, invalidation, and bounded retries, then
  another check after attachment. A final miss emits a concrete warning.
- **The renderer bitmap proxy stays until a real final-size frame exists** so
  the native compositor cannot reveal a white intermediate frame.
- **Linux defaults to software rendering** — the AppImage white-window root
  cause is Chromium's GPU compositor failing on some Wayland/Mesa,
  virtual-GPU, and older-driver stacks. Known-good machines can opt back in
  with `CYRENE_ENABLE_HARDWARE_ACCELERATION=1`.
- **Main-window failures are diagnosable** — `did-fail-load`,
  `render-process-gone`, and `unresponsive` write `cyrene_error.log`; cache
  clearing and `loadURL` are awaited, and failure shows the log location.
- **A new `--desktop-smoke-test` waits for the React root**, requires the launch
  screen to disappear, captures the page, and rejects empty or white surfaces.
  It uses an isolated Electron profile and exits nonzero on failure.
- **Linux CI runs that test against the final AppImage** under `xvfb-run` with
  `--appimage-extract-and-run`, not only against the inner Python binary.
  Because temporary extraction cannot preserve the root-owned SUID sandbox,
  only this isolated CI smoke test uses `--no-sandbox`; normal AppImage launch
  arguments remain unchanged.

#### Linux installers and release path

- **Portable x64 AppImage remains available** across distributions.
- **Debian `.deb` is now actually published** — it was already generated by
  `electron-builder`, but the old artifact step selected only AppImage and
  silently discarded it.
- **New x64 RPM target** supports Fedora, RHEL, CentOS Stream, Rocky Linux, and
  AlmaLinux package-management installation.
- **One required `linux-packages` artifact carries AppImage, deb, and rpm**;
  missing output fails artifact matching or the release gate instead of
  producing an incomplete beta.
- **Bilingual installation docs include copyable commands** for executable
  AppImage, `apt install ./...deb`, and `dnf install ./...rpm`, plus the Linux
  software-rendering override.

#### Contracts, tests, documentation, and beta6 publication

- **CLI protocol coverage** includes NDJSON chunking, authentication, parsing,
  one-shot/interactive modes, chat/project selection, cursor resume,
  attachments, pending questions, Ctrl+C/Ctrl+O, spinner behavior, context,
  config, and bare-`cyrene` startup.
- **Topbar/resource permission coverage** includes MRU merge/cap, pin/remove,
  context menu, cross-chat drafts, Browser copy, keyboard control, durable file
  context, Browser owner/read-only boundaries, deduplication, Library metadata,
  and selected-text Markdown.
- **Memory/config tests** cover verified evidence, language normalization,
  scope, search bounds, citation/history, Workbench archives, foreground
  entities, `0600` keys, missing/invalid keys, and concurrent first creation.
- **Linux packaging tests lock AppImage/deb/rpm targets**, artifact paths, the
  real-AppImage UI test, software-rendering switch, and renderer diagnostics.
- **Bilingual docs now match the implementation** across Architecture, Usage,
  Development, Browser Live View, Limitations, project progress, CLI/topbar
  handoffs, and Design QA; the prototype and comparison image remain as audit
  artifacts.
- **The local prerelease gate passes** — all `1,540` pytest tests, Electron
  `node --check`, `44` App Use Node tests, Ruff across Python files changed
  since beta5, workflow YAML parsing, and `git diff --check` pass. The desktop
  smoke test mounted Workbench, removed the launch screen, captured `2,063,466`
  non-white pixels, and exited cleanly.
- **Every version surface moves to beta6** — Python package/`uv.lock` use
  `0.7.0b6`; Electron package/lock use `0.7.0-beta.6`; README badges, docs
  sidebar, WeChat header, Workbench/PDF cache keys, and contract tests agree.
- **Tag-driven prerelease** — `v0.7.0-beta.6` builds macOS DMG, Windows
  x64/ARM64 installers, and Linux AppImage/deb/rpm, runs frozen and real-desktop
  smoke tests, and uses this section as GitHub prerelease notes.

---

## [0.7.0b5] - 2026-07-27

This is the fifth `0.7.0` beta and contains every change since
`v0.7.0-beta.4`. It redesigns the primary Cyrene-to-Cyrene Agent control path:
the controller Agent no longer needs to create a remote conversation, type a
natural-language instruction, and start a second Agent for ordinary work.
Instead, it discovers, describes, and invokes capabilities from tool packages
that the controlled device explicitly grants. Every invocation is approved
locally in the controller conversation against the exact device, project,
capability, and arguments, while the controlled device independently enforces
trust, project scope, package grants, schemas, idempotency, and audit.

The release also fixes successful `202 Accepted` responses being reported as
remote failures, high-frequency run polling, remotely created chats not
appearing live on the controlled computer, compatibility runs becoming stuck
at approvals, listener-port conflicts disabling all remote control, and
Workbench context-picker interaction and fingerprint exposure.

This beta5 reissue additionally fixes a direct-Harness authorization mismatch
found in an installed-app conversation. The device list returned
`toolpack:<wire_name>` grants while the first controller implementation
accepted only bare wire names, prepended the prefix again, and rejected grants
that had actually been saved and synchronized. The reissue also makes
compatibility capabilities permanently enabled at the protocol layer, persists
tool-package checkbox defaults, and repairs rounded-corner clipping and Browser
tool naming in Remote Settings.

### Direct remote Harness: the new preferred control path

- **New `RemoteHarness` Agent tool** — The controller can `discover`,
  `describe`, and `invoke` against a paired device explicitly selected in the
  current chat. It reuses Cyrene's progressive tool gateway and stable
  capability IDs without creating a remote chat or starting a second Agent.
- **The Agent prefers direct invocation by default** — Main-agent guidance now
  routes ordinary remote work through `remote.harness`: inspect received
  package grants, discover relevant capabilities, describe their exact schemas,
  and invoke. `RemoteCyreneAction` and `RunRemoteCyrene` remain compatibility
  fallbacks for explicit remote conversations or targets without direct Harness
  support.
- **Exact approval happens on the controller** — Before `invoke` crosses the
  device boundary, the controller's current permission resolver receives the
  device ID, project ID, package, capability ID, and complete argument object.
  `default` can ask the user, `auto` can use the local reviewer, and discovery
  and description remain read-only.
- **The controlled device retains final enforcement** — Only the fixed
  `harness.discover`, `harness.describe`, and `harness.invoke` commands are
  accepted after paired identity, signature, E2EE envelope, directional grant,
  and shared-project checks. Package membership, capability schema, local
  enablement, and runtime availability are validated again before execution.
- **Execution is bound to the shared project workspace** — The composition root
  injects the Bot and runtime database into the remote executor. Each call gets
  an isolated `remote_harness` context, stable session/call identity, target
  project workspace, and catalog snapshot, and the binding is reset in
  `finally` so permissions cannot leak into later conversations.
- **No arbitrary execution backdoor** — The protocol exposes no arbitrary HTTP
  method or URL, Python function, database statement, raw shell RPC, or hidden
  concrete tool name. Only stable catalog capability IDs inside an explicitly
  granted package can run. `remote_tools` cannot itself be granted remotely,
  preventing recursive device-control chains.
- **Structured results and errors survive the hop** — Harness results preserve
  status, capability identity, and result text. Unsupported packages, denied
  grants, missing projects, schema or capability errors, transport failures,
  and timeouts remain distinguishable.
- **Tool-package grant names are normalized compatibly** — `RemoteHarness`
  accepts both bare catalog wire names such as `browser_tools` and full grants
  such as `toolpack:browser_tools`, normalizing them before controller
  authorization and remote payload delivery. A valid grant can no longer turn
  into `toolpack:toolpack:<wire_name>` and be falsely denied.

### Per-device remote tool-package switches

- **Compatibility capabilities are permanently enabled by protocol** — Fixed
  Chat, Run, Task, Approval, and Artifact commands no longer expose individual
  switches and cannot be disabled by ordinary settings updates. Pairing, grant
  updates, received-grant synchronization, and historical-peer migration all
  merge the complete compatibility set.
- **Tool packages use compact checkbox lists** — Pairing invitations and each
  trusted-device editor now use the original compatibility grid's two-column
  checkboxes instead of tall field-row toggles, while retaining localized
  names, accessible labels, and hover descriptions.
- **Rounded-corner clipping is fixed** — Safe grid padding keeps the Code tools
  checkbox in the upper-left and Skill tools checkbox in the lower-left from
  being clipped by the scroll container's rounded `overflow` boundary.
- **Browser naming is consistent** — “Browser automation tools” is shortened
  to “Browser tools” in both local capability settings and remote grants.
- **Authorization is stored per trusted device** — Stable
  `toolpack:<wire_name>` grants flow through signed pairing bundles,
  directional peer grants, encrypted grant synchronization, and audit.
  Changing one controller does not broaden another controller's authority.
- **Pairing package defaults now persist** — A migratable
  `default_tool_packs_json` setting is written immediately and serially when
  checkboxes change, so closing and reopening Settings no longer resets them.
  Stable refs and functional state updates prevent rapid clicks from dropping
  selections through stale React closures.
- **No silent direct-package expansion** — Direct packages still start
  disabled and existing peers receive no new `toolpack:*` grants. Upgrades add
  only the permanently enabled compatibility command set.
- **Twelve package classes are independently grantable** — Code, Browser,
  Desktop, Memory, Knowledge, Task, Entity, Map, Subagent, Delivery, Skill, and
  Integration are available. A package disabled in local
  Settings → Capabilities still cannot execute even when its remote grant is on.
- **Discovery and execution both filter grants** — An ungranted package cannot
  expose capabilities through discovery, and a known ID cannot bypass the
  package check during invoke. Both controller and controlled-device boundaries
  validate the grant.
- **Bilingual and accessible labels are complete** — Compatibility/direct
  headings, grant guidance, toggle labels, and the localized
  `remote.harness` tool-trace alias are available in Chinese and English.

### Remote runs, approvals, and live-status reliability

- **`202 Accepted` is correctly treated as success** — The remote adapter
  previously forced every FastAPI `JSONResponse` to `ok:false`, including a
  valid detached chat start with a `run_id`. It now treats HTTP 2xx as success
  unless the payload explicitly says `ok:false`.
- **New event-driven `runs.wait`** — A controller can wait for the next public
  run event with a cursor and bounded timeout. The target checks backlog,
  subscribes to `ChatRun.subscribers`, waits on its queue, and removes the
  subscription on exit instead of busy-polling `runs.events`.
- **Compatibility remote chats default to `auto`** — `RunRemoteCyrene` and
  remote `chats.send` now accept `auto/default/plan` and default to `auto`,
  preventing unattended compatibility runs from stalling in an approval mode
  the controller cannot complete.
- **Approval is no longer the main remote-control loop** — Ordinary work is
  approved once around the exact controller-side Harness invocation. The
  controller does not need to create a remote chat, inspect a pending question,
  and then seek permission for a second `approvals.respond` action.
- **Supervised Agent fallback remains available** — When the compatibility path
  is required, the controller can still read runs, guide, interrupt, answer
  questions, and download attachments or artifacts; Agent guidance prefers
  `runs.wait` and reserves `runs.events` for immediate incremental reads.

### Live chat-list synchronization on the controlled computer

- **New `workbench_chat_changed` SSE event** — Chat creation, run start, and
  post-settlement state publish project/chat-scoped events through the formal
  frontend event allowlist.
- **Remote chats appear immediately** — Workbench filters events to the active
  project and refreshes the list with an 80 ms debounce, eliminating manual
  page refresh after remote creation.
- **Terminal states converge** — Run `finally` publishes after durable status
  settlement, so Running/Idle state, timestamps, and previews match the backend
  after success, waiting, interruption, or error.
- **Background work never steals focus** — A new remote chat refreshes the list
  without selecting itself over the conversation the user is reading or
  editing.
- **Subscriptions clean up fully** — Page unmount removes both the SSE listener
  and any pending refresh timer.

### Automatic recovery from LAN listener-port conflicts

- **A busy default port no longer disables remote control** — When `37841`
  cannot bind, the listener searches the bounded `37841..37940` range and only
  falls back for address-in-use errors. Other socket failures remain visible.
- **The actual port persists** — A migratable `listen_port` column is added to
  `remote_settings`; runtime stores the successful port and reuses it after
  restart while retaining the `1024..65535` validation boundary.
- **Pairing displays the real address** — Settings and local pairing addresses
  use the runtime listener port. A bilingual status message identifies the
  selected fallback port instead of claiming the service is fixed at `37841`.
- **Paired devices discover a moved listener** — Delivery tries the stored
  address first and, when it belongs to the Cyrene fallback range, performs a
  bounded scan with short connect timeouts. Only an endpoint returning `202`
  with `accepted:true` is accepted as Cyrene.
- **Successful discovery repairs stored state** — The matching address is
  persisted so later requests go directly to the correct port.
- **Grant updates and responses synchronize the listener port** — Encrypted
  grant and response payloads carry the sender's live port; peers update their
  saved address only after envelope verification.
- **IPv4 and IPv6 rewriting stays safe** — Port replacement preserves ordinary
  hosts and bracketed IPv6 hosts without broadening address validation.

### Workbench remote-context interaction and privacy

- **The Add Context picker closes on outside click** — The composer anchors the
  picker with a ref and registers `pointerdown` only while open, removing it as
  soon as the picker closes or unmounts.
- **Inside selections remain usable** — `contains(event.target)` prevents the
  global listener from closing the menu before device, persona, or workspace
  toggles complete.
- **Device fingerprints leave the everyday picker** — The menu now shows the
  device name and granted-capability count only. Fingerprints remain available
  in trusted-device management and security-verification surfaces.

### Contracts, tests, documentation, and release

- **The tool-registry contract advances intentionally** — `RemoteHarness` joins
  native modules, the main-only set, resource metadata, progressive
  `remote_tools` bindings, and i18n aliases; locked registry counts and SHA-256
  contracts are updated.
- **Remote security regressions expand** — Coverage includes package-grant
  normalization, rejection of recursive `toolpack:remote_tools`, two-sided
  denial for ungranted packages, target project/workspace context, one-call
  permission binding and reset, approval only for invoke, read-only discovery,
  prefixed/bare package-name compatibility, required compatibility grants,
  persisted package defaults, 202 success semantics, event waiting, listener
  migration/fallback/discovery/synchronization, and real dual-gateway round
  trips.
- **Workbench regressions expand** — Tests cover direct-package settings,
  checkbox persistence and rounded-edge padding, Browser tool naming,
  localization, fallback-port status, chat-event allowlisting and refresh,
  outside-click behavior, and fingerprint removal.
- **The architecture handoff documents direct Harness control** — Design notes
  now record the preferred invocation chain, local approval boundary, package
  grants, compatibility fallback, event waiting, and live-list semantics.
- **The local beta5 release gate passes** — The locked
  `uv sync --locked --all-extras` environment completes Python `compileall`
  and all 1,474 pytest cases with unhandled thread warnings promoted to errors.
  All 32 WebUI JSX entries rebuild with generated assets matching frontend
  sources, all 44 Electron App Use Node tests pass, modified Python surfaces
  pass Ruff, and `git diff --check` is clean.
- **All active version surfaces move to beta5** — Python package metadata,
  Electron package and lock, README badges, documentation sidebar, WeChat
  channel headers, Workbench and PDF cache keys, `uv.lock`, and version tests
  now agree on `0.7.0b5` / `0.7.0-beta.5`.
- **The prerelease remains tag-driven** — `v0.7.0-beta.5` triggers the existing
  macOS DMG, Windows x64/ARM64 installer, and Linux AppImage workflow, frozen
  smoke checks, and a GitHub prerelease whose notes come from this section.

---

## [0.7.0b4] - 2026-07-27

This is the fourth `0.7.0` beta and includes every change since
`v0.7.0-beta.3`. It advances remote Cyrene control from a set of usable domain
commands into a durable end-to-end Agent workflow: remote state is isolated
from the high-write runtime database, a remote Agent can be started in one
supervised action, artifacts and chat attachments transfer in chunks without a
whole-file size ceiling, and the Workbench displays live transfer progress.
It also fixes chat interruption races, completes bilingual Memory, Schedule,
and Knowledge Base surfaces, and repairs Knowledge Base and Memory Sources
layouts across languages and enlarged UI text.

### Isolated remote-control database and upgrade migration

- **Remote state moves to a dedicated SQLite sidecar** — Pairings, peers,
  grants, replay nonces, command idempotency, and audit events now live in
  `<runtime-db>.remote-control` instead of competing with high-volume Workbench
  run events in the primary runtime database. The sidecar uses WAL, a
  30-second busy timeout, and its own connection lock.
- **Existing state migrates once and safely** — On first beta4 startup Cyrene
  detects legacy remote tables in the main database, copies only columns shared
  with the new schema, and records `split_remote_control_store_v1` in
  `remote_store_migrations`. The operation is reentrant and legacy tables stay
  in place for prerelease rollback.
- **Device identity remains stable** — Identity derivation still uses the
  original logical database path, preserving device IDs, fingerprints, and
  established trust after the storage split.
- **Default grants upgrade without broadening custom grants** — The default
  capability set now includes `approval:respond`, enabling a controller to
  answer a remote Agent's pending question. Migration adds it only when an
  existing grant exactly matches beta3's untouched default set.
- **Audit and errors identify their origin** — Remote Gateway records command
  completion and failure. Tool errors carry stable `code`, `error_origin`, and
  `retryable` fields so controller database contention, controller permission
  errors, transport failures, timeouts, and remote domain errors remain
  distinguishable.
- **Local fixtures follow the sidecar contract** — Root-level
  `.remote-control`, WAL, and SHM files are ignored, and regression fixtures
  and the checked test database are synchronized with the new storage model.

### Complete remote Agent workflow

- **New `RunRemoteCyrene` Agent tool** — In one supervised action, Cyrene
  resolves a trusted device explicitly selected by the current chat, creates a
  remote chat inside a shared project, sends a user-level instruction to start
  the remote Agent, and returns chat ID, run ID, cursor, state, and idempotency
  metadata.
- **The remote device retains its complete local harness** — Its Agent may use
  locally installed and authorized models, tools, skills, browser and computer
  use, files, and integrations. The controller gains no arbitrary HTTP, shell,
  or raw-tool bypass and cannot skip the remote sandbox, credentials,
  permissions, or approvals.
- **Remote execution modes remain bounded** — Only `default` and `plan` are
  accepted; cross-device requests cannot demand `auto` or `full_access`.
  Derived idempotency keys separately protect chat creation and run start.
- **Typed remote actions are documented precisely** — `RemoteCyreneAction`
  describes Chat, Run, Task, and Approval payloads and directs full workflows
  through chat creation, `chats.send`, `runs.events`, `runs.guide`, and
  `approvals.respond` rather than arbitrary commands.
- **Progressive tool registration is complete** — The new tool is wired into
  native modules, catalog, main-only restrictions, resource keys, and the
  `remote_control` capability package, while disclosure remains limited to
  chats with an explicitly selected remote device.
- **Architecture documentation is current** — The remote-control design now
  covers sidecar storage, all four remote Agent tools, full remote-harness
  semantics, approval loops, chunked files, permission boundaries, and current
  route and OpenAPI contracts.

### Unlimited whole-file artifact and attachment transfers

- **The old 10 MiB whole-file cap is removed** — `artifacts.read` now uses an
  offset-based protocol with 512 KiB default chunks and a 1 MiB maximum remote
  chunk. Responses include offset, chunk size, next offset, total size, EOF,
  progress, and Base64 chunk data while the complete file can be any size.
- **New `attachments.read` remote command** — It reads an attachment explicitly
  referenced by a target chat and preserves filename, media type, kind, width,
  height, and size metadata under the existing `artifact:read` capability.
- **New Control API attachment endpoint** —
  `GET /v1/control/chats/{chat_id}/attachments/{attachment_id}` returns the
  referenced file, while chat details expose a `download_url` for each valid
  attachment. OpenAPI, operation lists, schemas, and route contracts are
  updated.
- **Reads are bound to transcript references** — An attachment ID must occur in
  the target chat. Managed upload and export URLs remain confined to managed
  roots; an explicitly referenced local absolute path is transferable, but the
  endpoint cannot probe unrelated files.
- **The controller assembles streams automatically** —
  `RemoteCyreneStatus` requests consecutive chunks, verifies monotonic offsets,
  assembles a temporary file under `remote_transfers`, and registers the final
  result as a normal generated attachment. Partial and intermediate files are
  cleaned on success or failure.
- **Base64 stays out of model context** — The final tool result contains a local
  attachment descriptor, filename, and size rather than chunk or whole-file
  Base64, protecting context capacity.
- **Transfers report live progress** — The executor publishes
  `tool_call_progress` events with current and total bytes, ratio, and filename.
  Workbench trace cards render an accent progress bar and percentage while
  lifecycle merging preserves the richer resolved tool identity.

### Workbench chat reliability and context menus

- **Interruption no longer races persisted state** — `/api/chat/interrupt`
  waits for the Workbench chat record to settle from running to idle before
  responding. The frontend detaches its event stream only after the server
  accepts the interruption, preventing a resync from reading stale running
  state.
- **Interrupted chats become idle immediately** — A dedicated
  `onInterrupted` callback clears the live runtime and refreshes chat data.
  Session info uses the actual runtime as the sole Replying signal instead of
  trusting a stale `chat.status`.
- **Interrupt failures are visible** — The model checks HTTP status, runtime
  error feedback receives failures, and stream cleanup still runs safely.
- **Tool lifecycle merging preserves richer entries** — Empty nonterminal
  updates no longer overwrite a resolved tool name; progress, start, and finish
  events merge into one stable trace entry.
- **The Add Context menu stays inside narrow windows** — The entire context
  chip row is now the positioning container, the add-button anchor is static,
  and min/normal/max width constraints keep long Chinese and English labels
  visible without clipping.

### Memory, Schedule, and Knowledge Base localization

- **Memory is fully connected to Workbench i18n** — Titles, categories,
  sources, overview statistics, search, sorting, empty states, details,
  citations, relations, history, editing, deletion, and relative times now use
  shared translation keys with natural English date and relative-time output.
- **Memory Sources uses a resilient card layout** — The donut is centered above
  a full-width dot/label/percentage legend. Chinese, English, narrow sidebars,
  and enlarged UI text no longer produce percentage overlap, one-character
  English wrapping, or vertical labels.
- **Schedule dates switch with language** — Day, month, range, all-day event,
  and event-detail formatting uses Chinese or `en-US` month and weekday forms,
  and the page subscribes to language changes.
- **The real Knowledge Base route is localized** — The active Workbench route
  uses `workbench-library.jsx`; beta4 localizes that actual entry instead of
  only the unused fallback Knowledge page. Core sidebar, toolbar, filters,
  sorting, table, card, empty-state, batch, metadata, note, and tag text now
  switches language.
- **The blank Knowledge Base result area is repaired** — Header, Add menu, Sort
  menu, and batch-action JSX nesting is restored so toolbar, result table or
  card grid, workspace, and right detail panel are siblings again and existing
  items render normally.
- **Knowledge metadata labels are consistent** — Bibliography and file types,
  reading status, untitled fallbacks, author overflow, table columns,
  attachments, abstracts, notes, and tags share the `library.*` namespace.

### Settings, subagents, and compatibility

- **Internal subagent fuses leave the ordinary settings form** — Agent settings
  no longer expose execution-safety and discussion-limit implementation
  controls as everyday behavior preferences. Existing configuration remains
  compatible.
- **Cost-fuse currency is corrected** — Execution worker prompts display `¥`,
  and estimated USD cost is multiplied by 7.25 before comparison with the CNY
  ceiling, aligning presentation and enforcement.
- **All active version surfaces move to beta4** — Python package metadata,
  Electron package and lock, README badges, documentation sidebar, WeChat
  headers, WebUI and PDF asset cache keys, `uv.lock`, and version-contract tests
  now agree on `0.7.0b4` / `0.7.0-beta.4`.
- **README limitations move into dedicated documents** — The English and
  Chinese READMEs retain concise entry links, while operator and security
  boundaries, model and data requirements, API lifecycle, missing features,
  Windows source constraints, and release/manual gates now live in
  `docs/limitations.md` and `docs/limitations.zh-CN.md`.

### Tests and release gates

- **Remote storage regressions** cover legacy migration, the migration marker,
  exact default-grant upgrades, successful commands while the runtime database
  holds a write lock, audit completion, and error origins.
- **Remote Agent regressions** use two gateways to verify chat creation, Agent
  start, permission and language propagation, idempotency, and returned run
  metadata.
- **Transfer regressions** cover Control attachment downloads, chat-reference
  enforcement, referenced external files above 10 MiB, first and final chunks,
  continuous offsets, local assembly, attachment registration, Base64
  isolation, and progress events.
- **Workbench contract regressions** cover server-settled interruption, idle
  persistence, trace progress, tool identity merging, context-menu bounds,
  Memory/Schedule/Knowledge localization, Knowledge component hierarchy, and
  Memory Sources layout.
- **The local beta4 release gate passes** — The locked Python environment runs
  all 1,466 pytest cases with unhandled thread warnings promoted to errors,
  alongside 44 Electron App Use Node tests, rebuilding all 32 WebUI JSX
  entries, Python `compileall`, version consistency, and `git diff --check`.
- **The release workflow remains tag-driven** —
  `v0.7.0-beta.4` triggers the existing macOS, Windows x64/ARM64, and Linux
  PyInstaller plus Electron builds, frozen smoke tests, and a GitHub
  prerelease whose notes are extracted from this section.

---

## [0.7.0b3] - 2026-07-27

This is the third `0.7.0` beta. It completes the direct Cyrene-device control
work that followed `v0.7.0-beta.2`: Tailscale addresses are now first-class
direct-pairing targets, successful trust survives restarts, Connection settings
save automatically, and short-key copy, connection events, error feedback,
localization, and visual hierarchy have been comprehensively refined.

### Tailscale direct connections and address boundaries

- **Tailscale IPv4 addresses can pair directly** — Direct-address validation
  now explicitly accepts the `100.64.0.0/10` shared-address range, so Tailnet
  addresses in that range are no longer mistaken for public Internet
  addresses. Omitting the port still selects the Cyrene LAN listener default,
  `37841`.
- **The allowlist remains deliberately narrow** — Only Tailscale's
  `100.64.0.0/10` range was added to the existing loopback, private, and
  link-local rules. `100.63.255.255`, `100.128.0.1`, ordinary public
  addresses, URL-form inputs, invalid ports, and ports outside `1024..65535`
  remain rejected, so the pairing endpoint cannot become a general network
  request primitive.
- **Tailscale retains the complete Cyrene security protocol** — Address
  acceptance only permits the TCP/HTTP connection attempt. It does not bypass
  the one-time short key, Ed25519 device identity, X25519 key exchange,
  ChaCha20-Poly1305 E2EE, capabilities, project scopes, nonces, timestamps,
  replay protection, revocation, or auditing.
- **Old remote-version rejection is detected** — If the controller reaches
  another Cyrene over Tailscale but the remote beta2 build rejects pairing
  completion with its old local-network check, the controller returns the
  stable `remote_pairing_peer_update_required` code. Workbench now asks the
  user to update and restart the remote Cyrene and generate a new key instead
  of presenting the remote `409` as a misleading local-address error.
- **The two-sided upgrade requirement is explicit** — Pairing completion saves
  the controller's Tailnet source address on the controlled device, so both
  endpoints need beta3 or newer. If an older controlled device already claimed
  a key before rejecting completion, that key must not be reused; generate a
  fresh key after upgrading it.

### Trusted-device persistence and direct reuse

- **Successful pairing automatically adds a trusted device** — There is no
  extra Save or confirmation step. Once the bidirectional public-key proof
  completes, Device ID, display name, signing and exchange public keys,
  fingerprint, LAN/Tailscale address, directional capabilities, and project
  scopes are atomically stored in `remote_peers`.
- **Later use does not require another short key** — The short key only
  bootstraps first trust. When an Agent selects the device from Add Context,
  Remote Gateway reads the persisted peer identity, grant, and address and
  sends E2EE commands directly. A new key is only required after revocation,
  identity replacement, or intentional re-pairing.
- **Trust survives Cyrene restarts** — A new regression test reopens both the
  controller and controlled `RemoteControlStore` databases and verifies that
  the devices, saved addresses, `chat:read`/`chat:send` capabilities, and
  project scopes remain available rather than living only in process memory.
- **The real direct round trip remains covered** — The local two-instance test
  uses isolated SQLite databases, two real listeners, and bidirectional Remote
  Gateways to pair with a short key, send `chats.send`, execute on the
  controlled side, and return an encrypted response. Persistence assertions
  run after both listeners have been stopped.

### Automatic Connection settings and pairing interaction

- **The Save and Apply button is removed** — The remote-access switch saves
  immediately. Device-name edits save after a `600ms` idle debounce and flush
  pending drafts on blur, so users no longer have to infer whether a change
  has taken effect.
- **Automatic writes are serialized** — Rapid typing, immediately toggling the
  switch, or a failed preceding request cannot reorder durable settings. A
  version guard ignores stale responses so an older server response cannot
  overwrite a newer local draft; only the newest operation owns busy and error
  state.
- **Successful saves stay quiet; failures remain visible** — Routine automatic
  saves no longer create large success banners. Failures use the shared
  Feedback Service for a non-blocking error toast while retaining the backend's
  diagnostic text.
- **The short-key tile copies directly** — The key itself is an accessible
  button. Electron first uses the native clipboard exposed by Preload, normal
  browsers use the asynchronous Clipboard API, and unsupported contexts fall
  back to a hidden textarea plus `execCommand("copy")`. Both success and
  failure produce explicit toast feedback.
- **Pairing success explains future behavior** — The success message now states
  that the device was added to Trusted devices and can be selected in future
  conversations without entering another short key.

### Connection events, localization, and visual polish

- **Remote audit is renamed Connection events** — The settings page now
  presents gateway start/stop, setting updates, short-key claims, invitation
  acceptance, pairing completion, grant sync, revocation, command send/
  completion, and envelope rejection as a user-readable event stream instead
  of exposing internal snake-case names.
- **Event names and outcomes are fully bilingual** — English and Simplified
  Chinese labels cover the current 16 remote event types and 17 outcomes.
  Unknown values are still safely humanized. An absent outcome is displayed as
  Recorded rather than as a lone bullet.
- **Timestamps follow the local locale** — ISO 8601 UTC values are converted to
  the system's local date and time, with a diagnostic fallback for invalid or
  missing values. Command names and peer device IDs remain available as
  secondary metadata.
- **The outcome column is actually centered** — Green and red outcomes use a
  dedicated fixed column with horizontal and vertical Flex centering,
  wrapping, and consistent line height, avoiding clipped or drifting text.
- **Event typography is deliberately quieter** — Titles, timestamps, and
  outcomes are reduced to `12px`, `10px`, and `9.5px`; weight, line height,
  padding, gap, and column width are tightened so connection history reads as
  secondary information rather than competing with trusted-device and pairing
  actions.
- **The large pink settings notice is removed** — Invitation, copy, pairing,
  grant, revocation, and error feedback now share the standard Workbench toast.
  The sticky `remote-notice` node and styling have been deleted.
- **Frontend contracts cover the refined behavior** — Source-level regressions
  now lock debounce and blur flush, the absence of a Save button, Electron
  clipboard use, accessible labels, toasts, Event/Outcome localization, local
  time formatting, outcome centering, and removal of the legacy notice.

### Workbench chat renaming

- **Renaming no longer invokes the browser's native prompt** — The Conversation
  Rail menu opens a Workbench-native modal that follows the existing theme,
  radii, buttons, focus rings, and light/dark behavior, avoiding an
  uncontrollable system dialog that can also be blocked by Electron.
- **Validation and saving state are complete** — The dialog starts with the
  current title selected and enforces the 60-character limit. Empty,
  whitespace-only, unchanged, and currently-saving submissions are disabled;
  the value is trimmed before persistence.
- **Keyboard and accessibility behavior are explicit** — The modal supplies
  `role="dialog"`, `aria-modal="true"`, a labelled title and input, Escape and
  scrim-click dismissal, save-time close protection, and an accessible name
  for the close button.
- **Errors and success follow Workbench feedback conventions** — API errors
  remain inline with alert semantics and clear when editing resumes. Success
  uses the shared toast and closes the modal instead of losing failures behind
  a `window.prompt` call chain.
- **Backend persistence has a regression test** —
  `PATCH /api/workbench/chats/{chat_id}` stores the trimmed title, advances
  `updatedAt`, and writes the Workbench chat store. The frontend contract also
  locks out any return of `window.prompt`.

### Compatibility and verification

- **Control API and command scope are unchanged** — beta3 does not add arbitrary
  HTTP, shell, tool, or remote-desktop authority. The existing 23 Control API
  operations, 22 fixed remote commands, explicit capability/project grants,
  and Agent context selection remain the beta2 contract.
- **Existing LAN inputs remain compatible** — `127.0.0.1`, RFC 1918 IPv4,
  link-local, and existing local IPv6 behavior are unchanged. Tailscale IPv6
  unique-local addresses continue to pass through the existing private-IPv6
  rule.
- **Focused regression coverage was expanded** — Tests now cover Tailscale
  allowlist boundaries, in-range addresses, adjacent-address rejection,
  trusted-device persistence across store reopen, and the complete Connection
  settings interaction contract. The local beta3 release gate
  passed all `1,456` pytest cases, `44` Electron Node tests, rebuilding all 32
  WebUI JSX entries, Python `compileall`, version consistency, and
  `git diff --check`. Platform installers and frozen smoke tests remain the
  responsibility of the beta3-tagged GitHub Release workflow.
- **Windows ARM64 attachment is more reliable** — The post-release uploader
  for the experimental ARM64 installer now identifies the GitHub repository
  explicitly instead of depending on a checked-out working tree, so it can
  reliably attach the artifact after the primary release is created.

---

## [0.7.0b2] - 2026-07-27

The second 0.7.0 beta includes every change since `v0.7.0-beta.1`: terminal
wake-ups, completion-driven subagents, exact-scope permission review, end-to-end
remote device control, runtime, route, and Workbench consolidation, safe data
migration, release-pipeline improvements, arbitrary theme colors, and the
simplified source startup command.

### Remote Cyrene, device pairing, and control APIs

- Added an end-to-end remote-control protocol with per-device identities,
  Ed25519 signatures, X25519 key exchange, and ChaCha20-Poly1305 encryption.
  Envelopes bind sender, recipient, message ID, timestamp, and nonce; receivers
  enforce clock-skew limits, replay protection, signature verification, and
  authenticated headers. Relays route ciphertext without seeing command data.
- Added expiring short-code LAN pairing and WSS relay pairing. Invitations bind
  capabilities and project scopes, while identities, peers, grants,
  revocations, nonces, and audit events are persisted. Private material prefers
  the OS keyring and uses a protected local fallback when the keyring is not
  available.
- Remote authorization now checks direction, capability, project scope, and
  command type. Project-scoped commands fail closed without a project ID, grant
  changes synchronize continuously, revocations propagate immediately, and
  side-effecting requests require idempotency keys.
- Added commands for project discovery; chat listing, creation, reading, and
  sending; run state, cursor-addressable events, guidance, and interruption;
  task listing, creation, reading, dispatch, plan approval, step execution,
  pause, resume, and cancellation; approval responses; and bounded artifact
  listing and reads.
- Added a versioned `/api/control` surface with strict request/response schemas,
  run-event cursors, project ownership checks, task-transition validation,
  artifact path/size boundaries, and stable error responses. Remote commands
  reuse these Workbench domain boundaries instead of bypassing them.
- Added progressive remote Agent tools for listing explicitly paired devices,
  reading connection status, and invoking an action on a user-selected device.
  Catalog, package disclosure, runtime support, and metadata are integrated
  without exposing remote tools to every run by default.
- Added the standalone `cyrene-relay` console command. The WebSocket relay
  verifies registrations, routes online peers, returns delivery receipts,
  applies message-size limits, reconnects with backoff, and works across source
  installs on macOS, Windows, and Linux.
- Added a Connections settings panel for device identity, fingerprint, local
  addresses, relay state, paired peers, bidirectional grants, project scopes,
  last-seen status, and audit history. Chat composers can select one or more
  remote devices, and the selection persists per chat across reloads, forks,
  and deletes.

### Durable runs, remote recovery, and portable data

- Workbench run metadata and sequence-numbered events are now retained in
  SQLite for seven days. Reconnects can recover by run or chat ID and resume
  from a cursor; completed runs remain replayable. Startup marks unfinished
  runs as `process_restarted` and appends a durable terminal error event.
- The composer remains editable while an Agent runs. Empty input still
  interrupts; non-empty input guides the current run. The Control API and
  remote command layer use the same inbox and run-ID semantics.
- Managed attachment, Knowledge, Library, and learned-script paths can be
  relocated after backup restore or an app-data-root change. Resolution remains
  inside managed roots, so deletion and deduplication cannot escape into
  arbitrary filesystem locations.
- Backup and configuration recovery now cover unavailable keyrings, encryption
  fallback keys, old configuration migration, database and attachment restore,
  learned-script references, and cross-platform path formats while retaining
  diagnosable errors for corrupt state.
- Chat deletion now uses optimistic UI with full rollback of active selection,
  list position, fork-source metadata, and active-chat state when the request
  fails.

### Appearance, search, and settings experience

- Theme colors now support arbitrary values in addition to eight compact
  presets. The custom picker includes a saturation/value plane, vertical hue
  strip, HEX field, native color input, current/new previews, reset, cancel,
  and apply actions.
- Selection feedback now uses a white check, one accent ring, and a restrained
  halo. Swatch size and spacing prevent overlap; the transparent custom entry
  matches preset dimensions and is vertically centered. The popover, HEX field,
  and preview were compacted, and native dark focus/range outlines were removed.
- Added a contracted shared Search Overlay stylesheet and completed bilingual
  Settings copy, focus behavior, narrow-layout handling, and failed-form-state
  retention for Remote, Appearance, shortcuts, and long configuration forms.

### Agents, subagents, and long-running work

- `StartShell(wake_on_exit=true)` can now outlive the current Agent turn. Cyrene
  persists the shell/chat/project/run relationship and starts a fresh Workbench
  turn with the exit code and bounded terminal tail. Busy chats queue the wake
  until their current run finalizes.
- Subagents now have explicit execution and discussion modes. Execution workers
  are governed by success criteria and evidence instead of the main Agent's
  normal round limit; discussion agents use separate round, per-agent message,
  total message, message-length, tool, wall-time, and information-gain budgets.
- Execution workers gained renewable leases, evidence checkpoints, repeated
  no-progress detection, and wide tool-call, wall-time, cost, and context safety
  fuses. Incomplete work retains partial results with an explicit outcome.
- Duplicate active Agent IDs are rejected, discussion budgets are isolated by
  discussion ID, cancellation/timeout/incomplete states are distinct, lifetime
  metrics survive reactivation, and the parent monitor has a bounded deadline.
- `send_message` is now a stable direct tool independent of the Delivery
  package. Tool lifecycle events always pair started calls with completed,
  failed, or cancelled terminal events, including progressive gateway calls.
- Added `memory.list` for a complete, countable cross-session and project memory
  inventory while preserving recall/search/save/retire boundaries.

### Permissions, safety, and auditability

- Automatic approval no longer grants full access to the rest of a run. Each
  approval creates a one-shot fingerprint bound to the exact tool, operation,
  permission kind, canonical path, command or external arguments, and reason.
- Shell and external MCP execution now elevate according to actual scope.
  Default mode keeps simple workspace-local commands smooth, while external
  working directories/paths, command substitution, opaque interpreters,
  network executables, auto-mode process execution, and MCP calls require exact
  review. Unknown MCP tools fail closed.
- A new `permission_decisions` table records session, round, source, tool,
  operation, path, result, rationale, and fingerprint. Workbench renders the
  scoped approval or denial; string values such as `"false"` cannot be treated
  as approval.
- Permission mode is normalized and persisted across retry, fork, replay, and
  recovery. Invalid modes fail closed. Forks retain attachments and state
  boundaries, and failed retries preserve the old public reply until a
  replacement succeeds.

### Performance, scheduling, and Workbench workflows

- Scheduled-task polling, proactive heartbeat, behavior learning, SOUL
  stewardship, and short-term cleanup now have independent coalesced cadences.
  Heavy maintenance is no longer coupled to every due-task poll, and the
  steward default/minimum interval is one hour.
- Behavior learning coalesces completed turns into one quiet-period job when no
  scheduler exists and avoids a second per-turn job in normal server runtimes.
  Single-tool, low-information turns skip the learning LLM.
- Usage and latency writes share database batches. Workspace finalization
  reuses unchanged snapshots based on mtime/ctime/size and marks change sets as
  exclusive or overlapping with the relevant run IDs.
- Electron gained a dedicated trusted browser-input module with React-compatible
  native setters, keyboard/input events, per-session tabs, shared login state,
  stale closed-tab protection, user-event learning telemetry, and background
  renderer throttling.
- Workbench now completes tool activities in place, shows finalization before
  workspace persistence, reconnects without resubmitting messages, truncates
  retries only after durable terminal events, and keeps LLM, plan, inbox,
  browser, and tool traces independent and localized.
- Additional Workbench hardening covers last-message retry, manual context
  compaction, project/user workspace selection, long paths, customizable
  shortcuts, clipboard/pasted files, drag-and-drop, narrow rails, native Linux
  framing and directory selection, durable settings forms, and actionable
  Knowledge, Memory, and learned-skill views.
- Literature Library regressions now cover project isolation, CRUD/statistics,
  trash and permanent batch deletion, file-type filtering, existing Knowledge
  bridging, source abstracts, idempotent Zotero sync, inline media, unique read
  events, and selection cleanup after filtering.

### Architecture, compatibility, and data

- All FastAPI adapters are centralized under `src/route/`, with registry-based
  assembly for Agent, Workbench, Settings, Tasks, Knowledge, Memory, Learning,
  Maps, Channels, System, and Code. Domain services no longer depend on WebUI.
- Canonical source ownership is organized under `agent/`, `workbench/`,
  `model_runtime/`, `learning/`, `runtime/`, `observability/`, `knowledge/`,
  `channels/`, `tooling/`, and `tool_impl/`. Stable public facades remain for
  `call_llm`, browser, subagent, memory, and tools.
- Historical imports resolve lazily to the same canonical module objects,
  preserving monkeypatch behavior, metadata, and executable aliases. Frozen
  smoke tests verify every legacy alias.
- The legacy `store/cyrene.db` migrates only when the new
  `store/cyrene.runtime.database` is empty. Migration uses SQLite backup
  semantics including WAL state, runs `quick_check`, writes an idempotent
  marker, switches atomically, and retains the source for rollback.
- Web, CLI, Electron, PyInstaller, and daemon modes now share runtime context,
  bootstrap, service, scheduler, update, and shielded shutdown ownership.
  Electron still launches the physical `local_cli.py`, which selects the
  checkout virtual environment.
- The canonical source command is now `uv run python -m cyrene`. The no-argument
  module entry starts the sole Workbench UI, `--workbench` remains compatible,
  Telegram requires `--telegram`, and `cyrene start` uses the same default.

### Single Workbench, build, and documentation

- WebUI now has one source tree under `src/webui/frontend`, organized into
  entry, platform, shared, and Workbench features, with one committed build
  output under `src/webui/static/app`. The classic UI, duplicate
  `workbench-webui`, legacy selector, redundant assets, and dead preload API
  were removed.
- Bootstrap readiness, navigation, SSE events, API/data storage, theme, i18n,
  Markdown/math/highlighting, diff, PDF, search, feedback, and browser view are
  shared infrastructure. Electron always loads this Workbench from the dynamic
  Python backend port.
- Regular CI now compiles Python and runs the complete locked all-extras pytest
  suite, rebuilds and checks committed WebUI output, and runs Electron App Use
  tests. Platform packaging and frozen smoke tests remain release gates.
- The release workflow now caches Python and npm dependencies from lockfiles,
  uses `npm ci --prefer-offline` for Electron and WebUI, and disables redundant
  artifact compression. macOS, Windows x64, and Linux publish the prerelease
  immediately; experimental Windows ARM64 runs outside the critical path and
  attaches its installer later with a clobber-safe release upload.
- Windows ARM64 now persists static OpenSSL packages through vcpkg's files
  binary provider and retains pip's locally built cryptography wheel. Cache
  keys include platform, architecture, lockfiles, and workflow inputs while
  preserving the frozen application's static-OpenSSL requirement.
- The strict 259-operation OpenAPI baseline was recaptured after reviewing ten
  generator-level schema deltas and now pins FastAPI 0.136.1 and Pydantic
  2.13.4; no schema fields are ignored.
- English and Chinese README, installation, usage, configuration, architecture,
  development, browser, project-note, handoff, roadmap, and design-QA material
  now match the single Workbench, package ownership, database name, managed
  processes, Literature/Zotero scope, WeChat QR setup, budget/backup/keyring
  boundaries, and Windows SimpleXNG limitation. Obsolete local QA screenshots
  were removed.
- The local beta2 release baseline passed all 1,449 pytest tests in the locked
  Python 3.12 environment, 49 Electron App Use/browser-input Node tests, the
  complete 32-entry WebUI rebuild, Python compilation, version consistency, and
  `git diff --check`. Platform packages and frozen smoke tests remain owned by
  the tag-triggered release workflow.

---

## [0.7.0b1] - 2026-07-23

The first 0.7.0 beta combined the post-0.6.17 Literature Library, proactive
Agent behavior changes, progressive tool-package disclosure, and cache/terminal
reply hardening.

- Added a project-isolated Literature Library with collections, tags,
  table/card views, search/filtering, a resizable detail workspace, metadata,
  notes, attachments, relations, reading status, themes, and responsive states.
- Idempotently mapped existing `kb_documents` into each project's Library
  without copying files or crossing project boundaries.
- Added file/PDF and CSL JSON/RIS/BibTeX import, Zotero Local API incremental
  sync, citation rendering, BibTeX export, and attachment-aware reading.
- Added Agent-facing structured Library listing, hybrid evidence search, and
  bounded updates of verified metadata.
- Replaced the full model-facing schema list with stable direct tools plus up
  to 12 package gateways using `discover → describe → invoke`.
- Kept Phase 1 and Phase 2 wire arrays byte-stable while enforcing phase policy
  at runtime; package switches now control schemas, prompts, and permissions.
- Showed actually used tool packages in Context rather than every enabled
  package.
- Removed an unnecessary full-history wrap-up when Phase 2 already produced a
  valid final answer, and hardened every final/stream/persistence path against
  DSML leakage.
- Made `npm run dev` launch Electron directly through `local_cli.py`.
- Constrained proactive work to one evidence-backed incremental task without
  modifying or deleting existing files.

Validation included 1,227 pytest tests, Ruff, Python compilation, Workbench and
PDF.js builds, 44 Node App Use tests, Electron syntax checks, Python
wheel/sdist, the macOS Electron package, frozen smoke tests, and version/lock
consistency.

---

## [0.6.17] - 2026-07-23

- Added compact navigation for long conversations and accurate summaries for
  attachment-only messages.
- Added a return-to-latest control when reading older messages.
- Made browser PiP avoid only vertically intersecting messages, improved
  drag/resize/reload stability, and deferred avoidance reflow during scrolling.
- Hardened guarded navigation credentials and takeover of links that open new
  tabs; improved interactive-element snapshots and removed empty live cards.

## [0.6.16-fix] - 2026-07-22

- Prevented browser PiP from covering the messages being read and stabilized
  layout during movement, streaming, and resize.
- Required short-lived snapshot-bound credentials for otherwise unreachable
  direct navigation, blocked duplicate navigation, and automatically adopted
  newly opened tabs.
- Improved snapshot relevance and avoided blank in-progress message bubbles.

## [0.6.16] - 2026-07-22

- Added per-run workspace change sets and reviewable diffs without requiring
  Git.
- Made PDF analysis select relevant pages across a document and moved PDF.js to
  its compatible legacy build.
- Added a launch screen that waits for first-screen readiness.
- Required Agents to prefer visible page links, improved fullscreen video and
  browser guidance, unified upload icons, and hid the disconnected sign-out UI.

## [0.6.15] - 2026-07-22

- Added an Agent composer and visible progress to maximized browser mode.
- Improved native/fallback browser transitions and Context polling efficiency.
- Stabilized context thresholds and strengthened visible-page-first navigation.

## [0.6.14] - 2026-07-18

- Made `browser_scroll` target real nested scroll regions using trusted wheel
  input, optional element refs or coordinates, and measured deltas.
- Added accurate root-versus-container user scroll telemetry and matching
  Electron/Playwright behavior.

## [0.6.13] - 2026-07-18

- Added draggable/resizable in-conversation browser PiP and platform-correct
  fullscreen video.
- Added guarded browser file upload, verified backup/restore with rollback,
  faster global search, safer App Use scrolling, and persistent `quit` replies.

## [0.6.12] - 2026-07-17

- Removed bundled Playwright/Chromium by default and unified browser tooling on
  Electron's `WebContentsView`.
- Added the live Context inbox, durable deduplicated mid-run guidance, and a
  compact Git-style branch tree.

## [0.6.11] - 2026-07-16

- Added per-session model affinity and failure cooldown.
- Returned clickable references from browser navigation.
- Gated App Use capabilities by platform and fixed live/persisted timeline
  ordering.

## [0.6.10] - 2026-07-15

- Simplified learned skills around explicit purpose and script synthesis.
- Calculated cost from the actual response model and cache usage.
- Kept Workbench surfaces mounted to remove page-switch flashes and improved
  reasoning activity timelines and context-window fallback behavior.

## [0.6.9] - 2026-07-14

- Made App Use coordinate operations auditable with screenshots and measured
  points.
- Made project activation an atomic lightweight update and added guarded
  project/chat caches.

## [0.6.8] - 2026-07-14

- Required fresh, bounds-checked App Use coordinates and explicit outcome
  confidence.
- Automated repeated-workflow skill learning and added bounded tool timeouts,
  non-blocking file I/O, and safer Workbench persistence retries.

## [0.6.7] - 2026-07-13

- Added the complete desktop pointer action set, atomic key sequences, and text
  selection.
- Fixed packaged App Use provider paths and added pasted files/images plus
  optimistic messages and guidance.

## [0.6.6] - 2026-07-13

- Shipped macOS and Windows desktop-app automation through a unified App Use
  gateway.
- Reduced latency by waking the Agent before asynchronous telemetry/database
  persistence and moving chat reads off the event loop.

## [0.6.5] - 2026-07-13

- Added durable mid-run Agent guidance, visible model failover, resource-keyed
  tool scheduling, and direct visual analysis of image attachments.

## [0.6.4] - 2026-07-11

- Added managed background-task shutdown and an embedded PDF viewer.
- Reworked project-isolated behavior learning and automatically completed goals
  whose acceptance criteria passed.

## [0.6.3] - 2026-07-07

- Added learned skills, auditable browser behavior capture, Chinese/English UI,
  paginated Knowledge, and adaptive context budgeting.

## [0.6.2] - 2026-07-05

- Added budget/economy controls, a localized native macOS menu, explicit
  send-file confirmation, mixed memory injection, and summary project queries.

## [0.6.1] - 2026-07-01

- Completed browser click/input/wait/network/tab tooling and added the persistent
  Electron Quick Chat tray workflow.

## [0.6.0] - 2026-06-29

- Introduced the project-centric Workbench, global Quick Chat, three-layer
  memory, live browser takeover, prompt-cache optimization, and Windows ARM64
  packages.
- Added transactional SQLite storage, workspace path safety, editable/forkable
  chats, artifact download validation, context compaction, honest task planning,
  durable runs, and independent subagent status.

## [0.5.0] - 2026-06-07

- Added live browser takeover, deep reflection, desktop authentication backed by
  the OS keyring, SSRF protection, PDF viewing, permission snapshots, and
  confirmation for high-risk tools.

## [0.4.7] - 2026-05-24

- Added directory/archive skill installation, portable update paths, compact
  learned arguments, executable-path handoff, and the flat-surface UI refresh.

## [0.4.2] - 2026-05-24

- Fixed terminal true color and control-sequence handling, cached Shell previews
  across conversations, and made terminal layout responsive.

## [0.4.1] - 2026-05-23

- Added section-by-section long Deep Research reports with a requested length
  handshake and CJK-capable PDF export.
