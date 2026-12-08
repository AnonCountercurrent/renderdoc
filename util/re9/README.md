# RE9 Diagnostic Helpers

Read [the branch overview and limitations](../../RE9_WORKAROUND.md) first.
These scripts are deliberately outside the standard test suite. They preserve a
specific successful local diagnosis, not a general-purpose capture repair API.
No proprietary game data is distributed.

The Python helpers require the matching source-built RenderDoc Python module.
Run each in a **separate qrenderdoc worker process** with `--python`.
They call `os._exit` after writing their reports; do not paste them into a viewer
holding another capture or unsaved work.

## Capture

Use the upstream Windows x64 Development build. In PowerShell, substitute your
own build, game, and existing capture-directory paths:

```powershell
$build = 'C:\path\to\renderdoc\x64\Development'
$game = 'C:\path\to\game\re9.exe'
$captures = 'C:\path\to\captures'
$env:RENDERDOC_RE9_NATIVE_STREAMLINE = '1'
$env:RENDERDOC_RE9_SUBMIT_GPU_UPLOAD_SNAPSHOT = '1'
$env:SteamAppId = '3764200'
$env:SteamGameId = '3764200'
try {
    & "$build\renderdoccmd.exe" capture --working-dir (Split-Path $game) --capture-file "$captures\grace" $game
}
finally {
    Remove-Item Env:RENDERDOC_RE9_NATIVE_STREAMLINE
    Remove-Item Env:RENDERDOC_RE9_SUBMIT_GPU_UPLOAD_SNAPSHOT
    Remove-Item Env:SteamAppId
    Remove-Item Env:SteamGameId
}
```

This example uses process environment variables only. Use a fresh shell so the
cleanup does not remove pre-existing values you intended to retain.
Start Steam normally. Do not change persistent machine/user environment or game
files. Keep DLSS/frame generation disabled for the tested native-entry route.

Navigate to Bonus Content > Game Models > Grace > View. Wait for loading, then
press F12. `Enter` toggles the model-viewer help overlay. The log should identify a
real D3D12 frame capturer, not merely show that a DLL was injected.

`renderdoccmd capture` without `--wait-for-exit` returns the target-control
identifier on a successful launch, not a conventional zero exit code. In this
source version, identifiers 38920 through 38927 are successful target ports.

## Direct Replay

Open the original RDC with the matching source-built `qrenderdoc`. Recorded
forward queue waits are now resolved in the in-memory replay stream; there is
no mandatory offline finalization step for the tested captures.

Run the targeted scheduler tests with:

```powershell
& "$build\renderdoccmd.exe" test unit '[d3d12][queue]'
```

The source capture is not rewritten. Unresolvable dependency cycles produce
an explicit replay error. The limitations around external producers, memory
versions, and CPU fence signals still apply; see the branch overview.

## Offline Fence-Dependency Experiment

This is now an optional diagnostic control, not the normal opening workflow.
Create a **new, empty output directory**. Once the capture finishes writing:

```powershell
$tools = 'C:\path\to\renderdoc\util\re9'
$env:RE9_REORDER_INPUT = "$captures\grace_frameNUMBER.rdc"
$env:RE9_REORDER_OUTPUT = "$captures\ordering_run"
& "$build\qrenderdoc.exe" --python "$tools\reorder_queue_dependencies.py"
```

Outputs:

- `grace_roundtrip_control.rdc`: same-order conversion control.
- `grace_fence_ordered_experiment.rdc`: dependency-ordered experiment.
- `reorder_report.json`: operation order, payload hash, counts, external waits,
  and success/error information.

The source file is never modified. Existing output captures are not overwritten.
Every chunk and payload is retained; no draw, dispatch, discard, or resource
operation is removed. Per-queue operation order is preserved. Non-frame sections,
including embedded runtime dependencies, are copied.

Two small scheduler checks run before reading the capture. Unresolved dependency
cycles and fence rewinds are rejected. Waits without an in-frame satisfying
signal are reported as externally satisfied, which is a diagnostic assumption,
not proof that any external producer's data is present. This tool does not
associate differing CPU/GPU upload versions with rescheduled submissions.
Check the limitations in the branch overview before interpreting a result.

## Replay And Export Images

Create a separate output directory for verification:

```powershell
$inputCapture = "$captures\grace_frameNUMBER.rdc"
$env:RE9_VERIFY_INPUTS = ConvertTo-Json -Compress -InputObject @($inputCapture)
$env:RE9_VERIFY_OUTPUT = "$captures\verification_run"
$env:RE9_VERIFY_API_VALIDATION = '1'
& "$build\qrenderdoc.exe" --python "$tools\verify_capture.py"
```

This exports the native capture thumbnail, final presented texture, and selected
late-frame shader outputs. The JSON report includes EIDs, final resolution,
Tonemap buffer values when available, and validation messages.
The helper samples the last 70 draws for known RE9 stage names; it is not a
complete pass classifier. Intermediate floating-point color needs an appropriate
display range.

An execution-success report does **not** establish visual correctness. Compare
the exported final image, including hair and lighting, against the game reference
and native thumbnail. A BaseColor buffer is not a successful final image.
Closing the game normally before replay is recommended when GPU memory is tight.

For the originally validated frame, the final draw was EID3541 (`StretchBlt`) and
Present was EID3549. Those numbers are not portable across captures.

## Standalone Nested-Map Probe

Build `nested_map_probe.cpp` from an x64 Visual Studio developer prompt, using a
Windows SDK with GPU_UPLOAD definitions. From the repository root:

```bat
cl /nologo /EHsc /std:c++17 /I renderdoc\api\app util\re9\nested_map_probe.cpp /Fe:util\re9\nested_map_probe.exe /Fo:util\re9\nested_map_probe.obj d3d12.lib dxgi.lib user32.lib
```

Compiler products stay in the ignored tools output paths.
The executable is standalone and can also be launched
under `renderdoccmd capture`; it uses the in-application API when injected.

Cases:

```text
nested_map_probe.exe
nested_map_probe.exe nested
nested_map_probe.exe null-first
nested_map_probe.exe nested gpu-upload
nested_map_probe.exe null-first gpu-upload
```

GPU_UPLOAD cases require supported hardware/OS/driver. Each native copy should
return `0x22222222`. The pre-fix nested-Map replay returned `0x11111111`.

Example capture:

```powershell
$probe = "$tools\nested_map_probe.exe"
& "$build\renderdoccmd.exe" capture --capture-file "$captures\map_probe_nested_after" $probe nested
```

Use prefixes `map_probe_plain_after`, `map_probe_nested_after`,
`map_probe_null_first_after`, `map_probe_nested_gpu_after`, and
`map_probe_null_first_gpu_after` for the five cases, with the corresponding probe
arguments. The in-application capture should produce `_capture.rdc` suffixes.
Then run the readback verifier:

```powershell
$env:RE9_MAP_PROBE_DIR = $captures
$env:RE9_MAP_PROBE_PHASE = 'after'
& "$build\qrenderdoc.exe" --python "$tools\verify_nested_map.py"
```

It reads `map_probe_*_after_capture.rdc` files, checks the named `Nested map result`
buffer, writes `map_probe_after_results.json`, and fails on stale results or no
matching captures. Retain before/after captures separately.
