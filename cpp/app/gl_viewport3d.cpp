#include "gl_viewport3d.h"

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
#endif

#define GLFW_INCLUDE_NONE
#include <GLFW/glfw3.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>

#ifndef APIENTRY
  #define APIENTRY
#endif

namespace winggen {

namespace {

// Minimal cross-platform OpenGL 3.3 Core loader (Windows MSVC / macOS / Linux)
#ifndef GL_ARRAY_BUFFER
  #define GL_ARRAY_BUFFER 0x8892
  #define GL_STATIC_DRAW 0x88E4
  #define GL_FRAGMENT_SHADER 0x8B30
  #define GL_VERTEX_SHADER 0x8B31
  #define GL_COMPILE_STATUS 0x8B81
  #define GL_LINK_STATUS 0x8B82
#endif
#ifndef GL_FRAMEBUFFER
  #define GL_FRAMEBUFFER 0x8D40
  #define GL_RENDERBUFFER 0x8D41
  #define GL_COLOR_ATTACHMENT0 0x8CE0
  #define GL_DEPTH_STENCIL_ATTACHMENT 0x821A
  #define GL_DEPTH24_STENCIL8 0x88F0
#endif

struct GL33Procs {
    using PFN_CreateShader = GLuint(APIENTRY*)(GLenum);
    using PFN_ShaderSource = void(APIENTRY*)(GLuint, GLsizei, const char* const*, const GLint*);
    using PFN_CompileShader = void(APIENTRY*)(GLuint);
    using PFN_GetShaderiv = void(APIENTRY*)(GLuint, GLenum, GLint*);
    using PFN_GetShaderInfoLog = void(APIENTRY*)(GLuint, GLsizei, GLsizei*, char*);
    using PFN_DeleteShader = void(APIENTRY*)(GLuint);
    using PFN_CreateProgram = GLuint(APIENTRY*)();
    using PFN_AttachShader = void(APIENTRY*)(GLuint, GLuint);
    using PFN_LinkProgram = void(APIENTRY*)(GLuint);
    using PFN_GetProgramiv = void(APIENTRY*)(GLuint, GLenum, GLint*);
    using PFN_DeleteProgram = void(APIENTRY*)(GLuint);
    using PFN_UseProgram = void(APIENTRY*)(GLuint);
    using PFN_GetUniformLocation = GLint(APIENTRY*)(GLuint, const char*);
    using PFN_UniformMatrix4fv = void(APIENTRY*)(GLint, GLsizei, GLboolean, const GLfloat*);
    using PFN_Uniform3fv = void(APIENTRY*)(GLint, GLsizei, const GLfloat*);
    using PFN_Uniform4fv = void(APIENTRY*)(GLint, GLsizei, const GLfloat*);
    using PFN_GenFramebuffers = void(APIENTRY*)(GLsizei, GLuint*);
    using PFN_DeleteFramebuffers = void(APIENTRY*)(GLsizei, const GLuint*);
    using PFN_BindFramebuffer = void(APIENTRY*)(GLenum, GLuint);
    using PFN_FramebufferTexture2D = void(APIENTRY*)(GLenum, GLenum, GLenum, GLuint, GLint);
    using PFN_FramebufferRenderbuffer = void(APIENTRY*)(GLenum, GLenum, GLenum, GLuint);
    using PFN_GenRenderbuffers = void(APIENTRY*)(GLsizei, GLuint*);
    using PFN_DeleteRenderbuffers = void(APIENTRY*)(GLsizei, const GLuint*);
    using PFN_BindRenderbuffer = void(APIENTRY*)(GLenum, GLuint);
    using PFN_RenderbufferStorage = void(APIENTRY*)(GLenum, GLenum, GLsizei, GLsizei);
    using PFN_GenVertexArrays = void(APIENTRY*)(GLsizei, GLuint*);
    using PFN_DeleteVertexArrays = void(APIENTRY*)(GLsizei, const GLuint*);
    using PFN_BindVertexArray = void(APIENTRY*)(GLuint);
    using PFN_GenBuffers = void(APIENTRY*)(GLsizei, GLuint*);
    using PFN_DeleteBuffers = void(APIENTRY*)(GLsizei, const GLuint*);
    using PFN_BindBuffer = void(APIENTRY*)(GLenum, GLuint);
    using PFN_BufferData = void(APIENTRY*)(GLenum, ptrdiff_t, const void*, GLenum);
    using PFN_EnableVertexAttribArray = void(APIENTRY*)(GLuint);
    using PFN_VertexAttribPointer = void(APIENTRY*)(GLuint, GLint, GLenum, GLboolean, GLsizei, const void*);

