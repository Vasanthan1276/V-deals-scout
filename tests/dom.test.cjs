const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { JSDOM, VirtualConsole } = require("jsdom");
const F = require("./fixtures/review.json");
// Published feeds change daily. Exercise a stable dashboard subset, a larger
// hotel file, and a fixed Singapore date inside the fixture's stay window.
const checked = "2026-12-20T08:30:00+08:00";
const hotels = {
  updated_at: checked,
  items: [F.hotel_peer, F.hotel_history],
};
const payload = {
  updated_at: checked,
  stats: { availability_results: hotels.items.length },
  items: [F.up_to, F.one_for_one, F.hotel_peer, ...F.ideas],
};
const bestCount = payload.items.filter((item) => !item.exclude_from_best).length;

async function app(options = {}) {
  const html = fs
    .readFileSync(options.legacy ? "old-dashboard.html" : "index.html", "utf8")
    .replace(/<script[^>]+src=[^>]+><\/script>/g, "");
  const dom = new JSDOM(html, {
    url: "https://fixture.example/",
    runScripts: "outside-only",
    pretendToBeVisual: true,
    virtualConsole: new VirtualConsole(),
  });
  const w = dom.window;
  w.Date = class extends w.Date {
    constructor(...args) {
      super(...(args.length ? args : [checked]));
    }
    static now() {
      return Date.parse(checked);
    }
  };
  const errors = [];
  w.addEventListener("error", (e) => errors.push(e.message));
  w.fetch = async (url) => {
    const name = url.split("?")[0];
    if (name === "data/deals.json" && options.fail) throw Error("offline");
    const data = {
      "data/deals.json": options.payload || payload,
      "data/hotels.json": options.hotels || hotels,
      "data/scan-status.json": options.status,
      "data/discovery.json": options.discovery,
      "data/online-tech.json": options.online,
    }[name];
    return {
      ok: Boolean(data),
      status: data ? 200 : 404,
      json: async () => structuredClone(data),
    };
  };
  if (options.saved)
    w.localStorage.setItem("vv-scout-saved-v1", JSON.stringify(options.saved));
  w.eval(fs.readFileSync("scout-core.js", "utf8"));
  if (fs.existsSync("price-watch.js"))
    w.eval(fs.readFileSync("price-watch.js", "utf8"));
  w.eval(fs.readFileSync("app.js", "utf8"));
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(errors, []);
  return dom;
}
function change(w, id, value) {
  const el = w.document.getElementById(id);
  el.value = value;
  el.dispatchEvent(new w.Event("input", { bubbles: true }));
}
test("initial load, all hotels, up-to wording, idea caveat and dialog accessible name", async () => {
  const dom = await app();
  const w = dom.window,
    d = w.document;
  assert.equal(d.querySelectorAll(".card").length, bestCount);
  const sale = [...d.querySelectorAll(".card")].find((c) =>
    c.textContent.includes("Under Armour"),
  );
  assert.match(sale.textContent, /Up to 70% off/);
  assert.match(sale.textContent, /Ongoing promotion/);
  d.querySelector('[data-filter="hotel"]').click();
  assert.equal(d.querySelectorAll(".card").length, hotels.items.length);
  assert.match(
    d.querySelector("#view-status").textContent,
    /2 hotel results loaded of 2/,
  );
  change(w, "search", "Adiwana");
  const button = d.querySelector(".score-button");
  button.click();
  const dialog = d.querySelector("dialog");
  assert.equal(dialog.getAttribute("aria-labelledby"), "score-dialog-title");
  assert.match(dialog.textContent, /Same-date peer bonus\s+\+25/);
  assert.match(dialog.textContent, /Final score: 72\/100/);
  assert.equal(
    dialog
      .querySelector('[aria-label="Close scoring details"]')
      .hasAttribute("autofocus"),
    true,
  );
  change(w, "search", "");
  d.querySelector('[data-filter="idea"]').click();
  assert.ok(d.querySelectorAll(".note-warning").length);
  assert.match(d.querySelector("#deals").textContent, /Adiwana|Dusit/);
  assert.match(d.querySelector("#deals").textContent, /2027/);
  dom.window.close();
});
test("save reload dismiss restore and saved snapshot", async () => {
  let dom = await app();
  let w = dom.window,
    d = w.document;
  d.querySelector(".save-button").click();
  const stored = JSON.parse(w.localStorage.getItem("vv-scout-saved-v1"));
  assert.equal(Object.keys(stored).length, 1);
  dom.window.close();
  dom = await app({ saved: stored });
  w = dom.window;
  d = w.document;
  change(w, "list-mode", "saved");
  assert.equal(d.querySelectorAll(".card").length, 1);
  assert.match(d.querySelector(".save-button").textContent, /Saved/);
  d.querySelector(".dismiss-button").click();
  assert.equal(d.querySelectorAll(".card").length, 0);
  change(w, "list-mode", "dismissed");
  assert.equal(d.querySelectorAll(".card").length, 1);
  d.querySelector(".dismiss-button").click();
  assert.equal(d.querySelectorAll(".card").length, 0);
  dom.window.close();
  dom = await app({
    saved: stored,
    payload: { items: [], stats: {} },
    hotels: { items: [] },
  });
  w = dom.window;
  d = w.document;
  change(w, "list-mode", "saved");
  assert.match(d.querySelector("#deals").textContent, /Saved snapshot/);
  dom.window.close();
});
test("loading error is not empty scan; retry exists", async () => {
  const dom = await app({ fail: true });
  const d = dom.window.document;
  assert.match(
    d.querySelector("#empty").textContent,
    /page-loading error, not an empty scan/,
  );
  assert.ok(d.querySelector("#retry-load"));
  assert.equal(d.querySelectorAll(".card").length, 0);
  dom.window.close();
});
test("successful empty, failed-retained and stale source UI", async () => {
  const dom = await app({
    payload: { items: [], stats: {}, updated_at: "2026-01-01T07:00:00+08:00" },
    hotels: { items: [] },
    status: {
      sources: {
        hotels: { state: "failed_retained" },
        food: { state: "empty" },
        sales: { state: "partial" },
      },
    },
  });
  const text = dom.window.document.querySelector("#source-health").textContent;
  assert.match(text, /Refresh failed/);
  assert.match(text, /no qualifying results/);
  assert.match(text, /stale/);
  assert.match(text, /Singapore|Partial/);
  dom.window.close();
});
test("unknown fields and unsafe HTML render safely", async () => {
  const dom = await app({
    payload: {
      items: [
        {
          id: "x",
          category: "food",
          name: "<img src=x onerror=alert(1)>",
          deal_score: 10,
          url: "javascript:alert(1)",
        },
      ],
    },
    hotels: { items: [] },
  });
  const d = dom.window.document;
  assert.equal(d.querySelectorAll(".card img").length, 0);
  assert.equal(d.querySelectorAll(".card .action").length, 0);
  assert.match(d.querySelector(".card").textContent, /ExpiryUnknown/);
  dom.window.close();
});
test("old layout uses corrected shared behavior and link back", async () => {
  const dom = await app({ legacy: true });
  assert.ok(dom.window.document.body.classList.contains("legacy-layout"));
  assert.equal(
    dom.window.document.querySelector(".layout-link").getAttribute("href"),
    "index.html",
  );
  assert.equal(dom.window.document.querySelectorAll(".card").length, bestCount);
  dom.window.close();
});
test("mixed hotel snapshots fall back visibly to the dashboard subset", async () => {
  const dom = await app({
    hotels: { ...hotels, updated_at: "2000-01-01T00:00:00Z" },
  });
  const d = dom.window.document;
  d.querySelector('[data-filter="hotel"]').click();
  assert.equal(
    d.querySelectorAll(".card").length,
    payload.items.filter((item) => item.category === "hotel").length,
  );
  assert.match(d.querySelector("#view-status").textContent, /dashboard subset/);
  dom.window.close();
});

