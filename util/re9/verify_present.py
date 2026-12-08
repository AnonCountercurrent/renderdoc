"""Verify the first full replay's presented image without intermediate warm-up replays."""

import json
import os
import traceback
from pathlib import Path

import renderdoc as rd


directory = Path(os.environ["RE9_VERIFY_OUTPUT"])
paths = json.loads(os.environ["RE9_VERIFY_INPUTS"])
report = {"version": rd.GetVersionString(), "captures": []}
exit_code = 1


def require_success(status):
    if status.code != rd.ResultCode.Succeeded:
        raise RuntimeError(str(status))


def flatten(actions):
    for action in actions:
        yield action
        yield from flatten(action.children)


def save_report():
    (directory / "present_verification.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )


try:
    if not paths:
        raise RuntimeError("No capture inputs")
    for source in paths:
        path = Path(source)
        record = {"file": str(path), "phase": "opening"}
        report["captures"].append(record)
        save_report()
        capture = rd.OpenCaptureFile()
        controller = None
        try:
            require_success(capture.OpenFile(str(path), "", None))
            options = rd.ReplayOptions()
            options.apiValidation = os.environ.get("RE9_VERIFY_API_VALIDATION") == "1"
            status, controller = capture.OpenCapture(options, None)
            require_success(status)
            actions = list(flatten(controller.GetRootActions()))
            present = next(a for a in reversed(actions) if a.flags & rd.ActionFlags.Present)
            if present.copyDestination == rd.ResourceId.Null():
                raise RuntimeError("Present has no destination")
            controller.SetFrameEvent(present.eventId, True)
            require_success(controller.GetFatalErrorStatus())
            image = directory / (path.stem + ".first_present.png")
            save = rd.TextureSave()
            save.resourceId = present.copyDestination
            save.destType = rd.FileType.PNG
            save.alpha = rd.AlphaMapping.Discard
            require_success(controller.SaveTexture(save, str(image)))
            record.update({
                "phase": "complete", "present_eid": present.eventId,
                "image": str(image), "actions": len(actions),
                "messages": [
                    {"eid": m.eventId, "severity": str(m.severity), "description": m.description}
                    for m in controller.GetDebugMessages()
                ],
            })
        finally:
            if controller is not None:
                controller.Shutdown()
            capture.Shutdown()
    report["replay_completed"] = True
    exit_code = 0
except Exception:
    report["error"] = traceback.format_exc()
save_report()
os._exit(exit_code)
