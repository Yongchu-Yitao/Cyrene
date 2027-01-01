// Modular T3 floating command islands for Memory & Skill Learning workspaces.
// Mirrors Knowledge Base's single-row 44px / 15px command island.

var h = React.createElement;
var useEffect = React.useEffect;
var useRef = React.useRef;

function useMenuOutsideDismiss(open, rootRef, onClose) {
  useEffect(function () {
    if (!open || typeof document === "undefined") return undefined;
    function onPointerDown(event) {
      var node = rootRef.current;
      if (node && event.target && node.contains(event.target)) return;
      onClose();
    }
    function onKeyDown(event) {
      if (event.key === "Escape") onClose();
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return function () {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, rootRef, onClose]);
}

function memIcon(props, children) {
  return h("svg", Object.assign({
    viewBox: "0 0 24 24",
    width: 15,
    height: 15,
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.9,
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true",
  }, props || {}), children);
}

function handleMenuKeyDown(event, onClose) {
  if (event.key === "Escape") {
    onClose();
    var trigger = event.currentTarget.previousElementSibling;
    if (trigger) trigger.focus();
    return;
  }
  if (["ArrowUp", "ArrowDown", "Home", "End"].indexOf(event.key) < 0) return;
  event.preventDefault();
  var items = Array.prototype.slice.call(event.currentTarget.querySelectorAll('[role="menuitemradio"]'));
  var current = items.indexOf(document.activeElement);
  var delta = event.key === "ArrowUp" ? -1 : 1;
  var next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : (current + delta + items.length) % items.length;
  if (items[next]) items[next].focus();
}

function MemoryIslandDropdown(props) {
  var menuId = "wb-memory-" + props.id + "-menu";
  var isActive = props.highlightActive && Boolean(props.value) && props.value !== "all";
  var triggerCls = "wb-mem-tool" + (isActive ? " on" : "") + (props.isSort ? " wb-mem-sort-trigger" : "");
  return h("div", { className: "wb-mem-tool-wrap" },
    h("button", {
      type: "button",
      className: triggerCls,
      "aria-haspopup": "menu",
      "aria-expanded": props.open,
      "aria-controls": menuId,
      onClick: props.onToggle,
    },
      h("span", null, props.label),
      memIcon({ width: 12, height: 12, strokeWidth: 2 }, h("path", { d: "m6 9 6 6 6-6" }))),
    props.open && h("div", {
      id: menuId,
      className: "wb-mem-menu",
      role: "menu",
      onKeyDown: function (event) { handleMenuKeyDown(event, props.onClose); },
    }, props.options.map(function (option) {
      var selected = props.value === option.id;
      return h("button", {
        key: option.id,
        type: "button",
        role: "menuitemradio",
        "aria-checked": selected,
        className: selected ? "sel" : "",
        onClick: function () { props.onSelect(option.id); props.onClose(); },
      },
        h("span", null, option.label),
        selected && memIcon({ width: 13, height: 13, strokeWidth: 2.2 }, h("path", { d: "m5 12.5 4.5 4.5L19 7" })));
    })));
}

function IslandSearchField(props) {
  var clearBtn = h("button", {
    type: "button",
    className: "wb-mem-search-clear",
    title: props.clearLabel,
    "aria-label": props.clearLabel,
    onClick: function () { props.onQuery(""); },
  }, memIcon({ width: 13, height: 13, strokeWidth: 2 }, h("path", { d: "m6 6 12 12M18 6 6 18" })));

  return h("label", { className: "wb-workbench-searchbox wb-mem-searchbox" },
    memIcon({ width: 15, height: 15 }, [
      h("circle", { key: "c", cx: 11, cy: 11, r: 7 }),
      h("path", { key: "p", d: "m20 20-3.2-3.2" }),
    ]),
    h("input", {
      type: "text",
      placeholder: props.placeholder,
      value: props.query,
      onChange: function (e) { props.onQuery(e.target.value); },
    }),
    props.query ? clearBtn : null);
}

export function MemoryCommandIsland(props) {
  var t = props.t;
  var controlsRef = useRef(null);
  useMenuOutsideDismiss(Boolean(props.menu), controlsRef, function () { props.onMenu(""); });
  return h("div", { className: "wb-workbench-filterbar wb-mem-toolbar" },
    h("div", { className: "wb-mem-command-island" },
      h(IslandSearchField, {
        query: props.query, onQuery: props.onQuery,
        placeholder: props.searchPlaceholder || t("memory.searchPlaceholder", "Search memory…"),
        clearLabel: t("memory.clearSearch", "Clear search"),
      }),
      h("span", { className: "wb-mem-island-sep", "aria-hidden": "true" }),
      h("div", { ref: controlsRef, className: "wb-workbench-toolbar-controls wb-mem-tools" },
        h(MemoryIslandDropdown, {
          id: "type", label: props.typeLabel, options: props.typeOptions, value: props.activeCat,
          highlightActive: true, open: props.menu === "type",
          onToggle: function () { props.onMenu(props.menu === "type" ? "" : "type"); },
          onClose: function () { props.onMenu(""); }, onSelect: props.onCat,
        }),
        h(MemoryIslandDropdown, {
          id: "source", label: props.sourceLabel, options: props.sourceOptions, value: props.sourceFilter,
          highlightActive: true, open: props.menu === "source",
          onToggle: function () { props.onMenu(props.menu === "source" ? "" : "source"); },
          onClose: function () { props.onMenu(""); }, onSelect: props.onSource,
        }),
        h(MemoryIslandDropdown, {
          id: "sort", label: props.sortLabel, options: props.sortOptions, value: props.sortKey,
          highlightActive: false, isSort: true, open: props.menu === "sort",
          onToggle: function () { props.onMenu(props.menu === "sort" ? "" : "sort"); },
          onClose: function () { props.onMenu(""); }, onSelect: props.onSort,
        }),
        h("span", { className: "wb-mem-island-sep", "aria-hidden": "true" }),
        h("button", {
          type: "button",
          "data-tour": "memory_new",
          className: "wb-mem-new-btn wb-mem-island-add",
          onClick: props.onCreate,
        },
          memIcon({ width: 14, height: 14, strokeWidth: 2.3 }, h("path", { d: "M12 5v14M5 12h14" })),
          h("span", null, t("memory.new", "New memory"))))));
}

function SkillCreateMenu(props) {
  var t = props.t;
  return h("div", { className: "wb-mem-tool-wrap" },
    h("button", {
      type: "button",
      className: "wb-mem-new-btn wb-mem-island-add",
      "aria-haspopup": "menu",
      "aria-expanded": props.open,
      onClick: props.onToggle,
    },
      memIcon({ width: 14, height: 14, strokeWidth: 2.3 }, h("path", { d: "M12 5v14M5 12h14" })),
      h("span", null, t("library.addShort", "Add"))),
    props.open && h("div", { className: "wb-mem-menu wb-skill-create-menu", role: "menu" },
      h("button", { type: "button", role: "menuitem", onClick: function () { props.onClose(); props.onOpenModal("from_chat"); } },
        memIcon({ width: 14, height: 14 }, h("path", { d: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z" })),
        h("span", null, t("memory.skillLearning.distillFromChat", "Distill from chat"))),
      h("button", { type: "button", role: "menuitem", onClick: function () { props.onClose(); props.onOpenModal("from_prompt"); } },
        memIcon({ width: 14, height: 14 }, [
          h("rect", { key: "r", x: 4, y: 3, width: 16, height: 18, rx: 2 }),
          h("path", { key: "p", d: "M8 8h8M8 12h8M8 16h5" }),
        ]),
        h("span", null, t("memory.skillLearning.newFromPrompt", "New skill")))));
}

export function SkillCommandIsland(props) {
  var t = props.t;
  var controlsRef = useRef(null);
  useMenuOutsideDismiss(Boolean(props.menu), controlsRef, function () { props.onMenu(""); });
  var activeOpt = props.filterItems.find(function (it) { return it.id === props.filter; }) || props.filterItems[0];
  return h("div", { className: "wb-workbench-filterbar wb-mem-toolbar wb-skill-toolbar" },
    h("div", { className: "wb-mem-command-island" },
      h("div", { className: "wb-learning-toolbar-title" },
        h("button", {
          type: "button",
          className: "wb-mem-iconbtn",
          onClick: props.onExit,
          title: t("memory.learning.backToMemory", "Back to memory"),
          "aria-label": t("memory.learning.backToMemory", "Back to memory"),
        }, memIcon({ width: 16, height: 16, strokeWidth: 2 }, h("path", { d: "m15 18-6-6 6-6" }))),
        h("b", null, t("memory.learning.title", "Skill learning"))),
      h("span", { className: "wb-mem-island-sep", "aria-hidden": "true" }),
      h(IslandSearchField, {
        query: props.query, onQuery: props.onQuery,
        placeholder: props.searchPlaceholder || t("memory.skillLearning.searchPlaceholder", "Search skills…"),
        clearLabel: t("memory.clearSearch", "Clear search"),
      }),
      h("span", { className: "wb-mem-island-sep", "aria-hidden": "true" }),
      h("div", { ref: controlsRef, className: "wb-workbench-toolbar-controls wb-mem-tools" },
        h(MemoryIslandDropdown, {
          id: "skill-filter",
          label: activeOpt ? activeOpt.label : "",
          options: props.filterItems,
          value: props.filter,
          highlightActive: true,
          open: props.menu === "filter",
          onToggle: function () { props.onMenu(props.menu === "filter" ? "" : "filter"); },
          onClose: function () { props.onMenu(""); },
          onSelect: props.onFilter,
        }),
        h("span", { className: "wb-mem-island-sep", "aria-hidden": "true" }),
        h(SkillCreateMenu, {
          t: t,
          open: props.menu === "create",
          onToggle: function () { props.onMenu(props.menu === "create" ? "" : "create"); },
          onClose: function () { props.onMenu(""); },
          onOpenModal: props.onOpenModal,
        }))));
}
