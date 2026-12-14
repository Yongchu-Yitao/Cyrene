var useLeftEffect = React.useEffect;
var useLeftLayoutEffect = React.useLayoutEffect || React.useEffect;
var useLeftRef = React.useRef;
var useLeftState = React.useState;

var LEFT_VIEW_SAT_WIDTH = 66;
var LEFT_VIEW_SAT_GAP = 10;
var LEFT_VIEW_MERGED_WIDTH = 36;

function readInitialRailViewState() {
  var cached = typeof window !== "undefined" ? window.__cyreneRailViewState : null;
  if (cached && typeof cached === "object") {
    return { available: !!cached.available, view: cached.view === "file" ? "file" : "chat" };
  }
  return { available: false, view: "chat" };
}

function useLeftRailViewState() {
  var [railState, setRailState] = useLeftState(readInitialRailViewState);
  useLeftEffect(function () {
    function handleRailViewState(event) {
      var detail = event && event.detail;
      if (!detail || typeof detail !== "object") return;
      var next = { available: !!detail.available, view: detail.view === "file" ? "file" : "chat" };
      setRailState(function (cur) {
        return cur.available === next.available && cur.view === next.view ? cur : next;
      });
    }
    window.addEventListener("workbench:rail-view-state", handleRailViewState);
    return function () { window.removeEventListener("workbench:rail-view-state", handleRailViewState); };
  }, []);
  return railState;
}

function wbReadMaxMotherWidth(motherNode) {
  if (!motherNode || typeof getComputedStyle !== "function") return Infinity;
  var maxW = parseFloat(getComputedStyle(motherNode).maxWidth);
  return Number.isFinite(maxW) && maxW > 0 ? Math.floor(maxW) : Infinity;
}

function useMeasuredMotherWidth(motherRef, sizerRef, depsKey) {
  var [width, setWidth] = useLeftState(0);
  useLeftLayoutEffect(function () {
    if (!sizerRef.current) return;
    function measure() {
      var sizer = sizerRef && sizerRef.current;
      var mother = motherRef && motherRef.current;
      var raw = sizer ? Math.ceil(sizer.getBoundingClientRect().width) : (mother ? Math.ceil(mother.getBoundingClientRect().width) : 0);
      if (raw <= 0) return;
      var next = Math.min(raw, wbReadMaxMotherWidth(mother));
      if (next > 0) setWidth(function (cur) { return cur === next ? cur : next; });
    }
    measure();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro && sizerRef && sizerRef.current) ro.observe(sizerRef.current);
    if (typeof window !== "undefined") window.addEventListener("resize", measure);
    return function () {
      if (ro) ro.disconnect();
      if (typeof window !== "undefined") window.removeEventListener("resize", measure);
    };
  }, [depsKey]);
  return width;
}

function leftClusterClasses(split, ready) {
  return {
    clusterCls: "workbench-left-cluster" + (split ? " has-view-split" : " is-view-merged") + (ready ? " is-goo-ready" : ""),
    satCls: "workbench-left-view-sat" + (split ? " is-split" : " is-merged"),
  };
}

function computeLeftClusterGeometry(activePage, railState, motherWidth) {
  var isWorkPage = !activePage || activePage === "chat";
  var split = isWorkPage && !!railState.available;
  var ready = motherWidth > 0;
  var satWidth = split ? LEFT_VIEW_SAT_WIDTH : LEFT_VIEW_MERGED_WIDTH;
  var satGap = split ? LEFT_VIEW_SAT_GAP : -LEFT_VIEW_MERGED_WIDTH;
  var cls = leftClusterClasses(split, ready);
  return {
    isWorkPage: isWorkPage,
    split: split,
    ready: ready,
    satWidth: satWidth,
    satGap: satGap,
    clusterCls: cls.clusterCls,
    clusterStyle: ready ? { "--wb-left-project-w": motherWidth + "px" } : undefined,
    satCls: cls.satCls,
    satStyle: ready ? { width: satWidth + "px", marginRight: satGap + "px" } : undefined,
  };
}

function WorkbenchLeftGooStage({ ready, satWidth, satGap, motherWidth }) {
  if (!ready || motherWidth <= 0) return null;
  var fillSatW = Math.max(0, satWidth - 2);
  var fillMotherW = Math.max(0, motherWidth - 2);
  return (
    <div className="workbench-island-goo-stage workbench-left-goo-stage" aria-hidden="true">
      <svg className="workbench-island-goo-defs" width="0" height="0">
        <defs>
          <filter id="wb-left-goo-filter" x="-25%" y="-70%" width="150%" height="240%">
            <feGaussianBlur in="SourceGraphic" stdDeviation="5.5" result="blur" />
            <feColorMatrix in="blur" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 19 -9" />
          </filter>
        </defs>
      </svg>
      <div className="workbench-island-goo-layer workbench-left-goo-layer is-border">
        <span className="workbench-island-goo-blob is-left-view" style={{ width: satWidth + "px", marginRight: satGap + "px" }} />
        <span className="workbench-island-goo-blob is-left-project" style={{ width: motherWidth + "px" }} />
      </div>
      <div className="workbench-island-goo-layer workbench-left-goo-layer is-fill">
        <span className="workbench-island-goo-blob is-left-view" style={{ width: fillSatW + "px", marginRight: (satGap + 2) + "px" }} />
        <span className="workbench-island-goo-blob is-left-project" style={{ width: fillMotherW + "px" }} />
      </div>
    </div>
  );
}

