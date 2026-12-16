// ReStreet launcher page. Plain JS, no bundler: Tauri's global API (app.withGlobalTauri) is window.__TAURI__.
// Every action is a Rust command (src-tauri/src/commands.rs), which runs the `restreet` command and streams
// its events here in the command's own shape: {event: "stage" | "progress" | "log" | "error" | "result" | "done", ...}.
"use strict";

const TAURI = window.__TAURI__;
const invoke = (cmd, args) => TAURI.core.invoke(cmd, args);

const $ = (id) => document.getElementById(id);
const show = (el, on = true) => { (typeof el === "string" ? $(el) : el).hidden = !on; };
const SCREENS = ["start", "check", "setup", "home"];

function screen(name) {
  document.querySelector("main").scrollTop = 0;
  for (const s of SCREENS) show(`screen-${s}`, s === name);
}

function channel(handler) {
  const c = new TAURI.core.Channel();
  c.onmessage = handler;
  return c;
}

function errorText(outcome, fallback) {
  if (outcome && outcome.error && outcome.error.text) return outcome.error.text;
  const tail = (outcome && outcome.tail) || [];
  if (tail.length) return tail.slice(-4).join("\n");
  return fallback;
}

let toastTimer = null;
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  show(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => show(t, false), 3000);
}

const state = { info: { settings: {} }, busy: false, lastLog: null, modError: false, modCount: 0 };

// What the screens call this computer: "Mac" or "PC" (platform/*.rs, HostInfo.device).
const device = () => (state.info && state.info.host && state.info.host.device) || "computer";

// ------------------------------------------------------------------------------------------------
// Start

async function boot() {
  try {
    state.info = await invoke("app_info");
    $("version-label").textContent = `Launcher ${state.info.launcher_version}`;
    for (const el of document.querySelectorAll(".device")) el.textContent = device();
    STAGE_LABELS.check = STAGE_LABELS.doctor = `Checking this ${device()}`;
  } catch (e) {
    console.error(e);
  }
  checkUpdate();
  await runCheck(true);
}

// ------------------------------------------------------------------------------------------------
// 1. System check (goals 2, 3)

const FIX_LABEL = { "xcode-select": "Install" };

async function runCheck(auto) {
  if (!auto) screen("check");
  $("check-continue").disabled = true;
  $("check-list").replaceChildren(row({ id: "wait", ok: null, label: `Checking this ${device()}...` }));
  let report;
  try {
    report = await invoke("system_check");
  } catch (e) {
    report = { ok: false, items: [{ id: "restreet", ok: false, label: String(e), fix: null }], notes: [] };
  }
  renderCheck(report);
  if (report.ok && auto) return afterCheck();
  screen("check");
}

function row(item) {
  const li = document.createElement("li");
  li.dataset.id = item.id;
  const dot = document.createElement("span");
  dot.className = "dot " + (item.ok === null ? "wait" : item.ok ? "ok" : "bad");
  const label = document.createElement("span");
  label.className = "label";
  label.textContent = item.label;
  const st = document.createElement("span");
  st.className = "state";
  st.textContent = item.ok === null ? "" : item.ok ? "Ready" : "Missing";
  li.append(dot, label, st);
  if (item.ok === false) {
    if (item.fix && FIX_LABEL[item.fix]) {
      const b = document.createElement("button");
      b.className = "primary small-btn";
      b.textContent = FIX_LABEL[item.fix];
      b.addEventListener("click", () => fix(item, li, b));
      li.append(b);
    } else if (item.fix) {
      // A fix this launcher does not know yet: never ask the player to type it; offer a report instead.
      const b = document.createElement("button");
      b.className = "ghost small-btn";
      b.textContent = "Copy diagnostics";
      b.addEventListener("click", copyDiagnostics);
      li.append(b);
    }
  }
  return li;
}

function renderCheck(report) {
  $("check-list").replaceChildren(...report.items.map(row));
  $("check-continue").disabled = !report.ok;
  const notes = (report.notes || []).filter(Boolean);
  show("check-notes-box", notes.length > 0);
  $("check-notes").textContent = notes.join("\n");
}

async function fix(item, li, button) {
  if (item.fix !== "xcode-select") return;
  button.disabled = true;
  li.querySelector(".dot").className = "dot wait";
  li.querySelector(".state").textContent = "Installing";
  const wait = $("check-wait");
  wait.textContent = "Apple's installer opens in a separate window: click Install there. This can take 10 to 30 minutes; this window waits.";
  show(wait);
  try {
    const ready = await invoke("install_compiler", {
      onEvent: channel((e) => { if (e.event === "log") wait.textContent = e.text; }),
    });
    show(wait, false);
    if (!ready) {
      li.querySelector(".state").textContent = "Not installed yet";
      button.disabled = false;
      return;
    }
  } catch (e) {
    wait.textContent = String(e);
    button.disabled = false;
    return;
  }
  await runCheck(true);
}

