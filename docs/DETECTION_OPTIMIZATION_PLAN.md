# Detection Optimization Plan

Status: proposed, 10 December 2026. Nothing in this plan is built yet.

## Goal

Make live detection faster and more accurate on any site, not only the one measured here.

**Release rule:** a change ships only if no detection metric gets worse and at least one gets better, shown on the scorecard (Phase 1).

## Where we are

Measured on 10 December 2026: 8 vCPU cloud server (AMD EPYC, no GPU), 12 cameras on sub-streams, 3 concurrent AI jobs. It was a 4-minute sample at a quiet time with nobody enrolled.

| Metric | Value |
|---|---|
| AI frames per second, per camera | 0.50-0.69 (average 0.56) |
| AI frames per second, all cameras | 6.75 |
| Time per AI frame | ~1,710 ms |
| of which waiting for an AI slot and minor overhead (calculated) | ~1,260 ms |
| of which person detection | 133 ms average |
| of which face detection | 317 ms average |
| of which face recognition | 0-2 ms (hardly any faces) |
| Backend CPU | ~75% |
| Load average | 10.1 on 8 cores |
| Backend memory | 1.9 GB |
| Incoming video | 13.1 Mbps |
| Time to name a person | 5-7 s (calculated, not tested) |
| Detection and recognition accuracy | **not measured** |

## What the code does today

| Finding | Where | Effect |
|---|---|---|
| Every camera draws overlays and encodes JPEG at up to 20 fps. We found no check for whether anyone is watching. | `backend/rtsp_stream_manager.py`, `_process_loop` | CPU spent on video, not detection (share not measured) |
| Every video frame is retrieved, though AI uses about one in every 1.8 s per camera. | same file, `_grab_loop` | Likely avoidable CPU |
| Each OpenVINO model has one inference request behind a lock, with no thread or throughput settings. | `engine_v2/inference_runtime.py`, `OpenVinoSessionWrapper` | AI jobs can queue on each other and compete for cores |
| The motion gate is overridden whenever 0.5 s has passed since the last scan. Cameras get a turn every ~1.8 s, so it never skips. | `rtsp_stream_manager.py`, `_process_ai_frame` | Moving and static cameras get equal CPU |
| When the person stage finds nobody, a second person model (PPE RF-DETR) runs, then a full-frame face search if that finds nobody too. | same function | Quiet cameras are the most expensive: ~530 ms face stage against ~30 ms on some busy ones |

## Phase 1: Scorecard

Without this, "better" cannot be proven.

**Tasks**
- Record clips covering: crowds, single walk-pasts, people far from the camera, side-on faces, night or low light, backlight, empty scenes. Use more than one site and camera type.
- Label who is visible, when, and where.
- Enrol a fixed test set of people. Include people in the clips who are **not** enrolled, to catch wrong names.
- Build a replay tool that feeds the files through the same code as live cameras, in two modes:
  - *every frame*: judges models and image inputs;
  - *real time*: judges speed changes, because frames the app is too slow for are missed.

**Metrics**

| Metric | Must |
|---|---|
| People found (recall) | not drop |
| Faces found (recall) | not drop |
| False detections per hour | not rise |
| Correct names | not drop |
| Wrong names | not rise |
| Walk-pasts that get named | not drop |
| Time to name, median and 95th percentile | not rise |
| AI frames per second per camera | not drop |

**Done when:** today's code has a baseline, and three runs of it agree closely enough to tell a real change from noise.

Recorded faces are personal data: get consent, restrict access, and keep clips out of git.

## Phase 2: Free up CPU without changing detection

Same models, same images, same thresholds.

1. **Encode video only when someone is watching.** Keep updating the camera's last-frame time, because it is set in the same block as the JPEG and camera status depends on it. Snapshots and anything else that reads the latest JPEG must still get a fresh one.
2. **Tune inference threading.** Try thread counts, parallel inference requests and the number of concurrent AI jobs (`RTSP_MAX_CONCURRENT_AI`) together. Pass these settings through `docker-compose.prod.yml`.
3. **Retrieve only the frames that will be used** by the AI loop or a live viewer.

**Done when:** frames per second rises and every accuracy metric matches the baseline.

## Phase 3: Spend that CPU on better detection

Each item is tested on its own and kept only if it passes the release rule.

1. **Smart priority.** Give more AI turns to cameras with movement or people. Every camera keeps at least its current rate, so this uses only the capacity Phase 2 frees.
2. **Sharper faces.** Find faces on the sub-stream, then crop them from the main stream for recognition. Costs bandwidth and decoding, so start with entrance cameras.
3. **Stronger recognition model.** Compare commercially licensed candidates. Recognition runs only when a face is found, so extra cost should be modest. Changing the model means re-computing enrolled faces: keep `FACE_CROP_KEY` set so stored crops can be reused.
4. **Better enrolment.** Several photos per person, including some from the real cameras.
5. **Better frame selection.** Weight identity votes toward a person's clearest, most frontal shots.

## Phase 4: Scale to any site

| Design | Best for | Trade-off |
|---|---|---|
| **Edge box with GPU at each site** (recommended) | Many sites | Hardware to install and maintain |
| Central GPU server | Many cameras, good uplink | All video crosses the internet |
| Central CPU server (current) | Demos, small sites | Cost grows quickly with cameras |

With edge boxes, each site runs its own AI and sends events and snapshots to the cloud dashboard, with live video on request. This needs a GPU build, which the production setup does not have yet.

## Targets

| Metric | Today | Target |
|---|---|---|
| AI frames per second, busy camera | 0.56 average across all cameras | 1.5 or more |
| Time to name | 5-7 s | under 3 s |
| Faces found | not measured | above baseline |
| Correct names | not measured | above baseline |
| Wrong names | not measured | at or below baseline |

These are goals. They have not been shown to be reachable on the current hardware.

## Not doing, unless the scorecard proves it safe

- Skipping scans on static scenes: can miss a person who is standing still.
- Dropping the fallback search when no person is found: can miss faces the person model overlooks.
- Compressed (INT8) models: faster, but can lose accuracy on small faces.

## Order of work

1. Scorecard and baseline.
2. Encode-on-demand (small, independent of the models; can be built alongside the scorecard).
3. Rest of Phase 2.
4. Phase 3, one item at a time.
5. Phase 4.
