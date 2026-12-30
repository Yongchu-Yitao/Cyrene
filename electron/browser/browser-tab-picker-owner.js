function isUsablePickerSurface(rawSurface, anchor, winBounds) {
  if (!rawSurface || rawSurface.width < 120 || rawSurface.height < 48) return false;
  if (winBounds && winBounds.width >= 120 && winBounds.height >= 48) {
    const visibleWidth = Math.min(rawSurface.x + rawSurface.width, winBounds.width) - Math.max(rawSurface.x, 0);
    const visibleHeight = Math.min(rawSurface.y + rawSurface.height, winBounds.height) - Math.max(rawSurface.y, 0);
    if (visibleWidth < 120 || visibleHeight < 48) return false;
    if (anchor && (anchor.x + anchor.width <= rawSurface.x - 24 || anchor.x >= rawSurface.x + rawSurface.width + 24)) {
      return false;
    }
  }
  return true;
}

// Owns the picker view, parent, window subscription and hide timer.
// Browser actions and tab storage stay with BrowserTabManager.
class BrowserTabPicker {
  constructor({ sessionId, View, preloadPath, flatChromeCSS, pickerUrl, fallbackPickerUrl,
    ownerWindow, activeTabId, tabSnapshots, tabCount, surfaceBounds, hostReady }) {
    this.sessionId = sessionId;
    this.View = View;
    this.preloadPath = preloadPath;
    this.flatChromeCSS = flatChromeCSS;
    this.pickerUrl = pickerUrl;
    this.fallbackPickerUrl = fallbackPickerUrl;
    this.ownerWindow = ownerWindow;
    this.activeTabId = activeTabId;
    this.tabSnapshots = tabSnapshots;
    this.tabCount = tabCount;
    this.surfaceBounds = surfaceBounds;
    this.hostReady = hostReady;
    this.tabPickerView = null;
    this.tabPickerParent = null;
    this.tabPickerState = {
      visible: false,
      closing: false,
      variant: 'maximized',
      anchor: null,
      colors: {},
      labels: {},
    };
    this.tabPickerReady = false;
    this._tabPickerFallbackTried = false;
    this.tabPickerWindow = null;
    this._tabPickerWindowBlurHandler = null;
    this._tabPickerHideTimer = null;
  }

  hasAnchoredOpen() {
    return this.tabPickerState.visible === true
      && !!(this.tabPickerState.anchor && typeof this.tabPickerState.anchor === 'object');
  }

  tabPickerSnapshot() {
    const state = this.tabPickerState || {};
    return {
      sessionId: this.sessionId,
      visible: state.visible === true,
      closing: state.closing === true,
      variant: state.variant === 'split' ? 'split' : 'maximized',
      activeTabId: this.activeTabId(),
      tabs: this.tabSnapshots(),
      labels: state.labels && typeof state.labels === 'object' ? state.labels : {},
      colors: state.colors && typeof state.colors === 'object' ? state.colors : {},
    };
  }

  notifyTabPickerRenderer(extra = {}) {
    const win = this.ownerWindow();
    if (!win) return;
    try {
      win.webContents.send('browser:tab-picker-action', {
        sessionId: this.sessionId,
        visible: this.tabPickerState.visible === true,
        variant: this.tabPickerState.variant === 'split' ? 'split' : 'maximized',
        ...extra,
      });
    } catch (_) {}
  }

  tabPickerReadyForLoad(view) {
    if (this.tabPickerView !== view || !view || view.webContents.isDestroyed()) return false;
    const loadedUrl = typeof view.webContents.getURL === 'function' ? String(view.webContents.getURL() || '') : '';
    return !loadedUrl.startsWith('chrome-error://');
  }

  resetTabPickerView(view) {
    if (this.tabPickerView !== view) return;
    if (this.tabPickerParent) {
      try { this.tabPickerParent.removeChildView(view); } catch (_) {}
    }
    if (view && !view.webContents.isDestroyed()) {
      try { view.webContents.close(); } catch (_) {}
    }
    this.tabPickerView = null;
    this.tabPickerParent = null;
    this.tabPickerReady = false;
    this._tabPickerFallbackTried = false;
  }

  recoverTabPickerLoad(view, primaryUrl) {
    if (this.tabPickerView !== view || !view || view.webContents.isDestroyed()) return;
    // did-fail-load and loadURL rejection can report the same navigation.
    if (this._tabPickerFallbackTried) return;
    this.tabPickerReady = false;
    const fallbackUrl = typeof this.fallbackPickerUrl === 'function'
      ? this.fallbackPickerUrl()
      : '';
    if (fallbackUrl && fallbackUrl !== primaryUrl) {
      this._tabPickerFallbackTried = true;
      view.webContents.loadURL(fallbackUrl).catch((err) => {
        if (err && Number(err.errno) === -3) return;
        console.error('[electron] Failed to load fallback browser tab picker:', err);
        this.resetTabPickerView(view);
      });
      return;
    }
    this.resetTabPickerView(view);
  }

