"""
core/cpp_bridge.py - C++20 ネイティブコア (libwinggen_core) への透過ブリッジ

cpp/build/lib/ または tools/ にビルド済みの共有ライブラリ
(libwinggen_core.so / winggen_core.dll / libwinggen_core.dylib)
が存在する場合のみロードし、Python バージョン非依存の C ABI (ctypes) 経由で
高速ネイティブ演算を実行する。未ビルド環境では例外を出さず False/None を返し、
従来の Python / Blender / Shapely / NumPy 実装へ自動フォールバックする。
"""

import ctypes
import os
import sys
from typing import Any, Dict, List, Optional

import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _WGMeshView(ctypes.Structure):
    _fields_ = [
        ("vertices", ctypes.POINTER(ctypes.c_double)),
        ("num_vertices", ctypes.c_uint32),
        ("faces", ctypes.POINTER(ctypes.c_uint32)),
        ("num_faces", ctypes.c_uint32),
    ]


class _WGMeshBuffer(ctypes.Structure):
    _fields_ = [
        ("vertices", ctypes.POINTER(ctypes.c_double)),
        ("num_vertices", ctypes.c_uint32),
        ("faces", ctypes.POINTER(ctypes.c_uint32)),
        ("num_faces", ctypes.c_uint32),
        ("status", ctypes.c_int32),
        ("error_msg", ctypes.c_char * 256),
    ]


class _WGPaths2DView(ctypes.Structure):
    _fields_ = [
        ("coords", ctypes.POINTER(ctypes.c_double)),
        ("ring_offsets", ctypes.POINTER(ctypes.c_uint32)),
        ("num_rings", ctypes.c_uint32),
    ]


class _WGPoly2DBuffer(ctypes.Structure):
    _fields_ = [
        ("coords", ctypes.POINTER(ctypes.c_double)),
        ("ring_offsets", ctypes.POINTER(ctypes.c_uint32)),
        ("is_hole", ctypes.POINTER(ctypes.c_int8)),
        ("parent_ring", ctypes.POINTER(ctypes.c_int32)),
        ("num_rings", ctypes.c_uint32),
        ("num_points", ctypes.c_uint32),
        ("status", ctypes.c_int32),
        ("error_msg", ctypes.c_char * 256),
    ]


class _WGRasterBatchView(ctypes.Structure):
    _fields_ = [
        ("vertices", ctypes.POINTER(ctypes.c_float)),
        ("num_verts", ctypes.c_uint32),
        ("faces", ctypes.POINTER(ctypes.c_int32)),
        ("normals", ctypes.POINTER(ctypes.c_float)),
        ("colors", ctypes.POINTER(ctypes.c_float)),
        ("alphas", ctypes.POINTER(ctypes.c_uint8)),
        ("bias", ctypes.POINTER(ctypes.c_float)),
        ("num_faces", ctypes.c_uint32),
    ]


class _WGRasterCamera(ctypes.Structure):
    _fields_ = [
        ("center", ctypes.c_float * 3),
        ("cam_u", ctypes.c_float * 3),
        ("cam_v", ctypes.c_float * 3),
        ("cam_w", ctypes.c_float * 3),
        ("dist", ctypes.c_float),
        ("pan_x", ctypes.c_float),
        ("pan_y", ctypes.c_float),
        ("scale", ctypes.c_float),
        ("min_area", ctypes.c_float),
        ("rw", ctypes.c_int32),
        ("rh", ctypes.c_int32),
    ]


_LIB: Optional[ctypes.CDLL] = None
_LIB_PATH: Optional[str] = None
_LOAD_ATTEMPTED: bool = False


def _candidate_lib_paths() -> List[str]:
    env_path = os.environ.get("WINGGEN_CORE_LIB", "").strip()
    cands: List[str] = []
    if env_path:
        cands.append(env_path)

    if sys.platform == "win32":
        names = ["winggen_core.dll", "libwinggen_core.dll"]
    elif sys.platform == "darwin":
        names = ["libwinggen_core.dylib"]
    else:
        names = ["libwinggen_core.so"]

    search_dirs = [
        os.path.join(PROJECT_ROOT, "cpp", "build", "lib"),
        os.path.join(PROJECT_ROOT, "cpp", "build", "lib", "Release"),
        os.path.join(PROJECT_ROOT, "cpp", "build", "Release"),
        os.path.join(PROJECT_ROOT, "tools"),
    ]
    for d in search_dirs:
        for n in names:
            cands.append(os.path.join(d, n))
    return cands


