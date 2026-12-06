/* LlamaRunner bootloader. Built by packer/pack.py with MSVC; replaces PyInstaller's bootloader.

   The payload is resource RCDATA 101:
       "LLRPAK01" | id[16] (ASCII hex, names the cache dir) | u64 raw size | LZMS(archive)
   archive = repeated { u16 path_len | path (UTF-8, '/') | u32 size | data }

   Folder build (pack.py --onedir, default in build.bat): no payload; the runtime is the "runtime" folder next
   to the exe. Far fewer antivirus ML false positives than a self-extracting exe.

   Single-file build, first start: unpack to %LOCALAPPDATA%\LlamaRunner\runtime\<id>\ (named mutex guards concurrent
   starts, a marker file is written last). Later starts only check the marker. Python is then embedded
   in-process (python3X.dll is delay-loaded from that dir), so sys.executable stays LlamaRunner.exe and the
   app's "--mcp-bridge" / "--send-ctrl-c" self-relaunches keep working. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <compressapi.h>
#include <string.h>
#include <wchar.h>
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#pragma comment(lib, "cabinet.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "delayimp.lib")

#define APP L"LlamaRunner"
#define PAYLOAD_ID 101
#define HDR_SIZE 32
#define MARKER L".complete"
#define BOOT_MODULE L"_llr_boot"
#define PATHLEN 1024

static void die(const wchar_t *what, DWORD err)
{
    wchar_t msg[2048], syserr[512] = L"";
    if (err)
        FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, NULL, err, 0, syserr, 512, NULL);
    _snwprintf_s(msg, 2048, _TRUNCATE, L"%s\n\n%s", what, syserr);
    MessageBoxW(NULL, msg, APP L" - startup failed", MB_ICONERROR);
    ExitProcess(1);
}

static void join(wchar_t *out, const wchar_t *a, const wchar_t *b)
{
    if (_snwprintf_s(out, PATHLEN, _TRUNCATE, L"%s\\%s", a, b) < 0)
        die(L"Path too long.", 0);
}

/* create path and all its parents (errors ignored; the following CreateFile reports real problems) */
static void mkdirs(wchar_t *path)
{
    wchar_t *p = path;
    if (p[0] == L'\\' && p[1] == L'\\')
        return; /* UNC: let CreateDirectory on the full path fail or succeed below */
    for (p = path + 3; *p; p++) {
        if (*p == L'\\') {
            *p = 0;
            CreateDirectoryW(path, NULL);
            *p = L'\\';
        }
    }
    CreateDirectoryW(path, NULL);
}

static BOOL rmtree(const wchar_t *dir)
{
    wchar_t pat[PATHLEN], sub[PATHLEN];
    WIN32_FIND_DATAW fd;
    HANDLE h;
    join(pat, dir, L"*");
    h = FindFirstFileW(pat, &fd);
    if (h != INVALID_HANDLE_VALUE) {
        do {
            if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L".."))
                continue;
            join(sub, dir, fd.cFileName);
            if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
                if (fd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)
                    RemoveDirectoryW(sub); /* junction: remove the link, never its target */
                else
                    rmtree(sub);
            } else {
                SetFileAttributesW(sub, FILE_ATTRIBUTE_NORMAL);
                DeleteFileW(sub);
            }
        } while (FindNextFileW(h, &fd));
        FindClose(h);
    }
    return RemoveDirectoryW(dir);
}

