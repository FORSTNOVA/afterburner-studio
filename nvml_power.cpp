// One 'P' per sample. The parent closing its pipe ends the worker, even on a crash.
#define WIN32_LEAN_AND_MEAN
#define PSAPI_VERSION 2
#include <windows.h>
#include <psapi.h>
#include <cstdio>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    auto lib = LoadLibraryExW(L"nvml.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lib) {
        printf("LoadLibrary nvml.dll: %lu\n", GetLastError());
        return 1;
    }
    auto init = (int(*)())GetProcAddress(lib, "nvmlInit_v2");
    auto open = (int(*)(const char*, void**))GetProcAddress(lib, "nvmlDeviceGetHandleByPciBusId_v2");
    auto read = (int(*)(void*, unsigned*))GetProcAddress(lib, "nvmlDeviceGetPowerUsage");
    auto shutdown = (int(*)())GetProcAddress(lib, "nvmlShutdown");
    auto error = (const char*(*)(int))GetProcAddress(lib, "nvmlErrorString");
    if (!init || !open || !read || !shutdown || !error) {
        puts("Missing NVML power interface");
        return 1;
    }
    int rc = init();
    if (rc) {
        printf("nvmlInit_v2: %s\n", error(rc));
        return 1;
    }
    void *device = nullptr;
    rc = open(argv[1], &device);
    if (rc) printf("nvmlDeviceGetHandleByPciBusId_v2: %s\n", error(rc));
    else {
        bool first = true;
        int command;
        while ((command = getchar()) != EOF) {
            if (command != 'P') {
                puts("Invalid power request");
                rc = 1;
                break;
            }
            unsigned mw;
            rc = read(device, &mw);
            if (rc) {
                printf("nvmlDeviceGetPowerUsage: %s\n", error(rc));
                break;
            }
            // NVML also initializes on the first query. Release cold pages once
            // in this worker only. This does not reduce the commit charge.
            if (first) {
                first = false;
                if (!K32EmptyWorkingSet(GetCurrentProcess())) {
                    printf("K32EmptyWorkingSet: %lu\n", GetLastError());
                    rc = 1;
                    break;
                }
            }
            printf("%u\n", mw);
            if (fflush(stdout)) {
                rc = 1;
                break;
            }
        }
    }
    int status = shutdown();
    if (status) printf("nvmlShutdown: %s\n", error(status));
    return rc || status;
}
