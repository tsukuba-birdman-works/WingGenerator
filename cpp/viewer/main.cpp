// WingGenerator Native C++20 OpenGL 3.3 GPU 3D Viewer
// Supports .wgscene (fast native binary from Python) and .glb / .gltf (via tinygltf).
// Controls match RibCAD3DWidget:
//   Left-drag: Orbit | Middle/Right-drag: Pan | Wheel / +/-: Zoom
//   1: Iso | 2: Top | 3: Front | 4: Side | R: Fit | W: Wireframe | S: Skins | C: Style | B: BG

#ifdef _WIN32
  #ifndef NOMINMAX
    #define NOMINMAX
  #endif
  #ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
  #endif
  #include <windows.h>
  #include <GL/gl.h>
#elif defined(__APPLE__)
  #define GL_SILENCE_DEPRECATION
  #include <OpenGL/gl3.h>
#else
  #include <GL/gl.h>
  #include <GL/glext.h>
#endif

#define GLFW_INCLUDE_NONE
#include <GLFW/glfw3.h>

#define TINYGLTF_IMPLEMENTATION
#define TINYGLTF_NO_STB_IMAGE
#define TINYGLTF_NO_STB_IMAGE_WRITE
#define TINYGLTF_NO_EXTERNAL_IMAGE
#include <tiny_gltf.h>

#include "../app/app_icon.h"
#include <algorithm>
#include <array>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;

// ================================================================
// Minimal OpenGL 3.3 Core Function Loader (via glfwGetProcAddress)
// ================================================================
#ifndef GL_ARRAY_BUFFER
  #define GL_ARRAY_BUFFER 0x8892
  #define GL_ELEMENT_ARRAY_BUFFER 0x8893
  #define GL_STATIC_DRAW 0x88E4
  #define GL_FRAGMENT_SHADER 0x8B30
  #define GL_VERTEX_SHADER 0x8B31
  #define GL_COMPILE_STATUS 0x8B81
  #define GL_LINK_STATUS 0x8B82
  #define GL_INFO_LOG_LENGTH 0x8B84
  #define GL_MULTISAMPLE 0x809D
#endif

using PFN_glGenVertexArrays = void(APIENTRY*)(GLsizei, GLuint*);
using PFN_glDeleteVertexArrays = void(APIENTRY*)(GLsizei, const GLuint*);
using PFN_glBindVertexArray = void(APIENTRY*)(GLuint);
using PFN_glGenBuffers = void(APIENTRY*)(GLsizei, GLuint*);
using PFN_glDeleteBuffers = void(APIENTRY*)(GLsizei, const GLuint*);
using PFN_glBindBuffer = void(APIENTRY*)(GLenum, GLuint);
using PFN_glBufferData = void(APIENTRY*)(GLenum, ptrdiff_t, const void*, GLenum);
using PFN_glEnableVertexAttribArray = void(APIENTRY*)(GLuint);
using PFN_glVertexAttribPointer = void(APIENTRY*)(GLuint, GLint, GLenum, GLboolean, GLsizei, const void*);
using PFN_glCreateShader = GLuint(APIENTRY*)(GLenum);
using PFN_glShaderSource = void(APIENTRY*)(GLuint, GLsizei, const char* const*, const GLint*);
using PFN_glCompileShader = void(APIENTRY*)(GLuint);
using PFN_glGetShaderiv = void(APIENTRY*)(GLuint, GLenum, GLint*);
using PFN_glGetShaderInfoLog = void(APIENTRY*)(GLuint, GLsizei, GLsizei*, char*);
using PFN_glDeleteShader = void(APIENTRY*)(GLuint);
using PFN_glCreateProgram = GLuint(APIENTRY*)();
using PFN_glAttachShader = void(APIENTRY*)(GLuint, GLuint);
using PFN_glLinkProgram = void(APIENTRY*)(GLuint);
using PFN_glGetProgramiv = void(APIENTRY*)(GLuint, GLenum, GLint*);
using PFN_glGetProgramInfoLog = void(APIENTRY*)(GLuint, GLsizei, GLsizei*, char*);
using PFN_glUseProgram = void(APIENTRY*)(GLuint);
using PFN_glDeleteProgram = void(APIENTRY*)(GLuint);
using PFN_glGetUniformLocation = GLint(APIENTRY*)(GLuint, const char*);
using PFN_glUniformMatrix4fv = void(APIENTRY*)(GLint, GLsizei, GLboolean, const GLfloat*);
using PFN_glUniform3f = void(APIENTRY*)(GLint, GLfloat, GLfloat, GLfloat);
using PFN_glUniform4f = void(APIENTRY*)(GLint, GLfloat, GLfloat, GLfloat, GLfloat);
using PFN_glUniform1f = void(APIENTRY*)(GLint, GLfloat);

struct GLFuncs {
    PFN_glGenVertexArrays GenVertexArrays = nullptr;
    PFN_glDeleteVertexArrays DeleteVertexArrays = nullptr;
    PFN_glBindVertexArray BindVertexArray = nullptr;
    PFN_glGenBuffers GenBuffers = nullptr;
    PFN_glDeleteBuffers DeleteBuffers = nullptr;
    PFN_glBindBuffer BindBuffer = nullptr;
    PFN_glBufferData BufferData = nullptr;
    PFN_glEnableVertexAttribArray EnableVertexAttribArray = nullptr;
    PFN_glVertexAttribPointer VertexAttribPointer = nullptr;
    PFN_glCreateShader CreateShader = nullptr;
    PFN_glShaderSource ShaderSource = nullptr;
    PFN_glCompileShader CompileShader = nullptr;
    PFN_glGetShaderiv GetShaderiv = nullptr;
    PFN_glGetShaderInfoLog GetShaderInfoLog = nullptr;
    PFN_glDeleteShader DeleteShader = nullptr;
    PFN_glCreateProgram CreateProgram = nullptr;
    PFN_glAttachShader AttachShader = nullptr;
    PFN_glLinkProgram LinkProgram = nullptr;
    PFN_glGetProgramiv GetProgramiv = nullptr;
    PFN_glGetProgramInfoLog GetProgramInfoLog = nullptr;
    PFN_glUseProgram UseProgram = nullptr;
    PFN_glDeleteProgram DeleteProgram = nullptr;
    PFN_glGetUniformLocation GetUniformLocation = nullptr;
    PFN_glUniformMatrix4fv UniformMatrix4fv = nullptr;
    PFN_glUniform3f Uniform3f = nullptr;
    PFN_glUniform4f Uniform4f = nullptr;
    PFN_glUniform1f Uniform1f = nullptr;

