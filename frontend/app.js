(() => {
  const $ = (selector) => document.querySelector(selector);
  const api = () => window.pywebview?.api;
  const state = { platform: "", values: {}, dirty: false, voices: {}, update: null, toastTimer: 0, captureTimer: 0, sounds: true, soundVolume: .5, initializing: false };
  const camel = name => name.replace(/_([a-z])/g, (_, letter) => letter.toUpperCase());
  function callApi(name, ...args) {
    const bridge = api(); const method = bridge?.[name] || bridge?.[camel(name)];
    if (typeof method !== "function") throw new Error(`Метод приложения недоступен: ${camel(name)}`);
    return method.apply(bridge, args);
  }
  const uiSounds = {
    tap: new Audio("sounds/m4dash-click-1.mp3"), toggle: new Audio("sounds/m4dash-click-2.mp3"), last: 0,
    play(kind = "tap") { if (!state.sounds || state.soundVolume <= 0 || performance.now() - this.last < 55) return; this.last = performance.now(); try { const audio = this[kind] || this.tap; audio.pause(); audio.currentTime = 0; audio.volume = .3 * state.soundVolume; void audio.play().catch(() => {}); } catch {} }
  };
  const labels = { Windows: "Windows", Darwin: "macOS", Linux: "Ubuntu GNOME" };
  const engineLabels = { piper: "Локальная модель Piper", edge: "Облачный голос Edge TTS", windows: "Голос Windows", macos: "Встроенный голос macOS" };
  const showToast = (message, error = false) => {
    const node = $("#toast"); node.textContent = message; node.classList.toggle("error", error); node.classList.add("show");
    clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => node.classList.remove("show"), 3600);
  };
  const effectiveTheme = (mode) => mode === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : mode;
  function setTheme(mode) {
    const shell = $(".shell"); shell.dataset.theme = mode;
    $(".atmosphere").dataset.theme = mode;
    document.documentElement.style.colorScheme = effectiveTheme(mode);
    document.querySelectorAll("#theme-options button").forEach(button => button.classList.toggle("selected", button.dataset.value === mode));
    callApi("set_native_theme", effectiveTheme(mode), getAccent());
  }
  const getAccent = () => $("#custom-accent").value || "#FF8A00";
  function setAccent(hex, play = false) {
    if (!/^#[\da-f]{6}$/i.test(hex)) hex = "#FF8A00";
    $("#custom-accent").value = hex;
    const [r,g,b] = hex.slice(1).match(/../g).map(value => parseInt(value,16));
    const root = document.documentElement;
    root.style.setProperty("--accent", hex); root.style.setProperty("--accent-rgb", `${r},${g},${b}`);
    root.style.setProperty("--accent-bright", `color-mix(in srgb, ${hex} 68%, white)`);
    root.style.setProperty("--accent-soft", `rgba(${r},${g},${b},.12)`); root.style.setProperty("--accent-border", `rgba(${r},${g},${b},.36)`);
    root.style.setProperty("--on-accent", (r*.299+g*.587+b*.114)>165 ? "#191a22" : "#ffffff");
    document.querySelectorAll("#accent-options button").forEach(button => button.classList.toggle("selected", button.dataset.color?.toLowerCase() === hex.toLowerCase()));
    callApi("set_native_theme", effectiveTheme($(".shell").dataset.theme), hex);
    if (play) uiSounds.play("toggle");
  }
  function setToggle(id, value) { const node = $(id); node.setAttribute("aria-checked", String(Boolean(value))); }
  function markDirty() { state.dirty = true; $("#save-bar").hidden = false; }
  function populateEngine(engine) {
    const choices = state.engineOptions || ["piper", "edge"];
    const select = $("#engine"); select.replaceChildren(...choices.map(value => new Option(engineLabels[value] || value, value)));
    select.value = choices.includes(engine) ? engine : choices[0];
    $("#volume-row").hidden = state.platform !== "Windows";
    $("#controls").querySelector("#suppress").closest(".setting-row").hidden = state.platform !== "Windows";
    $("#voice-label").textContent = select.value === "macos" ? "Голос macOS" : "Голос";
    $("#cloud-note").hidden = select.value !== "edge";
  }
  async function loadVoices() {
    const engine = $("#engine").value; $("#voice-select").disabled = true;
    try {
      const result = await callApi("get_voices", engine);
      state.voices[engine] = result || {};
      const select = $("#voice-select"); const options = Object.entries(result || {});
      select.replaceChildren(...options.map(([label, value]) => new Option(label, value)));
      const key = engine === "macos" ? "MACOS_TTS_VOICE" : engine === "edge" ? "EDGE_TTS_VOICE" : engine === "windows" ? "WINDOWS_TTS_VOICE" : "PIPER_MODEL";
      const current = state.values[key] || "";
      select.value = options.some(([, value]) => value === current) ? current : (options[0]?.[1] ?? "");
      if (!options.length) select.add(new Option(engine === "piper" ? "Модель пока не найдена" : "Нет доступных голосов", ""));
      $("#voice-help").textContent = engine === "piper" ? "Доступные локальные модели" : engine === "edge" ? "Русские голоса Edge TTS" : "Голоса, установленные в системе";
    } catch (error) { showToast(error?.message || "Не удалось загрузить список голосов", true); }
    finally { $("#voice-select").disabled = false; }
  }
  function collect() {
    return {
      theme: document.querySelector("#theme-options .selected")?.dataset.value || "system",
      accent: getAccent(), sounds: state.sounds, sound_volume: state.soundVolume,
      engine: $("#engine").value, voice: $("#voice-select").value,
      speed: Number($("#speed").value), volume: Number($("#volume").value),
      hotkey: $("#hotkey").dataset.value || $("#hotkey").textContent,
      suppress: $("#suppress").getAttribute("aria-checked") === "true",
      autostart: $("#autostart").getAttribute("aria-checked") === "true",
    };
  }
  async function initialize() {
    if ($("#hotkey").dataset.capturing === "true") stopHotkeyCapture();
    if (!api()) { $("#runtime-status").textContent = "Не удалось подключить интерфейс приложения"; showToast("Открой настройки из приложения M4Speech", true); return; }
    try {
      const data = await callApi("get_state");
      state.platform = data.platform; state.values = data.settings || {}; state.engineOptions = data.engine_options || ["piper", "edge"];
      const values = state.values;
      $("#platform-label").textContent = labels[state.platform] || state.platform;
      $("#version-label").textContent = `v${data.version}`; $("#current-version").textContent = data.version;
      $("#runtime-status").textContent = data.status || "Приложение готово";
      $("#test-voice").hidden = !data.capabilities?.test_voice;
      $("#platform-note").textContent = data.capabilities?.self_update ? "Windows: обновление безопасно заменит приложение после подтверждения." : "Для установки обновления откроется страница релиза.";
      populateEngine(values.TTS_ENGINE || (state.platform === "Darwin" ? "macos" : "piper"));
      setTheme((values.APP_THEME || "system").toLowerCase());
      setAccent(values.UI_ACCENT || "#FF8A00");
      state.sounds = values.UI_SOUNDS !== "false"; state.soundVolume = Math.max(0,Math.min(1,Number(values.UI_SOUND_VOLUME ?? .5)));
      $("#sound-toggle").setAttribute("aria-checked", String(state.sounds)); $("#sound-toggle").setAttribute("aria-label", state.sounds ? "Выключить звуковые эффекты" : "Включить звуковые эффекты");
      $("#sound-volume").value = state.soundVolume; $("#sound-volume-value").value = `${Math.round(state.soundVolume*100)}%`;
      $("#speed").value = Math.max(.5, Math.min(2.5, Number(values.MPV_PLAYBACK_SPEED || 1.35)));
      $("#volume").value = Math.round(Number(values.PIPER_VOLUME || 1) * 100);
      $("#speed-value").value = `${Number($("#speed").value).toFixed(2).replace(".", ",")}×`;
      $("#volume-value").value = `${$("#volume").value}%`;
      const defaultHotkey = state.platform === "Windows" ? "alt+esc" : state.platform === "Darwin" ? "cmd+esc" : "super+escape";
      $("#hotkey").dataset.value = values.HOTKEY || defaultHotkey; $("#hotkey").textContent = formatHotkey($("#hotkey").dataset.value);
      setToggle("#suppress", values.HOTKEY_SUPPRESS !== "false"); setToggle("#autostart", data.autostart);
      await loadVoices();
      state.dirty = false;
      $("#runtime-status").textContent = data.startup_warning || data.status || "Настройки загружены";
    } catch (error) { $("#runtime-status").textContent = "Ошибка загрузки настроек"; showToast(error?.message || String(error), true); }
  }
  function formatHotkey(raw) { return String(raw || "alt+esc").split("+").map(part => ({alt:"Alt",ctrl:"Ctrl",shift:"Shift",super:"Win",cmd:"⌘",escape:"Esc",esc:"Esc"}[part.toLowerCase()] || part.toUpperCase())).join(" + "); }
  async function applySettings() {
    const values = collect(); $("#apply").disabled = true;
    try {
      const result = await callApi("apply_settings", values);
      if (result?.error) throw new Error(result.error);
      state.dirty = false; $("#save-bar").hidden = true; state.values = result?.settings || state.values;
      const restart = Boolean(result?.restart_required);
      showToast(restart ? "Сохранено — перезапусти M4Speech для применения хоткея" : "Настройки применены");
      $("#runtime-status").textContent = restart ? "Сохранено; новый хоткей применится после перезапуска" : "Настройки сохранены";
    } catch (error) { showToast(error?.message || "Не удалось сохранить настройки", true); $("#runtime-status").textContent = "Не удалось применить настройки"; }
    finally { $("#apply").disabled = false; }
  }
  function captureHotkey() {
    const button = $("#hotkey"); button.dataset.capturing = "true"; button.textContent = "Нажми сочетание…"; $("#capture-hint").textContent = "Нажми клавиши одновременно · Esc — отмена"; button.focus();
    if (state.platform === "Windows") {
      $("#capture-hint").textContent = "Подключаю системный захват клавиш…";
      callApi("set_hotkey_capture", true).then(() => {
        if (button.dataset.capturing !== "true") return;
        $("#capture-hint").textContent = "Нажми сочетание одновременно · Esc — отмена";
        void pollNativeHotkeyCapture();
      }).catch(error => {
        showToast(error?.message || "Не удалось подключить системный захват клавиш", true);
        stopHotkeyCapture();
      });
    } else {
      callApi("set_hotkey_capture", true).catch(error => showToast(error?.message || "Не удалось временно отключить текущий хоткей", true));
    }
    clearTimeout(state.captureTimer); state.captureTimer = setTimeout(stopHotkeyCapture, 30000);
  }
  async function pollNativeHotkeyCapture() {
    const button = $("#hotkey");
    while (button.dataset.capturing === "true") {
      try {
        const hotkey = await callApi("get_hotkey_capture");
        if (hotkey) {
          button.dataset.value = hotkey; stopHotkeyCapture();
          $("#capture-hint").textContent = "Новое сочетание"; markDirty(); return;
        }
      } catch (error) {
        showToast(error?.message || "Не удалось получить сочетание клавиш", true);
        stopHotkeyCapture(); return;
      }
      await new Promise(resolve => setTimeout(resolve, 70));
    }
  }
  function stopHotkeyCapture() {
    const button = $("#hotkey"); if (button.dataset.capturing !== "true") return;
    button.dataset.capturing = "false"; button.textContent = formatHotkey(button.dataset.value);
    $("#capture-hint").textContent = "Нажми, чтобы изменить"; clearTimeout(state.captureTimer);
    callApi("set_hotkey_capture", false).catch(() => {});
  }
  window.addEventListener("keydown", event => {
    const button = $("#hotkey"); if (button.dataset.capturing !== "true") return;
    event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
    if (event.repeat) return;
    if (event.key === "Escape" && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) { stopHotkeyCapture(); return; }
    if (state.platform === "Windows") return;
    const parts = []; if (event.ctrlKey) parts.push("ctrl"); if (event.altKey) parts.push("alt"); if (event.shiftKey) parts.push("shift"); if (event.metaKey) parts.push(state.platform === "Darwin" ? "cmd" : "super");
    const key = event.key.toLowerCase(); if (["control","alt","shift","meta"].includes(key) || event.key === "Escape") return;
    const physical = event.code?.startsWith("Key") ? event.code.slice(3).toLowerCase() : event.code?.startsWith("Digit") ? event.code.slice(5) : "";
    const normalized = ({escape:"esc",arrowup:"up",arrowdown:"down",arrowleft:"left",arrowright:"right", ":":"semicolon", " ":"space"})[key] || key;
    parts.push(physical || normalized);
    if (parts.length < 2) { $("#capture-hint").textContent = "Добавь клавишу-модификатор"; return; }
    button.dataset.value = parts.join("+"); stopHotkeyCapture(); $("#capture-hint").textContent = "Новое сочетание"; markDirty();
  }, true);
  $("#theme-options").addEventListener("click", event => { const button = event.target.closest("button[data-value]"); if (!button) return; $("#theme-options").querySelectorAll("button").forEach(node => node.classList.toggle("selected", node === button)); setTheme(button.dataset.value); markDirty(); });
  $("#accent-options").addEventListener("click", event => { const button = event.target.closest("button[data-color]"); if (!button) return; setAccent(button.dataset.color, true); markDirty(); });
  $("#custom-accent").addEventListener("input", event => { setAccent(event.target.value, true); markDirty(); });
  $("#sound-toggle").addEventListener("click", event => { state.sounds = !state.sounds; const node = event.currentTarget; node.setAttribute("aria-checked", String(state.sounds)); node.setAttribute("aria-label", state.sounds ? "Выключить звуковые эффекты" : "Включить звуковые эффекты"); if (state.sounds) uiSounds.play("toggle"); markDirty(); });
  $("#sound-volume").addEventListener("input", event => { state.soundVolume = Number(event.target.value); $("#sound-volume-value").value = `${Math.round(state.soundVolume*100)}%`; markDirty(); });
  $("#engine").addEventListener("change", async () => { populateEngine($("#engine").value); await loadVoices(); markDirty(); });
  $("#voice-select").addEventListener("change", markDirty);
  $("#speed").addEventListener("input", event => { $("#speed-value").value = `${Number(event.target.value).toFixed(2).replace(".", ",")}×`; markDirty(); });
  $("#volume").addEventListener("input", event => { $("#volume-value").value = `${event.target.value}%`; markDirty(); });
  ["#suppress", "#autostart"].forEach(selector => $(selector).addEventListener("click", event => { const node = event.currentTarget; setToggle(selector, node.getAttribute("aria-checked") !== "true"); markDirty(); }));
  $("#hotkey").addEventListener("click", captureHotkey);
  window.addEventListener("beforeunload", () => { if ($("#hotkey").dataset.capturing === "true") callApi("set_hotkey_capture", false); });
  $("#apply").addEventListener("click", applySettings);
  $("#discard").addEventListener("click", initialize);
  $("#test-voice").addEventListener("click", async () => { await applySettings(); $("#runtime-status").textContent = "Проверяю выбранный голос…"; try { const result = await callApi("test_voice"); showToast(result.message, !result.ok); $("#runtime-status").textContent = result.message; } catch (error) { showToast(error?.message || "Ошибка теста голоса", true); } });
  document.querySelectorAll(".nav-link").forEach(link => link.addEventListener("click", () => { document.querySelectorAll(".nav-link").forEach(item => item.classList.toggle("active", item === link)); document.getElementById(link.dataset.target)?.scrollIntoView({behavior:"smooth",block:"start"}); }));
  $("#check-updates").addEventListener("click", async () => {
    const button = $("#check-updates"); button.disabled = true; $("#update-status").textContent = "Проверяю GitHub Releases…";
    try {
      const result = await callApi("check_updates"); state.update = result;
      if (result.available) { $("#update-status").textContent = `Доступна версия ${result.latest}`; $("#dialog-title").textContent = `M4Speech ${result.latest}`; const size = result.size ? ` Файл около ${Math.max(1,Math.round(result.size/1048576))} МБ.` : ""; $("#dialog-copy").textContent = result.can_install ? `Сейчас установлена версия ${result.current}.${size} Приложение перезапустится после проверки файла.` : `Сейчас установлена версия ${result.current}.${size} Откроется страница выпуска.`; $("#confirm-update").textContent = result.can_install ? "Загрузить и установить" : "Открыть релиз"; $("#update-dialog").showModal(); }
      else { $("#update-status").textContent = `Установлена последняя версия (${result.current})`; showToast("Обновлений пока нет"); }
    } catch (error) { $("#update-status").textContent = "Проверка не удалась"; showToast(error?.message || "Не удалось проверить обновления", true); }
    finally { button.disabled = false; }
  });
  $("#update-dialog").addEventListener("close", async () => {
    if ($("#update-dialog").returnValue !== "confirm" || !state.update) return;
    if (!state.update.can_install) { await callApi("open_release", state.update.url); return; }
    $("#update-dialog").close(); $("#update-progress-wrap").hidden = false; $("#check-updates").disabled = true; $("#update-status").textContent = "Загрузка и проверка обновления…";
    try { await callApi("start_update"); let done = false; while (!done) { await new Promise(resolve => setTimeout(resolve, 500)); const progress = await callApi("update_status"); $("#update-progress").style.width = `${progress.percent || 0}%`; $("#update-progress-number").textContent = `${progress.percent || 0}%`; $("#update-progress-label").textContent = progress.message || "Загрузка обновления…"; done = Boolean(progress.done); if (progress.error) throw new Error(progress.error); } $("#update-status").textContent = "Перезапуск M4Speech…"; await callApi("close_for_update"); }
    catch (error) { $("#update-status").textContent = "Обновление не установлено"; $("#check-updates").disabled = false; showToast(error?.message || "Не удалось установить обновление", true); }
  });
  document.addEventListener("click", event => { const button = event.target.closest("button"); if (!button || button.disabled || button.id === "sound-toggle") return; uiSounds.play(button.classList.contains("toggle") ? "toggle" : "tap"); }, true);
  function initializeWhenBridgeReady() {
    const bridge = api();
    if (typeof bridge?.get_state !== "function" && typeof bridge?.getState !== "function") {
      // WebView2 can expose the pywebview utility object before its Python
      // method list arrives. Register the app's public API as a safe fallback.
      const createApi = window.pywebview?._createApi;
      if (typeof createApi === "function") createApi([
        { func: "get_state", params: [] },
        { func: "get_voices", params: ["engine"] },
        { func: "set_native_theme", params: ["theme", "accent"] },
        { func: "set_hotkey_capture", params: ["enabled"] },
        { func: "get_hotkey_capture", params: [] },
        { func: "apply_settings", params: ["values"] },
        { func: "test_voice", params: [] },
        { func: "check_updates", params: [] },
        { func: "open_release", params: ["url"] },
        { func: "start_update", params: [] },
        { func: "update_status", params: [] },
        { func: "close_for_update", params: [] },
      ]);
    }
    if (typeof bridge?.get_state !== "function" && typeof bridge?.getState !== "function") return false;
    if (!state.initializing) {
      state.initializing = true;
      void initialize();
    }
    return true;
  }
  async function waitForBridge() {
    if (initializeWhenBridgeReady()) return;
    // The event may have fired before this script starts. Keep polling as the
    // source of truth, and use pywebviewready only to wake the loop promptly.
    let bridgeEventSeen = false;
    const readyEvent = new Promise(resolve => window.addEventListener("pywebviewready", () => {
      bridgeEventSeen = true;
      resolve();
    }, { once: true }));
    for (let attempt = 0; attempt < 300; attempt += 1) {
      if (initializeWhenBridgeReady()) return;
      const poll = new Promise(resolve => setTimeout(resolve, 50));
      if (bridgeEventSeen) await poll;
      else await Promise.race([readyEvent, poll]);
    }
    $("#runtime-status").textContent = "Интерфейс приложения не подключился";
    showToast("Не удалось подключить интерфейс приложения", true);
  }
  void waitForBridge();
})();