    PFN_CreateShader CreateShader = nullptr;
    PFN_ShaderSource ShaderSource = nullptr;
    PFN_CompileShader CompileShader = nullptr;
    PFN_GetShaderiv GetShaderiv = nullptr;
    PFN_GetShaderInfoLog GetShaderInfoLog = nullptr;
    PFN_DeleteShader DeleteShader = nullptr;
    PFN_CreateProgram CreateProgram = nullptr;
    PFN_AttachShader AttachShader = nullptr;
    PFN_LinkProgram LinkProgram = nullptr;
    PFN_GetProgramiv GetProgramiv = nullptr;
    PFN_DeleteProgram DeleteProgram = nullptr;
    PFN_UseProgram UseProgram = nullptr;
    PFN_GetUniformLocation GetUniformLocation = nullptr;
    PFN_UniformMatrix4fv UniformMatrix4fv = nullptr;
    PFN_Uniform3fv Uniform3fv = nullptr;
    PFN_Uniform4fv Uniform4fv = nullptr;
    PFN_GenFramebuffers GenFramebuffers = nullptr;
    PFN_DeleteFramebuffers DeleteFramebuffers = nullptr;
    PFN_BindFramebuffer BindFramebuffer = nullptr;
    PFN_FramebufferTexture2D FramebufferTexture2D = nullptr;
    PFN_FramebufferRenderbuffer FramebufferRenderbuffer = nullptr;
    PFN_GenRenderbuffers GenRenderbuffers = nullptr;
    PFN_DeleteRenderbuffers DeleteRenderbuffers = nullptr;
    PFN_BindRenderbuffer BindRenderbuffer = nullptr;
    PFN_RenderbufferStorage RenderbufferStorage = nullptr;
    PFN_GenVertexArrays GenVertexArrays = nullptr;
    PFN_DeleteVertexArrays DeleteVertexArrays = nullptr;
    PFN_BindVertexArray BindVertexArray = nullptr;
    PFN_GenBuffers GenBuffers = nullptr;
    PFN_DeleteBuffers DeleteBuffers = nullptr;
    PFN_BindBuffer BindBuffer = nullptr;
    PFN_BufferData BufferData = nullptr;
    PFN_EnableVertexAttribArray EnableVertexAttribArray = nullptr;
    PFN_VertexAttribPointer VertexAttribPointer = nullptr;
    bool loaded = false;

