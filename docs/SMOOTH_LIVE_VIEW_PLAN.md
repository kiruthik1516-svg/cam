# Smooth Live View and Faster Detection Plan

Status: proposed, 12 December 2026. Nothing in this plan is built yet.
Builds on [DETECTION_OPTIMIZATION_PLAN.md](DETECTION_OPTIMIZATION_PLAN.md), whose scorecard and release rule still apply.

## Goal

1. Every camera plays smoothly at its full frame rate, on any device and network.
2. Detection gets faster and more accurate, never worse.

**Release rule (unchanged):** a change ships only if no detection metric gets worse and at least one gets better, shown on the scorecard.

## Why 25 fps, not 30

The cameras send **25 fps** on both streams (measured 26.8-26.9 fps on channels 1 and 4). The app cannot show more frames than the camera produces.

The DVR may offer 30 fps in its settings. That costs about 20% more bandwidth and decoding for little visible difference, so the target is the camera's own 25 fps.

## Where we are

Measured on 12 December 2026: JarvisLabs CPU VM in Delhi (8 vCPU AMD EPYC 9554, 32 GB, no GPU), 12 cameras, Supabase database in Singapore.

| Metric | Value |
|---|---|
| Camera streams | sub-stream 1280x720 H.265 25 fps; main stream 1920x1080 H.265 25 fps |
| Video into the server | ~13 Mbps for 12 sub-streams (10 December) |
| Live view, measured inside the server | ~11 fps per camera, all 12 cameras stalling together for up to 2.6 s every few seconds |
| Live view, measured over the public link | ~1 fps, with streams timing out |
| Data to one viewer watching all 12 cameras | ~134 Mbps (JPEG frames) |
| AI frames per second, per camera | 0.35-0.42 |
| Time per AI frame, including waiting for an AI slot | 2.4-2.8 s |
| Person detection / face detection | 260-380 ms / 27-510 ms per frame |
| Backend CPU | ~5.2 of 8 cores |
| Database round trip, VM to Supabase | ~65 ms |
| Stability | backend stops responding within minutes |
| Detection accuracy | not measured |

## Why it freezes today

| Cause | Where | Effect |
|---|---|---|
| Saving a detection runs ~20 database round trips on the server's main loop, which also serves all video and pages. Login does the same. | `routers/detections.py` `create_detection`, `auth.py` `login_for_access_token` | Every stream and page waits on each save. Saves pile up, the 40 database connections run out, and the server hangs. |
| The server draws boxes on every frame and re-encodes it as a JPEG for every camera, then sends whole JPEGs to the browser. | `rtsp_stream_manager.py` `_process_loop`, `main.py` `_mjpeg_frame_generator` | High CPU, and ~11 Mbps per camera per viewer: far more than phones or the public link can carry. |
| Video and AI share the same server process and CPU. | same | When AI is busy, video slows. |

## Target design

Video and AI become two separate paths that never wait on each other.

```
cameras -> DVR -> Thoorigai5 (Tailscale) -> VM
                                           |-- stream relay -- browser plays the camera's own video (25 fps)
                                           |-- AI ------------ boxes and names, sent as small messages
                                                               the browser draws them on top of the video
```

- **Stream relay:** go2rtc or MediaMTX (both MIT-licensed) pulls each camera **once**. Browsers and the AI read from the relay, so office upload does not grow with viewers. The video is passed through without decoding or re-encoding.
- **Browser playback:** MSE over a WebSocket, which runs over normal HTTPS and works through Tailscale Funnel. WebRTC is lower-latency but needs UDP or a TURN server, so it comes later as an option.
- **Overlays:** the AI sends boxes with frame timestamps; the browser draws them on a canvas over the video. A tracker smooths boxes between AI frames.
- **Snapshots and evidence:** still produced by the server, but only on request, not for every frame.

## Phase 0: Stop the hangs (do first)

1. Move detection saving, login and logout off the main loop (run them in worker threads).
2. Save each detection in one database transaction, with fewer round trips.
3. Keep the edge logger's retries from flooding the server after a stall.

