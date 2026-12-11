import {ChoiceCards} from "./choice-cards.jsx"
import { Disclosure } from "./disclosure.jsx"
import { useAgentProxySettings, renderAgentProxySettings } from "./agent-proxy-settings.jsx"
import {
  workbenchServices,
  useStateSt,
  useEffectSt,
  readSettingsResponse,
  settingsFetch,
  showSettingsToast,
  SectionBlock,
  FieldRow,
  Toggle,
} from "./shared.jsx"

// ── General Panel ──
var GENERAL_TIMEZONE_OPTIONS = [
  "Pacific/Honolulu", "America/Los_Angeles", "America/Denver",
  "America/Chicago", "America/New_York", "America/Sao_Paulo",
  "UTC", "Europe/London", "Europe/Paris", "Africa/Cairo",
  "Asia/Dubai", "Asia/Kolkata", "Asia/Bangkok", "Asia/Shanghai",
  "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland",
];

function OfficeIntegrationSection(p) {
  var t = p.t;
  var [status, setStatus] = useStateSt(null);
  var [busy, setBusy] = useStateSt("");

  useEffectSt(function () {
    var cancelled = false;
    settingsFetch("/api/settings/integrations/office").then(readSettingsResponse).then(function (payload) {
      if (!cancelled) setStatus(payload);
    }).catch(function () {
      if (!cancelled) setStatus({ load_error: true });
    });
    var unsubscribe = window.CyreneUI.has("events")
      ? workbenchServices.events().subscribe(function (event) {
        if (!event || event.type !== "office_session_update") return;
        var sessions = Array.isArray(event.sessions) ? event.sessions : [];
        setStatus(function (current) {
          if (!current) return current;
          return {
            ...current,
            addin_installed: current.addin_installed || sessions.length > 0,
            connected_presentations: sessions.length,
            sessions: sessions,
          };
        });
      })
      : null;
    return function () {
      cancelled = true;
      if (unsubscribe) unsubscribe();
    };
  }, []);

  function revealManifest(currentStatus) {
    if (currentStatus && currentStatus.manifest_path && window.cyrene && typeof window.cyrene.showItemInFolder === "function") {
      window.cyrene.showItemInFolder(currentStatus.manifest_path).catch(function (error) {
        showSettingsToast(t("settings.error") + ": " + (error.message || ""), "error");
      });
      return;
    }
    settingsFetch("/api/settings/integrations/office/manifest").then(function (response) {
      if (!response.ok) return readSettingsResponse(response);
      return response.blob();
    }).then(function (blob) {
      if (!blob || typeof blob.size !== "number") return;
      var url = URL.createObjectURL(blob);
      var link = document.createElement("a");
      link.href = url;
      link.download = "cyrene-powerpoint-addin.xml";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    }).catch(function (error) {
      showSettingsToast(t("settings.error") + ": " + (error.message || ""), "error");
    });
  }

  function install() {
    setBusy("install");
    settingsFetch("/api/settings/integrations/office/install", { method: "POST" }).then(readSettingsResponse).then(function (payload) {
      setStatus(payload);
      if (payload.message_code === "prepared_manual") {
        showSettingsToast(t("settings.officeWindowsPrepared"), "info");
        revealManifest(payload);
      } else {
        showSettingsToast(t("settings.officeInstalledRestart"), "success");
      }
    }).catch(function (error) {
      showSettingsToast(t("settings.officeInstallFailed") + ": " + (error.message || ""), "error");
    }).finally(function () { setBusy(""); });
  }

  return React.createElement("section", { className: "wb-section-block wb-office-integration", id: "setting-office-powerpoint" },
    React.createElement("div", { className: "wb-section-block-head wb-office-integration-head" },
      React.createElement("div", { className: "wb-office-integration-copy" },
        React.createElement("b", null, t("settings.officePowerPointIntegration")),
        React.createElement("small", null, t(status && status.addin_installed ? "settings.officeInstalledUsageHint" : "settings.officePowerPointIntegrationHint"))),
      React.createElement("button", { className: "wb-btn primary wb-office-install-button", disabled: !!busy || status === null, onClick: install },
        busy === "install" || status === null
          ? t(busy === "install" ? "settings.officeInstalling" : "settings.loading")
          : t(status && status.addin_installed ? "settings.officeReinstall" : "settings.officeInstall"))));
}