def _load_library() -> Optional[ctypes.CDLL]:
    global _LIB, _LIB_PATH, _LOAD_ATTEMPTED
    if _LOAD_ATTEMPTED:
        return _LIB
    _LOAD_ATTEMPTED = True

    for path in _candidate_lib_paths():
        if not path or not os.path.isfile(path):
            continue
        try:
            lib = ctypes.CDLL(path)
            lib.wg_version.restype = ctypes.c_char_p
            lib.wg_version.argtypes = []
            lib.wg_has_manifold.restype = ctypes.c_int32
            lib.wg_has_manifold.argtypes = []
            lib.wg_mesh_difference.restype = ctypes.c_int32
            lib.wg_mesh_difference.argtypes = [
                ctypes.POINTER(_WGMeshView),
                ctypes.POINTER(_WGMeshView),
                ctypes.c_uint32,
                ctypes.POINTER(_WGMeshBuffer),
            ]
            lib.wg_mesh_free.restype = None
            lib.wg_mesh_free.argtypes = [ctypes.POINTER(_WGMeshBuffer)]

            if hasattr(lib, "wg_has_clipper2"):
                lib.wg_has_clipper2.restype = ctypes.c_int32
                lib.wg_has_clipper2.argtypes = []
                lib.wg_poly2d_boolean.restype = ctypes.c_int32
                lib.wg_poly2d_boolean.argtypes = [
                    ctypes.POINTER(_WGPaths2DView),
                    ctypes.POINTER(_WGPaths2DView),
                    ctypes.c_int32,
                    ctypes.POINTER(_WGPoly2DBuffer),
                ]
                lib.wg_poly2d_offset.restype = ctypes.c_int32
                lib.wg_poly2d_offset.argtypes = [
                    ctypes.POINTER(_WGPaths2DView),
                    ctypes.c_double,
                    ctypes.c_int32,
                    ctypes.c_double,
                    ctypes.c_double,
                    ctypes.POINTER(_WGPoly2DBuffer),
                ]
                lib.wg_poly2d_free.restype = None
                lib.wg_poly2d_free.argtypes = [ctypes.POINTER(_WGPoly2DBuffer)]

            if hasattr(lib, "wg_has_rasterizer3d"):
                lib.wg_has_rasterizer3d.restype = ctypes.c_int32
                lib.wg_has_rasterizer3d.argtypes = []
                lib.wg_rasterize_3d.restype = ctypes.c_int32
                lib.wg_rasterize_3d.argtypes = [
                    ctypes.POINTER(_WGRasterBatchView),
                    ctypes.POINTER(_WGRasterBatchView),
                    ctypes.POINTER(_WGRasterCamera),
                    ctypes.POINTER(ctypes.c_uint8),
                ]

            _LIB = lib
            _LIB_PATH = os.path.abspath(path)
            return _LIB
        except Exception:
            continue
    return None


def get_cpp_core_info() -> Dict[str, Any]:
    """C++ ネイティブコアのロード状態を返す。"""
    lib = _load_library()
    if lib is None:
        return {
            "available": False,
            "version": None,
            "path": None,
            "has_manifold": False,
            "has_clipper2": False,
            "has_rasterizer3d": False,
        }
    try:
        ver = lib.wg_version().decode("utf-8", errors="replace")
        has_m = bool(lib.wg_has_manifold())
        has_c2 = bool(lib.wg_has_clipper2()) if hasattr(lib, "wg_has_clipper2") else False
        has_r3 = bool(lib.wg_has_rasterizer3d()) if hasattr(lib, "wg_has_rasterizer3d") else False
    except Exception:
        ver, has_m, has_c2, has_r3 = None, False, False, False
    return {
        "available": True,
        "version": ver,
        "path": _LIB_PATH,
        "has_manifold": has_m,
        "has_clipper2": has_c2,
        "has_rasterizer3d": has_r3,
    }