    bool load() {
        if (loaded) return true;
        auto get = [](const char* name) { return reinterpret_cast<void*>(glfwGetProcAddress(name)); };
        CreateShader = reinterpret_cast<PFN_CreateShader>(get("glCreateShader"));
        ShaderSource = reinterpret_cast<PFN_ShaderSource>(get("glShaderSource"));
        CompileShader = reinterpret_cast<PFN_CompileShader>(get("glCompileShader"));
        GetShaderiv = reinterpret_cast<PFN_GetShaderiv>(get("glGetShaderiv"));
        GetShaderInfoLog = reinterpret_cast<PFN_GetShaderInfoLog>(get("glGetShaderInfoLog"));
        DeleteShader = reinterpret_cast<PFN_DeleteShader>(get("glDeleteShader"));
        CreateProgram = reinterpret_cast<PFN_CreateProgram>(get("glCreateProgram"));
        AttachShader = reinterpret_cast<PFN_AttachShader>(get("glAttachShader"));
        LinkProgram = reinterpret_cast<PFN_LinkProgram>(get("glLinkProgram"));
        GetProgramiv = reinterpret_cast<PFN_GetProgramiv>(get("glGetProgramiv"));
        DeleteProgram = reinterpret_cast<PFN_DeleteProgram>(get("glDeleteProgram"));
        UseProgram = reinterpret_cast<PFN_UseProgram>(get("glUseProgram"));
        GetUniformLocation = reinterpret_cast<PFN_GetUniformLocation>(get("glGetUniformLocation"));
        UniformMatrix4fv = reinterpret_cast<PFN_UniformMatrix4fv>(get("glUniformMatrix4fv"));
        Uniform3fv = reinterpret_cast<PFN_Uniform3fv>(get("glUniform3fv"));
        Uniform4fv = reinterpret_cast<PFN_Uniform4fv>(get("glUniform4fv"));
        GenFramebuffers = reinterpret_cast<PFN_GenFramebuffers>(get("glGenFramebuffers"));
        DeleteFramebuffers = reinterpret_cast<PFN_DeleteFramebuffers>(get("glDeleteFramebuffers"));
        BindFramebuffer = reinterpret_cast<PFN_BindFramebuffer>(get("glBindFramebuffer"));
        FramebufferTexture2D = reinterpret_cast<PFN_FramebufferTexture2D>(get("glFramebufferTexture2D"));
        FramebufferRenderbuffer = reinterpret_cast<PFN_FramebufferRenderbuffer>(get("glFramebufferRenderbuffer"));
        GenRenderbuffers = reinterpret_cast<PFN_GenRenderbuffers>(get("glGenRenderbuffers"));
        DeleteRenderbuffers = reinterpret_cast<PFN_DeleteRenderbuffers>(get("glDeleteRenderbuffers"));
        BindRenderbuffer = reinterpret_cast<PFN_BindRenderbuffer>(get("glBindRenderbuffer"));
        RenderbufferStorage = reinterpret_cast<PFN_RenderbufferStorage>(get("glRenderbufferStorage"));
        GenVertexArrays = reinterpret_cast<PFN_GenVertexArrays>(get("glGenVertexArrays"));
        DeleteVertexArrays = reinterpret_cast<PFN_DeleteVertexArrays>(get("glDeleteVertexArrays"));
        BindVertexArray = reinterpret_cast<PFN_BindVertexArray>(get("glBindVertexArray"));
        GenBuffers = reinterpret_cast<PFN_GenBuffers>(get("glGenBuffers"));
        DeleteBuffers = reinterpret_cast<PFN_DeleteBuffers>(get("glDeleteBuffers"));
        BindBuffer = reinterpret_cast<PFN_BindBuffer>(get("glBindBuffer"));
        BufferData = reinterpret_cast<PFN_BufferData>(get("glBufferData"));
        EnableVertexAttribArray = reinterpret_cast<PFN_EnableVertexAttribArray>(get("glEnableVertexAttribArray"));
        VertexAttribPointer = reinterpret_cast<PFN_VertexAttribPointer>(get("glVertexAttribPointer"));
        loaded = (CreateShader && CreateProgram && GenFramebuffers && GenVertexArrays && GenBuffers);
        return loaded;
    }
};

GL33Procs g_gl;

constexpr float kPiF = 3.14159265358979323846f;

struct Mat4 {
    float m[16] = {};
};

Mat4 mat4_mul(const Mat4& a, const Mat4& b) {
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

Mat4 mat4_perspective(float fov_deg, float aspect, float zn, float zf) {
    Mat4 r;
    float f = 1.0f / std::tan(fov_deg * 0.5f * kPiF / 180.0f);
    r.m[0] = f / aspect;
    r.m[5] = f;
    r.m[10] = (zf + zn) / (zn - zf);
    r.m[11] = -1.0f;
    r.m[14] = (2.0f * zf * zn) / (zn - zf);
    return r;
}

Mat4 mat4_lookat(const float eye[3], const float center[3], const float up[3]) {
    float fx = center[0] - eye[0], fy = center[1] - eye[1], fz = center[2] - eye[2];
    float fl = std::sqrt(fx * fx + fy * fy + fz * fz);
    if (fl > 1e-8f) { fx /= fl; fy /= fl; fz /= fl; }

    float sx = fy * up[2] - fz * up[1];
    float sy = fz * up[0] - fx * up[2];
    float sz = fx * up[1] - fy * up[0];
    float sl = std::sqrt(sx * sx + sy * sy + sz * sz);
    if (sl > 1e-8f) { sx /= sl; sy /= sl; sz /= sl; }

    float ux = sy * fz - sz * fy;
    float uy = sz * fx - sx * fz;
    float uz = sx * fy - sy * fx;

    Mat4 r;
    r.m[0] = sx;  r.m[4] = sy;  r.m[8]  = sz;  r.m[12] = -(sx * eye[0] + sy * eye[1] + sz * eye[2]);
    r.m[1] = ux;  r.m[5] = uy;  r.m[9]  = uz;  r.m[13] = -(ux * eye[0] + uy * eye[1] + uz * eye[2]);
    r.m[2] = -fx; r.m[6] = -fy; r.m[10] = -fz; r.m[14] =  (fx * eye[0] + fy * eye[1] + fz * eye[2]);
    r.m[3] = 0.0f; r.m[7] = 0.0f; r.m[11] = 0.0f; r.m[15] = 1.0f;
    return r;
}

const char* kVertSrc = R"(
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNormal;
uniform mat4 uMVP;
out vec3 vNormal;
out vec3 vWorldPos;
void main() {
    vWorldPos = aPos;
    vNormal = aNormal;
    gl_Position = uMVP * vec4(aPos, 1.0);
}
)";

const char* kFragSrc = R"(
#version 330 core
in vec3 vNormal;
in vec3 vWorldPos;
uniform vec4 uColor;
uniform vec3 uEyePos;
out vec4 FragColor;
void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(uEyePos - vWorldPos);
    if (dot(N, V) < 0.0) N = -N;

