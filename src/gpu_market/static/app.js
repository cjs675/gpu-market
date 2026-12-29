const els = {
  liveDot: document.getElementById("liveDot"),
  lastScanText: document.getElementById("lastScanText"),
  refreshBtn: document.getElementById("refreshBtn"),
  themeToggle: document.getElementById("themeToggle"),
  tierStrip: document.getElementById("tierStrip"),
  searchInput: document.getElementById("searchInput"),
  modelSelect: document.getElementById("modelSelect"),
  providerSelect: document.getElementById("providerSelect"),
  locationSelect: document.getElementById("locationSelect"),
  vramSelect: document.getElementById("vramSelect"),
  tierSelect: document.getElementById("tierSelect"),
  sortSelect: document.getElementById("sortSelect"),
  availToggle: document.getElementById("availToggle"),
  availDot: document.getElementById("availDot"),
  resetBtn: document.getElementById("resetBtn"),
  matchCount: document.getElementById("matchCount"),
  sortHint: document.getElementById("sortHint"),
  offersBody: document.getElementById("offersBody"),
  providerList: document.getElementById("providerList"),
};

let availableOnly = true;
let searchTimer = null;

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtPrice(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return n < 1 ? `$${n.toFixed(3)}` : `$${n.toFixed(2)}`;
}

function fmtRelativeTime(iso) {
  if (!iso) return "waiting";
  const secs = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000));
  if (secs < 10) return "just now";
  if (secs < 60) return `${secs}s ago`;
  return `${Math.floor(secs / 60)}m ago`;
}

function sortDescription(val) {
  const map = {
    top_picks: "Grouped by zone (US / EUR / ASIA / OTHER / GLOBAL), best value first",
    price_asc: "Sorted by price/hr ascending",
    price_desc: "Sorted by price/hr descending",
    value_asc: "Sorted by $/GB·hr ascending",
    value_desc: "Sorted by $/GB·hr descending",
    vram_asc: "Sorted by VRAM ascending",
    vram_desc: "Sorted by VRAM descending",
    gpu_asc: "Sorted by model A–Z",
    gpu_desc: "Sorted by model Z–A",
    provider_asc: "Sorted by provider A–Z",
    provider_desc: "Sorted by provider Z–A",
    tflops_desc: "Sorted by TFLOPS descending",
    availability: "Sorted by availability",
    availability_desc: "Sorted by out of stock first",
  };
  return map[val] || "";
}

function syncSortHeaders() {
  const cur = els.sortSelect.value;
  document.querySelectorAll("th.sortable").forEach((th) => {
    const ind = th.querySelector(".sort-ind");
    if (cur === th.dataset.sortAsc) {
      th.classList.add("sort-active");
      if (ind) ind.textContent = "↑";
    } else if (cur === th.dataset.sortDesc) {
      th.classList.add("sort-active");
      if (ind) ind.textContent = "↓";
    } else {
      th.classList.remove("sort-active");
      if (ind) ind.textContent = "";
    }
  });
}

function renderTiers(tiers) {
  if (!Array.isArray(tiers) || tiers.length === 0) return;
  const minValues = { "16 GB+": "16", "24 GB+": "24", "48 GB+": "48", "80 GB+": "80" };
  els.tierStrip.innerHTML = tiers
    .map((t) => {
      const price = t.cheapest_usd_hr != null ? `${fmtPrice(t.cheapest_usd_hr)}/hr` : "—";
      const sub = t.gpu_model
        ? `${esc(t.gpu_model)} · ${esc(t.provider)} (${t.count})`
        : "No stock";
      const v = minValues[t.label] || "0";
      return `
        <div class="summary-cell" data-min-vram="${v}" title="Filter to ${esc(t.label)}">
          <span class="sum-label">${esc(t.label)} floor</span>
          <span class="sum-value num-font">${price}</span>
          <span class="sum-sub">${sub}</span>
        </div>
      `;
    })
    .join("");

  els.tierStrip.querySelectorAll(".summary-cell").forEach((node) => {
    node.addEventListener("click", () => {
      els.vramSelect.value = node.dataset.minVram || "0";
      loadOffers();
    });
  });
}

function renderProviders(summary) {
  const list = summary.providers || [];
  els.providerList.innerHTML = list
    .map((p) => {
      const dot = p.ok ? "dot-avail" : "dot-err";
      const stats = p.ok ? `${p.offer_count} · ${p.latency_ms}ms` : "error";
      return `
        <button class="feed-item" data-provider="${esc(p.provider)}" type="button" title="${esc(p.error || `Filter ${p.provider}`)}">
          <span class="status-dot ${dot}"></span>
          <span>${esc(p.provider)}</span>
          <span class="feed-item-stats num-font">${esc(stats)}</span>
        </button>
      `;
    })
    .join("");

  els.providerList.querySelectorAll(".feed-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prov = btn.dataset.provider || "";
      els.providerSelect.value = els.providerSelect.value === prov ? "" : prov;
      loadOffers();
    });
  });
}

