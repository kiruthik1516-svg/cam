# Facial Recognition & Analytics Platform

An end-to-end, real-time facial recognition and vector-search analytics platform designed to bridge local edge-inference with a cloud-native Next.js dashboard.

## Description
This system processes live RTSP and webcam video feeds on edge devices, extracting facial embeddings and PPE/pose analytics using commercially licensed Apache-2.0/MIT ONNX Runtime and OpenVINO Open Model Zoo models. It synchronizes captures with a cloud-hosted PostgreSQL vector database (`pgvector`) via a dual-write pipeline. A full-stack Next.js and FastAPI dashboard consumes this data via WebSockets to provide real-time security alerts, attendance/footfall analytics, and forensic similarity searches across recorded detections.

## Key Features
- **Real-Time Edge Inference**: Low-latency face detection and re-identification using commercially licensed OpenVINO OMZ (`omz_face_0204_v1` / `omz_reid_0095_v1`) and YuNet/SFace fallback models running on ONNX Runtime CPU/GPU Execution Providers (see [docs/MODEL_COMPLIANCE.md](docs/MODEL_COMPLIANCE.md)).
- **`pgvector` Forensic Search**: Execute cosine-similarity searches (`<=>`) natively in PostgreSQL using HNSW indexing to find matching suspects from static photo uploads.
- **Live-Streaming Telemetry**: Bi-directional WebSockets push instantaneous security alerts, camera health events, and KPI changes directly to the React frontend.
- **Resilient Dual-Write Pipeline**: Employs a local `.csv` transaction log paired with asynchronous SQLAlchemy cloud inserts, ensuring resilience during network partitions.
- **Identity Deduplication**: Nearest-neighbor index scans compute vector distances to surface duplicate identities for merge review.
- **Robust Error Handling**: Granular React Error Boundaries prevent individual dashboard widgets from crashing the global UI.
- **Distributed Processing**: Offload heavy ML inference to GPU instances using the frame sender and detection service.

## Tech Stack
- **Frontend**: Next.js 16, React 19, TailwindCSS, Lucide Icons, @tanstack/react-query
- **Backend API**: Python 3.11, FastAPI, Uvicorn, WebSockets, SQLAlchemy 2.0 (ORM)
- **Computer Vision / AI**: ONNX Runtime (OpenVINO OMZ `face-detection-0204/0205` & `face-reidentification-retail-0095`, `RF-DETR` PPE, `YOLOX-S`, `RTMPose-S`), OpenCV, PyAV, FFmpeg (hardware-accelerated decode)
- **Database**: PostgreSQL 16 with pgvector extension (HNSW index)
- **Deployment**: Docker Compose v2 (Production & Dev profiles)

## Getting Started

```bash
# 1. Configure secrets (never commit .env)
cp .env.example .env
#    Required: POSTGRES_PASSWORD, SECRET_KEY, EDGE_API_KEY, ADMIN_PASSWORD, DVR_PASSWORD
#    Generate strong values with:  openssl rand -hex 32

# 2. Fetch model weights (not stored in git) - see models/README.md
# 3. Start the stack (Postgres + Redis + backend :1223 + dashboard :3000)
docker compose up -d --build
```

Local development without Docker:

```bash
# Backend (Python 3.11+)
pip install -r backend/requirements.txt
cd backend && python -m uvicorn main:app --port 1223

# Dashboard (Node 20+, pnpm)
cd facial-recognition-dashboard && pnpm install && pnpm dev
```

### Tests & checks

```bash
PYTHONPATH=backend:. pytest backend/tests -q      # backend (needs SECRET_KEY / EDGE_API_KEY env vars, see CI)
cd facial-recognition-dashboard
pnpm exec tsc --noEmit && pnpm run lint            # type-check + lint
E2E_PASSWORD=... pnpm test:e2e                     # Playwright smoke test (needs a running stack)
```

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `backend/` | FastAPI service: auth, REST/WebSocket API, Alembic migrations, tests |
| `facial-recognition-dashboard/` | Next.js operator dashboard |
| `facial_recognition/` | Edge pipeline: capture, detection, recognition, ledger |
| `engine_v2/` | Vision engine: pose/HOI, PPE, tracking, zone and hazard rules |
| `scripts/` | Batch audit, evaluation and maintenance tooling |
| `models/` | Model inventory and licences (weights are downloaded separately) |
| `docs/` | Architecture, deployment and compliance documentation |

