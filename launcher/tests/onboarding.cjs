// Exercise the actual page with a stand-in for the Tauri command bridge. No ISO, network or GPU.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { pathToFileURL } = require("node:url");
const { join } = require("node:path");
const { chromium } = require("playwright-core");

async function capture(page, name, focus) {
  const size = await page.evaluate(() => {
    const main = document.querySelector("main");
    return [main.scrollWidth, main.clientWidth];
  });
  assert(size[0] <= size[1], name + " requires horizontal scrolling");
  const folder = process.env.RESTREET_UI_REVIEW;
  if (!folder) return;
  if (focus) await page.locator(focus).evaluate(el => el.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: join(folder, name + ".png"), animations: "disabled" });
}

function installBridge() {
  const mods = [];
  window.calls = [];
  window.__TAURI__ = { core: {
    Channel: class {},
    async invoke(cmd, args) {
      window.calls.push({ cmd, args });
      switch (cmd) {
        case "watch_controllers":
          window.pad = (keys = {}) => args.onEvent.onmessage({ connected: true, source: "direct", ...keys });
          return;
        case "set_controller_source":
          if (window.failSave) throw new Error("Read-only folder");
          return;
        case "browse_files":
          return args.path ? [{ path: "/Games/Street.ISO", label: "Street.ISO", folder: false }]
            : [{ path: "/Games", label: "Games", folder: true }];
        case "app_info": return { launcher_version: "test", host: { device: "PC", os: "Linux" }, settings: { setup_done: !!window.installed } };
        case "rebuild_needed": return {};
        case "system_check": return { ok: true, items: [] };
        case "check_update": return null;
        case "choose_disc": return "C:\\Games\\game test.iso";
        case "list_mods": return { ok: !mods.some(m => m.enabled && m.errors?.length), result: { mods } };
        case "known_mods": return window.installed ? [{ name: "City Kit", pinned: true }] : [];
        case "add_mod":
          mods.push({ folder: "city", name: "City Kit", enabled: true });
          return { ok: true };
        case "toggle_mod":
          mods[0].enabled = args.enabled;
          return { ok: true };
        case "run_setup":
          args.onEvent.onmessage({ event: "stage", name: "compile", index: 6, count: 6 });
          args.onEvent.onmessage({ event: "progress", done: 128, total: 320 });
          return new Promise(resolve => { window.finish = resolve; });
        case "cancel":
          window.finish({ cancelled: true, ok: false });
          return true;
        case "play":
          args.onEvent.onmessage({ event: "stage", name: "warm-up", label: "Preparing game code" });
          args.onEvent.onmessage({ event: "progress", done: 5000, total: 10000 });
          return new Promise(resolve => { window.finish = resolve; });
        default: throw Error(cmd);
      }
    },
  }};
  window.breakMod = () => Object.assign(mods[0], { enabled: true, errors: ["Bad file"] });
}

