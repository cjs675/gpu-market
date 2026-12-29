"""Unit tests for GPU market scanner filtering, store, and API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from gpu_market.main import _build_tiers, _filter_and_sort, _zone_for_region, create_app
from gpu_market.models import GpuOffer
from gpu_market.store import MarketStore


def _make_offer(
    id_: str = "1",
    provider: str = "Vast.ai",
    model: str = "RTX 4090",
    vram: float = 24.0,
    price: float = 0.42,
    avail: str = "available",
    tier: str = "on-demand",
    tflops: float | None = 82.6,
) -> GpuOffer:
    return GpuOffer(
        id=id_,
        provider=provider,
        gpu_model=model,
        gpu_count=1,
        vram_gb=vram,
        price_usd_hr=price,
        price_per_vram=round(price / vram, 5) if vram else None,
        price_type=tier,
        availability=avail,
        available_count=1 if avail == "available" else 0,
        total_count=1,
        region="US",
        interconnect="PCIe Gen4",
        reliability=99.5,
        tflops=tflops,
        cpu_cores=16.0,
        ram_gb=64.0,
        storage="100 GB",
        architecture="Ada",
        url="https://example.com",
        fetched_at="2026-12-29T18:00:00Z",
    )


def test_filter_and_sort() -> None:
    offers = [
        _make_offer("1", "Vast.ai", "RTX 4090", 24, 0.40),
        _make_offer("2", "RunPod", "H100 SXM", 80, 2.89, tier="secure", tflops=989.0),
        _make_offer(
            "3", "Akash", "A100 SXM4", 80, 1.10, avail="out_of_stock", tier="decentralized"
        ),
    ]
    assert len(_filter_and_sort(offers, available_only=True)) == 2
    assert len(_filter_and_sort(offers, min_vram=80, available_only=True)) == 1
    assert len(_filter_and_sort(offers, model="RTX 4090")) == 1
    assert len(_filter_and_sort(offers, location="US")) == 3
    assert len(_filter_and_sort(offers, location="DE")) == 0
    assert _filter_and_sort(offers, q="h100")[0].provider == "RunPod"
    assert _filter_and_sort(offers, sort="value_asc")[0].id == "3"
    assert _filter_and_sort(offers, sort="price_desc")[0].id == "2"
    assert _filter_and_sort(offers, sort="vram_asc")[0].id == "1"
    assert _filter_and_sort(offers, sort="tflops_desc")[0].id == "2"


def test_build_tiers() -> None:
    offers = [
        _make_offer("1", "Vast.ai", "RTX 4080", 16, 0.25),
        _make_offer("2", "Vast.ai", "RTX 4090", 24, 0.39),
        _make_offer("3", "RunPod", "H100 SXM", 80, 2.49),
    ]
    tiers = {t["label"]: t for t in _build_tiers(offers)}
    assert tiers["16 GB+"]["cheapest_usd_hr"] == 0.25
    assert tiers["24 GB+"]["cheapest_usd_hr"] == 0.39
    assert tiers["48 GB+"]["cheapest_usd_hr"] is None
    assert tiers["80 GB+"]["cheapest_usd_hr"] == 2.49


def test_store_records_and_reads_history(tmp_path: Path) -> None:
    store = MarketStore(tmp_path / "market.db")
    store.record_snapshot([_make_offer("1", model="RTX 4090", price=0.38)])
    history = store.get_history("rtx 4090", hours=24)
    assert len(history) == 1
    assert history[0]["min_price"] == 0.38
    assert store.get_24h_lows()["RTX 4090"] == 0.38


def test_zone_classification_and_top_picks() -> None:
    assert _zone_for_region("Texas, US") == "US"
    assert _zone_for_region("Germany, DE") == "EUR"
    assert _zone_for_region("Switzerland (EU)") == "EUR"
    assert _zone_for_region("Japan, JP") == "ASIA"
    assert _zone_for_region("New Zealand, NZ") == "OTHER"
    assert _zone_for_region("Global") == "GLOBAL"

    asia = _make_offer("a", model="H100", vram=80, price=2.0)
    asia.region = "Japan, JP"
    eur = _make_offer("e", model="A100", vram=80, price=1.8)
    eur.region = "Germany, DE"
    us = _make_offer("u", model="RTX 4090", vram=24, price=0.4)
    us.region = "Texas, US"

    ordered = _filter_and_sort([asia, eur, us], sort="top_picks")
    assert [o.id for o in ordered] == ["u", "e", "a"]


def test_api_smoke(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "market.db", enable_background=False)
    app.state.scanner.offers = [_make_offer("1", model="RTX 4090", price=0.41)]
    client = TestClient(app)

    assert client.get("/healthz").json()["ok"] is True
    assert client.get("/api/summary").json()["total_offers"] == 1
    assert client.get("/api/offers?q=4090").json()["total_matched"] == 1
    assert client.get("/").status_code == 200
