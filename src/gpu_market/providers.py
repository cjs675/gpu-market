"""Async live feed adapters for public, unauthenticated GPU provider APIs."""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.parse
from datetime import UTC, datetime

import httpx

from gpu_market.models import GpuOffer, ProviderStatus

USER_AGENT = "gpu-market-scanner/0.1 (+https://gpu.drainsystems.dev)"
DEFAULT_TIMEOUT = 15.0


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_float(val: object) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.search(r"[\d]+(?:\.[\d]+)?", val)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _price_per_vram(price: float, vram_gb: float) -> float | None:
    if vram_gb <= 0 or price <= 0:
        return None
    return round(price / vram_gb, 5)


def _normalize_gpu_name(name: str) -> str:
    s = re.sub(r"\s+", " ", name.strip())
    s = re.sub(r"^NVIDIA\s+", "", s, flags=re.IGNORECASE)
    return s


async def fetch_vastai(client: httpx.AsyncClient) -> list[GpuOffer]:
    query = {
        "rentable": {"eq": True},
        "rented": {"eq": False},
        "type": "on-demand",
        "limit": 80,
        "order": [["dph_total", "asc"]],
    }
    url = f"https://console.vast.ai/api/v0/bundles/?q={urllib.parse.quote(json.dumps(query))}"
    resp = await client.get(url)
    resp.raise_for_status()
    data = resp.json()
    fetched_at = _now_iso()
    offers: list[GpuOffer] = []

    for row in data.get("offers") or []:
        price = _safe_float(row.get("dph_total") or row.get("dph_base"))
        raw_name = row.get("gpu_name") or ""
        if not price or price <= 0 or not raw_name:
            continue
        gpu_count = int(row.get("num_gpus") or 1)
        gpu_ram_mb = _safe_float(row.get("gpu_total_ram") or row.get("gpu_ram")) or 0.0
        vram_gb = round(gpu_ram_mb / 1024.0, 1) if gpu_ram_mb > 0 else 0.0
        bw_nvlink = _safe_float(row.get("bw_nvlink")) or 0.0
        pci_gen = row.get("pci_gen")
        interconnect = (
            f"NVLink {bw_nvlink:.0f} GB/s"
            if bw_nvlink > 0
            else (f"PCIe Gen{int(pci_gen)}" if pci_gen else None)
        )
        rel = _safe_float(row.get("reliability"))
        reliability = round(rel * 100, 1) if rel is not None else None
        disk_gb = _safe_float(row.get("disk_space"))
        ram_mb = _safe_float(row.get("cpu_ram"))
        tflops = _safe_float(row.get("total_flops"))

        offers.append(
            GpuOffer(
                id=f"vast:{row.get('id')}",
                provider="Vast.ai",
                gpu_model=_normalize_gpu_name(raw_name),
                gpu_count=gpu_count,
                vram_gb=vram_gb,
                price_usd_hr=round(price, 4),
                price_per_vram=_price_per_vram(price, vram_gb),
                price_type="on-demand",
                availability="available" if row.get("rentable") else "out_of_stock",
                available_count=1 if row.get("rentable") else 0,
                total_count=1,
                region=row.get("geolocation") or None,
                interconnect=interconnect,
                reliability=reliability,
                tflops=round(tflops, 1) if tflops else None,
                cpu_cores=_safe_float(row.get("cpu_cores_effective")),
                ram_gb=round(ram_mb / 1024.0, 1) if ram_mb else None,
                storage=f"{disk_gb:.0f} GB" if disk_gb else None,
                architecture=row.get("gpu_arch") or None,
                url="https://cloud.vast.ai/create/",
                fetched_at=fetched_at,
            )
        )
    return offers