    bool load() {
        auto get = [](const char* name) { return glfwGetProcAddress(name); };
        GenVertexArrays = reinterpret_cast<PFN_glGenVertexArrays>(get("glGenVertexArrays"));
        DeleteVertexArrays = reinterpret_cast<PFN_glDeleteVertexArrays>(get("glDeleteVertexArrays"));
        BindVertexArray = reinterpret_cast<PFN_glBindVertexArray>(get("glBindVertexArray"));
        GenBuffers = reinterpret_cast<PFN_glGenBuffers>(get("glGenBuffers"));
        DeleteBuffers = reinterpret_cast<PFN_glDeleteBuffers>(get("glDeleteBuffers"));
        BindBuffer = reinterpret_cast<PFN_glBindBuffer>(get("glBindBuffer"));
        BufferData = reinterpret_cast<PFN_glBufferData>(get("glBufferData"));
        EnableVertexAttribArray = reinterpret_cast<PFN_glEnableVertexAttribArray>(get("glEnableVertexAttribArray"));
        VertexAttribPointer = reinterpret_cast<PFN_glVertexAttribPointer>(get("glVertexAttribPointer"));
        CreateShader = reinterpret_cast<PFN_glCreateShader>(get("glCreateShader"));
        ShaderSource = reinterpret_cast<PFN_glShaderSource>(get("glShaderSource"));
        CompileShader = reinterpret_cast<PFN_glCompileShader>(get("glCompileShader"));
        GetShaderiv = reinterpret_cast<PFN_glGetShaderiv>(get("glGetShaderiv"));
        GetShaderInfoLog = reinterpret_cast<PFN_glGetShaderInfoLog>(get("glGetShaderInfoLog"));
        DeleteShader = reinterpret_cast<PFN_glDeleteShader>(get("glDeleteShader"));
        CreateProgram = reinterpret_cast<PFN_glCreateProgram>(get("glCreateProgram"));
        AttachShader = reinterpret_cast<PFN_glAttachShader>(get("glAttachShader"));
        LinkProgram = reinterpret_cast<PFN_glLinkProgram>(get("glLinkProgram"));
        GetProgramiv = reinterpret_cast<PFN_glGetProgramiv>(get("glGetProgramiv"));
        GetProgramInfoLog = reinterpret_cast<PFN_glGetProgramInfoLog>(get("glGetProgramInfoLog"));
        UseProgram = reinterpret_cast<PFN_glUseProgram>(get("glUseProgram"));
        DeleteProgram = reinterpret_cast<PFN_glDeleteProgram>(get("glDeleteProgram"));
        GetUniformLocation = reinterpret_cast<PFN_glGetUniformLocation>(get("glGetUniformLocation"));
        UniformMatrix4fv = reinterpret_cast<PFN_glUniformMatrix4fv>(get("glUniformMatrix4fv"));
        Uniform3f = reinterpret_cast<PFN_glUniform3f>(get("glUniform3f"));
        Uniform4f = reinterpret_cast<PFN_glUniform4f>(get("glUniform4f"));
        Uniform1f = reinterpret_cast<PFN_glUniform1f>(get("glUniform1f"));
        return GenVertexArrays && GenBuffers && CreateShader && CreateProgram && UniformMatrix4fv;
    }
};

GLFuncs G;

// ================================================================
// Minimal 3D Math (Vec3 / Mat4 column-major)
// ================================================================
struct Vec3 {
    float x = 0.0f, y = 0.0f, z = 0.0f;
    Vec3 operator+(const Vec3& o) const { return {x + o.x, y + o.y, z + o.z}; }
    Vec3 operator-(const Vec3& o) const { return {x - o.x, y - o.y, z - o.z}; }
    Vec3 operator*(float s) const { return {x * s, y * s, z * s}; }
};