function populateModels(models) {
  if (!Array.isArray(models) || !els.modelSelect) return;
  const current = els.modelSelect.value;
  const nextHtml =
    `<option value="">All models</option>` +
    models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
  if (els.modelSelect.innerHTML !== nextHtml) {
    els.modelSelect.innerHTML = nextHtml;
    if (current && models.includes(current)) {
      els.modelSelect.value = current;
    }
  }
}

function populateLocations(locations) {
  if (!Array.isArray(locations) || !els.locationSelect) return;
  const current = els.locationSelect.value;
  const nextHtml =
    `<option value="">All locations</option>` +
    locations.map((loc) => `<option value="${esc(loc)}">${esc(loc)}</option>`).join("");
  if (els.locationSelect.innerHTML !== nextHtml) {
    els.locationSelect.innerHTML = nextHtml;
    if (current && locations.includes(current)) {
      els.locationSelect.value = current;
    }
  }
}

function renderOffers(offers) {
  if (!offers || offers.length === 0) {
    els.offersBody.innerHTML = `<tr><td colspan="9" class="empty-cell">No offers match the current filters.</td></tr>`;
    return;
  }

  const groupByZone = els.sortSelect.value === "top_picks";
  const zoneLabels = {
    US: "United States",
    EUR: "Europe",
    ASIA: "Asia-Pacific",
    OTHER: "Other regions",
    GLOBAL: "Global / Decentralized",
  };
  const zoneStats = {};
  if (groupByZone) {
    for (const o of offers) {
      const z = o.zone || "GLOBAL";
      if (!zoneStats[z]) zoneStats[z] = { count: 0, minPrice: Infinity };
      zoneStats[z].count += 1;
      if (o.price_usd_hr < zoneStats[z].minPrice) zoneStats[z].minPrice = o.price_usd_hr;
    }
  }

  let lastZone = null;
  const rowsHtml = [];
  for (const o of offers) {
    if (groupByZone) {
      const z = o.zone || "GLOBAL";
      if (z !== lastZone) {
        lastZone = z;
        const st = zoneStats[z];
        const minStr = Number.isFinite(st.minPrice) ? fmtPrice(st.minPrice) : "—";
        rowsHtml.push(`
          <tr class="zone-row">
            <td colspan="9">
              <div class="zone-bar">
                <span class="zone-name">${esc(z)}</span>
                <span class="zone-desc">${esc(zoneLabels[z] || z)}</span>
                <span class="zone-meta num-font">${st.count} offer${st.count === 1 ? "" : "s"} · floor ${minStr}/hr</span>
              </div>
            </td>
          </tr>
        `);
      }
    }

    const mult = o.gpu_count > 1 ? `<span class="gpu-mult num-font">${o.gpu_count}×</span>` : "";
    const vram = o.vram_gb > 0 ? `${Math.round(o.vram_gb)} GB` : "—";
    const ppv = o.price_per_vram != null ? `$${o.price_per_vram.toFixed(4)}` : "—";
    const lowTag =
      o.low_24h != null && o.price_usd_hr <= o.low_24h * 1.001
        ? `<span class="price-low">24h low</span>`
        : "";

    const specs = [];
    if (o.interconnect) specs.push(o.interconnect);
    if (o.tflops != null) specs.push(`${o.tflops} TF`);
    if (o.reliability != null) specs.push(`${o.reliability}%`);

    const locTag = o.region
      ? `<button class="loc-tag" type="button" data-location="${esc(o.region)}" title="Filter by ${esc(o.region)}">${esc(o.region)}</button>`
      : "";
    const specRest = specs.length ? `<span class="spec-rest">${esc(specs.join(" · "))}</span>` : "";
    const specContent = [locTag, specRest].filter(Boolean).join(" ") || "—";

    const dotCls =
      o.availability === "available"
        ? "dot-avail"
        : o.availability === "limited"
          ? "dot-limited"
          : "dot-out";
    const textCls =
      o.availability === "available"
        ? "status-avail"
        : o.availability === "limited"
          ? "status-limited"
          : "status-out";

    let statusLabel = o.availability.replace(/_/g, " ");
    if (o.available_count != null && o.total_count != null && o.total_count > 1) {
      statusLabel = `${o.available_count}/${o.total_count} free`;
    } else if (o.available_count != null && o.available_count > 1) {
      statusLabel = `${o.available_count} free`;
    }

    const linkHtml = o.url
      ? `<a class="ext-link" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>`
      : "—";

    rowsHtml.push(`
      <tr>
        <td>
          <span class="model-cell">
            <span class="model-name">${esc(o.gpu_model)}</span>${mult}
          </span>
        </td>
        <td class="prov-cell">${esc(o.provider)}</td>
        <td class="tier-cell">${esc(o.price_type)}</td>
        <td class="spec-cell num-font">${specContent}</td>
        <td class="num vram-cell num-font">${esc(vram)}</td>
        <td class="num price-cell num-font">${fmtPrice(o.price_usd_hr)}${lowTag}</td>
        <td class="num ppv-cell num-font">${ppv}</td>
        <td>
          <span class="status-cell ${textCls}">
            <span class="status-dot ${dotCls}"></span>
            <span class="num-font">${esc(statusLabel)}</span>
          </span>
        </td>
        <td class="num">${linkHtml}</td>
      </tr>
    `);
  }

  els.offersBody.innerHTML = rowsHtml.join("");

  els.offersBody.querySelectorAll(".loc-tag").forEach((btn) => {
    btn.addEventListener("click", () => {
      const loc = btn.dataset.location || "";
      if (!els.locationSelect) return;
      els.locationSelect.value = els.locationSelect.value === loc ? "" : loc;
      loadOffers();
    });
  });
}