test("ISO, mod selection, pause, recovery and automatic play", async (t) => {
  const browser = await chromium.launch(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : { channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 720, height: 540 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  await page.addInitScript(installBridge);
  await page.goto(pathToFileURL(join(__dirname, "../ui/index.html")).href);
  await page.waitForSelector("#screen-home");
  assert(await page.isDisabled("#play"));
  await capture(page, "01-first-start");
  await page.click("#disc-choose");
  await page.click("#mod-add-folder");
  await page.click(".switch span");
  assert.equal(await page.isChecked("#mod-list input"), false);
  await page.click("#play");
  await page.waitForSelector('#setup-progress[aria-valuenow="40"]');
  await capture(page, "02-preparing");
  await page.click("#setup-quit");
  await page.click("#setup-resume");
  await page.evaluate(() => finish({ ok: false, error: { code: "wrong_disc", text: "Wrong ISO" } }));
  await page.waitForSelector("#disc-error");
  assert.equal(await page.textContent("#disc-error"), "Wrong ISO");
  await page.fill("#disc-path", '"C:\\My folder\\my iso.iso"');
  await page.click("#play");
  await page.evaluate(() => finish({ ok: true }));
  await page.waitForSelector('#play-meter [aria-valuenow="50"]');
  assert(await page.isDisabled("#play"));
  await page.evaluate(() => finish({ ok: true }));
  await page.waitForSelector("#play:enabled");
  await page.evaluate(() => breakMod());
  await page.click("#mods-refresh");
  await capture(page, "03-disabled-start", "#mod-list");
  await page.getByRole("button", { name: "Start without mods" }).click();
  await page.evaluate(() => finish({ ok: true }));
  const calls = await page.evaluate(() => window.calls);
  assert(!calls.some(c => c.cmd === "check_disc"));
  assert.deepEqual(calls.filter(c => c.cmd === "run_setup").map(c => c.args.path),
    ["C:\\Games\\game test.iso", "C:\\Games\\game test.iso", "C:\\My folder\\my iso.iso"]);
  assert.deepEqual(calls.filter(c => c.cmd === "play").map(c => c.args.withoutMods), [false, true]);
  assert.deepEqual(errors, []);
});

test("preview a main commit, choose a compatible replacement and explicitly confirm", async t => {
  const browser = await chromium.launch(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : { channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 720, height: 540 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  await page.addInitScript(() => {
    const sha = "a".repeat(40);
    const id = "main-" + sha;
    const versions = ["compatible", "incompatible"].map((status, i) => ({
      status, repo: "owner/city", why: i ? "requires sdk 3.0.0" : "matches",
      manifest: { id: "city", version: i ? "3.0.0" : "1.1.0", sha256: "b".repeat(64), tag: "v1.1.0",
                  sdk: 2, requires: { sdk: "*", engine: "*" } },
    }));
    let active = "bundled";
    const components = { runtime: "0.1.0", game: "0.1.0", engine: "0.1.0", sdk: "0.1.0" };
    window.commands = [];
    window.__TAURI__ = { core: { Channel: class {}, async invoke(cmd, args) {
      switch (cmd) {
        case "app_info": return { launcher_version: "0.1.0", host: {}, settings: { setup_done: true } };
        case "system_check": return { ok: true, items: [] };
        case "rebuild_needed": return { needed: false };
        case "check_update": return null;
        case "list_mods": return { ok: true, result: { mods: [
          { folder: "city", enabled: true, name: "City", version: active === id ? "1.1.0" : "1.0.0",
            compatibility: "compatible", release: versions[0] },
          { folder: "harbour", enabled: true, name: "Harbour", version: "0.1.0", compatibility: "locally_validated" },
        ] } };
        case "repair":
          window.commands.push(["repair"]);
          return { ok: true, result: { playable: true, removed: [] } };
        case "play":
          window.commands.push(["play", args.withoutMods]);
          return { ok: true };
        case "known_mods": return [];
        case "mod_releases":
        case "runtimes": {
          window.commands.push(args.args);
          const [op, target, choice] = args.args;
          let result = {};
          if (op === "use") active = id;
          if (op === "rollback") active = "bundled";
          if (op === "state") result = { running: active, previous: active === id ? "bundled" : null,
            channel: "latest-beta", installed: active === id ? [
              { id, label: "main@" + sha.slice(0, 12), commit: sha, components: { ...components, sdk: "0.2.0" } },
            ] : [], bundled: { label: "bundled", components } };
          if (op === "list") result = { releases: [{ id: "v0.1.0" }], main: { id },
            channels: { "latest-commit": id }, versions, warnings: [] };
          if (op === "plan") {
            const changes = JSON.parse(choice);
            result = { id: target, from: "bundled", target: { commit: sha, checks: { why: "Required checks passed" } },
              confirmation: "reviewed", components: [
                { name: "engine", from: "0.1.0", to: "0.1.0", change: "same" },
                { name: "sdk", from: "0.1.0", to: "0.2.0", change: "upgrade" },
              ], formats: [], refused: [], installable: true, disc: "reused", verify: "first download",
              save_backup: { required: true, why: ["the selected mod versions change"] },
              build: { why: "Matching build outputs can be reused after verification" },
              mods: [{ mod: "city", repo: "owner/city", id: "city", enabled: true, version: changes.city ? "1.1.0" : "1.0.0",
                status: changes.city ? "keep" : "incompatible", why: changes.city ? "requirements match" : "requires SDK <0.2.0" }] };
          }
          if (op === "mod-list") result = { versions, warnings: [] };
          if (op === "install") result = { version: "1.1.0" };
          return { ok: true, result };
        }
        default: throw Error(cmd);
      }
    } } };
  });
  await page.goto(pathToFileURL(join(__dirname, "../ui/index.html")).href);
  await page.click("#versions summary");
  await page.waitForSelector("#runtime-target option", { state: "attached" });
  await capture(page, "04-versions", "#versions");
  await page.click("#runtime-repair");
  await page.getByText("Installation checked. Ready to play.").waitFor();
  await capture(page, "05-repaired", "#versions");
  await page.click("#play-clean");
  assert(await page.isChecked("#mod-list input"));
  assert.deepEqual(await page.evaluate(() => commands.filter(a => ["repair","play"].includes(a[0]))),
    [["repair"], ["play", true]]);
  await page.selectOption("#runtime-channel", "latest-commit");
  await page.click("#runtime-check");
  await page.click("#runtime-preview");
  assert.match(await page.textContent("#runtime-changes"), /a{40}/);
  assert(await page.isHidden("#runtime-apply"));
  await capture(page, "06-incompatible", "#runtime-review");
  await page.getByText("Compatible versions", { exact: true }).click();
  assert.equal(await page.locator("#runtime-mods option").count(), 2);
  await page.selectOption("#runtime-mods select", "0");
  await page.waitForSelector("#runtime-apply");
  await capture(page, "07-confirm", "#runtime-review");
  assert.equal(await page.evaluate(() => commands.some(a => a[0] === "use")), false);
  await page.click("#runtime-apply");
  assert.deepEqual(await page.evaluate(() => commands.find(a => a[0] === "use")),
    ["use", "main-" + "a".repeat(40), "reviewed", JSON.stringify({ city: { tag: "v1.1.0", sha256: "b".repeat(64) } })]);
  await page.waitForSelector("#runtime-rollback");
  await capture(page, "08-switched", "#versions");
  await page.click("#runtime-rollback");
  await page.getByText("Previous runtime restored.").waitFor();
  assert.equal(await page.evaluate(() => commands.filter(a => a[0] === "rollback").length), 1);
  await capture(page, "09-rollback", "#versions");
  await page.click("#releases summary");
  await page.fill("#mod-repo", "owner/city");
  await page.click("#mod-pre");
  await page.click("#mod-find");
  assert.equal(await page.locator("#mod-version option").count(), 1);
  assert.match(await page.textContent("#release-status"), /requires sdk 3/);
  await capture(page, "10-mod-picker", "#releases");
  await page.click("#mod-install");
  assert.deepEqual(await page.evaluate(() => commands.slice(-2)),
    [["list", "owner/city", "prereleases"], ["install", "owner/city", "v1.1.0", "b".repeat(64)]]);
  assert.deepEqual(errors, []);
});

async function controllerPage(t, installed) {
  const browser = await chromium.launch(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : { channel: "chrome" });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  t.after(() => assert.deepEqual(errors, []));
  await page.addInitScript(installBridge);
  if (installed) await page.addInitScript(() => { window.installed = true; });
  await page.goto(pathToFileURL(join(__dirname, "../ui/index.html")).href);
  await page.waitForSelector("#screen-home");
  await page.evaluate(() => pad());
  const press = key => page.evaluate(k => { pad({ [k]: true }); pad(); }, key);
  const focused = selector => page.waitForSelector(selector + ".pad-focus");
  const calls = command => page.evaluate(cmd => window.calls.filter(c => c.cmd === cmd).length, command);
  return { page, press, focused, calls };
}

test("controller-only first start, ISO browser and return from play", async t => {
  const { page, press, focused, calls } = await controllerPage(t, false);
  await focused("#disc-choose");
  await press("accept");
  await focused("#picker-items button");
  await press("accept");
  await page.waitForSelector("#picker-items button:text('Street.ISO')");
  await press("back");
  await page.waitForSelector("#picker-items button:text('Games')");
  await press("accept");
  await page.waitForSelector("#picker-items button:text('Street.ISO')");
  await press("accept");
  await focused("#play");
  assert.equal(await page.inputValue("#disc-path"), "/Games/Street.ISO");
  assert.equal(await calls("choose_disc"), 0);
  assert.equal(await calls("run_setup"), 0);
  await press("start");
  await page.waitForSelector('#setup-progress[aria-valuenow="40"]');
  await page.evaluate(() => finish({ ok: true }));
  await page.waitForSelector('#play-meter [aria-valuenow="50"]');
  await press("accept");
  await page.evaluate(() => { pad({ start: true }); finish({ ok: true }); });
  await page.waitForSelector("#play:enabled");
  await focused("#play");
  await page.evaluate(() => { pad({ start: true }); pad(); });
  assert.equal(await calls("play"), 1);
  await press("accept");
  assert.equal(await calls("play"), 2);
});

test("controller reconnect, mod switch, choices and crash dialog", async t => {
  const { page, press, focused, calls } = await controllerPage(t, true);
  await focused("#play");
  await page.evaluate(() => { pad({ connected: false }); pad({ accept: true }); pad(); });
  assert.equal(await calls("play"), 0);
  await press("previous");
  await focused("#releases summary");
  await press("previous");
  await focused("#mod-known");
  await press("accept");
  await press("down");
  await press("start");
  assert.equal(await calls("play"), 0);
  await press("accept");
  assert.equal(await page.inputValue("#mod-known"), "City Kit");
  await press("right");
  await focused("#mod-add-known");
  await press("accept");
  await page.waitForSelector("#mod-list input:enabled", { state: "attached" });
  await press("back");
  await press("up");
  await press("up");
  await press("up");
  await page.waitForSelector("#mod-list input.pad-focus", { state: "attached" });
  await press("accept");
  await page.waitForSelector("#mod-list input.pad-focus:not(:checked)", { state: "attached" });
  assert.equal(await calls("toggle_mod"), 1);
  await press("start");
  await page.evaluate(() => finish({ ok: false, tail: [], error: { text: "Game stopped" } }));
  await focused("#crash-close");
  await press("previous");
  await focused("#crash-log");
  await press("start");
  assert.equal(await calls("play"), 1);
  await press("back");
  await focused("#play");
  assert(await page.isHidden("#crash"));
});

test("controller routing changes require a fresh press and failed saves restore the selection", async t => {
  const { page, calls } = await controllerPage(t, true);
  await page.click("#controllers summary");
  await page.selectOption("#controller-source", "steam");
  assert.equal(await calls("set_controller_source"), 1);
  assert.match(await page.textContent("#controller-status"), /launcher only/);
  await page.evaluate(() => { window.failSave = true; });
  await page.selectOption("#controller-source", "direct");
  await page.waitForSelector("#controller-error");
  assert.equal(await page.inputValue("#controller-source"), "steam");
  await page.evaluate(() => pad({ source: "steam", start: true }));
  assert.equal(await calls("play"), 0);
  assert.match(await page.textContent("#controller-status"), /Active input .*Steam Input/);
  await page.evaluate(() => { pad({ source: "steam" }); pad({ source: "steam", start: true }); });
  assert.equal(await calls("play"), 1);
});
