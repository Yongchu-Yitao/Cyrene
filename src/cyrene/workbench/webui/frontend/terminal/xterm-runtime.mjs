var cachedXtermModules = null;
var xtermModulesPromise = null;

export function resolveXtermExport(mod, name) {
  if (!mod) return undefined;
  if (typeof mod[name] === "function") return mod[name];
  var def = mod.default;
  if (def && typeof def[name] === "function") return def[name];
  return typeof def === "function" ? def : undefined;
}

export function loadXtermModules() {
  if (cachedXtermModules) return Promise.resolve(cachedXtermModules);
  if (!xtermModulesPromise) {
    xtermModulesPromise = Promise.all([
      import("@xterm/xterm"),
      import("@xterm/addon-fit"),
      import("@xterm/addon-search"),
      import("@xterm/addon-unicode11"),
      import("@xterm/addon-web-links"),
    ]).then(function (mods) {
      var resolved = {
        Terminal: resolveXtermExport(mods[0], "Terminal"),
        FitAddon: resolveXtermExport(mods[1], "FitAddon"),
        SearchAddon: resolveXtermExport(mods[2], "SearchAddon"),
        Unicode11Addon: resolveXtermExport(mods[3], "Unicode11Addon"),
        WebLinksAddon: resolveXtermExport(mods[4], "WebLinksAddon"),
      };
      if (!resolved.Terminal || !resolved.FitAddon || !resolved.SearchAddon || !resolved.Unicode11Addon || !resolved.WebLinksAddon) {
        xtermModulesPromise = null;
        throw new Error("Failed to resolve xterm runtime modules");
      }
      cachedXtermModules = resolved;
      return cachedXtermModules;
    }, function (err) {
      xtermModulesPromise = null;
      throw err;
    });
  }
  return xtermModulesPromise;
}

export function useXtermRuntime(enabled) {
  var [mod, setMod] = React.useState(cachedXtermModules);
  React.useEffect(function () {
    if (!enabled || mod) return undefined;
    var cancelled = false;
    loadXtermModules().then(function (loaded) {
      if (!cancelled) setMod(loaded);
    });
    return function () { cancelled = true; };
  }, [enabled, mod]);
  return mod;
}
