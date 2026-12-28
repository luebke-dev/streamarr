/* Synthetic installer, dependency and game for the offline Wine integration test.
 * The test runner maps its private drive to a fresh output directory.
 */
#ifndef INSTALL_DRIVE
#define INSTALL_DRIVE "S:"
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string.h>

static int exists(const char *file) {
    return GetFileAttributesA(file) != INVALID_FILE_ATTRIBUTES;
}

static int write_byte(const char *file, char value) {
    HANDLE out = CreateFileA(file, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) return 0;
    DWORD size = 0;
    int success = WriteFile(out, &value, 1, &size, NULL) && size == 1;
    CloseHandle(out);
    return success;
}

static int read_byte(const char *file, char expected) {
    HANDLE in = CreateFileA(file, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (in == INVALID_HANDLE_VALUE) return 0;
    DWORD size;
    char value;
    int success = ReadFile(in, &value, 1, &size, NULL) && size == 1 && value == expected;
    CloseHandle(in);
    return success;
}

static const RECT button = {110, 110, 410, 180};
static LRESULT CALLBACK dialog(HWND hwnd, UINT msg, WPARAM w, LPARAM l) {
    if (msg == WM_PAINT) {
        PAINTSTRUCT paint;
        HDC dc = BeginPaint(hwnd, &paint);
        SetBkMode(dc, TRANSPARENT);
        TextOutA(dc, 35, 40, "Install the local test package", 30);
        HBRUSH green = CreateSolidBrush(RGB(31, 191, 94));
        FillRect(dc, &button, green);
        DeleteObject(green);
        TextOutA(dc, 214, 138, "Install", 7);
        EndPaint(hwnd, &paint);
        return 0;
    }
    if (msg == WM_LBUTTONUP) {
        POINT p = {LOWORD(l), HIWORD(l)};
        if (PtInRect(&button, p)) PostQuitMessage(0);
        return 0;
    }
    if (msg == WM_CLOSE) {
        PostQuitMessage(11);
        return 0;
    }
    return DefWindowProcA(hwnd, msg, w, l);
}

static int setup(void) {
    if (!exists("part1.bin") || !exists("part2.bin") || !exists("selective-de.bin") ||
        exists("optional-extra.bin") || !read_byte("C:\\prerequisite", 'P')) return 12;
    if (write_byte("part3.bin", '!')) return 13; /* package must be read only */
    WNDCLASSA wc = {0};
    wc.lpfnWndProc = dialog;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    wc.lpszClassName = "LocalFixture";
    if (!RegisterClassA(&wc)) return 14;
    HWND splash = CreateWindowA(wc.lpszClassName, "Preparing", WS_POPUP | WS_VISIBLE,
        180, 95, 10, 10, NULL, NULL, wc.hInstance, NULL);
    Sleep(200);
    DestroyWindow(splash);
    HWND window = CreateWindowA(wc.lpszClassName, "Streamarr fixture", WS_POPUP | WS_VISIBLE,
        218, 112, 520, 265, NULL, NULL, wc.hInstance, NULL);
    if (!window) return 15;
    UpdateWindow(window);
    MSG message;
    while (GetMessage(&message, NULL, 0, 0) > 0) DispatchMessage(&message);
    if (message.wParam != 0) return 16;
    /* Static window while output grows. The optional pack never runs. */
    HANDLE out = CreateFileA(INSTALL_DRIVE "\\asset.bin", GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) return 17;
    if (!CreateDirectoryA(INSTALL_DRIVE "\\Data", NULL) || !write_byte(INSTALL_DRIVE "\\Data\\language.bin", 'D')) return 22;
    static char block[256 * 1024];
    block[0] = 'D';
    for (int i = 0; i < 24; ++i) {
        DWORD n;
        if (!WriteFile(out, block, sizeof block, &n, NULL) || n != sizeof block) return 18;
        FlushFileBuffers(out);
        Sleep(500);
    }
    CloseHandle(out);
    if (!CopyFileA("setup.exe", INSTALL_DRIVE "\\demo.exe", TRUE)) return 19;
    SetWindowTextA(window, "Checking files");
    Sleep(800);
    if (!read_byte("part2.bin", '2') || !read_byte(INSTALL_DRIVE "\\asset.bin", 'D')) return 20;
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 1) return setup();
    if (argc != 2) return 31;
    if (!strcmp(argv[1], "prepare")) return write_byte("C:\\prerequisite", 'P') ? 0 : 32;
    if (!strcmp(argv[1], "init")) return write_byte("C:\\profile", 'P') ? 0 : 33;
    if (strcmp(argv[1], "play") || !read_byte("C:\\profile", 'P') ||
        exists("C:\\prerequisite") || exists("setup.exe") || !read_byte("asset.bin", 'D')) return 34;
    if (write_byte("asset.bin", '!')) return 35;
    if (GetEnvironmentVariableA("TEST_PRIVATE", NULL, 0) &&
        (!read_byte("Data\\language.bin", 'D') || !DeleteFileA("Data\\language.bin") ||
         !write_byte("Data\\language.bin", 'L') || !read_byte("Data\\language.bin", 'L'))) return 37;
    if (!write_byte("Save\\local.dat", 'S') || !write_byte("Mods\\skin", 'M')) return 36;
    MessageBoxA(NULL, "Private profile started", "Streamarr fixture", MB_OK);
    return 0;
}
