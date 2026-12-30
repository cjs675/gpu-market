"""FastAPI server and background poller for GPU Market Scanner."""

from __future__ import annotations

import argparse
import asyncio
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from gpu_market.indices import (
    INDEX_BY_ID,
    INDEX_DEFS,
    compute_neocloud_indices,
    fetch_external_indices,
)
from gpu_market.models import GpuOffer, ProviderStatus
from gpu_market.providers import fetch_all_providers
from gpu_market.store import MarketStore

STATIC_DIR = Path(__file__).parent / "static"
DB_PATH = Path(os.environ.get("GPU_MARKET_DB", "data/market.db"))
SCAN_INTERVAL = max(30, int(os.environ.get("SCAN_INTERVAL_SECONDS", "120")))
EXTERNAL_INDEX_INTERVAL = 3600.0  # Refresh LLM token & Azure hyperscaler indices hourly
MANUAL_REFRESH_COOLDOWN = 15.0


class ScannerState:
    def __init__(self, store: MarketStore) -> None:
        self.store = store
        self.offers: list[GpuOffer] = []
        self.statuses: list[ProviderStatus] = []
        self.lows_24h: dict[str, float] = {}
        self.last_scan_ts: float = 0.0
        self.last_external_ts: float = 0.0
        self.last_scan_iso: str | None = None
        self.scanning: bool = False
        self._lock = asyncio.Lock()

    async def scan(self, force: bool = False) -> bool:
        if (
            not force
            and self.last_scan_ts
            and (time.time() - self.last_scan_ts) < MANUAL_REFRESH_COOLDOWN
        ):
            return False
        if self._lock.locked():
            return False
        async with self._lock:
            self.scanning = True
            try:
                offers, statuses = await fetch_all_providers()
                # Preserve previous offers for a provider if it transiently failed
                prev_by_provider: dict[str, list[GpuOffer]] = {}
                for o in self.offers:
                    prev_by_provider.setdefault(o.provider, []).append(o)

                merged: list[GpuOffer] = list(offers)
                ok_providers = {s.provider for s in statuses if s.ok}
                for s in statuses:
                    if not s.ok and s.provider in prev_by_provider:
                        merged.extend(prev_by_provider[s.provider])

                if offers:
                    self.offers = merged
                    self.store.record_snapshot(offers)
                    for idx_id, fixing in compute_neocloud_indices(merged).items():
                        self.store.record_index_daily(
                            idx_id,
                            float(fixing["last"]),
                            int(fixing["n_samples"]),
                        )
                    self.lows_24h = self.store.get_24h_lows()
                elif not self.offers:
                    self.offers = merged

                if (
                    self.last_external_ts == 0.0
                    or (time.time() - self.last_external_ts) >= EXTERNAL_INDEX_INTERVAL
                ):
                    ext = await fetch_external_indices()
                    for idx_id, fixing in ext.items():
                        self.store.record_index_daily(
                            idx_id,
                            float(fixing["last"]),
                            int(fixing["n_samples"]),
                        )
                    if ext:
                        self.last_external_ts = time.time()

                self.statuses = statuses
                if ok_providers:
                    self.last_scan_ts = time.time()
                    self.last_scan_iso = max(s.fetched_at for s in statuses)
                return True
            finally:
                self.scanning = False


_ZONE_ORDER = {"US": 0, "EUR": 1, "ASIA": 2, "OTHER": 3, "GLOBAL": 4}

_US_TOKENS = (
    ", us",
    "united states",
    "usa",
    "north america",
    "texas",
    "california",
    "virginia",
    "ohio",
    "oregon",
    "new york",
    "florida",
    "illinois",
    "georgia",
    "nevada",
    "arizona",
    "washington",
    "utah",
    "colorado",
    "michigan",
    "pennsylvania",
    "new jersey",
    "north carolina",
    "massachusetts",
)
_EUR_TOKENS = (
    "eu",
    "europe",
    "switzerland",
    "germany",
    ", de",
    "uk",
    "united kingdom",
    ", gb",
    "france",
    ", fr",
    "netherlands",
    ", nl",
    "poland",
    ", pl",
    "sweden",
    ", se",
    "finland",
    ", fi",
    "norway",
    ", no",
    "spain",
    ", es",
    "italy",
    ", it",
    "austria",
    ", at",
    "czech",
    ", cz",
    "romania",
    ", ro",
    "hungary",
    ", hu",
    "ireland",
    ", ie",
    "belgium",
    ", be",
    "denmark",
    ", dk",
    "portugal",
    ", pt",
    "bulgaria",
    ", bg",
    "iceland",
    ", is",
    "estonia",
    ", ee",
    "lithuania",
    ", lt",
    "latvia",
    ", lv",
    "slovakia",
    ", sk",
    "slovenia",
    ", si",
    "ukraine",
    ", ua",
    "serbia",
    ", rs",
    "greece",
    ", gr",
    ", ch",
)
_ASIA_TOKENS = (
    "japan",
    ", jp",
    "korea",
    ", kr",
    "singapore",
    ", sg",
    "india",
    ", in",
    "hong kong",
    ", hk",
    "taiwan",
    ", tw",
    "vietnam",
    ", vn",
    "thailand",
    ", th",
    "malaysia",
    ", my",
    "indonesia",
    ", id",
    "china",
    ", cn",
    "philippines",
    ", ph",
    "israel",
    ", il",
    "uae",
    ", ae",
)


