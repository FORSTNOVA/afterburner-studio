// Disposable D3D11 workload for validating driver limits and external frame capture.
#include <windows.h>
#include <d3d11.h>
#include <cstdio>
#pragma comment(lib, "d3d11")
#pragma comment(lib, "user32")

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR args, int) {
    WNDCLASSW wc{};
    wc.hInstance = instance;
    wc.lpszClassName = L"StudioPresentProbe";
    wc.lpfnWndProc = DefWindowProcW;
    if (!RegisterClassW(&wc)) return 1;
    HWND window = CreateWindowW(wc.lpszClassName, L"Studio · D3D11 frame test",
        WS_OVERLAPPEDWINDOW | WS_VISIBLE, 72, 72, 640, 360, nullptr, nullptr, instance, nullptr);
    if (!window) return 2;
    DXGI_SWAP_CHAIN_DESC desc{};
    desc.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = 2;
    desc.OutputWindow = window;
    desc.Windowed = TRUE;
    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    IDXGISwapChain* chain;
    ID3D11Device* device;
    ID3D11DeviceContext* ctx;
    if (FAILED(D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0,
        nullptr, 0, D3D11_SDK_VERSION, &desc, &chain, &device, nullptr, &ctx))) return 3;
    ID3D11Texture2D* buffer;
    ID3D11RenderTargetView* view;
    if (FAILED(chain->GetBuffer(0, IID_PPV_ARGS(&buffer))) ||
        FAILED(device->CreateRenderTargetView(buffer, nullptr, &view))) return 4;
    SetForegroundWindow(window);
    MSG msg;
    const auto start = GetTickCount64();
    auto last = start;
    unsigned frames = 0;
    while (IsWindow(window) && GetTickCount64() - start < 60000) {
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        const float blue = lstrcmpW(args, L"--static") == 0 ? 0.20f : 0.15f + (GetTickCount64()%2000) / 30000.f;
        float color[4] = {0.05f, 0.12f, blue, 1.f};
        ctx->ClearRenderTargetView(view, color);
        if (FAILED(chain->Present(0, 0))) return 5;
        ++frames;
        const auto now = GetTickCount64();
        if (now - last >= 1000) {
            std::printf("%.3f\n", 1000.0 * frames / (now-last));
            std::fflush(stdout);
            last = now;
            frames = 0;
        }
    }
    view->Release(); buffer->Release(); chain->Release(); ctx->Release(); device->Release();
    return 0;
}
