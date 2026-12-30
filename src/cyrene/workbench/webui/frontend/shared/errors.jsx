import { workbenchServices } from "./runtime/services.jsx"

function wbErrorText(err) {
  if (!err) return "";
  if (typeof err === "string") return err;
  try {
    var api = workbenchServices.api();
    if (api && typeof api.errorText === "function") return api.errorText(err);
  } catch (e) {}
  if (err.message || err.detail || err.error) return String(err.message || err.detail || err.error);
  try { return JSON.stringify(err); } catch (e) { return String(err); }
}


export { wbErrorText }