  ensureTabPickerView() {
    if (this.tabPickerView && !this.tabPickerView.webContents.isDestroyed()) return this.tabPickerView;
    if (!this.View) throw new Error('Electron WebContentsView is unavailable.');
    const view = new this.View({
      webPreferences: {
        preload: this.preloadPath,
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        backgroundThrottling: true,
      },
    });
    this.tabPickerReady = false;
    this._tabPickerFallbackTried = false;
    try { view.setVisible(false); } catch (_) {}
    try { view.setBackgroundColor('#00000000'); } catch (_) {}
    const pickerUrl = this.pickerUrl();
    view.webContents.on('did-finish-load', async () => {
      if (!this.tabPickerReadyForLoad(view)) return;
      try {
        await view.webContents.insertCSS(this.flatChromeCSS);
      } catch (_) {}
      if (!this.tabPickerReadyForLoad(view)) return;
      this.tabPickerReady = true;
      this.pushTabPickerState();
      if (this.tabPickerState.visible) {
        try { view.webContents.focus(); } catch (_) {}
      }
    });
    view.webContents.on('did-fail-load', (_event, code, description, _url, isMainFrame) => {
      if (isMainFrame === false || Number(code) === -3) return;
      console.warn(`[electron] Browser tab picker failed to load (${code}): ${description}`);
      this.recoverTabPickerLoad(view, pickerUrl);
    });
    this.tabPickerView = view;
    view.webContents.loadURL(pickerUrl).catch((err) => {
      if (err && Number(err.errno) === -3) return;
      console.error('[electron] Failed to load browser tab picker:', err);
      this.recoverTabPickerLoad(view, pickerUrl);
    });
    return view;
  }

  pushTabPickerState() {
    const view = this.tabPickerView;
    if (!view || view.webContents.isDestroyed()) return;
    try { view.webContents.send('browser-tab-picker:state', this.tabPickerSnapshot()); } catch (_) {}
  }

  resolvedSurfaceBounds(anchor) {
    const rawSurface = this.surfaceBounds();
    const winBounds = this.ownerWindow()?.getContentBounds?.();
    const hasSurface = isUsablePickerSurface(rawSurface, anchor, winBounds);
    const surface = (!hasSurface && anchor && winBounds && winBounds.width >= 120 && winBounds.height >= 48)
      ? { x: 0, y: 0, width: Math.round(winBounds.width), height: Math.round(winBounds.height) }
      : rawSurface;
    const anchorBelow = anchor && winBounds && Number.isFinite(Number(winBounds.height))
      ? Math.max(0, Math.round(winBounds.height) - Math.round(anchor.y + anchor.height) - 12)
      : Math.max(0, surface.height - 12);
    return { surface, maxHeight: Math.max(Math.max(0, surface.height - 12), anchorBelow) };
  }

  tabPickerBounds() {
    const variant = this.tabPickerState.variant === 'split' ? 'split' : 'maximized';
    const anchor = this.tabPickerState.anchor && typeof this.tabPickerState.anchor === 'object'
      ? this.tabPickerState.anchor : null;
    const { surface, maxHeight } = this.resolvedSurfaceBounds(anchor);
    const horizontalInset = variant === 'maximized' ? 116 : 12;
    const verticalLift = 60;
    const availableWidth = Math.max(0, surface.width - (anchor ? 12 : horizontalInset));
    const maxWidth = 340;
    const width = Math.min(maxWidth, availableWidth);
    const rows = Math.max(1, this.tabCount());
    const desiredHeight = 66 + (rows * 50);
    const height = Math.min(360, desiredHeight, maxHeight);
    const minX = surface.x;
    const maxX = Math.max(minX, surface.x + surface.width - width);
    const preferredX = anchor
      ? Math.round(anchor.x - 6)
      : (surface.x + (variant === 'maximized' ? 12 : Math.max(0, Math.round((surface.width - width) / 2))));
    const preferredY = anchor
      ? Math.round(anchor.y + anchor.height)
      : Math.max(0, surface.y - verticalLift);
    return {
      x: Math.max(minX, Math.min(maxX, preferredX)),
      y: Math.max(0, preferredY),
      width: Math.max(0, Math.round(width)),
      height: Math.max(0, Math.round(height)),
    };
  }

