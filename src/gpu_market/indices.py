"""Canonical GPU, hyperscaler, and LLM token benchmark indices."""

from __future__ import annotations

import re
import statistics

import httpx

from gpu_market.models import GpuOffer

USER_AGENT = "gpu-market-scanner/0.1 (+https://gpu.drainsystems.dev)"

OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
AZURE_PRICES_URL = (
    "https://prices.azure.com/api/retail/prices"
    "?$filter=serviceName eq 'Virtual Machines' and priceType eq 'Consumption' "
    "and armRegionName eq 'eastus' "
    "and (contains(armSkuName,'ND96isr_H100') or contains(armSkuName,'ND96amsr_A100'))"
)

OPEN_MODEL_PREFIXES = (
    "meta-llama/",
    "qwen/",
    "deepseek/",
    "mistralai/",
    "google/gemma",
    "nvidia/",
)
PROP_MODEL_PREFIXES = (
    "anthropic/",
    "openai/",
    "google/gemini",
    "x-ai/",
    "cohere/",
)

INDEX_DEFS: list[dict[str, str]] = [
    # Neo-cloud GPU indices
    {
        "id": "h100-neo",
        "name": "H100 Neo-Cloud Index",
        "ticker": "SDH100",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "h200-neo",
        "name": "H200 Neo-Cloud Index",
        "ticker": "SDH200",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "a100-neo",
        "name": "A100 Neo-Cloud Index",
        "ticker": "SDA100",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "b200-neo",
        "name": "B200 Neo-Cloud Index",
        "ticker": "SDB200",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "b300-neo",
        "name": "B300 Neo-Cloud Index",
        "ticker": "SDB300",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "mi300x-neo",
        "name": "MI300X Neo-Cloud Index",
        "ticker": "SDMI300X",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "l40s-neo",
        "name": "L40S Neo-Cloud Index",
        "ticker": "SDL40S",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "rtx4090-neo",
        "name": "RTX 4090 Index",
        "ticker": "SDRTX4090",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "rtx5090-neo",
        "name": "RTX 5090 Index",
        "ticker": "SDRTX5090",
        "group": "neo-cloud",
        "unit": "USD / GPU-hour",
    },
    # Hyperscaler GPU indices (Azure eastus on-demand Linux, per-GPU)
    {
        "id": "h100-hyper",
        "name": "H100 Hyperscaler Index",
        "ticker": "SDH100HY",
        "group": "hyperscaler",
        "unit": "USD / GPU-hour",
    },
    {
        "id": "a100-hyper",
        "name": "A100 Hyperscaler Index",
        "ticker": "SDA100HY",
        "group": "hyperscaler",
        "unit": "USD / GPU-hour",
    },
    # LLM token indices (blended 3:1 input/output per 1M tokens)
    {
        "id": "llm-all",
        "name": "LLM Token Index",
        "ticker": "SDLLMTK",
        "group": "llm",
        "unit": "USD / 1M tokens",
    },
    {
        "id": "llm-open",
        "name": "Open LLM Token Index",
        "ticker": "SDLLMOP",
        "group": "llm",
        "unit": "USD / 1M tokens",
    },
    {
        "id": "llm-prop",
        "name": "Proprietary LLM Token Index",
        "ticker": "SDLLMPR",
        "group": "llm",
        "unit": "USD / 1M tokens",
    },
]

INDEX_BY_ID: dict[str, dict[str, str]] = {d["id"]: d for d in INDEX_DEFS}

_FAMILY_TO_INDEX: dict[str, str] = {
    "H100": "h100-neo",
    "H200": "h200-neo",
    "A100": "a100-neo",
    "B200": "b200-neo",
    "B300": "b300-neo",
    "MI300X": "mi300x-neo",
    "L40S": "l40s-neo",
    "RTX 4090": "rtx4090-neo",
    "RTX 5090": "rtx5090-neo",
}

_FAMILY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bH100\b", re.IGNORECASE), "H100"),
    (re.compile(r"\bH200\b", re.IGNORECASE), "H200"),
    (re.compile(r"\bA100\b", re.IGNORECASE), "A100"),
    (re.compile(r"\bB200\b", re.IGNORECASE), "B200"),
    (re.compile(r"\bB300\b", re.IGNORECASE), "B300"),
    (re.compile(r"\bMI300X?\b", re.IGNORECASE), "MI300X"),
    (re.compile(r"\bL40S\b", re.IGNORECASE), "L40S"),
    (re.compile(r"\bRTX[\s_-]*4090\b", re.IGNORECASE), "RTX 4090"),
    (re.compile(r"\bRTX[\s_-]*5090\b", re.IGNORECASE), "RTX 5090"),
]