def _zone_for_region(region: str | None) -> str:
    if not region:
        return "GLOBAL"
    s = region.strip().lower()
    if s in ("", "global", "decentralized", "any", "worldwide"):
        return "GLOBAL"
    if s == "us" or any(tok in s for tok in _US_TOKENS):
        return "US"
    if any(tok in s for tok in _EUR_TOKENS):
        return "EUR"
    if any(tok in s for tok in _ASIA_TOKENS):
        return "ASIA"
    return "OTHER"


def _filter_and_sort(
    offers: list[GpuOffer],
    q: str = "",
    provider: str = "",
    model: str = "",
    location: str = "",
    min_vram: float = 0.0,
    max_price: float | None = None,
    available_only: bool = False,
    tier: str = "",
    sort: str = "price_asc",
) -> list[GpuOffer]:
    q_norm = q.strip().lower()
    prov_norm = provider.strip().lower()
    model_norm = model.strip().lower()
    loc_norm = location.strip().lower()
    tier_norm = tier.strip().lower()

    out: list[GpuOffer] = []
    for o in offers:
        if prov_norm and o.provider.lower() != prov_norm:
            continue
        if model_norm and o.gpu_model.lower() != model_norm:
            continue
        if loc_norm and (o.region or "").strip().lower() != loc_norm:
            continue
        if tier_norm and o.price_type.lower() != tier_norm:
            continue
        if min_vram > 0 and o.vram_gb < min_vram:
            continue
        if max_price is not None and o.price_usd_hr > max_price:
            continue
        if available_only and o.availability == "out_of_stock":
            continue
        if q_norm:
            haystack = (
                f"{o.gpu_model} {o.provider} {o.region or ''} "
                f"{o.architecture or ''} {o.interconnect or ''}"
            ).lower()
            if q_norm not in haystack:
                continue
        out.append(o)

    if sort == "top_picks":
        rank = {"available": 0, "limited": 1, "out_of_stock": 2}
        out.sort(
            key=lambda o: (
                _ZONE_ORDER.get(_zone_for_region(o.region), 9),
                rank.get(o.availability, 3),
                o.price_per_vram if o.price_per_vram is not None else 9999.0,
                o.price_usd_hr,
            )
        )
    elif sort == "price_desc":
        out.sort(key=lambda o: o.price_usd_hr, reverse=True)
    elif sort == "vram_asc":
        out.sort(key=lambda o: (o.vram_gb, o.price_usd_hr))
    elif sort == "vram_desc":
        out.sort(key=lambda o: (-o.vram_gb, o.price_usd_hr))
    elif sort == "value_asc":
        out.sort(
            key=lambda o: (
                o.price_per_vram if o.price_per_vram is not None else 9999.0,
                o.price_usd_hr,
            )
        )
    elif sort == "value_desc":
        out.sort(
            key=lambda o: (
                -(o.price_per_vram if o.price_per_vram is not None else -1.0),
                o.price_usd_hr,
            )
        )
    elif sort == "gpu_asc":
        out.sort(key=lambda o: (o.gpu_model.lower(), o.price_usd_hr))
    elif sort == "gpu_desc":
        out.sort(key=lambda o: o.gpu_model.lower(), reverse=True)
    elif sort == "provider_asc":
        out.sort(key=lambda o: (o.provider.lower(), o.price_usd_hr))
    elif sort == "provider_desc":
        out.sort(key=lambda o: o.provider.lower(), reverse=True)
    elif sort == "tflops_desc":
        out.sort(key=lambda o: (-(o.tflops or 0.0), o.price_usd_hr))
    elif sort == "availability":
        rank = {"available": 0, "limited": 1, "out_of_stock": 2}
        out.sort(key=lambda o: (rank.get(o.availability, 3), o.price_usd_hr))
    elif sort == "availability_desc":
        rank = {"out_of_stock": 0, "limited": 1, "available": 2}
        out.sort(key=lambda o: (rank.get(o.availability, 3), o.price_usd_hr))
    else:
        out.sort(key=lambda o: o.price_usd_hr)
    return out


