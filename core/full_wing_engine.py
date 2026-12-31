"""
全翼生成・上反角アセンブリエンジン (Full Wing Assembly Engine)
中央翼・第1翼・第2翼... の設定 JSON を読み込み、各接合部での絶対上反角に従って
2D正面図 (Front: Y-Z)、2D平面図 (Top: Y-X)、3D全翼モデルを統合構築する。
"""

import json
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.engine import RibGeneratorEngine
from core.export_3d import Wing3DBuilder


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ISO / JIS メートルねじ締結部品規格テーブル (単位: mm)
# (name, d_nom, hex_s, head_k, sw_od, sw_t, fw_od, fw_t, nut_s, nut_h)
ISO_METRIC_BOLT_SPECS: List[Dict[str, Any]] = [
    {"name": "M2",   "d_nom": 2.0,  "hex_s": 4.0,  "head_k": 1.4, "shcs_od": 3.8,  "shcs_h": 2.0,  "shcs_s": 1.5,  "shcs_t": 1.0, "sw_od": 4.4,  "sw_t": 0.5, "fw_od": 5.0,  "fw_t": 0.3, "nut_s": 4.0,  "nut_h": 2.8},
    {"name": "M2.5", "d_nom": 2.5,  "hex_s": 5.0,  "head_k": 1.7, "shcs_od": 4.5,  "shcs_h": 2.5,  "shcs_s": 2.0,  "shcs_t": 1.1, "sw_od": 5.1,  "sw_t": 0.6, "fw_od": 6.0,  "fw_t": 0.5, "nut_s": 5.0,  "nut_h": 3.5},
    {"name": "M3",   "d_nom": 3.0,  "hex_s": 5.5,  "head_k": 2.0, "shcs_od": 5.5,  "shcs_h": 3.0,  "shcs_s": 2.5,  "shcs_t": 1.3, "sw_od": 6.2,  "sw_t": 0.7, "fw_od": 7.0,  "fw_t": 0.5, "nut_s": 5.5,  "nut_h": 4.0},
    {"name": "M4",   "d_nom": 4.0,  "hex_s": 7.0,  "head_k": 2.8, "shcs_od": 7.0,  "shcs_h": 4.0,  "shcs_s": 3.0,  "shcs_t": 2.0, "sw_od": 7.6,  "sw_t": 1.0, "fw_od": 9.0,  "fw_t": 0.8, "nut_s": 7.0,  "nut_h": 5.0},
    {"name": "M5",   "d_nom": 5.0,  "hex_s": 8.0,  "head_k": 3.5, "shcs_od": 8.5,  "shcs_h": 5.0,  "shcs_s": 4.0,  "shcs_t": 2.5, "sw_od": 9.2,  "sw_t": 1.3, "fw_od": 10.0, "fw_t": 1.0, "nut_s": 8.0,  "nut_h": 5.0},
    {"name": "M6",   "d_nom": 6.0,  "hex_s": 10.0, "head_k": 4.0, "shcs_od": 10.0, "shcs_h": 6.0,  "shcs_s": 5.0,  "shcs_t": 3.0, "sw_od": 12.2, "sw_t": 1.5, "fw_od": 12.5, "fw_t": 1.6, "nut_s": 10.0, "nut_h": 6.0},
    {"name": "M8",   "d_nom": 8.0,  "hex_s": 13.0, "head_k": 5.3, "shcs_od": 13.0, "shcs_h": 8.0,  "shcs_s": 6.0,  "shcs_t": 4.0, "sw_od": 15.4, "sw_t": 2.0, "fw_od": 17.0, "fw_t": 1.6, "nut_s": 13.0, "nut_h": 8.0},
    {"name": "M10",  "d_nom": 10.0, "hex_s": 17.0, "head_k": 6.4, "shcs_od": 16.0, "shcs_h": 10.0, "shcs_s": 8.0,  "shcs_t": 5.0, "sw_od": 18.4, "sw_t": 2.5, "fw_od": 21.0, "fw_t": 2.0, "nut_s": 17.0, "nut_h": 10.0},
    {"name": "M12",  "d_nom": 12.0, "hex_s": 19.0, "head_k": 7.5, "shcs_od": 18.0, "shcs_h": 12.0, "shcs_s": 10.0, "shcs_t": 6.0, "sw_od": 21.5, "sw_t": 3.0, "fw_od": 24.0, "fw_t": 2.5, "nut_s": 19.0, "nut_h": 12.0},
]


def select_iso_bolt_spec(target_dia_mm: float) -> Dict[str, Any]:
    """スペーサー内径（target_dia_mm）に最も近い ISO メートルねじ規格を返す（同距離なら小さい側を優先）。"""
    d = max(1.0, float(target_dia_mm or 3.0))
    return min(ISO_METRIC_BOLT_SPECS, key=lambda s: (abs(s["d_nom"] - d), s["d_nom"]))