  trackTabPickerWindow(win) {
    if (this.tabPickerWindow === win) return;
    if (this.tabPickerWindow && this._tabPickerWindowBlurHandler) {
      try { this.tabPickerWindow.removeListener('blur', this._tabPickerWindowBlurHandler); } catch (_) {}
    }
    this.tabPickerWindow = win || null;
    this._tabPickerWindowBlurHandler = null;
    if (!win || win.isDestroyed()) return;
    this._tabPickerWindowBlurHandler = () => {
      if (this.tabPickerState.visible) this.dismissTabPicker(true);
    };
    win.on('blur', this._tabPickerWindowBlurHandler);
  }

  finishTabPickerHide() {
    if (this.tabPickerState.visible) return;
    if (this._tabPickerHideTimer) clearTimeout(this._tabPickerHideTimer);
    this._tabPickerHideTimer = null;
    this.tabPickerState = { ...this.tabPickerState, closing: false };
    const view = this.tabPickerView;
    const win = this.ownerWindow();
    let restoreRendererFocus = false;
    if (view && !view.webContents.isDestroyed()) {
      try {
        restoreRendererFocus = !!(win && win.isFocused() && view.webContents.isFocused());
      } catch (_) {}
      try { view.setVisible(false); } catch (_) {}
    }
    if (restoreRendererFocus && win) {
      try { win.webContents.focus(); } catch (_) {}
    }
  }

  dismissTabPicker(animate = true) {
    const wasVisible = this.tabPickerState.visible === true;
    const wasClosing = this.tabPickerState.closing === true;
    if (!wasVisible && !wasClosing) return { ok: true, visible: false };
    if (this._tabPickerHideTimer) clearTimeout(this._tabPickerHideTimer);
    this._tabPickerHideTimer = null;
    const shouldAnimate = animate === true && wasVisible && this.tabPickerReady
      && !!this.tabPickerView && !this.tabPickerView.webContents.isDestroyed();
    this.tabPickerState = {
      ...this.tabPickerState,
      visible: false,
      closing: shouldAnimate,
    };
    this.pushTabPickerState();
    this.notifyTabPickerRenderer({ type: 'visibility' });
    if (!shouldAnimate) {
      this.finishTabPickerHide();
    } else {
      this._tabPickerHideTimer = setTimeout(() => this.finishTabPickerHide(), 220);
    }
    return { ok: true, visible: false };
  }

  warmTabPicker(container) {
    if (this.tabPickerView && !this.tabPickerView.webContents.isDestroyed()) return;
    const parent = container && container.contentView ? container.contentView : container;
    if (!parent || !this.hostReady() || !this.activeTabId()) return;
    const view = this.ensureTabPickerView();
    try { view.setVisible(false); } catch (_) {}
    try { view.setBounds({ x: 0, y: 0, width: 340, height: 120 }); } catch (_) {}
    if (this.tabPickerParent !== parent) {
      try {
        parent.addChildView(view);
        this.tabPickerParent = parent;
        view.setVisible(false);
      } catch (_) {}
    }
  }

  syncForHiddenSurface(container, ownsVisibleSurface, fullscreenActive) {
    if (!ownsVisibleSurface || fullscreenActive || !this.hasAnchoredOpen()) {
      this.dismissTabPicker(false);
      return;
    }
    this.syncTabPicker(container, true);
  }

  syncTabPicker(container, raise = false) {
    const parent = container && container.contentView ? container.contentView : container;
    const hostReady = !!(this.hostReady() && parent && this.activeTabId());
    if (!hostReady) {
      this.hideForUnavailableHost();
      return;
    }
    if (!this.tabPickerState.visible && !this.tabPickerState.closing) {
      this.finishTabPickerHide();
      return;
    }
    const bounds = this.tabPickerBounds();
    if (bounds.width < 120 || bounds.height < 48) {
      this.dismissTabPicker(false);
      return;
    }
    const view = this.ensureTabPickerView();
    if (!this.attachTabPickerView(view, parent, bounds, raise)) return;
    this.trackTabPickerWindow(this.ownerWindow());
    try { view.setVisible(true); } catch (_) {}
    if (this.tabPickerState.visible) this.pushTabPickerState();
  }

  hideForUnavailableHost() {
    if (this.tabPickerState.visible || this.tabPickerState.closing) this.dismissTabPicker(false);
    else this.finishTabPickerHide();
  }