## Data & Privacy

This project processes biometric data. The repository intentionally contains **no** footage, face crops,
enrolment images, per-person audit sheets, databases or credentials (see `.gitignore`).
Keep such material in private storage, and review `docs/MODEL_COMPLIANCE.md` before distributing model weights.

## High-Throughput 3K Surveillance Audit Engine (Engine v1 & Engine v2)

For forensic ingestion of continuous multi-day 3K surveillance footage (30 unbroken days of 3K HEVC @ 30 FPS, 998 clips, ~954 GB), the platform incorporates two high-throughput processing architectures:

### Engine v2: Computer Vision HOI Keypoint Fusion System
Engine v2 (engine_v2/) is our second-generation forensic surveillance engine designed specifically to eliminate bounding-box limitations on critical plant assets. Using Ultralytics YOLOv8-pose 17-keypoint skeletal tracking and sub-pixel Euclidean distance metrics from operator wrists to equipment zones, Engine v2 achieves **100% ground-truth recovery** of micro-switch toggles, automated cross-chunk FFmpeg video stitching, and multi-zone operational session clustering.

- **Architecture Specification:** [docs/ENGINE_V2_ARCHITECTURE_SPECIFICATION.md](docs/ENGINE_V2_ARCHITECTURE_SPECIFICATION.md)
- **Regression Testing & Precision Audit:** [docs/06_REGRESSION_TESTING_AND_GLOBAL_CALIBRATION_AUDIT.md](docs/06_REGRESSION_TESTING_AND_GLOBAL_CALIBRATION_AUDIT.md)
- **JarvisLabs Cloud GPU 30-Day Execution Guide:** [docs/JARVISLABS_30DAY_EXECUTION_GUIDE.md](docs/JARVISLABS_30DAY_EXECUTION_GUIDE.md)
- **Security Audit & Engine v2 Changelog:** [docs/ENGINE_V2_AND_SECURITY_AUDIT_CHANGELOG.md](docs/ENGINE_V2_AND_SECURITY_AUDIT_CHANGELOG.md)

#### Running Engine v2:
```bash
# Audit a single day (e.g. Day 25)
python -m engine_v2.run_engine_v2 --day 25

# Audit morning operational window (06:00 to 12:30)
python -m engine_v2.run_engine_v2 --day 25 --hours 6 13

# Production batch processing across all 30 days
python -m engine_v2.run_engine_v2 --all-days --workers 4

# Run the 4-tier automated surveillance regression test suite
python scripts/run_surveillance_regression_test.py

# Extract targeted incident clips from archive footage
python scripts/extract_day05_clips.py
```


### Cloud GPU Production Execution (JarvisLabs 30-Day Batch Runner)
For rapid multi-day processing on dedicated NVIDIA Cloud GPUs (RTX 4090 / A5000 / A6000), use the automated JarvisLabs orchestrator:

```bash
# 1. Automated cloud environment provisioning
bash scripts/setup_jarvislabs.sh

# 2. Run both Engine 1 and Engine 2 across all 30 days
python3 scripts/run_30day_jarvislabs.py --engine all --days 1-30 --cctv-dir /workspace/cctv --workers 4

# 3. Run Engine 2 only (HOI Computer Vision & Switch Incident Recovery)
python3 scripts/run_30day_jarvislabs.py --engine 2 --days 1-30 --cctv-dir /workspace/cctv

# 4. Run Engine 1 only (Face Vectorization & Persona Clustering)
python3 scripts/run_30day_jarvislabs.py --engine 1 --days 1-30 --workers 4

# 5. Long-running overnight execution with automatic instance shutdown
python3 scripts/run_30day_jarvislabs.py --engine all --days 1-30 --cctv-dir /workspace/cctv --auto-shutdown
```

