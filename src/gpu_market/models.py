"""Normalized data models for GPU market offers."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(slots=True)
class GpuOffer:
    id: str
    provider: str
    gpu_model: str
    gpu_count: int
    vram_gb: float
    price_usd_hr: float
    price_per_vram: float | None
    price_type: str  # on-demand | community | secure | decentralized | marketplace
    availability: str  # available | limited | out_of_stock
    available_count: int | None
    total_count: int | None
    region: str | None
    interconnect: str | None
    reliability: float | None  # 0..100
    tflops: float | None
    cpu_cores: float | None
    ram_gb: float | None
    storage: str | None
    architecture: str | None
    url: str | None
    fetched_at: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class ProviderStatus:
    provider: str
    ok: bool
    offer_count: int
    available_count: int
    latency_ms: int
    fetched_at: str
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)
