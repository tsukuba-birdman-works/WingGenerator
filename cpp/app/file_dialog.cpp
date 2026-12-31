#include "file_dialog.h"

#include <cstdio>
#include <string>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <commdlg.h>
#endif

namespace winggen {

#ifdef _WIN32
namespace {
std::string make_win_filter(const std::string& filter_name, const std::string& filter_pattern) {
    std::string flt;
    flt.append(filter_name);
    flt.push_back('\0');
    flt.append(filter_pattern);
    flt.push_back('\0');
    flt.append("All Files");
    flt.push_back('\0');
    flt.append("*.*");
    flt.push_back('\0');
    flt.push_back('\0');
    return flt;
}
}  // namespace

std::optional<std::string> open_file_dialog(const std::string& title,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern) {
    char buf[MAX_PATH] = {};
    std::string flt = make_win_filter(filter_name, filter_pattern);
    OPENFILENAMEA ofn = {};
    ofn.lStructSize = sizeof(ofn);
    ofn.lpstrFilter = flt.c_str();
    ofn.lpstrFile = buf;
    ofn.nMaxFile = MAX_PATH;
    ofn.lpstrTitle = title.c_str();
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    if (GetOpenFileNameA(&ofn)) return std::string(buf);
    return std::nullopt;
}

std::optional<std::string> save_file_dialog(const std::string& title,
                                            const std::string& default_name,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern) {
    char buf[MAX_PATH] = {};
    std::snprintf(buf, sizeof(buf), "%s", default_name.c_str());
    std::string flt = make_win_filter(filter_name, filter_pattern);
    OPENFILENAMEA ofn = {};
    ofn.lStructSize = sizeof(ofn);
    ofn.lpstrFilter = flt.c_str();
    ofn.lpstrFile = buf;
    ofn.nMaxFile = MAX_PATH;
    ofn.lpstrTitle = title.c_str();
    ofn.Flags = OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR;
    if (GetSaveFileNameA(&ofn)) return std::string(buf);
    return std::nullopt;
}

std::optional<std::string> select_folder_dialog(const std::string&) {
    return std::nullopt;
}

std::vector<std::string> open_files_dialog(const std::string& title,
                                           const std::string& filter_name,
                                           const std::string& filter_pattern) {
    if (auto p = open_file_dialog(title, filter_name, filter_pattern)) return {*p};
    return {};
}
#else
namespace {
std::optional<std::string> run_pipe_cmd(const std::string& cmd) {
    FILE* fp = popen(cmd.c_str(), "r");
    if (!fp) return std::nullopt;
    std::string out;
    char buf[512];
    while (fgets(buf, sizeof(buf), fp)) out += buf;
    int rc = pclose(fp);
    if (rc != 0) return std::nullopt;
    while (!out.empty() && (out.back() == '\n' || out.back() == '\r')) out.pop_back();
    if (out.empty()) return std::nullopt;
    return out;
}

std::string shell_quote(const std::string& s) {
    std::string q = "'";
    for (char c : s) {
        if (c == '\'') q += "'\\''";
        else q += c;
    }
    q += "'";
    return q;
}
}  // namespace

std::optional<std::string> open_file_dialog(const std::string& title,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern) {
#ifdef __APPLE__
    std::string cmd = "osascript -e 'POSIX path of (choose file with prompt " + shell_quote(title) + ")' 2>/dev/null";
    (void)filter_name; (void)filter_pattern;
    return run_pipe_cmd(cmd);
#else
    std::string cmd = "zenity --file-selection --title=" + shell_quote(title) +
                      " --file-filter=" + shell_quote(filter_name + " | " + filter_pattern) +
                      " 2>/dev/null";
    return run_pipe_cmd(cmd);
#endif
}

std::optional<std::string> save_file_dialog(const std::string& title,
                                            const std::string& default_name,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern) {
#ifdef __APPLE__
    std::string cmd = "osascript -e 'POSIX path of (choose file name with prompt " + shell_quote(title) +
                      " default name " + shell_quote(default_name) + ")' 2>/dev/null";
    (void)filter_name; (void)filter_pattern;
    return run_pipe_cmd(cmd);
#else
    std::string cmd = "zenity --file-selection --save --confirm-overwrite --title=" + shell_quote(title) +
                      " --filename=" + shell_quote(default_name) +
                      " --file-filter=" + shell_quote(filter_name + " | " + filter_pattern) +
                      " 2>/dev/null";
    return run_pipe_cmd(cmd);
#endif
}

std::optional<std::string> select_folder_dialog(const std::string& title) {
#ifdef __APPLE__
    std::string cmd = "osascript -e 'POSIX path of (choose folder with prompt " + shell_quote(title) + ")' 2>/dev/null";
    return run_pipe_cmd(cmd);
#else
    std::string cmd = "zenity --file-selection --directory --title=" + shell_quote(title) + " 2>/dev/null";
    return run_pipe_cmd(cmd);
#endif
}

std::vector<std::string> open_files_dialog(const std::string& title,
                                           const std::string& filter_name,
                                           const std::string& filter_pattern) {
#ifdef __APPLE__
    if (auto p = open_file_dialog(title, filter_name, filter_pattern)) return {*p};
    return {};
#else
    std::string cmd = "zenity --file-selection --multiple --separator='|' --title=" + shell_quote(title) +
                      " --file-filter=" + shell_quote(filter_name + " | " + filter_pattern) +
                      " 2>/dev/null";
    auto raw = run_pipe_cmd(cmd);
    if (!raw) return {};
    std::vector<std::string> out;
    size_t pos = 0;
    while (pos < raw->size()) {
        size_t bar = raw->find('|', pos);
        std::string item = (bar == std::string::npos) ? raw->substr(pos) : raw->substr(pos, bar - pos);
        if (!item.empty()) out.push_back(item);
        if (bar == std::string::npos) break;
        pos = bar + 1;
    }
    return out;
#endif
}
#endif

}  // namespace winggen