    // Bright 3-point + hemisphere CAD studio lighting
    vec3 L_key  = normalize(vec3(0.45, -0.55, 0.72));
    vec3 L_fill = normalize(vec3(-0.65, 0.50, 0.55));
    vec3 L_back = normalize(vec3(0.15, 0.75, -0.45));

    float d_key  = max(dot(N, L_key), 0.0);
    float d_fill = max(dot(N, L_fill), 0.0);
    float d_back = max(dot(N, L_back), 0.0);
    float d_head = max(dot(N, V), 0.0);

    float hemi = 0.5 + 0.5 * N.z;
    float amb  = mix(0.38, 0.56, hemi);

    vec3 H_key = normalize(L_key + V);
    float spec = pow(max(dot(N, H_key), 0.0), 32.0) * 0.30;
    float rim  = pow(1.0 - d_head, 2.4) * 0.22;

    float lit = amb + 0.58 * d_key + 0.30 * d_fill + 0.16 * d_back + 0.22 * d_head;
    vec3 base = uColor.rgb * lit + vec3(spec + rim * 0.85);
    // Subtle shadow lift so dark carbon parts retain clear 3D shading
    vec3 rgb = mix(base, sqrt(max(base, vec3(0.0))), 0.18);
    FragColor = vec4(clamp(rgb, 0.0, 1.0), uColor.a);
}
)";