  attachTabPickerView(view, parent, bounds, raise) {
    if (this.tabPickerParent && this.tabPickerParent !== parent) {
      try { this.tabPickerParent.removeChildView(view); } catch (_) {}
      this.tabPickerParent = null;
    }
    const alreadyTop = this.tabPickerParent === parent
      && Array.isArray(parent.children)
      && parent.children[parent.children.length - 1] === view;
    if (raise && this.tabPickerParent === parent && !alreadyTop) {
      try { parent.removeChildView(view); } catch (_) {}
      this.tabPickerParent = null;
    }
    if (this.tabPickerParent !== parent) {
      try {
        parent.addChildView(view);
        this.tabPickerParent = parent;
      } catch (err) {
        console.error('[electron] Failed to attach browser tab picker:', err);
        this.dismissTabPicker(false);
        return false;
      }
    }
    try { view.setBounds(bounds); } catch (_) {}
    return true;
  }

  setTabPicker(info = {}) {
    const requestedVariant = info.variant === 'split' ? 'split' : 'maximized';
    if (info.visible !== true || !this.tabCount()) {
      if ((this.tabPickerState.visible || this.tabPickerState.closing)
        && this.tabPickerState.variant !== requestedVariant) {
        return { ok: true, visible: this.tabPickerState.visible === true };
      }
      return this.dismissTabPicker(true);
    }
    if (this._tabPickerHideTimer) clearTimeout(this._tabPickerHideTimer);
    this._tabPickerHideTimer = null;
    const labels = info.labels && typeof info.labels === 'object' ? info.labels : {};
    const colors = info.colors && typeof info.colors === 'object' ? info.colors : {};
    const rawAnchor = info.anchor && typeof info.anchor === 'object' ? info.anchor : null;
    const anchor = rawAnchor && Number.isFinite(Number(rawAnchor.x)) && Number.isFinite(Number(rawAnchor.y))
      ? {
          x: Number(rawAnchor.x),
          y: Number(rawAnchor.y),
          width: Math.max(0, Number(rawAnchor.width) || 0),
          height: Math.max(0, Number(rawAnchor.height) || 0),
        }
      : null;
    this.tabPickerState = {
      visible: true,
      closing: false,
      variant: requestedVariant,
      anchor,
      labels: Object.fromEntries(Object.entries(labels).map(([key, value]) => [String(key), String(value || '').slice(0, 120)])),
      colors: Object.fromEntries(Object.entries(colors).map(([key, value]) => [String(key), String(value || '').slice(0, 120)])),
    };
    this.syncTabPicker(this.ownerWindow()?.contentView || null, true);
    this.notifyTabPickerRenderer({ type: 'visibility' });
    this.focusTabPickerSoon();
    return { ok: true, visible: this.tabPickerState.visible };
  }

  focusTabPickerSoon() {
    const view = this.tabPickerView;
    if (view && !view.webContents.isDestroyed()) {
      setTimeout(() => {
        if (!this.tabPickerState.visible || this.tabPickerView !== view) return;
        try { view.webContents.focus(); } catch (_) {}
      }, 0);
    }
  }

  dispose() {
    if (this._tabPickerHideTimer) clearTimeout(this._tabPickerHideTimer);
    this._tabPickerHideTimer = null;
    if (this.tabPickerWindow && this._tabPickerWindowBlurHandler) {
      try { this.tabPickerWindow.removeListener('blur', this._tabPickerWindowBlurHandler); } catch (_) {}
    }
    this.tabPickerWindow = null;
    this._tabPickerWindowBlurHandler = null;
    if (this.tabPickerView && this.tabPickerParent) {
      try { this.tabPickerParent.removeChildView(this.tabPickerView); } catch (_) {}
    }
    if (this.tabPickerView && !this.tabPickerView.webContents.isDestroyed()) {
      try { this.tabPickerView.webContents.close(); } catch (_) {}
    }
    this.tabPickerView = null;
    this.tabPickerParent = null;
    this.tabPickerReady = false;
    this._tabPickerFallbackTried = false;
    this.tabPickerState = {
      visible: false,
      closing: false,
      variant: 'maximized',
      anchor: null,
      colors: {},
      labels: {},
    };
  }
}

function findTabPickerManager(managers, sender, rawSessionId, normalize) {
  const sessionId = typeof normalize === 'function' ? normalize(rawSessionId) : String(rawSessionId || '').trim();
  const direct = sessionId ? managers.get(sessionId) : null;
  if (direct && direct.tabPicker && direct.tabPicker.tabPickerView && direct.tabPicker.tabPickerView.webContents === sender) {
    return direct;
  }
  for (const candidate of managers.values()) {
    if (candidate && candidate.tabPicker && candidate.tabPicker.tabPickerView && candidate.tabPicker.tabPickerView.webContents === sender) {
      return candidate;
    }
  }
  return null;
}

module.exports = { BrowserTabPicker, findTabPickerManager };
