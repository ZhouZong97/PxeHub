/* Minimal streaming HTTP/HTTPS GET & POST helper for Windows PE (x64).
 * Links only against kernel32.dll and winhttp.dll (present in every 64-bit WinPE).
 * Usage:
 *   pppfetch.exe get  <url> <output_file>
 *   pppfetch.exe post <url>
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <winhttp.h>
#include <stdio.h>
#include <stdlib.h>

#define CHUNK_SIZE (1024 * 1024)

static int fail(const char *msg, DWORD err) {
    fprintf(stderr, "pppfetch: %s (err=%lu)\n", msg, (unsigned long)err);
    return 1;
}

int wmain(int argc, wchar_t **argv) {
    if (argc < 3) {
        fprintf(stderr, "Usage: pppfetch get <url> <out> | post <url>\n");
        return 2;
    }
    int is_get = (_wcsicmp(argv[1], L"get") == 0);
    int is_post = (_wcsicmp(argv[1], L"post") == 0);
    if ((!is_get && !is_post) || (is_get && argc < 4)) {
        fprintf(stderr, "Usage: pppfetch get <url> <out> | post <url>\n");
        return 2;
    }

    const wchar_t *url = argv[2];
    URL_COMPONENTS uc;
    wchar_t host[256] = {0};
    wchar_t path[2048] = {0};
    ZeroMemory(&uc, sizeof(uc));
    uc.dwStructSize = sizeof(uc);
    uc.lpszHostName = host;
    uc.dwHostNameLength = 256;
    uc.lpszUrlPath = path;
    uc.dwUrlPathLength = 2048;
    if (!WinHttpCrackUrl(url, 0, 0, &uc)) return fail("invalid URL", GetLastError());

    HINTERNET hSession = WinHttpOpen(L"pppfetch/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY,
                                     WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!hSession) return fail("WinHttpOpen failed", GetLastError());
    WinHttpSetTimeouts(hSession, 15000, 15000, 30000, 60000);

    HINTERNET hConnect = WinHttpConnect(hSession, host, uc.nPort, 0);
    if (!hConnect) { DWORD e = GetLastError(); WinHttpCloseHandle(hSession); return fail("WinHttpConnect failed", e); }

    DWORD flags = (uc.nScheme == INTERNET_SCHEME_HTTPS) ? WINHTTP_FLAG_SECURE : 0;
    HINTERNET hRequest = WinHttpOpenRequest(hConnect, is_post ? L"POST" : L"GET", path,
                                            NULL, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, flags);
    if (!hRequest) {
        DWORD e = GetLastError();
        WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return fail("WinHttpOpenRequest failed", e);
    }

    if (!WinHttpSendRequest(hRequest, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) ||
        !WinHttpReceiveResponse(hRequest, NULL)) {
        DWORD e = GetLastError();
        WinHttpCloseHandle(hRequest); WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return fail("HTTP request failed", e);
    }

    DWORD status = 0, sz = sizeof(status);
    WinHttpQueryHeaders(hRequest, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                        WINHTTP_HEADER_NAME_BY_INDEX, &status, &sz, WINHTTP_NO_HEADER_INDEX);
    if (status < 200 || status >= 300) {
        fprintf(stderr, "pppfetch: HTTP status %lu\n", (unsigned long)status);
        WinHttpCloseHandle(hRequest); WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return 1;
    }

    if (is_post) {
        WinHttpCloseHandle(hRequest); WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return 0;
    }

    wchar_t len_buf[64] = {0};
    DWORD len_sz = sizeof(len_buf);
    unsigned long long content_len = 0;
    if (WinHttpQueryHeaders(hRequest, WINHTTP_QUERY_CONTENT_LENGTH, WINHTTP_HEADER_NAME_BY_INDEX,
                            len_buf, &len_sz, WINHTTP_NO_HEADER_INDEX)) {
        content_len = _wcstoui64(len_buf, NULL, 10);
    }

    HANDLE hFile = CreateFileW(argv[3], GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (hFile == INVALID_HANDLE_VALUE) {
        DWORD e = GetLastError();
        WinHttpCloseHandle(hRequest); WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return fail("CreateFile failed", e);
    }

    BYTE *buf = (BYTE *)malloc(CHUNK_SIZE);
    if (!buf) {
        CloseHandle(hFile);
        WinHttpCloseHandle(hRequest); WinHttpCloseHandle(hConnect); WinHttpCloseHandle(hSession);
        return fail("out of memory", 0);
    }

    unsigned long long total = 0;
    int last_pct = -1;
    int rc = 0;
    for (;;) {
        DWORD read_bytes = 0;
        if (!WinHttpReadData(hRequest, buf, CHUNK_SIZE, &read_bytes)) {
            rc = fail("WinHttpReadData failed", GetLastError());
            break;
        }
        if (read_bytes == 0) break;
        DWORD written = 0;
        if (!WriteFile(hFile, buf, read_bytes, &written, NULL) || written != read_bytes) {
            rc = fail("WriteFile failed", GetLastError());
            break;
        }
        total += written;
        if (content_len > 0) {
            int pct = (int)((total * 100ULL) / content_len);
            if (pct != last_pct && (pct % 5 == 0 || pct == 100)) {
                printf("\r  Downloaded %d%% (%llu / %llu MiB)   ", pct,
                       total / (1024ULL * 1024ULL), content_len / (1024ULL * 1024ULL));
                fflush(stdout);
                last_pct = pct;
            }
        }
    }
    if (content_len > 0 && rc == 0) printf("\n");

    free(buf);
    CloseHandle(hFile);
    WinHttpCloseHandle(hRequest);
    WinHttpCloseHandle(hConnect);
    WinHttpCloseHandle(hSession);
    if (rc == 0 && content_len > 0 && total != content_len) {
        fprintf(stderr, "pppfetch: truncated download (%llu != %llu)\n", total, content_len);
        return 1;
    }
    return rc;
}
