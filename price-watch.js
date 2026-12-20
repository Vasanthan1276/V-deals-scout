/* Online Tech. Watch targets are local to this browser, never part of the feed. */
(function (root, create) {
  if (typeof module === "object" && module.exports) module.exports = create(root);
  else root.PriceWatch = create(root);
})(globalThis, function (host) {
  "use strict";

  const key = "vv-scout-price-watch-v1";
  const dayMs = 86400000;
  const windows = [7, 30, 90];
  const periods = new Map();
  const series = new Map();
  const bound = new WeakSet();
  const escape = (s) => String(s).replace(/[&<>"']/g, (v) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[v]);
  const cash = (cents) => "S$" + (cents / 100).toFixed(2);
  const amount = (n) => Number.isFinite(n) && n >= 0 && Number.isSafeInteger(Math.round(n * 100));
  const cents = (n) => Math.round(n * 100);
  const day = (n) => new Date(n * dayMs).toISOString().slice(0, 10);
  const dateLabel = (n) => new Date(n * dayMs).toLocaleDateString("en-GB", {
    timeZone: "UTC", day: "numeric", month: "short",
  });

  // Values are whole cents, or null for a watch without a target.
  let localOnly = false;
  function load(fallback = new Map()) {
    try {
      const raw = host.localStorage.getItem(key);
      const saved = raw === null ? {} : JSON.parse(raw);
      if (!saved || typeof saved !== "object" || Array.isArray(saved) ||
          Object.values(saved).some(v => v !== null && !(Number.isSafeInteger(v) && v > 0)))
        throw Error("Invalid watchlist");
      return new Map(Object.entries(saved));
    } catch {
      localOnly = true;
      return fallback;
    }
  }
  let watches = load();
  function persist(id, target) {
    if (!localOnly) watches = load(watches);
    if (target === undefined) watches.delete(id);
    else watches.set(id, target);
    if (!localOnly) {
      try {
        host.localStorage.setItem(key, JSON.stringify(Object.fromEntries(watches)));
      } catch {
        localOnly = true;
      }
    }
  }
  const isWatched = (item) => item.category === "online" && watches.has(item.id);
  function canAlert(item) {
    const age = Date.now() - Date.parse(item.observed_at);
    return item.category === "online" && item.currency === "SGD" &&
      !item.saved_snapshot && !item.check_failed && !item.is_demo &&
      item.availability === "listed" && age >= 0 && age <= 36 * 3600000 &&
      amount(item.current_price) && item.current_price > 0 && amount(item.shipping) &&
      amount(item.delivered) && cents(item.delivered) === cents(item.current_price) + cents(item.shipping);
  }
  function isHit(item) {
    const target = watches.get(item.id);
    return target != null && canAlert(item) && cents(item.delivered) <= target;
  }
  function summary(items) {
    const hits = items.filter(isHit);
    if (!hits.length) return "";
    const names = hits.slice(0, 2).map(i => escape(i.name) + " · " + cash(cents(i.delivered)));
    return `<div class="pw-banner">
      <div role="status"><strong>${hits.length === 1 ? "Price target reached" : hits.length + " price targets reached"}</strong>
      <div>${names.join(" &nbsp; / &nbsp; ")}${hits.length > 2 ? " +" + (hits.length - 2) + " more" : ""}</div></div>
      <button type="button" data-open-watch>View watchlist</button></div>`;
  }

  function observations(history) {
    const days = new Map();
    for (const row of Array.isArray(history) ? history : []) {
      if (!row || !amount(row.price) || !row.price || !/^\d{4}-\d{2}-\d{2}$/.test(row.date)) continue;
      const n = Date.parse(row.date) / dayMs;
      if (!Number.isInteger(n) || day(n) !== row.date) continue;
      const price = cents(row.price);
      days.set(n, { n, price, total: amount(row.shipping) ? price + cents(row.shipping) : null });
    }
    return [...days.values()].sort((a, b) => a.n - b.n);
  }
  function chart(id, period) {
    const end = Math.floor((Date.now() + 8 * 3600000) / dayMs); // SGT day
    const start = end - period + 1;
    const rows = series.get(id).filter(r => r.n >= start && r.n <= end);
    if (!rows.length) return `No prices recorded in the last ${period} days.`;
    const delivered = rows.filter(r => r.total != null);
    // Never combine product-only and delivered prices on a single line.
    const points = delivered.length ? delivered : rows;
    const basis = delivered.length ? "Estimated delivered price" : "Item price without shipping";
    const prices = points.map(r => r.total ?? r.price);
    const omitted = delivered.length && delivered.length < rows.length
      ? "<div>Dates without shipping costs are excluded.</div>" : "";
    if (points.length === 1) {
      return `<strong>${cash(prices[0])} · ${dateLabel(points[0].n)}</strong>
        <div>${basis}. One observation so far.</div>${omitted}`;
    }
    const low = Math.min(...prices), high = Math.max(...prices);
    const range = `Low ${cash(low)} · High ${cash(high)}`;
    const coords = points.map(({ n }, i) => ({
      x: 4 + 292 * (n - start) / (period - 1),
      y: high === low ? 34 : 62 - 56 * (prices[i] - low) / (high - low),
    }));
    const plot = coords.map(({ x, y }, i) => {
      const prev = coords[i - 1];
      // A failed or missing check leaves a visible gap.
      const line = i && points[i].n === points[i - 1].n + 1
        ? `<line x1="${prev.x}" y1="${prev.y}" x2="${x}" y2="${y}" />` : "";
      return line + `<circle cx="${x}" cy="${y}" r="2.2"><title>${day(points[i].n)} · ${cash(prices[i])}</title></circle>`;
    }).join("");
    const pricesByDate = points.map(({n}, i) =>
      `<li><time datetime="${day(n)}">${day(n)}</time> ${cash(prices[i])}</li>`).join("");
    return `<div>${basis}</div><strong>${range}</strong>
      <svg viewBox="0 0 300 68" role="img" aria-label="${basis}, ${period} days. ${range}. Daily values below.">${plot}</svg>
      <div class="pw-axis"><span>${dateLabel(start)}</span><span>${dateLabel(end)}</span></div>${omitted}
      <details><summary>${points.length} daily prices</summary><ul tabindex="0" aria-label="Prices by Singapore date">${pricesByDate}</ul></details>`;
  }

  function controls(item) {
    if (item.category !== "online" || !item.id) return "";
    const id = item.id, watched = isWatched(item), target = watches.get(id);
    const period = periods.get(id) || 30;
    series.set(id, observations(item.history));
    const hit = isHit(item);
    const note = target == null
      ? (watched ? "Watching in this browser. Add a target to see alerts." : "Target includes delivery. Alerts appear on this page in this browser.")
      : hit ? "Target reached · " + cash(cents(item.delivered)) + " estimated with delivery"
        : canAlert(item) ? "Watching · Alert here at " + cash(target) + " delivered or less."
        : "Watching · Alerts paused until a fresh listing confirms the delivered price.";
    return `<div class="pw" data-pw-id="${escape(id)}">
      <details class="pw-history">
        <summary>Price history</summary>
        <label>Period <select data-pw-period>${windows.map(n =>
          `<option value="${n}"${period === n ? " selected" : ""}>${n} days</option>`).join("")}</select></label>
        <div class="pw-chart" aria-live="polite">${chart(id, period)}</div>
      </details>
      <form autocomplete="off" aria-label="Watch ${escape(item.name)}">
        <label>Target (S$)
          <input data-pw-target type="text" inputmode="decimal" placeholder="Optional" maxlength="12"
            pattern="[0-9]+([.][0-9]{1,2})?" title="Use a positive amount with up to two decimal places"
            value="${target == null ? "" : (target / 100).toFixed(2)}">
        </label>
        <button type="submit">${watched ? "Update" : "Watch"}</button>
        ${watched ? '<button type="button" data-pw-remove>Unwatch</button>' : ""}
      </form>
      <div class="pw-note${hit ? " pw-hit" : ""}" role="status">${note}</div>
      ${localOnly ? '<div class="pw-error" role="alert">Watchlist storage unavailable. Changes last until reload.</div>' : ""}
    </div>`;
  }

  function bind(root, callback) {
    if (bound.has(root)) return;
    bound.add(root);
    function change(panel, target) {
      const id = panel.dataset.pwId;
      const open = panel.querySelector(".pw-history").open;
      persist(id, target);
      callback();
      const next = [...root.querySelectorAll("[data-pw-id]")].find(el => el.dataset.pwId === id);
      if (next) {
        next.querySelector(".pw-history").open = open;
        next.querySelector('button[type="submit"]').focus({ preventScroll: true });
      }
    }
    root.addEventListener("submit", e => {
      const panel = e.target.closest("[data-pw-id]");
      if (!panel) return;
      e.preventDefault();
      const input = panel.querySelector("[data-pw-target]");
      const value = input.value;
      const target = value === "" ? null : cents(Number(value));
      if (target !== null && (!/^\d+([.]\d{1,2})?$/.test(value) ||
          !Number.isSafeInteger(target) || target <= 0)) {
        input.setCustomValidity("Enter a positive SGD amount or leave the target blank.");
        input.reportValidity();
        return;
      }
      change(panel, target);
    });
    root.addEventListener("input", e => {
      if (e.target.matches("[data-pw-target]")) e.target.setCustomValidity("");
    });
    root.addEventListener("click", e => {
      const remove = e.target.closest("[data-pw-remove]");
      if (remove) change(remove.closest("[data-pw-id]"), undefined);
    });
    root.addEventListener("change", e => {
      if (!e.target.matches("[data-pw-period]")) return;
      const panel = e.target.closest("[data-pw-id]");
      const id = panel.dataset.pwId, period = Number(e.target.value);
      if (!windows.includes(period)) return;
      periods.set(id, period);
      panel.querySelector(".pw-chart").innerHTML = chart(id, period);
    });
    host.addEventListener?.("storage", e => {
      if (!localOnly && (e.key === key || e.key === null)) {
        watches = load(watches);
        callback();
      }
    });
  }
  return { controls, summary, isWatched, isHit, bind };
});