inline float dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline Vec3 cross(Vec3 a, Vec3 b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float length(Vec3 a) { return std::sqrt(dot(a, a)); }
inline Vec3 normalize(Vec3 a) {
    float l = length(a);
    return (l > 1e-12f) ? (a * (1.0f / l)) : Vec3{0, 0, 1};
}

struct Mat4 {
    float m[16] = {0};  // column-major
    static Mat4 identity() {
        Mat4 r;
        r.m[0] = r.m[5] = r.m[10] = r.m[15] = 1.0f;
        return r;
    }
    static Mat4 mul(const Mat4& a, const Mat4& b) {
        Mat4 r;
        for (int col = 0; col < 4; ++col) {
            for (int row = 0; row < 4; ++row) {
                float s = 0.0f;
                for (int k = 0; k < 4; ++k) s += a.m[k * 4 + row] * b.m[col * 4 + k];
                r.m[col * 4 + row] = s;
            }
        }
        return r;
    }
    static Mat4 perspective(float fovy_rad, float aspect, float znear, float zfar) {
        Mat4 r;
        float f = 1.0f / std::tan(fovy_rad * 0.5f);
        r.m[0] = f / std::max(aspect, 1e-4f);
        r.m[5] = f;
        r.m[10] = (zfar + znear) / (znear - zfar);
        r.m[11] = -1.0f;
        r.m[14] = (2.0f * zfar * znear) / (znear - zfar);
        return r;
    }
    static Mat4 look_at(Vec3 eye, Vec3 center, Vec3 up) {
        Vec3 f = normalize(center - eye);
        Vec3 s = normalize(cross(f, up));
        Vec3 u = cross(s, f);
        Mat4 r = identity();
        r.m[0] = s.x;  r.m[4] = s.y;  r.m[8]  = s.z;  r.m[12] = -dot(s, eye);
        r.m[1] = u.x;  r.m[5] = u.y;  r.m[9]  = u.z;  r.m[13] = -dot(u, eye);
        r.m[2] = -f.x; r.m[6] = -f.y; r.m[10] = -f.z; r.m[14] = dot(f, eye);
        return r;
    }
};

// ================================================================
// Scene Part & GPU Upload
// ================================================================
struct VertexPN {
    float px, py, pz;
    float nx, ny, nz;
};

struct MeshPart {
    std::string name;
    bool is_skin = false;
    float col_real[4] = {0.75f, 0.78f, 0.82f, 1.0f};
    float col_cat[4] = {0.22f, 0.74f, 0.97f, 1.0f};
    float col_gray[4] = {0.73f, 0.75f, 0.78f, 1.0f};
    std::vector<VertexPN> verts;
    std::vector<uint32_t> indices;

    GLuint vao = 0;
    GLuint vbo = 0;
    GLuint ebo = 0;
    uint32_t num_indices = 0;
};

std::string to_lower(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

void classify_part_colors(MeshPart& part) {
    std::string ln = to_lower(part.name);
    bool is_te = (ln.find("te_skin") != std::string::npos) ||
                 (ln.find("te_part") != std::string::npos) ||
                 (ln.rfind("te", 0) == 0 && ln.find("cap") == std::string::npos && ln.find("balsa") == std::string::npos);
    bool is_actual_skin = (ln.find("skin") != std::string::npos ||
                           ln.find("plank") != std::string::npos ||
                           ln.find("film") != std::string::npos) && !is_te;
    part.is_skin = is_actual_skin;

    auto set4 = [](float dst[4], float r, float g, float b, float a) {
        dst[0] = r / 255.0f; dst[1] = g / 255.0f; dst[2] = b / 255.0f; dst[3] = a / 255.0f;
    };

    if (is_te) set4(part.col_cat, 14, 165, 233, 255);
    else if (ln.find("balsa") != std::string::npos) set4(part.col_cat, 217, 119, 6, 255);
    else if (ln.find("cap") != std::string::npos) set4(part.col_cat, 35, 38, 45, 255);
    else if (ln.find("carbon") != std::string::npos) set4(part.col_cat, 34, 197, 94, 255);
    else if (ln.find("rib") != std::string::npos) set4(part.col_cat, 56, 189, 248, 255);
    else if (ln.find("stringer") != std::string::npos) set4(part.col_cat, 217, 119, 6, 255);
    else if (ln.find("wire") != std::string::npos || ln.find("xbrace") != std::string::npos) set4(part.col_cat, 239, 68, 68, 255);
    else if (ln.find("springwasher") != std::string::npos) set4(part.col_cat, 234, 179, 8, 255);
    else if (ln.find("flatwasher") != std::string::npos) set4(part.col_cat, 226, 232, 240, 255);
    else if (ln.find("locknut") != std::string::npos) set4(part.col_cat, 96, 165, 250, 255);
    else if (ln.find("jointbolt") != std::string::npos) set4(part.col_cat, 203, 213, 225, 255);
    else if (ln.find("main") != std::string::npos) set4(part.col_cat, 100, 116, 139, 255);
    else if (ln.find("front") != std::string::npos) set4(part.col_cat, 245, 158, 11, 255);
    else if (ln.find("rear") != std::string::npos) set4(part.col_cat, 59, 130, 246, 255);
    else if (is_actual_skin) set4(part.col_cat, 241, 245, 249, 110);
    else set4(part.col_cat, 148, 163, 184, 255);

    if (is_actual_skin) {
        if (part.col_real[3] > 0.55f) part.col_real[3] = 0.45f;
        set4(part.col_gray, 220, 225, 235, 105);
    } else {
        set4(part.col_gray, 185, 190, 200, 255);
    }
}

void compute_flat_normals(MeshPart& part) {
    // Expand vertices if normals are missing so crisp CAD face shading is guaranteed
    std::vector<VertexPN> out_v;
    std::vector<uint32_t> out_i;
    out_v.reserve(part.indices.size());
    out_i.reserve(part.indices.size());
    for (size_t k = 0; k + 2 < part.indices.size(); k += 3) {
        const auto& a = part.verts[part.indices[k + 0]];
        const auto& b = part.verts[part.indices[k + 1]];
        const auto& c = part.verts[part.indices[k + 2]];
        Vec3 ab{b.px - a.px, b.py - a.py, b.pz - a.pz};
        Vec3 ac{c.px - a.px, c.py - a.py, c.pz - a.pz};
        Vec3 n = normalize(cross(ab, ac));
        uint32_t base = static_cast<uint32_t>(out_v.size());
        out_v.push_back({a.px, a.py, a.pz, n.x, n.y, n.z});
        out_v.push_back({b.px, b.py, b.pz, n.x, n.y, n.z});
        out_v.push_back({c.px, c.py, c.pz, n.x, n.y, n.z});
        out_i.push_back(base + 0);
        out_i.push_back(base + 1);
        out_i.push_back(base + 2);
    }
    part.verts.swap(out_v);
    part.indices.swap(out_i);
}

// ================================================================
// Loaders: .wgscene (fast binary) and .glb / .gltf (tinygltf)
// ================================================================
bool load_wgscene(const std::string& path, std::vector<MeshPart>& parts) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) return false;
    char magic[4] = {};
    ifs.read(magic, 4);
    if (std::memcmp(magic, "WG3D", 4) != 0) return false;
    uint32_t num_parts = 0;
    ifs.read(reinterpret_cast<char*>(&num_parts), sizeof(uint32_t));
    parts.reserve(num_parts);

    for (uint32_t p = 0; p < num_parts; ++p) {
        uint32_t name_len = 0;
        ifs.read(reinterpret_cast<char*>(&name_len), sizeof(uint32_t));
        std::string name(name_len, '\0');
        if (name_len > 0) ifs.read(name.data(), name_len);

        uint8_t rgba[4] = {180, 185, 195, 255};
        ifs.read(reinterpret_cast<char*>(rgba), 4);

        uint32_t nv = 0, nf = 0;
        ifs.read(reinterpret_cast<char*>(&nv), sizeof(uint32_t));
        ifs.read(reinterpret_cast<char*>(&nf), sizeof(uint32_t));
        if (nv == 0 || nf == 0) continue;

        std::vector<float> pos(static_cast<size_t>(nv) * 3);
        std::vector<uint32_t> idx(static_cast<size_t>(nf) * 3);
        ifs.read(reinterpret_cast<char*>(pos.data()), pos.size() * sizeof(float));
        ifs.read(reinterpret_cast<char*>(idx.data()), idx.size() * sizeof(uint32_t));

        MeshPart mp;
        mp.name = std::move(name);
        for (int c = 0; c < 4; ++c) mp.col_real[c] = rgba[c] / 255.0f;
        mp.verts.resize(nv);
        for (uint32_t i = 0; i < nv; ++i) {
            mp.verts[i] = {pos[i * 3 + 0], pos[i * 3 + 1], pos[i * 3 + 2], 0, 0, 1};
        }
        mp.indices = std::move(idx);
        compute_flat_normals(mp);
        classify_part_colors(mp);
        parts.push_back(std::move(mp));
    }
    return !parts.empty();
}

