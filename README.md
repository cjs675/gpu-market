# GPU Market Scanner

Live GPU cloud pricing & capacity feed across 5 public, unauthenticated provider APIs:
- **Vast.ai** (on-demand host offers)
- **RunPod** (secure + community cloud)
- **Lium** (live pricing + fleet availability)
- **Akash Network** (decentralized marketplace)
- **SwissGPU** (EU/Switzerland USD rates)

Single Python service (`FastAPI` + `uvicorn` + `httpx` + SQLite WAL). Zero Node build step, ~35 MB RAM on Raspberry Pi 4.

## Local dev

```bash
uv venv
uv pip install -e ".[dev]"
make dev          # http://127.0.0.1:8100
make check        # ruff + pytest
```

## API

- `GET /api/offers` — filter (`q`, `provider`, `min_vram`, `max_price`, `available_only`, `tier`) & sort (`price_asc`, `price_desc`, `value_asc`, `vram_desc`, `tflops_desc`, `availability`)
- `GET /api/summary` — provider health, latency, and VRAM tier floor prices
- `GET /api/history?model=H100&hours=24` — floor price history from SQLite
- `POST /api/refresh` — trigger scan (15s cooldown)
- `GET /healthz` — health check

## Deploy on Pi 4 (`pi4-main` Cloudflare Tunnel)

```bash
# 1. Copy repo to Pi 4
scp -i ~/.ssh/pi4_ed25519 -r . data@pi4.local:~/sites/gpu-market

# 2. Install deps & systemd unit on Pi 4
cd ~/sites/gpu-market && ~/.local/bin/uv sync
sudo cp deploy/gpu-market.service /etc/systemd/system/gpu-market.service
sudo systemctl daemon-reload
sudo systemctl enable --now gpu-market

# 3. Add ingress rule to ~/.cloudflared/config.yml (BEFORE `- service: http_status:404`)
#   - hostname: gpu.drainsystems.dev
#     service: http://127.0.0.1:8100

# 4. Route DNS & restart consolidated tunnel
cloudflared tunnel route dns --overwrite-dns pi4-main gpu.drainsystems.dev
sudo systemctl restart cf-main
```