GLuint compile_shader(GLenum type, const char* src) {
    GLuint sh = g_gl.CreateShader(type);
    g_gl.ShaderSource(sh, 1, &src, nullptr);
    g_gl.CompileShader(sh);
    GLint ok = 0;
    g_gl.GetShaderiv(sh, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[512];
        g_gl.GetShaderInfoLog(sh, sizeof(log), nullptr, log);
        std::cerr << "GLViewport3D shader error: " << log << "\n";
        g_gl.DeleteShader(sh);
        return 0;
    }
    return sh;
}

}  // namespace

GLViewport3D::~GLViewport3D() {
    shutdown();
}

bool GLViewport3D::init() {
    if (initialized_) return true;
    if (!g_gl.load()) return false;
    GLuint vs = compile_shader(GL_VERTEX_SHADER, kVertSrc);
    GLuint fs = compile_shader(GL_FRAGMENT_SHADER, kFragSrc);
    if (!vs || !fs) return false;

    program_ = g_gl.CreateProgram();
    g_gl.AttachShader(program_, vs);
    g_gl.AttachShader(program_, fs);
    g_gl.LinkProgram(program_);
    g_gl.DeleteShader(vs);
    g_gl.DeleteShader(fs);

    GLint ok = 0;
    g_gl.GetProgramiv(program_, GL_LINK_STATUS, &ok);
    if (!ok) {
        g_gl.DeleteProgram(program_);
        program_ = 0;
        return false;
    }
    initialized_ = true;
    return true;
}

void GLViewport3D::shutdown() {
    clear_scene();
    if (depth_rbo_ && g_gl.DeleteRenderbuffers) { g_gl.DeleteRenderbuffers(1, &depth_rbo_); depth_rbo_ = 0; }
    if (color_tex_) { glDeleteTextures(1, &color_tex_); color_tex_ = 0; }
    if (fbo_ && g_gl.DeleteFramebuffers)        { g_gl.DeleteFramebuffers(1, &fbo_); fbo_ = 0; }
    if (program_ && g_gl.DeleteProgram)         { g_gl.DeleteProgram(program_); program_ = 0; }
    fbo_w_ = fbo_h_ = 0;
    initialized_ = false;
}

void GLViewport3D::clear_scene() {
    for (auto& gp : gpu_parts_) {
        if (gp.vbo && g_gl.DeleteBuffers) g_gl.DeleteBuffers(1, &gp.vbo);
        if (gp.vao && g_gl.DeleteVertexArrays) g_gl.DeleteVertexArrays(1, &gp.vao);
    }
    gpu_parts_.clear();
    categories_.clear();
    total_tris_ = 0;
}

bool GLViewport3D::is_category_visible(const std::string& cat) const {
    auto it = category_visible_.find(cat);
    return (it == category_visible_.end()) ? true : it->second;
}

void GLViewport3D::set_category_visible(const std::string& cat, bool visible) {
    category_visible_[cat] = visible;
    if (cat == "外皮フィルム") show_skins = visible;
}

void GLViewport3D::set_all_visible(bool visible) {
    for (const auto& c : categories_) category_visible_[c.name] = visible;
    show_skins = visible;
}

void GLViewport3D::ensure_fbo(int w, int h) {
    if (w < 4) w = 4;
    if (h < 4) h = 4;
    if (fbo_ && fbo_w_ == w && fbo_h_ == h) return;

    if (!fbo_) g_gl.GenFramebuffers(1, &fbo_);
    if (!color_tex_) glGenTextures(1, &color_tex_);
    if (!depth_rbo_) g_gl.GenRenderbuffers(1, &depth_rbo_);

    glBindTexture(GL_TEXTURE_2D, color_tex_);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glBindTexture(GL_TEXTURE_2D, 0);

    g_gl.BindRenderbuffer(GL_RENDERBUFFER, depth_rbo_);
    g_gl.RenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH24_STENCIL8, w, h);
    g_gl.BindRenderbuffer(GL_RENDERBUFFER, 0);

    g_gl.BindFramebuffer(GL_FRAMEBUFFER, fbo_);
    g_gl.FramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, color_tex_, 0);
    g_gl.FramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_STENCIL_ATTACHMENT, GL_RENDERBUFFER, depth_rbo_);
    g_gl.BindFramebuffer(GL_FRAMEBUFFER, 0);

    fbo_w_ = w;
    fbo_h_ = h;
}

