"""Characterize whether legal nested maps preserve captured CPU uploads."""

import json
import os
import struct
import traceback
from pathlib import Path

import renderdoc as rd


directory = Path(os.environ["RE9_MAP_PROBE_DIR"])
phase = os.environ.get("RE9_MAP_PROBE_PHASE", "after")
report = {"phase": phase, "captures": []}
exit_code = 1


def require_success(status):
    if status.code != rd.ResultCode.Succeeded:
        raise RuntimeError(str(status))


def flatten(actions):
    for action in actions:
        yield action
        yield from flatten(action.children)


try:
    paths = sorted(directory.glob("map_probe_*_%s_capture.rdc" % phase))
    if not paths:
        raise RuntimeError("No matching probe captures found in " + str(directory))
    for path in paths:
        capture = rd.OpenCaptureFile()
        controller = None
        try:
            require_success(capture.OpenFile(str(path), "", None))
            status, controller = capture.OpenCapture(rd.ReplayOptions(), None)
            require_success(status)
            controller.SetFrameEvent(
                max(a.eventId for a in flatten(controller.GetRootActions())), True
            )
            resource = next(
                r.resourceId for r in controller.GetResources() if r.name == "Nested map result"
            )
            data = bytes(controller.GetBufferData(resource, 0, 256))
            actual = struct.unpack("<I", data[:4])[0]
            report["captures"].append({
                "file": str(path), "actual": "0x%08x" % actual,
                "expected": "0x22222222", "matches_native": actual == 0x22222222,
            })
            if actual != 0x22222222:
                raise RuntimeError("Replay differs from native result: " + str(path))
        finally:
            if controller is not None:
                controller.Shutdown()
            capture.Shutdown()
    exit_code = 0
except Exception:
    report["error"] = traceback.format_exc()
(directory / ("map_probe_%s_results.json" % phase)).write_text(
    json.dumps(report, indent=2), encoding="utf-8"
)
os._exit(exit_code)
