#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string>

static constexpr UINT WM_BRING_FRONT = WM_USER + 21;
static constexpr wchar_t MUTEX_NAME[] = L"Local\\PulseRec_SingleInstance_v1";

static std::wstring get_exe_dir() {
    wchar_t buf[MAX_PATH];
    DWORD len = GetModuleFileNameW(nullptr, buf, MAX_PATH);
    std::wstring path(buf, len);
    size_t pos = path.find_last_of(L"\\/");
    return (pos == std::wstring::npos) ? L"." : path.substr(0, pos);
}

static bool launch_cmd(const std::wstring& cmd_line, const std::wstring& work_dir) {
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    std::wstring mutable_cmd = cmd_line;

    BOOL ok = CreateProcessW(
        nullptr,
        &mutable_cmd[0],
        nullptr,
        nullptr,
        FALSE,
        CREATE_NO_WINDOW,
        nullptr,
        work_dir.c_str(),
        &si,
        &pi
    );
    if (!ok) return false;
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return true;
}

int WINAPI WinMain(HINSTANCE, HINSTANCE, LPSTR, int) {
    // Single-instance check: if PulseRec is already running, focus it and exit
    HANDLE existing = OpenMutexW(SYNCHRONIZE, FALSE, MUTEX_NAME);
    if (existing != nullptr) {
        CloseHandle(existing);
        HWND tray_hwnd = FindWindowW(L"PulseRecTrayClass", L"PulseRecTray");
        if (tray_hwnd != nullptr) {
            PostMessageW(tray_hwnd, WM_BRING_FRONT, 0, 0);
        }
        return 0;
    }

    std::wstring root = get_exe_dir();
    std::wstring app_dir = root + L"\\app";
    std::wstring main_py = app_dir + L"\\main.py";

    if (launch_cmd(L"pythonw.exe \"" + main_py + L"\"", app_dir)) {
        return 0;
    }
    if (launch_cmd(L"pyw.exe \"" + main_py + L"\"", app_dir)) {
        return 0;
    }
    if (launch_cmd(L"python.exe \"" + main_py + L"\"", app_dir)) {
        return 0;
    }

    MessageBoxW(
        nullptr,
        L"Could not find Python (pythonw.exe) on PATH.\nPlease install Python 3 and try again.",
        L"PulseRec",
        MB_OK | MB_ICONERROR
    );
    return 1;
}