async def fetch_runpod(client: httpx.AsyncClient) -> list[GpuOffer]:
    query = (
        "{ gpuTypes { id displayName memoryInGb securePrice communityPrice "
        "secureCloud communityCloud "
        "lowestPrice(input: { gpuCount: 1 }) "
        "{ uninterruptablePrice minimumBidPrice stockStatus } } }"
    )
    resp = await client.post(
        "https://api.runpod.io/graphql",
        json={"query": query},
    )
    resp.raise_for_status()
    data = resp.json()
    fetched_at = _now_iso()
    offers: list[GpuOffer] = []

    for row in (data.get("data") or {}).get("gpuTypes") or []:
        name = _normalize_gpu_name(row.get("displayName") or row.get("id") or "")
        vram_gb = float(row.get("memoryInGb") or 0.0)
        lowest = row.get("lowestPrice") or {}
        stock = str(lowest.get("stockStatus") or "").lower()
        if not name:
            continue

        tiers = [
            ("community", _safe_float(row.get("communityPrice")), bool(row.get("communityCloud"))),
            ("secure", _safe_float(row.get("securePrice")), bool(row.get("secureCloud"))),
        ]
        for tier, price, enabled in tiers:
            if not price or price <= 0:
                continue
            if not enabled:
                continue
            if stock in ("high", "medium"):
                avail = "available"
            elif stock == "low":
                avail = "limited"
            elif stock == "none":
                avail = "out_of_stock"
            else:
                avail = "available"
            offers.append(
                GpuOffer(
                    id=f"runpod:{row.get('id')}:{tier}",
                    provider="RunPod",
                    gpu_model=name,
                    gpu_count=1,
                    vram_gb=vram_gb,
                    price_usd_hr=round(price, 4),
                    price_per_vram=_price_per_vram(price, vram_gb),
                    price_type=tier,
                    availability=avail,
                    available_count=None,
                    total_count=None,
                    region="Global",
                    interconnect=None,
                    reliability=99.9 if tier == "secure" else None,
                    tflops=None,
                    cpu_cores=None,
                    ram_gb=None,
                    storage=None,
                    architecture=None,
                    url="https://www.runpod.io/console/gpu-cloud",
                    fetched_at=fetched_at,
                )
            )
    return offers


async def fetch_lium(client: httpx.AsyncClient) -> list[GpuOffer]:
    resp = await client.get("https://lium.io/pricing.json")
    resp.raise_for_status()
    data = resp.json()
    fetched_at = _now_iso()
    offers: list[GpuOffer] = []

    for row in data.get("models") or []:
        price = _safe_float(
            row.get("min_price_usd_per_gpu_hour") or row.get("reference_price_usd_per_gpu_hour")
        )
        raw_name = row.get("gpu_model") or row.get("model") or row.get("name") or ""
        if not price or price <= 0 or not raw_name:
            continue
        vram_gb = float(row.get("vram_gb") or 0.0)
        avail_gpus = int(row.get("available_gpus") or 0)
        listed_gpus = int(row.get("listed_gpus") or 0)
        avail = "available" if avail_gpus > 0 else "out_of_stock"
        offers.append(
            GpuOffer(
                id=f"lium:{row.get('slug') or raw_name}",
                provider="Lium",
                gpu_model=_normalize_gpu_name(raw_name),
                gpu_count=1,
                vram_gb=vram_gb,
                price_usd_hr=round(price, 4),
                price_per_vram=_price_per_vram(price, vram_gb),
                price_type="marketplace",
                availability=avail,
                available_count=avail_gpus,
                total_count=listed_gpus if listed_gpus > 0 else None,
                region="Global",
                interconnect=(
                    "SXM"
                    if "SXM" in raw_name.upper()
                    else ("PCIe" if "PCIE" in raw_name.upper() else None)
                ),
                reliability=None,
                tflops=None,
                cpu_cores=None,
                ram_gb=None,
                storage=None,
                architecture=(row.get("architecture") or "").title() or None,
                url=row.get("browse_url") or row.get("url") or "https://lium.io/",
                fetched_at=fetched_at,
            )
        )
    return offers


