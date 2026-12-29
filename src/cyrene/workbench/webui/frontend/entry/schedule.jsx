import { workbenchServices } from "../shared/runtime/services.jsx"

const SchedulePage = React.lazy(() => import("../workbench-schedule.jsx"));

function LazyScheduleSurface(props) {
  const { t } = workbenchServices.i18n().use();
  return <React.Suspense fallback={<div className="workbench-empty" role="status">{t("workbench.scheduleLoading")}</div>}>
    <SchedulePage {...props}/>
  </React.Suspense>;
}

window.CyreneUI.schedule = window.CyreneUI.register("schedule", { Page: LazyScheduleSurface });
