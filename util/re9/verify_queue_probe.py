"""Check captured forward-wait copies using an unmodified replay implementation."""

import json
import os
import struct
import traceback
from pathlib import Path

import renderdoc as rd


directory = Path(os.environ["RE9_VERIFY_OUTPUT"])
cases = json.loads(os.environ["RE9_QUEUE_PROBE_CASES"])
report = {"version": rd.GetVersionString(), "cases": []}
exit_code = 1


def require_success(status):
    if status.code != rd.ResultCode.Succeeded:
        raise RuntimeError(str(status))


def flatten(actions):
    for action in actions:
        yield action
        yield from flatten(action.children)


try:
    if not cases:
        raise RuntimeError("No queue probe cases")
    for case in cases:
        capture = rd.OpenCaptureFile()
        controller = None
        try:
            require_success(capture.OpenFile(case["file"], "", None))
            options = rd.ReplayOptions()
            options.apiValidation = True
            status, controller = capture.OpenCapture(options, None)
            require_success(status)
            last = max(a.eventId for a in flatten(controller.GetRootActions()))
            controller.SetFrameEvent(last, True)
            resource = next(
                r.resourceId for r in controller.GetResources()
                if r.name == "Queue dependency result"
            )
            data = bytes(controller.GetBufferData(resource, 0, 256))
            values = struct.unpack("<64I", data)
            expected = case["expected"]
            record = {
                "file": case["file"], "expected": hex(expected), "actual": hex(values[0]),
                "matched": all(v == expected for v in values),
            }
            report["cases"].append(record)
            require_success(controller.GetFatalErrorStatus())
            if not record["matched"]:
                raise RuntimeError("Queue dependency result mismatch: " + repr(record))
        finally:
            if controller is not None:
                controller.Shutdown()
            capture.Shutdown()
    report["complete"] = True
    exit_code = 0
except Exception:
    report["error"] = traceback.format_exc()
(directory / "queue_probe_verification.json").write_text(
    json.dumps(report, indent=2), encoding="utf-8"
)
os._exit(exit_code)