Mat4 gltf_node_local_mat(const tinygltf::Node& node) {
    Mat4 r = Mat4::identity();
    if (node.matrix.size() == 16) {
        for (int i = 0; i < 16; ++i) r.m[i] = static_cast<float>(node.matrix[i]);
        return r;
    }
    Mat4 T = Mat4::identity();
    if (node.translation.size() == 3) {
        T.m[12] = static_cast<float>(node.translation[0]);
        T.m[13] = static_cast<float>(node.translation[1]);
        T.m[14] = static_cast<float>(node.translation[2]);
    }
    Mat4 R = Mat4::identity();
    if (node.rotation.size() == 4) {
        float x = static_cast<float>(node.rotation[0]);
        float y = static_cast<float>(node.rotation[1]);
        float z = static_cast<float>(node.rotation[2]);
        float w = static_cast<float>(node.rotation[3]);
        R.m[0] = 1 - 2 * (y * y + z * z); R.m[4] = 2 * (x * y - z * w);     R.m[8]  = 2 * (x * z + y * w);
        R.m[1] = 2 * (x * y + z * w);     R.m[5] = 1 - 2 * (x * x + z * z); R.m[9]  = 2 * (y * z - x * w);
        R.m[2] = 2 * (x * z - y * w);     R.m[6] = 2 * (y * z + x * w);     R.m[10] = 1 - 2 * (x * x + y * y);
    }
    Mat4 S = Mat4::identity();
    if (node.scale.size() == 3) {
        S.m[0] = static_cast<float>(node.scale[0]);
        S.m[5] = static_cast<float>(node.scale[1]);
        S.m[10] = static_cast<float>(node.scale[2]);
    }
    return Mat4::mul(Mat4::mul(T, R), S);
}