function WorkbenchLeftViewTab({ compact, selected, split, itemId, label, onClick, onKeyDown, icon }) {
  return (
    <button
      type="button"
      role={compact ? "menuitemradio" : "tab"}
      aria-checked={compact ? selected : undefined}
      aria-selected={compact ? undefined : selected}
      aria-label={label}
      title={label}
      tabIndex={split ? 0 : -1}
      data-workbench-topbar-item={split ? itemId : undefined}
      className={compact ? "workbench-avatar-menu-item" : "workbench-left-view-btn" + (selected ? " is-selected" : "")}
      onClick={onClick}
      onKeyDown={onKeyDown}
    >
      {icon}
      {compact && <span>{label}</span>}
      {compact && selected && (
        <svg className="workbench-avatar-view-check" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m3 8 3.2 3.2L13 4.5" />
        </svg>
      )}
    </button>
  );
}

function WorkbenchLeftViewButtons({ compact, split, activeView, onSelectView, onKeyDown, t }) {
  var chatIcon = (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z" />
      <path d="M8 9.5h8M8 13.5h5" />
    </svg>
  );
  var filesIcon = (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 7a2 2 0 0 1 2-2h4.5l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
    </svg>
  );
  return (
    <div className={compact ? undefined : "workbench-left-view-body" + (split ? " is-visible" : "")} role={compact ? "group" : "tablist"} aria-label={t("workbench.topbar.viewSwitcher", "Switch conversations and files")}>
      <WorkbenchLeftViewTab compact={compact} selected={activeView === "chat"} split={split} itemId="rail-view-chat" label={t("workbench.topbar.viewChats", "Conversations")} onClick={function () { onSelectView("chat"); }} onKeyDown={onKeyDown} icon={chatIcon} />
      <WorkbenchLeftViewTab compact={compact} selected={activeView === "file"} split={split} itemId="rail-view-file" label={t("workbench.topbar.viewFiles", "Files")} onClick={function () { onSelectView("file"); }} onKeyDown={onKeyDown} icon={filesIcon} />
    </div>
  );
}

function WorkbenchLeftProjectSizer({ sizerRef, label }) {
  return (
    <div ref={sizerRef} className="workbench-island-sat-sizer workbench-left-project-sizer" aria-hidden="true">
      <div className="workbench-left-project-sizer-pill">
        <span className="workbench-left-project-sizer-btn">
          <span className="workbench-left-project-sizer-icon" />
          <strong>{label}</strong>
          <span className="workbench-left-project-sizer-chevron" />
        </span>
      </div>
    </div>
  );
}

function WorkbenchTopbarLeftCluster({ compact, activePage, activeProject, onOpenPage, onKeyDown, t, motherRef, children }) {
  var fallbackRef = useLeftRef(null);
  var sizerRef = useLeftRef(null);
  var targetRef = motherRef || fallbackRef;
  var railState = useLeftRailViewState();
  var projectLabel = activeProject ? activeProject.name : t("workbench.selectProject", "Select project");
  var projectKey = String(activeProject && activeProject.id || "") + ":" + String(projectLabel || "");
  var motherWidth = useMeasuredMotherWidth(targetRef, sizerRef, projectKey + ":" + (railState.available ? "1" : "0"));
  var geo = computeLeftClusterGeometry(activePage, railState, motherWidth);

  function selectView(view) {
    if (!geo.isWorkPage && onOpenPage) onOpenPage("chat");
    window.dispatchEvent(new CustomEvent("workbench:rail-view-request", { detail: { view: view } }));
  }

  var views = <WorkbenchLeftViewButtons compact={compact} split={geo.split} activeView={railState.view} onSelectView={selectView} onKeyDown={onKeyDown} t={t} />;
  if (compact) return <>{children}{geo.split && views}</>;

  return (
    <div className={geo.clusterCls} style={geo.clusterStyle}>
      <WorkbenchLeftGooStage ready={geo.ready} satWidth={geo.satWidth} satGap={geo.satGap} motherWidth={motherWidth} />
      <div className={geo.satCls} style={geo.satStyle} aria-hidden={!geo.split}>
        {views}
      </div>
      {children}
      <WorkbenchLeftProjectSizer sizerRef={sizerRef} label={projectLabel} />
    </div>
  );
}

export { WorkbenchTopbarLeftCluster, computeLeftClusterGeometry };