def _axis_frame_4x4(origin: np.ndarray, axis_z: np.ndarray) -> np.ndarray:
    """ローカル +Z 軸を world の axis_z 方向に向け、原点を origin に置く 4x4 変換行列を返す。"""
    z = np.asarray(axis_z, dtype=float)
    n = float(np.linalg.norm(z))
    z = (z / n) if n > 1e-12 else np.array([0.0, 1.0, 0.0], dtype=float)
    ref = np.array([0.0, 0.0, 1.0], dtype=float) if abs(z[2]) < 0.9 else np.array([1.0, 0.0, 0.0], dtype=float)
    x = np.cross(ref, z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    mat = np.eye(4, dtype=float)
    mat[:3, 0] = x
    mat[:3, 1] = y
    mat[:3, 2] = z
    mat[:3, 3] = np.asarray(origin, dtype=float)
    return mat


def _make_annulus_mesh(r_in: float, r_out: float, height: float, sections: int = 24, split_gap_deg: float = 0.0):
    """Z ∈ [0, height] のリング（平座金）または切り欠き付き C リング（ばね座金）を生成する。"""
    import trimesh
    from shapely.geometry import Polygon as ShPolygon

    r_in = max(0.2, float(r_in))
    r_out = max(r_in + 0.3, float(r_out))
    height = max(0.1, float(height))

    if split_gap_deg > 1e-3:
        gap_rad = np.radians(split_gap_deg)
        ang = np.linspace(gap_rad * 0.5, 2.0 * np.pi - gap_rad * 0.5, max(12, sections))
        outer_pts = np.column_stack([r_out * np.cos(ang), r_out * np.sin(ang)])
        inner_pts = np.column_stack([r_in * np.cos(ang[::-1]), r_in * np.sin(ang[::-1])])
        poly = ShPolygon(np.vstack([outer_pts, inner_pts])).buffer(0)
    else:
        ang = np.linspace(0.0, 2.0 * np.pi, max(12, sections), endpoint=False)
        outer_pts = np.column_stack([r_out * np.cos(ang), r_out * np.sin(ang)])
        inner_pts = np.column_stack([r_in * np.cos(ang[::-1]), r_in * np.sin(ang[::-1])])
        poly = ShPolygon(outer_pts, [inner_pts]).buffer(0)

    return trimesh.creation.extrude_polygon(poly, height=height)


def _apply_mesh_rgba(mesh, rgba: List[int], metallic: float = 0.8, roughness: float = 0.3):
    """trimesh.Trimesh に PBR マテリアルと face_colors を設定する。"""
    import trimesh
    arr = np.asarray(rgba, dtype=np.uint8)
    try:
        mesh.visual = trimesh.visual.ColorVisuals(mesh=mesh, face_colors=np.tile(arr, (len(mesh.faces), 1)))
    except Exception:
        pass
    try:
        mesh.visual.material = trimesh.visual.material.PBRMaterial(
            baseColorFactor=[c / 255.0 for c in rgba],
            metallicFactor=metallic,
            roughnessFactor=roughness,
        )
    except Exception:
        pass
    return mesh


def _make_socket_head_mesh(outer_r: float, head_h: float, hex_s: float, socket_depth: float, sections: int = 24):
    """Z ∈ [0, head_h] の六角穴付きボルト頭部（円筒ベース + 上面六角穴くり抜きリング）を生成する。"""
    import trimesh
    from shapely.geometry import Polygon as ShPolygon

    outer_r = max(0.8, float(outer_r))
    head_h = max(0.5, float(head_h))
    socket_depth = min(max(0.2, float(socket_depth)), head_h * 0.75)
    base_h = max(0.2, head_h - socket_depth)
    hex_r = min(float(hex_s) / np.sqrt(3.0), outer_r * 0.85)

    # 下部ソリッド円筒
    base_cyl = trimesh.creation.cylinder(radius=outer_r, height=base_h, sections=sections)
    base_cyl.apply_translation([0.0, 0.0, base_h * 0.5])

    # 上部六角穴付きリング
    ang_o = np.linspace(0.0, 2.0 * np.pi, max(16, sections), endpoint=False)
    outer_pts = np.column_stack([outer_r * np.cos(ang_o), outer_r * np.sin(ang_o)])
    ang_h = np.linspace(0.0, 2.0 * np.pi, 6, endpoint=False) + np.pi / 6.0
    inner_hex = np.column_stack([hex_r * np.cos(ang_h[::-1]), hex_r * np.sin(ang_h[::-1])])
    ring_poly = ShPolygon(outer_pts, [inner_hex]).buffer(0)
    top_ring = trimesh.creation.extrude_polygon(ring_poly, height=socket_depth)
    top_ring.apply_translation([0.0, 0.0, base_h])

    return trimesh.util.concatenate([base_cyl, top_ring])


def build_joint_bolt_assembly_meshes(
    p_root_face: np.ndarray,
    p_tip_face: np.ndarray,
    u_axis: np.ndarray,
    spec: Dict[str, Any],
    bolt_head_side: str = "root",
    bolt_head_type: str = "hex",
    protrusion_mm: float = 2.0,
) -> Dict[str, Any]:
    """
    指定した接合部ボルト1本分の 3D メッシュ辞書を生成する。
    スタックアップ順:
      ボルト頭 → ばね座金 → 平座金 → [エンドリブ + エンドリブ] → 平座金 → ロックナット
    bolt_head_side:
      - 'root': 翼根側がボルト頭、翼端側がロックナット
      - 'tip' : 翼端側がボルト頭、翼根側がロックナット
    bolt_head_type:
      - 'hex'   : 六角ボルト (ISO 4017)
      - 'socket': 六角穴付きボルト / キャップボルト (ISO 4762)
    """
    import trimesh

    u = np.asarray(u_axis, dtype=float)
    un = float(np.linalg.norm(u))
    u = (u / un) if un > 1e-12 else np.array([0.0, 1.0, 0.0], dtype=float)

    d_nom = float(spec["d_nom"])
    hex_r = float(spec["hex_s"]) / np.sqrt(3.0)
    head_k = float(spec["head_k"])
    sw_od = float(spec["sw_od"])
    sw_t = float(spec["sw_t"])
    fw_od = float(spec["fw_od"])
    fw_t = float(spec["fw_t"])
    nut_r = float(spec["nut_s"]) / np.sqrt(3.0)
    nut_h = float(spec["nut_h"])
    hole_r = d_nom * 0.5 + 0.15

    if str(bolt_head_side or "root").lower() == "tip":
        head_face = np.asarray(p_tip_face, dtype=float)
        nut_face = np.asarray(p_root_face, dtype=float)
        n_head = u
        n_nut = -u
    else:
        head_face = np.asarray(p_root_face, dtype=float)
        nut_face = np.asarray(p_tip_face, dtype=float)
        n_head = -u
        n_nut = u

    # 1. 平座金 (ボルト頭側 + ナット側)
    fw_head = _make_annulus_mesh(hole_r, fw_od * 0.5, fw_t, sections=24, split_gap_deg=0.0)
    fw_head.apply_transform(_axis_frame_4x4(head_face, n_head))

    fw_nut = _make_annulus_mesh(hole_r, fw_od * 0.5, fw_t, sections=24, split_gap_deg=0.0)
    fw_nut.apply_transform(_axis_frame_4x4(nut_face, n_nut))
    flat_washers = trimesh.util.concatenate([fw_head, fw_nut])
    _apply_mesh_rgba(flat_washers, [215, 222, 232, 255], metallic=0.85, roughness=0.25)

    # 2. ばね座金 (ボルト頭側・平座金の外側、22° スプリット入り)
    sw_origin = head_face + fw_t * n_head
    spring_washer = _make_annulus_mesh(hole_r, sw_od * 0.5, sw_t, sections=24, split_gap_deg=22.0)
    spring_washer.apply_transform(_axis_frame_4x4(sw_origin, n_head))
    _apply_mesh_rgba(spring_washer, [160, 168, 180, 255], metallic=0.8, roughness=0.35)

    # 3. ボルト (六角ボルト または 六角穴付きボルト + シャンク軸)
    head_origin = head_face + (fw_t + sw_t) * n_head
    if str(bolt_head_type or "hex").lower() in ("socket", "cap", "shcs"):
        shcs_od = float(spec.get("shcs_od", d_nom * 1.75))
        shcs_h = float(spec.get("shcs_h", d_nom))
        shcs_s = float(spec.get("shcs_s", d_nom * 0.75))
        shcs_t = float(spec.get("shcs_t", d_nom * 0.5))
        bolt_head = _make_socket_head_mesh(shcs_od * 0.5, shcs_h, shcs_s, shcs_t, sections=24)
        bolt_head.apply_transform(_axis_frame_4x4(head_origin, n_head))
    else:
        bolt_head = trimesh.creation.cylinder(radius=hex_r, height=head_k, sections=6)
        bolt_head.apply_translation([0.0, 0.0, head_k * 0.5])
        bolt_head.apply_transform(_axis_frame_4x4(head_origin, n_head))

    shank_start = head_origin
    shank_end = nut_face + (fw_t + nut_h + max(0.5, float(protrusion_mm))) * n_nut
    shank_vec = shank_end - shank_start
    shank_len = float(np.linalg.norm(shank_vec))
    shank = trimesh.creation.cylinder(radius=d_nom * 0.5, height=max(1.0, shank_len), sections=18)
    shank.apply_translation([0.0, 0.0, max(1.0, shank_len) * 0.5])
    shank.apply_transform(_axis_frame_4x4(shank_start, shank_vec))

    bolt_mesh = trimesh.util.concatenate([bolt_head, shank])
    _apply_mesh_rgba(bolt_mesh, [200, 208, 218, 255], metallic=0.9, roughness=0.2)

    # 4. ロックナット (六角部 + ナイロンインサートカラー部)
    nut_origin = nut_face + fw_t * n_nut
    hex_h = nut_h * 0.68
    collar_h = nut_h - hex_h
    nut_hex = trimesh.creation.cylinder(radius=nut_r, height=hex_h, sections=6)
    nut_hex.apply_translation([0.0, 0.0, hex_h * 0.5])
    nut_hex.apply_transform(_axis_frame_4x4(nut_origin, n_nut))

    nut_collar = trimesh.creation.cylinder(radius=float(spec["nut_s"]) * 0.47, height=collar_h, sections=18)
    nut_collar.apply_translation([0.0, 0.0, hex_h + collar_h * 0.5])
    nut_collar.apply_transform(_axis_frame_4x4(nut_origin, n_nut))

    locknut_mesh = trimesh.util.concatenate([nut_hex, nut_collar])
    _apply_mesh_rgba(locknut_mesh, [175, 192, 215, 255], metallic=0.85, roughness=0.28)

    return {
        "Bolt": bolt_mesh,
        "SpringWasher": spring_washer,
        "FlatWasher": flat_washers,
        "LockNut": locknut_mesh,
    }


def _is_center_wing(wing_type: Any) -> bool:
    return str(wing_type or "").strip() in ("Center", "中央", "center", "Center (中央)")


def _is_left_wing(wing_type: Any) -> bool:
    return str(wing_type or "").strip() in ("Left", "左", "left", "Left (左翼)")


def _resolve_asset_path(raw_path: Any, config_dir: str) -> str:
    s = str(raw_path or "").strip()
    if not s:
        return ""
    if os.path.isabs(s) and os.path.exists(s):
        return s
    for base in (config_dir, PROJECT_ROOT):
        if base:
            cand = os.path.abspath(os.path.join(base, s))
            if os.path.exists(cand):
                return cand
    return os.path.abspath(os.path.join(config_dir or PROJECT_ROOT, s))


def load_wing_config_as_builder_params(filepath: str) -> Dict[str, Any]:
    """
    WingGenerator の単翼設定 JSON（階層形式またはフラット辞書）を
    PySideBatchWindow._get_builder_params() と同等のビルダーパラメータ辞書へ展開する。
    """
    if not filepath or not os.path.exists(filepath):
        raise FileNotFoundError(f"設定ファイルが見つかりません: {filepath}")

    abs_cfg_path = os.path.abspath(filepath)
    cfg_dir = os.path.dirname(abs_cfg_path)

    # 1. default_params.json をベースとして読み込む
    flat_data: Dict[str, Any] = {}
    default_path = os.path.join(PROJECT_ROOT, "default_params.json")
    if os.path.exists(default_path):
        try:
            with open(default_path, "r", encoding="utf-8") as df:
                d_json = json.load(df)
            if isinstance(d_json, dict):
                flat_data.update(d_json)
        except Exception:
            pass

    # 2. 対象 JSON 読み込み・フラット展開
    with open(abs_cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict) and "y_positions" in data and "stringers_data" in data:
        res = dict(flat_data)
        res.update(data)
        for k in ("root_bolt1", "root_bolt2", "tip_bolt1", "tip_bolt2"):
            if k in res and isinstance(res[k], list):
                res[k] = tuple(res[k])
        if "xb_zones" in res and isinstance(res["xb_zones"], list):
            res["xb_zones"] = [tuple(z) if isinstance(z, list) else z for z in res["xb_zones"]]
        if res.get("file1"):
            res["file1"] = _resolve_asset_path(res["file1"], cfg_dir)
        if res.get("file2"):
            res["file2"] = _resolve_asset_path(res["file2"], cfg_dir)
        return res

    loaded_flat: Dict[str, Any] = {}
    if isinstance(data, dict) and any(isinstance(v, dict) for v in data.values()):
        for top_k, top_v in data.items():
            if isinstance(top_v, dict):
                for mid_k, mid_v in top_v.items():
                    if isinstance(mid_v, dict):
                        for k, v in mid_v.items():
                            loaded_flat[k] = v
                    else:
                        loaded_flat[mid_k] = mid_v
            else:
                loaded_flat[top_k] = top_v
    elif isinstance(data, dict):
        loaded_flat = dict(data.get("variables", data))

    flat_data.update(loaded_flat)

    # PySideBatchWindow.load_config 互換フォールバック
    if "rear_spar_dx" in loaded_flat:
        flat_data.setdefault("rear_spar_dx_root", loaded_flat["rear_spar_dx"])
        flat_data.setdefault("rear_spar_dx_tip", loaded_flat["rear_spar_dx"])
    if "rear_spar_dy" in loaded_flat:
        flat_data.setdefault("rear_spar_dy_root", loaded_flat["rear_spar_dy"])
        flat_data.setdefault("rear_spar_dy_tip", loaded_flat["rear_spar_dy"])

    if "spar_hole_dia" in loaded_flat:
        flat_data.setdefault("spar_hole_dia_root", loaded_flat["spar_hole_dia"])
        flat_data.setdefault("spar_hole_dia_tip", loaded_flat["spar_hole_dia"])
    if "spar_hole_dv" in loaded_flat:
        flat_data.setdefault("spar_hole_dv_root", loaded_flat["spar_hole_dv"])
        flat_data.setdefault("spar_hole_dv_tip", loaded_flat["spar_hole_dv"])

    if "plank_stepped_act" not in loaded_flat and "plank_zone_A_start" not in loaded_flat:
        p_st = str(flat_data.get("plank_start", "-10.0"))
        p_en = str(flat_data.get("plank_end", "65.0"))
        p_th = str(flat_data.get("plank_thick", "3.0"))
        flat_data["plank_stepped_act"] = True
        flat_data["plank_zone_A_act"] = True
        flat_data["plank_zone_A_start"] = p_st
        flat_data["plank_zone_A_end"] = p_en
        flat_data["plank_zone_A_thick"] = p_th
        flat_data["plank_zone_A_linear"] = False
        for z_name in ("B", "C", "D", "E"):
            flat_data[f"plank_zone_{z_name}_act"] = False

    for z_name in ("A", "B", "C", "D", "E"):
        if f"plank_zone_{z_name}_type" not in flat_data or not str(flat_data.get(f"plank_zone_{z_name}_type", "")).strip():
            flat_data[f"plank_zone_{z_name}_type"] = "立体切り出し"

    for c_idx in range(1, 5):
        c_key = f"conn{c_idx}_type"
        if c_key in flat_data:
            c_val = str(flat_data[c_key]).strip()
            c_val_l = c_val.lower()
            if c_val_l in ("y", "y-shape", "y_shape"):
                flat_data[c_key] = "Y"
            elif "root-down" in c_val_l or "in-down" in c_val_l or "out-up" in c_val_l:
                flat_data[c_key] = "V(root-down)"
            elif c_val.startswith("V") or "v-shape" in c_val_l:
                flat_data[c_key] = "V(root-up)"

    flat_data.setdefault("rc1_recess", True)
    flat_data.setdefault("rc2_recess", True)
    if not str(flat_data.get("center_rib_mode", "") or "").strip():
        flat_data["center_rib_mode"] = "通常"
    if not str(flat_data.get("mat_plank_sheet", "") or "").strip():
        flat_data["mat_plank_sheet"] = "Ethylene Sheet (White)"
    if "export_plank_sheet" not in flat_data:
        flat_data["export_plank_sheet"] = bool(flat_data.get("export_plank", True))

    def safe_f(v: Any, default: Optional[float] = 0.0) -> Optional[float]:
        try:
            if v is None or str(v).strip() == "":
                return default
            return float(v)
        except Exception:
            return default

    def safe_i(v: Any, default: int = 0) -> int:
        try:
            if v is None or str(v).strip() == "":
                return default
            return int(float(v))
        except Exception:
            return default

    def safe_b(v: Any, default: bool = False) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "1", "yes", "on")
        return bool(v) if v is not None else default

    params: Dict[str, Any] = dict(flat_data)
    params["file1"] = _resolve_asset_path(flat_data.get("file1_path", flat_data.get("file1", "")), cfg_dir)
    params["file2"] = _resolve_asset_path(flat_data.get("file2_path", flat_data.get("file2", "")), cfg_dir)
    params["wing_name"] = str(flat_data.get("wing_name", "") or "").strip()

    float_keys = [
        "joint_length", "wing_span", "rib_interval", "chord_root", "chord_tip",
        "spar_pos_root", "spar_pos_tip", "washout_root", "washout_tip", "washout_exp",
        "base_aoa", "airspeed", "jig_thickness",
        "plank_start", "plank_end", "plank_thick", "plank_part_start", "plank_part_end",
        "te_cut", "te_overlap", "beam_width", "edge_beam_width", "margin_spar",
        "margin_bolt", "margin_outer", "margin_outer_edge", "base_truss_angle",
        "truss_fillet", "min_hole_dia", "xbrace_offset", "rib_thick", "root_rib_thick", "tip_rib_thick", "cr_thick",
        "cr_start", "cr_end", "te_cap_thick", "rc1_start", "rc1_end", "rc1_thick", "rc1_width",
        "rc2_start", "rc2_end", "rc2_thick", "rc2_width", "te_balsa_start",
        "te_balsa_end", "te_balsa_thick", "main_spar_balsa_od", "rear_spar_balsa_od",
        "spar_balsa_thick", "le_interp_range", "le_interp_divisions",
        "te_cap_uf_w", "te_cap_lf_w", "te_cap_ur_w", "te_cap_lr_w",
        "truss_tab_width", "main_spar_support_w", "main_spar_support_h", "main_spar_support_thick",
        "tab_thickness", "outer_tab_width", "outer_tab_interval", "tab_angle_deg",
        "tab_exclusion_stringer", "tab_exclusion_le_te",
        "rear_spar_cutoff_start", "rear_spar_main_conn",
        "bolt_spacer_inner_dia", "bolt_spacer_length",
        "jig_base_chord_offset", "jig_base_height",
        "plank_zone_A_start", "plank_zone_A_end", "plank_zone_A_thick",
        "plank_zone_B_start", "plank_zone_B_end", "plank_zone_B_thick",
        "plank_zone_C_start", "plank_zone_C_end", "plank_zone_C_thick",
        "plank_zone_D_start", "plank_zone_D_end", "plank_zone_D_thick",
        "plank_zone_E_start", "plank_zone_E_end", "plank_zone_E_thick",
        "diag1_y_main", "diag1_y_rear", "diag2_y_main", "diag2_y_rear",
        "spar_hole_dia_root", "spar_hole_dia_tip", "spar_hole_dv_root", "spar_hole_dv_tip",
        "main_spar_weight_g",
    ]
    for k in float_keys:
        if k == "washout_exp":
            params[k] = safe_f(flat_data.get(k), default=1.0) or 1.0
        elif k in ("cr_end",):
            params[k] = safe_f(flat_data.get(k), default=100.0)
        else:
            params[k] = safe_f(flat_data.get(k), default=0.0)

    none_float_keys = [
        "front_spar_dx", "front_spar_dy", "front_spar_dx_root", "front_spar_dy_root",
        "front_spar_dx_tip", "front_spar_dy_tip",
        "front_spar2_dx", "front_spar2_dy", "front_spar2_dx_root", "front_spar2_dy_root",
        "front_spar2_dx_tip", "front_spar2_dy_tip",
        "rear_spar_dx_root", "rear_spar_dy_root",
        "rear_spar_dx_tip", "rear_spar_dy_tip", "rear_spar_dx", "rear_spar_dy",
    ]
    for k in none_float_keys:
        params[k] = safe_f(flat_data.get(k), default=None)

    neg_float_keys = [
        "spar_hole_dia", "spar_hole_dv", "front_spar_dia", "front_spar2_dia",
        "rear_spar_dia", "xbrace_dia", "xbrace_wire_dia",
        "front_spar_inner_dia", "front_spar2_inner_dia", "rear_spar_inner_dia", "main_spar_inner_dia",
    ]
    for k in neg_float_keys:
        params[k] = safe_f(flat_data.get(k), default=-1.0)

    for k in ("truss_front_n", "truss_rear_n"):
        params[k] = safe_i(flat_data.get(k), default=0)

    # 主桁楕円穴 Root / Tip フォールバック (BatchMode と一致)
    if (params.get("spar_hole_dia_root") or 0.0) <= 0:
        params["spar_hole_dia_root"] = params.get("spar_hole_dia", -1.0)
    if (params.get("spar_hole_dia_tip") or 0.0) <= 0:
        params["spar_hole_dia_tip"] = params["spar_hole_dia_root"]
    if (params.get("spar_hole_dv_root") or 0.0) <= 0:
        dv = params.get("spar_hole_dv", -1.0)
        params["spar_hole_dv_root"] = dv if (dv or 0.0) > 0 else params["spar_hole_dia_root"]
    if (params.get("spar_hole_dv_tip") or 0.0) <= 0:
        params["spar_hole_dv_tip"] = params["spar_hole_dv_root"]

    bool_keys = [
        "te_cap_uf_act", "te_cap_lf_act", "te_cap_ur_act", "te_cap_lr_act",
        "rc1_act", "rc1_recess", "rc2_act", "rc2_recess",
        "te_balsa_act", "main_spar_balsa_act", "rear_spar_balsa_act",
        "diag1_active", "diag2_active", "rear_spar_cutoff_act",
        "tabs_active", "le_interp_active",
        "cr_root_in_act", "cr_root_out_act", "cr_tip_in_act", "cr_tip_out_act",
        "cr_root_out_te", "cr_tip_out_te",
        "export_main_spar", "export_front_spar", "export_rear_spar",
        "export_plank", "export_plank_sheet", "export_te",
        "export_connectors", "export_stringers", "export_xbrace_wires", "export_diag_spars",
        "export_carbon_ribs", "export_te_caps", "export_rib_caps",
        "export_te_balsa", "export_spar_balsa", "export_film",
        "export_joint_sleeves", "export_custom_parts",
        "plank_stepped_act",
        "plank_zone_A_act", "plank_zone_A_linear",
        "plank_zone_B_act", "plank_zone_B_linear",
        "plank_zone_C_act", "plank_zone_C_linear",
        "plank_zone_D_act", "plank_zone_D_linear",
        "plank_zone_E_act", "plank_zone_E_linear",
        "js1_act", "js2_act",
    ]
    for k in bool_keys:
        params[k] = safe_b(flat_data.get(k), False)

    wing_type = str(flat_data.get("wing_type", "Right") or "Right")
    center_rib_mode = str(flat_data.get("center_rib_mode", "通常") or "通常")
    params["wing_type"] = wing_type
    params["center_rib_mode"] = center_rib_mode
    params["rib_extrude_align"] = str(flat_data.get("rib_extrude_align", "中心に合わせる") or "中心に合わせる")

    span = float(params.get("wing_span") or 0.0)
    interval = float(params.get("rib_interval") or 0.0)
    params["y_positions"] = RibGeneratorEngine.compute_rib_y_positions(span, interval, wing_type, center_rib_mode)

    # Xブレース
    xb_zones = []
    offset_xb = float(params.get("xbrace_offset") or 0.0)
    for s_k, e_k in (("xb_start_a", "xb_end_a"), ("xb_start_b", "xb_end_b"), ("xb_start_c", "xb_end_c")):
        s_val = safe_f(flat_data.get(s_k), -1.0)
        e_val = safe_f(flat_data.get(e_k), -1.0)
        if s_val is not None and e_val is not None and s_val >= 0 and e_val > s_val:
            xb_zones.append((s_val, e_val, offset_xb))
    params["xb_zones"] = xb_zones

    # コネクタ
    connectors = []
    for idx in range(1, 5):
        y_val = safe_f(flat_data.get(f"conn{idx}_y"), None)
        t_val = str(flat_data.get(f"conn{idx}_type", "") or "").strip()
        if y_val is not None and y_val >= 0 and t_val:
            connectors.append((y_val, t_val))
    params["connectors"] = connectors

    # 斜めコネクタレンジ
    for d_i in (1, 2):
        ym = float(params.get(f"diag{d_i}_y_main") or 0.0)
        yr = float(params.get(f"diag{d_i}_y_rear") or 0.0)
        params[f"diag{d_i}_range"] = (min(ym, yr), max(ym, yr)) if abs(yr - ym) > 1e-5 else (-1, -1)

    # カーボンリブ
    y_pos = params["y_positions"]
    y_cnt = len(y_pos)
    is_center = _is_center_wing(wing_type)
    if is_center and y_cnt > 0:
        has_center_rib = any(abs(y) < 1e-3 for y in y_pos)
        cr_cfgs = []
        if has_center_rib:
            c_idx = int(np.argmin([abs(y) for y in y_pos]))
            cr_cfgs.extend([
                {"loc": "root", "pos": "inner", "idx": c_idx, "act": bool(params["cr_root_in_act"]), "te": True},
                {"loc": "root", "pos": "outer", "idx": c_idx, "act": bool(params["cr_root_out_act"]), "te": bool(params["cr_root_out_te"])},
            ])
        cr_cfgs.extend([
            {"loc": "tip", "pos": "inner", "idx": 0, "act": bool(params["cr_tip_in_act"]), "te": True},
            {"loc": "tip", "pos": "outer", "idx": 0, "act": bool(params["cr_tip_out_act"]), "te": bool(params["cr_tip_out_te"])},
            {"loc": "tip", "pos": "inner", "idx": y_cnt - 1, "act": bool(params["cr_tip_in_act"]), "te": True},
            {"loc": "tip", "pos": "outer", "idx": y_cnt - 1, "act": bool(params["cr_tip_out_act"]), "te": bool(params["cr_tip_out_te"])},
        ])
        params["carbon_rib_configs"] = cr_cfgs
    else:
        params["carbon_rib_configs"] = [
            {"loc": "root", "pos": "inner", "idx": 0, "act": bool(params["cr_root_in_act"]), "te": True},
            {"loc": "root", "pos": "outer", "idx": 0, "act": bool(params["cr_root_out_act"]), "te": bool(params["cr_root_out_te"])},
            {"loc": "tip", "pos": "inner", "idx": max(0, y_cnt - 1), "act": bool(params["cr_tip_in_act"]), "te": True},
            {"loc": "tip", "pos": "outer", "idx": max(0, y_cnt - 1), "act": bool(params["cr_tip_out_act"]), "te": bool(params["cr_tip_out_te"])},
        ]

    # 接合部スリーブ
    joint_sleeves = []
    for idx in (1, 2):
        if params.get(f"js{idx}_act", False):
            joint_sleeves.append({
                "type": str(flat_data.get(f"js{idx}_type", "Foam+Cap") or "Foam+Cap"),
                "start": safe_f(flat_data.get(f"js{idx}_start"), 0.0) or 0.0,
                "end": safe_f(flat_data.get(f"js{idx}_end"), 0.0) or 0.0,
                "out_dia": safe_f(flat_data.get(f"js{idx}_out_dia"), 0.0) or 0.0,
                "t1": safe_f(flat_data.get(f"js{idx}_t1"), 0.0) or 0.0,
                "t2": safe_f(flat_data.get(f"js{idx}_t2"), 0.0) or 0.0,
            })
    params["joint_sleeves"] = joint_sleeves

    # ストリンガー (通常 A..E + 局所 1..6)
    str_data = []
    for name in ("A", "B", "C", "D", "E"):
        act = safe_b(flat_data.get(f"str_{name}_active", False))
        pos_str = str(flat_data.get(f"str_{name}_pos", "") or "").strip()
        if not act or not pos_str:
            continue
        try:
            str_data.append({
                "id": f"str_{name}",
                "pos": float(pos_str),
                "w": safe_f(flat_data.get(f"str_{name}_w"), 5.0) or 5.0,
                "d": safe_f(flat_data.get(f"str_{name}_d"), 4.0) or 4.0,
                "cap_t": max(0.0, safe_f(flat_data.get(f"str_{name}_cap_t"), 0.0) or 0.0),
                "cap_w": max(0.0, safe_f(flat_data.get(f"str_{name}_cap_w"), 0.0) or 0.0),
                "y_start": None,
                "y_end": None,
                "plank_int": safe_b(flat_data.get(f"str_{name}_plank_int", False)),
                "use_dxf": safe_b(flat_data.get(f"str_{name}_use_dxf", False)),
                "dxf_path": _resolve_asset_path(flat_data.get(f"str_{name}_dxf", ""), cfg_dir),
            })
        except Exception:
            pass
    for idx in range(1, 7):
        act = safe_b(flat_data.get(f"lstr_{idx}_active", False))
        pos_str = str(flat_data.get(f"lstr_{idx}_pos", "") or "").strip()
        if not act or not pos_str:
            continue
        try:
            ys_raw = str(flat_data.get(f"lstr_{idx}_y_start", "") or "").strip()
            ye_raw = str(flat_data.get(f"lstr_{idx}_y_end", "") or "").strip()
            str_data.append({
                "id": f"lstr_{idx}",
                "pos": float(pos_str),
                "w": safe_f(flat_data.get(f"lstr_{idx}_w"), 5.0) or 5.0,
                "d": safe_f(flat_data.get(f"lstr_{idx}_d"), 4.0) or 4.0,
                "cap_t": max(0.0, safe_f(flat_data.get(f"lstr_{idx}_cap_t"), 0.0) or 0.0),
                "cap_w": max(0.0, safe_f(flat_data.get(f"lstr_{idx}_cap_w"), 0.0) or 0.0),
                "y_start": float(ys_raw) if ys_raw else None,
                "y_end": float(ye_raw) if ye_raw else None,
                "plank_int": safe_b(flat_data.get(f"lstr_{idx}_plank_int", False)),
                "use_dxf": safe_b(flat_data.get(f"lstr_{idx}_use_dxf", False)),
                "dxf_path": _resolve_asset_path(flat_data.get(f"lstr_{idx}_dxf", ""), cfg_dir),
            })
        except Exception:
            pass
    params["stringers_data"] = str_data

    # 段付きプランクゾーン
    plank_zones = []
    for name in ("A", "B", "C", "D", "E"):
        act = safe_b(flat_data.get(f"plank_zone_{name}_act", False))
        s_val = safe_f(flat_data.get(f"plank_zone_{name}_start"), 0.0) or 0.0
        e_val = safe_f(flat_data.get(f"plank_zone_{name}_end"), 0.0) or 0.0
        th_val = safe_f(flat_data.get(f"plank_zone_{name}_thick"), 2.0) or 2.0
        lin_val = safe_b(flat_data.get(f"plank_zone_{name}_linear", False))
        type_val = str(flat_data.get(f"plank_zone_{name}_type", "立体切り出し") or "立体切り出し")
        if act and e_val > s_val:
            plank_zones.append({
                "name": name,
                "start": s_val,
                "end": e_val,
                "thick": th_val,
                "linear": lin_val,
                "type": type_val,
            })
    plank_zones.sort(key=lambda z: z["start"])
    params["plank_zones"] = plank_zones
    if plank_zones and params.get("plank_stepped_act", False):
        params["plank_start"] = min(z["start"] for z in plank_zones)
        params["plank_end"] = max(z["end"] for z in plank_zones)
        params["plank_thick"] = max(z["thick"] for z in plank_zones)

    # 外部 DXF パーツ
    custom_parts = flat_data.get("custom_dxf_parts", [])
    if isinstance(custom_parts, str):
        try:
            custom_parts = json.loads(custom_parts)
        except Exception:
            custom_parts = []
    if isinstance(custom_parts, list):
        resolved_cp = []
        for cp in custom_parts:
            if isinstance(cp, dict):
                cp_copy = dict(cp)
                if cp_copy.get("dxf_path"):
                    cp_copy["dxf_path"] = _resolve_asset_path(cp_copy["dxf_path"], cfg_dir)
                resolved_cp.append(cp_copy)
        params["custom_dxf_parts"] = resolved_cp
    else:
        params["custom_dxf_parts"] = []

    params["truss_angles_dict"] = {}
    params["root_bolt1"] = (safe_f(flat_data.get("root_bolt1_dx"), None), safe_f(flat_data.get("root_bolt1_dy"), None), safe_f(flat_data.get("root_bolt1_dia"), -1.0))
    params["root_bolt2"] = (safe_f(flat_data.get("root_bolt2_dx"), None), safe_f(flat_data.get("root_bolt2_dy"), None), safe_f(flat_data.get("root_bolt2_dia"), -1.0))
    params["tip_bolt1"] = (safe_f(flat_data.get("tip_bolt1_dx"), None), safe_f(flat_data.get("tip_bolt1_dy"), None), safe_f(flat_data.get("tip_bolt1_dia"), -1.0))
    params["tip_bolt2"] = (safe_f(flat_data.get("tip_bolt2_dx"), None), safe_f(flat_data.get("tip_bolt2_dy"), None), safe_f(flat_data.get("tip_bolt2_dia"), -1.0))

    return params