### Engine v1: 4-Stage Distributed Pipeline (Legacy Baseline)
For forensic ingestion of continuous multi-day 3K surveillance footage (30 unbroken days of 3K HEVC @ 30 FPS, 998 clips, ~954 GB), the platform incorporates a 4-stage distributed processing pipeline:

```text
[Master 3K CCTV Footage (<archive-path>)] (Read-Only :ro)
               │
               ▼  (Direct Sequential Stream @ 45 MB/s)
[Stage 1: Hardware Sentry + Sniper Engine]
   ├── Hardware Sentry (Intel Iris Xe d3d11va + HEVC I-frame skipping)
   │     • Scans Doorway Choke-point [1250, 120, 1550, 380] at 115x real-time (22s / 45-min clip)
   │     • Filters IR sensor noise with calibrated human threshold (>1,000 px)
   │     • Skips 100% of unoccupied clips with zero disk writes
   └── Lossless Perimeter Sniper
         • Buffers active sessions: [-15s, +300s] with clip-boundary carry-over
         • Extracts 1:1 lossless perimeter crops [295, 20, 1490, 780] at 1 FPS
         • Compresses 31.8 GB/day of raw video into ~2.7 GB lossless candidate crops
               │
               ▼  (Lightweight tarball upload < 2 mins)
[Stage 2: Cloud GPU Vectorization (JarvisLabs RTX 5000 / A5000)]
   • Runs GPU-accelerated face detection and embedding extraction via ONNX Runtime / TensorRT
   • Computes forensic face sharpness & quality scores (0-100%)
   • Streams normalized unit vectors directly into PostgreSQL detections table
               │
               ▼  (Local Database Query)
[Stage 3: Spatial Behavior & Zone Collision Auditing]
   • DBSCAN / Cosine-distance clustering of tracklets into persistent identities (SUBJ-01 to SUBJ-XX)
   • Strict spatial polygon collision auditing against calibrated plant equipment:
       - Multiport Valves: [755, 220, 985, 360]
       - Ultimate Power Switch: [998, 155, 1090, 265]
       - RO Skid Controls: [945, 345, 1210, 510]
   • Auto-trims lossless 3K MP4 evidence clips for any equipment interactions
               │
               ▼
[Stage 4: Signed Executive Audit Dossier Compilation]
   • Compiles comprehensive PDF Surveillance Audit Dossier with cryptographic SHA-256 evidence hashes
   • Strict forensic objectivity: unassigned subjects cataloged strictly as Pending Identification
```

### Running the Surveillance Pipeline
```bash
# Stage 1: Hardware-accelerated candidate extraction (Days 1 to 10)
python scripts/stage1_sentry_sniper_pipeline.py --start-day 1 --end-day 10

# Stage 2: Cloud GPU vectorization
python scripts/stage2_cloud_worker.py --manifest ./data/stage1_candidates/day_01/manifest.json

# Validate ground-truth recall against PostgreSQL
python scripts/test_stage1_recall.py
```

## Architecture Options

### Option 1: Local Edge Processing
The standard edge-to-cloud architecture:
1. **Edge CV Node (`facial_recognition/`)**: A local Python process captures live video frames from RTSP streams or webcams, detects faces, extracts embedding vectors, and identifies known profiles using ONNX Runtime (`omz_apache` / `yunet_sface`). It maintains a local SQLite ledger (`event_ledger.py`) for offline resilience and syncs detections to the backend API.
2. **Backend API (`backend/`)**: A FastAPI server on port 1223 ingests edge events and persists them into PostgreSQL via SQLAlchemy. When `ENABLE_FORENSIC_SEARCH=true`, it loads the face model in memory to extract embeddings from photo uploads and run forensic vector similarity searches.
3. **Database (`PostgreSQL + pgvector`)**: Stores relational models (Profiles, Cameras, Alerts, Detections) and uses `pgvector` HNSW index scans with cosine distance (`<=>`) for vector searches.
4. **Dashboard (`facial-recognition-dashboard/`)**: A Next.js application that renders real-time feeds, telemetry, analytics, vector enrollment, and recorded footage audits.

