#pragma once

#include <optional>
#include <string>
#include <vector>

namespace winggen {

// Cross-platform lightweight native OS file dialogs (Linux: zenity/kdialog, Windows: Win32)
std::optional<std::string> open_file_dialog(const std::string& title,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern);

std::vector<std::string> open_files_dialog(const std::string& title,
                                           const std::string& filter_name,
                                           const std::string& filter_pattern);

std::optional<std::string> save_file_dialog(const std::string& title,
                                            const std::string& default_name,
                                            const std::string& filter_name,
                                            const std::string& filter_pattern);

std::optional<std::string> select_folder_dialog(const std::string& title);

}  // namespace winggen
