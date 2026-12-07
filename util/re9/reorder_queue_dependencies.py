"""Create diagnostic copies with queue submissions ordered by recorded fences.

The original capture is never modified. A same-order round trip is emitted as
a control, so conversion effects can be separated from scheduling effects.
"""

import collections
import hashlib
import json
import os
import traceback
from pathlib import Path

import renderdoc as rd


directory = Path(os.environ["RE9_REORDER_OUTPUT"])
source_path = Path(os.environ["RE9_REORDER_INPUT"])
report = {"source": str(source_path), "phase": "starting"}
source = None
exit_code = 1


def save_report():
    (directory / "reorder_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )


def require_success(status):
    if status.code != rd.ResultCode.Succeeded:
        raise RuntimeError(str(status))


def schedule_operations(chunk_count, operations, initial_values):
    """Defer blocked queues, retaining every non-queue chunk and per-queue order."""
    signals = collections.defaultdict(list)
    for operation in operations.values():
        if operation["kind"] == "signal":
            signals[operation["fence"]].append(operation["value"])

    completed = dict(initial_values)
    external_waits = []
    for index, operation in operations.items():
        if operation["kind"] == "wait":
            fence, value = operation["fence"], operation["value"]
            if not any(signal >= value for signal in signals[fence]):
                completed[fence] = max(completed.get(fence, 0), value)
                external_waits.append({"chunk": index, **operation})

    pending = collections.defaultdict(collections.deque)
    order = []

    def drain():
        while True:
            ready = []
            for queue, indices in pending.items():
                if not indices:
                    continue
                index = indices[0]
                operation = operations[index]
                if (operation["kind"] != "wait"
                        or completed.get(operation["fence"], 0) >= operation["value"]):
                    ready.append((index, queue))
            if not ready:
                return
            index, queue = min(ready)
            pending[queue].popleft()
            operation = operations[index]
            order.append(index)
            if operation["kind"] == "signal":
                fence, value = operation["fence"], operation["value"]
                if value < completed.get(fence, 0):
                    raise RuntimeError("Fence rewind requires a more precise scheduler")
                completed[fence] = value

    for index in range(chunk_count):
        if index in operations:
            pending[operations[index]["queue"]].append(index)
            drain()
        else:
            order.append(index)
    drain()
    if any(pending.values()):
        raise RuntimeError("Unresolved fence dependency: " + repr(dict(pending)))
    if len(order) != chunk_count or set(order) != set(range(chunk_count)):
        raise RuntimeError("Scheduling dropped or duplicated a capture chunk")
    for queue in pending:
        before = [i for i, operation in operations.items() if operation["queue"] == queue]
        after = [i for i in order if i in operations and operations[i]["queue"] == queue]
        if before != after:
            raise RuntimeError("Scheduling changed within-queue ordering")
    return order, external_waits


def check_scheduler():
    operations = {
        0: {"queue": "compute", "kind": "wait", "fence": "f", "value": 1},
        1: {"queue": "compute", "kind": "execute"},
        2: {"queue": "direct", "kind": "execute"},
        3: {"queue": "direct", "kind": "signal", "fence": "f", "value": 1},
    }
    order, external = schedule_operations(4, operations, {})
    if order != [2, 3, 0, 1] or external:
        raise RuntimeError("Forward-wait scheduler characterization failed")
    operations[3] = {"queue": "direct", "kind": "execute"}
    order, external = schedule_operations(4, operations, {})
    if order != [0, 1, 2, 3] or len(external) != 1:
        raise RuntimeError("External-fence scheduler characterization failed")


def write_capture(path, structured, thumbnail):
    if path.exists():
        raise RuntimeError("Refusing to overwrite " + str(path))
    output = rd.OpenCaptureFile()
    try:
        output.SetMetadata(
            source.DriverName(), 0, thumbnail.type, thumbnail.width, thumbnail.height,
            thumbnail.data, source.TimestampBase(), source.TimestampFrequency()
        )
        require_success(output.Convert(str(path), "rdc", structured, None))
    finally:
        output.Shutdown()
    # Preserve non-frame sections, including any embedded runtime dependencies.
    output = rd.OpenCaptureFile()
    try:
        require_success(output.OpenFile(str(path), "", None))
        for index in range(source.GetSectionCount()):
            properties = source.GetSectionProperties(index)
            if properties.type != rd.SectionType.FrameCapture:
                require_success(output.WriteSection(
                    properties, source.GetSectionContents(index)
                ))
    finally:
        output.Shutdown()


try:
    check_scheduler()
    source = rd.OpenCaptureFile()
    require_success(source.OpenFile(str(source_path), "", None))
    report["phase"] = "reading_structured_capture"
    save_report()
    structured = source.GetStructuredData()
    original_chunks = list(structured.chunks)
    report["chunk_count"] = len(original_chunks)
    report["buffer_count"] = len(structured.buffers)
    report["raw_buffer_bytes"] = sum(len(buffer) for buffer in structured.buffers)
    buffer_hash = hashlib.sha256()
    for buffer in structured.buffers:
        buffer_hash.update(bytes(buffer))
    report["buffer_sha256"] = buffer_hash.hexdigest()
    operations = {}
    initial_values = {}
    for index, chunk in enumerate(original_chunks):
        if chunk.name == "ID3D12Device::CreateFence":
            initial_values[str(chunk.FindChild("pFence").data.basic.id)] = (
                chunk.FindChild("InitialValue").data.basic.u
            )
        if chunk.name not in (
            "ID3D12CommandQueue::ExecuteCommandLists",
            "ID3D12CommandQueue::Signal", "ID3D12CommandQueue::Wait",
        ):
            continue
        operation = {"queue": str(chunk.FindChild("pQueue").data.basic.id)}
        if chunk.name.endswith("ExecuteCommandLists"):
            operation["kind"] = "execute"
        else:
            operation["kind"] = "signal" if chunk.name.endswith("Signal") else "wait"
            operation["fence"] = str(chunk.FindChild("pFence").data.basic.id)
            operation["value"] = chunk.FindChild("Value").data.basic.u
        operations[index] = operation
    order, external_waits = schedule_operations(
        len(original_chunks), operations, initial_values
    )
    report["queue_order_before"] = [{"chunk": i, **op} for i, op in operations.items()]
    report["queue_order_after"] = [
        {"chunk": i, **operations[i]} for i in order if i in operations
    ]
    report["externally_satisfied_waits"] = external_waits
    report["all_chunks_preserved"] = True
    thumbnail = source.GetThumbnail(rd.FileType.JPG, 0)
    report["phase"] = "writing_same_order_control"
    save_report()
    control = directory / "grace_roundtrip_control.rdc"
    write_capture(control, structured, thumbnail)
    report["control"] = str(control)
    report["phase"] = "writing_fence_ordered_copy"
    save_report()
    structured.chunks = [original_chunks[index] for index in order]
    reordered = directory / "grace_fence_ordered_experiment.rdc"
    write_capture(reordered, structured, thumbnail)
    report["reordered"] = str(reordered)
    report["phase"] = "complete"
    exit_code = 0
except Exception:
    report["error"] = traceback.format_exc()
finally:
    if source is not None:
        source.Shutdown()
    save_report()
os._exit(exit_code)