void GLViewport3D::upload_scene(const std::vector<ScenePart3D>& parts) {
    if (!initialized_) init();
    clear_scene();

    bb_min_[0] = bb_min_[1] = bb_min_[2] =  1e30f;
    bb_max_[0] = bb_max_[1] = bb_max_[2] = -1e30f;

    for (const auto& part : parts) {
        size_t n_tris = part.mesh.indices.size() / 3;
        if (n_tris == 0 || part.mesh.positions.empty()) continue;

        // Interleaved [px, py, pz, nx, ny, nz] per triangle corner (crisp CAD face normals)
        std::vector<float> vdata;
        vdata.reserve(n_tris * 3 * 6);
        for (size_t t = 0; t < n_tris; ++t) {
            uint32_t i0 = part.mesh.indices[t * 3 + 0];
            uint32_t i1 = part.mesh.indices[t * 3 + 1];
            uint32_t i2 = part.mesh.indices[t * 3 + 2];
            const float* p0 = &part.mesh.positions[static_cast<size_t>(i0) * 3];
            const float* p1 = &part.mesh.positions[static_cast<size_t>(i1) * 3];
            const float* p2 = &part.mesh.positions[static_cast<size_t>(i2) * 3];

            float ux = p1[0] - p0[0], uy = p1[1] - p0[1], uz = p1[2] - p0[2];
            float vx = p2[0] - p0[0], vy = p2[1] - p0[1], vz = p2[2] - p0[2];
            float nx = uy * vz - uz * vy;
            float ny = uz * vx - ux * vz;
            float nz = ux * vy - uy * vx;
            float nl = std::sqrt(nx * nx + ny * ny + nz * nz);
            if (nl > 1e-12f) { nx /= nl; ny /= nl; nz /= nl; }
            else { nx = 0.0f; ny = 0.0f; nz = 1.0f; }

            const float* ps[3] = {p0, p1, p2};
            for (const float* p : ps) {
                for (int k = 0; k < 3; ++k) {
                    bb_min_[k] = std::min(bb_min_[k], p[k]);
                    bb_max_[k] = std::max(bb_max_[k], p[k]);
                }
                vdata.push_back(p[0]); vdata.push_back(p[1]); vdata.push_back(p[2]);
                vdata.push_back(nx);   vdata.push_back(ny);   vdata.push_back(nz);
            }
        }

        GpuPart gp;
        g_gl.GenVertexArrays(1, &gp.vao);
        g_gl.GenBuffers(1, &gp.vbo);
        g_gl.BindVertexArray(gp.vao);
        g_gl.BindBuffer(GL_ARRAY_BUFFER, gp.vbo);
        g_gl.BufferData(GL_ARRAY_BUFFER, static_cast<ptrdiff_t>(vdata.size() * sizeof(float)),
                        vdata.data(), GL_STATIC_DRAW);
        g_gl.EnableVertexAttribArray(0);
        g_gl.VertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, 6 * sizeof(float), reinterpret_cast<void*>(0));
        g_gl.EnableVertexAttribArray(1);
        g_gl.VertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, 6 * sizeof(float), reinterpret_cast<void*>(3 * sizeof(float)));
        g_gl.BindVertexArray(0);

        gp.vertex_count = static_cast<uint32_t>(n_tris * 3);
        for (int k = 0; k < 4; ++k) gp.rgba[k] = part.rgba[static_cast<size_t>(k)];
        gp.name = part.name;
        gp.is_skin = (part.rgba[3] < 0.99f) || (part.name.rfind("Skin_", 0) == 0);

        auto classify_part = [](const std::string& n) -> std::string {
            if (n.rfind("Rib_", 0) == 0) return "リブ";
            if (n.rfind("CarbonRib_", 0) == 0) return "カーボンリブ";
            if (n == "MainSpar") return "主桁";
            if (n == "RearSpar") return "リアスパ";
            if (n == "FrontSpar") return "位置合わせスパ";
            if (n.rfind("JointSleeve_", 0) == 0) return "ジョイントスリーブ";
            if (n == "Plank") return "プランク";
            if (n == "TE_Part") return "後縁材";
            if (n.rfind("TE_Balsa_", 0) == 0) return "後縁バルサ";
            if (n.rfind("MainSparBalsa_", 0) == 0 || n.rfind("RearSparBalsa_", 0) == 0) return "桁穴バルサ";
            if (n.rfind("RibCap", 0) == 0 || n.rfind("TE_Cap_", 0) == 0 || n.rfind("StringerCap_", 0) == 0) return "キャップ";
            if (n.rfind("Stringer_", 0) == 0) return "ストリンガー";
            if (n.rfind("Connector_", 0) == 0) return "コネクタ";
            if (n.rfind("DiagSpar_", 0) == 0) return "斜めコネクタ";
            if (n.rfind("XBraceWire_", 0) == 0) return "Xブレース";
            if (n.rfind("Skin_", 0) == 0) return "外皮フィルム";
            return "その他";
        };
        gp.category = classify_part(part.name);
        bool found_cat = false;
        for (auto& c : categories_) {
            if (c.name == gp.category) { c.count++; found_cat = true; break; }
        }
        if (!found_cat) {
            categories_.push_back({gp.category, {gp.rgba[0], gp.rgba[1], gp.rgba[2], gp.rgba[3]}, 1});
            if (category_visible_.find(gp.category) == category_visible_.end()) {
                category_visible_[gp.category] = true;
            }
        }

        gpu_parts_.push_back(std::move(gp));
        total_tris_ += n_tris;
    }

    fit_camera();
}