static BOOL exists(const wchar_t *path)
{
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* Remove runtimes of other builds. Only complete ones (marker present) or leftovers of an earlier cleanup
   (".del"); a runtime still in use by a running older version cannot be renamed (its DLLs are loaded), so it
   is skipped and retried after the next update. */
static void cleanup_old(const wchar_t *base, const wchar_t *keep)
{
    wchar_t pat[PATHLEN], sub[PATHLEN], mark[PATHLEN], trash[PATHLEN];
    WIN32_FIND_DATAW fd;
    HANDLE h;
    size_t n;
    join(pat, base, L"*");
    h = FindFirstFileW(pat, &fd);
    if (h == INVALID_HANDLE_VALUE)
        return;
    do {
        if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || fd.cFileName[0] == L'.' ||
            !wcsncmp(fd.cFileName, keep, wcslen(keep)))
            continue;
        join(sub, base, fd.cFileName);
        n = wcslen(fd.cFileName);
        if (n > 4 && !wcscmp(fd.cFileName + n - 4, L".del")) {
            rmtree(sub);
            continue;
        }
        join(mark, sub, MARKER);
        if (!exists(mark))
            continue;
        _snwprintf_s(trash, PATHLEN, _TRUNCATE, L"%s.%lu.del", sub, GetTickCount());
        if (MoveFileExW(sub, trash, 0))
            rmtree(trash);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

static unsigned rd16(const unsigned char *p) { return p[0] | (unsigned)p[1] << 8; }
static unsigned rd32(const unsigned char *p) { return p[0] | (unsigned)p[1] << 8 | (unsigned)p[2] << 16 | (unsigned)p[3] << 24; }

static void unpack(const wchar_t *dir, const unsigned char *a, size_t n)
{
    wchar_t rel[512], path[PATHLEN], *slash, *p;
    size_t i = 0;
    while (i < n) {
        unsigned plen, size;
        int wl;
        HANDLE f;
        DWORD wrote;
        if (n - i < 2 || (plen = rd16(a + i), n - i - 2 < (size_t)plen + 4))
            die(L"Corrupt payload (entry header).", 0);
        i += 2;
        wl = MultiByteToWideChar(CP_UTF8, 0, (const char *)a + i, (int)plen, rel, 511);
        if (wl <= 0)
            die(L"Corrupt payload (entry name).", 0);
        rel[wl] = 0;
        i += plen;
        size = rd32(a + i);
        i += 4;
        if (n - i < size)
            die(L"Corrupt payload (entry size).", 0);
        for (p = rel; *p; p++)
            if (*p == L'/')
                *p = L'\\';
        join(path, dir, rel);
        slash = wcsrchr(path, L'\\');
        *slash = 0;
        mkdirs(path);
        *slash = L'\\';
        f = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (f == INVALID_HANDLE_VALUE)
            die(path, GetLastError());
        if (!WriteFile(f, a + i, size, &wrote, NULL) || wrote != size) {
            DWORD e = GetLastError();
            CloseHandle(f);
            die(path, e);
        }
        CloseHandle(f);
        i += size;
    }
}

/* returns TRUE if this call unpacked the runtime */
static BOOL ensure_runtime(const unsigned char *pl, DWORD plsize, const wchar_t *id, const wchar_t *dir)
{
    wchar_t mark[PATHLEN], mname[64];
    HANDLE m, f;
    BOOL fresh = FALSE;
    join(mark, dir, MARKER);
    if (exists(mark))
        return FALSE;
    _snwprintf_s(mname, 64, _TRUNCATE, L"Local\\LlamaRunner-unpack-%s", id);
    m = CreateMutexW(NULL, FALSE, mname);
    if (m)
        WaitForSingleObject(m, INFINITE); /* WAIT_ABANDONED also fine: the marker decides */
    if (!exists(mark)) {
        unsigned long long raw;
        DECOMPRESSOR_HANDLE dh;
        unsigned char *buf;
        SIZE_T got = 0;
        wchar_t tmp[PATHLEN];
        memcpy(&raw, pl + 24, 8);
        wcscpy_s(tmp, PATHLEN, dir);
        rmtree(tmp); /* leftovers of an interrupted unpack */
        mkdirs(tmp);
        if (!CreateDecompressor(COMPRESS_ALGORITHM_LZMS, NULL, &dh))
            die(L"Cannot create the LZMS decompressor.", GetLastError());
        buf = (unsigned char *)VirtualAlloc(NULL, (SIZE_T)raw, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        if (!buf)
            die(L"Out of memory while unpacking.", GetLastError());
        if (!Decompress(dh, pl + HDR_SIZE, plsize - HDR_SIZE, buf, (SIZE_T)raw, &got) || got != raw)
            die(L"Corrupt payload (decompression failed).", GetLastError());
        CloseDecompressor(dh);
        unpack(dir, buf, (size_t)raw);
        VirtualFree(buf, 0, MEM_RELEASE);
        f = CreateFileW(mark, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_HIDDEN, NULL);
        if (f == INVALID_HANDLE_VALUE)
            die(mark, GetLastError());
        CloseHandle(f);
        fresh = TRUE;
    }
    if (m) {
        ReleaseMutex(m);
        CloseHandle(m);
    }
    return fresh;
}

static int run_python(const wchar_t *dir)
{
    wchar_t dll[PATHLEN], exe[PATHLEN], zip[PATHLEN], msg[1024], name[32];
    PyConfig c;
    PyStatus st;
    wchar_t **argv;
    int argc;

    _snwprintf_s(name, 32, _TRUNCATE, L"python%d%d.dll", PY_MAJOR_VERSION, PY_MINOR_VERSION);
    join(dll, dir, name);
    /* load by full path (dependencies resolve from the same dir); the delay-load stubs then bind to it */
    if (!LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH)) {
        _snwprintf_s(msg, 1024, _TRUNCATE, L"Cannot load the Python runtime:\n%s", dll);
        die(msg, GetLastError());
    }
    if (!GetModuleFileNameW(NULL, exe, PATHLEN) || GetLastError() == ERROR_INSUFFICIENT_BUFFER)
        die(L"Exe path too long.", 0);
    join(zip, dir, L"lib.zip");
    argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv)
        die(L"Cannot parse the command line.", GetLastError());

    PyConfig_InitIsolatedConfig(&c); /* ignore PYTHON* env vars and user site-packages */
    c.install_signal_handlers = 1;
    c.configure_c_stdio = 1; /* binary stdio, like python.exe (the MCP bridge speaks JSON-RPC over pipes) */
    c.parse_argv = 0;        /* argv belongs to the app, not to Python */
    c.site_import = 0;
    c.write_bytecode = 0;
    c.pathconfig_warnings = 0;
    c.module_search_paths_set = 1;
#define CHECK(x) do { st = (x); if (PyStatus_Exception(st)) goto fail; } while (0)
    CHECK(PyConfig_SetString(&c, &c.home, dir)); /* sys.prefix -> _tkinter finds tcl\ here */
    CHECK(PyConfig_SetString(&c, &c.program_name, exe));
    CHECK(PyConfig_SetString(&c, &c.executable, exe));
    CHECK(PyConfig_SetString(&c, &c.run_module, BOOT_MODULE));
    CHECK(PyConfig_SetArgv(&c, argc, argv));
    CHECK(PyWideStringList_Append(&c.module_search_paths, zip));
    CHECK(PyWideStringList_Append(&c.module_search_paths, dir));
    CHECK(Py_InitializeFromConfig(&c));
#undef CHECK
    PyConfig_Clear(&c);
    LocalFree(argv);
    return Py_RunMain();
fail:
    PyConfig_Clear(&c);
    if (PyStatus_IsExit(st))
        return st.exitcode;
    _snwprintf_s(msg, 1024, _TRUNCATE, L"Python initialization failed.\n%hs: %hs", st.func ? st.func : "",
                 st.err_msg ? st.err_msg : "");
    die(msg, 0);
    return 1;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show)
{
    HRSRC r;
    HGLOBAL g;
    const unsigned char *pl;
    DWORD plsize, n;
    wchar_t id[17], base[PATHLEN], dir[PATHLEN];
    int i;
    (void)inst; (void)prev; (void)cmd; (void)show;

    r = FindResourceW(NULL, MAKEINTRESOURCEW(PAYLOAD_ID), MAKEINTRESOURCEW(10) /* RT_RCDATA */);
    if (!r) { /* folder build (pack.py --onedir): runtime\ next to the exe, nothing to unpack */
        wchar_t *slash;
        n = GetModuleFileNameW(NULL, base, PATHLEN);
        if (!n || n >= PATHLEN || !(slash = wcsrchr(base, L'\\')))
            die(L"Exe path too long.", 0);
        *slash = 0;
        join(dir, base, L"runtime");
        return run_python(dir);
    }
    if (!(g = LoadResource(NULL, r)) || !(pl = (const unsigned char *)LockResource(g)))
        die(L"Embedded runtime not found (the exe was not built by packer/pack.py?).", GetLastError());
    plsize = SizeofResource(NULL, r);
    if (plsize <= HDR_SIZE || memcmp(pl, "LLRPAK01", 8))
        die(L"Corrupt payload (bad header).", 0);
    for (i = 0; i < 16; i++)
        id[i] = (wchar_t)pl[8 + i];
    id[16] = 0;

    n = GetEnvironmentVariableW(L"LOCALAPPDATA", base, PATHLEN);
    if (!n || n >= PATHLEN) {
        n = GetTempPathW(PATHLEN, base);
        if (!n || n >= PATHLEN)
            die(L"Neither %LOCALAPPDATA% nor %TEMP% is usable.", GetLastError());
        if (base[n - 1] == L'\\')
            base[n - 1] = 0;
    }
    wcscat_s(base, PATHLEN, L"\\" APP L"\\runtime");
    join(dir, base, id);

    if (ensure_runtime(pl, plsize, id, dir))
        cleanup_old(base, id);
    return run_python(dir);
}
