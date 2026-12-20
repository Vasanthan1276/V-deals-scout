const test = require("node:test");
const assert = require("node:assert/strict");
const { JSDOM } = require("jsdom");
const code = require("node:fs").readFileSync(require.resolve("../price-watch.js"), "utf8");

const NOW = Date.parse("2026-12-20T00:15:00+08:00");
const hoursAgo = h => new Date(NOW - h * 3600000).toISOString();
const listing = {
  category: "online", name: 'Drone <img src=x>', id: 'test"<a>',
  currency: "SGD", current_price: 479, shipping: 1.99, delivered: 480.99,
  observed_at: hoursAgo(24), availability: "listed",
};
function setup(item = listing, url = "https://example.test/scout/") {
  const dom = new JSDOM("<main></main>", { runScripts: "outside-only", url });
  const win = dom.window, root = win.document.querySelector("main");
  win.Date.now = () => NOW;
  win.eval(code);
  const pw = win.PriceWatch;
  let renders = 0;
  function render() {
    renders++;
    root.innerHTML = pw.summary([item]) + pw.controls(item);
  }
  pw.bind(root, render);
  pw.bind(root, render);
  render();
  const q = selector => root.querySelector(selector);
  function submit(value) {
    const input = q("input");
    input.value = value;
    input.dispatchEvent(new win.Event("input", { bubbles: true }));
    q("form").requestSubmit();
  }
  return { win, pw, q, submit, renders: () => renders };
}

test("a watch with no target survives reload and unwatch removes it", () => {
  const { pw, win, submit, renders, q } = setup();
  assert.equal(pw.isWatched(listing), false);
  submit("");
  assert.equal(renders(), 2);
  assert.equal(pw.isWatched(listing), true);
  assert.equal(pw.isHit(listing), false);
  win.eval(code);
  assert.ok(win.PriceWatch.isWatched(listing));
  q("[data-pw-remove]").click();
  assert.equal(pw.isWatched(listing), false);
  assert.equal(win.localStorage.length, 1);
  assert.equal(win.localStorage.getItem(win.localStorage.key(0)), "{}");
  win.close();
});

test("alerts use the exact delivered amount, ignore other categories and stale listings", () => {
  const { pw, win, submit, q } = setup();
  submit("480.98");
  assert.equal(pw.summary([listing]), "");
  submit("480.99");
  assert.equal(pw.isHit(listing), true);
  assert.ok(q("[data-open-watch]"));
  assert.equal(q("img"), null);
  assert.match(q(".pw-banner").textContent, /S\$480.99/);
  for (const patch of [
    { saved_snapshot: true }, { check_failed: true }, { shipping: null },
    { observed_at: hoursAgo(37) }, { observed_at: hoursAgo(-1) },
    { observed_at: null }, { currency: "USD" }, { delivered: null },
    { availability: "unknown" }, { availability: "out_of_stock" },
    { category: "hotel" }, { id: "other" }, { is_demo: true }, { delivered: 479 },
  ]) assert.equal(pw.isHit({ ...listing, ...patch }), false, JSON.stringify(patch));
  submit("0");
  assert.ok(pw.isHit(listing));
  submit("");
  assert.equal(q(".pw-banner"), null);
  assert.equal(pw.isWatched(listing), true);
  win.close();
});

test("7, 30 and 90 days use SGT calendar boundaries, skip gaps and filter invalid values", () => {
  const history = [
    ["2026-09-21", 3], ["2026-09-22", 4], ["2026-11-21", 5],
    ["2026-12-13", 6], ["2026-12-14", 7], ["2026-12-19", 8],
    ["2026-12-20", 9], ["2026-12-21", 10], ["invalid", 11],
    ["2026-12-17", null], ["2026-12-18", 1, null],
  ].map(([date, price, shipping = 1]) => ({ date, price, shipping }));
  const { q, win } = setup({ ...listing, history });
  const select = q("select");
  for (const [period, count] of [[30, 5], [7, 3], [90, 6]]) {
    select.value = String(period);
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    assert.equal(q("svg").querySelectorAll("circle").length, count);
    assert.equal(q("ul").querySelectorAll("li").length, count);
    if (period === 7) {
      assert.equal(q("svg").querySelectorAll("line").length, 1);
      assert.match(q(".pw-chart").textContent, /Low S\$8.00 · High S\$10.00/);
    }
  }
  win.close();
});

test("no invented trend with zero or one sample, and storage errors are explicit", () => {
  const { pw, win, q, submit } = setup(listing, "about:blank");
  assert.match(q(".pw-chart").textContent, /No prices/);
  submit("500");
  assert.equal(pw.isHit(listing), true);
  assert.match(q(".pw-error").textContent, /until reload/);
  const html = pw.controls({ ...listing, history: [{ date: "2026-12-19", price: 10, shipping: null }] });
  assert.match(html, /One observation/);
  assert.match(html, /without shipping/);
  assert.doesNotMatch(html, /<svg/);
  win.close();
});

test("watch targets remain separate from saved cards, survive bad writes and refresh across tabs", () => {
  const { pw, win, submit, q } = setup();
  const storage = win.localStorage;
  const key = "vv-scout-price-watch-v1";
  storage.setItem("vv-scout-saved-v1", "{}");
  storage.setItem(key, JSON.stringify({ [listing.id]: 49900 }));
  win.dispatchEvent(new win.StorageEvent("storage", { key }));
  assert.ok(pw.isHit(listing));
  const before = storage.getItem(key);
  win.Storage.prototype.setItem = () => { throw new Error("No space"); };
  submit("455");
  assert.equal(pw.isHit(listing), false);
  assert.equal(storage.getItem(key), before);
  assert.equal(storage.getItem("vv-scout-saved-v1"), "{}");
  assert.match(q(".pw-error").textContent, /until reload/);
  win.close();
});

test("Node API loads without a DOM and ignores other categories", () => {
  const watch = require("../price-watch.js");
  assert.equal(watch.controls({ category: "sale" }), "");
  assert.equal(watch.isWatched({ category: "hotel" }), false);
  assert.equal(watch.summary([]), "");
});