**Done when:** one hour with 12 cameras and 5 viewers gives no failed health checks, no connection-pool errors and no timed-out saves.

## Phase 1: Scorecard

As in the earlier plan (recall, false alarms, correct and wrong names, time to name), plus video metrics:

| Video metric | Must |
|---|---|
| Frames shown per second, per tile | 25 |
| Freezes over 1 s per hour | 0 |
| Delay from camera to screen | under 1.5 s with MSE; under 0.5 s with WebRTC (estimates) |
| Data per viewer, full grid | measured on phone, laptop, office and mobile networks |

## Phase 2: Smooth video, separate from AI

1. **DVR setting (site task):** set the sub-stream codec to **H.264**. Many browsers do not reliably play H.265. Without this, the relay must convert the video, which needs a GPU or a lot of CPU.
2. Run the stream relay on the VM; point the backend's camera readers at it instead of at the DVR.
3. Dashboard: play video through the relay; draw boxes from the AI messages.
4. Stop server-side drawing and JPEG encoding for live view.
5. **Phones:** the full grid is ~13 Mbps (all 12 sub-streams). Offer a 4-tile view, or use the DVR's third stream if it has one.

**Expected:** 25 fps video regardless of AI load, about 13 Mbps for a full grid instead of ~134, and CPU returned to detection.
**Risk:** Tailscale Funnel has bandwidth limits it does not publish. If it throttles video, open ports 80/443 on the VM and serve through Caddy with a real domain name.

## Phase 3: Faster AI

**The VM is fixed at 8 vCPU / 32 GB with no GPU** (the only configuration assigned to this project), so all of this phase runs on CPU.

1. **Decode less.** With the relay in place, the AI reads a lower-rate copy of each stream instead of decoding all 25 fps of 12 H.265 streams.
2. **Tune OpenVINO for this CPU.** Thread counts, parallel inference requests and `RTSP_MAX_CONCURRENT_AI`, tried together. The EPYC 9554 has AVX-512 VNNI and BF16; BF16 inference only if the scorecard shows no loss. No INT8.
3. **Batch across cameras.** One person-detection call for several cameras' frames instead of one call each.
4. **Smart priority.** Cameras with movement or people get more AI turns; quiet cameras keep a minimum rate so a person standing still is not missed.
5. **Skip repeated work on tracked people.** Re-run face detection and recognition on a tracked person only until they are named with confidence, then occasionally to confirm.

Target: 1.5 AI frames per second per busy camera, up from ~0.4 (a goal, not yet shown possible). That is still far below video rate, so boxes are smoothed by the tracker between AI frames.

**If more capacity is ever approved:** JarvisLabs lists an L4 GPU (24 GB, 32 vCPU) at $0.44/hr, which would allow roughly 5-10 AI frames per second per camera (estimate). Not part of this plan.

## Phase 4: Better detection with the freed capacity

Each item ships only if it passes the release rule.

1. **More AI frames per camera:** the biggest single gain. At 0.4 fps a person walking past in 2 s is often seen once or not at all.
2. **Faces from the main stream:** find people on the sub-stream, crop faces from the 1080p main stream. Adds office upload; start with entrance cameras.
3. Stronger recognition model, better enrolment, best-shot voting (earlier plan, Phase 3).
4. **Database closer to the VM:** Supabase in Mumbai instead of Singapore, if saves are still slow after Phase 0.

## Targets

| Metric | Today | After Phases 0-3 (same 8 vCPU VM) |
|---|---|---|
| Video, frames per second per tile | ~1-11 | 25 |
| Freezes | constant | none |
| AI frames per second, per busy camera | ~0.4 | ~1.5 (goal) |
| Time to name a person | 5-7 s | ~3 s (goal) |
| Accuracy | not measured | at or above baseline |
| Cost | $0.20/hr | $0.20/hr |

Goals and estimates are not yet shown to be reachable.

## Order of work

1. Phase 0: stop the hangs.
2. DVR sub-stream to H.264 (site task, can happen any time).
3. Phase 1 scorecard, alongside Phase 2.
4. Phase 2: relay and browser playback.
5. Phase 3, one item at a time.
6. Phase 4, one item at a time.
