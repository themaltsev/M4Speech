(() => {
  const $ = (selector) => document.querySelector(selector);
  const startupShownAt = performance.now();
  let startupHideTimer = 0;
  const api = () => window.pywebview?.api;
  const state = { platform: "", values: {}, dirty: false, voices: {}, update: null, toastTimer: 0, captureTimer: 0, logsTimer: 0, sounds: true, soundVolume: .5, playbackCueVolume: 1, initializing: false, voiceTestBusy: false, orbPreviewPolling: false };
  const camel = name => name.replace(/_([a-z])/g, (_, letter) => letter.toUpperCase());
  function callApi(name, ...args) {
    const bridge = api(); const method = bridge?.[name] || bridge?.[camel(name)];
    if (typeof method !== "function") throw new Error(`Метод приложения недоступен: ${camel(name)}`);
    return method.apply(bridge, args);
  }
  // Match M4Dash's header sound catalog, gain and playback rates.
  const uiSounds = {
    samples: {
      tap: ["m4dash-click-1.mp3", .30, .96], toggle: ["m4dash-click-2.mp3", .30, .96],
      theme: ["low-battery-np.mp3", .34, 1], accent: ["charging-np.mp3", .32, 1],
      enabled: ["trusted-np.mp3", .34, 1]
    },
    elements: new Map(), active: null, last: -Infinity, lastKind: "",
    stop() { if (this.active) { this.active.pause(); this.active = null; } },
    play(kind = "tap") {
      const now = performance.now();
      if (!state.sounds || state.soundVolume <= 0 || (this.lastKind === kind && now - this.last < 55)) return;
      this.last = now; this.lastKind = kind;
      try {
        this.stop();
        const [file, gain, rate] = this.samples[kind] || this.samples.tap;
        if (!this.elements.has(kind)) {
          const audio = new Audio("sounds/" + file); audio.preload = "auto";
          this.elements.set(kind, audio);
        }
        const audio = this.elements.get(kind);
        audio.currentTime = 0; audio.volume = gain * state.soundVolume;
        audio.playbackRate = rate; this.active = audio;
        void audio.play().catch(() => {});
      } catch {}
    }
  };
  const labels = { Windows: "Windows", Darwin: "macOS", Linux: "Ubuntu GNOME" };
  const engineLabels = { piper: "Локальная модель Piper", edge: "Облачный голос Edge TTS", windows: "Голос Windows", macos: "Встроенный голос macOS" };
  const showToast = (message, error = false) => {
    const node = $("#toast"); $("#toast-message").textContent = message;
    node.classList.toggle("error", error); node.classList.toggle("success", !error); node.classList.add("show");
    clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => node.classList.remove("show"), 3600);
  };
  $("#toast-close").addEventListener("click", () => { clearTimeout(state.toastTimer); $("#toast").classList.remove("show"); });
  const customSelects = new WeakMap();
  let customSelectId = 0;
  function enhanceSelect(select) {
    const wrapper = document.createElement("div"); wrapper.className = "m4-select-control";
    select.before(wrapper); wrapper.append(select); select.classList.add("m4-select-native"); select.tabIndex = -1; select.setAttribute("aria-hidden", "true");
    const button = document.createElement("button"); button.type = "button"; button.className = "m4-select";
    button.setAttribute("role", "combobox"); button.setAttribute("aria-haspopup", "listbox"); button.setAttribute("aria-expanded", "false");
    const label = document.createElement("span");
    const chevron = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    chevron.setAttribute("width", "14"); chevron.setAttribute("height", "14"); chevron.setAttribute("viewBox", "0 0 16 16"); chevron.setAttribute("fill", "none"); chevron.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", "m4 6 4 4 4-4"); path.setAttribute("stroke", "currentColor"); path.setAttribute("stroke-width", "1.6"); path.setAttribute("stroke-linecap", "round"); path.setAttribute("stroke-linejoin", "round");
    chevron.append(path); button.append(label, chevron); wrapper.append(button);
    const id = `m4-select-${++customSelectId}`;
    let menu = null, active = -1, search = "", searchTime = 0;
    const options = () => [...select.options];
    const sync = () => {
      const selected = select.selectedOptions[0]; label.textContent = selected?.textContent || "";
      button.disabled = select.disabled; button.setAttribute("aria-label", `${select.getAttribute("aria-label") || "Выбор"}: ${label.textContent}`);
      if (menu) renderOptions();
      if (select.disabled || !options().length) close();
    };
    const scrollActive = () => {
      if (!menu) return;
      const item = menu.querySelector('[data-active="true"]');
      if (!item) return;
      const outer = menu.getBoundingClientRect(), inner = item.getBoundingClientRect();
      if (inner.top < outer.top) menu.scrollTop += inner.top - outer.top - 4;
      else if (inner.bottom > outer.bottom) menu.scrollTop += inner.bottom - outer.bottom + 4;
    };
    const updateActive = () => {
      if (!menu) return;
      [...menu.children].forEach((item, index) => {
        item.dataset.active = String(index === active);
        if (index === active) button.setAttribute("aria-activedescendant", `${id}-${index}`);
      });
      if (active < 0) button.removeAttribute("aria-activedescendant");
      scrollActive();
    };
    const position = () => {
      if (!menu) return;
      const rect = button.getBoundingClientRect(), viewport = window.visualViewport;
      const vw = viewport?.width ?? innerWidth, vh = viewport?.height ?? innerHeight;
      const vx = viewport?.offsetLeft ?? 0, vy = viewport?.offsetTop ?? 0;
      const width = Math.min(Math.max(rect.width, 192), Math.max(100, vw - 16));
      const below = vy + vh - rect.bottom - 14, above = rect.top - vy - 14;
      const up = below < Math.min(260, options().length * 38 + 12) && above > below;
      const height = Math.max(48, Math.min(300, up ? above : below));
      const style = getComputedStyle(button);
      for (const name of ["--text", "--secondary", "--surface", "--control", "--border", "--accent", "--accent-rgb", "--accent-soft", "--accent-border", "--shadow", "--surface-edge"])
        menu.style.setProperty(name, style.getPropertyValue(name));
      menu.style.width = `${width}px`; menu.style.left = `${Math.max(vx + 8, Math.min(rect.left, vx + vw - width - 8))}px`;
      menu.style.maxHeight = `${height}px`;
      menu.style.top = up ? "auto" : `${rect.bottom + 6}px`; menu.style.bottom = up ? `${innerHeight - rect.top + 6}px` : "auto";
    };
    const outside = event => { if (!button.contains(event.target) && !menu?.contains(event.target)) close(); };
    const onScroll = event => { if (!(event.target instanceof Node) || !menu?.contains(event.target)) close(); };
    function renderOptions() {
      if (!menu) return;
      menu.replaceChildren(...options().map((option, index) => {
        const item = document.createElement("div"); item.id = `${id}-${index}`; item.className = "m4-select-option";
        item.setAttribute("role", "option"); item.setAttribute("aria-selected", String(option.value === select.value));
        item.setAttribute("aria-disabled", String(option.disabled)); item.dataset.active = String(index === active);
        const text = document.createElement("span"); text.textContent = option.textContent; item.append(text);
        if (option.value === select.value) {
          const check = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          check.setAttribute("width", "15"); check.setAttribute("height", "15"); check.setAttribute("viewBox", "0 0 16 16"); check.setAttribute("fill", "none"); check.setAttribute("aria-hidden", "true");
          const mark = document.createElementNS("http://www.w3.org/2000/svg", "path");
          mark.setAttribute("d", "m3 8 3 3 7-7"); mark.setAttribute("stroke", "currentColor"); mark.setAttribute("stroke-width", "1.7"); mark.setAttribute("stroke-linecap", "round"); mark.setAttribute("stroke-linejoin", "round"); check.append(mark); item.append(check);
        }
        item.addEventListener("pointermove", () => { if (active !== index) { active = index; updateActive(); } });
        item.addEventListener("pointerdown", event => event.preventDefault());
        item.addEventListener("click", () => choose(index));
        return item;
      }));
      position(); updateActive();
    }
    function close() {
      if (!menu) return;
      menu.remove(); menu = null; search = ""; button.classList.remove("m4-select--open");
      button.setAttribute("aria-expanded", "false"); button.removeAttribute("aria-controls"); button.removeAttribute("aria-activedescendant");
      document.removeEventListener("pointerdown", outside, true); document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close); window.visualViewport?.removeEventListener("resize", close);
    }
    function show() {
      const list = options(); if (select.disabled || !list.length || menu) return;
      active = Math.max(0, list.findIndex(option => option.value === select.value));
      menu = document.createElement("div"); menu.id = id; menu.className = "m4-select-menu"; menu.setAttribute("role", "listbox");
      menu.setAttribute("aria-label", select.getAttribute("aria-label") || "Выбор"); document.body.append(menu);
      button.classList.add("m4-select--open"); button.setAttribute("aria-expanded", "true"); button.setAttribute("aria-controls", id);
      renderOptions(); document.addEventListener("pointerdown", outside, true); document.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", close); window.visualViewport?.addEventListener("resize", close);
    }
    function choose(index) {
      const option = options()[index]; if (!option || option.disabled || select.disabled) { close(); return; }
      select.value = option.value; sync(); close(); select.dispatchEvent(new Event("change", { bubbles: true }));
      uiSounds.play("toggle"); button.focus({ preventScroll: true });
    }
    button.addEventListener("click", () => menu ? close() : show());
    button.addEventListener("keydown", event => {
      const list = options(); if (select.disabled || !list.length) return;
      if (event.key === "Escape" && menu) { event.preventDefault(); event.stopPropagation(); close(); return; }
      if (event.key === "Tab") { close(); return; }
      if (["ArrowDown", "ArrowUp", "Home", "End", "Enter", " "].includes(event.key)) {
        event.preventDefault();
        if (!menu) { show(); if (event.key === "Home") active = 0; if (event.key === "End") active = list.length - 1; updateActive(); return; }
        if (event.key === "Enter" || event.key === " ") { choose(active); return; }
        active = event.key === "Home" ? 0 : event.key === "End" ? list.length - 1 : Math.max(0, Math.min(list.length - 1, active + (event.key === "ArrowDown" ? 1 : -1)));
        updateActive(); return;
      }
      if (event.key.length === 1 && !event.ctrlKey && !event.altKey && !event.metaKey) {
        if (!menu) show(); if (!menu) return; event.preventDefault();
        const now = Date.now(); search = (now - searchTime > 650 ? "" : search) + event.key.toLocaleLowerCase(); searchTime = now;
        const index = list.findIndex(option => option.textContent.toLocaleLowerCase().startsWith(search));
        if (index >= 0) { active = index; updateActive(); }
      }
    });
    select.addEventListener("change", sync); sync();
    customSelects.set(select, { sync });
  }
  function syncCustomSelect(select) { customSelects.get(select)?.sync(); }
  enhanceSelect($("#engine"));
  enhanceSelect($("#voice-select"));
  const effectiveTheme = (mode) => mode === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : mode;
  function setTheme(mode) {
    const shell = $(".shell"); shell.dataset.theme = mode;
    document.documentElement.dataset.theme = mode;
    $(".atmosphere").dataset.theme = mode;
    document.documentElement.style.colorScheme = effectiveTheme(mode);
    document.querySelectorAll("#theme-options button").forEach(button => button.classList.toggle("selected", button.dataset.value === mode));
    $("#theme-toggle .theme-morph").dataset.active = String(effectiveTheme(mode) === "dark");
    $("#theme-toggle").setAttribute("aria-label", mode === "light" ? "Включить тёмную тему" : "Включить светлую тему");
    if (state.platform === "Windows") callApi("set_native_theme", effectiveTheme(mode), getAccent());
  }
  function animateMorph(selector) {
    const icon = $(selector + " .morph-icon");
    if (!icon) return;
    icon.classList.remove("is-changing");
    void icon.offsetWidth;
    icon.classList.add("is-changing");
    clearTimeout(icon._morphTimer);
    const duration = selector === "#theme-toggle" ? 980 : selector === "#accent-cycle" ? 500 : 620;
    icon._morphTimer = setTimeout(() => icon.classList.remove("is-changing"), duration);
  }
  const getAccent = () => $("#custom-accent").value || "#25C98A";
  function syncRangeFill(input) {
    const min = Number(input.min) || 0;
    const max = Number(input.max) || 100;
    const value = Number(input.value) || 0;
    const percent = max > min ? Math.max(0, Math.min(100, (value - min) / (max - min) * 100)) : 0;
    input.style.setProperty("--range-progress", `${percent}%`);
  }
  document.querySelectorAll(".range-control input[type=range]").forEach(syncRangeFill);
  function setAccent(hex, play = false) {
    if (!/^#[\da-f]{6}$/i.test(hex)) hex = "#25C98A";
    $("#custom-accent").value = hex;
    const [r,g,b] = hex.slice(1).match(/../g).map(value => parseInt(value,16));
    const root = document.documentElement;
    for (const [channel, value] of [["r", r], ["g", g], ["b", b]]) {
      $(`#logo-tone-${channel}`).setAttribute("tableValues", `0 ${value / 255} 1`);
    }
    root.style.setProperty("--accent", hex); root.style.setProperty("--accent-rgb", `${r},${g},${b}`);
    root.style.setProperty("--accent-bright", `color-mix(in srgb, ${hex} 68%, white)`);
    root.style.setProperty("--accent-soft", `rgba(${r},${g},${b},.12)`); root.style.setProperty("--accent-border", `rgba(${r},${g},${b},.36)`);
    root.style.setProperty("--on-accent", (r*.299+g*.587+b*.114)>165 ? "#191a22" : "#ffffff");
    document.querySelectorAll("#accent-options button").forEach(button => button.classList.toggle("selected", button.dataset.color?.toLowerCase() === hex.toLowerCase()));
    $("#accent-cycle").style.setProperty("--swatch", hex);
    if (state.platform === "Windows") callApi("set_native_theme", effectiveTheme($(".shell").dataset.theme), hex);
    if (play) uiSounds.play("accent");
  }
  function setToggle(id, value) { const node = $(id); node.setAttribute("aria-checked", String(Boolean(value))); }
  let saveTimer = 0, savePromise = null, savedSnapshot = "", voiceGeneration = 0;
  function markDirty(event) {
    if (state.initializing) return;
    state.dirty = true;
    clearTimeout(saveTimer);
    // Discrete actions save immediately; slider/color drags coalesce writes.
    saveTimer = window.setTimeout(() => { void applySettings(); }, event?.type === "input" ? 180 : 0);
  }
  const windowsVoiceLabels = {
    "microsoft irina desktop - russian": "Ирина — русский",
    "microsoft zira desktop - english (united states)": "Зира — английский (США)",
  };
  const voiceNames = { irina: "Ирина", denis: "Денис", dmitri: "Дмитрий", dmitry: "Дмитрий", ruslan: "Руслан", svetlana: "Светлана" };
  function voiceDisplayLabel(engine, label) {
    if (engine === "windows") return windowsVoiceLabels[label.trim().toLocaleLowerCase("en-US")] || label;
    if (engine === "piper") {
      const match = label.match(/(?:ru[_ -]?)?RU[-_ ](irina|denis|dmitri|dmitry|ruslan)(?:[-_ ]|$)/i);
      return match ? `${voiceNames[match[1].toLowerCase()]} — русский` : label;
    }
    if (engine === "edge") {
      const match = label.match(/^ru-RU-(Dmitry|Svetlana)Neural$/i);
      return match ? `${voiceNames[match[1].toLowerCase()]} — облачный голос` : label;
    }
    return label;
  }
  function populateEngine(engine) {
    const choices = state.engineOptions || ["piper", "edge"];
    const select = $("#engine"); select.replaceChildren(...choices.map(value => new Option(engineLabels[value] || value, value)));
    select.value = choices.includes(engine) ? engine : choices[0];
    syncCustomSelect(select);
    $("#volume-row").hidden = false;
    $("#playback-cue-volume-row").hidden = false;
    $("#controls").querySelector("#suppress").closest(".setting-row").hidden = false;
    $("#suppress").disabled = state.platform !== "Windows";
    $("#suppress").title = state.platform === "Windows" ? "" : "Этот системный параметр поддерживается в Windows";
    $(".idle-orb-setting").hidden = false;
    $("#voice-label").textContent = select.value === "macos" ? "Голос macOS" : "Голос";
    $("#cloud-note").hidden = select.value !== "edge";
  }
  async function loadVoices() {
    const engine = $("#engine").value, generation = ++voiceGeneration; $("#voice-select").disabled = true; syncCustomSelect($("#voice-select"));
    try {
      const result = await callApi("get_voices", engine);
      if (generation !== voiceGeneration) return;
      state.voices[engine] = result || {};
      const select = $("#voice-select"); const options = Object.entries(result || {});
      select.replaceChildren(...options.map(([label, value]) => new Option(voiceDisplayLabel(engine, label), value)));
      const key = engine === "macos" ? "MACOS_TTS_VOICE" : engine === "edge" ? "EDGE_TTS_VOICE" : engine === "windows" ? "WINDOWS_TTS_VOICE" : "PIPER_MODEL";
      const current = state.values[key] || "";
      select.value = options.some(([, value]) => value === current) ? current : (options[0]?.[1] ?? "");
      if (!options.length) select.add(new Option(engine === "piper" ? "Модель пока не найдена" : "Нет доступных голосов", ""));
      syncCustomSelect(select);
      $("#voice-help").textContent = engine === "piper" ? "Доступные локальные модели" : engine === "edge" ? "Русские голоса Edge TTS" : "Голоса, установленные в системе";
    } catch (error) { if (generation === voiceGeneration) showToast(error?.message || "Не удалось загрузить список голосов", true); }
    finally { if (generation === voiceGeneration) { $("#voice-select").disabled = false; syncCustomSelect($("#voice-select")); } }
  }
  const orbFields = [{"id":"orb-idle-size","key":"UI_ORB_IDLE_SIZE","default":25,"unit":"px"},{"id":"orb-offset","key":"UI_ORB_OFFSET","default":44,"unit":"px"},{"id":"orb-peak-scale","key":"UI_ORB_PEAK_SCALE","default":150,"unit":"%"},{"id":"orb-intensity","key":"UI_ORB_INTENSITY","default":100,"unit":"%"},{"id":"orb-idle-speed","key":"UI_ORB_IDLE_SPEED","default":100,"unit":"%"},{"id":"orb-speech-speed","key":"UI_ORB_SPEECH_SPEED","default":100,"unit":"%"},{"id":"orb-timer-size","key":"UI_ORB_TIMER_SIZE","default":14,"unit":"px"},{"id":"orb-transition-ms","key":"UI_ORB_TRANSITION_MS","default":350,"unit":"ms"},{"id":"orb-timer-transition-ms","key":"UI_ORB_TIMER_TRANSITION_MS","default":350,"unit":"ms"},{"id":"orb-timer-animation-strength","key":"UI_ORB_TIMER_ANIMATION_STRENGTH","default":65,"unit":"%"},{"id":"orb-timer-tick-ms","key":"UI_ORB_TIMER_TICK_MS","default":350,"unit":"ms"}];
  let orbDemo = false;
  let orbTimerDemo = false;
  let orbTimerDemoStartedAt = 0;
  let paletteTimer = 12;
  window.setInterval(() => {
    if ($("#orb-studio").hidden || document.hidden) return;
    paletteTimer = paletteTimer >= 59 ? 0 : paletteTimer + 1;
    $("#orb-palette-timer").textContent = String(paletteTimer).padStart(2, "0");
  }, 1000);
  function syncOrbPalette() {
    for (const [id, hexId] of [["idle-orb-color","orb-idle-hex"],["orb-active-color","orb-active-hex"],["orb-timer-color","orb-timer-hex"]]) {
      const input = $(`#${id}`);
      input.closest(".orb-color-card").style.setProperty("--orb-swatch", input.value);
      $(`#${hexId}`).textContent = input.value.toUpperCase();
      if (id === "orb-timer-color") $("#orb-timer-card").style.setProperty("--timer-swatch", input.value);
      if (id === "idle-orb-color") $("#orb-timer-card").style.setProperty("--orb-swatch", input.value);
    }
  }
  function syncOrbStudio() {
    syncOrbPalette();
    for (const field of orbFields) {
      const input = $(`#${field.id}`);
      syncRangeFill(input);
      $(`#${field.id}-value`).value = input.value + (field.unit === "px" ? " px" : field.unit === "ms" ? " мс" : "%");
    }
    const size = Number($("#orb-idle-size").value);
    const peak = Number($("#orb-peak-scale").value);
    $("#orb-demo-size").textContent = `${size} → ${Math.round(size * peak / 100)} px`;
    $("#orb-studio-image").style.setProperty("--orb-demo-offset", `${$("#orb-offset").value}px`);
  }
  for (const field of orbFields) {
    $(`#${field.id}`).addEventListener("input", event => { syncOrbStudio(); markDirty(event); });
  }
  $("#orb-reset").addEventListener("click", () => {
    for (const field of orbFields) $(`#${field.id}`).value = field.default;
    $("#idle-orb-color").value = "#32B8C7";
    $("#orb-timer-color").value = "#FFFFFF";
    $("#orb-timer-animation").value = "fade";
    $("#orb-timer-tick-animation").value = "slide";
    setToggle("#orb-system-audio", false);
    $("#orb-active-color").value = getAccent();
    syncOrbStudio(); markDirty();
  });
  $("#orb-demo-toggle").addEventListener("click", () => {
    orbDemo = !orbDemo;
    orbTimerDemo = false;
    orbTimerDemoStartedAt = 0;
    $("#orb-timer-demo").setAttribute("aria-pressed", "false");
    $("#orb-timer-demo").textContent = "Таймер";
    $("#orb-demo-clock").hidden = true;
    $("#orb-demo-toggle").setAttribute("aria-pressed", String(orbDemo));
    $("#orb-demo-toggle").textContent = orbDemo ? "Остановить демонстрацию" : "Проверить пульсацию";
  });
  $("#orb-timer-demo").addEventListener("click", () => {
    orbTimerDemo = !orbTimerDemo;
    orbTimerDemoStartedAt = orbTimerDemo ? performance.now() : 0;
    orbDemo = false;
    $("#orb-timer-demo").setAttribute("aria-pressed", String(orbTimerDemo));
    $("#orb-timer-demo").textContent = orbTimerDemo ? "Остановить таймер" : "Таймер";
    $("#orb-demo-clock").hidden = !orbTimerDemo;
    $("#orb-demo-clock").textContent = "00 с";
    $("#orb-demo-toggle").setAttribute("aria-pressed", "false");
    $("#orb-demo-toggle").textContent = "Проверить пульсацию";
  });
  $("#orb-system-audio").addEventListener("click", event => {
    setToggle("#orb-system-audio", event.currentTarget.getAttribute("aria-checked") !== "true");
    markDirty();
  });
  $("#orb-timer-animation").addEventListener("change", event => { markDirty(event); });
  $("#orb-timer-tick-animation").addEventListener("change", event => { markDirty(event); });
  for (const id of ["orb-active-color", "orb-timer-color"]) {
    $(`#${id}`).addEventListener("input", event => { syncOrbPalette(); markDirty(event); });
  }
  function collect() {
    return {
      theme: document.querySelector("#theme-options .selected")?.dataset.value || "system",
      accent: getAccent(), sounds: state.sounds, sound_volume: state.soundVolume,
      playback_cue_volume: state.playbackCueVolume,
      idle_orb_color: $("#idle-orb-color").value || "#32B8C7",
      orb_timer_color: $("#orb-timer-color").value || "#FFFFFF",
      orb_timer_animation: $("#orb-timer-animation").value,
      orb_timer_tick_animation: $("#orb-timer-tick-animation").value,
      orb_system_audio: $("#orb-system-audio").getAttribute("aria-checked") === "true",
      orb_active_color: $("#orb-active-color").value || getAccent(),
      ...Object.fromEntries(orbFields.map(field => [field.id.replaceAll("-", "_"), Number($(`#${field.id}`).value)])),
      engine: $("#engine").value, voice: $("#voice-select").value,
      speed: Number($("#speed").value), volume: Number($("#volume").value),
      hotkey: $("#hotkey").dataset.value || $("#hotkey").textContent,
      suppress: $("#suppress").getAttribute("aria-checked") === "true",
      autostart: $("#autostart").getAttribute("aria-checked") === "true",
      check_updates_on_startup: $("#check-updates-on-startup").getAttribute("aria-checked") === "true",
    };
  }
  function renderLinuxDiagnostics(items) {
    const panel = $("#linux-diagnostics"), grid = $("#linux-diagnostics-grid");
    panel.hidden = state.platform !== "Linux";
    if (state.platform !== "Linux") return;
    grid.replaceChildren();
    for (const [label, value] of Object.entries(items || {})) {
      const row = document.createElement("div"), name = document.createElement("span"), detail = document.createElement("span");
      row.className = "diagnostic-grid__item"; name.textContent = label; detail.textContent = String(value ?? "не определено");
      row.append(name, detail); grid.append(row);
    }
  }
  $("#linux-diagnostics").addEventListener("toggle", async event => {
    if (!event.currentTarget.open || state.platform !== "Linux") return;
    try { renderLinuxDiagnostics(await callApi("get_linux_diagnostics")); }
    catch (error) { renderLinuxDiagnostics({"Диагностика": error?.message || "не удалось загрузить"}); }
  });
  async function initialize() {
    if ($("#hotkey").dataset.capturing === "true") stopHotkeyCapture();
    if (!api()) { $("#runtime-status").textContent = "Не удалось подключить интерфейс приложения"; showToast("Открой настройки из приложения M4Speech", true); hideStartup(); return; }
    state.initializing = true;
    try {
      const data = await callApi("get_state");
      state.platform = data.platform; state.values = data.settings || {}; state.engineOptions = data.engine_options || ["piper", "edge"];
      $("#linux-diagnostics").hidden = state.platform !== "Linux";
      const values = state.values;
      $("#platform-label").textContent = labels[state.platform] || state.platform;
      $("#header-version").textContent = `v${data.version}`; $("#current-version").textContent = data.version;
      $("#runtime-status").textContent = data.status || "Приложение готово";
      $("#test-voice").hidden = false;
      $("#test-voice").disabled = !data.capabilities?.test_voice;
      $("#test-voice").title = data.capabilities?.test_voice ? "" : "Проверка голоса пока недоступна на этой системе";
      $("#platform-note").textContent = state.platform === "Linux" && data.capabilities?.self_update
        ? "Ubuntu: после системного подтверждения приложение автоматически обновит пользовательские файлы и перезапустится."
        : data.capabilities?.self_update
          ? "Windows: обновление безопасно заменит приложение после подтверждения."
          : "Для установки обновления откроется страница релиза.";
      populateEngine(values.TTS_ENGINE || (state.platform === "Darwin" ? "macos" : "piper"));
      setTheme((values.APP_THEME || "system").toLowerCase());
      setAccent(values.UI_ACCENT || "#25C98A");
      $("#idle-orb-color").value = values.UI_IDLE_COLOR || "#32B8C7";
      $("#orb-timer-color").value = values.UI_ORB_TIMER_COLOR || "#FFFFFF";
      $("#orb-timer-animation").value = values.UI_ORB_TIMER_ANIMATION || "fade";
      $("#orb-timer-tick-animation").value = values.UI_ORB_TIMER_TICK_ANIMATION || "slide";
      setToggle("#orb-system-audio", values.UI_ORB_SYSTEM_AUDIO === "true");
      $("#orb-active-color").value = values.UI_ORB_ACTIVE_COLOR || getAccent();
      $("#orb-active-card").hidden = state.platform === "Darwin";
      $("#orb-timer-card").hidden = state.platform === "Darwin";
      $("#orb-timer-size-setting").hidden = state.platform === "Darwin";
      $("#orb-studio").hidden = false;
      $("#orb-windows-controls").hidden = state.platform === "Darwin";
      $("#orb-system-audio").closest(".setting-row").hidden = state.platform === "Darwin";
      $("#orb-offset").closest(".setting-row").hidden = state.platform === "Linux";
      $(".orb-demo-chevron").style.display = state.platform === "Linux" ? "none" : "";
      $("#orb-studio").classList.toggle("gnome-orb", state.platform === "Linux");
      if (state.platform === "Linux") $("#orb-fps-status").textContent = "GNOME · нативный индикатор при включённом расширении · размер ограничен высотой панели";
      $("#orb-reset").hidden = state.platform === "Darwin";
      for (const field of orbFields) $(`#${field.id}`).value = values[field.key] ?? field.default;
      syncOrbStudio();
      state.sounds = values.UI_SOUNDS !== "false"; state.soundVolume = Math.max(0,Math.min(1,Number(values.UI_SOUND_VOLUME ?? .5)));
      state.playbackCueVolume = Math.max(0,Math.min(1,Number(values.PLAYBACK_CUE_VOLUME ?? 1)));
      $("#sound-toggle").setAttribute("aria-checked", String(state.sounds)); $("#sound-toggle").setAttribute("aria-label", state.sounds ? "Выключить звуковые эффекты" : "Включить звуковые эффекты");
      $("#sound-volume").value = state.soundVolume; $("#sound-volume-value").value = `${Math.round(state.soundVolume*100)}%`;
      $("#playback-cue-volume").value = state.playbackCueVolume; $("#playback-cue-volume-value").value = `${Math.round(state.playbackCueVolume*100)}%`;
      $("#speed").value = Math.max(.5, Math.min(2.5, Number(values.MPV_PLAYBACK_SPEED || 1.35)));
      $("#volume").value = Math.round(Number(values.MPV_PLAYBACK_VOLUME ?? (Number(values.PIPER_VOLUME ?? 1) * 100)));
      document.querySelectorAll(".range-control input[type=range]").forEach(syncRangeFill);
      $("#speed-value").value = `${Number($("#speed").value).toFixed(2).replace(".", ",")}×`;
      $("#volume-value").value = `${$("#volume").value}%`;
      const defaultHotkey = state.platform === "Windows" ? "alt+esc" : state.platform === "Darwin" ? "cmd+esc" : "super+escape";
      $("#hotkey").dataset.value = values.HOTKEY || defaultHotkey; $("#hotkey").textContent = formatHotkey($("#hotkey").dataset.value);
      setToggle("#suppress", values.HOTKEY_SUPPRESS !== "false"); setToggle("#autostart", data.autostart);
      setToggle("#check-updates-on-startup", values.CHECK_UPDATES_ON_STARTUP === "true");
      await loadVoices();
      if (state.platform === "Windows" || state.platform === "Linux") {
        if (!state.orbPreviewPolling) { state.orbPreviewPolling = true; void watchOrbPreview(); }
      }
      state.dirty = false; savedSnapshot = JSON.stringify(collect());
      $("#runtime-status").textContent = data.startup_warning || data.status || "Настройки загружены";
    } catch (error) { $("#runtime-status").textContent = "Ошибка загрузки настроек"; showToast(error?.message || String(error), true); }
    state.initializing = false;
    hideStartup();
  }
  function hideStartup() {
    const loader = $("#m4-startup");
    if (!loader || loader.classList.contains("is-hidden")) return;
    const remaining = Math.max(0, 3000 - (performance.now() - startupShownAt));
    clearTimeout(startupHideTimer);
    startupHideTimer = window.setTimeout(() => loader.classList.add("is-hidden"), remaining);
  }
  async function watchOrbPreview() {
    while (state.orbPreviewPolling) {
      if (document.visibilityState === "visible") {
        try {
          const requestedMode = orbTimerDemo ? "timer" : orbDemo;
          // The demo clock belongs to the WebView, not to each IPC render
          // request: every number changes at the true one-second boundary.
          const elapsedMs = orbTimerDemo ? Math.max(0, performance.now() - orbTimerDemoStartedAt) : null;
          const preview = await callApi("get_orb_preview", $("#orb-active-color").value,
            $("#idle-orb-color").value || "#32B8C7", requestedMode, elapsedMs);
          if (requestedMode !== (orbTimerDemo ? "timer" : orbDemo)) continue;
          if (preview?.data_url) {
            // Decode off-DOM first. Replacing the live image on every poll can
            // briefly clear it in WebView2 (the renderer produces a fresh PNG
            // each frame), making the preview appear empty/flicker.
            const decoded = new Image();
            decoded.src = preview.data_url;
            await decoded.decode();
            // Another mode can be selected while the PNG is decoding.
            // Never overwrite the new mode with an obsolete rendered frame.
            if (requestedMode !== (orbTimerDemo ? "timer" : orbDemo)) continue;
            $("#orb-studio-image").src = preview.data_url;
            $("#orb-studio-image").style.setProperty("--orb-demo-window", `${preview.size || 48}px`);
            if (orbTimerDemo && Number.isInteger(preview.demo_seconds)) {
              $("#orb-demo-clock").textContent = `${String(preview.demo_seconds).padStart(2,"0")} с`;
            }
            if (state.platform === "Linux" && preview.backend) {
              if (preview.backend === "gnome-native") {
                const fps = Number.isFinite(preview.fps) ? `${preview.fps.toFixed(1)} FPS` : "кадры GNOME";
                const hz = Number.isFinite(preview.target_hz) ? ` / ${preview.target_hz.toFixed(0)} Гц` : "";
                $("#orb-fps-status").textContent = `GNOME Native · ${fps}${hz}`;
              } else {
                $("#orb-fps-status").textContent = "AppIndicator · общий стеклянный рендерер · до 10 FPS";
              }
            }
            if (state.platform === "Windows" && Number.isFinite(preview.fps) && Number.isFinite(preview.target_hz)) {
              $("#orb-fps-status").textContent = `CPU · ${preview.fps.toFixed(1)} FPS / ${preview.target_hz} Гц · передача кадров Windows`;
            }
          }
        } catch {}
      }
      await new Promise(resolve => setTimeout(resolve, orbTimerDemo ? 90 : 120));
    }
  }
  function formatHotkey(raw) { return String(raw || "alt+esc").split("+").map(part => ({alt:"Alt",ctrl:"Ctrl",shift:"Shift",super:"Win",cmd:"⌘",escape:"Esc",esc:"Esc"}[part.toLowerCase()] || part.toUpperCase())).join(" + "); }
  async function refreshLogs() {
    const output = $("#log-output"), status = $("#log-status");
    const stickToBottom = output.scrollHeight - output.scrollTop - output.clientHeight < 28;
    try {
      const result = await callApi("get_logs");
      if (!result?.available) {
        status.textContent = "Журналы runtime недоступны";
        output.textContent = "В этой версии приложения журналы runtime не подключены.";
        return;
      }
      const lines = Array.isArray(result.lines) ? result.lines : [];
      output.textContent = lines.length ? lines.join("\n") : "Пока нет записей в журнале.";
      status.textContent = `Обновлено ${new Date().toLocaleTimeString()} · ${lines.length} строк`;
      if (stickToBottom) output.scrollTop = output.scrollHeight;
    } catch (error) {
      status.textContent = "Не удалось прочитать журнал";
      output.textContent = error?.message || String(error);
    }
  }
  $("#diagnostic-logs").addEventListener("toggle", event => {
    clearInterval(state.logsTimer); state.logsTimer = 0;
    if (event.currentTarget.open) {
      void refreshLogs();
      state.logsTimer = window.setInterval(() => { void refreshLogs(); }, 1000);
    } else $("#log-status").textContent = "Скрыт · открой для просмотра";
  });
  $("#copy-logs").addEventListener("click", async event => {
    const button = event.currentTarget, status = $("#log-status"), output = $("#log-output");
    button.disabled = true;
    try {
      const result = await callApi("get_logs");
      if (!result?.available) throw new Error("Журналы runtime недоступны в этой сборке.");
      const lines = Array.isArray(result.lines) ? result.lines : [];
      const text = lines.join("\n");
      if (!text) throw new Error("Журнал пуст — копировать нечего.");
      let copied = false;
      if (navigator.clipboard?.writeText) {
        try { await navigator.clipboard.writeText(text); copied = true; }
        catch (_) { /* Try the WebView-compatible selection fallback below. */ }
      }
      if (!copied) {
        const temporary = document.createElement("textarea");
        temporary.value = text;
        temporary.setAttribute("readonly", "");
        temporary.style.position = "fixed";
        temporary.style.opacity = "0";
        document.body.appendChild(temporary);
        try {
          temporary.focus();
          temporary.select();
          copied = document.execCommand("copy");
        } finally { temporary.remove(); }
      }
      if (!copied) throw new Error("WebView не разрешил доступ к буферу обмена.");
      output.textContent = text;
      status.textContent = `Скопировано · ${lines.length} строк`;
      showToast(`Скопировано строк: ${lines.length}`);
    } catch (error) {
      status.textContent = "Не удалось скопировать журнал";
      showToast(error?.message || String(error), true);
    } finally { button.disabled = false; }
  });
  $("#clear-logs").addEventListener("click", async event => {
    const button = event.currentTarget, output = $("#log-output"), status = $("#log-status");
    button.disabled = true;
    try {
      const result = await callApi("clear_logs");
      if (result?.error) throw new Error(result.error);
      output.textContent = "Журнал очищен.";
      status.textContent = result?.warning ? "Очищена часть журналов" : "Очищен · новые события появятся автоматически";
      if (result?.warning) showToast(`Некоторые журналы не удалось очистить: ${result.warning}`, true);
    } catch (error) {
      status.textContent = "Не удалось очистить журнал";
      showToast(error?.message || String(error), true);
    } finally { button.disabled = false; }
  });
  async function applySettings() {
    clearTimeout(saveTimer);
    if (state.initializing || $("#voice-select").disabled) return false;
    if (savePromise) { await savePromise; return applySettings(); }
    const values = collect(), snapshot = JSON.stringify(values);
    if (snapshot === savedSnapshot) { state.dirty = false; return true; }
    if (values.engine === "edge" && !values.voice) {
      showToast("Выбери облачный голос", true); return false;
    }
    const operation = (async () => {
      try {
        const result = await callApi("apply_settings", values);
        if (result?.error) throw new Error(result.error);
        savedSnapshot = snapshot;
        state.values = result?.settings || state.values;
        state.dirty = JSON.stringify(collect()) !== snapshot;
        const restart = Boolean(result?.restart_required);
        $("#runtime-status").textContent = restart ? "Сохранено; новый хоткей применится после перезапуска" : "Настройки сохранены";
        return true;
      } catch (error) {
        state.dirty = true;
        showToast(error?.message || "Не удалось сохранить настройки", true);
        $("#runtime-status").textContent = "Не удалось применить настройки";
        return false;
      }
    })();
    savePromise = operation;
    let ok;
    try { ok = await operation; } finally { savePromise = null; }
    // Serialize writes and apply the newest snapshot, not an earlier slider value.
    if (ok && state.dirty && !$("#voice-select").disabled) return applySettings();
    return ok;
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
  $("#theme-options").addEventListener("click", event => { const button = event.target.closest("button[data-value]"); if (!button) return; $("#theme-options").querySelectorAll("button").forEach(node => node.classList.toggle("selected", node === button)); setTheme(button.dataset.value); animateMorph("#theme-toggle"); markDirty(); });
  $("#theme-toggle").addEventListener("click", () => { const next = effectiveTheme($(".shell").dataset.theme) === "light" ? "dark" : "light"; setTheme(next); animateMorph("#theme-toggle"); markDirty(); });
  $("#accent-cycle").addEventListener("click", () => { const colors = [...document.querySelectorAll("#accent-options button[data-color]")].map(button => button.dataset.color); const current = getAccent().toLowerCase(); const index = colors.findIndex(color => color.toLowerCase() === current); setAccent(colors[(index + 1) % colors.length], false); animateMorph("#accent-cycle"); markDirty(); });
  $("#accent-options").addEventListener("click", event => { const button = event.target.closest("button[data-color]"); if (!button) return; setAccent(button.dataset.color, true); animateMorph("#accent-cycle"); markDirty(); });
  $("#custom-accent").addEventListener("input", event => { setAccent(event.target.value, false); animateMorph("#accent-cycle"); markDirty(event); });
  $("#idle-orb-color").addEventListener("input", event => { syncOrbPalette(); markDirty(event); });
  $("#sound-toggle").addEventListener("click", event => { state.sounds = !state.sounds; const node = event.currentTarget; node.setAttribute("aria-checked", String(state.sounds)); node.setAttribute("aria-label", state.sounds ? "Выключить звуковые эффекты" : "Включить звуковые эффекты"); animateMorph("#sound-toggle"); if (state.sounds) uiSounds.play("enabled"); else uiSounds.stop(); markDirty(); });
  $("#sound-volume").addEventListener("input", event => { syncRangeFill(event.target); state.soundVolume = Number(event.target.value); $("#sound-volume-value").value = `${Math.round(state.soundVolume*100)}%`; markDirty(event); });
  $("#playback-cue-volume").addEventListener("input", event => { syncRangeFill(event.target); state.playbackCueVolume = Number(event.target.value); $("#playback-cue-volume-value").value = `${Math.round(state.playbackCueVolume*100)}%`; markDirty(event); });
  $("#engine").addEventListener("change", async () => { populateEngine($("#engine").value); await loadVoices(); markDirty(); });
  $("#voice-select").addEventListener("change", markDirty);
  $("#speed").addEventListener("input", event => { syncRangeFill(event.target); $("#speed-value").value = `${Number(event.target.value).toFixed(2).replace(".", ",")}×`; markDirty(event); });
  $("#volume").addEventListener("input", event => { syncRangeFill(event.target); $("#volume-value").value = `${event.target.value}%`; markDirty(event); });
  ["#suppress", "#autostart", "#check-updates-on-startup"].forEach(selector => $(selector).addEventListener("click", event => { const node = event.currentTarget; setToggle(selector, node.getAttribute("aria-checked") !== "true"); markDirty(); }));
  $("#hotkey").addEventListener("click", captureHotkey);
  document.addEventListener("change", event => { if (event.target.matches("input[type=range], input[type=color]")) { if (event.target.id === "custom-accent") uiSounds.play("accent"); markDirty(); } });
  window.addEventListener("beforeunload", () => { state.orbPreviewPolling = false; if ($("#hotkey").dataset.capturing === "true") callApi("set_hotkey_capture", false); });
  $("#test-voice").addEventListener("click", async () => {
    if (state.voiceTestBusy) return;
    state.voiceTestBusy = true;
    const testButton = $("#test-voice");
    testButton.disabled = true;
    $("#runtime-status").textContent = "Проверяю выбранный голос…";
    try {
      if (!await applySettings()) return;
      let result = await callApi("test_voice");
      const deadline = performance.now() + 90000;
      while (result.running) {
        if (performance.now() > deadline) throw new Error("Тест голоса превысил время ожидания");
        await new Promise(resolve => setTimeout(resolve, 350));
        result = await callApi("get_voice_test_status");
      }
      if (result.error) throw new Error(result.error);
      showToast(result.message, !result.ok);
      $("#runtime-status").textContent = result.message;
    }
    catch (error) { showToast(error?.message || "Ошибка теста голоса", true); }
    finally {
      state.voiceTestBusy = false;
      testButton.disabled = false;
    }
  });
  async function checkUpdates() {
    const button = $("#check-updates"); if (button.disabled) return; button.disabled = true; $("#update-status").textContent = "Проверяю GitHub Releases…";
    try {
      const result = await callApi("check_updates"); state.update = result;
      if (result.available) { $("#update-status").textContent = `Доступна версия ${result.latest}`; $("#dialog-title").textContent = `M4Speech ${result.latest}`; const size = result.size ? ` Файл около ${Math.max(1,Math.round(result.size/1048576))} МБ.` : ""; const linux = state.platform === "Linux"; $("#dialog-copy").textContent = result.can_install ? linux ? `Сейчас установлена версия ${result.current}.${size} Ubuntu запросит системное подтверждение, после чего M4Speech автоматически перезапустится.` : `Сейчас установлена версия ${result.current}.${size} Приложение перезапустится после проверки файла.` : `Сейчас установлена версия ${result.current}.${size} Откроется страница выпуска.`; $("#confirm-update").textContent = result.can_install ? "Загрузить и установить" : "Открыть релиз"; $("#update-dialog").showModal(); }
      else { $("#update-status").textContent = `Установлена последняя версия (${result.current})`; showToast("Обновлений пока нет"); }
    } catch (error) { $("#update-status").textContent = "Проверка не удалась"; showToast(error?.message || "Не удалось проверить обновления", true); }
    finally { button.disabled = false; }
  }
  $("#check-updates").addEventListener("click", () => { void checkUpdates(); });
  $("#update-dialog").addEventListener("close", async () => {
    if ($("#update-dialog").returnValue !== "confirm" || !state.update) return;
    if (!state.update.can_install) { await callApi("open_release", state.update.url); return; }
    $("#update-dialog").close(); $("#update-progress-wrap").hidden = false; $("#check-updates").disabled = true; $("#update-status").textContent = "Загрузка и проверка обновления…";
    try { await callApi("start_update"); let done = false; while (!done) { await new Promise(resolve => setTimeout(resolve, 500)); const progress = await callApi("update_status"); $("#update-progress").style.width = `${progress.percent || 0}%`; $("#update-progress-number").textContent = `${progress.percent || 0}%`; $("#update-progress-label").textContent = progress.message || "Загрузка обновления…"; done = Boolean(progress.done); if (progress.error) throw new Error(progress.error); } if (state.platform === "Linux") { $("#update-status").textContent = "Обновлено. Перезапускаю M4Speech…"; await callApi("restart_after_update"); } else { $("#update-status").textContent = "Перезапуск M4Speech…"; await callApi("close_for_update"); } }
    catch (error) { $("#update-status").textContent = "Обновление не установлено"; $("#check-updates").disabled = false; showToast(error?.message || "Не удалось установить обновление", true); }
  });
  document.addEventListener("click", event => { const button = event.target.closest("button"); if (!button || button.disabled || button.id === "sound-toggle" || button.classList.contains("m4-select")) return; if (button.id === "theme-toggle") uiSounds.play("theme"); else if (button.id === "accent-cycle") uiSounds.play("accent"); else if (!button.closest("#accent-options")) uiSounds.play(button.classList.contains("toggle") ? "toggle" : "tap"); }, true);
  function initializeWhenBridgeReady() {
    const bridge = api();
    if (typeof bridge?.get_state !== "function" && typeof bridge?.getState !== "function") {
      // WebView2 can expose the pywebview utility object before its Python
      // method list arrives. Register the app's public API as a safe fallback.
      const createApi = window.pywebview?._createApi;
      if (typeof createApi === "function") createApi([
        { func: "get_state", params: [] },
        { func: "get_audio_activity", params: [] },
        { func: "get_logs", params: [] },
        { func: "clear_logs", params: [] },
        { func: "get_voices", params: ["engine"] },
        { func: "set_native_theme", params: ["theme", "accent"] },
        { func: "set_hotkey_capture", params: ["enabled"] },
        { func: "get_hotkey_capture", params: [] },
        { func: "apply_settings", params: ["values"] },
        { func: "test_voice", params: [] },
        { func: "get_voice_test_status", params: [] },
        { func: "get_orb_preview", params: ["accent", "idle_color", "demo", "timer_elapsed_ms"] },
        { func: "get_linux_diagnostics", params: [] },
        { func: "check_updates", params: [] },
        { func: "open_release", params: ["url"] },
        { func: "start_update", params: [] },
        { func: "update_status", params: [] },
        { func: "close_for_update", params: [] },
        { func: "restart_after_update", params: [] },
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
    hideStartup();
  }
  void waitForBridge();
})();
