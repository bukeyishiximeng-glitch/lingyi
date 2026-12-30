(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  let api = null;
  let httpBase = "";
  let state = null;
  let pollBusy = false;
  let dragging = false;
  let resizing = null;
  let lastSettingsKey = null;
  let lastOpponentKey = null;
  let lastSelfKey = null;
  let fitRafId = 0;
  let hitRegionsRafId = 0;
  let lastHitRegionsKey = null;
  let hitRegionsDirty = false;

  async function waitForApi() {
    const parameters = new URLSearchParams(location.hash.replace(/^#/, ""));
    if (parameters.get("api")) {
      httpBase = parameters.get("api").replace(/\/$/, "");
      return;
    }
    if (window.pywebview?.api) {
      api = window.pywebview.api;
      return;
    }
    await new Promise((resolve) => {
      const timer = window.setInterval(() => {
        if (!window.pywebview?.api) return;
        window.clearInterval(timer);
        api = window.pywebview.api;
        resolve();
      }, 80);
    });
  }

  async function command(action, payload = null, wait = true) {
    if (!api && !httpBase) return { ok: false };
    try {
      const result = httpBase
        ? await fetch(`${httpBase}/overlay/command`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, payload }),
          }).then((response) => response.json())
        : await api.command(action, payload, wait);
      if (wait) await refresh(true);
      return result || { ok: true };
    } catch (_) {
      return { ok: false };
    }
  }

  function hexToRgb(value) {
    const match = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(String(value || ""));
    if (!match) return [255, 255, 255];
    return [parseInt(match[1], 16), parseInt(match[2], 16), parseInt(match[3], 16)];
  }

  function normalizeHex(value, fallback) {
    const clean = String(value || "").trim();
    if (/^#[0-9a-f]{6}$/i.test(clean)) return clean.toLowerCase();
    if (/^#[0-9a-f]{3}$/i.test(clean)) {
      return `#${clean[1]}${clean[1]}${clean[2]}${clean[2]}${clean[3]}${clean[3]}`.toLowerCase();
    }
    return fallback;
  }

  function fitCaptionText() {
    if (fitRafId) {
      window.cancelAnimationFrame(fitRafId);
    }
    fitRafId = window.requestAnimationFrame(() => {
      fitRafId = 0;
      const base = Math.max(10, Math.min(32, Number(state?.settings?.font_size || 15)));
      const root = document.documentElement;
      const surfaces = $$(".caption-body:not(.will-hide)").filter(
        (element) => !element.closest(".will-hide")
      );
      root.style.setProperty("--caption-size", `${base}px`);
      if (!surfaces.length) return;
      const fits = () =>
        surfaces.every((element) => element.scrollHeight <= element.clientHeight + 1);
      if (fits()) return;

      let lo = 10;
      let hi = base - 1;
      let best = 10;
      let applied = base;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        root.style.setProperty("--caption-size", `${mid}px`);
        applied = mid;
        if (fits()) {
          best = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      if (applied !== best) {
        root.style.setProperty("--caption-size", `${best}px`);
      }
    });
  }

  function captionContent(original, translated) {
    const holder = document.createElement("span");
    const originalText = String(original || "").trim();
    const translatedText = String(translated || "").trim();
    if (originalText) {
      const original = document.createElement("span");
      original.className = "original";
      original.textContent = originalText;
      holder.append(original);
    }
    if (translatedText) {
      const translated = document.createElement("span");
      translated.className = "translation";
      translated.textContent = translatedText;
      holder.append(translated);
    }
    if (!originalText && !translatedText) {
      const empty = document.createElement("span");
      empty.className = "translation";
      empty.textContent = "等待语音…";
      holder.append(empty);
    }
    return holder;
  }

  function renderOverlay(data) {
    if (!data) return;
    state = data;
    const settings = data.settings || {};
    const background = settings.background || "#141518";
    const fontColor = settings.font_color || "#ffffff";
    const opacity = settings.opacity ?? 0.92;
    const fontOpacity = settings.font_opacity ?? 1;
    const fontFamily = settings.font_family || "Microsoft YaHei UI";
    const fontWeight = settings.font_weight === "bold" ? "700" : "400";
    const fontSize = Number(settings.font_size || 15);
    const mode = settings.display_mode || "both";
    const translationOnly = Boolean(settings.opponent_translation_only);

    const settingsKey = JSON.stringify([
      background,
      fontColor,
      opacity,
      fontOpacity,
      fontFamily,
      fontWeight,
      fontSize,
      mode,
      translationOnly,
      settings.width || 0,
      settings.height || 0,
    ]);

    let changed = false;
    if (settingsKey !== lastSettingsKey) {
      lastSettingsKey = settingsKey;
      changed = true;
      const root = document.documentElement;
      const bg = hexToRgb(background);
      const fg = hexToRgb(fontColor);
      root.style.setProperty("--bg-opacity", String(opacity));
      root.style.setProperty("--font-rgb", fg.join(", "));
      root.style.setProperty("--font-opacity", String(fontOpacity));
      root.style.setProperty("--caption-font", fontFamily);
      root.style.setProperty("--caption-weight", fontWeight);
      root.style.setProperty("--caption-size", `${fontSize}px`);
      const surface = $("#overlaySurface");
      if (surface) {
        surface.style.backgroundColor = `rgba(${bg.join(", ")}, ${opacity})`;
      }
      document.body.dataset.mode = mode;
      document.body.classList.toggle("translation-only", translationOnly);
      $("#opponentCaption")?.classList.toggle("will-hide", mode === "self");
      $("#selfCaption")?.classList.toggle("will-hide", mode === "opponent");
    }

    const opponentOriginal = String(data.opponentOriginal || "").trim();
    const opponentTranslated = String(
      data.opponentTranslated || data.opponentText || ""
    ).trim();
    const opponentKey = `${opponentOriginal}\u0000${opponentTranslated}`;
    if (opponentKey !== lastOpponentKey) {
      lastOpponentKey = opponentKey;
      changed = true;
      $("#opponentBody")?.replaceChildren(
        captionContent(opponentOriginal, opponentTranslated)
      );
    }

    const selfOriginal = String(data.selfOriginal || "").trim();
    const selfTranslated = String(
      data.selfTranslated || data.selfText || ""
    ).trim();
    const selfKey = `${selfOriginal}\u0000${selfTranslated}`;
    if (selfKey !== lastSelfKey) {
      lastSelfKey = selfKey;
      changed = true;
      $("#selfBody")?.replaceChildren(
        captionContent(selfOriginal, selfTranslated)
      );
    }

    if (changed) {
      fitCaptionText();
      reportHitRegions();
    }
  }

  function reportHitRegions() {
    if ((!api && !httpBase) || !$("#overlaySurface")) return;
    if (hitRegionsRafId) {
      window.cancelAnimationFrame(hitRegionsRafId);
    }
    hitRegionsRafId = window.requestAnimationFrame(() => {
      hitRegionsRafId = 0;
      if ((!api && !httpBase) || !$("#overlaySurface")) return;
      if (window.innerWidth <= 0 || window.innerHeight <= 0) return;
      const regions = [
        $("#dragHandle"),
        $("#overlaySettingsButton"),
        ...$$(".resize-handle"),
      ]
        .filter(Boolean)
        .map((element) => {
          const rect = element.getBoundingClientRect();
          return {
            x: Math.round(rect.x * 100) / 100,
            y: Math.round(rect.y * 100) / 100,
            width: Math.round(rect.width * 100) / 100,
            height: Math.round(rect.height * 100) / 100,
          };
        });
      const payload = {
        regions,
        width: window.innerWidth,
        height: window.innerHeight,
      };
      const key = JSON.stringify(payload);
      if (key === lastHitRegionsKey && !hitRegionsDirty) return;
      lastHitRegionsKey = key;
      command("set_hit_regions", payload, false).then((result) => {
        if (result?.ok === false) {
          if (lastHitRegionsKey === key) {
            lastHitRegionsKey = null;
            hitRegionsDirty = true;
          }
        } else if (lastHitRegionsKey === key) {
          hitRegionsDirty = false;
        }
      });
    });
  }

  function bindOverlay() {
    const handle = $("#dragHandle");
    handle.addEventListener("pointerdown", async (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      handle.setPointerCapture(event.pointerId);
      dragging = true;
      await command("drag_start", { screenX: event.screenX, screenY: event.screenY });
    });
    handle.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      command("drag_move", { screenX: event.screenX, screenY: event.screenY }, false);
    });
    const finishDrag = (event) => {
      if (!dragging) return;
      dragging = false;
      try { handle.releasePointerCapture(event.pointerId); } catch (_) {}
      command("drag_end", null, false);
    };
    handle.addEventListener("pointerup", finishDrag);
    handle.addEventListener("pointercancel", finishDrag);

    $$(".resize-handle").forEach((handleCorner) => {
      handleCorner.addEventListener("pointerdown", async (event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        handleCorner.setPointerCapture(event.pointerId);
        resizing = { corner: handleCorner.dataset.corner, pointerId: event.pointerId };
        await command("resize_start", {
          corner: resizing.corner,
          screenX: event.screenX,
          screenY: event.screenY,
        });
      });
      handleCorner.addEventListener("pointermove", (event) => {
        if (!resizing) return;
        command("resize_move", {
          corner: resizing.corner,
          screenX: event.screenX,
          screenY: event.screenY,
        }, false);
      });
      const finishResize = (event) => {
        if (!resizing) return;
        const pointerId = resizing.pointerId;
        resizing = null;
        try { handleCorner.releasePointerCapture(pointerId); } catch (_) {}
        command("resize_end", null, false);
      };
      handleCorner.addEventListener("pointerup", finishResize);
      handleCorner.addEventListener("pointercancel", finishResize);
    });

    $("#overlaySettingsButton").addEventListener("click", () =>
      command("open_settings")
    );
    window.addEventListener("resize", () => {
      fitCaptionText();
      reportHitRegions();
    });
  }

  let settingTimers = new Map();
  async function setSetting(key, value, immediate = true) {
    const apply = async () => {
      const result = await command("set_setting", { key, value }, true);
      if ($("#saveState")) {
        $("#saveState").textContent = result?.ok === false
          ? "修改未保存"
          : "已保存到本机";
      }
    };
    const existing = settingTimers.get(key);
    if (existing) window.clearTimeout(existing);
    if (immediate) {
      settingTimers.delete(key);
      await apply();
      return;
    }
    const timer = window.setTimeout(() => {
      settingTimers.delete(key);
      apply();
    }, 70);
    settingTimers.set(key, timer);
  }

  function updateControl(control, value, onlyWhenIdle = true) {
    if (!control) return;
    if (onlyWhenIdle && document.activeElement === control) return;
    if (control.type === "checkbox") {
      control.checked = Boolean(value);
    } else {
      control.value = value ?? "";
    }
  }

  function syncSettings(settings) {
    const background = settings.background || "#141518";
    const fontColor = settings.font_color || "#ffffff";
    const opacity = Math.round(Number(settings.opacity ?? 0.92) * 100);
    const fontOpacity = Math.round(Number(settings.font_opacity ?? 1) * 100);
    updateControl($("#backgroundPicker"), background);
    updateControl($("#backgroundText"), background);
    updateControl($("#fontPicker"), fontColor);
    updateControl($("#fontText"), fontColor);
    updateControl($("#opacityRange"), opacity);
    updateControl($("#fontOpacityRange"), fontOpacity);
    $("#opacityOutput").textContent = `${opacity}%`;
    $("#fontOpacityOutput").textContent = `${fontOpacity}%`;
    updateControl($("#fontFamilyInput"), settings.font_family || "Microsoft YaHei UI");
    updateControl($("#fontSizeRange"), settings.font_size || 15);
    $("#fontSizeOutput").textContent = String(settings.font_size || 15);
    updateControl($("#fontWeightSelect"), settings.font_weight || "normal");
    updateControl($("#positionSelect"), settings.position || "bottom-center");
    updateControl($("#widthInput"), settings.width || 960);
    updateControl($("#heightInput"), settings.height || 108);
    updateControl($("#bottomMarginInput"), settings.bottom_margin ?? 80);
    updateControl($("#translationOnly"), settings.opponent_translation_only);
    updateControl($("#liveOutput"), settings.live_output);
    $$("#displayMode button").forEach((button) =>
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.mode === (settings.display_mode || "both"))
      )
    );
  }

  function bindSettings() {
    $$(".tabs button").forEach((button) => {
      button.addEventListener("click", () => {
        $$(".tabs button").forEach((item) =>
          item.setAttribute("aria-selected", String(item === button))
        );
        $$(".panel").forEach((panel) => {
          panel.hidden = panel.dataset.panel !== button.dataset.tab;
        });
      });
    });

    const bindColor = (pickerId, textId, key, fallback) => {
      const picker = $(pickerId);
      const text = $(textId);
      picker.addEventListener("input", () => {
        text.value = picker.value;
        setSetting(key, picker.value, true);
      });
      text.addEventListener("change", () => {
        const value = normalizeHex(text.value, fallback);
        text.value = value;
        picker.value = value;
        setSetting(key, value, true);
      });
    };
    bindColor("#backgroundPicker", "#backgroundText", "background", "#141518");
    bindColor("#fontPicker", "#fontText", "font_color", "#ffffff");

    $("#opacityRange").addEventListener("input", (event) => {
      $("#opacityOutput").textContent = `${event.target.value}%`;
      setSetting("opacity", Number(event.target.value) / 100, false);
    });
    $("#fontOpacityRange").addEventListener("input", (event) => {
      $("#fontOpacityOutput").textContent = `${event.target.value}%`;
      setSetting("font_opacity", Number(event.target.value) / 100, false);
    });
    $("#fontSizeRange").addEventListener("input", (event) => {
      $("#fontSizeOutput").textContent = event.target.value;
      setSetting("font_size", Number(event.target.value), false);
    });
    $("#fontFamilyInput").addEventListener("change", (event) =>
      setSetting("font_family", event.target.value.trim() || "Microsoft YaHei UI")
    );
    $("#fontWeightSelect").addEventListener("change", (event) =>
      setSetting("font_weight", event.target.value)
    );
    $("#positionSelect").addEventListener("change", (event) =>
      setSetting("position", event.target.value)
    );
    for (const [selector, key] of [
      ["#widthInput", "width"],
      ["#heightInput", "height"],
      ["#bottomMarginInput", "bottom_margin"],
    ]) {
      $(selector).addEventListener("change", (event) =>
        setSetting(key, Number(event.target.value))
      );
    }
    $$("#displayMode button").forEach((button) => {
      button.addEventListener("click", () =>
        setSetting("display_mode", button.dataset.mode)
      );
    });
    $("#translationOnly").addEventListener("change", (event) =>
      setSetting("opponent_translation_only", event.target.checked)
    );
    $("#liveOutput").addEventListener("change", (event) =>
      setSetting("live_output", event.target.checked)
    );
    for (const selector of ["#settingsClose", "#settingsDone"]) {
      $(selector).addEventListener("click", () => command("close_settings"));
    }
  }

  async function refresh(force = false) {
    if ((!api && !httpBase) || (pollBusy && !force)) return;
    pollBusy = true;
    try {
      const data = httpBase
        ? await fetch(`${httpBase}/overlay/state`).then((response) => response.json())
        : await api.get_overlay_state();
      if (!data) return;
      state = data;
      if ($("#overlaySurface")) {
        renderOverlay(data);
        if (hitRegionsDirty) reportHitRegions();
      }
      if ($("#displayMode")) syncSettings(data.settings || {});
    } catch (_) {
      // The bridge can be between page navigation and API injection.
    } finally {
      pollBusy = false;
    }
  }

  async function start() {
    await waitForApi();
    if ($("#overlaySurface")) bindOverlay();
    if ($("#displayMode")) bindSettings();
    await refresh(true);
    window.setInterval(() => refresh(false), 120);
  }

  start();
})();
