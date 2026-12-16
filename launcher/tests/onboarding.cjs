// Exercise the actual page with a stand-in for the Tauri command bridge. No ISO, network or GPU.
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { pathToFileURL } = require("node:url");
const { join } = require("node:path");
const { chromium } = require("playwright-core");

function installBridge() {
  const mods = [];
  window.calls = [];
  window.__TAURI__ = { core: {
    Channel: class {},
    async invoke(cmd, args) {
      window.calls.push({ cmd, args });
      switch (cmd) {
        case "app_info": return { launcher_version: "test", host: { device: "PC" }, settings: { setup_done: false } };
        case "system_check": return { ok: true, items: [] };
        case "check_update": return null;
        case "choose_disc": return "C:\\Games\\game test.iso";
        case "list_mods": return { ok: !mods.some(m => m.enabled && m.errors?.length), result: { mods } };
        case "known_mods": return [];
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
  await page.click("#disc-choose");
  await page.click("#mod-add-folder");
  await page.click(".switch span");
  assert.equal(await page.isChecked("#mod-list input"), false);
  await page.click("#play");
  await page.waitForSelector('#setup-progress[aria-valuenow="40"]');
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
  await page.getByText("Start without mods").click();
  await page.evaluate(() => finish({ ok: true }));
  const calls = await page.evaluate(() => window.calls);
  assert(!calls.some(c => c.cmd === "check_disc"));
  assert.deepEqual(calls.filter(c => c.cmd === "run_setup").map(c => c.args.path),
    ["C:\\Games\\game test.iso", "C:\\Games\\game test.iso", "C:\\My folder\\my iso.iso"]);
  assert.deepEqual(calls.filter(c => c.cmd === "play").map(c => c.args.withoutMods), [false, true]);
  assert.deepEqual(errors, []);
});