void traverse_gltf_node(
    const tinygltf::Model& model,
    int node_idx,
    const Mat4& parent_world,
    std::vector<MeshPart>& parts
) {
    if (node_idx < 0 || node_idx >= static_cast<int>(model.nodes.size())) return;
    const auto& node = model.nodes[node_idx];
    Mat4 world = Mat4::mul(parent_world, gltf_node_local_mat(node));

    if (node.mesh >= 0 && node.mesh < static_cast<int>(model.meshes.size())) {
        const auto& mesh = model.meshes[node.mesh];
        for (const auto& prim : mesh.primitives) {
            if (prim.mode != TINYGLTF_MODE_TRIANGLES && prim.mode != -1) continue;
            auto it_pos = prim.attributes.find("POSITION");
            if (it_pos == prim.attributes.end()) continue;

            const auto& acc_pos = model.accessors[it_pos->second];
            const auto& bv_pos = model.bufferViews[acc_pos.bufferView];
            const auto& buf_pos = model.buffers[bv_pos.buffer];
            const size_t stride_pos = bv_pos.byteStride ? bv_pos.byteStride : sizeof(float) * 3;
            const uint8_t* ptr_pos = buf_pos.data.data() + bv_pos.byteOffset + acc_pos.byteOffset;

            MeshPart mp;
            mp.name = !mesh.name.empty() ? mesh.name : (!node.name.empty() ? node.name : "Part");
            if (prim.material >= 0 && prim.material < static_cast<int>(model.materials.size())) {
                const auto& bcf = model.materials[prim.material].pbrMetallicRoughness.baseColorFactor;
                if (bcf.size() == 4) {
                    for (int c = 0; c < 4; ++c) mp.col_real[c] = static_cast<float>(bcf[c]);
                }
            }

            mp.verts.resize(acc_pos.count);
            for (size_t i = 0; i < acc_pos.count; ++i) {
                const float* p = reinterpret_cast<const float*>(ptr_pos + i * stride_pos);
                float wx = world.m[0] * p[0] + world.m[4] * p[1] + world.m[8]  * p[2] + world.m[12];
                float wy = world.m[1] * p[0] + world.m[5] * p[1] + world.m[9]  * p[2] + world.m[13];
                float wz = world.m[2] * p[0] + world.m[6] * p[1] + world.m[10] * p[2] + world.m[14];
                // Convert meters -> mm if model looks like meters (e.g., WingGenerator GLB scale 0.001)
                mp.verts[i] = {wx * 1000.0f, wy * 1000.0f, wz * 1000.0f, 0, 0, 1};
            }

            if (prim.indices >= 0) {
                const auto& acc_i = model.accessors[prim.indices];
                const auto& bv_i = model.bufferViews[acc_i.bufferView];
                const auto& buf_i = model.buffers[bv_i.buffer];
                const uint8_t* ptr_i = buf_i.data.data() + bv_i.byteOffset + acc_i.byteOffset;
                mp.indices.resize(acc_i.count);
                if (acc_i.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_INT) {
                    const uint32_t* s = reinterpret_cast<const uint32_t*>(ptr_i);
                    std::copy(s, s + acc_i.count, mp.indices.begin());
                } else if (acc_i.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_SHORT) {
                    const uint16_t* s = reinterpret_cast<const uint16_t*>(ptr_i);
                    for (size_t i = 0; i < acc_i.count; ++i) mp.indices[i] = s[i];
                } else if (acc_i.componentType == TINYGLTF_COMPONENT_TYPE_UNSIGNED_BYTE) {
                    for (size_t i = 0; i < acc_i.count; ++i) mp.indices[i] = ptr_i[i];
                }
            } else {
                mp.indices.resize(acc_pos.count);
                for (size_t i = 0; i < acc_pos.count; ++i) mp.indices[i] = static_cast<uint32_t>(i);
            }

            if (mp.indices.size() >= 3) {
                compute_flat_normals(mp);
                classify_part_colors(mp);
                parts.push_back(std::move(mp));
            }
        }
    }

    for (int child : node.children) {
        traverse_gltf_node(model, child, world, parts);
    }
}

bool load_glb(const std::string& path, std::vector<MeshPart>& parts) {
    tinygltf::Model model;
    tinygltf::TinyGLTF loader;
    std::string err, warn;
    std::string ext = to_lower(path.size() >= 4 ? path.substr(path.size() - 4) : "");
    bool ok = (ext == ".glb")
        ? loader.LoadBinaryFromFile(&model, &err, &warn, path)
        : loader.LoadASCIIFromFile(&model, &err, &warn, path);
    if (!ok) {
        std::cerr << "GLB load error: " << err << "\n";
        return false;
    }
    int scene_idx = model.defaultScene >= 0 ? model.defaultScene : 0;
    if (scene_idx < static_cast<int>(model.scenes.size())) {
        for (int root_node : model.scenes[scene_idx].nodes) {
            traverse_gltf_node(model, root_node, Mat4::identity(), parts);
        }
    }
    return !parts.empty();
}

// ================================================================
// GLSL 3.30 Core Shaders (2-Light + Rim + Blinn-Phong CAD Shader)
// ================================================================
const char* kVertShader = R"GLSL(
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNorm;

uniform mat4 uMVP;
out vec3 vNormal;
out vec3 vWorldPos;

void main() {
    gl_Position = uMVP * vec4(aPos, 1.0);
    vNormal = aNorm;
    vWorldPos = aPos;
}
)GLSL";

const char* kFragShader = R"GLSL(
#version 330 core
in vec3 vNormal;
in vec3 vWorldPos;

uniform vec4 uColor;
uniform vec3 uCamPos;
uniform vec3 uLightKey;
uniform vec3 uLightFill;
uniform float uWireMode;

out vec4 FragColor;

void main() {
    if (uWireMode > 0.5) {
        FragColor = vec4(uColor.rgb * 0.35, 1.0);
        return;
    }
    vec3 n = normalize(vNormal);
    vec3 viewDir = normalize(uCamPos - vWorldPos);
    if (dot(n, viewDir) < 0.0) n = -n;

    float ndKey  = max(dot(n, normalize(uLightKey)), 0.0);
    float ndFill = max(dot(n, normalize(uLightFill)), 0.0);
    vec3 halfVec = normalize(normalize(uLightKey) + viewDir);
    float spec = pow(max(dot(n, halfVec), 0.0), 28.0) * 0.22;
    float rim  = pow(1.0 - max(dot(n, viewDir), 0.0), 3.0) * 0.10;

    float shade = clamp(0.24 + 0.62 * ndKey + 0.20 * ndFill, 0.20, 1.05);
    vec3 col = clamp(uColor.rgb * shade + vec3(spec + rim), 0.0, 1.0);
    FragColor = vec4(col, uColor.a);
}
)GLSL";

GLuint compile_shader(GLenum type, const char* src) {
    GLuint s = G.CreateShader(type);
    G.ShaderSource(s, 1, &src, nullptr);
    G.CompileShader(s);
    GLint ok = 0;
    G.GetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[512];
        G.GetShaderInfoLog(s, sizeof(log), nullptr, log);
        std::cerr << "Shader compile error: " << log << "\n";
    }
    return s;
}

// ================================================================
// Interactive Camera & Viewer State
// ================================================================
struct ViewerState {
    Vec3 center{0, 0, 0};
    float azim_deg = -35.0f;
    float elev_deg = 24.0f;
    float dist = 3000.0f;
    float fit_dist = 3000.0f;
    Vec3 fit_center{0, 0, 0};