def is_cpp_boolean_available() -> bool:
    if os.environ.get("WINGGEN_DISABLE_CPP_BOOLEAN", "").strip() in ("1", "true", "True"):
        return False
    lib = _load_library()
    if lib is None:
        return False
    try:
        return bool(lib.wg_has_manifold())
    except Exception:
        return False


def is_cpp_poly2d_available() -> bool:
    if os.environ.get("WINGGEN_DISABLE_CPP_POLY2D", "").strip() in ("1", "true", "True"):
        return False
    lib = _load_library()
    if lib is None or not hasattr(lib, "wg_has_clipper2"):
        return False
    try:
        return bool(lib.wg_has_clipper2())
    except Exception:
        return False


def is_cpp_rasterizer_available() -> bool:
    if os.environ.get("WINGGEN_DISABLE_CPP_RASTER", "").strip() in ("1", "true", "True"):
        return False
    lib = _load_library()
    if lib is None or not hasattr(lib, "wg_has_rasterizer3d"):
        return False
    try:
        return bool(lib.wg_has_rasterizer3d())
    except Exception:
        return False


# ================================================================
# 3D Mesh Boolean (Manifold C++ backend)
# ================================================================

def _trimesh_to_arrays(mesh):
    verts = np.ascontiguousarray(mesh.vertices, dtype=np.float64)
    faces = np.ascontiguousarray(mesh.faces, dtype=np.uint32)
    return verts, faces


def cpp_mesh_difference(base_mesh, subtract_meshes: List[Any]):
    """
    C++ Manifold (wg_mesh_difference) で base_mesh - union(subtract_meshes) を実行する。
    未ビルド・非多様体入力・失敗時は None を返す（呼び出し元で Blender へフォールバック可能）。
    """
    if not is_cpp_boolean_available():
        return None
    if base_mesh is None or not subtract_meshes:
        return None

    lib = _load_library()
    if lib is None:
        return None

    import trimesh

    try:
        b_verts, b_faces = _trimesh_to_arrays(base_mesh)
        if len(b_verts) < 4 or len(b_faces) < 4:
            return None

        base_view = _WGMeshView(
            b_verts.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
            ctypes.c_uint32(len(b_verts)),
            b_faces.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
            ctypes.c_uint32(len(b_faces)),
        )

        keep_refs = [b_verts, b_faces]
        sub_views_list: List[_WGMeshView] = []
        for sm in subtract_meshes:
            if sm is None or not hasattr(sm, "vertices") or len(sm.vertices) < 4 or len(sm.faces) < 4:
                continue
            sv, sf = _trimesh_to_arrays(sm)
            keep_refs.append(sv)
            keep_refs.append(sf)
            sub_views_list.append(
                _WGMeshView(
                    sv.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                    ctypes.c_uint32(len(sv)),
                    sf.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
                    ctypes.c_uint32(len(sf)),
                )
            )

        if not sub_views_list:
            return base_mesh

        sub_arr = (_WGMeshView * len(sub_views_list))(*sub_views_list)
        out_buf = _WGMeshBuffer()

        rc = lib.wg_mesh_difference(
            ctypes.byref(base_view),
            sub_arr,
            ctypes.c_uint32(len(sub_views_list)),
            ctypes.byref(out_buf),
        )
        try:
            if rc != 0 or out_buf.num_vertices < 4 or out_buf.num_faces < 4:
                return None

            n_v = int(out_buf.num_vertices)
            n_f = int(out_buf.num_faces)
            res_verts = np.ctypeslib.as_array(out_buf.vertices, shape=(n_v, 3)).copy()
            res_faces = np.ctypeslib.as_array(out_buf.faces, shape=(n_f, 3)).astype(np.int64, copy=True)
        finally:
            lib.wg_mesh_free(ctypes.byref(out_buf))

        result = trimesh.Trimesh(vertices=res_verts, faces=res_faces, process=False)
        try:
            if getattr(result, "volume", 0.0) < -1e-4:
                result.faces = np.fliplr(result.faces)
        except Exception:
            pass
        return result
    except Exception:
        return None


# ================================================================
# 2D Polygon Boolean & Offset (Clipper2 C++ backend)
# ================================================================

