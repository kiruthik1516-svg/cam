#!/usr/bin/env python3
"""Add 12 DVR channels to SENTINEL. Run on the server from the repo root.

Edit the CAMERAS table below for your site.

  python3 scripts/add_cameras.py              add all 12; only channels 4 and 1 are switched on
  python3 scripts/add_cameras.py 4,1,5,8      add all 12; only these channels are switched on
  python3 scripts/add_cameras.py all          add all 12 and switch every one on

Safe to run again: existing cameras are updated, not duplicated.
"""
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# channel: (camera id, display name, zone)
CAMERAS = {
    1: ("lane", "Lane Gate", "Entrance Gate"),
    2: ("cam-02", "Camera 2", "General"),
    3: ("cam-03", "Camera 3", "General"),
    4: ("reception", "Reception Desk", "Reception"),
    5: ("staff-room", "Staff Room", "Staff Room"),
    6: ("cam-06", "Camera 6", "General"),
    7: ("cam-07", "Camera 7", "General"),
    8: ("lab", "Laboratory", "Laboratory"),
    9: ("cam-09", "Camera 9", "General"),
    10: ("cam-10", "Camera 10", "General"),
    11: ("cam-11", "Camera 11", "General"),
    12: ("cam-12", "Camera 12", "General"),
}

env = {}
for line in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()

arg = sys.argv[1] if len(sys.argv) > 1 else "4,1"
live = set(CAMERAS) if arg == "all" else {int(c) for c in arg.split(",")}

base = "https://" + env["PUBLIC_HOST"]
tls = ssl._create_unverified_context()  # the server uses its own certificate


def call(method, path, body=None, token=None, form=False):
    headers = {}
    data = None
    if body is not None:
        data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, context=tls, timeout=60) as res:
        return json.loads(res.read() or b"{}")


token = call("POST", "/api/auth/login",
             {"username": env.get("ADMIN_USERNAME", "admin"), "password": env["ADMIN_PASSWORD"]},
             form=True)["access_token"]

user = urllib.parse.quote(env["DVR_USERNAME"], safe="")
password = urllib.parse.quote(env["DVR_PASSWORD"], safe="")
template = env.get("DVR_RTSP_PATH", "cam/realmonitor?channel={channel}&subtype=1")

for channel, (cam_id, name, zone) in CAMERAS.items():
    url = "rtsp://%s:%s@%s:%s/%s" % (user, password, env["DVR_IP"], env.get("DVR_RTSP_PORT", "554"),
                                     template.replace("{channel}", str(channel)))
    camera = {"name": name, "zone": zone, "ip_address": env["DVR_IP"], "rtsp_url": url}
    try:
        try:
            call("POST", "/api/cameras", dict(camera, id=cam_id), token)
            action = "added"
        except urllib.error.HTTPError as err:
            if err.code != 409:
                raise
            action = "updated"
        state = "online" if channel in live else "offline"
        call("PUT", "/api/cameras/" + cam_id, dict(camera, status=state), token)
        print("channel %2d  %-11s %-7s %s" % (channel, cam_id, action, "ON" if channel in live else "off"))
    except urllib.error.HTTPError as err:
        print("channel %2d  %-11s FAILED: HTTP %s %s" % (channel, cam_id, err.code, err.read()[:200].decode(errors="replace")))