    bool show_skins = true;
    bool show_wireframe = false;
    int render_style = 0;  // 0=Category, 1=Realistic, 2=Clay Gray
    int bg_theme = 1;      // 0=Dark, 1=CAD Gray, 2=Studio Light, 3=Navy

    bool orbit_down = false;
    bool pan_down = false;
    double last_x = 0.0, last_y = 0.0;
    int win_w = 1280, win_h = 720;

    void fit() {
        center = fit_center;
        dist = fit_dist;
    }

    void camera_vectors(Vec3& eye, Vec3& cam_u, Vec3& cam_v, Vec3& cam_w) const {
        float th = azim_deg * kPi / 180.0f;
        float ph = elev_deg * kPi / 180.0f;
        Vec3 cam_dir{std::cos(ph) * std::sin(th), -std::cos(ph) * std::cos(th), std::sin(ph)};
        eye = center + cam_dir * dist;
        cam_w = normalize(center - eye);
        Vec3 up{0, 0, 1};
        if (std::fabs(dot(cam_w, up)) > 0.999f) up = {0, 1, 0};
        cam_u = normalize(cross(cam_w, up));
        cam_v = cross(cam_u, cam_w);
    }
};

void save_ppm(const std::string& path, int w, int h, const std::vector<uint8_t>& rgb) {
    std::ofstream ofs(path, std::ios::binary);
    ofs << "P6\n" << w << " " << h << "\n255\n";
    for (int y = h - 1; y >= 0; --y) {
        ofs.write(reinterpret_cast<const char*>(rgb.data() + static_cast<size_t>(y) * w * 3), w * 3);
    }
}

}  // namespace

int main(int argc, char** argv) {
    std::string input_path;
    std::string screenshot_path;
    int bench_frames = 0;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--screenshot" && i + 1 < argc) {
            screenshot_path = argv[++i];
        } else if (arg == "--benchmark" && i + 1 < argc) {
            bench_frames = std::atoi(argv[++i]);
        } else if (arg[0] != '-') {
            input_path = arg;
        }
    }

    if (input_path.empty()) {
        std::cerr << "Usage: winggen_viewer <model.glb|model.wgscene> [--benchmark N] [--screenshot out.ppm]\n";
        return 1;
    }

    std::vector<MeshPart> parts;
    std::string ext = to_lower(input_path.size() >= 8 ? input_path.substr(input_path.size() - 8) : "");
    bool loaded = (ext == ".wgscene") ? load_wgscene(input_path, parts) : load_glb(input_path, parts);
    if (!loaded || parts.empty()) {
        std::cerr << "Failed to load 3D model: " << input_path << "\n";
        return 2;
    }

    // Compute scene bounding box
    Vec3 bmin{1e30f, 1e30f, 1e30f}, bmax{-1e30f, -1e30f, -1e30f};
    size_t total_tris = 0;
    for (const auto& mp : parts) {
        total_tris += mp.indices.size() / 3;
        for (const auto& v : mp.verts) {
            bmin.x = std::min(bmin.x, v.px); bmin.y = std::min(bmin.y, v.py); bmin.z = std::min(bmin.z, v.pz);
            bmax.x = std::max(bmax.x, v.px); bmax.y = std::max(bmax.y, v.py); bmax.z = std::max(bmax.z, v.pz);
        }
    }

    if (!glfwInit()) {
        std::cerr << "glfwInit failed\n";
        return 3;
    }
    glfwWindowHint(GLFW_CONTEXT_VERSION_MAJOR, 3);
    glfwWindowHint(GLFW_CONTEXT_VERSION_MINOR, 3);
    glfwWindowHint(GLFW_OPENGL_PROFILE, GLFW_OPENGL_CORE_PROFILE);
#ifdef __APPLE__
    glfwWindowHint(GLFW_OPENGL_FORWARD_COMPAT, GL_TRUE);