def canonical_gpu_family(model_name: str) -> str | None:
    for pattern, family in _FAMILY_PATTERNS:
        if pattern.search(model_name):
            return family
    return None


def compute_neocloud_indices(offers: list[GpuOffer]) -> dict[str, dict[str, float | int]]:
    """Compute median per-GPU hourly USD fixing for each canonical GPU family."""
    buckets: dict[str, list[float]] = {}
    for o in offers:
        if o.availability == "out_of_stock" or o.price_usd_hr <= 0:
            continue
        family = canonical_gpu_family(o.gpu_model)
        if family is None:
            continue
        index_id = _FAMILY_TO_INDEX[family]
        per_gpu = o.price_usd_hr / max(1, o.gpu_count)
        buckets.setdefault(index_id, []).append(per_gpu)

    fixings: dict[str, dict[str, float | int]] = {}
    for index_id, prices in buckets.items():
        if not prices:
            continue
        fixings[index_id] = {
            "last": round(float(statistics.median(prices)), 4),
            "n_samples": len(prices),
        }
    return fixings


def _blended_per_million(pricing: dict) -> float | None:
    try:
        prompt = float(pricing.get("prompt", 0))
        completion = float(pricing.get("completion", 0))
    except (TypeError, ValueError):
        return None
    if prompt <= 0 or completion <= 0:
        return None
    # 3:1 input/output blend scaled from USD/token -> USD/1M tokens
    return ((3.0 * prompt + completion) / 4.0) * 1_000_000.0


def parse_openrouter_token_indices(payload: dict) -> dict[str, dict[str, float | int]]:
    all_prices: list[float] = []
    open_prices: list[float] = []
    prop_prices: list[float] = []

    for row in payload.get("data") or []:
        model_id = str(row.get("id") or "").lower()
        blended = _blended_per_million(row.get("pricing") or {})
        if blended is None or blended <= 0:
            continue
        all_prices.append(blended)
        if model_id.startswith(OPEN_MODEL_PREFIXES):
            open_prices.append(blended)
        elif model_id.startswith(PROP_MODEL_PREFIXES):
            prop_prices.append(blended)

    out: dict[str, dict[str, float | int]] = {}
    for index_id, values in (
        ("llm-all", all_prices),
        ("llm-open", open_prices),
        ("llm-prop", prop_prices),
    ):
        if values:
            out[index_id] = {
                "last": round(float(statistics.median(values)), 4),
                "n_samples": len(values),
            }
    return out


def parse_azure_hyperscaler_prices(payload: dict) -> dict[str, dict[str, float | int]]:
    """Extract on-demand Linux per-GPU USD/hr from Azure ND96 H100/A100 8x SKUs."""
    out: dict[str, dict[str, float | int]] = {}
    for item in payload.get("Items") or []:
        sku = str(item.get("armSkuName") or "")
        product = str(item.get("productName") or "").lower()
        meter = str(item.get("meterName") or "").lower()
        uom = str(item.get("unitOfMeasure") or "").lower()
        price = item.get("retailPrice")

        if "1 hour" not in uom or not isinstance(price, (int, float)) or price <= 0:
            continue
        if "windows" in product or "spot" in meter or "low priority" in meter:
            continue

        per_gpu = round(float(price) / 8.0, 4)
        if "ND96isr_H100" in sku and "h100-hyper" not in out:
            out["h100-hyper"] = {"last": per_gpu, "n_samples": 1}
        elif "ND96amsr_A100" in sku and "a100-hyper" not in out:
            out["a100-hyper"] = {"last": per_gpu, "n_samples": 1}
    return out


async def fetch_external_indices(timeout: float = 15.0) -> dict[str, dict[str, float | int]]:
    """Fetch OpenRouter LLM token indices + Azure hyperscaler GPU rates."""
    fixings: dict[str, dict[str, float | int]] = {}
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
        try:
            r = await client.get(OPENROUTER_URL)
            r.raise_for_status()
            fixings.update(parse_openrouter_token_indices(r.json()))
        except Exception:
            pass
        try:
            r = await client.get(AZURE_PRICES_URL)
            r.raise_for_status()
            fixings.update(parse_azure_hyperscaler_prices(r.json()))
        except Exception:
            pass
    return fixings
