const els = {
  liveDot: document.getElementById("liveDot"),
  lastScanText: document.getElementById("lastScanText"),
  refreshBtn: document.getElementById("refreshBtn"),
  refreshIcon: document.getElementById("refreshIcon"),
  themeToggle: document.getElementById("themeToggle"),
  tierStrip: document.getElementById("tierStrip"),
  searchInput: document.getElementById("searchInput"),
  modelSelect: document.getElementById("modelSelect"),
  providerSelect: document.getElementById("providerSelect"),
  vramSelect: document.getElementById("vramSelect"),
  tierSelect: document.getElementById("tierSelect"),
  sortSelect: document.getElementById("sortSelect"),
  availToggle: document.getElementById("availToggle"),
  availDot: document.getElementById("availDot"),
  resetBtn: document.getElementById("resetBtn"),
  matchCount: document.getElementById("matchCount"),
  metaHint: document.getElementById("metaHint"),
  offersBody: document.getElementById("offersBody"),
  feedSummary: document.getElementById("feedSummary"),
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
  if (n < 1) return `$${n.toFixed(3)}`;
  return `$${n.toFixed(2)}`;
}

function fmtRelativeTime(iso) {
  if (!iso) return "waiting for scan...";
  const secs = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000));
  if (secs < 10) return "updated just now";
  if (secs < 60) return `updated ${secs}s ago`;
  const mins = Math.floor(secs / 60);
  return `updated ${mins}m ago`;
}

function sortLabel(val) {
  const map = {
    price_asc: "Sorted by hourly USD rate (least expensive first)",
    price_desc: "Sorted by hourly USD rate (most expensive first)",
    value_asc: "Sorted by $/GB·hr (best value first)",
    value_desc: "Sorted by $/GB·hr (highest first)",
    vram_asc: "Sorted by VRAM (low → high)",
    vram_desc: "Sorted by VRAM (high → low)",
    gpu_asc: "Sorted by GPU model (A → Z)",
    gpu_desc: "Sorted by GPU model (Z → A)",
    provider_asc: "Sorted by provider (A → Z)",
    provider_desc: "Sorted by provider (Z → A)",
    tflops_desc: "Sorted by compute throughput (TFLOPS)",
    availability: "Sorted by availability (in stock first)",
    availability_desc: "Sorted by availability (out of stock first)",
  };
  return map[val] || "";
}