test("weekly order and New only use first sightings and exclude expired offers", async () => {
  const sale = (id, name, deal_score, valid_until = null) => ({
    ...F.up_to, id, name, deal_score, valid_until, observed_at: checked,
  });
  const offers = [
    sale("early", "Earlier campaign", 99),
    sale("recent", "New campaign", 74),
    sale("ended", "Expired campaign", 100, "2026-12-19"),
  ];
  const dom = await app({
    payload: { updated_at: checked, items: offers },
    hotels: { updated_at: checked, items: [] },
    discovery: {
      updated_at: checked,
      items: {
        early: { first_seen: "2026-12-13T23:59:59+08:00" },
        recent: { first_seen: "2026-12-14T00:00:00+08:00" },
        ended: { first_seen: "2026-12-19T09:30:00+08:00" },
      },
    },
  });
  const w = dom.window, d = w.document;
  const names = () => [...d.querySelectorAll("#deals .card h2")].map((e) =>
    e.textContent.trim(),
  );
  assert.equal(d.querySelector("#sort").value, "weekly");
  assert.deepEqual(names(), ["New campaign", "Earlier campaign"]);
  d.querySelector('[data-filter="sale"]').click();
  assert.deepEqual(names(), ["New campaign", "Earlier campaign"]);
  d.querySelector("#new-only").click();
  assert.deepEqual(names(), ["New campaign"]);
  d.querySelector("#new-only").click();
  change(w, "sort", "score");
  assert.deepEqual(names(), ["Earlier campaign", "New campaign"]);
  dom.window.close();
});

