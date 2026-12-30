import { wbcT } from "../../workbench-chat.jsx"

function WbcPermissionPathList({ paths }) {
  return (
    <span className="wbc-permission-paths">
      {paths.map(function (item, index) {
        return <code key={index} className="wbc-permission-path">{item}</code>;
      })}
    </span>
  );
}

function WbcPermissionMetaList({ targetPaths, reason, fileChecks }) {
  if (!targetPaths.length && !reason && !fileChecks.length) return null;
  return (
    <dl className="wbc-permission-meta">
      {targetPaths.length > 0 ? (
        <div className="wbc-permission-row">
          <dt>{wbcT("workbenchChat.permissionTargetLabel", "Target")}</dt>
          <dd><WbcPermissionPathList paths={targetPaths} /></dd>
        </div>
      ) : null}
      {reason ? (
        <div className="wbc-permission-row">
          <dt>{wbcT("workbenchChat.permissionReasonLabel", "Reason")}</dt>
          <dd className="wbc-permission-reason">{reason}</dd>
        </div>
      ) : null}
      {fileChecks.length > 0 ? (
        <div className="wbc-permission-row">
          <dt>{wbcT("workbenchChat.permissionChecksLabel", "File checks")}</dt>
          <dd><WbcPermissionPathList paths={fileChecks} /></dd>
        </div>
      ) : null}
    </dl>
  );
}

function WbcPermissionCodeBlock({ command }) {
  if (!command) return null;
  return <div className="wbc-permission-code">{command}</div>;
}

function WbcPermissionFootnote({ note, sessionHint }) {
  if (!note && !sessionHint) return null;
  return (
    <div className="wbc-permission-footnote">
      {note ? <p className="wbc-permission-note">{note}</p> : null}
      {sessionHint ? <p className="wbc-permission-hint">{sessionHint}</p> : null}
    </div>
  );
}

function WbcQuestionHead({ headerMeta, permissionModel }) {
  var toolLabel = permissionModel ? permissionModel.toolLabel : "";
  return (
    <div className="wbc-question-head">
      <span className="wbc-question-ico" aria-hidden="true">{headerMeta.icon}</span>
      <b>{headerMeta.title}</b>
      {toolLabel ? <span className="wbc-permission-tool-badge">{toolLabel}</span> : null}
    </div>
  );
}

function WbcPermissionPromptBody({ model }) {
  if (!model || !model.structured) {
    return (
      <p className="wbc-question-text">
        {(model && model.fallbackText) || wbcT("workbenchChat.questionFallback", "Agent needs your confirmation to continue.")}
      </p>
    );
  }
  return (
    <div className="wbc-permission-body">
      {model.summary ? <p className="wbc-permission-summary">{model.summary}</p> : null}
      <WbcPermissionMetaList targetPaths={model.targetPaths} reason={model.reason} fileChecks={model.fileChecks} />
      <WbcPermissionCodeBlock command={model.command} />
      <WbcPermissionFootnote note={model.note} sessionHint={model.sessionHint} />
    </div>
  );
}

export { WbcPermissionPromptBody, WbcQuestionHead }