void GLViewport3D::fit_camera() {
    if (bb_min_[0] > bb_max_[0]) return;
    for (int k = 0; k < 3; ++k) target_[k] = 0.5f * (bb_min_[k] + bb_max_[k]);
    float dx = bb_max_[0] - bb_min_[0];
    float dy = bb_max_[1] - bb_min_[1];
    float dz = bb_max_[2] - bb_min_[2];
    float radius = 0.5f * std::sqrt(dx * dx + dy * dy + dz * dz);
    distance_ = std::max(radius * 2.15f, 100.0f);
    yaw_deg_ = -38.0f;
    pitch_deg_ = 24.0f;
}

void GLViewport3D::set_view_preset(int preset) {
    if (preset == 1) { yaw_deg_ = -38.0f; pitch_deg_ = 24.0f; }
    else if (preset == 2) { yaw_deg_ = 0.0f; pitch_deg_ = 88.0f; }
    else if (preset == 3) { yaw_deg_ = 0.0f; pitch_deg_ = 0.0f; }
    else if (preset == 4) { yaw_deg_ = 90.0f; pitch_deg_ = 0.0f; }
}

void GLViewport3D::orbit(float dx, float dy) {
    yaw_deg_ -= dx * 0.45f;
    pitch_deg_ = std::clamp(pitch_deg_ + dy * 0.45f, -89.0f, 89.0f);
}