def _ring_signed_area(pts: np.ndarray) -> float:
    x = pts[:, 0]
    y = pts[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _geom_to_rings(geom) -> List[np.ndarray]:
    """Shapely Polygon / MultiPolygon / GeometryCollection を向き正規化済みリング列へ展開する。"""
    rings: List[np.ndarray] = []
    if geom is None or getattr(geom, "is_empty", True):
        return rings
    gtype = getattr(geom, "geom_type", "")
    if gtype == "Polygon":
        ext = np.asarray(geom.exterior.coords, dtype=np.float64)
        if len(ext) >= 4 and np.allclose(ext[0], ext[-1]):
            ext = ext[:-1]
        if len(ext) >= 3:
            if _ring_signed_area(ext) < 0.0:
                ext = ext[::-1]
            rings.append(ext)
            for hole in geom.interiors:
                h_arr = np.asarray(hole.coords, dtype=np.float64)
                if len(h_arr) >= 4 and np.allclose(h_arr[0], h_arr[-1]):
                    h_arr = h_arr[:-1]
                if len(h_arr) >= 3:
                    if _ring_signed_area(h_arr) > 0.0:
                        h_arr = h_arr[::-1]
                    rings.append(h_arr)
    elif gtype in ("MultiPolygon", "GeometryCollection"):
        for sub in geom.geoms:
            rings.extend(_geom_to_rings(sub))
    return rings


def _pack_rings_view(rings: List[np.ndarray]):
    if not rings:
        return None, []
    offsets = [0]
    parts = []
    for r in rings:
        arr = np.ascontiguousarray(r[:, :2], dtype=np.float64)
        parts.append(arr)
        offsets.append(offsets[-1] + len(arr))
    coords = np.ascontiguousarray(np.vstack(parts), dtype=np.float64)
    off_arr = np.ascontiguousarray(offsets, dtype=np.uint32)
    view = _WGPaths2DView(
        coords.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        off_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
        ctypes.c_uint32(len(rings)),
    )
    return view, [coords, off_arr]


def _unpack_poly2d_buffer(out_buf: _WGPoly2DBuffer):
    from shapely.geometry import Polygon, MultiPolygon

    n_rings = int(out_buf.num_rings)
    n_pts = int(out_buf.num_points)
    if n_rings == 0 or n_pts == 0:
        return Polygon()

    coords = np.ctypeslib.as_array(out_buf.coords, shape=(n_pts, 2)).copy()
    offsets = np.ctypeslib.as_array(out_buf.ring_offsets, shape=(n_rings + 1,)).copy()
    is_hole = np.ctypeslib.as_array(out_buf.is_hole, shape=(n_rings,)).copy()
    parent_ring = np.ctypeslib.as_array(out_buf.parent_ring, shape=(n_rings,)).copy()

    ext_rings: Dict[int, np.ndarray] = {}
    holes_by_parent: Dict[int, List[np.ndarray]] = {}
    for r in range(n_rings):
        pts = coords[int(offsets[r]):int(offsets[r + 1])]
        if len(pts) < 3:
            continue
        if int(is_hole[r]) == 0:
            ext_rings[r] = pts
            holes_by_parent.setdefault(r, [])
        else:
            p_idx = int(parent_ring[r])
            holes_by_parent.setdefault(p_idx, []).append(pts)

    polys = []
    for r_idx, ext_pts in ext_rings.items():
        poly = Polygon(ext_pts, holes_by_parent.get(r_idx, []))
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not poly.is_empty:
            if poly.geom_type == "Polygon":
                polys.append(poly)
            elif poly.geom_type == "MultiPolygon":
                polys.extend([g for g in poly.geoms if not g.is_empty])

    if not polys:
        return Polygon()
    if len(polys) == 1:
        return polys[0]
    return MultiPolygon(polys)


def _cpp_poly_boolean_op(subj_geoms: List[Any], clip_geoms: List[Any], op_code: int):
    if not is_cpp_poly2d_available():
        return None
    lib = _load_library()
    if lib is None:
        return None
    try:
        s_rings: List[np.ndarray] = []
        for g in subj_geoms:
            s_rings.extend(_geom_to_rings(g))
        c_rings: List[np.ndarray] = []
        for g in clip_geoms:
            c_rings.extend(_geom_to_rings(g))

        s_view, s_refs = _pack_rings_view(s_rings)
        c_view, c_refs = _pack_rings_view(c_rings)
        if s_view is None:
            return None

        out_buf = _WGPoly2DBuffer()
        rc = lib.wg_poly2d_boolean(
            ctypes.byref(s_view),
            ctypes.byref(c_view) if c_view is not None else None,
            ctypes.c_int32(op_code),
            ctypes.byref(out_buf),
        )
        try:
            if rc != 0:
                return None
            return _unpack_poly2d_buffer(out_buf)
        finally:
            lib.wg_poly2d_free(ctypes.byref(out_buf))
    except Exception:
        return None


def cpp_poly_union(geoms: List[Any]):
    """Clipper2 による 2D ポリゴン和集合。未ビルド時は None を返す。"""
    return _cpp_poly_boolean_op(list(geoms), [], 0)


def cpp_poly_difference(subj_geom, clip_geoms: List[Any]):
    """Clipper2 による 2D ポリゴン差集合 (subj - union(clip_geoms))。未ビルド時は None を返す。"""
    if not clip_geoms:
        return subj_geom
    return _cpp_poly_boolean_op([subj_geom], list(clip_geoms), 1)


def cpp_poly_intersection(geom_a, geom_b):
    """Clipper2 による 2D ポリゴン積集合。未ビルド時は None を返す。"""
    return _cpp_poly_boolean_op([geom_a], [geom_b], 2)


def cpp_poly_offset(geom, delta: float, join_style: str = "round", miter_limit: float = 2.0, arc_tolerance: float = 0.02):
    """Clipper2 による 2D ポリゴンオフセット (拡大/縮小)。未ビルド時は None を返す。"""
    if not is_cpp_poly2d_available():
        return None
    lib = _load_library()
    if lib is None:
        return None
    try:
        rings = _geom_to_rings(geom)
        s_view, s_refs = _pack_rings_view(rings)
        if s_view is None:
            return None

        js = str(join_style or "round").lower()
        jt = 1 if js in ("mitre", "miter") else (2 if js in ("square", "bevel") else 0)

        out_buf = _WGPoly2DBuffer()
        rc = lib.wg_poly2d_offset(
            ctypes.byref(s_view),
            ctypes.c_double(float(delta)),
            ctypes.c_int32(jt),
            ctypes.c_double(float(miter_limit)),
            ctypes.c_double(float(arc_tolerance)),
            ctypes.byref(out_buf),
        )
        try:
            if rc != 0:
                return None
            return _unpack_poly2d_buffer(out_buf)
        finally:
            lib.wg_poly2d_free(ctypes.byref(out_buf))
    except Exception:
        return None


# ================================================================
# 3D Software Z-Buffer Rasterizer (C++20 backend)
# ================================================================

def _pack_raster_batch(batch):
    if batch is None:
        return None, []
    V = np.ascontiguousarray(batch["V"], dtype=np.float32)
    F = np.ascontiguousarray(batch["F"], dtype=np.int32)
    N = np.ascontiguousarray(batch["N"], dtype=np.float32)
    C = np.ascontiguousarray(batch["C"], dtype=np.float32)
    A = np.ascontiguousarray(batch["A"], dtype=np.uint8)
    B = np.ascontiguousarray(batch["B"], dtype=np.float32)
    if len(V) == 0 or len(F) == 0:
        return None, []
    view = _WGRasterBatchView(
        V.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ctypes.c_uint32(len(V)),
        F.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        N.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        C.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        A.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        B.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ctypes.c_uint32(len(F)),
    )
    return view, [V, F, N, C, A, B]


def cpp_rasterize_3d(
    opaque_batch,
    trans_batch,
    rw: int,
    rh: int,
    scale: float,
    center: np.ndarray,
    cam_u: np.ndarray,
    cam_v: np.ndarray,
    cam_w: np.ndarray,
    dist: float,
    pan_x: float,
    pan_y: float,
    min_area: float = 0.05,
) -> Optional[np.ndarray]:
    """
    C++20 高速 3D Zバッファラスタライザで RGBA8888 (rh, rw, 4) を生成する。
    未ビルド時は None を返す（RibCAD3DWidget の NumPy ラスタライザへ自動フォールバック）。
    """
    if not is_cpp_rasterizer_available():
        return None
    lib = _load_library()
    if lib is None:
        return None
    try:
        op_view, op_refs = _pack_raster_batch(opaque_batch)
        tr_view, tr_refs = _pack_raster_batch(trans_batch)
        if op_view is None and tr_view is None:
            return np.zeros((rh, rw, 4), dtype=np.uint8)

        cam = _WGRasterCamera()
        for i in range(3):
            cam.center[i] = float(center[i])
            cam.cam_u[i] = float(cam_u[i])
            cam.cam_v[i] = float(cam_v[i])
            cam.cam_w[i] = float(cam_w[i])
        cam.dist = float(dist)
        cam.pan_x = float(pan_x)
        cam.pan_y = float(pan_y)
        cam.scale = float(scale)
        cam.min_area = float(min_area)
        cam.rw = int(rw)
        cam.rh = int(rh)

        out_img = np.empty((rh, rw, 4), dtype=np.uint8)
        rc = lib.wg_rasterize_3d(
            ctypes.byref(op_view) if op_view is not None else None,
            ctypes.byref(tr_view) if tr_view is not None else None,
            ctypes.byref(cam),
            out_img.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        )
        if rc != 0:
            return None
        return out_img
    except Exception:
        return None


# ================================================================
# Native OpenGL 3.3 GPU 3D Viewer Launcher (winggen_viewer)
# ================================================================

def get_cpp_gpu_viewer_path() -> Optional[str]:
    """ビルド済み C++ OpenGL 3.3 GPU ビューア実行ファイルパスを返す。"""
    exe_names = ["winggen_viewer.exe"] if sys.platform == "win32" else ["winggen_viewer"]
    search_dirs = [
        os.path.join(PROJECT_ROOT, "cpp", "build", "bin"),
        os.path.join(PROJECT_ROOT, "cpp", "build", "bin", "Release"),
        os.path.join(PROJECT_ROOT, "tools"),
    ]
    for d in search_dirs:
        for n in exe_names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return os.path.abspath(p)
    return None


def is_cpp_gpu_viewer_available() -> bool:
    return get_cpp_gpu_viewer_path() is not None


def write_wgscene(filepath: str, scene_geoms: Dict[str, Any]) -> int:
    """trimesh.Trimesh 辞書を高速バイナリ形式 (.wgscene) に書き出す。"""
    import struct

    valid_items = []
    for name, mesh in (scene_geoms or {}).items():
        if mesh is None or not hasattr(mesh, "vertices") or len(mesh.vertices) < 3 or len(mesh.faces) < 1:
            continue
        valid_items.append((str(name), mesh))

    with open(filepath, "wb") as f:
        f.write(b"WG3D")
        f.write(struct.pack("<I", len(valid_items)))
        for name, mesh in valid_items:
            name_b = name.encode("utf-8", errors="replace")
            f.write(struct.pack("<I", len(name_b)))
            f.write(name_b)

            rgba = (180, 185, 195, 255)
            try:
                if hasattr(mesh, "visual") and hasattr(mesh.visual, "face_colors") and mesh.visual.face_colors is not None and len(mesh.visual.face_colors) > 0:
                    fc0 = mesh.visual.face_colors[0]
                    rgba = (int(fc0[0]), int(fc0[1]), int(fc0[2]), int(fc0[3]))
            except Exception:
                pass
            f.write(struct.pack("<4B", *rgba))

            verts = np.ascontiguousarray(mesh.vertices, dtype=np.float32)
            faces = np.ascontiguousarray(mesh.faces, dtype=np.uint32)
            f.write(struct.pack("<II", len(verts), len(faces)))
            f.write(verts.tobytes())
            f.write(faces.tobytes())
    return len(valid_items)


def launch_cpp_gpu_viewer(scene_geoms: Dict[str, Any]):
    """現在の 3D メッシュ辞書を .wgscene 経由でネイティブ OpenGL GPU ビューア起動する。"""
    import subprocess
    import tempfile

    viewer = get_cpp_gpu_viewer_path()
    if not viewer:
        raise FileNotFoundError("winggen_viewer がビルドされていません（cpp/README.md を参照）。")
    tmp_path = os.path.join(tempfile.gettempdir(), f"winggen_gpu_{os.getpid()}.wgscene")
    write_wgscene(tmp_path, scene_geoms)
    return subprocess.Popen([viewer, tmp_path])