def _build_tiers(offers: list[GpuOffer]) -> list[dict]:
    buckets = [
        ("16 GB+", 16, 23.9),
        ("24 GB+", 24, 47.9),
        ("48 GB+", 48, 79.9),
        ("80 GB+", 80, 9999.0),
    ]
    out = []
    for label, lo, hi in buckets:
        matches = [
            o for o in offers if o.availability != "out_of_stock" and lo <= o.vram_gb <= hi
        ]
        if matches:
            best = min(matches, key=lambda o: o.price_usd_hr)
            out.append(
                {
                    "label": label,
                    "cheapest_usd_hr": best.price_usd_hr,
                    "gpu_model": best.gpu_model,
                    "provider": best.provider,
                    "vram_gb": best.vram_gb,
                    "count": len(matches),
                }
            )
        else:
            out.append({"label": label, "cheapest_usd_hr": None, "count": 0})
    return out


def create_app(db_path: Path | None = None, enable_background: bool = True) -> FastAPI:
    store = MarketStore(db_path or DB_PATH)
    state = ScannerState(store)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task: asyncio.Task | None = None
        if enable_background:
            async def _loop() -> None:
                await state.scan(force=True)
                while True:
                    await asyncio.sleep(SCAN_INTERVAL)
                    await state.scan(force=True)

            task = asyncio.create_task(_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="GPU Market Scanner", lifespan=lifespan)
    app.state.scanner = state

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True, "offers": len(state.offers), "last_scan": state.last_scan_iso}

    @app.get("/api/summary")
    async def summary() -> dict:
        avail_offers = [o for o in state.offers if o.availability != "out_of_stock"]
        models = sorted({o.gpu_model for o in state.offers}, key=str.lower)
        locations = sorted(
            {o.region.strip() for o in state.offers if o.region and o.region.strip()},
            key=str.lower,
        )
        zones = sorted(
            {_zone_for_region(o.region) for o in state.offers},
            key=lambda z: _ZONE_ORDER.get(z, 9),
        )
        return {
            "last_scan": state.last_scan_iso,
            "scanning": state.scanning,
            "scan_interval_seconds": SCAN_INTERVAL,
            "total_offers": len(state.offers),
            "available_offers": len(avail_offers),
            "providers_ok": sum(1 for s in state.statuses if s.ok),
            "providers_total": len(state.statuses),
            "providers": [s.to_dict() for s in state.statuses],
            "tiers": _build_tiers(state.offers),
            "models": models,
            "locations": locations,
            "zones": zones,
        }

    @app.get("/api/offers")
    async def offers(
        q: str = "",
        provider: str = "",
        model: str = "",
        location: str = "",
        min_vram: float = Query(0.0, ge=0.0),
        max_price: float | None = Query(None, gt=0.0),
        available_only: bool = False,
        tier: str = "",
        sort: str = "price_asc",
        limit: int = Query(250, ge=1, le=500),
    ) -> dict:
        rows = _filter_and_sort(
            state.offers,
            q=q,
            provider=provider,
            model=model,
            location=location,
            min_vram=min_vram,
            max_price=max_price,
            available_only=available_only,
            tier=tier,
            sort=sort,
        )
        payload = []
        for o in rows[:limit]:
            d = o.to_dict()
            d["zone"] = _zone_for_region(o.region)
            d["low_24h"] = state.lows_24h.get(o.gpu_model.upper().strip())
            payload.append(d)
        return {
            "last_scan": state.last_scan_iso,
            "scanning": state.scanning,
            "total_matched": len(rows),
            "offers": payload,
        }

    @app.get("/api/history")
    async def history(
        model: str = Query(..., min_length=1),
        hours: int = Query(24, ge=1, le=168),
    ) -> dict:
        return {"model": model, "hours": hours, "points": store.get_history(model, hours=hours)}

    @app.get("/api/indices")
    async def indices(days: int = Query(30, ge=7, le=365)) -> dict:
        rows = []
        for meta in INDEX_DEFS:
            summary_data = store.get_index_summary(meta["id"], days=days)
            rows.append({**meta, **summary_data})
        return {"last_scan": state.last_scan_iso, "indices": rows}

    @app.get("/api/indices/{index_id}/history")
    async def index_history(index_id: str, days: int = Query(30, ge=1, le=365)) -> dict:
        meta = INDEX_BY_ID.get(index_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="Unknown index id")
        return {**meta, "points": store.get_index_history(index_id, days=days)}

    @app.post("/api/refresh")
    async def refresh() -> dict:
        ran = await state.scan(force=False)
        if not ran and not state.scanning:
            remaining = max(1, int(MANUAL_REFRESH_COOLDOWN - (time.time() - state.last_scan_ts)))
            raise HTTPException(status_code=429, detail=f"Cooldown active ({remaining}s)")
        return {"ok": True, "scanning": state.scanning, "last_scan": state.last_scan_iso}

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )

    return app


app = create_app()


def cli() -> None:
    parser = argparse.ArgumentParser(description="GPU Market Scanner server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    args = parser.parse_args()
    uvicorn.run("gpu_market.main:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    cli()
