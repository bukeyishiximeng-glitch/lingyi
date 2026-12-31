(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  let api = null;
  let state = null;
  let lastMessageKey = "";
  let lastStatusSerial = -1;
  let lastHistoryKey = "";
  let currentVoiceFilter = "zh";
  const VOICE_LANG_NAMES = {
    zh: "中文",
    en: "英语",
    multi: "日/韩/俄",
  };
  let selectedHistoryId = null;
  let deviceCandidate = "";
  let capturingKey = false;
  let pollBusy = false;
  let vbCableInstalling = false;
  // 术语库状态（明细按需拉取，避免随 180ms 轮询重复传输）
  const GLOSSARY_CAT_LABELS = { general: "通用", fps: "FPS", moba: "MOBA" };
  let glossarySnapshot = null;
  let glossarySnapshotKey = "";
  let glossaryEntries = [];
  let glossaryFilter = {
    category: "",
    from_code: "",
    to_code: "",
    query: "",
    include_builtin: true,
  };
  let glossaryEditingOrigin = null;
  let glossarySaving = false;
  let glossaryEditToken = 0;
  let glossarySearchTimer = null;
  let glossaryListRequestId = 0;

  function showToast(message) {
    if (!message) return;
    const region = $("#toastRegion");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = "toast";
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("class", "icon");
    icon.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-check");
    icon.append(use);
    const text = document.createElement("span");
    text.textContent = message;
    toast.append(icon, text);
    region.append(toast);
    window.setTimeout(() => toast.remove(), 2800);
  }

  async function command(action, payload = null, wait = true) {
    try {
      const result = await api.command(action, payload, wait);
      if (result && result.ok === false) {
        showToast(result.error || "操作未完成");
      } else if (result && result.message) {
        showToast(result.message);
      }
      await refresh(true);
      return result || { ok: true };
    } catch (error) {
      showToast("本地服务暂时无法响应");
      return { ok: false, error: String(error) };
    }
  }

  function makeSwitch(id, checked, onChange) {
    const label = document.createElement("label");
    label.className = "switch";
    label.setAttribute("aria-label", id);
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = id;
    input.checked = Boolean(checked);
    input.addEventListener("change", () => onChange(input.checked));
    const track = document.createElement("span");
    track.className = "switch-track";
    label.append(input, track);
    return label;
  }

  function replaceSwitch(id, checked) {
    const old = document.getElementById(id);
    if (old) {
      old.checked = Boolean(checked);
    }
  }

  function installRuntimeControls() {
    const opponentLines = $$(".channel-details", $("#opponentDetails")).length
      ? $$(".detail-line", $("#opponentDetails"))
      : $$(".detail-line", $("#opponentDetails"));
    const subtitleLine = opponentLines.find((row) => row.textContent.includes("字幕"));
    if (subtitleLine && !$("#runtimeOpponentSubtitles")) {
      const value = $(".inline-value", subtitleLine);
      if (value) value.remove();
      subtitleLine.append(
        makeSwitch("runtimeOpponentSubtitles", true, (value) =>
          command("set_opponent_subtitles", { value })
        )
      );
    }
    const ttsLine = opponentLines.find((row) => row.textContent.includes("语音播报"));
    if (ttsLine && !$("#runtimeOpponentTts")) {
      const value = $(".inline-value", ttsLine);
      if (value) value.remove();
      ttsLine.append(
        makeSwitch("runtimeOpponentTts", false, (value) =>
          command("set_opponent_tts", { value })
        )
      );
    }

  }

  function renderSources(data) {
    const panel = $("#opponentDetails");
    if (!panel) return;
    panel.title = data.sourceSummary || "整机音频";
    $$(".source-choice button", panel).forEach((button) => {
      const active =
        button.dataset.source ===
        (data.sourceMode === "application" ? "app" : "system");
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function renderMessages(data) {
    const messages = Array.isArray(data.messages) ? data.messages : [];
    const key = `${messages.length}:${messages.at(-1)?.id || 0}`;
    if (key === lastMessageKey) return;
    lastMessageKey = key;
    const feed = $("#conversation");
    if (!feed) return;
    feed.replaceChildren();
    if (!messages.length) {
      const empty = document.createElement("div");
      empty.className = "conversation-date";
      empty.textContent = "等待对话";
      feed.append(empty);
      return;
    }
    for (const item of messages.slice(-180)) {
      if (item.kind === "system") {
        const system = document.createElement("div");
        system.className = "conversation-date";
        system.textContent = item.text;
        feed.append(system);
        continue;
      }
      const mine = item.speaker === "self";
      const article = document.createElement("article");
      article.className = `message${mine ? " mine" : ""}`;
      const avatar = document.createElement("div");
      avatar.className = "message-avatar";
      avatar.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#${mine ? "i-mic" : "i-gamepad"}"></use></svg>`;
      const content = document.createElement("div");
      const meta = document.createElement("div");
      meta.className = "message-meta";
      const speaker = document.createElement("span");
      speaker.textContent = mine ? "我方 · 麦克风" : "对方 · 游戏声音";
      const time = document.createElement("time");
      time.textContent = `${Number(item.time || 0).toFixed(1)}s`;
      meta.append(speaker, time);
      const textBox = document.createElement("div");
      textBox.className = "message-text";
      const original = document.createElement("p");
      original.className = "original-text";
      original.textContent = item.original || "";
      const translated = document.createElement("p");
      translated.className = "translation-text";
      translated.textContent = item.translated || "";
      textBox.append(original, translated);
      content.append(meta, textBox);
      if (mine) {
        const tag = document.createElement("span");
        tag.className = "spoken-tag";
        tag.innerHTML =
          '<svg class="icon" style="width:13px;height:13px" aria-hidden="true"><use href="#i-volume"></use></svg>已播报给对方';
        content.append(tag);
      }
      article.append(avatar, content);
      feed.append(article);
    }
    feed.scrollTop = feed.scrollHeight;
  }

  function voiceLanguage(label) {
    if (/Supertonic|多语/i.test(label)) return "multi";
    if (/English|英文/i.test(label)) return "en";
    if (/中文|女声|男声/.test(label)) return "zh";
    return "mixed";
  }

  function voiceSupportsLanguage(option, lang) {
    const id = String(option.id || "");
    if (id === "auto") return false;
    const category = voiceLanguage(option.label);
    if (lang === "zh") return category === "zh";
    if (lang === "en") return category === "en" || category === "multi";
    return category === "multi";
  }

  function compactVoiceSummary(voice, data) {
    const choices = voice?.choices || [];
    const labelOf = (id) => (choices.find((item) => item.id === id) || {}).label || "";
    const resolved = voice?.resolvedByLanguage || {};
    const targetName = data?.otherLanguage || "英语";
    const targetCode = { "中文": "zh", "英语": "en", "日语": "ja", "韩语": "ko", "俄语": "ru" }[targetName] || "en";
    const targetVoice = labelOf(resolved[targetCode]) || voice?.appliedLabel || "本地音色";
    const engine = String(resolved[targetCode] || "").startsWith("supertonic_3_multilang:") ? "Supertonic 3" : "Kokoro";
    return `${targetVoice} · ${engine}`;
  }

  function renderVoices(data) {
    const voice = data.voice || {};
    const grid = $("#voiceGrid");
    if (!grid) return;
    const activeLang = VOICE_LANG_NAMES[currentVoiceFilter] ? currentVoiceFilter : "zh";
    const activeLangName = VOICE_LANG_NAMES[activeLang];
    const isMultiTab = activeLang === "multi";
    const resolvedByLang = voice.resolvedByLanguage || {};
    const boundVoiceId = isMultiTab
      ? (resolvedByLang.ja || resolvedByLang.ko || resolvedByLang.ru || "")
      : (resolvedByLang[activeLang] || voice.appliedId || "");
    const choices = voice.choices || [];
    const choiceLabel = (id) => (choices.find((item) => item.id === id) || {}).label || "";
    const compatible = choices.filter((item) => voiceSupportsLanguage(item, activeLang));
    const selectedId =
      compatible.some((item) => item.id === voice.pendingId)
        ? voice.pendingId
        : boundVoiceId;
    const key = `${choices.map((item) => item.id).join("|")}:${selectedId}:${boundVoiceId}:${activeLang}`;
    if (grid.dataset.runtimeKey !== key) {
      grid.dataset.runtimeKey = key;
      grid.replaceChildren();
      for (const option of compatible) {
        const isSupertonic = String(option.id || "").startsWith("supertonic_3_multilang:");
        const isBound = option.id === boundVoiceId;
        const card = document.createElement("button");
        card.type = "button";
        card.className = `voice-card${option.id === selectedId ? " is-selected" : ""}`;
        card.dataset.language = activeLang;
        card.dataset.voiceId = option.id;
        card.dataset.voice = option.label;
        card.innerHTML = `
          <span class="voice-card-top">
            <span class="voice-orbit" aria-hidden="true"></span>
            <span class="voice-badges" style="display:inline-flex;align-items:center;gap:6px;">
              <span class="voice-bound-badge" style="display:none;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:600;background:rgba(0,113,236,0.12);color:#0062ce;">当前输出</span>
              <span class="check-mark"><svg class="icon" style="width:14px;height:14px" aria-hidden="true"><use href="#i-check"></use></svg></span>
            </span>
          </span>
          <span><span class="voice-name"></span><span class="voice-desc"></span></span>
          <span class="voice-meta"><span class="voice-engine"></span><span class="voice-play"><svg class="icon" style="width:14px;height:14px" aria-hidden="true"><use href="#i-play"></use></svg><span>试听</span></span></span>`;
        if (isBound) {
          $(".voice-bound-badge", card).style.display = "inline-flex";
        }
        $(".voice-name", card).textContent = option.label;
        $(".voice-desc", card).textContent = isSupertonic
          ? "通用多语：英 / 日 / 韩 / 俄共用同一音色"
          : `作为${activeLangName}译文的输出音色`;
        $(".voice-engine", card).textContent = isSupertonic
          ? "Supertonic 3 · 英/日/韩/俄"
          : "Kokoro · 本地音色";
        card.addEventListener("click", () => command("select_voice", { id: option.id }));
        $(".voice-play", card).addEventListener("click", (event) => {
          event.stopPropagation();
          command("preview_voice", { id: option.id, language: isMultiTab ? "ja" : activeLang });
        });
        grid.append(card);
      }
    }

    const boundLabel = choiceLabel(boundVoiceId) || voice.appliedLabel || "未选择";
    const selectedLabel = choiceLabel(selectedId) || boundLabel;
    $("#currentVoiceTitle").textContent = `${activeLangName}输出音色 · ${selectedLabel}`;
    $("#currentVoiceDescription").textContent = isMultiTab
      ? `已绑定「${boundLabel}」。翻译成日语、韩语、俄语时共用此音色播报；试听默认播日语效果。`
      : `已绑定「${boundLabel}」。翻译成${activeLangName}时将自动使用此音色播报；点击试听可直接听${activeLangName}效果。`;
    $("#selectedVoiceSummary").textContent = compactVoiceSummary(voice, state);
    const selectedIsSupertonic = String(selectedId || "").startsWith("supertonic_3_multilang:");
    const applyButton = $("#applyVoice");
    applyButton.textContent = selectedId === boundVoiceId ? "已绑定" : "应用音色";
    applyButton.disabled = !selectedId || selectedId === boundVoiceId;
    let applyMultiBtn = $("#applyVoiceMulti");
    if (!applyMultiBtn) {
      applyMultiBtn = document.createElement("button");
      applyMultiBtn.id = "applyVoiceMulti";
      applyMultiBtn.type = "button";
      applyMultiBtn.className = "button button-quiet";
      applyMultiBtn.textContent = "同步至英语";
      applyMultiBtn.title = "同时将英语、日语、韩语、俄语都设为当前音色";
      applyMultiBtn.addEventListener("click", (event) => {
        event.stopImmediatePropagation();
        const vid = $("#voiceGrid .voice-card.is-selected")?.dataset.voiceId || state?.voice?.pendingId || "";
        if (!vid) return;
        command("apply_voice", { id: vid, languages: ["en", "ja", "ko", "ru"] });
      }, true);
      applyButton.parentElement?.insertBefore(applyMultiBtn, applyButton);
    }
    applyMultiBtn.hidden = !selectedIsSupertonic;
    renderVoicePacks(voice);
  }

  function renderVoicePacks(voice) {
    const view = $('[data-view="voices"]');
    if (!view) return;
    let section = $("#runtimeVoiceExtras");
    if (!section) {
      section = document.createElement("section");
      section.id = "runtimeVoiceExtras";
      section.className = "panel";
      section.style.marginTop = "14px";
      view.append(section);
    }
    const key = `${(voice.packs || []).map((pack) => `${pack.id}:${pack.installed}`).join("|")}:${Boolean(voice.importing)}`;
    if (section.dataset.runtimeKey === key) return;
    section.dataset.runtimeKey = key;
    section.replaceChildren();
    const heading = document.createElement("div");
    heading.className = "panel-heading";
    const title = document.createElement("h2");
    title.textContent = "音色包与导入";
    const note = document.createElement("span");
    note.className = "panel-note";
    note.textContent = "开放许可 · 保存在本机";
    heading.append(title, note);
    section.append(heading);

    for (const pack of voice.packs || []) {
      const row = document.createElement("div");
      row.className = "broadcast-row";
      const copy = document.createElement("div");
      copy.className = "broadcast-label";
      copy.style.alignItems = "flex-start";
      copy.style.flexDirection = "column";
      copy.style.gap = "2px";
      copy.style.padding = "7px 0";
      const name = document.createElement("span");
      name.textContent = pack.title;
      const detail = document.createElement("span");
      detail.className = "panel-note";
      detail.style.whiteSpace = "normal";
      detail.textContent = `${pack.installed ? "已安装" : "未安装"} · ${pack.description}`;
      copy.append(name, detail);
      const action = document.createElement("button");
      action.className = "button button-quiet button-small";
      action.type = "button";
      action.textContent = pack.installed ? "重新下载" : "下载音色包";
      action.addEventListener("click", () => command("download_voice_pack", { id: pack.id }, false));
      row.append(copy, action);
      section.append(row);
    }
    const importRow = document.createElement("div");
    importRow.className = "broadcast-actions";
    const importButton = document.createElement("button");
    importButton.className = "button button-quiet button-small";
    importButton.type = "button";
    importButton.textContent = voice.importing ? "正在导入…" : "选择 ZIP 导入";
    importButton.disabled = Boolean(voice.importing);
    importButton.addEventListener("click", () => command("import_voice_pack", null, false));
    importRow.append(importButton);
    section.append(importRow);
  }

  function formatHistoryTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  }

  function renderHistory(data) {
    const sessions = Array.isArray(data.history) ? data.history : [];
    const key = `${sessions.map((item) => item.id).join("|")}`;
    if (key !== lastHistoryKey) {
      lastHistoryKey = key;
      const list = $(".history-list");
      if (list) {
        list.replaceChildren();
        for (const session of sessions) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "history-card";
          button.dataset.id = session.id;
          const first = session.entries?.[0];
          const top = document.createElement("span");
          top.className = "history-topline";
          const name = document.createElement("span");
          name.textContent = formatHistoryTime(session.started_at);
          const end = document.createElement("time");
          end.textContent = `${session.entries?.length || 0} 条`;
          top.append(name, end);
          const preview = document.createElement("span");
          preview.className = "history-preview";
          preview.textContent = first?.original || "这次会话没有识别到语音";
          const meta = document.createElement("span");
          meta.className = "history-meta";
          const lang = document.createElement("span");
          lang.textContent = `${session.my_language || "zh"} ⇄ ${session.other_language || "en"}`;
          const count = document.createElement("span");
          count.textContent = session.ended_at ? "已保存" : "会话中";
          meta.append(lang, count);
          button.append(top, preview, meta);
          button.addEventListener("click", () => {
            selectedHistoryId = session.id;
            renderHistoryDetail(data);
          });
          list.append(button);
        }
      }
    }
    if (sessions.length && !sessions.some((item) => item.id === selectedHistoryId)) {
      selectedHistoryId = sessions[0].id;
    }
    renderHistoryDetail(data);
  }

  function renderHistoryDetail(data) {
    const sessions = data.history || [];
    const session = sessions.find((item) => item.id === selectedHistoryId);
    $$(".history-card").forEach((card) =>
      card.classList.toggle("is-selected", card.dataset.id === selectedHistoryId)
    );
    const transcript = $("#historyTranscript");
    if (!transcript) return;
    if (!session) {
      $("#historyEyebrow").textContent = "暂无记录";
      $("#historyMeta").textContent = "完成一次翻译会话后，摘要会保存在这里。";
      transcript.replaceChildren();
      return;
    }
    $("#historyEyebrow").textContent = formatHistoryTime(session.started_at);
    $("#historyMeta").textContent = `${session.entries?.length || 0} 条翻译 · ${session.my_language || "zh"} ⇄ ${session.other_language || "en"}`;
    transcript.replaceChildren();
    for (const entry of session.entries || []) {
      const line = document.createElement("div");
      line.className = `history-line${entry.speaker === "self" ? " mine" : ""}`;
      const label = document.createElement("small");
      label.textContent = `${entry.speaker === "self" ? "我方" : "对方"} · ${Number(entry.session_time || 0).toFixed(1)}s`;
      const text = document.createElement("p");
      text.textContent = `${entry.original} → ${entry.translated}`;
      line.append(label, text);
      transcript.append(line);
    }
  }

  function renderDevices(data) {
    const devices = data.devices || {};
    const dialog = $("#deviceDialog");
    const list = $(".device-list", dialog);
    if (!list) return;
    const key = `${(devices.mic || []).join("|")}:${devices.micSelected}`;
    if (list.dataset.runtimeKey !== key) {
      list.dataset.runtimeKey = key;
      list.replaceChildren();
      for (const name of devices.mic || []) {
        const button = document.createElement("button");
        button.className = "device-option";
        button.type = "button";
        button.dataset.device = name;
        button.setAttribute("aria-pressed", String(name === devices.micSelected));
        button.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-mic"></use></svg><span><strong></strong><small></small></span>`;
        $("strong", button).textContent = name;
        $("small", button).textContent = name.includes("系统默认") ? "系统输入 · 自动选择" : "本机音频输入设备";
        list.append(button);
      }
    }
    if (!deviceCandidate) deviceCandidate = devices.micSelected || "";
  }

  function ensureRuntimeDialogs() {
    if (!$("#runtimeAppDialog")) {
      const dialog = document.createElement("dialog");
      dialog.id = "runtimeAppDialog";
      dialog.innerHTML = `
        <div class="dialog-head">
          <h2>选择要采集的应用</h2>
          <button class="icon-button dialog-close" type="button" aria-label="关闭应用选择">
            <svg class="icon" aria-hidden="true"><use href="#i-close"></use></svg>
          </button>
        </div>
        <div class="dialog-body">
          <p class="dialog-copy">只采集所选应用的播放声音，不会影响其他软件。</p>
          <div class="device-list" id="runtimeAppList"></div>
          <div class="dialog-foot"><button class="button button-quiet" type="button" data-runtime-close>取消</button></div>
        </div>`;
      dialog.addEventListener("click", (event) => {
        if (event.target.closest(".dialog-close,[data-runtime-close]")) dialog.close();
      });
      document.body.append(dialog);
    }
  }

  function openAppPicker() {
    ensureRuntimeDialogs();
    const dialog = $("#runtimeAppDialog");
    const list = $("#runtimeAppList", dialog);
    list.replaceChildren();
    for (const source of state?.sources || []) {
      const button = document.createElement("button");
      button.className = "device-option";
      button.type = "button";
      button.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-gamepad"></use></svg><span><strong></strong><small></small></span>`;
      $("strong", button).textContent = source.name;
      $("small", button).textContent = source.label;
      button.addEventListener("click", async () => {
        dialog.close();
        await command("set_source_mode", { mode: "application", label: source.label });
      });
      list.append(button);
    }
    if (!(state?.sources || []).length) {
      const empty = document.createElement("p");
      empty.className = "dialog-copy";
      empty.textContent = "当前没有检测到正在播放声音的应用。请先打开游戏或语音软件再试。";
      list.append(empty);
    }
    dialog.showModal();
  }

  function settingRow(title, detail, control) {
    const row = document.createElement("label");
    row.className = "form-row";
    const copy = document.createElement("span");
    const strong = document.createElement("strong");
    strong.textContent = title;
    const small = document.createElement("small");
    small.textContent = detail;
    copy.append(strong, small);
    row.append(copy, control);
    return row;
  }

  function fillSelect(select, options, selected) {
    const key = JSON.stringify([options || [], selected || ""]);
    if (select.dataset.runtimeKey === key) return;
    select.dataset.runtimeKey = key;
    select.replaceChildren();
    for (const value of options || []) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      option.selected = value === selected;
      select.append(option);
    }
  }

  function buildSettings(data) {
    const dialog = $("#settingsDialog");
    const body = $(".dialog-body", dialog);
    if (!body || body.dataset.runtimeBuilt === "true") return;
    body.dataset.runtimeBuilt = "true";
    body.innerHTML = `
      <div class="segmented dialog-tabs" role="group" aria-label="设置分类">
        <button type="button" data-runtime-tab="audio" aria-pressed="true">声音</button>
        <button type="button" data-runtime-tab="captions" aria-pressed="false">字幕</button>
        <button type="button" data-runtime-tab="translation" aria-pressed="false">翻译</button>
        <button type="button" data-runtime-tab="privacy" aria-pressed="false">隐私</button>
      </div>
      <section class="settings-section" data-runtime-panel="audio">
        <p class="dialog-copy">选择每路声音使用的设备。把我方译文播报给队友时需要虚拟麦克风。</p>
        <div class="form-group">
          <div class="form-row"><div><strong>输入麦克风</strong><small>用来采集我方说话</small></div><select class="select-field" id="runtimeMicSelect" style="width:190px"></select></div>
          <div class="form-row"><div><strong>本机播报输出</strong><small>对方译文在本机朗读时使用</small></div><select class="select-field" id="runtimeOutputSelect" style="width:190px"></select></div>
          <div class="form-row"><div><strong>我方播报输出</strong><small>应选择 CABLE Input 或同类虚拟音频输出</small></div><select class="select-field" id="runtimeVirtualSelect" style="width:190px"></select></div>
        </div>
        <p class="dialog-copy" id="runtimeMatchedInput" style="margin-top:12px"></p>
        <div class="form-group">
          <div class="form-row">
            <div><strong>VB-CABLE 虚拟麦克风</strong><small id="runtimeCableStatus" aria-live="polite"></small></div>
            <button class="button button-quiet button-small" type="button" id="runtimeInstallCable" hidden>安装 VB-CABLE</button>
          </div>
          <div class="form-row">
            <div><small>由 VB-Audio 提供 · Donationware，欢迎自愿支持</small></div>
            <a class="text-button" href="https://vb-audio.com/Cable/" target="_blank" rel="noopener noreferrer">官方网站</a>
          </div>
        </div>
        <div class="dialog-foot">
          <button class="button button-quiet" type="button" id="runtimeRefreshDevices">重新检测</button>
          <button class="button button-quiet" type="button" id="runtimeTestVirtual">测试我方播报</button>
          <button class="button button-primary" type="button" data-runtime-close>完成</button>
        </div>
      </section>
      <section class="settings-section" data-runtime-panel="captions" hidden>
        <p class="dialog-copy">首页可以开关桌面悬浮字幕并预览；字幕条自身的颜色、透明度和位置由悬浮条右上角齿轮控制。</p>
        <div class="form-group">
          <div class="form-row"><div><strong>当前字幕状态</strong><small id="runtimeCaptionState"></small></div><span class="quiet-chip">首页同步</span></div>
          <div class="form-row"><div><strong>对方字幕</strong><small>把游戏语音原文与中文译文写入悬浮条</small></div><label class="switch"><input id="runtimeCaptionOpponent" type="checkbox"><span class="switch-track"></span></label></div>
          <div class="form-row"><div><strong>我方字幕</strong><small>显示我方原文与回传游戏的译文</small></div><label class="switch"><input id="runtimeCaptionMine" type="checkbox"><span class="switch-track"></span></label></div>
          <div class="form-row"><div><strong>对方译文在本机朗读</strong><small>声音只从本机播报输出设备播放</small></div><label class="switch"><input id="runtimeCaptionOpponentTts" type="checkbox"><span class="switch-track"></span></label></div>
        </div>
        <div class="dialog-foot"><button class="button button-primary" type="button" data-runtime-close>完成</button></div>
      </section>
      <section class="settings-section" data-runtime-panel="translation" hidden>
        <p class="dialog-copy">默认使用本机 Argos。在线服务只会发送识别后的文字，不上传音频。</p>
        <div class="form-group">
          <div class="form-row"><div><strong>翻译服务</strong><small>下一次开始翻译时生效</small></div><select class="select-field" id="runtimeTranslatorSelect" style="width:190px"></select></div>
          <div class="form-row"><div><strong>在线失败时回退本地</strong><small>网络不可用时继续使用 Argos</small></div><label class="switch"><input id="runtimeFallback" type="checkbox"><span class="switch-track"></span></label></div>
        </div>
        <div class="form-group" id="runtimeApiFields" style="margin-top:12px"></div>
        <p class="panel-note" id="runtimeApiStatus" style="display:block;margin:9px 2px 0"></p>
        <div class="dialog-foot">
          <button class="button button-primary" type="button" id="runtimeSaveTranslation">保存翻译设置</button>
        </div>
      </section>
      <section class="settings-section" data-runtime-panel="privacy" hidden>
        <p class="dialog-copy">界面会说明每种输入去了哪里，不在后台启用额外采集。</p>
        <div class="form-group">
          <div class="form-row"><div><strong>默认处理方式</strong><small>本地语音识别与 Argos 翻译，游戏音频不离开电脑</small></div><span class="quiet-chip">本地优先</span></div>
          <div class="form-row"><div><strong>历史记录</strong><small>只保存原文和译文，不保存录音</small></div><span class="quiet-chip">仅本机</span></div>
          <div class="form-row"><div><strong>在线翻译密钥</strong><small>只保存在本机 config/app_settings.json</small></div><span class="quiet-chip">不联网同步</span></div>
        </div>
        <div class="dialog-foot"><button class="button button-primary" type="button" data-runtime-close>完成</button></div>
      </section>`;

    $$("[data-runtime-tab]", body).forEach((button) => {
      button.addEventListener("click", () => switchRuntimeTab(button.dataset.runtimeTab));
    });
    $$("[data-runtime-close]", body).forEach((button) =>
      button.addEventListener("click", () => dialog.close())
    );
    $("#runtimeMicSelect").addEventListener("change", (event) =>
      command("set_mic_device", { value: event.target.value })
    );
    $("#runtimeOutputSelect").addEventListener("change", (event) =>
      command("set_output_device", { value: event.target.value })
    );
    $("#runtimeVirtualSelect").addEventListener("change", (event) =>
      command("set_virtual_device", { value: event.target.value })
    );
    $("#runtimeRefreshDevices").addEventListener("click", () =>
      command("refresh_devices")
    );
    $("#runtimeTestVirtual").addEventListener("click", () =>
      command("test_virtual_output")
    );
    window.addEventListener("pywebviewready", () => syncCableControls(state?.devices));
    $("#runtimeInstallCable").addEventListener("click", installVbCable);
    $("#runtimeCaptionOpponent").addEventListener("change", (event) =>
      command("set_opponent_subtitles", { value: event.target.checked })
    );
    $("#runtimeCaptionMine").addEventListener("change", (event) =>
      command("set_self_subtitles", { value: event.target.checked })
    );
    $("#runtimeCaptionOpponentTts").addEventListener("change", (event) =>
      command("set_opponent_tts", { value: event.target.checked })
    );
    $("#runtimeTranslatorSelect").addEventListener("change", (event) =>
      updateApiFields(event.target.value, data)
    );
    $("#runtimeFallback").addEventListener("change", (event) =>
      command("set_fallback", { value: event.target.checked })
    );
    $("#runtimeSaveTranslation").addEventListener("click", saveTranslationSettings);
    syncSettings(data);
  }

  function switchRuntimeTab(tab) {
    const dialog = $("#settingsDialog");
    $$("[data-runtime-tab]", dialog).forEach((button) =>
      button.setAttribute("aria-pressed", String(button.dataset.runtimeTab === tab))
    );
    $$("[data-runtime-panel]", dialog).forEach((panel) => {
      panel.hidden = panel.dataset.runtimePanel !== tab;
    });
  }

  function syncCableControls(devices = {}) {
    const install = $("#runtimeInstallCable");
    const status = $("#runtimeCableStatus");
    if (!install || !status) return;
    const installed = devices.virtualRouteReady || devices.vbCableDetected;
    if (vbCableInstalling) {
      status.textContent = "请在 Windows 提示中确认管理员权限，再按官方安装程序操作。";
    } else if (devices.virtualRouteReady) {
      status.textContent = "已检测到可用虚拟麦克风，可直接在上方选择。";
    } else if (devices.vbCableDetected) {
      status.textContent = "已检测到 VB-CABLE。若端点不齐，请检查 Windows 声音设置，或重启后重新检测。";
    } else {
      status.textContent = "未检测到虚拟麦克风。安装 VB-CABLE 后请重启 Windows，再重新检测。";
    }
    install.hidden = Boolean(installed || !window.pywebview?.api?.install_vb_cable);
    install.disabled = vbCableInstalling;
    install.textContent = vbCableInstalling ? "安装程序运行中…" : "安装 VB-CABLE";
  }

  async function installVbCable() {
    const install = window.pywebview?.api?.install_vb_cable;
    if (!install || vbCableInstalling) return;
    vbCableInstalling = true;
    syncCableControls(state?.devices);
    try {
      const result = await install();
      showToast(result.ok ? result.message : result.error);
      await refresh(true);
    } catch {
      showToast("无法打开 VB-CABLE 安装程序，请使用官方网站下载安装。");
    } finally {
      vbCableInstalling = false;
      syncCableControls(state?.devices);
    }
  }

  function syncSettings(data) {
    const dialog = $("#settingsDialog");
    if (!dialog || $(".dialog-body", dialog)?.dataset.runtimeBuilt !== "true") return;
    const devices = data.devices || {};
    fillSelect($("#runtimeMicSelect"), devices.mic, devices.micSelected);
    fillSelect($("#runtimeOutputSelect"), devices.output, devices.outputSelected);
    fillSelect($("#runtimeVirtualSelect"), devices.virtual, devices.virtualSelected);
    $("#runtimeMatchedInput").textContent = devices.matchedInput
      ? `游戏或语音软件内应选择：${devices.matchedInput}`
      : "尚未匹配到对应的虚拟麦克风输入。";
    syncCableControls(devices);
    $("#runtimeCaptionState").textContent = data.overlay ? "桌面悬浮字幕已开启" : "桌面悬浮字幕已关闭";
    $("#runtimeCaptionOpponent").checked = Boolean(data.opponentSubtitles);
    $("#runtimeCaptionMine").checked = Boolean(data.selfSubtitles);
    $("#runtimeCaptionOpponentTts").checked = Boolean(data.opponentTts);
    fillSelect(
      $("#runtimeTranslatorSelect"),
      data.settings?.translatorOptions,
      data.settings?.translator
    );
    $("#runtimeFallback").checked = Boolean(data.settings?.fallback);
    $("#runtimeApiStatus").textContent = data.settings?.apiStatus || "";
    updateApiFields(data.settings?.translator || "本地 Argos（离线）", data);
  }

  function updateApiFields(provider, data) {
    const fields = $("#runtimeApiFields");
    if (!fields) return;
    if (fields.dataset.provider === provider) return;
    fields.dataset.provider = provider;
    fields.replaceChildren();
    const add = (id, name, saved) => {
      const input = document.createElement("input");
      input.type = "password";
      input.id = id;
      input.autocomplete = "off";
      input.placeholder = saved ? "已保存，输入新值可替换" : "请填写";
      input.style.minHeight = "42px";
      input.style.width = "190px";
      input.style.padding = "0 10px";
      input.style.border = "1px solid var(--separator-strong)";
      input.style.borderRadius = "10px";
      input.style.background = "var(--surface)";
      input.style.color = "var(--label)";
      fields.append(settingRow(name, "只保存在本机", input));
    };
    const addLinkRow = (label, url) => {
      const linkBtn = document.createElement("button");
      linkBtn.type = "button";
      linkBtn.className = "button button-quiet button-small";
      linkBtn.textContent = label;
      linkBtn.addEventListener("click", () => command("open_external_url", { url }, false));
      fields.append(settingRow("获取密钥", "在浏览器打开官方控制台", linkBtn));
    };
    if (provider.includes("百度")) {
      add("runtimeBaiduKey", "百度 API Key", data.settings?.hasBaiduKey);
      add("runtimeBaiduSecret", "百度 Secret Key", data.settings?.hasBaiduSecret);
      addLinkRow(
        "打开百度智能云控制台 ↗",
        "https://console.bce.baidu.com/ai/#/ai/mt/overview/index"
      );
    } else if (provider.includes("火山")) {
      add("runtimeVolcKey", "火山引擎 API Key", data.settings?.hasVolcKey);
      addLinkRow(
        "打开火山引擎控制台 ↗",
        "https://console.volcengine.com/speech/app"
      );
    } else {
      fields.hidden = true;
      return;
    }
    fields.hidden = false;
  }

  async function saveTranslationSettings() {
    const provider = $("#runtimeTranslatorSelect").value;
    const payload = {
      baidu_api_key: $("#runtimeBaiduKey")?.value || "",
      baidu_secret_key: $("#runtimeBaiduSecret")?.value || "",
      volc_api_key: $("#runtimeVolcKey")?.value || "",
    };
    await command("set_translator", { value: provider });
    const result = await command("save_api_settings", payload);
    if (result.ok) {
      if ($("#runtimeBaiduKey")) $("#runtimeBaiduKey").value = "";
      if ($("#runtimeBaiduSecret")) $("#runtimeBaiduSecret").value = "";
      if ($("#runtimeVolcKey")) $("#runtimeVolcKey").value = "";
      showToast("翻译设置已保存到本机");
    }
  }

  function applyState(data) {
    state = data;
    renderUpdate(data.update);
    document.body.dataset.runtimeReady = "true";
    const running = Boolean(data.running);
    const paused = running && Boolean(data.paused);
    document.body.dataset.session = paused ? "paused" : running ? "active" : "idle";
    $("#sessionStatus").textContent = data.status || (running ? "正在翻译" : "准备开始");
    $("#startLabel").textContent = paused ? "继续收音" : running ? "暂停收音" : "开始翻译";
    $("#stopSession").hidden = !running;
    $("#myLanguage").value = data.mineLanguage;
    $("#otherLanguage").value = data.otherLanguage;
    $("#opponentSwitch").checked = Boolean(data.opponentEnabled);
    $("#mineSwitch").checked = Boolean(data.selfTts);
    $("#subtitleSwitch").checked = Boolean(data.overlay);
    $("#subtitlePreview")?.classList.remove("is-visible");
    $("#pttKey").textContent = data.pttKey || "未设置";
    window.dispatchEvent(new Event("lingyi:voice-direction"));
    $("#micMeter").classList.toggle("is-testing", Boolean(data.micTesting));
    $("#micTest").textContent = data.micTesting ? "停止" : "测试";
    const subtitle = { "英语": "English", "中文": "中文" }[data.otherLanguage] || data.otherLanguage;
    const activeTranslator = String(data.settings?.translator || data.translator || "");
    const translatorLabel =
      activeTranslator.includes("百度")
        ? "百度翻译"
        : activeTranslator.includes("火山")
          ? "火山翻译"
          : "本地翻译";
    $("#sessionLanguagePair").textContent = `${data.mineLanguage} ⇄ ${subtitle} · ${translatorLabel}`;
    $("#selectedVoiceSummary").textContent = compactVoiceSummary(data.voice, data);
    const localModel = $(".local-status p");
    if (localModel && data.modelDevice) localModel.textContent = data.modelDevice;

    replaceSwitch("runtimeOpponentSubtitles", data.opponentSubtitles, (value) =>
      command("set_opponent_subtitles", { value })
    );
    replaceSwitch("runtimeOpponentTts", data.opponentTts, (value) =>
      command("set_opponent_tts", { value })
    );
    renderSources(data);
    renderMessages(data);
    renderVoices(data);
    renderHistory(data);
    renderGlossarySnapshot(data.glossary);
    renderDevices(data);
    syncSettings(data);

    if (lastStatusSerial !== data.statusSerial) {
      if (
        lastStatusSerial >= 0 &&
        data.status &&
        !/监听中|准备|启动中|已暂停|正在停止|已停止/.test(data.status)
      ) {
        showToast(data.status);
      }
      lastStatusSerial = data.statusSerial;
    }
  }

  function renderUpdate(update) {
    const panel = $("#updateStatus");
    const labels = {
      downloading: "正在下载更新",
      verifying: "正在校验更新",
      extracting: "正在解压更新",
      ready: "更新已准备就绪",
      failed: "更新下载未完成",
    };
    const label = labels[update?.phase];
    panel.hidden = !label;
    if (!label) return;

    const heading = $("#updateHeading");
    const title = `${label} · ${update.version}`;
    if (heading.textContent !== title) heading.textContent = title;

    const progress = $("#updateProgress");
    const downloading = update.phase === "downloading";
    progress.hidden = !downloading;
    if (downloading) {
      const mib = (bytes) => (bytes / 1048576).toFixed(1);
      const percent = Math.floor(100 * update.received / update.total);
      progress.value = percent;
      $("#updateDetail").textContent =
        `${mib(update.received)} / ${mib(update.total)} MiB · ${percent}%`;
    } else {
      const detail = {
        verifying: "正在检查下载包的 SHA-256",
        extracting: "正在准备新版文件",
        ready: "关闭聆译后在原位置更新并重新打开",
        failed: "重新启动聆译可再次检查更新",
      };
      $("#updateDetail").textContent = detail[update.phase];
    }
  }

  async function refresh(force = false) {
    if (pollBusy && !force) return;
    pollBusy = true;
    try {
      const data = await api.get_state();
      if (data && data.ready === false && data.error) {
        $("#sessionStatus").textContent = data.error;
      } else if (data) {
        applyState(data);
      }
    } catch (error) {
      if (force) {
        const message = String(error?.message || error).slice(0, 120);
        $("#sessionStatus").textContent = `同步失败：${message}`;
        showToast(`界面同步失败：${message.slice(0, 90)}`);
      }
    } finally {
      pollBusy = false;
    }
  }

  /**
   * 术语库专用请求封装：不触发整页 /app/state 轮询，直接同步返回的轻量化 snapshot。
   */
  async function glossaryRequest(action, payload = null, { silentError = false } = {}) {
    if (!api) return { ok: false, error: "本地服务尚未就绪" };
    try {
      const result = await api.command(action, payload, true);
      if (result?.snapshot) {
        renderGlossarySnapshot(result.snapshot);
      }
      if (result && result.ok === false && !silentError) {
        showToast(result.error || "术语库操作失败");
      }
      return result || { ok: true };
    } catch (error) {
      if (!silentError) {
        showToast("本地服务暂时无法响应");
      }
      return { ok: false, error: String(error) };
    }
  }

  /**
   * 同步术语库顶部计数、总开关和生效分类复选框（随 state 轻量增量更新）。
   */
  function renderGlossarySnapshot(snapshot) {
    if (!snapshot || typeof snapshot !== "object") return;
    glossarySnapshot = snapshot;
    const enabledCats = Array.isArray(snapshot.enabled_categories)
      ? snapshot.enabled_categories
      : [];
    const key = `${Boolean(snapshot.enabled)}:${enabledCats.join(",")}:${snapshot.builtin_count || 0}:${snapshot.custom_count || 0}`;
    if (key === glossarySnapshotKey) return;
    glossarySnapshotKey = key;

    const builtinEl = $("#glossaryBuiltinCount");
    const customEl = $("#glossaryCustomCount");
    if (builtinEl) builtinEl.textContent = `内置 ${Number(snapshot.builtin_count || 0)} 条`;
    if (customEl) customEl.textContent = `自定义 ${Number(snapshot.custom_count || 0)} 条`;

    const masterSwitch = $("#glossaryEnabledSwitch");
    if (masterSwitch) masterSwitch.checked = Boolean(snapshot.enabled);

    const activeSet = new Set(enabledCats);
    $$("[data-glossary-active-cat]").forEach((checkbox) => {
      checkbox.checked = activeSet.has(checkbox.dataset.glossaryActiveCat);
    });
  }

  /**
   * 按当前筛选条件向后端拉取术语列表，带请求序号防并发乱序覆盖。
   */
  async function loadGlossaryEntries() {
    const reqId = ++glossaryListRequestId;
    const summary = $("#glossaryListSummary");
    if (summary) summary.textContent = "加载中…";
    const result = await glossaryRequest("glossary_list", {
      category: glossaryFilter.category,
      query: glossaryFilter.query,
      from_code: glossaryFilter.from_code,
      to_code: glossaryFilter.to_code,
      include_builtin: glossaryFilter.include_builtin,
    });
    if (reqId !== glossaryListRequestId) return;
    if (!result?.ok) {
      if (summary) summary.textContent = "加载失败";
      return;
    }
    glossaryEntries = Array.isArray(result.entries) ? result.entries : [];
    renderGlossaryList(glossaryEntries);
  }

  /**
   * 纯 DOM + textContent 渲染术语列表，严禁 innerHTML 拼接用户内容以防 XSS。
   */
  function renderGlossaryList(entries) {
    const list = $("#glossaryList");
    const summary = $("#glossaryListSummary");
    if (!list) return;
    if (summary) {
      const customCount = entries.filter((item) => !item.builtin).length;
      summary.textContent = `共 ${entries.length} 条（自定义 ${customCount} 条）`;
    }
    list.replaceChildren();
    if (!entries.length) {
      const empty = document.createElement("div");
      empty.className = "glossary-empty";
      empty.textContent = glossaryFilter.query || glossaryFilter.category || glossaryFilter.from_code || glossaryFilter.to_code || !glossaryFilter.include_builtin
        ? "当前筛选条件下没有匹配的术语词条，可调整筛选或点击「+ 新增词条」。"
        : "暂无术语词条，点击右上角「+ 新增词条」开始添加。";
      list.append(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const entry of entries) {
      const row = document.createElement("div");
      row.className = "glossary-row";

      const tags = document.createElement("div");
      tags.className = "glossary-row-tags";

      const catBadge = document.createElement("span");
      catBadge.className = "glossary-badge glossary-badge-cat";
      catBadge.textContent = GLOSSARY_CAT_LABELS[entry.category] || String(entry.category || "");

      const originBadge = document.createElement("span");
      originBadge.className = `glossary-badge ${entry.builtin ? "glossary-badge-builtin" : "glossary-badge-custom"}`;
      originBadge.textContent = entry.builtin ? "内置" : "自定义";

      const langBadge = document.createElement("span");
      langBadge.className = "glossary-badge glossary-badge-lang";
      langBadge.textContent = `${String(entry.from_code || "").toUpperCase()} → ${String(entry.to_code || "").toUpperCase()}`;

      tags.append(catBadge, originBadge, langBadge);

      const main = document.createElement("div");
      main.className = "glossary-row-main";

      const pair = document.createElement("div");
      pair.className = "glossary-row-pair";
      const srcEl = document.createElement("span");
      srcEl.className = "glossary-term-src";
      srcEl.textContent = String(entry.source || "");
      const arrowEl = document.createElement("span");
      arrowEl.className = "glossary-term-arrow";
      arrowEl.textContent = "→";
      const tgtEl = document.createElement("span");
      tgtEl.className = "glossary-term-tgt";
      tgtEl.textContent = String(entry.target || "");
      pair.append(srcEl, arrowEl, tgtEl);
      main.append(pair);

      if (entry.note) {
        const noteEl = document.createElement("span");
        noteEl.className = "glossary-row-note";
        noteEl.textContent = String(entry.note);
        main.append(noteEl);
      }

      const actions = document.createElement("div");
      actions.className = "glossary-row-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "button button-quiet button-small";
      editBtn.textContent = entry.builtin ? "覆盖" : "编辑";
      editBtn.addEventListener("click", () => openGlossaryEditor(entry));
      actions.append(editBtn);

      if (!entry.builtin) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "button button-danger button-small";
        delBtn.textContent = "删除";
        delBtn.addEventListener("click", () => deleteGlossaryEntry(entry));
        actions.append(delBtn);
      }

      row.append(tags, main, actions);
      fragment.append(row);
    }
    list.append(fragment);
  }

  function showGlossaryFormError(message) {
    const err = $("#glossaryFormError");
    if (!err) return;
    err.textContent = message || "";
    err.hidden = !message;
  }

  /**
   * 展开内联新增/编辑/覆盖表单并回填字段（每次打开递增编辑会话 token 防异步竞态）。
   */
  function openGlossaryEditor(entry = null) {
    const form = $("#glossaryEditor");
    if (!form) return;
    glossaryEditToken += 1;
    showGlossaryFormError("");
    const title = $("#glossaryEditorTitle");
    if (entry) {
      glossaryEditingOrigin = entry.builtin
        ? null
        : {
            from_code: entry.from_code,
            to_code: entry.to_code,
            source: entry.source,
          };
      if (title) title.textContent = entry.builtin ? "覆盖内置词条（保存为自定义）" : "编辑自定义词条";
      $("#glossaryFormCategory").value = entry.category || "general";
      $("#glossaryFormFrom").value = entry.from_code || "en";
      $("#glossaryFormTo").value = entry.to_code || "zh";
      $("#glossaryFormSource").value = entry.source || "";
      $("#glossaryFormTarget").value = entry.target || "";
      $("#glossaryFormNote").value = entry.note || "";
    } else {
      glossaryEditingOrigin = null;
      if (title) title.textContent = "新增自定义词条";
      const defaultFrom = glossaryFilter.from_code || "en";
      let defaultTo = glossaryFilter.to_code || (defaultFrom === "zh" ? "en" : "zh");
      if (defaultTo === defaultFrom) {
        defaultTo = defaultFrom === "zh" ? "en" : "zh";
      }
      $("#glossaryFormCategory").value = glossaryFilter.category || "general";
      $("#glossaryFormFrom").value = defaultFrom;
      $("#glossaryFormTo").value = defaultTo;
      $("#glossaryFormSource").value = "";
      $("#glossaryFormTarget").value = "";
      $("#glossaryFormNote").value = "";
    }
    form.hidden = false;
    form.scrollIntoView({ behavior: "smooth", block: "nearest" });
    (entry ? $("#glossaryFormTarget") : $("#glossaryFormSource"))?.focus();
  }

  function closeGlossaryEditor() {
    glossaryEditToken += 1;
    const form = $("#glossaryEditor");
    if (form) form.hidden = true;
    glossaryEditingOrigin = null;
    showGlossaryFormError("");
  }

  async function saveGlossaryEntry(event) {
    event.preventDefault();
    if (glossarySaving) return;
    showGlossaryFormError("");
    const entry = {
      category: $("#glossaryFormCategory").value,
      from_code: $("#glossaryFormFrom").value,
      to_code: $("#glossaryFormTo").value,
      source: $("#glossaryFormSource").value.trim(),
      target: $("#glossaryFormTarget").value.trim(),
      note: $("#glossaryFormNote").value.trim(),
      enabled: true,
    };
    if (!entry.source) {
      showGlossaryFormError("请填写原文短语");
      $("#glossaryFormSource").focus();
      return;
    }
    if (!entry.target) {
      showGlossaryFormError("请填写目标译文");
      $("#glossaryFormTarget").focus();
      return;
    }
    if (entry.from_code === entry.to_code) {
      showGlossaryFormError("源语言与目标语言不能相同");
      return;
    }

    const editToken = glossaryEditToken;
    const payload = { entry };
    if (glossaryEditingOrigin) {
      payload.previous_key = glossaryEditingOrigin;
    }

    const saveBtn = $("#glossaryFormSave");
    glossarySaving = true;
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = "保存中…";
    }

    let result;
    try {
      // 单次原子请求完成新增/编辑/改键，避免客户端拆分为先增后删导致竞态误删
      result = await glossaryRequest("glossary_upsert", payload, { silentError: true });
    } finally {
      glossarySaving = false;
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = "保存词条";
      }
    }

    // 若请求期间用户已切换或关闭编辑器，不覆盖新表单状态
    if (editToken !== glossaryEditToken) {
      if (result?.ok) {
        showToast("术语词条已保存");
        await loadGlossaryEntries();
      }
      return;
    }

    if (!result?.ok) {
      showGlossaryFormError(result?.error || "保存失败，请检查词条内容");
      return;
    }

    closeGlossaryEditor();
    showToast("术语词条已保存");
    await loadGlossaryEntries();
  }

  async function deleteGlossaryEntry(entry) {
    const result = await glossaryRequest("glossary_delete", {
      from_code: entry.from_code,
      to_code: entry.to_code,
      source: entry.source,
    });
    if (result?.ok) {
      showToast("已删除自定义词条");
      await loadGlossaryEntries();
    }
  }

  async function runGlossaryPreview() {
    const input = $("#glossaryPreviewInput");
    const box = $("#glossaryPreviewResult");
    const badge = $("#glossaryPreviewBadge");
    const modeNote = $("#glossaryPreviewModeNote");
    const output = $("#glossaryPreviewOutput");
    const hitsWrap = $("#glossaryPreviewHits");
    if (!input || !box) return;

    const text = input.value.trim();
    if (!text) {
      showToast("请先输入需要测试的短语或句子");
      input.focus();
      return;
    }
    const fromCode = $("#glossaryPreviewFrom")?.value || "en";
    const toCode = $("#glossaryPreviewTo")?.value || "zh";
    const response = await glossaryRequest("glossary_preview", {
      text,
      from_code: fromCode,
      to_code: toCode,
    });
    if (!response?.ok || !response.result) return;

    const res = response.result;
    const hits = Array.isArray(res.hits) ? res.hits : [];
    box.hidden = false;

    if (glossarySnapshot && glossarySnapshot.enabled === false) {
      badge.className = "glossary-badge glossary-badge-none";
      badge.textContent = "总开关已暂停";
      modeNote.textContent = "术语库总开关已暂停，开启顶部「启用术语库」后才会匹配词条";
    } else if (res.exact_hit) {
      badge.className = "glossary-badge glossary-badge-exact";
      badge.textContent = "精确命中";
      modeNote.textContent = "整句直出译文 · 零翻译模型延迟";
    } else if (hits.length > 0) {
      badge.className = "glossary-badge glossary-badge-partial";
      badge.textContent = `句内命中 (${hits.length})`;
      modeNote.textContent = res.used_translator
        ? "已结合翻译引擎并保护术语"
        : "仅术语层预览（实际翻译时会先保护术语再由引擎补全其余部分）";
    } else {
      badge.className = "glossary-badge glossary-badge-none";
      badge.textContent = "未命中";
      modeNote.textContent = res.used_translator
        ? "由翻译引擎直接翻译"
        : "仅术语层预览 · 未匹配到当前启用分类的词条";
    }

    output.textContent = String(res.translated || "");
    hitsWrap.replaceChildren();
    for (const hit of hits) {
      const chip = document.createElement("span");
      chip.className = "glossary-hit-chip";
      const cat = GLOSSARY_CAT_LABELS[hit.category] || String(hit.category || "");
      const origin = hit.origin === "custom" ? "自定义" : "内置";
      chip.textContent = `${hit.source || ""} → ${hit.target || ""} · ${cat}/${origin}`;
      hitsWrap.append(chip);
    }
  }

  async function handleGlossaryExport() {
    const hasCustom = Number(glossarySnapshot?.custom_count || 0) > 0;
    const includeBuiltin = !hasCustom;
    const result = await glossaryRequest("glossary_export", {
      include_builtin: includeBuiltin,
    });
    if (!result?.ok || !result.payload) return;

    const jsonText = JSON.stringify(result.payload, null, 2);
    const blob = new Blob([jsonText], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = includeBuiltin ? "lingyi-glossary-builtin.json" : "lingyi-glossary-custom.json";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);

    const count = Array.isArray(result.payload.entries) ? result.payload.entries.length : 0;
    showToast(
      includeBuiltin
        ? `暂无自定义词条，已导出内置术语参考（${count} 条）`
        : `已导出自定义术语库（${count} 条）`
    );
  }

  async function handleGlossaryImportFile(event) {
    const input = event.target;
    const file = input?.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      let parsed;
      try {
        parsed = JSON.parse(text);
      } catch {
        showToast("导入失败：文件内容不是有效的 JSON");
        return;
      }
      const result = await glossaryRequest("glossary_import", {
        payload: parsed,
        replace_custom: false,
      });
      if (result?.ok && result.stats) {
        const { added = 0, updated = 0, skipped = 0 } = result.stats;
        showToast(`导入完成：新增 ${added} 条，更新 ${updated} 条，跳过 ${skipped} 条`);
        await loadGlossaryEntries();
      }
    } finally {
      input.value = "";
    }
  }

  function bindGlossaryControls() {
    const syncPreviewWithLiveDirection = () => {
      const nameToCode = { "中文": "zh", "英语": "en", "日语": "ja", "韩语": "ko", "俄语": "ru" };
      const fromCode = nameToCode[state?.otherLanguage] || "";
      const toCode = nameToCode[state?.mineLanguage] || "";
      if (fromCode && $("#glossaryPreviewFrom")) $("#glossaryPreviewFrom").value = fromCode;
      if (toCode && $("#glossaryPreviewTo") && toCode !== fromCode) {
        $("#glossaryPreviewTo").value = toCode;
      }
    };

    $$('[data-nav="glossary"]').forEach((button) => {
      button.addEventListener("click", () => {
        syncPreviewWithLiveDirection();
        loadGlossaryEntries();
      });
    });

    $("#glossaryEnabledSwitch")?.addEventListener("change", async (event) => {
      const enabled = event.target.checked;
      const result = await glossaryRequest("glossary_set_enabled", { enabled });
      if (result?.ok) {
        showToast(enabled ? "已启用游戏战术术语库" : "已暂停游戏战术术语库");
      } else {
        // 写入失败时立即按真实快照回滚开关状态
        glossarySnapshotKey = "";
        if (glossarySnapshot) {
          renderGlossarySnapshot(glossarySnapshot);
        } else {
          event.target.checked = !enabled;
        }
      }
    });

    $$("[data-glossary-active-cat]").forEach((checkbox) => {
      checkbox.addEventListener("change", async () => {
        const categories = $$("[data-glossary-active-cat]")
          .filter((item) => item.checked)
          .map((item) => item.dataset.glossaryActiveCat);
        const result = await glossaryRequest("glossary_set_categories", { categories });
        if (result?.ok) {
          showToast(categories.length ? "已更新生效术语分类" : "已停用全部术语分类");
        } else {
          // 写入失败时立即按真实快照回滚复选框状态
          glossarySnapshotKey = "";
          if (glossarySnapshot) {
            renderGlossarySnapshot(glossarySnapshot);
          }
        }
      });
    });

    $$("[data-glossary-cat]").forEach((button) => {
      button.addEventListener("click", () => {
        glossaryFilter.category = button.dataset.glossaryCat || "";
        $$("[data-glossary-cat]").forEach((item) =>
          item.setAttribute("aria-pressed", String(item === button))
        );
        loadGlossaryEntries();
      });
    });

    $("#glossaryFilterFrom")?.addEventListener("change", (event) => {
      glossaryFilter.from_code = event.target.value;
      loadGlossaryEntries();
    });
    $("#glossaryFilterTo")?.addEventListener("change", (event) => {
      glossaryFilter.to_code = event.target.value;
      loadGlossaryEntries();
    });
    $("#glossaryOnlyCustom")?.addEventListener("change", (event) => {
      glossaryFilter.include_builtin = !event.target.checked;
      loadGlossaryEntries();
    });
    $("#glossarySearch")?.addEventListener("input", (event) => {
      glossaryFilter.query = event.target.value.trim();
      window.clearTimeout(glossarySearchTimer);
      glossarySearchTimer = window.setTimeout(() => loadGlossaryEntries(), 220);
    });

    $("#glossaryAddBtn")?.addEventListener("click", () => openGlossaryEditor(null));
    $("#glossaryFormCancel")?.addEventListener("click", closeGlossaryEditor);
    $("#glossaryEditor")?.addEventListener("submit", saveGlossaryEntry);

    $("#glossaryPreviewBtn")?.addEventListener("click", runGlossaryPreview);
    $("#glossaryPreviewInput")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        runGlossaryPreview();
      }
    });

    $("#glossaryExportBtn")?.addEventListener("click", handleGlossaryExport);
    $("#glossaryImportBtn")?.addEventListener("click", () => {
      $("#glossaryImportFile")?.click();
    });
    $("#glossaryImportFile")?.addEventListener("change", handleGlossaryImportFile);
  }

  function bindControls() {
    $("#startSession").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      if (!state?.running) command("start");
      else command("set_paused", { paused: !state.paused });
    }, true);
    $("#stopSession").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      command("stop");
    }, true);
    $("#myLanguage").addEventListener("change", (event) =>
      command("set_language", { target: "mine", value: event.target.value })
    );
    $("#otherLanguage").addEventListener("change", (event) =>
      command("set_language", { target: "other", value: event.target.value })
    );
    $("#swapLanguages").addEventListener("click", async (event) => {
      event.stopImmediatePropagation();
      if (!state) return;
      const prevMine = state.mineLanguage;
      const prevOther = state.otherLanguage;
      await command("set_language", { target: "mine", value: prevOther });
      await command("set_language", { target: "other", value: prevMine });
    }, true);
    $$("[data-direction]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.stopImmediatePropagation();
        command("set_direction", { mode: button.dataset.direction });
      }, true);
    });
    $("#opponentSwitch").addEventListener("change", (event) => {
      event.stopImmediatePropagation();
      command("set_opponent_enabled", { value: event.target.checked });
    }, true);
    $("#mineSwitch").addEventListener("change", (event) => {
      event.stopImmediatePropagation();
      command("set_self_tts", { value: event.target.checked });
    }, true);
    $("#subtitleSwitch").addEventListener("change", (event) => {
      event.stopImmediatePropagation();
      command("set_overlay", { value: event.target.checked });
    }, true);
    $$(".source-choice button").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.stopImmediatePropagation();
        if (button.dataset.source === "system") {
          command("set_source_mode", { mode: "system" });
        } else {
          openAppPicker();
        }
      }, true);
    });

    $("#captureKey").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      capturingKey = true;
      $("#pttKey").textContent = "请按键";
      showToast("请按下一个说话键，按 Esc 取消");
    }, true);
    window.addEventListener("keydown", (event) => {
      if (!capturingKey) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      capturingKey = false;
      if (event.code === "Escape") {
        $("#pttKey").textContent = state?.pttKey || "未设置";
        showToast("已保留原说话按键");
        return;
      }
      command("set_ptt_key", { code: event.code, key: event.key });
    }, true);
    $("#micTest").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      command("toggle_mic_test");
    }, true);
    $("#testVoice").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      command("test_virtual_output");
    }, true);
    $("#previewSubtitles").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      command("preview_overlay");
    }, true);
    $$("[data-preview]").forEach((button) =>
      button.addEventListener("click", (event) => {
        event.stopImmediatePropagation();
        command("preview_overlay");
      }, true)
    );

    $("#applyVoice").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      const vid = $("#voiceGrid .voice-card.is-selected")?.dataset.voiceId || state?.voice?.pendingId || "";
      if (currentVoiceFilter === "multi") {
        command("apply_voice", { id: vid, languages: ["ja", "ko", "ru"] });
      } else {
        command("apply_voice", { id: vid, language: currentVoiceFilter });
      }
    }, true);
    $("#previewCurrentVoice").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      const vid = $("#voiceGrid .voice-card.is-selected")?.dataset.voiceId || state?.voice?.pendingId || "";
      command("preview_voice", {
        id: vid,
        language: currentVoiceFilter === "multi" ? "ja" : currentVoiceFilter,
      });
    }, true);
    $$("[data-filter]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.stopImmediatePropagation();
        currentVoiceFilter = button.dataset.filter;
        $$("[data-filter]").forEach((item) =>
          item.setAttribute("aria-pressed", String(item === button))
        );
        renderVoices(state || { voice: {} });
      }, true);
    });

    $("#deviceDialog").addEventListener("click", (event) => {
      const option = event.target.closest(".device-option");
      if (!option) return;
      deviceCandidate = option.dataset.device || "";
      $$(".device-option", $("#deviceDialog")).forEach((item) =>
        item.setAttribute("aria-pressed", String(item === option))
      );
    });
    $("#useDevice").addEventListener("click", (event) => {
      event.stopImmediatePropagation();
      if (deviceCandidate) command("set_mic_device", { value: deviceCandidate });
      $("#deviceDialog").close();
    }, true);

    $("#openSettings").addEventListener("click", () => {
      if (state) buildSettings(state);
    }, true);
    $("#openAudioSettings").addEventListener("click", () => {
      if (!state) return;
      buildSettings(state);
      switchRuntimeTab("audio");
      $("#settingsDialog").showModal();
    }, true);

    bindGlossaryControls();
  }

  function resolveApi() {
    const parameters = new URLSearchParams(location.hash.replace(/^#/, ""));
    const base = parameters.get("api")?.replace(/\/$/, "");
    if (base) {
      return {
        get_state: () => fetch(`${base}/app/state`).then((response) => response.json()),
        command: (action, payload, wait) =>
          fetch(`${base}/app/command`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, payload, wait }),
          }).then((response) => response.json()),
      };
    }
    return window.pywebview?.api || null;
  }

  async function start() {
    api = resolveApi();
    if (!api) return false;
    ensureRuntimeDialogs();
    installRuntimeControls();
    bindControls();
    await refresh(true);
    window.setInterval(() => refresh(false), 180);
    return true;
  }

  let bootStarted = false;
  async function boot() {
    if (bootStarted || !resolveApi()) return;
    bootStarted = true;
    await start();
  }

  window.addEventListener("pywebviewready", boot);
  document.body.dataset.bridgeScript = "loaded";
  window.setInterval(boot, 100);
  boot();
})();
