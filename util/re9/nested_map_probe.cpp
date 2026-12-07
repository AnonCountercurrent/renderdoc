// SPDX-License-Identifier: MIT

#include <windows.h>
#include <d3d12.h>
#include <dxgi1_4.h>
#include <wrl/client.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "renderdoc_app.h"

using Microsoft::WRL::ComPtr;

static void Check(HRESULT result, const char *operation)
{
  if(FAILED(result))
  {
    std::fprintf(stderr, "%s failed: 0x%08lx\n", operation, (unsigned long)result);
    std::exit(1);
  }
}

int main(int argc, char **argv)
{
  const bool nested = argc > 1 && std::strcmp(argv[1], "nested") == 0;
  const bool nullFirst = argc > 1 && std::strcmp(argv[1], "null-first") == 0;
  const bool gpuUpload = argc > 2 && std::strcmp(argv[2], "gpu-upload") == 0;
  ComPtr<ID3D12Device> device;
  Check(D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&device)), "device");
  D3D12_COMMAND_QUEUE_DESC queueDesc = {};
  ComPtr<ID3D12CommandQueue> queue;
  Check(device->CreateCommandQueue(&queueDesc, IID_PPV_ARGS(&queue)), "queue");

  WNDCLASSA windowClass = {};
  windowClass.lpfnWndProc = DefWindowProcA;
  windowClass.hInstance = GetModuleHandleA(nullptr);
  windowClass.lpszClassName = "RenderDocNestedMapProbe";
  RegisterClassA(&windowClass);
  HWND window = CreateWindowA(windowClass.lpszClassName, "RenderDoc nested-map probe",
                              WS_OVERLAPPEDWINDOW, 0, 0, 64, 64, nullptr, nullptr,
                              windowClass.hInstance, nullptr);
  if(!window)
    return 2;
  ComPtr<IDXGIFactory4> factory;
  Check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)), "factory");
  DXGI_SWAP_CHAIN_DESC1 swapDesc = {};
  swapDesc.Width = swapDesc.Height = 64;
  swapDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
  swapDesc.SampleDesc.Count = 1;
  swapDesc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
  swapDesc.BufferCount = 2;
  swapDesc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
  ComPtr<IDXGISwapChain1> swap;
  Check(factory->CreateSwapChainForHwnd(queue.Get(), window, &swapDesc, nullptr, nullptr, &swap),
        "swapchain");
  swap->Present(0, 0);

  D3D12_RESOURCE_DESC bufferDesc = {};
  bufferDesc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
  bufferDesc.Width = 256;
  bufferDesc.Height = 1;
  bufferDesc.DepthOrArraySize = 1;
  bufferDesc.MipLevels = 1;
  bufferDesc.SampleDesc.Count = 1;
  bufferDesc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
  D3D12_HEAP_PROPERTIES heap = {};
  heap.Type = gpuUpload ? D3D12_HEAP_TYPE_GPU_UPLOAD : D3D12_HEAP_TYPE_UPLOAD;
  ComPtr<ID3D12Resource> upload;
  Check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &bufferDesc,
                                        D3D12_RESOURCE_STATE_GENERIC_READ, nullptr,
                                        IID_PPV_ARGS(&upload)), "upload");
  upload->SetName(L"Nested map upload");
  heap.Type = D3D12_HEAP_TYPE_READBACK;
  ComPtr<ID3D12Resource> readback;
  Check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &bufferDesc,
                                        D3D12_RESOURCE_STATE_COPY_DEST, nullptr,
                                        IID_PPV_ARGS(&readback)), "readback");
  readback->SetName(L"Nested map result");

  D3D12_RANGE noRead = {0, 0};
  uint32_t *mapped = nullptr;
  if(nullFirst)
    Check(upload->Map(0, &noRead, nullptr), "initial map without pointer");
  Check(upload->Map(0, &noRead, reinterpret_cast<void **>(&mapped)), "map with pointer");
  for(unsigned int i = 0; i < 64; ++i)
    mapped[i] = 0x11111111;
  if(nested || nullFirst)
  {
    if(nested)
      Check(upload->Map(0, &noRead, nullptr), "nested map without pointer");
    upload->Unmap(0, nullptr);
  }

  RENDERDOC_API_1_6_0 *api = nullptr;
  HMODULE module = GetModuleHandleA("renderdoc.dll");
  if(module)
  {
    auto getAPI = reinterpret_cast<pRENDERDOC_GetAPI>(GetProcAddress(module, "RENDERDOC_GetAPI"));
    if(!getAPI || !getAPI(eRENDERDOC_API_Version_1_6_0, reinterpret_cast<void **>(&api)))
      return 3;
    api->StartFrameCapture(device.Get(), window);
    if(!api->IsFrameCapturing())
    {
      std::fprintf(stderr, "Programmatic frame capture did not start\n");
      return 4;
    }
  }
  for(unsigned int i = 0; i < 64; ++i)
    mapped[i] = 0x22222222;
  MemoryBarrier();

  ComPtr<ID3D12CommandAllocator> allocator;
  Check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&allocator)),
        "allocator");
  ComPtr<ID3D12GraphicsCommandList> list;
  Check(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator.Get(), nullptr,
                                  IID_PPV_ARGS(&list)), "command list");
  list->CopyBufferRegion(readback.Get(), 0, upload.Get(), 0, 256);
  Check(list->Close(), "close");
  ID3D12CommandList *lists[] = {list.Get()};
  queue->ExecuteCommandLists(1, lists);
  ComPtr<ID3D12Fence> fence;
  Check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)), "fence");
  HANDLE event = CreateEventA(nullptr, FALSE, FALSE, nullptr);
  Check(queue->Signal(fence.Get(), 1), "signal");
  Check(fence->SetEventOnCompletion(1, event), "event");
  if(WaitForSingleObject(event, 10000) != WAIT_OBJECT_0)
    return 5;
  CloseHandle(event);

  D3D12_RANGE readRange = {0, 256};
  uint32_t *result = nullptr;
  Check(readback->Map(0, &readRange, reinterpret_cast<void **>(&result)), "read result");
  const uint32_t actual = result[0];
  std::printf("%s %s native-copy=0x%08x capture=%s\n",
              nullFirst ? "null-first" : nested ? "nested" : "plain",
              gpuUpload ? "gpu-upload" : "upload",
              actual, api ? "injected" : "none");
  readback->Unmap(0, &noRead);
  if(api && !api->EndFrameCapture(device.Get(), window))
    return 6;
  upload->Unmap(0, nullptr);
  swap.Reset();
  DestroyWindow(window);
  return actual == 0x22222222 ? 0 : 7;
}
