"""Unit tests for Silicon Data-style GPU, hyperscaler, and LLM token indices."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from gpu_market.indices import (
    INDEX_DEFS,
    canonical_gpu_family,
    compute_neocloud_indices,
    parse_azure_hyperscaler_prices,
    parse_openrouter_token_indices,
)
from gpu_market.main import create_app
from gpu_market.models import GpuOffer
from gpu_market.store import MarketStore


def _offer(
    model: str,
    price: float,
    gpu_count: int = 1,
    avail: str = "available",
    provider: str = "Vast.ai",
) -> GpuOffer:
    return GpuOffer(
        id=f"{provider}:{model}:{price}",
        provider=provider,
        gpu_model=model,
        gpu_count=gpu_count,
        vram_gb=80.0,
        price_usd_hr=price,
        price_per_vram=round(price / 80.0, 5) if price > 0 else None,
        price_type="on-demand",
        availability=avail,
        available_count=1 if avail == "available" else 0,
        total_count=1,
        region="US",
        interconnect="SXM5",
        reliability=99.0,
        tflops=None,
        cpu_cores=None,
        ram_gb=None,
        storage=None,
        architecture=None,
        url=None,
        fetched_at="2026-12-29T21:00:00Z",
    )


def test_canonical_gpu_family() -> None:
    assert canonical_gpu_family("NVIDIA H100 SXM") == "H100"
    assert canonical_gpu_family("H100 PCIe") == "H100"
    assert canonical_gpu_family("H200 NVL") == "H200"
    assert canonical_gpu_family("A100-SXM4-80GB") == "A100"
    assert canonical_gpu_family("B200 SXM6") == "B200"
    assert canonical_gpu_family("B300") == "B300"
    assert canonical_gpu_family("AMD Instinct MI300X OAM") == "MI300X"
    assert canonical_gpu_family("L40S") == "L40S"
    assert canonical_gpu_family("RTX 4090") == "RTX 4090"
    assert canonical_gpu_family("RTX 5090") == "RTX 5090"
    assert canonical_gpu_family("GTX 1080") is None


def test_compute_neocloud_indices_normalizes_and_filters() -> None:
    offers = [
        _offer("H100 SXM", 2.00),
        _offer("H100 PCIe", 2.50),
        _offer("H100 SXM", 6.00, gpu_count=2),  # $3.00 per GPU
        _offer("H100 SXM", 99.00, avail="out_of_stock"),  # ignored
        _offer("H100 SXM", 0.0),  # ignored
        _offer("RTX 4090", 0.40),
        _offer("RTX 4090", 0.50),
    ]
    fixings = compute_neocloud_indices(offers)
    assert fixings["h100-neo"]["last"] == 2.5
    assert fixings["h100-neo"]["n_samples"] == 3
    assert fixings["rtx4090-neo"]["last"] == 0.45
    assert fixings["rtx4090-neo"]["n_samples"] == 2
    assert "b300-neo" not in fixings


def test_parse_openrouter_token_indices() -> None:
    payload = {
        "data": [
            # Proprietary: (3 * 2.0 + 1 * 6.0) / 4 = $3.00 / 1M
            {
                "id": "anthropic/claude-x",
                "pricing": {"prompt": "0.000002", "completion": "0.000006"},
            },
            # Proprietary: (3 * 1.0 + 1 * 5.0) / 4 = $2.00 / 1M
            {
                "id": "openai/gpt-x",
                "pricing": {"prompt": "0.000001", "completion": "0.000005"},
            },
            # Open: (3 * 0.2 + 1 * 0.6) / 4 = $0.30 / 1M
            {
                "id": "meta-llama/llama-x",
                "pricing": {"prompt": "0.0000002", "completion": "0.0000006"},
            },
            # Open: (3 * 0.4 + 1 * 0.8) / 4 = $0.50 / 1M
            {
                "id": "deepseek/deepseek-x",
                "pricing": {"prompt": "0.0000004", "completion": "0.0000008"},
            },
            # Free & negative sentinel ignored
            {"id": "meta-llama/free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "openai/router", "pricing": {"prompt": "-1", "completion": "-1"}},
        ]
    }
    fixings = parse_openrouter_token_indices(payload)
    assert fixings["llm-open"]["last"] == 0.4
    assert fixings["llm-open"]["n_samples"] == 2
    assert fixings["llm-prop"]["last"] == 2.5
    assert fixings["llm-prop"]["n_samples"] == 2
    assert fixings["llm-all"]["last"] == 1.25  # median of [0.3, 0.5, 2.0, 3.0]
    assert fixings["llm-all"]["n_samples"] == 4


def test_parse_azure_hyperscaler_prices() -> None:
    payload = {
        "Items": [
            {
                "armSkuName": "Standard_ND96isr_H100_v5",
                "productName": "Virtual Machines NDH100v5 Series",
                "meterName": "ND96isrH100v5",
                "retailPrice": 98.32,
                "unitOfMeasure": "1 Hour",
            },
            {
                "armSkuName": "Standard_ND96isr_H100_v5",
                "productName": "Virtual Machines NDH100v5 Series Windows",
                "meterName": "ND96isrH100v5",
                "retailPrice": 120.0,
                "unitOfMeasure": "1 Hour",
            },
            {
                "armSkuName": "Standard_ND96amsr_A100_v4",
                "productName": "Virtual Machines NDamsr A100 v4 Series",
                "meterName": "ND96amsr A100 v4 Spot",
                "retailPrice": 9.57,
                "unitOfMeasure": "1 Hour",
            },
            {
                "armSkuName": "Standard_ND96amsr_A100_v4",
                "productName": "Virtual Machines NDamsr A100 v4 Series",
                "meterName": "ND96amsr A100 v4 Low Priority",
                "retailPrice": 6.55,
                "unitOfMeasure": "1 Hour",
            },
            {
                "armSkuName": "Standard_ND96amsr_A100_v4",
                "productName": "Virtual Machines NDamsr A100 v4 Series",
                "meterName": "ND96amsr A100 v4",
                "retailPrice": 32.77,
                "unitOfMeasure": "1 Hour",
            },
        ]
    }
    fixings = parse_azure_hyperscaler_prices(payload)
    assert fixings["h100-hyper"]["last"] == 12.29
    assert fixings["a100-hyper"]["last"] == 4.0963


def test_store_index_daily_upsert_and_deltas(tmp_path: Path) -> None:
    store = MarketStore(tmp_path / "market.db")
    today = datetime.now(UTC).date()
    d7 = (today - timedelta(days=7)).isoformat()
    d28 = (today - timedelta(days=28)).isoformat()
    dt = today.isoformat()

    store.record_index_daily("h100-neo", 2.00, n_samples=10, day=d28)
    store.record_index_daily("h100-neo", 2.50, n_samples=10, day=d7)
    store.record_index_daily("h100-neo", 2.40, n_samples=12, day=dt)
    store.record_index_daily("h100-neo", 3.00, n_samples=15, day=dt)

    summary = store.get_index_summary("h100-neo", days=30)
    assert summary["last"] == 3.0
    assert summary["low_30d"] == 2.0
    assert summary["high_30d"] == 3.0
    assert summary["change_1w_pct"] == 20.0
    assert summary["change_4w_pct"] == 50.0
    assert len(summary["series"]) == 3

    # Index without 7d/28d history returns None for deltas
    store.record_index_daily("b200-neo", 6.50, n_samples=4, day=dt)
    short = store.get_index_summary("b200-neo", days=30)
    assert short["last"] == 6.5
    assert short["change_1w_pct"] is None
    assert short["change_4w_pct"] is None


def test_indices_api_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "market.db", enable_background=False)
    app.state.scanner.store.record_index_daily("h100-neo", 2.85, n_samples=8)
    client = TestClient(app)

    res = client.get("/api/indices")
    assert res.status_code == 200
    body = res.json()
    assert len(body["indices"]) == len(INDEX_DEFS)
    h100 = next(r for r in body["indices"] if r["id"] == "h100-neo")
    assert h100["ticker"] == "SDH100"
    assert h100["last"] == 2.85

    hist = client.get("/api/indices/h100-neo/history?days=30")
    assert hist.status_code == 200
    assert len(hist.json()["points"]) == 1

    assert client.get("/api/indices/does-not-exist/history").status_code == 404