async function afterCheck() {
  const s = state.info.settings;
  if (s.setup_done) {
    let rebuild = { needed: false };
    try { rebuild = await invoke("rebuild_needed"); } catch (e) { console.error(e); }
    if (rebuild.needed) return runBuild(rebuild);
    return goHome();
  }
  if (!$("disc-path").value) $("disc-path").value = s.disc || "";
  return goHome();
}

function discPath() {
  // Windows Explorer's Copy as path includes quotes.
  return $("disc-path").value.trim().replace(/^"(.+)"$/, "$1");
}

function editDisc() {
  screen("home");
  updateStart();
  $("disc-path").focus();
  $("disc-path").select();
}

async function chooseDisc() {
  show("disc-error", false);
  try {
    const path = await invoke("choose_disc");
    if (path) $("disc-path").value = path;
    updateStart();
  } catch (e) {
    $("disc-error").textContent = String(e);
    show("disc-error");
  }
}

function updateStart() {
  const ready = state.info.settings.setup_done;
  const resume = !ready && discPath() && state.info.settings.disc === discPath();
  $("play").disabled = state.busy || (!ready && !discPath());
  $("play").textContent = state.modError ? "Start without mods" : resume ? "Resume & play" : ready ? "Play" : "Start";
  $("play-status").textContent = state.modError ? "Fix or disable the highlighted mods, or skip all mods for this session."
    : resume ? "Setup will reuse completed steps and open the game automatically."
    : ready ? "Ready to play."
    : "First start downloads build tools and prepares the game. Allow about 10 minutes and 5 GB of free space.";
}

async function start() {
  if (state.busy || $("screen-home").hidden) return;
  if (state.info.settings.setup_done) return play();
  // setup verifies the ISO before extraction. No separate multi-GB check.
  if (discPath()) await startSetup(discPath());
}