function syncSortHeaders() {
  const cur = els.sortSelect.value;
  document.querySelectorAll("th.sortable").forEach((th) => {
    const asc = th.dataset.sortAsc;
    const desc = th.dataset.sortDesc;
    const ind = th.querySelector(".sort-ind");
    if (cur === asc) {
      th.classList.add("sort-active");
      if (ind) ind.textContent = "↑";
    } else if (cur === desc) {
      th.classList.add("sort-active");
      if (ind) ind.textContent = "↓";
    } else {
      th.classList.remove("sort-active");
      if (ind) ind.textContent = "↕";
    }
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

function renderTiers(tiers) {
  if (!Array.isArray(tiers) || tiers.length === 0) return;
  const minValues = { "16 GB+": "16", "24 GB+": "24", "48 GB+": "48", "80 GB+": "80" };
  els.tierStrip.innerHTML = tiers
    .map((t) => {
      const price = t.cheapest_usd_hr != null ? `${fmtPrice(t.cheapest_usd_hr)}/hr` : "—";
      const meta = t.gpu_model
        ? `${esc(t.gpu_model)} · ${esc(t.provider)} (${t.count})`
        : "no live stock";
      const vramVal = minValues[t.label] || "0";
      return `
        <div class="tier-item" data-min-vram="${vramVal}" title="Filter to ${esc(t.label)}">
          <span class="label">${esc(t.label)} FLOOR</span>
          <span class="tier-price mono">${price}</span>
          <span class="tier-meta">${meta}</span>
        </div>
      `;
    })
    .join("");

  els.tierStrip.querySelectorAll(".tier-item").forEach((node) => {
    node.addEventListener("click", () => {
      els.vramSelect.value = node.dataset.minVram || "0";
      loadOffers();
    });
  });
}

function renderProviders(summary) {
  const list = summary.providers || [];
  els.feedSummary.textContent = `${summary.providers_ok || 0}/${summary.providers_total || 0} online · ${summary.available_offers || 0} in stock`;
  els.providerList.innerHTML = list
    .map((p) => {
      const dotClass = p.ok ? "dot-green" : "dot-orange";
      const right = p.ok
        ? `${p.offer_count} · ${p.latency_ms}ms`
        : "error";
      const title = p.error ? esc(p.error) : `Fetched ${p.offer_count} offers in ${p.latency_ms}ms`;
      return `
        <div class="provider-row" title="${title}">
          <span class="provider-row-left">
            <span class="dot ${dotClass}"></span>
            ${esc(p.provider)}
          </span>
          <span class="provider-row-right mono">${esc(right)}</span>
        </div>
      `;
    })
    .join("");
}

function renderOffers(offers) {
  if (!offers || offers.length === 0) {
    els.offersBody.innerHTML = `<tr><td colspan="8" class="empty-cell">No GPU offers match your filters.</td></tr>`;
    return;
  }

  els.offersBody.innerHTML = offers
    .map((o) => {
      const subParts = [o.interconnect, o.architecture].filter(Boolean);
      const countBadge = o.gpu_count > 1 ? `<span class="count-tag">${o.gpu_count}x</span>` : "";
      const vramStr = o.vram_gb > 0 ? `${Math.round(o.vram_gb)} GB` : "—";
      const ppvStr = o.price_per_vram != null ? `$${o.price_per_vram.toFixed(4)}` : "—";

      const specParts = [];
      if (o.region) specParts.push(o.region);
      if (o.reliability != null) specParts.push(`${o.reliability}% rel`);
      if (o.tflops != null) specParts.push(`${o.tflops} TF`);
      if (o.cpu_cores != null) specParts.push(`${Math.round(o.cpu_cores)}c`);
      if (o.ram_gb != null) specParts.push(`${Math.round(o.ram_gb)}G RAM`);
      if (o.storage) specParts.push(o.storage);

      const dotClass =
        o.availability === "available"
          ? "dot-green"
          : o.availability === "limited"
            ? "dot-amber"
            : "dot-muted";
      let statusText = o.availability.replace(/_/g, " ");
      if (o.available_count != null && o.total_count != null && o.total_count > 1) {
        statusText = `${o.available_count}/${o.total_count} free`;
      } else if (o.available_count != null && o.available_count > 1) {
        statusText = `${o.available_count} free`;
      }

      const deltaHtml =
        o.low_24h != null && o.price_usd_hr <= o.low_24h * 1.001
          ? `<div class="price-delta mono">24h low</div>`
          : "";

      const linkHtml = o.url
        ? `<a class="lg-btn lg-btn-sm" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer"><span class="lg-glare" aria-hidden="true"></span><span class="lg-content">Open ↗</span></a>`
        : "";

      return `
        <tr>
          <td>
            <div class="gpu-name">${esc(o.gpu_model)} ${countBadge}</div>
            ${subParts.length ? `<div class="subline">${esc(subParts.join(" · "))}</div>` : ""}
          </td>
          <td>
            <div class="provider-name">${esc(o.provider)}</div>
            <div class="type-tag">${esc(o.price_type)}</div>
          </td>
          <td class="num mono">${esc(vramStr)}</td>
          <td class="num">
            <div class="price-main mono">${fmtPrice(o.price_usd_hr)}<span class="price-unit">/hr</span></div>
            ${deltaHtml}
          </td>
          <td class="num mono" style="color: var(--text-secondary); font-size: 12px;">${ppvStr}</td>
          <td class="specs-cell">${esc(specParts.join(" · ") || "—")}</td>
          <td>
            <span class="status-cell">
              <span class="dot ${dotClass}"></span>
              <span class="mono">${esc(statusText)}</span>
            </span>
          </td>
          <td class="action-col">${linkHtml}</td>
        </tr>
      `;
    })
    .join("");

  if (window.bindLiquidButtons) {
    window.bindLiquidButtons(els.offersBody);
  }
}

async function loadSummary() {
  try {
    const res = await fetch("/api/summary");
    if (!res.ok) return;
    const data = await res.json();
    renderTiers(data.tiers);
    renderProviders(data);
    populateModels(data.models);

    if (data.scanning) {
      els.liveDot.className = "dot dot-amber";
      els.lastScanText.textContent = "scanning...";
    } else if (data.providers_ok > 0) {
      els.liveDot.className = "dot dot-green";
      els.lastScanText.textContent = fmtRelativeTime(data.last_scan);
    } else {
      els.liveDot.className = "dot dot-orange";
      els.lastScanText.textContent = "feeds offline";
    }
  } catch {
    els.liveDot.className = "dot dot-orange";
    els.lastScanText.textContent = "connection lost";
  }
}

async function loadOffers() {
  const params = new URLSearchParams();
  if (els.searchInput.value.trim()) params.set("q", els.searchInput.value.trim());
  if (els.modelSelect && els.modelSelect.value) params.set("model", els.modelSelect.value);
  if (els.providerSelect.value) params.set("provider", els.providerSelect.value);
  if (Number(els.vramSelect.value) > 0) params.set("min_vram", els.vramSelect.value);
  if (els.tierSelect.value) params.set("tier", els.tierSelect.value);
  if (availableOnly) params.set("available_only", "true");
  params.set("sort", els.sortSelect.value);

  els.metaHint.textContent = sortLabel(els.sortSelect.value);
  syncSortHeaders();

  try {
    const res = await fetch(`/api/offers?${params.toString()}`);
    if (!res.ok) return;
    const data = await res.json();
    els.matchCount.textContent = `${data.total_matched} offer${data.total_matched === 1 ? "" : "s"}`;
    renderOffers(data.offers);
  } catch {
    els.offersBody.innerHTML = `<tr><td colspan="8" class="empty-cell">Failed to load offers. Retrying...</td></tr>`;
  }
}

async function triggerRefresh() {
  els.refreshBtn.disabled = true;
  els.refreshIcon.classList.add("spin");
  try {
    await fetch("/api/refresh", { method: "POST" });
  } catch {
    // ignore transient errors; reload summary/offers anyway
  } finally {
    await Promise.all([loadSummary(), loadOffers()]);
    setTimeout(() => {
      els.refreshBtn.disabled = false;
      els.refreshIcon.classList.remove("spin");
    }, 800);
  }
}

function resetFilters() {
  els.searchInput.value = "";
  if (els.modelSelect) els.modelSelect.value = "";
  els.providerSelect.value = "";
  els.vramSelect.value = "0";
  els.tierSelect.value = "";
  els.sortSelect.value = "price_asc";
  availableOnly = true;
  els.availToggle.setAttribute("aria-pressed", "true");
  els.availDot.className = "dot dot-green";
  loadOffers();
}

els.searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadOffers, 180);
});
if (els.modelSelect) els.modelSelect.addEventListener("change", loadOffers);
els.providerSelect.addEventListener("change", loadOffers);
els.vramSelect.addEventListener("change", loadOffers);
els.tierSelect.addEventListener("change", loadOffers);
els.sortSelect.addEventListener("change", loadOffers);

document.querySelectorAll("th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const asc = th.dataset.sortAsc;
    const desc = th.dataset.sortDesc;
    const cur = els.sortSelect.value;
    const next = cur === asc ? desc : asc;
    if (![...els.sortSelect.options].some((opt) => opt.value === next)) {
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
els.availToggle.addEventListener("click", () => {
  availableOnly = !availableOnly;
  els.availToggle.setAttribute("aria-pressed", String(availableOnly));
  els.availDot.className = availableOnly ? "dot dot-green" : "dot dot-muted";
  loadOffers();
});
els.resetBtn.addEventListener("click", resetFilters);
els.refreshBtn.addEventListener("click", triggerRefresh);
if (els.themeToggle) {
  els.themeToggle.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("gpu-market-theme", next);
    } catch (_) {}
  });
}

// Initial load + gentle 30s UI poll
Promise.all([loadSummary(), loadOffers()]);
setInterval(() => {
  loadSummary();
  loadOffers();
}, 30000);