def _integrate_linear_angle_arc(s: float, length: float, th0_deg: float, th1_deg: float) -> Tuple[float, float, float]:
    """
    弧長 s (0..length) に沿って接線角 θ(u) が th0_deg -> th1_deg へ線形変化する円弧曲線
    （s < 0 または s > length では端点接線方向へ直線延長）の (dy, dz, th_rad) を解析的に返す。
    dY/ds = cos θ(s), dZ/ds = sin θ(s) を満たすため主桁弧長を厳密保存する。
    """
    th0 = float(np.radians(th0_deg))
    th1 = float(np.radians(th1_deg))
    L = max(float(length), 1e-9)

    if abs(th1 - th0) < 1e-7:
        return s * float(np.cos(th0)), s * float(np.sin(th0)), th0

    kappa = (th1 - th0) / L
    if s <= 0.0:
        return s * float(np.cos(th0)), s * float(np.sin(th0)), th0

    s_arc = min(s, L)
    th_s = th0 + kappa * s_arc
    dy_arc = float((np.sin(th_s) - np.sin(th0)) / kappa)
    dz_arc = float((np.cos(th0) - np.cos(th_s)) / kappa)
    if s > L:
        extra = s - L
        dy_arc += extra * float(np.cos(th1))
        dz_arc += extra * float(np.sin(th1))
        return dy_arc, dz_arc, th1
    return dy_arc, dz_arc, th_s