function timer(el) {
  const start = Date.now();
  function tick() {
    const seconds = Math.floor((Date.now() - start) / 1000);
    el.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} elapsed`;
  }
  tick();
  return setInterval(tick, 1000);
}

// 3. Setup and build (goals 5, 8)

const STAGE_LABELS = {
  check: "Checking this Mac",
  doctor: "Checking this Mac",
  disc: "Reading your disc",
  "check-disc": "Checking your disc",
  check_disc: "Checking your disc",
  fetch_wgpu: "Fetching the graphics library",
  fetch_tools: "Downloading the compiler and libraries",
  extract: "Taking the game's files from your disc",
  files: "Taking the game's files from your disc",
  wgpu: "Fetching the graphics library",
  fetch: "Downloading what the build needs",
  translate: "Translating the game's program",
  recompile: "Translating the game's program",
  edits: "Applying ReStreet's changes",
  tools: "Building the tools",
  compile: "Compiling the game",
  build: "Compiling the game",
  mods: "Preparing mods",
};

function stageLabel(e) {
  if (e.label) return e.label;
  if (STAGE_LABELS[e.name]) return STAGE_LABELS[e.name];
  const n = String(e.name || "Working").replace(/[-_]/g, " ");
  return n.charAt(0).toUpperCase() + n.slice(1);
}

function setProgress(el, done, total) {
  const bar = el.querySelector(".bar");
  if (total && total > 0) {
    el.classList.remove("indeterminate");
    const percent = Math.min(100, Math.floor(100 * done / total));
    bar.style.width = `${percent}%`;
    el.setAttribute("aria-valuenow", percent);
  } else {
    el.classList.add("indeterminate");
    bar.style.width = "";
    el.removeAttribute("aria-valuenow");
  }
}

const job = { kind: "setup", disc: null, stage: null, clock: null, zeroBased: null, logLines: [] };

function resetJobView(kind) {
  job.kind = kind;
  job.stage = null;
  job.clock = timer($("setup-elapsed"));
  state.lastLog = null;
  job.zeroBased = null;
  job.logLines = [];
  $("stage-list").replaceChildren();
  setProgress($("setup-progress"), null, null);
  $("setup-step").textContent = "";
  $("setup-percent").textContent = "";
  $("setup-line").textContent = "";
  $("setup-log").textContent = "";
  for (const id of ["setup-error", "setup-stopped", "setup-resume", "setup-other-disc"]) show(id, false);
  show("setup-quit");
  $("setup-quit").disabled = false;
  if (kind === "build") {
    $("setup-title").textContent = "Updating the game";
    $("setup-sub").textContent = "This version of ReStreet builds the game again from your disc's files. A few minutes.";
  } else {
    $("setup-title").textContent = "Setting up";
    $("setup-sub").textContent = "The game opens automatically. Pause anytime and resume from the last completed step.";
  }
  screen("setup");
}

function onJobEvent(e) {
  switch (e.event) {
    case "stage": {
      job.stage = e.name;
      $("setup-line").textContent = "";
      if (job.zeroBased === null && typeof e.index === "number") job.zeroBased = e.index === 0;
      const list = $("stage-list");
      for (const li of list.children) if (li.classList.contains("active")) { li.classList.remove("active"); li.classList.add("done"); }
      let li = [...list.children].find((x) => x.dataset.name === e.name);
      if (!li) {
        li = document.createElement("li");
        li.dataset.name = e.name;
        li.textContent = stageLabel(e);
        list.append(li);
      }
      li.classList.remove("done");
      li.classList.add(e.skipped ? "done" : "active");
      if (typeof e.index === "number" && e.count) {
        const n = e.index + (job.zeroBased ? 1 : 0);
        $("setup-step").textContent = `Step ${n} of ${e.count} · ${stageLabel(e)}`;
      } else {
        $("setup-step").textContent = stageLabel(e);
      }
      setProgress($("setup-progress"), null, null);
      $("setup-percent").textContent = "";
      break;
    }
    case "progress":
      setProgress($("setup-progress"), e.done, e.total);
      if (e.total) {
        const bytes = ["check_disc", "extract", "fetch_tools", "fetch_wgpu"].includes(job.stage);
        const counts = bytes && e.total >= 1048576 ? `${Math.ceil(e.done / 1048576)} / ${Math.ceil(e.total / 1048576)} MiB` : `${e.done} / ${e.total}`;
        $("setup-percent").textContent = `${counts} · ${Math.floor(100 * e.done / e.total)}%`;
      }
      break;
    case "log":
      if (e.text) {
        if (job.stage === "fetch_tools" || job.stage === "fetch_wgpu") {
          $("setup-line").textContent = e.text;
          setProgress($("setup-progress"));
          $("setup-percent").textContent = "";
        }
        job.logLines.push(e.text);
        if (job.logLines.length > 400) job.logLines.splice(0, job.logLines.length - 400);
        $("setup-log").textContent = job.logLines.join("\n");
      }
      break;
    case "error":
      $("setup-error").textContent = e.text;
      show("setup-error");
      break;
    default:
      break;
  }
}

async function finishJob(out) {
  clearInterval(job.clock);
  show("setup-quit", false);
  state.lastLog = out && out.log_path;
  const active = $("stage-list").querySelector(".active");
  if (out.ok) {
    for (const li of $("stage-list").children) { li.classList.remove("active"); li.classList.add("done"); }
    setProgress($("setup-progress"), 1, 1);
    $("setup-percent").textContent = "100%";
    $("setup-step").textContent = job.kind === "build" ? "Updated." : "Ready to play.";
    if (job.kind === "setup") {
      state.info.settings.setup_done = true;
      state.info.settings.disc = job.disc;
      screen("home");
      show("disc-panel", false);
      if (state.modCount && !state.modError) {
        $("play-status").textContent = "Checking mods against your disc…";
        await loadMods();
        if (state.modError) return;
      }
      return play();
    }
    await goHome();
    return;
  }
  if (!out.cancelled && job.kind === "setup" && ["no_file", "wrong_disc"].includes(out.error?.code)) {
    state.info.settings.disc = null;
    $("disc-error").textContent = errorText(out, "Choose another ISO.");
    show("disc-error");
    return editDisc();
  }
  if (out.cancelled) {
    if (active) active.classList.remove("active");
    show("setup-stopped");
  } else {
    if (active) { active.classList.remove("active"); active.classList.add("failed"); }
    $("setup-error").textContent = errorText(out, "Setup stopped with an error. Show log has the details.");
    show("setup-error");
  }
  show("setup-other-disc", job.kind === "setup");
  $("setup-resume").textContent = out.cancelled ? "Resume" : "Try again";
  show("setup-resume");
  $("setup-progress").classList.remove("indeterminate");
}

async function startSetup(disc) {
  show("disc-error", false);
  job.disc = disc;
  state.info.settings.disc = disc;
  resetJobView("setup");
  let out;
  try {
    out = await invoke("run_setup", { path: job.disc, onEvent: channel(onJobEvent) });
  } catch (e) {
    out = { ok: false, error: { code: "launcher", text: String(e) } };
  }
  await finishJob(out);
}

async function runBuild(info) {
  job.kind = "build";
  resetJobView("build");
  if (info && info.bundled) $("setup-line").textContent = `ReStreet ${info.built_with || "?"} -> ${info.bundled}`;
  let out;
  try {
    out = await invoke("run_build", { onEvent: channel(onJobEvent) });
  } catch (e) {
    out = { ok: false, error: { code: "launcher", text: String(e) } };
  }
  await finishJob(out);
}

async function quitJob() {
  $("setup-quit").disabled = true;
  try {
    if (!await invoke("cancel")) $("setup-quit").disabled = false;
  } catch (e) {
    $("setup-error").textContent = String(e);
    show("setup-error");
    $("setup-quit").disabled = false;
  }
}

function resumeJob() {
  if (job.kind === "build") runBuild(null);
  else startSetup(job.disc);
}

// ------------------------------------------------------------------------------------------------
// 4. Home: play (6), mods (7), diagnostics (9)

async function goHome() {
  show("disc-panel", !state.info.settings.setup_done);
  screen("home");
  await Promise.all([loadMods(), loadKnownMods()]);
}

async function play() {
  const withoutMods = state.modError;
  busy(true);
  $("play").textContent = "Starting…";
  $("play-status").textContent = "Starting the game…";
  show("mod-add-status", false);
  const meter = $("play-meter").querySelector(".progress");
  setProgress(meter);
  show("play-meter");
  const clock = timer($("play-detail"));
  let out;
  try {
    out = await invoke("play", { withoutMods, onEvent: channel((e) => {
      if (e.event === "stage") {
        const playing = e.name === "game";
        $("play-status").textContent = stageLabel(e);
        $("play").textContent = playing ? "Playing" : "Starting…";
        show("play-meter", !playing);
        setProgress(meter);
      } else if (e.event === "progress" && e.total) {
        setProgress(meter, e.done, e.total);
        $("play").textContent = `${Math.floor(100 * e.done / e.total)}%`;
      }
    }) });
  } catch (e) {
    out = { ok: false, error: { text: String(e) }, tail: [] };
  }
  clearInterval(clock);
  show("play-meter", false);
  state.lastLog = out.mentioned_log || out.log_path || null;
  await loadMods();
  if (out.ok || out.cancelled) return;
  $("play-status").textContent = "The game stopped with an error.";
  $("crash-text").textContent = errorText(out, "Could not start the game.");
  $("crash-tail").textContent = (out.tail || []).slice(-15).join("\n") || "(no output)";
  show("crash");
}

function busy(on) {
  state.busy = on;
  for (const el of document.querySelectorAll("#screen-home button, #screen-home select, #mod-list input")) el.disabled = on;
  if (!on) {
    $("mod-known").disabled = $("mod-known").options.length < 2;
    $("mod-add-known").disabled = !$("mod-known").value;
  }
  updateStart();
}

async function loadMods() {
  busy(true);
  $("play-status").textContent = "Checking mods…";
  let out;
  try { out = await invoke("list_mods"); } catch (e) { out = { ok: false, error: { text: String(e) } }; }
  const mods = out.result?.mods || [];
  state.modCount = mods.filter((m) => m.enabled).length;
  state.modError = !out.ok;
  $("mod-count").textContent = mods.length ? `${state.modCount} of ${mods.length} enabled` : "Optional";
  $("mod-list").replaceChildren(...mods.map(modRow));
  show("mods-empty", mods.length === 0 && !!out.result);
  const errors = out.result ? (out.result.errors || []).join("\n") : errorText(out, "Could not check the mods.");
  $("mods-error").textContent = errors;
  show("mods-error", !!errors);
  busy(false);
}

function modRow(m) {
  const li = document.createElement("li");
  const main = document.createElement("div");
  main.className = "mod-main";
  const name = document.createElement("div");
  name.className = "mod-name";
  const folder = m.folder || (m.path || "").split("/").pop();
  name.textContent = m.name || folder;
  main.append(name);
  const errors = Array.isArray(m.errors) ? m.errors : [];
  if (errors.length) {
    const ul = document.createElement("ul");
    ul.className = "mod-errors";
    for (const err of errors) {
      const e = document.createElement("li");
      e.textContent = typeof err === "string" ? err : JSON.stringify(err);
      ul.append(e);
    }
    main.append(ul);
  }
  const label = document.createElement("label");
  label.className = "switch";
  label.title = m.enabled === false ? "Off" : "On";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = m.enabled !== false;
  input.setAttribute("aria-label", `${name.textContent} on or off`);
  input.disabled = !folder;
  input.addEventListener("change", async () => {
    busy(true);
    try {
      const out = await invoke("toggle_mod", { folder, enabled: input.checked });
      if (!out.ok) throw errorText(out, "The mod could not be switched.");
    } catch (e) {
      toast(String(e));
    }
    loadMods();
  });
  const span = document.createElement("span");
  label.append(input, span);
  li.append(main, label);
  return li;
}

async function loadKnownMods() {
  const select = $("mod-known");
  let known = [];
  try { known = await invoke("known_mods"); } catch (e) { console.error(e); }
  const first = select.options[0];
  select.replaceChildren(first);
  for (const k of known) {
    const o = document.createElement("option");
    o.value = k.name;
    o.textContent = k.name;
    select.append(o);
  }
  select.disabled = state.busy || known.length === 0;
}

async function addMod(kind) {
  const status = $("mod-add-status");
  const name = kind === "known" ? $("mod-known").value : null;
  busy(true);
  status.textContent = "Adding...";
  show(status);
  let out;
  try {
    out = await invoke("add_mod", {
      kind,
      name,
      onEvent: channel((e) => { if (e.event === "log" && e.text) status.textContent = e.text; }),
    });
  } catch (e) {
    out = { ok: false, error: { text: String(e) } };
  }
  if (out === null) { show(status, false); busy(false); return; }
  state.lastLog = out.log_path || state.lastLog;
  if (!out.ok) status.textContent = errorText(out, "The mod could not be added.");
  else if (!out.result?.setup_script) show(status, false);
  loadMods();
}

async function copyDiagnostics() {
  try {
    await invoke("copy_diagnostics");
    toast("Diagnostics copied. Paste them into your report.");
  } catch (e) {
    toast(`Could not copy: ${e}`);
  }
}

async function showLog(path) {
  try { await invoke("show_log", { path: path || state.lastLog || null, console: false }); } catch (e) { toast(String(e)); }
}

// ------------------------------------------------------------------------------------------------
// Updates (goal 8)

let update = null;
async function checkUpdate() {
  try { update = await invoke("check_update"); } catch (e) { console.warn("update check:", e); return; }
  if (!update || !update.newer || update.skipped) return;
  $("update-text").textContent = `ReStreet ${update.latest} is available (you have ${update.current}).`;
  show("update-banner");
}

// ------------------------------------------------------------------------------------------------

function wire() {
  $("check-again").addEventListener("click", () => runCheck(true));
  $("check-continue").addEventListener("click", afterCheck);
  $("disc-path").addEventListener("input", () => { show("disc-error", false); updateStart(); });
  $("disc-path").addEventListener("keydown", (e) => { if (e.key === "Enter") start(); });
  $("disc-choose").addEventListener("click", chooseDisc);
  $("setup-quit").addEventListener("click", quitJob);
  $("setup-resume").addEventListener("click", resumeJob);
  $("setup-other-disc").addEventListener("click", editDisc);
  $("setup-showlog").addEventListener("click", () => showLog());
  $("play").addEventListener("click", start);
  $("mods-refresh").addEventListener("click", loadMods);
  $("mods-folder").addEventListener("click", () => invoke("show_data_folder", { sub: "mods" }).catch((e) => toast(String(e))));
  $("mod-add-folder").addEventListener("click", () => addMod("folder"));
  $("mod-add-zip").addEventListener("click", () => addMod("zip"));
  $("mod-known").addEventListener("change", () => { $("mod-add-known").disabled = !$("mod-known").value; });
  $("mod-add-known").addEventListener("click", () => addMod("known"));
  $("copy-diag").addEventListener("click", copyDiagnostics);
  $("home-showlog").addEventListener("click", () => showLog());
  $("home-data").addEventListener("click", () => invoke("show_data_folder", { sub: null }).catch((e) => toast(String(e))));
  $("home-recheck").addEventListener("click", () => runCheck(false));
  $("crash-copy").addEventListener("click", copyDiagnostics);
  $("crash-log").addEventListener("click", () => showLog());
  $("crash-close").addEventListener("click", () => show("crash", false));
  $("update-download").addEventListener("click", () => {
    if (update) invoke("open_download", { url: update.download_url || update.url }).catch((e) => toast(String(e)));
  });
  $("update-skip").addEventListener("click", () => {
    show("update-banner", false);
    if (update && update.latest) invoke("skip_update", { tag: update.latest }).catch(console.error);
  });
}

if (TAURI && TAURI.core) {
  wire();
  boot();
} else {
  document.body.textContent = "This page runs inside the ReStreet app.";
}
