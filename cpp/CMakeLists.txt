cmake_minimum_required(VERSION 3.20)
project(winggen_core VERSION 2.0.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(MSVC)
    add_compile_definitions(NOMINMAX _CRT_SECURE_NO_WARNINGS _USE_MATH_DEFINES)
    add_compile_options(/utf-8)
endif()

include(FetchContent)

# 1. Fetch Manifold (C++ manifold-guaranteed 3D mesh boolean engine)
set(MANIFOLD_TEST OFF CACHE BOOL "" FORCE)
set(MANIFOLD_PYBIND OFF CACHE BOOL "" FORCE)
set(MANIFOLD_JSBIND OFF CACHE BOOL "" FORCE)
set(MANIFOLD_CBIND OFF CACHE BOOL "" FORCE)
set(MANIFOLD_PAR OFF CACHE BOOL "" FORCE)
set(MANIFOLD_CROSS_SECTION OFF CACHE BOOL "" FORCE)
set(MANIFOLD_EXPORT OFF CACHE BOOL "" FORCE)
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)

FetchContent_Declare(
    manifold
    GIT_REPOSITORY https://github.com/elalish/manifold.git
    GIT_TAG v3.5.5
    GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(manifold)

# 2. Fetch Clipper2 (OS-independent integer-precision 2D polygon boolean & offset engine)
set(CLIPPER2_UTILS OFF CACHE BOOL "" FORCE)
set(CLIPPER2_EXAMPLES OFF CACHE BOOL "" FORCE)
set(CLIPPER2_TESTS OFF CACHE BOOL "" FORCE)
set(CLIPPER2_USINGZ OFF CACHE STRING "" FORCE)

FetchContent_Declare(
    clipper2
    GIT_REPOSITORY https://github.com/AngusJohnson/Clipper2.git
    GIT_TAG Clipper2_1.5.4
    GIT_SHALLOW TRUE
    SOURCE_SUBDIR CPP
)
FetchContent_MakeAvailable(clipper2)

# 3. Fetch tinygltf (header-only: provides both tiny_gltf.h and nlohmann/json.hpp)
set(TINYGLTF_HEADER_ONLY ON CACHE BOOL "" FORCE)
set(TINYGLTF_INSTALL OFF CACHE BOOL "" FORCE)
set(TINYGLTF_BUILD_LOADER_EXAMPLE OFF CACHE BOOL "" FORCE)
FetchContent_Declare(
    tinygltf
    GIT_REPOSITORY https://github.com/syoyo/tinygltf.git
    GIT_TAG v2.9.5
    GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(tinygltf)

add_library(winggen_core SHARED
    src/mesh_boolean.cpp
    src/poly2d.cpp
    src/rasterizer3d.cpp
    src/geom2d.cpp
    src/materials.cpp
    src/stroke_font.cpp
    src/project.cpp
    src/param_store.cpp
    src/rib_engine.cpp
    src/jig_engine.cpp
    src/cam_engine.cpp
    src/gcode_nester.cpp
    src/foam_engine.cpp
    src/weight_engine.cpp
    src/full_wing_engine.cpp
    src/aero_engine.cpp
    src/fea_engine.cpp
    src/export_dxf.cpp
    src/export_3d.cpp
    src/pipe_cutline.cpp
)

target_compile_definitions(winggen_core PRIVATE WG_BUILDING_DLL)
target_include_directories(winggen_core
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    PRIVATE
        ${tinygltf_SOURCE_DIR}
)
target_link_libraries(winggen_core PRIVATE manifold Clipper2)

# Output shared library directly to cpp/build/lib/ for easy discovery by core/cpp_bridge.py
set_target_properties(winggen_core PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib"
    ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib"
    WINDOWS_EXPORT_ALL_SYMBOLS ON
)

if(MSVC)
    target_compile_options(winggen_core PRIVATE /O2 /W3)
else()
    target_compile_options(winggen_core PRIVATE -O3 -Wall -Wextra)
endif()

# Portable RPATH for Linux ($ORIGIN) and macOS (@executable_path/@loader_path + .app Frameworks)
# Note: CMake RPATH lists MUST be semicolon-separated (not colon-separated!).
if(APPLE)
    set(WG_PORTABLE_RPATH "@executable_path/../Frameworks;@loader_path/../Frameworks;@loader_path/../lib;@loader_path/lib;${CMAKE_BINARY_DIR}/lib")
else()
    set(WG_PORTABLE_RPATH "\$ORIGIN/../lib;\$ORIGIN/lib;${CMAKE_BINARY_DIR}/lib")
endif()

# C++ standalone unit tests
foreach(test_name test_boolean test_poly2d test_rib_engine test_export test_param_store test_cam_foam test_gcode_nester test_weight_fullwing test_aero_fea test_pipe_cutline)
    add_executable(${test_name} tests/${test_name}.cpp)
    target_link_libraries(${test_name} PRIVATE winggen_core)
    set_target_properties(${test_name} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
        BUILD_RPATH "${WG_PORTABLE_RPATH}"
    )
endforeach()

# ================================================================
# Phase 3B: Native C++20 OpenGL 3.3 GPU 3D Viewer (winggen_viewer)
# ================================================================
option(WINGGEN_BUILD_VIEWER "Build native OpenGL 3.3 GPU 3D viewer" ON)
if(WINGGEN_BUILD_VIEWER)
    find_package(OpenGL REQUIRED)

    set(GLFW_BUILD_DOCS OFF CACHE BOOL "" FORCE)
    set(GLFW_BUILD_TESTS OFF CACHE BOOL "" FORCE)
    set(GLFW_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
    set(GLFW_INSTALL OFF CACHE BOOL "" FORCE)
    set(GLFW_BUILD_WAYLAND OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(
        glfw
        GIT_REPOSITORY https://github.com/glfw/glfw.git
        GIT_TAG 3.4
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(glfw)

    set(WG_WIN_ICON_RC "")
    if(WIN32)
        set(WG_WIN_ICON_RC app/resources/winggen_icon.rc)
    endif()

    add_executable(winggen_viewer
        viewer/main.cpp
        ${WG_WIN_ICON_RC}
    )
    target_include_directories(winggen_viewer PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${tinygltf_SOURCE_DIR}
    )
    target_link_libraries(winggen_viewer PRIVATE
        glfw
        OpenGL::GL
    )
    set_target_properties(winggen_viewer PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
        BUILD_RPATH "${WG_PORTABLE_RPATH}"
    )
    if(MSVC)
        target_compile_options(winggen_viewer PRIVATE /O2 /W3)
    else()
        target_compile_options(winggen_viewer PRIVATE -O3 -Wall -Wextra -Wno-unused-parameter)
    endif()

    # ================================================================
    # Phase 4c: Standalone C++20 Dear ImGui + ImPlot CAD App (winggen_app)
    # ================================================================
    FetchContent_Declare(
        imgui
        GIT_REPOSITORY https://github.com/ocornut/imgui.git
        GIT_TAG v1.91.8
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(imgui)

    FetchContent_Declare(
        implot
        GIT_REPOSITORY https://github.com/epezent/implot.git
        GIT_TAG v0.16
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(implot)

    find_package(Freetype QUIET)

    set(IMGUI_GL_SOURCES
        ${imgui_SOURCE_DIR}/imgui.cpp
        ${imgui_SOURCE_DIR}/imgui_draw.cpp
        ${imgui_SOURCE_DIR}/imgui_tables.cpp
        ${imgui_SOURCE_DIR}/imgui_widgets.cpp
        ${imgui_SOURCE_DIR}/backends/imgui_impl_glfw.cpp
        ${imgui_SOURCE_DIR}/backends/imgui_impl_opengl3.cpp
        ${implot_SOURCE_DIR}/implot.cpp
        ${implot_SOURCE_DIR}/implot_items.cpp
    )
    if(Freetype_FOUND)
        list(APPEND IMGUI_GL_SOURCES ${imgui_SOURCE_DIR}/misc/freetype/imgui_freetype.cpp)
    endif()

    add_library(imgui_gl STATIC ${IMGUI_GL_SOURCES})
    target_include_directories(imgui_gl PUBLIC
        ${imgui_SOURCE_DIR}
        ${imgui_SOURCE_DIR}/backends
        ${implot_SOURCE_DIR}
    )
    target_link_libraries(imgui_gl PUBLIC glfw OpenGL::GL)
    if(Freetype_FOUND)
        target_compile_definitions(imgui_gl PUBLIC IMGUI_ENABLE_FREETYPE)
        target_link_libraries(imgui_gl PUBLIC Freetype::Freetype)
        message(STATUS "WingGenerator UI: FreeType font hinting ENABLED")
    endif()
    if(NOT MSVC)
        target_compile_options(imgui_gl PRIVATE -O3)
    endif()

    add_executable(winggen_app
        app/main.cpp
        app/ui_theme.cpp
        app/gl_viewport3d.cpp
        app/file_dialog.cpp
        app/batch_ui.cpp
        app/full_wing_ui.cpp
        app/launcher_ui.cpp
        app/foam_ui.cpp
        app/nester_ui.cpp
        ${WG_WIN_ICON_RC}
    )
    target_link_libraries(winggen_app PRIVATE
        winggen_core
        imgui_gl
    )
    if(WIN32)
        target_link_libraries(winggen_app PRIVATE comdlg32)
    endif()
    set_target_properties(winggen_app PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
        BUILD_RPATH "${WG_PORTABLE_RPATH}"
    )
    if(MSVC)
        target_compile_options(winggen_app PRIVATE /O2 /W3)
    else()
        target_compile_options(winggen_app PRIVATE -O3 -Wall -Wextra -Wno-unused-parameter)
    endif()
endif()
