// SPDX-License-Identifier: MIT

#include <windows.h>
#include <d3d12.h>
#include <dxgi1_4.h>
#include <wrl/client.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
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

static ComPtr<ID3D12Resource> Buffer(ID3D12Device *device, D3D12_HEAP_TYPE type,
                                    D3D12_RESOURCE_STATES state, const wchar_t *name)
{
  D3D12_HEAP_PROPERTIES heap = {};
  heap.Type = type;
  D3D12_RESOURCE_DESC desc = {};
  desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
  desc.Width = 256;
  desc.Height = 1;
  desc.DepthOrArraySize = desc.MipLevels = 1;
  desc.SampleDesc.Count = 1;
  desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
  ComPtr<ID3D12Resource> resource;
  Check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, state, nullptr,
                                        IID_PPV_ARGS(&resource)), "buffer");
  resource->SetName(name);
  return resource;
}

static void Fill(ID3D12Resource *resource, uint32_t value)
{
  D3D12_RANGE noRead = {0, 0};
  uint32_t *data = nullptr;
  Check(resource->Map(0, &noRead, reinterpret_cast<void **>(&data)), "map upload");
  for(unsigned i = 0; i < 64; i++)
    data[i] = value;
  D3D12_RANGE written = {0, 256};
  resource->Unmap(0, &written);
}

static void Wait(ID3D12Fence *fence)
{
  HANDLE event = CreateEventA(nullptr, FALSE, FALSE, nullptr);
  if(!event)
    std::exit(2);
  Check(fence->SetEventOnCompletion(1, event), "fence event");
  if(WaitForSingleObject(event, 10000) != WAIT_OBJECT_0)
    std::exit(3);
  CloseHandle(event);
}

int main()
{
  ComPtr<ID3D12Device> device;
  Check(D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&device)), "device");
  D3D12_COMMAND_QUEUE_DESC queueDesc = {};
  ComPtr<ID3D12CommandQueue> direct, compute;
  Check(device->CreateCommandQueue(&queueDesc, IID_PPV_ARGS(&direct)), "direct queue");
  queueDesc.Type = D3D12_COMMAND_LIST_TYPE_COMPUTE;
  Check(device->CreateCommandQueue(&queueDesc, IID_PPV_ARGS(&compute)), "compute queue");

  WNDCLASSA wc = {};
  wc.lpfnWndProc = DefWindowProcA;
  wc.hInstance = GetModuleHandleA(nullptr);
  wc.lpszClassName = "RenderDocQueueDependencyProbe";
  RegisterClassA(&wc);
  HWND window = CreateWindowA(wc.lpszClassName, "RenderDoc queue dependency probe",
                              WS_OVERLAPPEDWINDOW, 0, 0, 64, 64, nullptr, nullptr,
                              wc.hInstance, nullptr);
  if(!window)
    return 4;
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
  Check(factory->CreateSwapChainForHwnd(direct.Get(), window, &swapDesc, nullptr, nullptr,
                                       &swap), "swapchain");
  swap->Present(0, 0);

  auto oldUpload = Buffer(device.Get(), D3D12_HEAP_TYPE_UPLOAD,
                          D3D12_RESOURCE_STATE_GENERIC_READ, L"Initial upload");
  auto newUpload = Buffer(device.Get(), D3D12_HEAP_TYPE_UPLOAD,
                          D3D12_RESOURCE_STATE_GENERIC_READ, L"Producer upload");
  auto data = Buffer(device.Get(), D3D12_HEAP_TYPE_DEFAULT,
                     D3D12_RESOURCE_STATE_COMMON, L"Queue dependency data");
  auto result = Buffer(device.Get(), D3D12_HEAP_TYPE_READBACK,
                       D3D12_RESOURCE_STATE_COPY_DEST, L"Queue dependency result");
  Fill(oldUpload.Get(), 0x11111111);
  Fill(newUpload.Get(), 0x22222222);

  ComPtr<ID3D12CommandAllocator> directAlloc, computeAlloc;
  Check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,
                                       IID_PPV_ARGS(&directAlloc)), "direct allocator");
  Check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_COMPUTE,
                                       IID_PPV_ARGS(&computeAlloc)), "compute allocator");
  ComPtr<ID3D12GraphicsCommandList> init, producer, consumer;
  Check(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, directAlloc.Get(), nullptr,
                                  IID_PPV_ARGS(&init)), "init list");
  init->CopyBufferRegion(data.Get(), 0, oldUpload.Get(), 0, 256);
  Check(init->Close(), "close init");
  ID3D12CommandList *list = init.Get();
  direct->ExecuteCommandLists(1, &list);
  ComPtr<ID3D12Fence> initialized, dependency, done;
  Check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&initialized)), "init fence");
  Check(direct->Signal(initialized.Get(), 1), "signal initialized");
  Wait(initialized.Get());
  Check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&dependency)), "dependency");
  Check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&done)), "done fence");
  Check(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, directAlloc.Get(), nullptr,
                                  IID_PPV_ARGS(&producer)), "producer list");
  producer->CopyBufferRegion(data.Get(), 0, newUpload.Get(), 0, 256);
  Check(producer->Close(), "close producer");
  Check(device->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_COMPUTE, computeAlloc.Get(), nullptr,
                                  IID_PPV_ARGS(&consumer)), "consumer list");
  consumer->CopyBufferRegion(result.Get(), 0, data.Get(), 0, 256);
  Check(consumer->Close(), "close consumer");

  RENDERDOC_API_1_6_0 *api = nullptr;
  HMODULE module = GetModuleHandleA("renderdoc.dll");
  if(module)
  {
    auto getAPI = reinterpret_cast<pRENDERDOC_GetAPI>(GetProcAddress(module, "RENDERDOC_GetAPI"));
    if(!getAPI || !getAPI(eRENDERDOC_API_Version_1_6_0, reinterpret_cast<void **>(&api)))
      return 5;
    api->StartFrameCapture(device.Get(), window);
    if(!api->IsFrameCapturing())
      return 6;
  }

  // CPU submission order opposes GPU execution order; the wait must not be dropped.
  Check(compute->Wait(dependency.Get(), 1), "consumer wait");
  list = consumer.Get();
  compute->ExecuteCommandLists(1, &list);
  list = producer.Get();
  direct->ExecuteCommandLists(1, &list);
  Check(direct->Signal(dependency.Get(), 1), "producer signal");
  Check(compute->Signal(done.Get(), 1), "consumer signal");
  Wait(done.Get());

  D3D12_RANGE read = {0, 256};
  uint32_t *mapped = nullptr;
  Check(result->Map(0, &read, reinterpret_cast<void **>(&mapped)), "read result");
  uint32_t actual = mapped[0];
  D3D12_RANGE noWrite = {0, 0};
  result->Unmap(0, &noWrite);
  std::printf("queue dependency native-copy=0x%08x capture=%s\n", actual,
              api ? "injected" : "none");
  if(api && !api->EndFrameCapture(device.Get(), window))
    return 7;
  swap.Reset();
  DestroyWindow(window);
  return actual == 0x22222222 ? 0 : 8;
}