def _eval_curve_points(
    s_arr: np.ndarray,
    length: float,
    th0_deg: float,
    th1_deg: float,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """配列 s_arr に対して _integrate_linear_angle_arc をベクトル評価し (dy, dz, th_rad) を返す。"""
    s_in = np.asarray(s_arr, dtype=float)
    th0 = float(np.radians(th0_deg))
    th1 = float(np.radians(th1_deg))
    L = max(float(length), 1e-9)

    if abs(th1 - th0) < 1e-7:
        dy = s_in * np.cos(th0)
        dz = s_in * np.sin(th0)
        th = np.full_like(s_in, th0, dtype=float)
        return dy, dz, th

    kappa = (th1 - th0) / L
    dy = np.empty_like(s_in, dtype=float)
    dz = np.empty_like(s_in, dtype=float)
    th = np.empty_like(s_in, dtype=float)

    m_neg = s_in <= 0.0
    m_pos = s_in > L
    m_mid = ~(m_neg | m_pos)

    if np.any(m_neg):
        dy[m_neg] = s_in[m_neg] * np.cos(th0)
        dz[m_neg] = s_in[m_neg] * np.sin(th0)
        th[m_neg] = th0

    if np.any(m_mid):
        t_mid = th0 + kappa * s_in[m_mid]
        dy[m_mid] = (np.sin(t_mid) - np.sin(th0)) / kappa
        dz[m_mid] = (np.cos(th0) - np.cos(t_mid)) / kappa
        th[m_mid] = t_mid

    if np.any(m_pos):
        dy_end = (np.sin(th1) - np.sin(th0)) / kappa
        dz_end = (np.cos(th0) - np.cos(th1)) / kappa
        ext = s_in[m_pos] - L
        dy[m_pos] = dy_end + ext * np.cos(th1)
        dz[m_pos] = dz_end + ext * np.sin(th1)
        th[m_pos] = th1

    return dy, dz, th


def curve_transform_points_3d(
    pts: np.ndarray,
    mirror_y: bool,
    side: int,
    span: float,
    th0_deg: float,
    th1_deg: float,
    attach_xyz: Tuple[float, float, float],
    symmetric_center: bool = False,
) -> np.ndarray:
    """
    ローカル点群 (N, 3) に対して [Y鏡映] → 連続/不連続上反角カーブ写像 → 平行移動 を適用する。
    side: +1 (右翼), -1 (左翼), 0 (中央翼)
    """
    arr = np.asarray(pts, dtype=float)
    if arr.ndim == 1:
        arr = arr[None, :]
    x_loc = arr[:, 0].copy()
    y_loc = -arr[:, 1] if mirror_y else arr[:, 1].copy()
    z_loc = arr[:, 2].copy()

    ax, ay, az = float(attach_xyz[0]), float(attach_xyz[1]), float(attach_xyz[2])

    if (abs(th0_deg - th1_deg) < 1e-7 and side != 0) or (side == 0 and not symmetric_center):
        rot_deg = th1_deg if side in (0, 1) else -th1_deg
        th = np.radians(rot_deg)
        c, s = float(np.cos(th)), float(np.sin(th))
        out = np.empty_like(arr, dtype=float)
        out[:, 0] = x_loc + ax
        out[:, 1] = y_loc * c - z_loc * s + ay
        out[:, 2] = y_loc * s + z_loc * c + az
        return out

    out = np.empty_like(arr, dtype=float)
    out[:, 0] = x_loc + ax

    if side == 0:
        half = max(float(span) / 2.0, 1e-9)
        s_abs = np.abs(y_loc)
        dy, dz, th_r = _eval_curve_points(s_abs, half, 0.0, th1_deg)
        sgn = np.where(y_loc >= 0.0, 1.0, -1.0)
        out[:, 1] = sgn * (dy - z_loc * np.sin(th_r)) + ay
        out[:, 2] = dz + z_loc * np.cos(th_r) + az
    elif side == 1:
        dy, dz, th_r = _eval_curve_points(y_loc, span, th0_deg, th1_deg)
        out[:, 1] = dy - z_loc * np.sin(th_r) + ay
        out[:, 2] = dz + z_loc * np.cos(th_r) + az
    else:
        s_left = -y_loc
        dy, dz, th_r = _eval_curve_points(s_left, span, th0_deg, th1_deg)
        out[:, 1] = -dy + z_loc * np.sin(th_r) + ay
        out[:, 2] = dz + z_loc * np.cos(th_r) + az

    return out


def _subdivide_mesh_at_y_planes(mesh, max_dy: float = 200.0):
    """
    三角形の Y 方向スパンが max_dy を超える長尺部品（例: XBraceWire や直管桁）を
    max_dy 間隔（リブ区間程度）の Y 平面で無欠損クリップ分割し、滑らかな曲げ変形を可能にする。
    常に元のメッシュとは独立した新しいコピーを返す。
    """
    if mesh is None:
        return None
    if len(mesh.faces) == 0:
        return mesh.copy()
    verts = np.asarray(mesh.vertices, dtype=float)
    faces = np.asarray(mesh.faces, dtype=np.int64)

    tri_y = verts[faces, 1]
    tri_spans = tri_y.max(axis=1) - tri_y.min(axis=1)
    if float(np.max(tri_spans)) <= max_dy * 1.15:
        return mesh.copy()

    y_min_span = float(tri_y[tri_spans > max_dy * 1.15].min())
    y_max_span = float(tri_y[tri_spans > max_dy * 1.15].max())
    n_steps = int(np.ceil((y_max_span - y_min_span) / max_dy))
    if n_steps <= 1:
        return mesh.copy()
    y_planes = np.linspace(y_min_span, y_max_span, n_steps + 1)[1:-1]
    if len(y_planes) == 0:
        return mesh.copy()

    v_list = verts.tolist()
    f_list = faces.tolist()
    f_origins = list(range(len(f_list)))

    for yc in y_planes:
        new_faces = []
        new_origins = []
        edge_split_cache = {}
        changed = False

        def _get_split_idx(ia: int, ib: int) -> int:
            key = (ia, ib) if ia < ib else (ib, ia)
            cached = edge_split_cache.get(key)
            if cached is not None:
                return cached
            pa = v_list[ia]
            pb = v_list[ib]
            denom = pb[1] - pa[1]
            t = (yc - pa[1]) / denom if abs(denom) > 1e-12 else 0.5
            t = max(0.0, min(1.0, float(t)))
            nv = [
                pa[0] + t * (pb[0] - pa[0]),
                float(yc),
                pa[2] + t * (pb[2] - pa[2]),
            ]
            idx_new = len(v_list)
            v_list.append(nv)
            edge_split_cache[key] = idx_new
            return idx_new

        eps = 1e-5
        for f, orig_i in zip(f_list, f_origins):
            i0, i1, i2 = f[0], f[1], f[2]
            y0, y1, y2 = v_list[i0][1], v_list[i1][1], v_list[i2][1]
            ymin = min(y0, y1, y2)
            ymax = max(y0, y1, y2)
            if not (ymin < yc - eps and ymax > yc + eps):
                new_faces.append(f)
                new_origins.append(orig_i)
                continue

            changed = True
            d0 = y0 - yc
            d1 = y1 - yc
            d2 = y2 - yc
            pos = [d0 > eps, d1 > eps, d2 > eps]
            neg = [d0 < -eps, d1 < -eps, d2 < -eps]
            if sum(pos) == 1 and sum(neg) == 2:
                solo_pos = pos.index(True)
            elif sum(neg) == 1 and sum(pos) == 2:
                solo_pos = neg.index(True)
            else:
                on_p = [abs(d0) <= eps, abs(d1) <= eps, abs(d2) <= eps]
                if sum(on_p) == 1:
                    k_on = on_p.index(True)
                    cyc = [i0, i1, i2]
                    va, vb, vc = cyc[k_on], cyc[(k_on + 1) % 3], cyc[(k_on + 2) % 3]
                    vm = _get_split_idx(vb, vc)
                    new_faces.append([va, vb, vm])
                    new_origins.append(orig_i)
                    new_faces.append([va, vm, vc])
                    new_origins.append(orig_i)
                else:
                    new_faces.append(f)
                    new_origins.append(orig_i)
                continue

            cyc = [i0, i1, i2]
            vs = cyc[solo_pos]
            va = cyc[(solo_pos + 1) % 3]
            vb = cyc[(solo_pos + 2) % 3]
            pa = _get_split_idx(vs, va)
            pb = _get_split_idx(vs, vb)
            new_faces.append([vs, pa, pb])
            new_origins.append(orig_i)
            new_faces.append([pa, va, vb])
            new_origins.append(orig_i)
            new_faces.append([pa, vb, pb])
            new_origins.append(orig_i)

        if changed:
            f_list = new_faces
            f_origins = new_origins

    import trimesh
    new_fc = None
    mat = getattr(mesh.visual, "material", None) if hasattr(mesh, "visual") else None
    try:
        if hasattr(mesh, "visual") and hasattr(mesh.visual, "face_colors"):
            fc_orig = np.asarray(mesh.visual.face_colors)
            if len(fc_orig) == len(faces):
                new_fc = fc_orig[np.asarray(f_origins, dtype=np.int64)]
    except Exception:
        new_fc = None

    out_m = trimesh.Trimesh(
        vertices=np.asarray(v_list, dtype=float),
        faces=np.asarray(f_list, dtype=np.int64),
        face_colors=new_fc,
        process=False,
    )
    if mat is not None:
        try:
            out_m.visual = trimesh.visual.TextureVisuals(material=mat)
        except Exception:
            pass
    return out_m


def curve_transform_mesh_3d(
    mesh,
    mirror_y: bool,
    side: int,
    span: float,
    th0_deg: float,
    th1_deg: float,
    attach_xyz: Tuple[float, float, float],
    symmetric_center: bool = False,
    max_dy: float = 200.0,
):
    """
    trimesh.Trimesh に対して長尺スパン辺の分割（連続曲面時のみ）と
    連続/不連続上反角カーブ写像・鏡映・移動を適用する。
    """
    if mesh is None:
        return None
    is_curved = (abs(th1_deg - th0_deg) > 1e-4) or (side == 0 and symmetric_center and abs(th1_deg) > 1e-4)
    if not is_curved and side != 0:
        rot_deg = th1_deg if side == 1 else -th1_deg
        return transform_mesh_3d(mesh, mirror_y, rot_deg, attach_xyz)

    m = _subdivide_mesh_at_y_planes(mesh, max_dy=max_dy) if is_curved else mesh.copy()
    if mirror_y:
        m.faces = np.fliplr(m.faces)
    m.vertices = curve_transform_points_3d(
        m.vertices,
        mirror_y=mirror_y,
        side=side,
        span=span,
        th0_deg=th0_deg,
        th1_deg=th1_deg,
        attach_xyz=attach_xyz,
        symmetric_center=symmetric_center,
    )
    if hasattr(m, "_cache"):
        m._cache.clear()
    return m


def make_dihedral_transform(rot_x_deg: float, translate_xyz: Tuple[float, float, float]) -> np.ndarray:
    """X軸周り回転(deg) → 平行移動(dx, dy, dz) の 4x4 同次変換行列を返す。"""
    th = np.radians(float(rot_x_deg))
    c, s = float(np.cos(th)), float(np.sin(th))
    tx, ty, tz = float(translate_xyz[0]), float(translate_xyz[1]), float(translate_xyz[2])
    mat = np.eye(4, dtype=float)
    mat[1, 1] = c
    mat[1, 2] = -s
    mat[2, 1] = s
    mat[2, 2] = c
    mat[0, 3] = tx
    mat[1, 3] = ty
    mat[2, 3] = tz
    return mat


def transform_points_3d(pts: np.ndarray, mirror_y: bool, rot_x_deg: float, translate_xyz: Tuple[float, float, float]) -> np.ndarray:
    """(N, 3) 点群に対して [任意: Y反転] → X軸回転 → 平行移動 を適用する。"""
    arr = np.asarray(pts, dtype=float).copy()
    if arr.ndim == 1:
        arr = arr[None, :]
    if mirror_y:
        arr[:, 1] = -arr[:, 1]
    mat = make_dihedral_transform(rot_x_deg, translate_xyz)
    return (arr @ mat[:3, :3].T) + mat[:3, 3]


def transform_mesh_3d(mesh, mirror_y: bool, rot_x_deg: float, translate_xyz: Tuple[float, float, float]):
    """trimesh.Trimesh のコピーに [任意: Y鏡映反転] → X軸回転 → 平行移動 を適用する。"""
    if mesh is None:
        return None
    m = mesh.copy()
    if mirror_y:
        mirror_mat = np.eye(4, dtype=float)
        mirror_mat[1, 1] = -1.0
        # trimesh.apply_transform は det < 0 時に自動で面ワインディングを反転する
        m.apply_transform(mirror_mat)
    mat = make_dihedral_transform(rot_x_deg, translate_xyz)
    m.apply_transform(mat)
    return m


class FullWingAssemblyEngine:
    """
    複数セクション（中央翼 + 第1翼, 第2翼, ...）の設定を連結し、
    各接合部での絶対上反角を考慮した 2D/3D ジオメトリを構築する。
    """

    def __init__(self, rib_engine: Optional[RibGeneratorEngine] = None):
        self.engine = rib_engine if rib_engine is not None else RibGeneratorEngine()

    def build_panel_local_3d(self, params: Dict[str, Any], progress_callback=None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """単一セクションをパネルローカル座標系で 3D 構築する。"""
        builder = Wing3DBuilder(self.engine, params)
        return builder.build_geometry(progress_callback=progress_callback)

    def extract_panel_2d_data(self, p: Dict[str, Any]) -> Dict[str, Any]:
        """
        正面図 (Y-Z) および平面図 (Y-X) 用の軽量ジオメトリデータをパネルローカル 3D 座標で抽出する。
        ローカル座標系: X=弦方向(前縁が負), Y=ローカルスパン(0..span または -span/2..span/2), Z=上下(上向き正)。
        """
        wing_type = p.get("wing_type", "Right")
        is_center = _is_center_wing(wing_type)
        is_left = _is_left_wing(wing_type)
        y_positions = list(p.get("y_positions") or [])
        span = float(p.get("wing_span", 0.0) or 0.0)
        joint_len = 0.0 if is_center else float(p.get("joint_length", 0.0) or 0.0)
        t_rib = float(p.get("rib_thick", 3.0) or 3.0)
        rib_align = p.get("rib_extrude_align", "中心に合わせる")
        te_cut = float(p.get("te_cut", 0.0) or 0.0)

        f1 = p.get("file1", "")
        f2 = p.get("file2", "")
        pts1 = self.engine.load_dat(f1) if f1 and os.path.exists(f1) else []
        pts2 = self.engine.load_dat(f2) if f2 and os.path.exists(f2) else []
        has_airfoils = len(pts1) > 0 and len(pts2) > 0

        if has_airfoils:
            r1 = self.engine.resample_airfoil(pts1, 160)
            r2 = self.engine.resample_airfoil(pts2, 160)

        def _sign_y(y_val: float) -> float:
            if is_center:
                return float(y_val)
            return -float(y_val) if is_left else float(y_val)

        stations = []
        front_dx_r = float(p.get("front_spar_dx_root") if p.get("front_spar_dx_root") is not None else (p.get("front_spar_dx") or 0.0))
        front_dx_t = float(p.get("front_spar_dx_tip") if p.get("front_spar_dx_tip") is not None else (p.get("front_spar_dx") or 0.0))
        front_dy_r = float(p.get("front_spar_dy_root") if p.get("front_spar_dy_root") is not None else (p.get("front_spar_dy") or 0.0))
        front_dy_t = float(p.get("front_spar_dy_tip") if p.get("front_spar_dy_tip") is not None else (p.get("front_spar_dy") or 0.0))

        front2_dx_r = float(p.get("front_spar2_dx_root") if p.get("front_spar2_dx_root") is not None else (p.get("front_spar2_dx") or 0.0))
        front2_dx_t = float(p.get("front_spar2_dx_tip") if p.get("front_spar2_dx_tip") is not None else (p.get("front_spar2_dx") or 0.0))
        front2_dy_r = float(p.get("front_spar2_dy_root") if p.get("front_spar2_dy_root") is not None else (p.get("front_spar2_dy") or 0.0))
        front2_dy_t = float(p.get("front_spar2_dy_tip") if p.get("front_spar2_dy_tip") is not None else (p.get("front_spar2_dy") or 0.0))

        rear_dx_r = float(p.get("rear_spar_dx_root") if p.get("rear_spar_dx_root") is not None else (p.get("rear_spar_dx") or 0.0))
        rear_dx_t = float(p.get("rear_spar_dx_tip") if p.get("rear_spar_dx_tip") is not None else (p.get("rear_spar_dx") or 0.0))
        rear_dy_r = float(p.get("rear_spar_dy_root") if p.get("rear_spar_dy_root") is not None else (p.get("rear_spar_dy") or 0.0))
        rear_dy_t = float(p.get("rear_spar_dy_tip") if p.get("rear_spar_dy_tip") is not None else (p.get("rear_spar_dy") or 0.0))

        s_th = np.radians(-float(p.get("base_aoa", 0.0) or 0.0))
        R_spar = np.array([[np.cos(s_th), -np.sin(s_th)], [np.sin(s_th), np.cos(s_th)]])

        plank_end_pct = float(p.get("plank_end", 0.0) or 0.0)
        if p.get("plank_stepped_act", False) and p.get("plank_zones"):
            resolved_zones = self.engine.resolve_plank_zones(p["plank_zones"], float(p.get("plank_thick", 3.0) or 3.0))
            if resolved_zones:
                plank_end_pct = max(z["end"] for z in resolved_zones)
        te_overlap = float(p.get("te_overlap", 0.0) or 0.0)

        for i, y_loc in enumerate(y_positions):
            chord, spar_pct, washout, blend, _, _ = self.engine.get_local_params(p, y_loc)
            if has_airfoils:
                c_tip_v = float(p.get("chord_tip", chord) or chord)
                w_foil = (blend * c_tip_v) / max(chord, 1.0)
                b_pts = r1 * (1.0 - w_foil) + r2 * w_foil
                scaled = b_pts * chord
                le_idx = int(np.argmin(scaled[:, 0]))
                u_x, u_y = scaled[:le_idx + 1, 0][::-1], scaled[:le_idx + 1, 1][::-1]
                l_x, l_y = scaled[le_idx:, 0], scaled[le_idx:, 1]

                spar_x = chord * (spar_pct / 100.0)
                spar_y = (float(np.interp(spar_x, u_x, u_y)) + float(np.interp(spar_x, l_x, l_y))) / 2.0
                w_th = np.radians(-washout)
                R = np.array([[np.cos(w_th), -np.sin(w_th)], [np.sin(w_th), np.cos(w_th)]])

                scaled_orig = np.vstack((
                    np.column_stack((u_x[::-1], u_y[::-1])),
                    np.column_stack((l_x[1:], l_y[1:])),
                ))
                rot_orig = (scaled_orig - [spar_x, spar_y]).dot(R.T)
                x_le = float(rot_orig[:, 0].min())
                x_te_orig = float(rot_orig[:, 0].max())
                z_min = float(rot_orig[:, 1].min())
                z_max = float(rot_orig[:, 1].max())

                if te_cut > 0:
                    u_pts_rev = np.column_stack((u_x[::-1], u_y[::-1]))
                    dist_u = np.zeros(len(u_pts_rev))
                    dist_u[1:] = np.cumsum(np.linalg.norm(np.diff(u_pts_rev, axis=0), axis=1))
                    cut_u_x = float(np.interp(te_cut, dist_u, u_pts_rev[:, 0]))
                    cut_u_y = float(np.interp(te_cut, dist_u, u_pts_rev[:, 1]))
                    p_cut_rel = (np.array([cut_u_x, cut_u_y]) - [spar_x, spar_y]).dot(R.T)
                    x_te_cut = float(p_cut_rel[0])

                    te_part_len = te_cut + max(0.0, te_overlap)
                    tp_u_x = float(np.interp(te_part_len, dist_u, u_pts_rev[:, 0]))
                    tp_u_y = float(np.interp(te_part_len, dist_u, u_pts_rev[:, 1]))
                    p_tp_rel = (np.array([tp_u_x, tp_u_y]) - [spar_x, spar_y]).dot(R.T)
                    x_te_part_start = float(p_tp_rel[0])
                else:
                    x_te_cut = x_te_orig
                    x_te_part_start = x_te_orig

                if plank_end_pct > 0:
                    p_u_x = chord * (plank_end_pct / 100.0)
                    p_u_y = float(np.interp(p_u_x, u_x, u_y))
                    p_pl_rel = (np.array([p_u_x, p_u_y]) - [spar_x, spar_y]).dot(R.T)
                    x_plank = float(p_pl_rel[0])
                else:
                    x_plank = x_le
            else:
                x_le = -chord * (spar_pct / 100.0)
                x_te_orig = chord * (1.0 - spar_pct / 100.0)
                x_te_cut = max(x_le + 1.0, x_te_orig - te_cut)
                x_te_part_start = max(x_le + 1.0, x_te_orig - (te_cut + max(0.0, te_overlap))) if te_cut > 0 else x_te_orig
                x_plank = x_le + (x_te_orig - x_le) * (plank_end_pct / 100.0) if plank_end_pct > 0 else x_le
                z_min, z_max = -chord * 0.04, chord * 0.08

            t_this = self.engine.get_rib_thickness_at_index(p, i, len(y_positions), y_loc)
            y_s_loc, y_e_loc = self.engine.get_rib_extrude_range(y_loc, i, len(y_positions), t_this, rib_align, wing_type)
            y_3d = _sign_y(y_loc)
            y_3d_s = _sign_y(y_s_loc)
            y_3d_e = _sign_y(y_e_loc)
            dh, dv = self.engine.get_main_spar_dia_at_y(p, y_loc)

            f_rel = np.array([front_dx_r * (1.0 - blend) + front_dx_t * blend, front_dy_r * (1.0 - blend) + front_dy_t * blend]).dot(R_spar.T)
            f2_rel = np.array([front2_dx_r * (1.0 - blend) + front2_dx_t * blend, front2_dy_r * (1.0 - blend) + front2_dy_t * blend]).dot(R_spar.T)
            r_rel = np.array([rear_dx_r * (1.0 - blend) + rear_dx_t * blend, rear_dy_r * (1.0 - blend) + rear_dy_t * blend]).dot(R_spar.T)

            stations.append({
                "y_local": float(y_loc),
                "y_3d": y_3d,
                "y_3d_s": y_3d_s,
                "y_3d_e": y_3d_e,
                "chord": float(chord),
                "x_le": x_le,
                "x_te_orig": x_te_orig,
                "x_te_cut": x_te_cut,
                "x_te_part_start": x_te_part_start,
                "x_plank": x_plank,
                "z_min": z_min,
                "z_max": z_max,
                "dh": float(dh),
                "dv": float(dv),
                "f1_xz": (float(f_rel[0]), float(f_rel[1])),
                "f2_xz": (float(f2_rel[0]), float(f2_rel[1])),
                "r_xz": (float(r_rel[0]), float(r_rel[1])),
            })

        connectors = self.engine.get_effective_connectors(p)
        diag_spars = self.engine.get_effective_diag_spars(p)
        xb_zones = self.engine.get_effective_xb_zones(p)

        return {
            "wing_type": wing_type,
            "is_center": is_center,
            "is_left": is_left,
            "span": span,
            "joint_len": joint_len,
            "stations": stations,
            "main_spar_dia_root": float(self.engine.get_main_spar_dia_at_y(p, 0.0)[0]),
            "main_spar_dv_root": float(self.engine.get_main_spar_dia_at_y(p, 0.0)[1]),
            "main_spar_dia_tip": float(self.engine.get_main_spar_dia_at_y(p, span / 2.0 if is_center else span)[0]),
            "main_spar_dv_tip": float(self.engine.get_main_spar_dia_at_y(p, span / 2.0 if is_center else span)[1]),
            "front_spar_dia": float(p.get("front_spar_dia", -1.0) or -1.0),
            "front_spar2_dia": float(p.get("front_spar2_dia", -1.0) or -1.0),
            "rear_spar_dia": float(p.get("rear_spar_dia", -1.0) or -1.0),
            "xbrace_wire_dia": float(p.get("xbrace_wire_dia", 2.0) or 2.0),
            "rear_spar_cutoff_act": bool(p.get("rear_spar_cutoff_act", False)),
            "rear_spar_cutoff_start": float(p.get("rear_spar_cutoff_start", 500.0) or 500.0),
            "rear_spar_main_conn": float(p.get("rear_spar_main_conn", 800.0) or 800.0),
            "plank_active": bool(plank_end_pct > 0),
            "te_cut": te_cut,
            "te_overlap": te_overlap,
            "connectors": connectors,
            "xb_zones": xb_zones,
            "diag_spars": diag_spars,
            "joint_sleeves": list(p.get("joint_sleeves", [])),
        }

    @staticmethod
    def _resolve_placements(
        sections: List[Dict[str, Any]],
        dihedral_mode: str = "discontinuous",
    ) -> List[Dict[str, Any]]:
        """
        UI上のセクション一覧から、各パネルの配置インスタンスリストを解決する。
        dihedral_mode:
          - 'disabled'      : 全セクション上反角 0° (フラット)
          - 'discontinuous' : パネル毎の直線不連続上反角
          - 'continuous'    : 接合部接線が連続になるなめらかな上反角曲線
        """
        mode_d = str(dihedral_mode or "discontinuous").lower()
        if mode_d not in ("disabled", "discontinuous", "continuous"):
            mode_d = "discontinuous"

        placements: List[Dict[str, Any]] = []
        right_anchor = np.array([0.0, 0.0, 0.0], dtype=float)
        left_anchor = np.array([0.0, 0.0, 0.0], dtype=float)
        right_prev_deg = 0.0
        left_prev_deg = 0.0

        for idx, sec in enumerate(sections):
            p = sec.get("params")
            if not p:
                continue
            span = float(p.get("wing_span", 0.0) or 0.0)
            if span <= 0:
                continue

            kind = sec.get("kind", "wing")
            raw_dihedral = float(sec.get("dihedral_deg", 0.0) or 0.0)
            dihedral = 0.0 if mode_d == "disabled" else raw_dihedral
            wt = p.get("wing_type", "Right")
            src_is_center = _is_center_wing(wt)
            src_is_left = _is_left_wing(wt)

            if kind == "center" or src_is_center:
                half = span / 2.0
                attach = np.array([0.0, 0.0, 0.0], dtype=float)
                if mode_d == "continuous":
                    dy_h, dz_h, _ = _integrate_linear_angle_arc(half, half, 0.0, dihedral)
                    th0_c = 0.0
                else:
                    th_rad = np.radians(dihedral)
                    dy_h, dz_h = half * float(np.cos(th_rad)), half * float(np.sin(th_rad))
                    th0_c = dihedral
                right_tip = np.array([0.0, dy_h, dz_h], dtype=float)
                # Center wing in continuous mode is symmetric V/curved (+/- dihedral),
                # while discontinuous tilted whole center rotates rigidly unless flat
                left_z = dz_h if mode_d == "continuous" else -dz_h
                left_tip = np.array([0.0, -dy_h, left_z], dtype=float)
                placements.append({
                    "panel_id": f"C{idx}",
                    "label": sec.get("name", "中央翼"),
                    "section_idx": idx,
                    "side": 0,
                    "mirror_y": False,
                    "rot_x_deg": dihedral,
                    "dihedral_deg": dihedral,
                    "dihedral_start_deg": th0_c,
                    "dihedral_mode": mode_d,
                    "span": span,
                    "attach_xyz": tuple(attach.tolist()),
                    "tip_right_xyz": tuple(right_tip.tolist()),
                    "tip_left_xyz": tuple(left_tip.tolist()),
                    "params": p,
                })
                right_anchor = right_tip
                left_anchor = left_tip
                right_prev_deg = dihedral
                left_prev_deg = -dihedral if mode_d == "discontinuous" else dihedral
                continue

            mode = sec.get("mode", "both")  # 'both', 'right', 'left'
            sides = [1, -1] if mode == "both" else ([1] if mode == "right" else [-1])

            for side in sides:
                if side == 1:
                    attach = right_anchor.copy()
                    th_start = right_prev_deg if mode_d == "continuous" else dihedral
                    dy, dz, _ = _integrate_linear_angle_arc(span, span, th_start, dihedral)
                    tip = attach + np.array([0.0, dy, dz], dtype=float)
                    mirror_y = src_is_left
                    rot_deg = +dihedral
                    suffix = f"R{idx}"
                    right_anchor = tip
                    right_prev_deg = dihedral
                else:
                    attach = left_anchor.copy()
                    th_start = left_prev_deg if mode_d == "continuous" else dihedral
                    dy, dz, _ = _integrate_linear_angle_arc(span, span, th_start, dihedral)
                    tip = attach + np.array([0.0, -dy, dz], dtype=float)
                    mirror_y = not src_is_left
                    rot_deg = -dihedral
                    suffix = f"L{idx}"
                    left_anchor = tip
                    left_prev_deg = dihedral

                placements.append({
                    "panel_id": suffix,
                    "label": f"{sec.get('name', f'Wing{idx}')} ({'R' if side == 1 else 'L'})",
                    "section_idx": idx,
                    "side": side,
                    "mirror_y": mirror_y,
                    "rot_x_deg": rot_deg,
                    "dihedral_deg": dihedral,
                    "dihedral_start_deg": th_start,
                    "dihedral_mode": mode_d,
                    "span": span,
                    "attach_xyz": tuple(attach.tolist()),
                    "tip_xyz": tuple(tip.tolist()),
                    "params": p,
                })

        return placements

    def assemble_2d_views(
        self,
        sections: List[Dict[str, Any]],
        local_2d_cache: Dict[str, Dict[str, Any]],
        dihedral_mode: str = "discontinuous",
    ) -> Dict[str, Any]:
        """
        正面図 (Y-Z) と平面図 (Y-X) 用のプリミティブ（ポリゴン・ポリライン・マーカー）と
        接合部サマリー情報を構築して返す。
        """
        placements = self._resolve_placements(sections, dihedral_mode=dihedral_mode)
        front_polys, front_lines, front_markers = [], [], []
        top_polys, top_lines, top_markers = [], [], []
        joints_info: List[Dict[str, Any]] = []

        for pl in placements:
            sec_key = sections[pl["section_idx"]]["cache_key"]
            d2 = local_2d_cache.get(sec_key)
            if not d2 or not d2["stations"]:
                continue

            sts = d2["stations"]
            mirror_y = pl["mirror_y"]
            side = pl["side"]
            span = pl["span"]
            th0_deg = pl["dihedral_start_deg"]
            th1_deg = pl["dihedral_deg"]
            sym_center = (pl["dihedral_mode"] == "continuous")
            att = pl["attach_xyz"]

            def tx_pts(arr_3d):
                return curve_transform_points_3d(
                    arr_3d,
                    mirror_y=mirror_y,
                    side=side,
                    span=span,
                    th0_deg=th0_deg,
                    th1_deg=th1_deg,
                    attach_xyz=att,
                    symmetric_center=sym_center,
                )

            # 1. Rib polygons & boxes
            rib_le_3d, rib_te_orig_3d, rib_te_cut_3d, rib_te_part_3d, rib_plank_3d = [], [], [], [], []
            ms_top_3d, ms_bot_3d, ms_c_3d = [], [], []
            up_3d, lo_3d = [], []
            rs_top_3d, rs_bot_3d, rs_c_3d = [], [], []
            f1_c_3d, f2_c_3d = [], []

            for st in sts:
                y0 = st["y_3d"]
                ys, ye = st["y_3d_s"], st["y_3d_e"]
                x_le = st["x_le"]
                x_teo = st["x_te_orig"]
                x_tec = st["x_te_cut"]
                x_plk = st["x_plank"]
                z0, z1 = st["z_min"], st["z_max"]

                # Front (Y-Z) rib box & Top (Y-X) rib box
                rib_corner_3d = tx_pts([
                    [x_tec, ys, z0],
                    [x_tec, ye, z0],
                    [x_le, ye, z1],
                    [x_le, ys, z1],
                ])
                front_polys.append({
                    "pts": [(float(pt[1]), float(pt[2])) for pt in rib_corner_3d],
                    "fill": "#334155", "border": "#64748b", "width": 0.9, "alpha": 0.65,
                    "label": "Ribs (リブ)",
                })
                rib_top_3d = tx_pts([
                    [x_tec, ys, 0.0],
                    [x_tec, ye, 0.0],
                    [x_le, ye, 0.0],
                    [x_le, ys, 0.0],
                ])
                top_polys.append({
                    "pts": [(float(pt[1]), float(-pt[0])) for pt in rib_top_3d],
                    "fill": "#334155", "border": "#64748b", "width": 0.9, "alpha": 0.65,
                    "label": "Ribs (リブ)",
                })

                p_le = tx_pts([[x_le, y0, 0.0]])[0]
                p_teo = tx_pts([[x_teo, y0, 0.0]])[0]
                p_tec = tx_pts([[x_tec, y0, 0.0]])[0]
                p_tep = tx_pts([[st.get("x_te_part_start", x_tec), y0, 0.0]])[0]
                p_plk = tx_pts([[x_plk, y0, 0.0]])[0]
                rib_le_3d.append(p_le)
                rib_te_orig_3d.append(p_teo)
                rib_te_cut_3d.append(p_tec)
                rib_te_part_3d.append(p_tep)
                rib_plank_3d.append(p_plk)

                p_up = tx_pts([[0.0, y0, z1]])[0]
                p_lo = tx_pts([[0.0, y0, z0]])[0]
                up_3d.append(p_up)
                lo_3d.append(p_lo)

                dh, dv = st["dh"], st["dv"]
                p_ms_c = tx_pts([[0.0, y0, 0.0]])[0]
                p_ms_t = tx_pts([[0.0, y0, dv / 2.0]])[0]
                p_ms_b = tx_pts([[0.0, y0, -dv / 2.0]])[0]
                ms_c_3d.append((p_ms_c, dh))
                ms_top_3d.append(p_ms_t)
                ms_bot_3d.append(p_ms_b)

                fx, fz = st["f1_xz"]
                f1_c_3d.append(tx_pts([[fx, y0, fz]])[0])
                f2x, f2z = st["f2_xz"]
                f2_c_3d.append(tx_pts([[f2x, y0, f2z]])[0])
                rx, rz = st["r_xz"]
                rs_c_3d.append(tx_pts([[rx, y0, rz]])[0])

            # 2. Front View (Y vs Z): Wing envelope, Plank/Rib upper-lower, Spars
            if len(up_3d) >= 2:
                env_front = [(float(p[1]), float(p[2])) for p in up_3d] + [(float(p[1]), float(p[2])) for p in reversed(lo_3d)]
                front_polys.append({
                    "pts": env_front,
                    "fill": "#38bdf8", "border": "#38bdf8", "width": 1.6, "alpha": 0.14,
                    "label": "Wing Envelope (翼断面外形)",
                })
                front_lines.append({
                    "pts": [(float(p[1]), float(p[2])) for p in up_3d],
                    "color": "#38bdf8", "width": 1.8, "style": "solid", "label": "Upper / Lower Profile",
                })
                front_lines.append({
                    "pts": [(float(p[1]), float(p[2])) for p in lo_3d],
                    "color": "#06b6d4", "width": 1.6, "style": "solid", "label": "Upper / Lower Profile",
                })

            # Main spar front view (including joint stub -joint_len -> 0)
            j_len = float(d2.get("joint_len", 0.0) or 0.0)
            if not d2["is_center"] and j_len > 0:
                y_j_local = j_len if d2["is_left"] else -j_len
                dv_r = float(d2.get("main_spar_dv_root", sts[0]["dv"]))
                dh_r = float(d2.get("main_spar_dia_root", sts[0]["dh"]))
                p_jc = tx_pts([[0.0, y_j_local, 0.0]])[0]
                p_jt = tx_pts([[0.0, y_j_local, dv_r / 2.0]])[0]
                p_jb = tx_pts([[0.0, y_j_local, -dv_r / 2.0]])[0]
                ms_c_f = [p_jc] + [c for c, _ in ms_c_3d]
                ms_t_f = [p_jt] + ms_top_3d
                ms_b_f = [p_jb] + ms_bot_3d
                # For top view main spar also extend stub
                ms_top_poly_pts = (
                    [(float(p_jc[1]), float(-p_jc[0] + dh_r / 2.0))]
                    + [(float(c[1]), float(-c[0] + dh / 2.0)) for c, dh in ms_c_3d]
                    + [(float(c[1]), float(-c[0] - dh / 2.0)) for c, dh in reversed(ms_c_3d)]
                    + [(float(p_jc[1]), float(-p_jc[0] - dh_r / 2.0))]
                )
                ms_c_top = [p_jc] + [c for c, _ in ms_c_3d]
            else:
                ms_c_f = [c for c, _ in ms_c_3d]
                ms_t_f = ms_top_3d
                ms_b_f = ms_bot_3d
                ms_top_poly_pts = (
                    [(float(c[1]), float(-c[0] + dh / 2.0)) for c, dh in ms_c_3d]
                    + [(float(c[1]), float(-c[0] - dh / 2.0)) for c, dh in reversed(ms_c_3d)]
                )
                ms_c_top = ms_c_f

            if len(ms_c_f) >= 2:
                ms_f_poly = [(float(p[1]), float(p[2])) for p in ms_t_f] + [(float(p[1]), float(p[2])) for p in reversed(ms_b_f)]
                front_polys.append({
                    "pts": ms_f_poly,
                    "fill": "#f59e0b", "border": "#f59e0b", "width": 1.5, "alpha": 0.28,
                    "label": "Main Spar (主桁)",
                })
                front_lines.append({
                    "pts": [(float(p[1]), float(p[2])) for p in ms_c_f],
                    "color": "#f59e0b", "width": 1.3, "style": "dash", "label": "Main Spar Centerline",
                })
                top_polys.append({
                    "pts": ms_top_poly_pts,
                    "fill": "#f59e0b", "border": "#f59e0b", "width": 1.4, "alpha": 0.22,
                    "label": "Main Spar (主桁)",
                })
                top_lines.append({
                    "pts": [(float(p[1]), float(-p[0])) for p in ms_c_top],
                    "color": "#f59e0b", "width": 1.1, "style": "dash", "label": "Main Spar Centerline",
                })

            # Rear spar (handling cutoff if enabled)
            d_r = d2["rear_spar_dia"]
            cutoff = d2["rear_spar_cutoff_act"]
            y_co = d2["rear_spar_cutoff_start"]
            y_cn = d2["rear_spar_main_conn"]

            # Build sorted abs-Y interpolation arrays for rear spar (x, z) and main spar horizontal dia (dh)
            st_pairs = sorted(
                [(abs(st["y_local"]), st["r_xz"][0], st["r_xz"][1], st["dh"]) for st in sts],
                key=lambda item: item[0],
            )
            y_abs_arr = np.array([item[0] for item in st_pairs], dtype=float)
            rx_arr = np.array([item[1] for item in st_pairs], dtype=float)
            rz_arr = np.array([item[2] for item in st_pairs], dtype=float)
            dh_arr = np.array([item[3] for item in st_pairs], dtype=float)

            def _interp_rear_xz(y_abs: float):
                return (
                    float(np.interp(abs(y_abs), y_abs_arr, rx_arr)),
                    float(np.interp(abs(y_abs), y_abs_arr, rz_arr)),
                )

            def _interp_main_r(y_abs: float) -> float:
                return float(np.interp(abs(y_abs), y_abs_arr, dh_arr)) / 2.0

            r_rear_val = (d_r / 2.0) if d_r > 0 else 0.0
            sign_list = [1.0, -1.0] if d2["is_center"] else ([-1.0] if d2["is_left"] else [1.0])

            rs_pts_3d = []
            if d_r > 0 and len(sts) >= 2:
                if cutoff and y_co < y_cn:
                    rs_pts_3d = [p for st, p in zip(sts, rs_c_3d) if abs(st["y_local"]) <= y_co]
                else:
                    rs_pts_3d = rs_c_3d
                if len(rs_pts_3d) >= 2:
                    front_lines.append({
                        "pts": [(float(p[1]), float(p[2])) for p in rs_pts_3d],
                        "color": "#ef4444", "width": 1.5, "style": "solid", "label": "Rear Spar (後桁)",
                    })
                    top_polys.append({
                        "pts": [(float(p[1]), float(-p[0] + d_r / 2.0)) for p in rs_pts_3d] + [(float(p[1]), float(-p[0] - d_r / 2.0)) for p in reversed(rs_pts_3d)],
                        "fill": "#ef4444", "border": "#ef4444", "width": 1.2, "alpha": 0.22, "label": "Rear Spar (後桁)",
                    })

            # 主桁・リアスパ 2D トリム用ポリゴン（3D の blender_difference と同等の表面トリムを適用）
            y_sgn_local = -1.0 if d2["is_left"] else 1.0
            _panel_trim_poly = None
            _ShpPoly = _ShpLine = None
            try:
                from shapely.geometry import Polygon as _ShpPoly, LineString as _ShpLine
                from shapely.ops import unary_union as _shp_union
                _trim_parts = []
                if len(ms_c_3d) >= 2:
                    _ms_top = [(float(p[1]), float(-p[0] + st["dh"] / 2.0)) for st, p in zip(sts, ms_c_3d)]
                    _ms_bot = [(float(p[1]), float(-p[0] - st["dh"] / 2.0)) for st, p in zip(sts, ms_c_3d)]
                    _trim_parts.append(_ShpPoly(_ms_top + _ms_bot[::-1]).buffer(0))
                if d_r > 0 and len(rs_pts_3d) >= 2:
                    _rs_top = [(float(p[1]), float(-p[0] + d_r / 2.0)) for p in rs_pts_3d]
                    _rs_bot = [(float(p[1]), float(-p[0] - d_r / 2.0)) for p in rs_pts_3d]
                    _trim_parts.append(_ShpPoly(_rs_top + _rs_bot[::-1]).buffer(0))
                if _trim_parts:
                    _panel_trim_poly = _shp_union(_trim_parts).buffer(0)
            except Exception:
                _panel_trim_poly = None

            def _add_trimmed_top_pipe(p_s, p_e, p_s_ext, p_e_ext, half_w, fill_c, border_c, alpha_v, label_txt):
                v_ext = p_e_ext - p_s_ext
                L_ext = float(np.linalg.norm(v_ext))
                if L_ext <= 1e-3:
                    return
                n_ext = np.array([-v_ext[1], v_ext[0]]) / L_ext * half_w
                pipe_box_2d = [(p_s_ext - n_ext).tolist(), (p_e_ext - n_ext).tolist(), (p_e_ext + n_ext).tolist(), (p_s_ext + n_ext).tolist()]
                poly_added = False
                if _panel_trim_poly is not None and _ShpPoly is not None:
                    try:
                        _dp = _ShpPoly(pipe_box_2d).buffer(0).difference(_panel_trim_poly).buffer(0)
                        _geoms = list(_dp.geoms) if getattr(_dp, "geom_type", "") == "MultiPolygon" else ([_dp] if getattr(_dp, "geom_type", "") == "Polygon" else [])
                        for _g in _geoms:
                            if not _g.is_empty and _g.area > 1e-2:
                                top_polys.append({
                                    "pts": list(_g.exterior.coords),
                                    "fill": fill_c, "border": border_c, "width": 1.4, "alpha": alpha_v,
                                    "label": label_txt,
                                })
                                poly_added = True
                        _cl = _ShpLine([p_s_ext.tolist(), p_e_ext.tolist()]).difference(_panel_trim_poly)
                        _cl_geoms = list(_cl.geoms) if getattr(_cl, "geom_type", "") == "MultiLineString" else ([_cl] if getattr(_cl, "geom_type", "") == "LineString" else [])
                        for _lg in _cl_geoms:
                            if not _lg.is_empty and len(_lg.coords) >= 2:
                                top_lines.append({
                                    "pts": list(_lg.coords),
                                    "color": fill_c, "width": 1.0, "style": "dash",
                                    "label": label_txt,
                                })
                    except Exception:
                        poly_added = False
                if not poly_added:
                    v_raw = p_e - p_s
                    L_raw = float(np.linalg.norm(v_raw))
                    if L_raw > 1e-3:
                        n_raw = np.array([-v_raw[1], v_raw[0]]) / L_raw * half_w
                        raw_box = [(p_s - n_raw).tolist(), (p_e - n_raw).tolist(), (p_e + n_raw).tolist(), (p_s + n_raw).tolist()]
                        top_polys.append({
                            "pts": raw_box,
                            "fill": fill_c, "border": border_c, "width": 1.4, "alpha": alpha_v,
                            "label": label_txt,
                        })
                        top_lines.append({
                            "pts": [p_s.tolist(), p_e.tolist()],
                            "color": fill_c, "width": 1.0, "style": "dash",
                            "label": label_txt,
                        })

            # Cutoff diagonal connector (主桁表面 p_cn_3d を接続基準点とし、桁表面でトリム)
            if d_r > 0 and len(sts) >= 2 and cutoff and y_co < y_cn:
                rx_co, rz_co = _interp_rear_xz(y_co)
                rm_cn = _interp_main_r(y_cn)
                norm_co = float(np.hypot(rx_co, rz_co))
                ux_cn = (rx_co / norm_co) if norm_co > 1e-6 else 1.0
                uz_cn = (rz_co / norm_co) if norm_co > 1e-6 else 0.0
                for sgn in sign_list:
                    p_co_3d = np.array([rx_co, sgn * y_co, rz_co], dtype=float)
                    p_cn_3d = np.array([ux_cn * rm_cn, sgn * y_cn, uz_cn * rm_cn], dtype=float)
                    v_3d = p_cn_3d - p_co_3d
                    L_3d = float(np.linalg.norm(v_3d))
                    if L_3d > 1e-3:
                        u_3d = v_3d / L_3d
                        p_s0_3d = (p_co_3d + u_3d * r_rear_val) if len(rs_pts_3d) >= 2 else p_co_3d
                        p1_3d = tx_pts([p_s0_3d.tolist()])[0]
                        p2_3d = tx_pts([p_cn_3d.tolist()])[0]
                        p1_2d = np.array([float(p1_3d[1]), float(-p1_3d[0])])
                        p2_2d = np.array([float(p2_3d[1]), float(-p2_3d[0])])
                        v_dc = p2_2d - p1_2d
                        L_dc = float(np.linalg.norm(v_dc))
                        if L_dc > 1e-3:
                            u_dc = v_dc / L_dc
                            ext_cn = min(rm_cn * 0.9, r_rear_val * 2.5)
                            _add_trimmed_top_pipe(
                                p1_2d, p2_2d, p1_2d, p2_2d + u_dc * ext_cn,
                                d_r / 2.0, "#f97316", "#ea580c", 0.28, "Diag Connector (斜めリアスパコネクタ)",
                            )

            def _interp_eff_rear_xz(y_loc_val: float):
                if cutoff and y_co < y_cn and abs(y_loc_val) > y_co:
                    rx_c, rz_c = _interp_rear_xz(y_co)
                    rm_cn_v = _interp_main_r(y_cn)
                    n_c = float(np.hypot(rx_c, rz_c))
                    x_cn_v = (rx_c / n_c * rm_cn_v) if n_c > 1e-6 else rm_cn_v
                    z_cn_v = (rz_c / n_c * rm_cn_v) if n_c > 1e-6 else 0.0
                    t_c = max(0.0, min(1.0, (abs(y_loc_val) - y_co) / (y_cn - y_co)))
                    return rx_c * (1.0 - t_c) + x_cn_v * t_c, rz_c * (1.0 - t_c) + z_cn_v * t_c
                return _interp_rear_xz(y_loc_val)

            # Diag Spars 1 & 2 (主桁表面基準＋リアスパ側中心線一致＋表面トリム)
            pipe_w = d_r if d_r > 0 else 13.4
            r_diag_val = pipe_w / 2.0
            for d_item in d2.get("diag_spars", []):
                if len(d_item) == 3:
                    _, ym_d, yr_d = d_item
                else:
                    ym_d, yr_d = d_item
                rx_d, rz_d = _interp_eff_rear_xz(yr_d)
                rm_d = _interp_main_r(ym_d)
                p_m_3d = np.array([0.0, y_sgn_local * ym_d, 0.0], dtype=float)
                p_r_3d = np.array([rx_d, y_sgn_local * yr_d, rz_d], dtype=float)
                vec_xz = np.array([p_r_3d[0] - p_m_3d[0], 0.0, p_r_3d[2] - p_m_3d[2]], dtype=float)
                dist_xz = float(np.linalg.norm(vec_xz))
                if dist_xz <= 1e-5:
                    continue
                u_xz = vec_xz / dist_xz
                p_st_3d = p_m_3d + u_xz * rm_d
                p_en_3d = p_r_3d - u_xz * (r_rear_val - r_diag_val)
                pm_3d = tx_pts([p_st_3d.tolist()])[0]
                pr_3d = tx_pts([p_en_3d.tolist()])[0]
                pm_2d = np.array([float(pm_3d[1]), float(-pm_3d[0])])
                pr_2d = np.array([float(pr_3d[1]), float(-pr_3d[0])])
                vd = pr_2d - pm_2d
                Ld = float(np.linalg.norm(vd))
                if Ld > 1e-3:
                    ud = vd / Ld
                    ext_d = min(rm_d * 0.9, r_diag_val * 2.5)
                    _add_trimmed_top_pipe(
                        pm_2d, pr_2d, pm_2d - ud * ext_d, pr_2d,
                        r_diag_val, "#8b5cf6", "#7c3aed", 0.35, "Diag Spar (斜めコネクタ)",
                    )

            # Connectors 1-4 (3D _generate_connector_meshes と同一の中央翼ミラー展開＋表面接続)
            r_conn = (d_r if d_r > 0 else 13.4) / 2.0
            for c_item in d2.get("connectors", []):
                if len(c_item) == 3:
                    y_c_val, conn_type, is_neg_side = c_item
                else:
                    y_c_val, conn_type = c_item
                    is_neg_side = float(y_c_val) < 0.0
                if str(conn_type or "").startswith("V"):
                    sub_ys = [y_c_val + r_conn, y_c_val - r_conn] if is_neg_side else [y_c_val - r_conn, y_c_val + r_conn]
                else:
                    sub_ys = [y_c_val]
                for sub_y in sub_ys:
                    rx_c, rz_c = _interp_eff_rear_xz(sub_y)
                    sgn_c = 1.0 if rx_c >= 0 else -1.0
                    rm_c = _interp_main_r(sub_y)
                    x_ms_c = sgn_c * rm_c
                    x_rs_c = rx_c - sgn_c * r_rear_val
                    y_c3 = y_sgn_local * sub_y
                    c_quad_3d = tx_pts([
                        [x_rs_c, y_c3 - r_conn, rz_c],
                        [x_rs_c, y_c3 + r_conn, rz_c],
                        [x_ms_c, y_c3 + r_conn, 0.0],
                        [x_ms_c, y_c3 - r_conn, 0.0],
                    ])
                    top_polys.append({
                        "pts": [(float(pt[1]), float(-pt[0])) for pt in c_quad_3d],
                        "fill": "#06b6d4", "border": "#0891b2", "width": 1.2, "alpha": 0.35,
                        "label": "Connector (コネクタ)",
                    })
                    c_cl_3d = tx_pts([[x_rs_c, y_c3, rz_c], [x_ms_c, y_c3, 0.0]])
                    top_lines.append({
                        "pts": [(float(pt[1]), float(-pt[0])) for pt in c_cl_3d],
                        "color": "#0891b2", "width": 1.0, "style": "dash",
                        "label": "Connector (コネクタ)",
                    })

            # X-Braces (3D _generate_xbrace_meshes と同一ロジック＆中央翼ミラー展開)
            wire_r_xb = float(d2.get("xbrace_wire_dia", 2.0) or 2.0) / 2.0
            for y_sv, y_ev, off_v in d2.get("xb_zones", []):
                rx_s, rz_s = _interp_eff_rear_xz(y_sv)
                rx_e, rz_e = _interp_eff_rear_xz(y_ev)
                y_ms = y_sv - off_v
                y_me = y_ev + off_v
                rm_s = _interp_main_r(y_ms)
                rm_e = _interp_main_r(y_me)
                p_ms_3d = np.array([0.0, y_sgn_local * y_ms, 0.0], dtype=float)
                p_me_3d = np.array([0.0, y_sgn_local * y_me, 0.0], dtype=float)
                p_rs_3d = np.array([rx_s, y_sgn_local * y_sv, rz_s], dtype=float)
                p_re_3d = np.array([rx_e, y_sgn_local * y_ev, rz_e], dtype=float)
                vs = p_rs_3d - p_ms_3d
                ve = p_re_3d - p_me_3d
                us = vs / np.linalg.norm(vs) if np.linalg.norm(vs) > 1e-6 else np.array([1.0, 0.0, 0.0])
                ue = ve / np.linalg.norm(ve) if np.linalg.norm(ve) > 1e-6 else np.array([1.0, 0.0, 0.0])
                pm1 = tx_pts([(p_ms_3d + us * (rm_s + wire_r_xb)).tolist()])[0]
                pc1 = tx_pts([(p_re_3d - ue * (r_rear_val + wire_r_xb * 2.0)).tolist()])[0]
                pc2 = tx_pts([(p_rs_3d - us * (r_rear_val + wire_r_xb * 2.0)).tolist()])[0]
                pm2 = tx_pts([(p_me_3d + ue * (rm_e + wire_r_xb)).tolist()])[0]
                top_lines.append({
                    "pts": [(float(pm1[1]), float(-pm1[0])), (float(pc1[1]), float(-pc1[0]))],
                    "color": "#fbbf24", "width": 1.5, "style": "solid",
                    "label": "X-Brace (Xブレース)",
                })
                top_lines.append({
                    "pts": [(float(pc2[1]), float(-pc2[0])), (float(pm2[1]), float(-pm2[0]))],
                    "color": "#fbbf24", "width": 1.5, "style": "solid",
                    "label": "X-Brace (Xブレース)",
                })

            # Align spars 1 & 2
            d_f1 = d2["front_spar_dia"]
            if d_f1 > 0 and len(f1_c_3d) >= 2:
                front_lines.append({
                    "pts": [(float(p[1]), float(p[2])) for p in f1_c_3d],
                    "color": "#10b981", "width": 1.2, "style": "dash", "label": "Align Spar 1",
                })
                top_polys.append({
                    "pts": [(float(p[1]), float(-p[0] + d_f1 / 2.0)) for p in f1_c_3d] + [(float(p[1]), float(-p[0] - d_f1 / 2.0)) for p in reversed(f1_c_3d)],
                    "fill": "#10b981", "border": "#10b981", "width": 1.2, "alpha": 0.18, "label": "Align Spar 1",
                })
            d_f2 = d2["front_spar2_dia"]
            if d_f2 > 0 and len(f2_c_3d) >= 2:
                front_lines.append({
                    "pts": [(float(p[1]), float(p[2])) for p in f2_c_3d],
                    "color": "#22d3ee", "width": 1.2, "style": "dash", "label": "Align Spar 2",
                })
                top_polys.append({
                    "pts": [(float(p[1]), float(-p[0] + d_f2 / 2.0)) for p in f2_c_3d] + [(float(p[1]), float(-p[0] - d_f2 / 2.0)) for p in reversed(f2_c_3d)],
                    "fill": "#22d3ee", "border": "#06b6d4", "width": 1.2, "alpha": 0.18, "label": "Align Spar 2",
                })

            # Top View: Wing planform envelope (LE, TE, TE Part, Plank, Borders)
            if len(rib_le_3d) >= 2:
                if d2["te_cut"] > 0 and len(rib_te_part_3d) >= 2:
                    te_part_top = (
                        [(float(p[1]), float(-p[0])) for p in rib_te_part_3d]
                        + [(float(p[1]), float(-p[0])) for p in reversed(rib_te_orig_3d)]
                    )
                    top_polys.append({
                        "pts": te_part_top,
                        "fill": "#14b8a6", "border": "#0d9488", "width": 1.2, "alpha": 0.28,
                        "label": "TE Part (後縁材)",
                    })
                    if float(d2.get("te_overlap", 0.0) or 0.0) > 0:
                        top_lines.append({
                            "pts": [(float(p[1]), float(-p[0])) for p in rib_te_part_3d],
                            "color": "#0d9488", "width": 1.1, "style": "dash",
                            "label": "TE Part (後縁材)",
                        })

                top_lines.append({
                    "pts": [(float(p[1]), float(-p[0])) for p in rib_le_3d],
                    "color": "#38bdf8", "width": 2.0, "style": "solid", "label": "Leading Edge (前縁)",
                })
                if d2["te_cut"] > 0:
                    top_lines.append({
                        "pts": [(float(p[1]), float(-p[0])) for p in rib_te_cut_3d],
                        "color": "#06b6d4", "width": 2.0, "style": "solid", "label": "Cut Trailing Edge (リブ後縁)",
                    })
                    top_lines.append({
                        "pts": [(float(p[1]), float(-p[0])) for p in rib_te_orig_3d],
                        "color": "#94a3b8", "width": 1.0, "style": "dash", "label": "Theoretical TE (設計後縁)",
                    })
                else:
                    top_lines.append({
                        "pts": [(float(p[1]), float(-p[0])) for p in rib_te_orig_3d],
                        "color": "#38bdf8", "width": 2.0, "style": "solid", "label": "Trailing Edge (後縁)",
                    })
                if d2["plank_active"]:
                    top_lines.append({
                        "pts": [(float(p[1]), float(-p[0])) for p in rib_plank_3d],
                        "color": "#a855f7", "width": 1.3, "style": "dash", "label": "Plank Line (プランク後端)",
                    })
                # End borders
                top_lines.append({
                    "pts": [(float(rib_le_3d[0][1]), float(-rib_le_3d[0][0])), (float(rib_te_cut_3d[0][1]), float(-rib_te_cut_3d[0][0]))],
                    "color": "#38bdf8", "width": 1.5, "style": "solid", "label": "Wing Border",
                })
                top_lines.append({
                    "pts": [(float(rib_le_3d[-1][1]), float(-rib_le_3d[-1][0])), (float(rib_te_cut_3d[-1][1]), float(-rib_te_cut_3d[-1][0]))],
                    "color": "#38bdf8", "width": 1.5, "style": "solid", "label": "Wing Border",
                })

            # Joint / tip markers
            if pl["side"] == 0:
                tr = pl["tip_right_xyz"]
                tl = pl["tip_left_xyz"]
                front_markers.append({"y": tr[1], "z": tr[2], "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                front_markers.append({"y": tl[1], "z": tl[2], "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                top_markers.append({"y": tr[1], "x": 0.0, "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                top_markers.append({"y": tl[1], "x": 0.0, "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                joints_info.append({
                    "panel": pl["label"],
                    "dihedral_start_deg": pl["dihedral_start_deg"],
                    "dihedral_deg": pl["dihedral_deg"],
                    "root_y": 0.0, "root_z": 0.0,
                    "tip_y": tr[1], "tip_z": tr[2],
                    "span_mm": d2["span"],
                })
            else:
                tip = pl["tip_xyz"]
                front_markers.append({"y": att[1], "z": att[2], "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                front_markers.append({"y": tip[1], "z": tip[2], "color": "#22c55e", "shape": "+", "label": "Joint / Tip"})
                top_markers.append({"y": att[1], "x": 0.0, "color": "#f43f5e", "shape": "x", "label": "Joint / Tip"})
                top_markers.append({"y": tip[1], "x": 0.0, "color": "#22c55e", "shape": "+", "label": "Joint / Tip"})
                joints_info.append({
                    "panel": pl["label"],
                    "dihedral_start_deg": pl["dihedral_start_deg"],
                    "dihedral_deg": pl["dihedral_deg"],
                    "root_y": att[1], "root_z": att[2],
                    "tip_y": tip[1], "tip_z": tip[2],
                    "span_mm": d2["span"],
                })

        bolt_info = self.analyze_joint_bolts(sections, dihedral_mode=dihedral_mode)
        for bm in bolt_info.get("bolts", []):
            pm = bm["center_world"]
            is_mis = bm.get("misaligned", False)
            col = "#ef4444" if is_mis else "#22c55e"
            shp = "x" if is_mis else "o"
            lbl = "Joint Bolt Warning (ボルト穴ずれ)" if is_mis else "Joint Bolt (接合ボルト)"
            front_markers.append({"y": float(pm[1]), "z": float(pm[2]), "color": col, "shape": shp, "label": lbl})
            top_markers.append({"y": float(pm[1]), "x": float(pm[0]), "color": col, "shape": shp, "label": lbl})

        return {
            "front": {"polys": front_polys, "lines": front_lines, "markers": front_markers},
            "top": {"polys": top_polys, "lines": top_lines, "markers": top_markers},
            "joints_info": joints_info,
            "bolt_analysis": bolt_info,
        }

    def _extract_panel_end_bolts(
        self,
        pl: Dict[str, Any],
        end_kind: str,
    ) -> List[Dict[str, Any]]:
        """
        指定パネルの端面 (end_kind: 'root' | 'tip' | 'right_tip' | 'left_tip') にある
        ボルト穴のワールド3D中心座標・エンドリブ外面座標・軸方向・径情報を返す。
        """
        p = pl["params"]
        y_positions = p.get("y_positions") or []
        total_ribs = len(y_positions)
        if total_ribs == 0:
            return []

        wing_type = p.get("wing_type", "Right")
        is_c = _is_center_wing(wing_type)
        src_is_left = _is_left_wing(wing_type)
        align_mode = p.get("rib_extrude_align", "中心に合わせる")
        cr_thick = float(p.get("cr_thick", 0.3) or 0.3)
        span = float(pl["span"])

        if end_kind == "root":
            rib_idx = 0
            y_local = float(y_positions[0])
            loc = "root"
            bolt_defs = [
                ("Bolt1", p.get("root_bolt1", (None, None, -1.0))),
                ("Bolt2", p.get("root_bolt2", (None, None, -1.0))),
            ]
            cr_in_act = bool(p.get("cr_root_in_act", False))
            cr_out_act = bool(p.get("cr_root_out_act", False))
        elif end_kind in ("tip", "right_tip", "left_tip"):
            if is_c and end_kind == "left_tip":
                rib_idx = 0
                y_local = float(y_positions[0])
            else:
                rib_idx = total_ribs - 1
                y_local = float(y_positions[-1])
            loc = "tip"
            bolt_defs = [
                ("Bolt1", p.get("tip_bolt1", (None, None, -1.0))),
                ("Bolt2", p.get("tip_bolt2", (None, None, -1.0))),
            ]
            cr_in_act = bool(p.get("cr_tip_in_act", False))
            cr_out_act = bool(p.get("cr_tip_out_act", False))
        else:
            return []

        thick = self.engine.get_rib_thickness_at_index(p, rib_idx, total_ribs, y_local)
        y_s, y_e = self.engine.get_rib_extrude_range(y_local, rib_idx, total_ribs, thick, align_mode, wing_type)
        y_min_all = min(y_s, y_e)
        y_max_all = max(y_s, y_e)

        if bool(p.get("export_carbon_ribs", True)) and cr_thick > 0:
            if cr_in_act:
                cs, ce = self.engine.get_carbon_rib_extrude_range(
                    y_local, rib_idx, total_ribs, thick, cr_thick, align_mode, wing_type, loc=loc, pos="inner"
                )
                y_min_all = min(y_min_all, cs, ce)
                y_max_all = max(y_max_all, cs, ce)
            if cr_out_act:
                cs, ce = self.engine.get_carbon_rib_extrude_range(
                    y_local, rib_idx, total_ribs, thick, cr_thick, align_mode, wing_type, loc=loc, pos="outer"
                )
                y_min_all = min(y_min_all, cs, ce)
                y_max_all = max(y_max_all, cs, ce)

        y_mid = 0.5 * (y_min_all + y_max_all)
        # core/engine.py と同一: スパー・ボルト穴は取り付け迎角 (base_aoa) のみで回転し、washout では回転しない
        spar_rot_deg = float(p.get("base_aoa", 0.0) or 0.0)
        s_theta = np.radians(-spar_rot_deg)
        R_spar = np.array([[np.cos(s_theta), -np.sin(s_theta)], [np.sin(s_theta), np.cos(s_theta)]], dtype=float)
        y_sgn = -1.0 if src_is_left else 1.0
        spacer_inner_dia = float(p.get("bolt_spacer_inner_dia", 0.0) or 0.0)

        # この端面の「外側（翼端方向）」のワールドY符号
        if pl["side"] == 0:
            out_y_sign = 1.0 if end_kind == "right_tip" else -1.0
        else:
            out_y_sign = float(pl["side"])

        mirror_y = pl["mirror_y"]
        side = pl["side"]
        th0_deg = pl["dihedral_start_deg"]
        th1_deg = pl["dihedral_deg"]
        sym_center = (pl["dihedral_mode"] == "continuous")
        att = pl["attach_xyz"]

        holes: List[Dict[str, Any]] = []
        for slot_name, b_tuple in bolt_defs:
            if not b_tuple or len(b_tuple) < 3:
                continue
            dx, dy, dia = b_tuple[0], b_tuple[1], b_tuple[2]
            if dx is None or dy is None or dia is None:
                continue
            try:
                dx_f, dy_f, dia_f = float(dx), float(dy), float(dia)
            except Exception:
                continue
            if dia_f <= 0.0:
                continue

            rot_xz = np.array([dx_f, dy_f], dtype=float).dot(R_spar.T)
            bx, bz = float(rot_xz[0]), float(rot_xz[1])

            pts_local = np.array([
                [bx, y_sgn * y_mid, bz],
                [bx, y_sgn * y_min_all, bz],
                [bx, y_sgn * y_max_all, bz],
            ], dtype=float)
            pts_w = curve_transform_points_3d(
                pts_local,
                mirror_y=mirror_y,
                side=side,
                span=span,
                th0_deg=th0_deg,
                th1_deg=th1_deg,
                attach_xyz=att,
                symmetric_center=sym_center,
            )
            c_w, f_lo_w, f_hi_w = pts_w[0], pts_w[1], pts_w[2]
            # 翼根側外面(inboard) と 翼端側外面(outboard) をワールドY方向で判別
            if (f_hi_w[1] - f_lo_w[1]) * out_y_sign >= 0.0:
                inboard_w, outboard_w = f_lo_w, f_hi_w
            else:
                inboard_w, outboard_w = f_hi_w, f_lo_w

            ax = outboard_w - inboard_w
            ax_n = float(np.linalg.norm(ax))
            axis_out = (ax / ax_n) if ax_n > 1e-9 else np.array([0.0, out_y_sign, 0.0], dtype=float)

            holes.append({
                "slot": slot_name,
                "dia": dia_f,
                "spacer_inner_dia": spacer_inner_dia,
                "center_world": c_w,
                "inboard_face_world": inboard_w,
                "outboard_face_world": outboard_w,
                "axis_out": axis_out,
                "panel_label": pl["label"],
                "panel_id": pl["panel_id"],
            })
        return holes

    def analyze_joint_bolts(
        self,
        sections: List[Dict[str, Any]],
        dihedral_mode: str = "discontinuous",
        pos_tol_mm: float = 0.5,
        angle_tol_deg: float = 1.5,
    ) -> Dict[str, Any]:
        """
        隣接する翼セクション接合部ごとにボルト穴の整合性を検査し、
        締結ボルト仕様リスト (bolts) と警告メッセージリスト (warnings) を返す。
        """
        placements = self._resolve_placements(sections, dihedral_mode=dihedral_mode)
        joint_pairs: List[Tuple[Dict[str, Any], str, Dict[str, Any], str, int]] = []

        prev_right: Optional[Tuple[Dict[str, Any], str]] = None
        prev_left: Optional[Tuple[Dict[str, Any], str]] = None

        for pl in placements:
            side = pl["side"]
            if side == 0:
                prev_right = (pl, "right_tip")
                prev_left = (pl, "left_tip")
            elif side == 1:
                if prev_right is not None:
                    joint_pairs.append((prev_right[0], prev_right[1], pl, "root", 1))
                prev_right = (pl, "tip")
            elif side == -1:
                if prev_left is not None:
                    joint_pairs.append((prev_left[0], prev_left[1], pl, "root", -1))
                prev_left = (pl, "tip")

        bolts: List[Dict[str, Any]] = []
        warnings: List[str] = []

        for j_idx, (in_pl, in_end, out_pl, out_end, side) in enumerate(joint_pairs):
            in_holes = self._extract_panel_end_bolts(in_pl, in_end)
            out_holes = self._extract_panel_end_bolts(out_pl, out_end)
            if not in_holes and not out_holes:
                continue

            j_label = f"{in_pl['label']} ↔ {out_pl['label']}"
            j_id = f"{in_pl['panel_id']}_{out_pl['panel_id']}"

            if len(in_holes) != len(out_holes):
                warnings.append(
                    f"{j_label}: ボルト穴の数が一致しません（翼根側 {len(in_holes)}個 / 翼端側 {len(out_holes)}個）"
                )

            # 最近傍ペアリング（1〜2穴想定）
            used_out = set()
            matched_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
            candidates = []
            for ii, ih in enumerate(in_holes):
                for oi, oh in enumerate(out_holes):
                    dist = float(np.linalg.norm(oh["center_world"] - ih["center_world"]))
                    candidates.append((dist, ii, oi))
            candidates.sort(key=lambda t: t[0])
            used_in = set()
            for _, ii, oi in candidates:
                if ii in used_in or oi in used_out:
                    continue
                used_in.add(ii)
                used_out.add(oi)
                matched_pairs.append((in_holes[ii], out_holes[oi]))

            for p_idx, (ih, oh) in enumerate(matched_pairs):
                u_avg = ih["axis_out"] + oh["axis_out"]
                u_n = float(np.linalg.norm(u_avg))
                u_axis = (u_avg / u_n) if u_n > 1e-9 else ih["axis_out"]

                dv = oh["center_world"] - ih["center_world"]
                axial_sep = float(np.dot(dv, u_axis))
                radial_vec = dv - axial_sep * u_axis
                radial_err = float(np.linalg.norm(radial_vec))

                cos_a = float(np.clip(np.dot(ih["axis_out"], oh["axis_out"]), -1.0, 1.0))
                angle_err_deg = float(np.degrees(np.arccos(cos_a)))

                misaligned = False
                if radial_err > pos_tol_mm:
                    misaligned = True
                    warnings.append(
                        f"{j_label} [{ih['slot']}]: ボルト穴が {radial_err:.2f} mm ずれています"
                        f" (ΔX={radial_vec[0]:+.2f}, ΔZ={radial_vec[2]:+.2f} mm)"
                    )
                if angle_err_deg > angle_tol_deg:
                    misaligned = True
                    warnings.append(
                        f"{j_label} [{ih['slot']}]: ボルト穴軸が {angle_err_deg:.1f}° 傾いています"
                    )

                sp_in = float(ih.get("spacer_inner_dia", 0.0) or 0.0)
                sp_out = float(oh.get("spacer_inner_dia", 0.0) or 0.0)
                if sp_in > 0 and sp_out > 0 and abs(sp_in - sp_out) > 0.25:
                    warnings.append(
                        f"{j_label} [{ih['slot']}]: スペーサー内径が不一致（翼根側 Ø{sp_in:.1f} / 翼端側 Ø{sp_out:.1f} mm）"
                    )

                pos_sp = [v for v in (sp_in, sp_out) if v > 0.0]
                target_d = min(pos_sp) if pos_sp else min(ih["dia"], oh["dia"])
                spec = select_iso_bolt_spec(target_d)

                p_mid = 0.5 * (ih["center_world"] + oh["center_world"])
                s_root = min(
                    float(np.dot(ih["inboard_face_world"] - p_mid, u_axis)),
                    float(np.dot(oh["inboard_face_world"] - p_mid, u_axis)),
                )
                s_tip = max(
                    float(np.dot(ih["outboard_face_world"] - p_mid, u_axis)),
                    float(np.dot(oh["outboard_face_world"] - p_mid, u_axis)),
                )
                p_root_face = p_mid + s_root * u_axis
                p_tip_face = p_mid + s_tip * u_axis

                bolts.append({
                    "joint_id": j_id,
                    "joint_label": j_label,
                    "slot": ih["slot"],
                    "spec": spec,
                    "target_dia": target_d,
                    "center_world": p_mid,
                    "p_root_face": p_root_face,
                    "p_tip_face": p_tip_face,
                    "u_axis": u_axis,
                    "grip_mm": float(s_tip - s_root),
                    "radial_err_mm": radial_err,
                    "angle_err_deg": angle_err_deg,
                    "misaligned": misaligned,
                })

        return {
            "bolts": bolts,
            "warnings": warnings,
        }

    def assemble_3d_scene(
        self,
        sections: List[Dict[str, Any]],
        local_3d_cache: Dict[str, Dict[str, Any]],
        dihedral_mode: str = "discontinuous",
        show_joint_bolts: bool = True,
        bolt_head_side: str = "root",
        bolt_head_type: str = "hex",
    ) -> Tuple[Dict[str, Any], List[Tuple[np.ndarray, str, float, str]]]:
        """
        キャッシュされた各パネルのローカル 3D メッシュを配置ルールと上反角モードで変換し、
        統合 3D シーン辞書 combined_geoms と主桁中心線 aux_lines を構築する。
        """
        placements = self._resolve_placements(sections, dihedral_mode=dihedral_mode)
        combined_geoms: Dict[str, Any] = {}
        aux_lines: List[Tuple[np.ndarray, str, float, str]] = []

        for pl in placements:
            sec_key = sections[pl["section_idx"]]["cache_key"]
            local_geoms = local_3d_cache.get(sec_key)
            if not local_geoms:
                continue

            pid = pl["panel_id"]
            mirror_y = pl["mirror_y"]
            side = pl["side"]
            span = pl["span"]
            th0_deg = pl["dihedral_start_deg"]
            th1_deg = pl["dihedral_deg"]
            sym_center = (pl["dihedral_mode"] == "continuous")
            att = pl["attach_xyz"]
            p = pl["params"]
            rib_step = min(max(float(p.get("rib_interval", 200.0) or 200.0), 80.0), 250.0)

            for part_name, mesh in local_geoms.items():
                tm = curve_transform_mesh_3d(
                    mesh,
                    mirror_y=mirror_y,
                    side=side,
                    span=span,
                    th0_deg=th0_deg,
                    th1_deg=th1_deg,
                    attach_xyz=att,
                    symmetric_center=sym_center,
                    max_dy=rib_step,
                )
                if tm is not None:
                    combined_geoms[f"{part_name}__{pid}"] = tm

            # Main spar center aux line
            is_c = _is_center_wing(p.get("wing_type", "Right"))
            is_curved = (abs(th1_deg - th0_deg) > 1e-4) or (side == 0 and sym_center and abs(th1_deg) > 1e-4)
            if is_c:
                y0, y1 = -span / 2.0, span / 2.0
            else:
                j_len = float(p.get("joint_length", 0.0) or 0.0)
                sgn = -1.0 if _is_left_wing(p.get("wing_type", "Right")) else 1.0
                y0, y1 = -sgn * j_len, sgn * span
            n_pts = max(2, int(np.ceil(abs(y1 - y0) / rib_step)) + 1) if is_curved else 2
            ys = np.linspace(y0, y1, n_pts)
            pts_local = np.column_stack([np.zeros(n_pts), ys, np.zeros(n_pts)])
            pts_world = curve_transform_points_3d(
                pts_local,
                mirror_y=mirror_y,
                side=side,
                span=span,
                th0_deg=th0_deg,
                th1_deg=th1_deg,
                attach_xyz=att,
                symmetric_center=sym_center,
            )
            aux_lines.append((pts_world, "#f59e0b", 1.5, "dashdot"))

        # 接合ボルト締結アセンブリ (ボルト → ばね座金 → 平座金 → エンドリブ×2 → 平座金 → ロックナット)
        if show_joint_bolts:
            bolt_info = self.analyze_joint_bolts(sections, dihedral_mode=dihedral_mode)
            for bm in bolt_info.get("bolts", []):
                try:
                    parts = build_joint_bolt_assembly_meshes(
                        p_root_face=bm["p_root_face"],
                        p_tip_face=bm["p_tip_face"],
                        u_axis=bm["u_axis"],
                        spec=bm["spec"],
                        bolt_head_side=bolt_head_side,
                        bolt_head_type=bolt_head_type,
                    )
                    tag = f"{bm['joint_id']}_{bm['slot']}_{bm['spec']['name']}"
                    for p_key, p_mesh in parts.items():
                        if p_mesh is not None and len(p_mesh.faces) > 0:
                            combined_geoms[f"Joint{p_key}__{tag}"] = p_mesh
                except Exception as e:
                    print(f"Joint bolt mesh error ({bm.get('joint_id')} {bm.get('slot')}): {e}")

        return combined_geoms, aux_lines

    @staticmethod
    def export_3d_file(filepath: str, combined_geoms: Dict[str, Any]):
        """統合 3D メッシュ辞書を GLB / 3MF / STL / OBJ に書き出す。"""
        import trimesh
        if not combined_geoms:
            raise ValueError("書き出す 3D メッシュがありません。")
        ext = os.path.splitext(filepath)[1].lower()
        if ext in (".stl", ".obj"):
            meshes = [m for m in combined_geoms.values() if m is not None]
            trimesh.util.concatenate(meshes).export(filepath)
        else:
            scene = trimesh.Scene()
            for name, m in combined_geoms.items():
                if m is not None:
                    scene.add_geometry(m, node_name=name, geom_name=name)
            # glTF/GLB 仕様は 1単位 = 1m のため、内部単位 mm から 0.001 倍してメートルへ変換
            if ext in (".glb", ".gltf"):
                scale_mat = np.eye(4, dtype=float)
                scale_mat[0, 0] = 0.001
                scale_mat[1, 1] = 0.001
                scale_mat[2, 2] = 0.001
                scene.apply_transform(scale_mat)
            scene.export(filepath)

    def calculate_full_wing_weights(
        self,
        sections: List[Dict[str, Any]],
        mat_props: Dict[str, Any],
        weight_3d_cache: Optional[Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]]] = None,
        progress_callback=None,
    ) -> Dict[str, Any]:
        """
        全翼構成の各翼パネルごとの重量と全翼合計を算出する。
        - 同じ設定ファイル (cache_key) はローカル 3D 幾何・解析を 1 回だけ生成して再利用する。
        - 左右配置 (both) の翼は右翼・左翼の 2 パネル分を集計する。
        - 主桁の固定重量モードでは各翼設定ファイル内の `main_spar_weight_g` を参照する。
        """
        from core.weight_engine import WeightCalculator

        if weight_3d_cache is None:
            weight_3d_cache = {}

        placements = self._resolve_placements(sections, dihedral_mode="disabled")
        if not placements:
            return {
                "panels": [],
                "category_totals": [],
                "detail_rows": [],
                "total_weight_g": 0.0,
                "main_spar_total_g": 0.0,
                "panel_count": 0,
            }

        # 1. ユニークなセクション設定ごとに 3D 幾何 (重量計算に必要な全パーツ有効化) を生成・キャッシュ
        unique_keys: List[Tuple[str, Dict[str, Any], str]] = []
        seen_keys = set()
        for pl in placements:
            sec = sections[pl["section_idx"]]
            ck = sec.get("cache_key") or f"sec_{pl['section_idx']}"
            if ck not in seen_keys:
                seen_keys.add(ck)
                unique_keys.append((ck, sec["params"], sec.get("name", f"Wing {pl['section_idx']}")))

        export_flags = [
            "export_ribs", "export_plank", "export_plank_sheet", "export_te",
            "export_film", "export_stringers", "export_te_caps", "export_rib_caps",
            "export_connectors", "export_diag_spars", "export_xbrace_wires",
            "export_joint_sleeves", "export_te_balsa", "export_spar_balsa",
            "export_rear_spar", "export_front_spar", "export_main_spar",
            "export_carbon_ribs",
        ]

        total_unique = len(unique_keys)
        for idx, (ck, sec_params, sec_name) in enumerate(unique_keys, start=1):
            if ck not in weight_3d_cache:
                if progress_callback:
                    progress_callback(f"3D幾何メッシュを生成中 ({idx}/{total_unique}): {sec_name}...")
                calc_params = dict(sec_params)
                for k in export_flags:
                    calc_params[k] = True
                builder = Wing3DBuilder(self.engine, calc_params)
                geoms, analytics = builder.build_geometry()
                weight_3d_cache[ck] = (geoms, analytics or {})

        # 2. 各配置パネルごとに重量を計算・集計
        if progress_callback:
            progress_callback("各翼パネルの重量を集計中...")

        calc = WeightCalculator()
        panel_mat_props = dict(mat_props or {})
        panel_mat_props["use_wing_spar_weight"] = True

        panels: List[Dict[str, Any]] = []
        detail_rows: List[Dict[str, Any]] = []
        cat_agg: Dict[str, Dict[str, Any]] = {}
        total_weight_g = 0.0
        main_spar_total_g = 0.0

        for pl in placements:
            sec = sections[pl["section_idx"]]
            ck = sec.get("cache_key") or f"sec_{pl['section_idx']}"
            geoms, analytics = weight_3d_cache[ck]
            sec_params = sec["params"]

            results = calc.calculate_weights(geoms, panel_mat_props, analytics, sec_params)
            panel_total = sum(float(r.get("weight_g", 0.0)) for r in results)
            panel_spar = sum(
                float(r.get("weight_g", 0.0))
                for r in results
                if r.get("name") == "Main_Spar"
            )
            panel_cat_map: Dict[str, float] = {}
            for r in results:
                c = r.get("category", "その他")
                w_g = float(r.get("weight_g", 0.0))
                panel_cat_map[c] = panel_cat_map.get(c, 0.0) + w_g
                if c not in cat_agg:
                    cat_agg[c] = {"category": c, "count": 0, "weight_g": 0.0}
                cat_agg[c]["count"] += 1
                cat_agg[c]["weight_g"] += w_g

                detail_rows.append({
                    "panel_id": pl["panel_id"],
                    "panel_label": pl["label"],
                    "section_name": sec.get("name", ""),
                    "category": c,
                    "name": r.get("name", ""),
                    "display_name": r.get("display_name", ""),
                    "quantity_str": r.get("quantity_str", ""),
                    "weight_g": w_g,
                    "note": r.get("note", ""),
                })

            side_code = pl.get("side", 0)
            side_str = "中央" if side_code == 0 else ("右 (R)" if side_code > 0 else "左 (L)")
            wing_spar_cfg = float(sec_params.get("main_spar_weight_g", 0.0) or 0.0)

            panels.append({
                "panel_id": pl["panel_id"],
                "label": pl["label"],
                "section_name": sec.get("name", ""),
                "side": side_str,
                "span_mm": float(pl.get("span", 0.0)),
                "main_spar_weight_cfg_g": wing_spar_cfg,
                "main_spar_weight_g": panel_spar,
                "non_spar_weight_g": panel_total - panel_spar,
                "total_weight_g": panel_total,
                "part_count": len(results),
                "category_weights": panel_cat_map,
                "results": results,
            })
            total_weight_g += panel_total
            main_spar_total_g += panel_spar

        category_totals = sorted(cat_agg.values(), key=lambda x: x["weight_g"], reverse=True)
        for ct in category_totals:
            ct["ratio_pct"] = (ct["weight_g"] / total_weight_g * 100.0) if total_weight_g > 0 else 0.0

        return {
            "panels": panels,
            "category_totals": category_totals,
            "detail_rows": detail_rows,
            "total_weight_g": total_weight_g,
            "main_spar_total_g": main_spar_total_g,
            "panel_count": len(panels),
        }
