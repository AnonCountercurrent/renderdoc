"""Export final and named late-frame stages from new captures without editing them."""

import json
import os
import struct
import traceback
from pathlib import Path

import renderdoc as rd


paths = json.loads(os.environ["RE9_VERIFY_INPUTS"])
directory = Path(os.environ["RE9_VERIFY_OUTPUT"])
report = {"version": rd.GetVersionString(), "captures": []}
exit_code = 1
stage_names = {
    "DeferredPS", "PS_Forward", "PreTonemap2_PS", "NewFinal",
    "OCIOTransformWithBakeLUTPS", "StretchBlt",
}


def save_report():
    (directory / "new_capture_verification.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )


def require_success(status):
    if status.code != rd.ResultCode.Succeeded:
        raise RuntimeError(str(status))


def flatten(actions):
    for action in actions:
        yield action
        yield from flatten(action.children)


def save_texture(controller, resource, path):
    save = rd.TextureSave()
    save.resourceId = resource
    save.destType = rd.FileType.PNG
    save.alpha = rd.AlphaMapping.Discard
    require_success(controller.SaveTexture(save, str(path)))


try:
    if not paths:
        raise RuntimeError("RE9_VERIFY_INPUTS must contain at least one capture")
    for source in paths:
        path = Path(source)
        record = {"file": str(path), "phase": "opening", "stages": []}
        report["captures"].append(record)
        save_report()
        capture = rd.OpenCaptureFile()
        controller = None
        try:
            require_success(capture.OpenFile(str(path), "", None))
            thumbnail = capture.GetThumbnail(rd.FileType.JPG, 1024)
            thumbnail_path = directory / (path.stem + ".thumbnail.jpg")
            thumbnail_path.write_bytes(bytes(thumbnail.data))
            record["thumbnail"] = str(thumbnail_path)
            options = rd.ReplayOptions()
            options.apiValidation = os.environ.get("RE9_VERIFY_API_VALIDATION") == "1"
            record["api_validation"] = options.apiValidation
            status, controller = capture.OpenCapture(options, None)
            require_success(status)
            actions = list(flatten(controller.GetRootActions()))
            draws = [a for a in actions if a.flags & rd.ActionFlags.Drawcall]
            record["last_event"] = max(a.eventId for a in actions)
            record["actions"] = len(actions)
            record["drawcalls"] = len(draws)
            record["dispatches"] = sum(bool(a.flags & rd.ActionFlags.Dispatch) for a in actions)
            selected = {}
            for action in draws[-70:]:
                controller.SetFrameEvent(action.eventId, True)
                pipeline = controller.GetPipelineState()
                shader = pipeline.GetShaderReflection(rd.ShaderStage.Pixel)
                if shader is None or shader.entryPoint not in stage_names:
                    continue
                if shader.entryPoint == "DeferredPS" and shader.entryPoint in selected:
                    continue
                selected[shader.entryPoint] = action.eventId
            for shader_name, event in selected.items():
                controller.SetFrameEvent(event, True)
                pipeline = controller.GetPipelineState()
                target = next(
                    d.resource for d in pipeline.GetOutputTargets()
                    if d.resource != rd.ResourceId.Null()
                )
                stage = {"eid": event, "shader": shader_name, "resource": str(target)}
                image = directory / (path.stem + "_eid%d_%s.png" % (event, shader_name))
                save_texture(controller, target, image)
                stage["image"] = str(image)
                if shader_name == "PreTonemap2_PS":
                    reflection = pipeline.GetShaderReflection(rd.ShaderStage.Pixel)
                    stage["constants"] = []
                    for binding in pipeline.GetConstantBlocks(rd.ShaderStage.Pixel):
                        name = reflection.constantBlocks[binding.access.index].name
                        if name != "Tonemap":
                            continue
                        descriptor = binding.descriptor
                        data = bytes(controller.GetBufferData(
                            descriptor.resource, descriptor.byteOffset, 112
                        ))
                        stage["constants"].append({
                            "name": name, "resource": str(descriptor.resource),
                            "offset": descriptor.byteOffset,
                            "floats": list(struct.unpack("<28f", data)),
                        })
                record["stages"].append(stage)
                save_report()
            controller.SetFrameEvent(record["last_event"], True)
            require_success(controller.GetFatalErrorStatus())
            present = next(a for a in reversed(actions) if a.flags & rd.ActionFlags.Present)
            resource = present.copyDestination
            if resource == rd.ResourceId.Null():
                raise RuntimeError("Present has no recorded destination")
            image = directory / (path.stem + ".final.png")
            save_texture(controller, resource, image)
            texture = next(t for t in controller.GetTextures() if t.resourceId == resource)
            record.update({
                "phase": "complete", "final_image": str(image),
                "present_resource": str(resource), "width": texture.width,
                "height": texture.height,
                "messages": [
                    {"eid": m.eventId, "severity": str(m.severity), "description": m.description}
                    for m in controller.GetDebugMessages()
                ],
            })
            save_report()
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