#endif
    glfwWindowHint(GLFW_SAMPLES, 4);
    if (bench_frames > 0 && screenshot_path.empty()) {
        glfwWindowHint(GLFW_VISIBLE, GLFW_FALSE);
    }

    ViewerState st;
    st.fit_center = (bmin + bmax) * 0.5f;
    float diag = length(bmax - bmin);
    st.fit_dist = std::max(100.0f, diag * 0.95f);
    st.fit();

    GLFWwindow* win = glfwCreateWindow(st.win_w, st.win_h, "WingGenerator 2.0 — 3D Viewer", nullptr, nullptr);
    if (!win) {
        std::cerr << "glfwCreateWindow failed\n";
        glfwTerminate();
        return 4;
    }
    {
        GLFWimage icon_img;
        icon_img.width = winggen::kAppIconWidth;
        icon_img.height = winggen::kAppIconHeight;
        icon_img.pixels = const_cast<unsigned char*>(winggen::kAppIconRGBA);
        glfwSetWindowIcon(win, 1, &icon_img);
    }
    glfwMakeContextCurrent(win);
    glfwSwapInterval(bench_frames > 0 ? 0 : 1);

    if (!G.load()) {
        std::cerr << "Failed to load OpenGL 3.3 functions\n";
        glfwDestroyWindow(win);
        glfwTerminate();
        return 5;
    }

    const char* gl_renderer = reinterpret_cast<const char*>(glGetString(GL_RENDERER));
    std::printf("GPU Renderer: %s | Parts: %zu | Triangles: %zu\n",
                gl_renderer ? gl_renderer : "Unknown", parts.size(), total_tris);

    // Compile shader program
    GLuint vs = compile_shader(GL_VERTEX_SHADER, kVertShader);
    GLuint fs = compile_shader(GL_FRAGMENT_SHADER, kFragShader);
    GLuint prog = G.CreateProgram();
    G.AttachShader(prog, vs);
    G.AttachShader(prog, fs);
    G.LinkProgram(prog);
    G.DeleteShader(vs);
    G.DeleteShader(fs);

    GLint loc_mvp = G.GetUniformLocation(prog, "uMVP");
    GLint loc_col = G.GetUniformLocation(prog, "uColor");
    GLint loc_cam = G.GetUniformLocation(prog, "uCamPos");
    GLint loc_lk  = G.GetUniformLocation(prog, "uLightKey");
    GLint loc_lf  = G.GetUniformLocation(prog, "uLightFill");
    GLint loc_wm  = G.GetUniformLocation(prog, "uWireMode");

    // Upload all parts to GPU VRAM once
    for (auto& mp : parts) {
        G.GenVertexArrays(1, &mp.vao);
        G.GenBuffers(1, &mp.vbo);
        G.GenBuffers(1, &mp.ebo);
        G.BindVertexArray(mp.vao);
        G.BindBuffer(GL_ARRAY_BUFFER, mp.vbo);
        G.BufferData(GL_ARRAY_BUFFER, static_cast<ptrdiff_t>(mp.verts.size() * sizeof(VertexPN)), mp.verts.data(), GL_STATIC_DRAW);
        G.BindBuffer(GL_ELEMENT_ARRAY_BUFFER, mp.ebo);
        G.BufferData(GL_ELEMENT_ARRAY_BUFFER, static_cast<ptrdiff_t>(mp.indices.size() * sizeof(uint32_t)), mp.indices.data(), GL_STATIC_DRAW);
        G.EnableVertexAttribArray(0);
        G.VertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, sizeof(VertexPN), reinterpret_cast<void*>(0));
        G.EnableVertexAttribArray(1);
        G.VertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, sizeof(VertexPN), reinterpret_cast<void*>(sizeof(float) * 3));
        mp.num_indices = static_cast<uint32_t>(mp.indices.size());
        // Free CPU-side geometry after VRAM upload
        mp.verts.clear(); mp.verts.shrink_to_fit();
        mp.indices.clear(); mp.indices.shrink_to_fit();
    }
    G.BindVertexArray(0);

    glfwSetWindowUserPointer(win, &st);
    glfwSetMouseButtonCallback(win, [](GLFWwindow* w, int btn, int act, int) {
        auto* s = static_cast<ViewerState*>(glfwGetWindowUserPointer(w));
        glfwGetCursorPos(w, &s->last_x, &s->last_y);
        if (btn == GLFW_MOUSE_BUTTON_LEFT) s->orbit_down = (act == GLFW_PRESS);
        if (btn == GLFW_MOUSE_BUTTON_MIDDLE || btn == GLFW_MOUSE_BUTTON_RIGHT) s->pan_down = (act == GLFW_PRESS);
    });
    glfwSetCursorPosCallback(win, [](GLFWwindow* w, double x, double y) {
        auto* s = static_cast<ViewerState*>(glfwGetWindowUserPointer(w));
        double dx = x - s->last_x, dy = y - s->last_y;
        s->last_x = x; s->last_y = y;
        if (s->orbit_down) {
            s->azim_deg = std::fmod(s->azim_deg - static_cast<float>(dx) * 0.45f, 360.0f);
            s->elev_deg = std::clamp(s->elev_deg + static_cast<float>(dy) * 0.45f, -89.0f, 89.0f);
        } else if (s->pan_down) {
            Vec3 eye, cu, cv, cw;
            s->camera_vectors(eye, cu, cv, cw);
            float scale = s->dist * 0.0014f;
            s->center = s->center - cu * (static_cast<float>(dx) * scale) + cv * (static_cast<float>(dy) * scale);
        }
    });
    glfwSetScrollCallback(win, [](GLFWwindow* w, double, double yoff) {
        auto* s = static_cast<ViewerState*>(glfwGetWindowUserPointer(w));
        float factor = (yoff > 0) ? 0.86f : 1.16f;
        s->dist = std::clamp(s->dist * factor, 10.0f, 200000.0f);
    });
    glfwSetKeyCallback(win, [](GLFWwindow* w, int key, int, int act, int) {
        if (act != GLFW_PRESS) return;
        auto* s = static_cast<ViewerState*>(glfwGetWindowUserPointer(w));
        if (key == GLFW_KEY_ESCAPE) glfwSetWindowShouldClose(w, GLFW_TRUE);
        else if (key == GLFW_KEY_1) { s->azim_deg = -35.0f; s->elev_deg = 24.0f; }
        else if (key == GLFW_KEY_2) { s->azim_deg = 0.0f;   s->elev_deg = 89.0f; }
        else if (key == GLFW_KEY_3) { s->azim_deg = -90.0f; s->elev_deg = 0.0f; }
        else if (key == GLFW_KEY_4) { s->azim_deg = 0.0f;   s->elev_deg = 0.0f; }
        else if (key == GLFW_KEY_R) { s->fit(); }
        else if (key == GLFW_KEY_S) { s->show_skins = !s->show_skins; }
        else if (key == GLFW_KEY_W) { s->show_wireframe = !s->show_wireframe; }
        else if (key == GLFW_KEY_C) { s->render_style = (s->render_style + 1) % 3; }
        else if (key == GLFW_KEY_B) { s->bg_theme = (s->bg_theme + 1) % 4; }
        else if (key == GLFW_KEY_EQUAL || key == GLFW_KEY_KP_ADD) s->dist = std::max(10.0f, s->dist * 0.85f);
        else if (key == GLFW_KEY_MINUS || key == GLFW_KEY_KP_SUBTRACT) s->dist = std::min(200000.0f, s->dist * 1.18f);
    });

    glEnable(GL_DEPTH_TEST);
    glEnable(GL_MULTISAMPLE);
    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);

    auto render_frame = [&]() {
        int fbw = 1280, fbh = 720;
        glfwGetFramebufferSize(win, &fbw, &fbh);
        if (fbw <= 0 || fbh <= 0) return;
        glViewport(0, 0, fbw, fbh);

        static const float kBg[4][3] = {
            {0.06f, 0.09f, 0.16f},  // Dark
            {0.27f, 0.30f, 0.35f},  // CAD Gray
            {0.94f, 0.96f, 0.98f},  // Studio Light
            {0.09f, 0.18f, 0.30f},  // Blueprint Navy
        };
        const float* bg = kBg[st.bg_theme % 4];
        glClearColor(bg[0], bg[1], bg[2], 1.0f);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

        Vec3 eye, cu, cv, cw;
        st.camera_vectors(eye, cu, cv, cw);
        float znear = std::max(1.0f, st.dist * 0.005f);
        float zfar = std::max(50000.0f, st.dist * 10.0f);
        Mat4 proj = Mat4::perspective(45.0f * kPi / 180.0f, static_cast<float>(fbw) / static_cast<float>(fbh), znear, zfar);
        Mat4 view = Mat4::look_at(eye, st.center, cv);
        Mat4 mvp = Mat4::mul(proj, view);

        Vec3 l_key = cu * 0.45f + cv * 0.55f - cw * 0.70f;
        Vec3 l_fill = cu * -0.50f - cv * 0.25f - cw * 0.83f;

        G.UseProgram(prog);
        G.UniformMatrix4fv(loc_mvp, 1, GL_FALSE, mvp.m);
        G.Uniform3f(loc_cam, eye.x, eye.y, eye.z);
        G.Uniform3f(loc_lk, l_key.x, l_key.y, l_key.z);
        G.Uniform3f(loc_lf, l_fill.x, l_fill.y, l_fill.z);

        auto pick_col = [&](const MeshPart& mp) -> const float* {
            if (st.render_style == 1) return mp.col_real;
            if (st.render_style == 2) return mp.col_gray;
            return mp.col_cat;
        };

        // Pass 1: Opaque parts
        glDepthMask(GL_TRUE);
        glPolygonMode(GL_FRONT_AND_BACK, st.show_wireframe ? GL_LINE : GL_FILL);
        G.Uniform1f(loc_wm, 0.0f);
        for (const auto& mp : parts) {
            if (mp.is_skin) continue;
            const float* c = pick_col(mp);
            G.Uniform4f(loc_col, c[0], c[1], c[2], 1.0f);
            G.BindVertexArray(mp.vao);
            glDrawElements(GL_TRIANGLES, static_cast<GLsizei>(mp.num_indices), GL_UNSIGNED_INT, nullptr);
        }

        // Pass 2: Transparent skins
        if (st.show_skins) {
            glDepthMask(GL_FALSE);
            for (const auto& mp : parts) {
                if (!mp.is_skin) continue;
                const float* c = pick_col(mp);
                G.Uniform4f(loc_col, c[0], c[1], c[2], c[3]);
                G.BindVertexArray(mp.vao);
                glDrawElements(GL_TRIANGLES, static_cast<GLsizei>(mp.num_indices), GL_UNSIGNED_INT, nullptr);
            }
            glDepthMask(GL_TRUE);
        }
        G.BindVertexArray(0);
    };

    if (bench_frames > 0) {
        // Warmup
        render_frame();
        glFinish();
        double t0 = glfwGetTime();
        for (int i = 0; i < bench_frames; ++i) {
            st.azim_deg += 1.0f;
            render_frame();
            glFinish();
        }
        double elapsed = glfwGetTime() - t0;
        double ms = (elapsed / bench_frames) * 1000.0;
        std::printf("GPU_BENCHMARK: %d frames in %.3f s -> %.2f ms/frame (%.1f FPS)\n",
                    bench_frames, elapsed, ms, bench_frames / std::max(elapsed, 1e-6));
        if (!screenshot_path.empty()) {
            st.azim_deg = -35.0f;
            st.elev_deg = 24.0f;
            render_frame();
            glFinish();
            int fbw = 1280, fbh = 720;
            glfwGetFramebufferSize(win, &fbw, &fbh);
            std::vector<uint8_t> rgb(static_cast<size_t>(fbw) * fbh * 3);
            glPixelStorei(GL_PACK_ALIGNMENT, 1);
            glReadPixels(0, 0, fbw, fbh, GL_RGB, GL_UNSIGNED_BYTE, rgb.data());
            save_ppm(screenshot_path, fbw, fbh, rgb);
            std::printf("SCREENSHOT_SAVED: %s (%dx%d)\n", screenshot_path.c_str(), fbw, fbh);
        }
    } else {
        double fps_t0 = glfwGetTime();
        int fps_cnt = 0;
        while (!glfwWindowShouldClose(win)) {
            render_frame();
            glfwSwapBuffers(win);
            glfwPollEvents();
            ++fps_cnt;
            double now = glfwGetTime();
            if (now - fps_t0 >= 0.5) {
                double fps = fps_cnt / (now - fps_t0);
                char title[256];
                std::snprintf(title, sizeof(title),
                              "WingGenerator GPU 3D Viewer | %zu tris | %.1f FPS | [1-4:Views R:Fit S:Skins W:Wire C:Style B:BG]",
                              total_tris, fps);
                glfwSetWindowTitle(win, title);
                fps_t0 = now;
                fps_cnt = 0;
            }
        }
    }

    for (auto& mp : parts) {
        G.DeleteVertexArrays(1, &mp.vao);
        G.DeleteBuffers(1, &mp.vbo);
        G.DeleteBuffers(1, &mp.ebo);
    }
    G.DeleteProgram(prog);
    glfwDestroyWindow(win);
    glfwTerminate();
    return 0;
}