### Option 2: Remote GPU Offloaded Detection
For edge machines without dedicated GPUs:
1. **Local Edge**: Runs `facial_recognition/pc_frame_sender.py` or uses remote detection in `main_cpu.py` / `main.py` with `REMOTE_DETECTION_URL`.
2. **Remote Detection Backend**: A GPU-enabled FastAPI backend instance exposes `POST /detect` secured with `EDGE_API_KEY`, performing GPU-accelerated face detection and embedding extraction before returning results.

See [GET_STARTED.md](GET_STARTED.md) and [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) for detailed configuration options.

## Design & Implementation Highlights
- **Headless Server Compatibility**: Fully containerized and verified for headless Linux and Windows environments.
- **WebSocket Push & Selective Sync**: Implemented WebSocket channels (`/ws/alerts`, `/ws/cameras`, `/ws/kpis`) with client invalidations via `@tanstack/react-query`.
- **Vector Index Search & Deduplication**: Employs PostgreSQL `pgvector` HNSW index scans with cosine distance (`<=>`) for fast candidate retrieval, paired with nearest-neighbor duplicate identity detection.
- **Resilient Offline Ledger**: Edge events persist locally in SQLite with deterministic SHA-256 event IDs for idempotent multi-node sync.

## Setup

### Option A: Full Docker Stack (Recommended)
1. Copy the example environment file:
   ```bash
   cp .env.example .env
   ```
2. Generate required secrets (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `SECRET_KEY`, `EDGE_API_KEY`, `ADMIN_PASSWORD`) as described in `docs/DEVELOPER_GUIDE.md`.
3. Launch the container stack:
   ```bash
   docker compose up -d --build
   ```
4. Verify the stack:
   ```bash
   python scripts/smoke_test.py
   ```
   - Dashboard: http://localhost:3000
   - Backend API: http://localhost:1223

### Option B: Local Development
1. **Backend**:
   ```bash
   cd backend
   pip install -r requirements.txt
   uvicorn main:app --reload --port 1223
   ```
2. **Frontend**:
   ```bash
   cd facial-recognition-dashboard
   pnpm install
   pnpm dev
   ```
3. **Edge Pipeline (Windows PowerShell)**:
   ```powershell
   .\scripts\run-cpu.ps1 -Setup      # First-time setup
   .\scripts\run-cpu.ps1             # Launch CPU edge runner
   ```

## Commands Cheat Sheet

### 1. Gallery & Unknown Faces Management
- **Dashboard Unregistered People**: View, name, assign, or merge unknown faces directly in the Sentinel Dashboard UI (`/api/unregistered-subjects`).
- **`python facial_recognition/enroll.py`**: Rebuilds the `gallery.npz` file from photos placed inside `facial_recognition/known_faces/`.

### 2. Edge Cameras & Detection
- **`.\scripts\run-cpu.ps1`**: Runs the CPU-optimized camera runner with multi-camera RTSP support.
- **`python facial_recognition/main_cpu.py --tier max`**: Runs CPU inference at 480x480 resolution for high-accuracy doorway capture.
- **`python facial_recognition/run.py`**: GPU camera runner for systems with NVIDIA CUDA support.

### 3. Verification & Auditing
- **`python scripts/smoke_test.py`**: Runs the 12-check end-to-end integration smoke test against a running backend stack.
- **`python scripts/generate_security_report_pdf.py`**: Generates the CCTV security compliance and gap audit report PDF.
- **`pytest backend/tests`**: Runs the backend automated test suite.

## Documentation
- **[Developer Guide](docs/DEVELOPER_GUIDE.md)**: Architecture, daily workflows, configuration reference, and roadmap.
- **[Getting Started](GET_STARTED.md)**: Setup guide for distributed and remote GPU deployments.
- **[Integration Guide](docs/INTEGRATION_GUIDE.md)**: Camera NVR integration, RTSP streaming, and authentication reference.