function GeneralPanel(p) {
  var { t, lang, setLang, desktopNotifications, toggleDesktopNotifications, mapProvider, setMapProvider, amapKey, setAmapKey, amapKeySaved, setAmapKeySaved } = p;
  var pluginModules = Array.isArray(p.pluginModules) ? p.pluginModules : [];
  var hasMap = pluginModules.indexOf("map") >= 0;
  var hasExtensions = pluginModules.indexOf("extensions") >= 0;
  var hasSearch = pluginModules.indexOf("search") >= 0;
  var hasBrowser = pluginModules.indexOf("browser") >= 0;
  var hasOffice = pluginModules.indexOf("office") >= 0;
  var hasKnowledge = pluginModules.indexOf("knowledge") >= 0;
  var timezoneOptions = GENERAL_TIMEZONE_OPTIONS;
  var [selectedTimezone, setSelectedTimezone] = useStateSt(function () {
    try {
      var stored = localStorage.getItem("cyrene-timezone") || "";
      return timezoneOptions.indexOf(stored) >= 0 ? stored : "Asia/Shanghai";
    } catch (e) {
      return "Asia/Shanghai";
    }
  });

  // Desktop-only (Electron) toggles. Quick chat depends on background residency,
  // so its toggle is gated on runInBackground.
  var supportsDesktop = !!(
    window.cyrene
    && typeof window.cyrene.getDesktopSettings === "function"
    && typeof window.cyrene.updateDesktopSettings === "function"
  );
  var [desktopSettings, setDesktopSettings] = useStateSt(null);
  var launchAtLogin = desktopSettings?.launchAtLogin === true;
  var runInBackground = desktopSettings?.runInBackground === true;
  var quickChatEnabled = desktopSettings?.quickChatEnabled === true;
  var [desktopBusy, setDesktopBusy] = useStateSt(false);
  var [desktopNotice, setDesktopNotice] = useStateSt("");
  var [zoteroSettings, setZoteroSettings] = useStateSt({
    base_url: "http://127.0.0.1:23119/api", auto_sync: false, copy_attachments: true,
  });
  var [zoteroStatus, setZoteroStatus] = useStateSt(null);
  var [integrationBusy, setIntegrationBusy] = useStateSt("");
  var proxySettings = useAgentProxySettings(hasKnowledge, hasExtensions, timezoneOptions, setSelectedTimezone, t);

  useEffectSt(function () {
    if (!hasKnowledge) {
      setZoteroStatus(null);
      return undefined;
    }
    var cancelled = false;
    var controller = new AbortController();
    settingsFetch("/api/settings/integrations", { signal: controller.signal }).then(readSettingsResponse).then(function (payload) {
      if (cancelled) return;
      if (payload.zotero) setZoteroSettings(payload.zotero);
    }).catch(function () {
      if (!cancelled) setZoteroStatus({ kind: "error", text: t("settings.integrationLoadFailed") });
    });
    return function () { cancelled = true; controller.abort(); };
  }, [hasKnowledge]);

  useEffectSt(function () {
    if (!supportsDesktop) return undefined;
    var cancelled = false;
    window.cyrene.getDesktopSettings().then(function (s) {
      if (cancelled || !s) return;
      setDesktopSettings(s);
    }).catch(function () {});
    return function () { cancelled = true; };
  }, []);

  function applyDesktop(updates) {
    setDesktopBusy(true);
    setDesktopNotice("");
    window.cyrene.updateDesktopSettings(updates).then(function (s) {
      if (!s) return;
      setDesktopSettings(s);
      if (s.shortcutUpdateOk === false) showSettingsToast(t("settings.quickChatShortcutConflict"), "error");
    }).catch(function (error) {
      showSettingsToast(t("settings.error") + ": " + (error.message || ""), "error");
    }).finally(function () { setDesktopBusy(false); });
  }

  function timezoneOptionLabel(timezone) {
    try {
      var part = new Intl.DateTimeFormat("en", {
        timeZone: timezone,
        timeZoneName: "longOffset",
      }).formatToParts(new Date()).find(function (item) { return item.type === "timeZoneName"; });
      var offset = part && part.value ? part.value.replace("GMT", "UTC") : "UTC";
      return "(" + offset + ") " + timezone;
    } catch (e) {
      return timezone;
    }
  }

  function changeTimezone(event) {
    var nextTimezone = event.target.value;
    if (timezoneOptions.indexOf(nextTimezone) < 0) return;
    var previousTimezone = selectedTimezone;
    setSelectedTimezone(nextTimezone);
    try { localStorage.setItem("cyrene-timezone", nextTimezone); } catch (e) {}
    try { workbenchServices.data().reload(); } catch (e) {}
    settingsFetch("/api/settings/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ timezone: nextTimezone }),
    }).catch(function () {
      setSelectedTimezone(previousTimezone);
      try { localStorage.setItem("cyrene-timezone", previousTimezone); } catch (e) {}
      try { workbenchServices.data().reload(); } catch (e) {}
    });
  }

  function saveAmapKey() {
    if (!amapKey || amapKey.startsWith("••")) { showSettingsToast(t("settings.noChanges"), "info"); return; }
    setAmapKeySaved(t("settings.saving"));
    settingsFetch("/api/settings/keys", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ AMAP_API_KEY: amapKey }) })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(); })
      .then(function () {
        settingsFetch("/api/amap/verify").then(function (r) { return r.json(); }).then(function (vd) {
          if (vd.valid) { setAmapKeySaved(""); showSettingsToast(t("settings.amapKeySaved"), "success"); localStorage.setItem("cyrene-tweak-map-provider", "amap"); }
          else { setAmapKeySaved(""); showSettingsToast(t("settings.amapKeyVerifyFail") + " " + (vd.error || ""), "error"); }
        }).catch(function () { setAmapKeySaved(""); showSettingsToast(t("settings.saved"), "success"); });
      }).catch(function (error) { setAmapKeySaved(""); showSettingsToast(t("settings.error") + ": " + (error.message || ""), "error"); });
  }

  function saveIntegration() {
    setIntegrationBusy("save-zotero");
    setZoteroStatus({ kind: "info", text: t("settings.saving") });
    settingsFetch("/api/settings/integrations", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ zotero: zoteroSettings }),
    }).then(readSettingsResponse).then(function (payload) {
      if (payload.zotero) setZoteroSettings(payload.zotero);
      setZoteroStatus(null);
      showSettingsToast(t("settings.saved"), "success");
    }).catch(function (error) {
      setZoteroStatus(null);
      showSettingsToast(t("settings.error") + ": " + (error.message || ""), "error");
    }).finally(function () { setIntegrationBusy(""); });
  }

  function testIntegration() {
    setIntegrationBusy("test-zotero");
    setZoteroStatus(null);
    settingsFetch("/api/settings/integrations/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ service: "zotero", config: zoteroSettings }),
    }).then(readSettingsResponse).then(function (payload) {
      showSettingsToast(t("settings.zoteroConnected"), "success");
    }).catch(function (error) {
      showSettingsToast(t("settings.connectionFailed") + ": " + (error.message || ""), "error");
    }).finally(function () { setIntegrationBusy(""); });
  }

  function importFromZotero() {
    if (!(p.project && p.project.id)) {
      showSettingsToast(t("settings.zoteroImportNoProject"), "error");
      return;
    }
    setIntegrationBusy("import-zotero");
    setZoteroStatus(null);
    settingsFetch("/api/settings/integrations", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ zotero: zoteroSettings }),
    }).then(readSettingsResponse).then(function (payload) {
      if (payload.zotero) setZoteroSettings(payload.zotero);
      return settingsFetch("/api/workbench/library/zotero/sync?workspace=" + encodeURIComponent(String(p.project.id)), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ library_id: "0", library_type: "user", collection_key: "" }),
      });
    }).then(readSettingsResponse).then(function (result) {
      showSettingsToast(t("settings.zoteroImportDone", {
        created: Number(result.created || result.imported || 0),
        updated: Number(result.updated || 0),
      }), "success");
    }).catch(function (error) {
      showSettingsToast(t("settings.connectionFailed") + ": " + (error.message || ""), "error");
    }).finally(function () { setIntegrationBusy(""); });
  }

  function integrationStatus(status) {
    if (!status) return null;
    return React.createElement("div", {
      className: "wb-integration-status " + status.kind,
      role: status.kind === "error" ? "alert" : "status",
      "aria-live": "polite",
    }, status.text);
  }

  return React.createElement("div", { className: "settings-panel wb-general-settings" },
    p.section==="general" && FieldRow(t("settings.language"), t("settings.languageHint"),
      <ChoiceCards compact label={t("settings.language")} value={lang} onChange={setLang} options={[
        {id:"en",title:"English"},{id:"zh",title:"中文"}
      ]}/>,
      undefined, "setting-language",
    ),
    p.section==="general" && FieldRow(t("settings.timezone"), t("settings.timezoneHint"),
      React.createElement("select", {
        className: "wb-select",
        value: selectedTimezone,
        "aria-label": t("settings.timezone"),
        onChange: changeTimezone,
      },
        timezoneOptions.map(function (timezone) {
          return React.createElement("option", { key: timezone, value: timezone }, timezoneOptionLabel(timezone));
        }),
      ),
      undefined, "setting-timezone",
    ),
    p.section==="general" && FieldRow(t("settings.desktopNotifications"), t("settings.desktopNotificationsHint"),
      Toggle(desktopNotifications, toggleDesktopNotifications),
      undefined, "setting-desktop-notifications",
    ),
    p.section==="network" && hasExtensions && renderAgentProxySettings({ ...proxySettings, t, hasSearch, hasBrowser }),
    p.section==="maps" && hasMap && <div className="map-form">
      <fieldset id="setting-map-provider">
        <legend>{t("settings.mapProvider")}</legend>
        <ChoiceCards label={t("settings.mapProvider")} value={mapProvider} onChange={value => {
          setMapProvider(value);
          if (value === "direct") localStorage.setItem("cyrene-tweak-map-provider", value);
        }} options={[
          {id:"direct",title:t("settings.mapProviderDirect"),detail:lang==="zh"?"以直线连接地点":"Connect places with straight lines"},
          {id:"amap",title:lang==="zh"?"高德地图":"AMap",detail:lang==="zh"?"沿实际道路绘制路线":"Follow roads between places"}
        ]}/>
      </fieldset>
      <Disclosure id="map-key-fields" open={mapProvider==="amap"}>
        <form id="setting-amap-key" onSubmit={e=>{e.preventDefault();if(amapKey.trim()&&!amapKey.startsWith("••"))saveAmapKey()}}>
          <label htmlFor="map-provider-key">{t("settings.amapKey")}</label>
          <div className="map-key-line">
            <input id="map-provider-key" className="wb-input" type="password" autoComplete="off" aria-describedby="map-key-hint" value={amapKey} placeholder={t("settings.amapKeyPlaceholder")} onChange={e=>{setAmapKey(e.target.value);setAmapKeySaved("")}}/>
            <button className="wb-btn primary map-save" type="submit" disabled={!amapKey.trim()||amapKey.startsWith("••")}>{t("settings.save")}</button>
          </div>
          <small id="map-key-hint">{t("settings.amapKeyHint")}</small>
          <span role="status">{amapKeySaved}</span>
        </form>
      </Disclosure>
    </div>,
    p.section==="general" && supportsDesktop && FieldRow(t("settings.launchAtLogin"),
      t(desktopSettings?.supportsLaunchAtLogin === false ? "settings.launchAtLoginUnsupported" : "settings.launchAtLoginHint"),
      Toggle(launchAtLogin, function () { applyDesktop({ launchAtLogin: !launchAtLogin }); },
        desktopBusy || desktopSettings?.supportsLaunchAtLogin !== true, t("settings.launchAtLogin")),
      undefined, "setting-launch-at-login",
    ),
    p.section==="general" && supportsDesktop && FieldRow(t("settings.runInBackground"), t("settings.runInBackgroundHint"),
      Toggle(runInBackground, function () { applyDesktop({ runInBackground: !runInBackground }); }, desktopBusy),
      undefined, "setting-run-in-background",
    ),
    p.section==="general" && supportsDesktop && FieldRow(t("settings.quickChatAssistant"),
      runInBackground ? t("settings.quickChatAssistantHint") : t("settings.quickChatAssistantNeedsResident"),
      Toggle(quickChatEnabled, function () { applyDesktop({ quickChatEnabled: !quickChatEnabled }); }, desktopBusy || !runInBackground),
      undefined, "setting-quick-chat",
    ),
    p.section==="general" && supportsDesktop && desktopNotice
      && React.createElement("div", { className: "wb-hint", style: { color: "var(--wb-error-text)" } }, desktopNotice),
    p.integrationsOnly && hasOffice && React.createElement(OfficeIntegrationSection, { t: t }),
    p.integrationsOnly && hasKnowledge && React.cloneElement(SectionBlock(t("settings.zoteroIntegration"), t("settings.zoteroIntegrationHint"),
      FieldRow(t("settings.zoteroLocalApiUrl"), t("settings.zoteroLocalApiUrlHint"),
        React.createElement("div", { className: "wb-integration-control" },
          React.createElement("input", {
            className: "wb-input mono", type: "url", value: zoteroSettings.base_url,
            "aria-label": t("settings.zoteroLocalApiUrl"),
            onChange: function (e) { setZoteroSettings({ ...zoteroSettings, base_url: e.target.value }); },
          }),
        ),
      ),
      FieldRow(t("settings.zoteroAutoSync"), t("settings.zoteroAutoSyncHint"),
        Toggle(zoteroSettings.auto_sync, function () { setZoteroSettings({ ...zoteroSettings, auto_sync: !zoteroSettings.auto_sync }); }, false, t("settings.zoteroAutoSync")),
      ),
      FieldRow(t("settings.zoteroCopyAttachments"), t("settings.zoteroCopyAttachmentsHint"),
        Toggle(zoteroSettings.copy_attachments, function () { setZoteroSettings({ ...zoteroSettings, copy_attachments: !zoteroSettings.copy_attachments }); }, false, t("settings.zoteroCopyAttachments")),
      ),
      FieldRow(
        t("settings.zoteroImport"),
        t("settings.zoteroImportHint", { project: (p.project && p.project.name) || t("settings.zoteroImportNoProjectLabel") }),
        React.createElement("button", {
          className: "wb-btn primary",
          disabled: !!integrationBusy || !(p.project && p.project.id),
          onClick: importFromZotero,
        }, integrationBusy === "import-zotero" ? t("settings.zoteroImporting") : t("settings.zoteroImportAction")),
      ),
      React.createElement("div", { className: "wb-integration-footer" },
        integrationStatus(zoteroStatus),
        React.createElement("div", { className: "wb-integration-actions" },
          React.createElement("button", {
            className: "wb-btn", disabled: !!integrationBusy,
            onClick: testIntegration,
          }, integrationBusy === "test-zotero" ? t("settings.testingConnection") : t("settings.testConnection")),
          React.createElement("button", {
            className: "wb-btn", disabled: !!integrationBusy,
            onClick: saveIntegration,
          }, integrationBusy === "save-zotero" ? t("settings.saving") : t("settings.save")),
        ),
      ),
    ), { id: "setting-zotero" }),
  );
}

export { GeneralPanel, GENERAL_TIMEZONE_OPTIONS };
