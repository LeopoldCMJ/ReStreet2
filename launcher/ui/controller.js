// The native reader sends button states only when they change. Use the same controls
// and command handlers as mouse input, including setup checks and switch confirmations.
"use strict";

if (TAURI?.core) {
  const picker = $("pad-picker");
  const controls = 'button:enabled, select:enabled, input:enabled, summary';
  let active = false, current = null, previous = {}, repeat = null;
  let locations = [], files = null, request = 0, returnTarget = null;

  function available() {
    if (picker.open) return picker;
    if (!$("crash").hidden) return $("crash");
    if (!$("screen-home").hidden && state.busy) return null;
    return document.body;
  }

  function box(el) {
    return el.closest(".switch") || el;
  }

  function visible(el, root) {
    // Some webviews report geometry for descendants of collapsed details.
    if (!el || !root?.contains(el) || !el.matches(controls)) return false;
    const closed = el.closest("details:not([open])");
    return (!closed || closed.querySelector("summary") === el) && box(el).getClientRects().length;
  }

  function focus(el) {
    current?.classList.remove("pad-focus");
    current = el;
    if (!el || !active) return;
    el.classList.add("pad-focus");
    el.focus({ preventScroll: true });
    const target = box(el);
    const rect = target.getBoundingClientRect();
    const area = (target.closest("#picker-items, .modal-box, main") || document.body).getBoundingClientRect();
    if (rect.top < area.top + 8 || rect.bottom > area.bottom - 8)
      target.scrollIntoView({ block: "center", inline: "nearest" });
  }

  function homeAction() {
    if (!$("disc-error").hidden || $("play").disabled) return $("disc-choose");
    return $("play");
  }

  // A mod refresh replaces its checkbox. Keep the player's position in the list.
  function restore() {
    if (!active) return;
    const root = available();
    const launch = root === document.body && !$("screen-home").hidden && !$("play").disabled && $("runtime-review").hidden;
    if ($("pad-play").hidden === launch) show("pad-play", launch);
    if (!root || !$("screen-start").hidden || visible(current, root)) return;
    const replacement = current?.dataset.folder && Array.from($("mod-list").querySelectorAll("input"))
      .find(el => el.dataset.folder === current.dataset.folder);
    const preferred = [replacement, $("crash-close"), $("setup-resume"), $("check-continue"), homeAction()];
    focus(preferred.find(el => visible(el, root)) || Array.from(root.querySelectorAll(controls)).find(el => visible(el, root)));
  }

  function move(key) {
    const root = available();
    if (!root) return;
    const items = Array.from(root.querySelectorAll(controls)).filter(el => visible(el, root));
    const i = items.indexOf(current);
    if (i < 0) return restore();
    const step = ["up", "left", "previous"].includes(key) ? -1 : 1;
    // Left/right and bumpers follow document order. Up/down choose the nearest
    // column in the next row, so every control is reachable even when rows wrap.
    if (key !== "up" && key !== "down") {
      if (items[i + step]) focus(items[i + step]);
      return;
    }
    const here = box(current).getBoundingClientRect();
    let best, distance = Infinity, row;
    for (let j = i + step; items[j]; j += step) {
      const rect = box(items[j]).getBoundingClientRect();
      if (rect.top < here.bottom && rect.bottom > here.top) continue;
      if (row && (rect.top >= row.bottom || rect.bottom <= row.top)) break;
      row ||= rect;
      const delta = Math.abs(rect.left + rect.right - here.left - here.right);
      if (delta < distance) { best = items[j]; distance = delta; }
    }
    if (best) focus(best);
  }

  function closePicker() {
    ++request;
    picker.close();
    files = null;
    locations = [];
    focus(visible(returnTarget, available()) ? returnTarget : null);
    returnTarget = null;
    restore();
  }

  function choice(text, action, folder = false) {
    const button = document.createElement("button");
    button.textContent = text;
    button.classList.toggle("folder", folder);
    button.onclick = action;
    $("picker-items").append(button);
    return button;
  }

  function openPicker(title) {
    $("picker-title").textContent = title;
    $("picker-status").textContent = "";
    $("picker-path").textContent = "";
    $("picker-items").replaceChildren();
    show("picker-back", false);
    if (!picker.open) picker.showModal();
  }

  function options(select) {
    openPicker(select.getAttribute("aria-label") || "Choose an option");
    let selected;
    for (const option of select.options) {
      if (option.disabled || option.hidden) continue;
      const button = choice(option.text, () => {
        closePicker();
        if (option.selected) return;
        select.selectedIndex = option.index;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      if (option.selected) {
        button.setAttribute("aria-current", "true");
        selected = button;
      }
    }
    if (!$("picker-items").children.length) $("picker-status").textContent = "No options available.";
    focus(selected || $("picker-items").firstElementChild || $("picker-cancel"));
  }

  async function browse(kind, path = null, returning = null) {
    const id = ++request;
    files = kind;
    openPicker({ iso: "Choose your disc image", folder: "Choose a mod folder", zip: "Choose a mod ZIP" }[kind]);
    $("picker-path").textContent = path || "Locations";
    $("picker-status").textContent = "Loading…";
    show("picker-back", !!path);
    focus($("picker-cancel"));
    try {
      const entries = await invoke("browse_files", { kind, path });
      if (request !== id || !picker.open) return;
      $("picker-status").textContent = entries.length ? "" : "No matching files or folders here.";
      if (path && kind === "folder") choice("Use this folder", () => { closePicker(); addMod(kind, path); });
      let selected;
      for (const item of entries) {
        const button = choice(item.label, () => {
          if (item.folder) {
            locations.push({ path, child: item.path });
            browse(kind, item.path);
          } else {
            closePicker();
            if (kind === "iso") {
              $("disc-path").value = item.path;
              show("disc-error", false);
              updateStart();
              focus($("play"));
            } else addMod(kind, item.path);
          }
        }, item.folder);
        if (item.path === returning) selected = button;
      }
      focus(selected || $("picker-items").firstElementChild || (path ? $("picker-back") : $("picker-cancel")));
    } catch (e) {
      if (id === request) $("picker-status").textContent = String(e);
    }
  }

  function back() {
    if (picker.open) {
      const parent = locations.pop();
      if (parent) return browse(files, parent.path, parent.child);
      return closePicker();
    }
    if (!$("crash").hidden) return $("crash-close").click();
    if (!available()) return;
    const details = current?.closest("details[open]");
    if (details) {
      if (details.id === "versions" && !$("runtime-review").hidden) $("runtime-cancel").click();
      details.open = false;
      focus(details.querySelector("summary"));
    } else if (!$("screen-home").hidden) focus(homeAction());
    else if (!$("setup-other-disc").hidden && !$("screen-setup").hidden) $("setup-other-disc").click();
  }

  function act(key) {
    if (!active || !document.hasFocus() || document.hidden || !available()) return;
    restore();
    if (key === "back") return back();
    if (key === "start") {
      if (!$("pad-play").hidden) { focus($("play")); $("play").click(); }
      return;
    }
    if (key !== "accept") return move(key);
    if (!visible(current, available())) return;
    if (!picker.open) returnTarget = current;
    switch (current.id) {
      case "disc-path": case "disc-choose": return browse("iso");
      case "mod-add-folder": return browse("folder");
      case "mod-add-zip": return browse("zip");
    }
    if (current.tagName === "SELECT") return options(current);
    current.click();
  }

  function stopRepeat() {
    clearTimeout(repeat);
    repeat = null;
  }

  function deactivate() {
    stopRepeat();
    active = false;
    focus(null);
    document.body.classList.remove("pad-mode");
    show("pad-guide", false);
  }

  function input(keys) {
    const old = previous;
    previous = keys;
    stopRepeat();
    const changed = old.source !== keys.source;
    if (changed || old.connected !== keys.connected) {
      state.padSource = keys.connected ? keys.source : null;
      if (!$("controllers").hidden) controllerStatus();
    }
    if (!keys.connected) return deactivate();
    const key = ["back", "accept", "start", "up", "down", "left", "right", "previous", "next"].find(k => keys[k] && !old[k]);
    if (!document.hasFocus() || document.hidden || (!key && old.connected)) return;
    active = true;
    document.body.classList.add("pad-mode");
    show("pad-guide");
    restore();
    // A held button on connection, while playing, or during a focus change is not a new press.
    if (!key || !old.connected || changed || !available()) return;
    act(key);
    if (["up", "down", "left", "right"].includes(key)) {
      const again = () => {
        if (!previous[key] || !active || !available()) return;
        act(key);
        repeat = setTimeout(again, 110);
      };
      repeat = setTimeout(again, 400);
    }
  }

  $("picker-cancel").onclick = closePicker;
  $("picker-back").onclick = back;
  picker.oncancel = e => { e.preventDefault(); closePicker(); };
  window.addEventListener("blur", stopRepeat);
  window.addEventListener("focus", restore);
  window.addEventListener("pointerup", deactivate);
  window.addEventListener("keydown", deactivate);
  new MutationObserver(restore).observe(document.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ["hidden", "disabled", "open"],
  });
  invoke("watch_controllers", { onEvent: channel(input) }).catch(e => console.warn("Controller input unavailable", e));
}
