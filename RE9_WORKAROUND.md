# Experimental RE9 D3D12 Capture / Replay Workaround

This branch preserves an **AI-assisted downstream debugging experiment**, based
on upstream commit `4eccbe87176c44bad9b7eabdb1df26ce5b91f8d7`
(`v1.47-115-g4eccbe871`, reporting RenderDoc 1.48).
It is not an official RenderDoc release, a RenderDocBread change, an upstream
contribution, or a general claim of Streamline/DLSS compatibility.

The tested target is Resident Evil Requiem's Grace (Jacket) model preview with
SDR output, DLSS/frame generation disabled, and a 3840 x 2160 final swapchain.
The build and scripts restored the complete hair, material lighting, and final
post-processing in that frame, rather than substituting a BaseColor buffer.

## Changes

| Area | Change | Scope |
| --- | --- | --- |
| D3D12 device | Return the wrapped `ID3D12Object` interface | Preserve COM identity |
| Resource Map/Unmap | Track pointerless and nested Map lifetimes | Five standalone probe cases passed |
| Large upload replay | Include `D3D12_HEAP_TYPE_GPU_UPLOAD` in existing remapping | Replay resource/initial-content handling |
| Streamline graphics exports | Opt-in routing to native D3D12/DXGI entry points | Capture launch experiment only |
| Submission capture | Opt-in GPU-visible snapshots of referenced unmapped GPU_UPLOAD buffers | Diagnostic capture workaround |
| Replay queue scheduling | Defer blocked queue operations until recorded fence producers execute | In-memory replay ordering; original RDC unchanged |
| Offline script | Order queue operations using recorded fence dependencies | Separate derived capture; preserve the source |

## Capture And Replay Both Matter

There were separate issues:

1. The game resolved graphics entry points through `sl.interposer.dll`, bypassing
   the ordinary system-DLL interception path.
2. GPU_UPLOAD buffer contents changed between the intercepted Unmap snapshot and
   queue submission. The old snapshot did not match the constant-buffer layout
   referenced by the submitted command list.
3. Replaying submissions in CPU-call order did not respect a recorded forward
   cross-queue fence dependency.

The first validated workflow required capture-side snapshots **and** offline
dependency ordering. The source now performs dependency ordering automatically
when loading a capture for replay, so the separate ordering script is no longer
required for the tested raw captures. It remains useful as an independent
diagnostic control.

The loader scans queue operations and retains each queue's FIFO order. A forward
wait defers that queue until its recorded producer signals. CPU resource creation,
command recording, and memory-write chunks keep their captured relative order;
producers are not moved before their command recording. The reordered stream
exists only in memory and is reused for event selection and partial replay.
Structured export and the original RDC file remain unchanged.

Reordering an older capture cannot invent missing upload data. A file opening
successfully is not proof of correct final-image replay.

## Build And Usage

See the [diagnostic tools and reproduction instructions](util/re9/README.md).
Build from this branch using the upstream
[Windows compilation instructions](docs/CONTRIBUTING/Compiling.md).
The tested configuration was x64 Development on an NVIDIA RTX 4080.

Capture-only switches, set for the launched child process:

```text
RENDERDOC_RE9_NATIVE_STREAMLINE=1
RENDERDOC_RE9_SUBMIT_GPU_UPLOAD_SNAPSHOT=1
```

No switch or offline conversion is needed to open the tested raw captures with
the matching source build. Both capture-only switches are disabled by default;
replay dependency ordering is enabled by default on this experimental branch.
For a diagnostic negative control only, set
`RENDERDOC_RE9_REPLAY_QUEUE_DEPENDENCIES=0` in the viewer process to restore the
old CPU-order replay. This can reproduce incorrect images; it is not a repair.
The native route bypasses Streamline proxy creation: do not treat it as validation
of DLSS, frame generation, Reflex, or other Streamline features.

## Validation And Limits

- The modified source built successfully before publication.
- Native and replayed standalone Map probes returned `0x22222222` for plain
  upload, nested upload, null-first upload, nested GPU_UPLOAD, and null-first
  GPU_UPLOAD. The old build replayed the nested cases with stale data.
- The game frame retained all 7,190 structured chunks and 2,475 payload buffers.
- Three independent replay runs, including API validation, completed, followed
  by a GUI check with the matching source build.
- Model-foreground average absolute RGB error against the native static-scene
  reference was approximately 1.04/255 (PSNR 42.1 dB).
- Game HDR output remained disabled. Internal floating-point scene color is
  expected to look overbright with a default 0..1 texture display range.
- A later close-up raw capture replayed with a black face and jacket in the old
  CPU-order path. Native in-memory ordering restored the face, jacket lighting,
  and hair without converting the RDC. A full-body raw control and the original
  ordered reference also replayed successfully.
- The queue scheduler's five unit-test sections cover already ordered work,
  forward dependencies with intervening CPU recording, 64-bit fence values,
  initially completed/out-of-frame waits, and rejected cycles.

These are results for a specific tested frame, not an automated guarantee for
all captures. In particular, the verified frame's six submission-time snapshots
of its GPU_UPLOAD buffer were byte-identical. Neither the native scheduler nor
the ordering script is a general solution for differing per-submit memory
versions, CPU fence signals, external producers, fence rewinds, or arbitrary
asynchronous data dependencies. Unresolvable native dependency cycles fail
explicitly rather than silently discarding waits. Waits without an in-frame
satisfying signal retain the old externally-satisfied assumption. Compare the
final exported image with the native thumbnail.

Snapshots incur GPU copies, waits, and capture-size overhead. They do not explain
every possible cause of writes escaping tracking. No universal engine-side
Map/Unmap misuse is asserted.

The original verified frame and full-body control have no resource-barrier
state mismatch errors. The close-up capture still reports seven texture
transition mismatches despite its restored final image; do not interpret the
visual repair as a clean API-validation result for that capture.
Other warnings remain. In particular, RenderDoc attempts to expand a full descriptor heap by
16 slots, fails at the 1,000,000-descriptor limit, and successfully falls back to
its original size. Placed-resource alias ambiguity and pipeline warnings are
also present. Shader-debug instrumentation is not comprehensively verified.

Only source code and diagnostic helpers are published. No game assets, captures,
screenshots, binaries, local paths, credentials, or private debugging logs are
included. No upstream issue or pull request is created by this publication.