void GLViewport3D::pan(float dx, float dy) {
    float yaw = yaw_deg_ * kPiF / 180.0f;
    float pitch = pitch_deg_ * kPiF / 180.0f;
    float rx = -std::sin(yaw), ry = std::cos(yaw), rz = 0.0f;
    float ux = -std::cos(yaw) * std::sin(pitch);
    float uy = -std::sin(yaw) * std::sin(pitch);
    float uz = std::cos(pitch);
    float scale = distance_ * 0.0014f;
    target_[0] += (-dx * rx + dy * ux) * scale;
    target_[1] += (-dx * ry + dy * uy) * scale;
    target_[2] += (-dx * rz + dy * uz) * scale;
}

void GLViewport3D::zoom(float wheel_delta) {
    distance_ *= std::pow(0.88f, wheel_delta);
    distance_ = std::clamp(distance_, 20.0f, 50000.0f);
}

void GLViewport3D::render(int width, int height) {
    if (!initialized_) return;
    ensure_fbo(width, height);

    g_gl.BindFramebuffer(GL_FRAMEBUFFER, fbo_);
    glViewport(0, 0, fbo_w_, fbo_h_);
    glEnable(GL_DEPTH_TEST);
    glDepthMask(GL_TRUE);
    glDisable(GL_CULL_FACE);
    glClearColor(0.30f, 0.34f, 0.40f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);

    if (!gpu_parts_.empty()) {
        float yaw = yaw_deg_ * kPiF / 180.0f;
        float pitch = pitch_deg_ * kPiF / 180.0f;
        float eye[3] = {
            target_[0] + distance_ * std::cos(pitch) * std::cos(yaw),
            target_[1] + distance_ * std::cos(pitch) * std::sin(yaw),
            target_[2] + distance_ * std::sin(pitch)
        };
        float up[3] = {0.0f, 0.0f, 1.0f};
        float aspect = static_cast<float>(fbo_w_) / static_cast<float>(std::max(1, fbo_h_));
        Mat4 proj = mat4_perspective(38.0f, aspect, std::max(1.0f, distance_ * 0.005f), distance_ * 20.0f);
        Mat4 view = mat4_lookat(eye, target_, up);
        Mat4 mvp = mat4_mul(proj, view);

        g_gl.UseProgram(program_);
        GLint loc_mvp = g_gl.GetUniformLocation(program_, "uMVP");
        GLint loc_col = g_gl.GetUniformLocation(program_, "uColor");
        GLint loc_eye = g_gl.GetUniformLocation(program_, "uEyePos");
        g_gl.UniformMatrix4fv(loc_mvp, 1, GL_FALSE, mvp.m);
        g_gl.Uniform3fv(loc_eye, 1, eye);

        glPolygonMode(GL_FRONT_AND_BACK, wireframe ? GL_LINE : GL_FILL);

        // Pass 1: opaque parts
        glDisable(GL_BLEND);
        glDepthMask(GL_TRUE);
        for (const auto& gp : gpu_parts_) {
            if (gp.is_skin || !is_category_visible(gp.category)) continue;
            g_gl.Uniform4fv(loc_col, 1, gp.rgba);
            g_gl.BindVertexArray(gp.vao);
            glDrawArrays(GL_TRIANGLES, 0, static_cast<GLsizei>(gp.vertex_count));
        }

        // Pass 2: translucent skins
        if (show_skins) {
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
            glDepthMask(GL_FALSE);
            for (const auto& gp : gpu_parts_) {
                if (!gp.is_skin || !is_category_visible(gp.category)) continue;
                g_gl.Uniform4fv(loc_col, 1, gp.rgba);
                g_gl.BindVertexArray(gp.vao);
                glDrawArrays(GL_TRIANGLES, 0, static_cast<GLsizei>(gp.vertex_count));
            }
            glDepthMask(GL_TRUE);
            glDisable(GL_BLEND);
        }

        glPolygonMode(GL_FRONT_AND_BACK, GL_FILL);
        g_gl.BindVertexArray(0);
        g_gl.UseProgram(0);
    }

    glDisable(GL_DEPTH_TEST);
    g_gl.BindFramebuffer(GL_FRAMEBUFFER, 0);
}

}  // namespace winggen