test("new dates carry through to a hotel-derived Idea", async () => {
  const dom = await app({
    discovery: {
      updated_at: checked,
      items: {
        [F.hotel_peer.id]: { first_seen: checked, new_dates: true },
        [F.hotel_history.id]: { first_seen: null },
      },
    },
  });
  const d = dom.window.document;
  for (const category of ["hotel", "idea"]) {
    d.querySelector(`[data-filter="${category}"]`).click();
    if (!d.querySelector("#new-only").checked)
      d.querySelector("#new-only").click();
    const cards = d.querySelectorAll("#deals .card");
    assert.equal(cards.length, 1);
    assert.match(cards[0].textContent, /Adiwana/);
    assert.match(cards[0].textContent, /new dates/i);
  }
  dom.window.close();
});

test("Online Tech links to the exact variant and includes shipping in the total", async () => {
  const item = {
    id: "example-motion",
    category: "online",
    name: "DJI Neo Motion Fly More Combo",
    source: "Lazada Singapore",
    seller: "DJI Singapore",
    variant: "Neo Motion FMC",
    url: "https://fixture.example/neo?variant=motion",
    subcategory: "drones",
    currency: "SGD",
    current_price: 479,
    shipping: 1.99,
    delivered: 480.99,
    availability: "listed",
    observed_at: checked,
    reference: 579,
    exclude_from_best: true,
    history: [{ date: "2026-12-20", price: 479, shipping: 1.99 }],
  };
  for (const legacy of [false, true]) {
    const dom = await app({ legacy, online: { updated_at: checked, items: [item] } });
    const w = dom.window, d = w.document;
    d.querySelector('[data-filter="online"]').click();
    const cards = d.querySelectorAll("#deals .card");
    assert.equal(cards.length, 1);
    assert.match(cards[0].textContent, /DJI Neo Motion/);
    assert.match(cards[0].textContent, /480\.99/);
    assert.equal(cards[0].querySelector(".action").href, item.url);
    assert.ok(d.querySelector('#list-mode option[value="watch"]'));
    change(w, "list-mode", "watch");
    assert.equal(d.querySelectorAll("#deals .card").length, 0);
    dom.window.close();
  }
});

test("missing optional discovery and tech files leave the original feeds usable", async () => {
  const dom = await app();
  const d = dom.window.document;
  d.querySelector('[data-filter="online"]').click();
  assert.equal(d.querySelectorAll("#deals .card").length, 0);
  d.querySelector('[data-filter="sale"]').click();
  assert.match(d.querySelector("#deals").textContent, /Under Armour/);
  d.querySelector('[data-filter="all"]').click();
  assert.equal(d.querySelectorAll("#deals .card").length, bestCount);
  dom.window.close();
});