async def fetch_akash(client: httpx.AsyncClient) -> list[GpuOffer]:
    resp = await client.get("https://console-api.akash.network/v1/gpu-prices")
    resp.raise_for_status()
    data = resp.json()
    fetched_at = _now_iso()
    offers: list[GpuOffer] = []

    for row in data.get("models") or []:
        price_obj = row.get("price") or {}
        price = _safe_float(price_obj.get("min") or price_obj.get("med") or price_obj.get("avg"))
        model = str(row.get("model") or "").strip().upper()
        if not price or price <= 0 or not model:
            continue
        vram_gb = _safe_float(row.get("ram")) or 0.0
        iface = row.get("interface") or None
        avail_obj = row.get("availability") or {}
        avail_cnt = int(avail_obj.get("available") or 0)
        total_cnt = int(avail_obj.get("total") or 0)
        avail = "available" if avail_cnt > 0 else "out_of_stock"
        label = f"{model} {iface}" if iface else model
        offers.append(
            GpuOffer(
                id=f"akash:{model}:{int(vram_gb)}:{iface or 'any'}",
                provider="Akash",
                gpu_model=label,
                gpu_count=1,
                vram_gb=vram_gb,
                price_usd_hr=round(price, 4),
                price_per_vram=_price_per_vram(price, vram_gb),
                price_type="decentralized",
                availability=avail,
                available_count=avail_cnt,
                total_count=total_cnt if total_cnt > 0 else None,
                region="Decentralized",
                interconnect=iface,
                reliability=None,
                tflops=None,
                cpu_cores=None,
                ram_gb=None,
                storage=None,
                architecture=row.get("vendor") or None,
                url="https://console.akash.network/",
                fetched_at=fetched_at,
            )
        )
    return offers


async def fetch_swissgpu(client: httpx.AsyncClient) -> list[GpuOffer]:
    resp = await client.get("https://www.swissgpu.ch/api/v1/offers")
    resp.raise_for_status()
    data = resp.json()
    fetched_at = _now_iso()
    offers: list[GpuOffer] = []

    for row in data.get("offers") or []:
        price = _safe_float(row.get("hourly_price_usd"))
        raw_name = row.get("name") or row.get("gpu") or ""
        if not price or price <= 0 or not raw_name:
            continue
        specs = row.get("specifications") or {}
        vram_gb = _safe_float(specs.get("vram_gb")) or 0.0
        avail_str = str(row.get("availability") or "").lower()
        avail = (
            "available"
            if "avail" in avail_str
            else ("limited" if "limit" in avail_str else "out_of_stock")
        )
        offers.append(
            GpuOffer(
                id=f"swissgpu:{row.get('gpu') or raw_name}",
                provider="SwissGPU",
                gpu_model=_normalize_gpu_name(raw_name),
                gpu_count=1,
                vram_gb=vram_gb,
                price_usd_hr=round(price, 4),
                price_per_vram=_price_per_vram(price, vram_gb),
                price_type="on-demand",
                availability=avail,
                available_count=None,
                total_count=None,
                region="Switzerland (EU)",
                interconnect=None,
                reliability=None,
                tflops=None,
                cpu_cores=_safe_float(specs.get("cpu_cores")),
                ram_gb=_safe_float(specs.get("ram_gb")),
                storage=specs.get("storage") or None,
                architecture=specs.get("architecture") or None,
                url=row.get("rental_url") or row.get("model_url") or "https://www.swissgpu.ch/",
                fetched_at=fetched_at,
            )
        )
    return offers


PROVIDERS = [
    ("Vast.ai", fetch_vastai),
    ("RunPod", fetch_runpod),
    ("Lium", fetch_lium),
    ("Akash", fetch_akash),
    ("SwissGPU", fetch_swissgpu),
]


async def fetch_all_providers(
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[list[GpuOffer], list[ProviderStatus]]:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:

        async def _run(name: str, fn) -> tuple[list[GpuOffer], ProviderStatus]:
            t0 = time.monotonic()
            ts = _now_iso()
            try:
                rows = await fn(client)
                ms = int((time.monotonic() - t0) * 1000)
                avail_cnt = sum(1 for r in rows if r.availability == "available")
                return rows, ProviderStatus(
                    provider=name,
                    ok=True,
                    offer_count=len(rows),
                    available_count=avail_cnt,
                    latency_ms=ms,
                    fetched_at=ts,
                )
            except Exception as exc:
                ms = int((time.monotonic() - t0) * 1000)
                return [], ProviderStatus(
                    provider=name,
                    ok=False,
                    offer_count=0,
                    available_count=0,
                    latency_ms=ms,
                    fetched_at=ts,
                    error=f"{type(exc).__name__}: {exc}",
                )

        results = await asyncio.gather(*(_run(n, fn) for n, fn in PROVIDERS))

    all_offers: list[GpuOffer] = []
    statuses: list[ProviderStatus] = []
    for rows, st in results:
        all_offers.extend(rows)
        statuses.append(st)
    return all_offers, statuses
