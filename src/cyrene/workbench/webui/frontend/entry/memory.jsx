import { workbenchServices } from "../shared/runtime/services.jsx"

const MemoryPage = React.lazy(() => import("../workbench-memory.jsx"));

function LazyMemorySurface(props) {
  const { t } = workbenchServices.i18n().use();
  return <React.Suspense fallback={<div className="workbench-empty" role="status">{t("workbench.memoryLoading")}</div>}>
    <MemoryPage {...props}/>
  </React.Suspense>;
}

window.CyreneUI.memory = window.CyreneUI.register("memory", { Page: LazyMemorySurface });