async function loadSummary() {
  try {
    const res = await fetch("/api/summary");
    if (!res.ok) return;
    const data = await res.json();
    renderTiers(data.tiers);
    renderProviders(data);
    populateModels(data.models);
    populateLocations(data.locations);

    if (data.scanning) {
      els.liveDot.className = "status-dot dot-limited";
      els.lastScanText.textContent = "scanning";
    } else if (data.providers_ok > 0) {
      els.liveDot.className = "status-dot dot-avail";
      els.lastScanText.textContent = `${data.providers_ok}/${data.providers_total} online · ${fmtRelativeTime(data.last_scan)}`;
    } else {
      els.liveDot.className = "status-dot dot-err";
      els.lastScanText.textContent = "offline";
    }
  } catch {
    els.liveDot.className = "status-dot dot-err";
    els.lastScanText.textContent = "offline";
  }
}

async function loadOffers() {
  const params = new URLSearchParams();
  if (els.searchInput.value.trim()) params.set("q", els.searchInput.value.trim());
  if (els.modelSelect.value) params.set("model", els.modelSelect.value);
  if (els.providerSelect.value) params.set("provider", els.providerSelect.value);
  if (els.locationSelect && els.locationSelect.value) params.set("location", els.locationSelect.value);
  if (Number(els.vramSelect.value) > 0) params.set("min_vram", els.vramSelect.value);
  if (els.tierSelect.value) params.set("tier", els.tierSelect.value);
  if (availableOnly) params.set("available_only", "true");
  params.set("sort", els.sortSelect.value);

  els.sortHint.textContent = sortDescription(els.sortSelect.value);
  syncSortHeaders();

  try {
    const res = await fetch(`/api/offers?${params.toString()}`);
    if (!res.ok) return;
    const data = await res.json();
    els.matchCount.textContent = `${data.total_matched} offer${data.total_matched === 1 ? "" : "s"}`;
    renderOffers(data.offers);
  } catch {
    els.offersBody.innerHTML = `<tr><td colspan="9" class="empty-cell">Failed to load offers.</td></tr>`;
  }
}

async function triggerRefresh() {
  els.refreshBtn.disabled = true;
  els.refreshBtn.textContent = "Refreshing…";
  try {
    await fetch("/api/refresh", { method: "POST" });
  } catch {
    // ignore cooldown
  } finally {
    await Promise.all([loadSummary(), loadOffers()]);
    setTimeout(() => {
      els.refreshBtn.disabled = false;
      els.refreshBtn.textContent = "Refresh";
    }, 600);
  }
}

function resetFilters() {
  els.searchInput.value = "";
  els.modelSelect.value = "";
  els.providerSelect.value = "";
  if (els.locationSelect) els.locationSelect.value = "";
  els.vramSelect.value = "0";
  els.tierSelect.value = "";
  els.sortSelect.value = "top_picks";
  availableOnly = true;
  els.availToggle.setAttribute("aria-pressed", "true");
  els.availDot.className = "status-dot dot-avail";
  loadOffers();
}

els.searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadOffers, 150);
});
els.modelSelect.addEventListener("change", loadOffers);
els.providerSelect.addEventListener("change", loadOffers);
if (els.locationSelect) els.locationSelect.addEventListener("change", loadOffers);
els.vramSelect.addEventListener("change", loadOffers);
els.tierSelect.addEventListener("change", loadOffers);
els.sortSelect.addEventListener("change", loadOffers);

els.availToggle.addEventListener("click", () => {
  availableOnly = !availableOnly;
  els.availToggle.setAttribute("aria-pressed", String(availableOnly));
  els.availDot.className = availableOnly ? "status-dot dot-avail" : "status-dot dot-out";
  loadOffers();
});

document.querySelectorAll("th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const asc = th.dataset.sortAsc;
    const desc = th.dataset.sortDesc;
    const next = els.sortSelect.value === asc ? desc : asc;
    if (![...els.sortSelect.options].some((o) => o.value === next)) {
      const opt = document.createElement("option");
      opt.value = next;
      opt.textContent = next;
      opt.hidden = true;
      els.sortSelect.appendChild(opt);
    }
    els.sortSelect.value = next;
    loadOffers();
  });
});

els.resetBtn.addEventListener("click", resetFilters);
els.refreshBtn.addEventListener("click", triggerRefresh);
els.themeToggle.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("gpu-market-theme", next);
  } catch (_) {}
});

Promise.all([loadSummary(), loadOffers()]);
setInterval(() => {
  loadSummary();
  loadOffers();
}, 30000);
