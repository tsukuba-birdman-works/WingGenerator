"""
パラメータ仕様定義および初期値分離ローダー (Parameter Specification & Defaults Loader)

- パラメータの仕様（スキーマ：id, type, tab, group, label, widget 等）を本ファイルで定義。
- パラメータの初期値（デフォルト値）は別ファイル default_params.json に切り分け。
- 初期値設定ファイルが存在しない場合は、全パラメータが empty (空文字列 / False) となる。
"""

import os
import json


def get_default_config_path():
    """
    初期値設定ファイルのパスを検索して返す。
    存在しない場合は None を返す。
    検索順序:
      1. 環境変数 WINGGENERATOR_DEFAULT_CONFIG
      2. プロジェクトルート/default_params.json
      3. preset/default_params.json
      4. preset/default.json
      5. ui/default_params.json
    """
    env_path = os.environ.get("WINGGENERATOR_DEFAULT_CONFIG")
    if env_path and os.path.exists(env_path):
        return os.path.abspath(env_path)

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(base_dir, "default_params.json"),
        os.path.join(base_dir, "preset", "default_params.json"),
        os.path.join(base_dir, "preset", "default.json"),
        os.path.join(base_dir, "ui", "default_params.json"),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def load_default_params(config_path=None):
    """
    初期値設定ファイルからパラメータ辞書を読み込む。
    ファイルが存在しない場合は空辞書 {} を返す（全パラメータ値が empty となる）。
    階層化JSON (Preset形式) およびフラットJSONの両方に対応。
    """
    if config_path is None:
        config_path = get_default_config_path()
    if not config_path or not os.path.exists(config_path):
        return {}

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        flat_data = {}
        if isinstance(data, dict):
            if any(isinstance(v, dict) for v in data.values()):
                for top_k, top_v in data.items():
                    if isinstance(top_v, dict):
                        for mid_k, mid_v in top_v.items():
                            if isinstance(mid_v, dict):
                                for k, v in mid_v.items():
                                    flat_data[k] = v
                            else:
                                flat_data[mid_k] = mid_v
                    else:
                        flat_data[top_k] = top_v
            else:
                flat_data = data.get("variables", data)
        return flat_data
    except Exception as e:
        print(f"Warning: Failed to load default params from {config_path}: {e}")
        return {}


def save_default_params(data, filepath=None):
    """
    パラメータ辞書を初期値設定ファイル (default_params.json) に保存する。
    """
    if filepath is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        filepath = os.path.join(base_dir, "default_params.json")
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    return filepath


def get_empty_default(p_type, widget=None):
    """型およびウィジェットに応じた empty 値を返す"""
    if p_type == 'bool' or widget == 'checkbutton':
        return False
    return ""


def apply_defaults_to_spec(schema_list, defaults_dict):
    """
    スキーマ定義リストに初期値辞書をマージしたパラメータリストを返す。
    defaults_dict が空（初期値ファイルなし）の場合はすべて empty となる。
    """
    result = []
    has_defaults = bool(defaults_dict)
    for p in schema_list:
        item = dict(p)
        pid = item['id']
        p_type = item.get('type', 'str')
        widget = item.get('widget', 'entry')
        if has_defaults and pid in defaults_dict:
            item['default'] = defaults_dict[pid]
        elif 'default' not in item:
            item['default'] = get_empty_default(p_type, widget)
        result.append(item)
    return result


def refresh_param_defaults(config_path=None):
    """
    初期値設定ファイルを再読み込みし、グローバルの BATCH_PARAMS および SINGLE_PARAMS を更新する。
    """
    global BATCH_PARAMS, SINGLE_PARAMS
    defaults = load_default_params(config_path)
    BATCH_PARAMS = apply_defaults_to_spec(BATCH_PARAMS_SCHEMA, defaults)
    SINGLE_PARAMS = apply_defaults_to_spec(SINGLE_PARAMS_SCHEMA, defaults)
    return defaults


# ==============================================================================
# ジグ共通寸法（初期値ファイル default_params.json 専管・編集時警告対象）
# ==============================================================================
JIG_DEFAULT_CONFIG_KEYS = (
    'jig_base_plate_length',
    'jig_base_plate_height',
    'jig_base_hole_dia',
    'jig_base_hole_start_x',
    'jig_base_hole_pitch_x',
    'jig_base_hole_y1',
    'jig_base_hole_y2',
    'jig_base_slot1_x',
    'jig_base_slot2_x',
    'jig_base_slot_width',
    'jig_base_slot_depth',
    'jig_base_cf_offset',
    'jig_base_cm_offset',
    'jig_text_height',
    'jig_foot_width',
    'jig_foot_height',
    'jig_foot_slot_width',
    'jig_foot_slot_depth',
)


# ==============================================================================
# パラメータ仕様スキーマ (UI定義・メタデータのみ、初期値は含まない)
# ==============================================================================
BATCH_PARAMS_SCHEMA = [
    {'id': 'wing_name', 'type': 'str', 'tab': '翼全体', 'group': 'レイアウト', 'label': '翼名', 'widget': 'entry'},
    {'id': 'wing_span', 'type': 'float', 'tab': '翼全体', 'group': 'レイアウト', 'label': '翼長 (Span)', 'widget': 'entry'},
    {'id': 'joint_length', 'type': 'float', 'tab': '翼全体', 'group': 'レイアウト', 'label': '接合部長', 'widget': 'entry'},
    {'id': 'rib_interval', 'type': 'float', 'tab': '翼全体', 'group': 'レイアウト', 'label': 'リブ区間長', 'widget': 'entry'},
    {'id': 'wing_type', 'type': 'str', 'tab': '翼全体', 'group': 'レイアウト', 'label': '右左翼', 'widget': 'combobox', 'values': ['Right', 'Left', 'Center']},
    {'id': 'center_rib_mode', 'type': 'str', 'tab': '翼全体', 'group': 'レイアウト', 'label': 'センターリブ (中央翼)', 'widget': 'combobox', 'values': ['通常', 'なし']},
    {'id': 'base_aoa', 'type': 'float', 'tab': '翼全体', 'group': 'レイアウト', 'label': '取り付け迎角 (Base AoA, (deg))', 'widget': 'entry'},
    {'id': 'airspeed', 'type': 'float', 'tab': '翼全体', 'group': 'レイアウト', 'label': '機速 (Airspeed, m/s)', 'widget': 'entry'},
    {'id': 'file1_path', 'type': 'str', 'tab': '翼全体', 'group': '翼根', 'label': '翼型 (Airfoil)', 'widget': 'file'},
    {'id': 'chord_root', 'type': 'float', 'tab': '翼全体', 'group': '翼根', 'label': '翼弦長 (Chord)', 'widget': 'entry'},
    {'id': 'spar_pos_root', 'type': 'float', 'tab': '翼全体', 'group': '翼根', 'label': '主桁位置 (%)', 'widget': 'entry'},
    {'id': 'washout_root', 'type': 'float', 'tab': '翼全体', 'group': '翼根', 'label': 'ねじり下げ角度 (Washout, deg)', 'widget': 'entry'},
    {'id': 'file2_path', 'type': 'str', 'tab': '翼全体', 'group': '翼端', 'label': '翼型 (Airfoil)', 'widget': 'file'},
    {'id': 'chord_tip', 'type': 'float', 'tab': '翼全体', 'group': '翼端', 'label': '翼弦長 (Chord', 'widget': 'entry'},
    {'id': 'spar_pos_tip', 'type': 'float', 'tab': '翼全体', 'group': '翼端', 'label': '主桁位置 (%)', 'widget': 'entry'},
    {'id': 'washout_tip', 'type': 'float', 'tab': '翼全体', 'group': '翼端', 'label': 'ねじり下げ角度(Washout, deg)', 'widget': 'entry'},
    {'id': 'le_interp_active', 'type': 'bool', 'tab': '翼全体', 'group': '前縁補完', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'le_interp_range', 'type': 'float', 'tab': '翼全体', 'group': '前縁補完', 'label': '範囲 ±(%)', 'widget': 'entry'},
    {'id': 'le_interp_divisions', 'type': 'int', 'tab': '翼全体', 'group': '前縁補完', 'label': '分割数', 'widget': 'entry'},
    {'id': 'spar_hole_dia_root', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '翼根水平外径 dh (mm)', 'widget': 'entry'},
    {'id': 'spar_hole_dia_tip', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '翼端水平外径 dh (mm)', 'widget': 'entry'},
    {'id': 'spar_hole_dv_root', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '翼根垂直外径 dv (mm)', 'widget': 'entry'},
    {'id': 'spar_hole_dv_tip', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '翼端垂直外径 dv (mm)', 'widget': 'entry'},
    {'id': 'spar_hole_dia', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '水平外径 dh (mm)', 'widget': 'hidden'},
    {'id': 'spar_hole_dv', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '垂直外径 dv (mm)', 'widget': 'hidden'},
    {'id': 'main_spar_inner_dia', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '内径 (mm)', 'widget': 'entry'},
    {'id': 'main_spar_weight_g', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': '主桁重量 (g)', 'widget': 'entry'},
    {'id': 'front_spar_dia', 'type': 'str', 'tab': '桁', 'group': '位置合わせスパ 1', 'label': '外径 (mm)', 'widget': 'entry'},
    {'id': 'front_spar_inner_dia', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 1', 'label': '内径 (mm)', 'widget': 'entry'},
    {'id': 'front_spar_dx', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 1', 'label': '位置 dX (mm)', 'widget': 'entry'},
    {'id': 'front_spar_dy', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 1', 'label': '位置 dY (mm)', 'widget': 'entry'},
    {'id': 'front_spar2_dia', 'type': 'str', 'tab': '桁', 'group': '位置合わせスパ 2', 'label': '外径 (mm)', 'widget': 'entry'},
    {'id': 'front_spar2_inner_dia', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 2', 'label': '内径 (mm)', 'widget': 'entry'},
    {'id': 'front_spar2_dx', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 2', 'label': '位置 dX (mm)', 'widget': 'entry'},
    {'id': 'front_spar2_dy', 'type': 'float', 'tab': '桁', 'group': '位置合わせスパ 2', 'label': '位置 dY (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_dia', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '外径 (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_inner_dia', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '内径 (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_dx_root', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '翼根側位置 dX (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_dy_root', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '翼根側位置 dY (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_dx_tip', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '翼端側位置 dX (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_dy_tip', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '翼端側位置 dY (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_cutoff_act', 'type': 'bool', 'tab': '桁', 'group': 'リアスパ', 'label': '途中で打ち切る', 'widget': 'checkbutton'},
    {'id': 'rear_spar_cutoff_start', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '打ち切り開始位置 Y (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_main_conn', 'type': 'float', 'tab': '桁', 'group': 'リアスパ', 'label': '主桁接続位置 Y (mm)', 'widget': 'entry'},
    {'id': 'root_bolt1_dia', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '翼根1 (mm)', 'widget': 'bolt_triple', 'linked_x': 'root_bolt1_dx', 'linked_y': 'root_bolt1_dy'},
    {'id': 'root_bolt1_dx', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dX (mm)', 'widget': 'hidden'},
    {'id': 'root_bolt1_dy', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dY (mm)', 'widget': 'hidden'},
    {'id': 'root_bolt2_dia', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '翼根2 (mm)', 'widget': 'bolt_triple', 'linked_x': 'root_bolt2_dx', 'linked_y': 'root_bolt2_dy'},
    {'id': 'root_bolt2_dx', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dX (mm)', 'widget': 'hidden'},
    {'id': 'root_bolt2_dy', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dY (mm)', 'widget': 'hidden'},
    {'id': 'tip_bolt1_dia', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '翼端1 (mm)', 'widget': 'bolt_triple', 'linked_x': 'tip_bolt1_dx', 'linked_y': 'tip_bolt1_dy'},
    {'id': 'tip_bolt1_dx', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dX (mm)', 'widget': 'hidden'},
    {'id': 'tip_bolt1_dy', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dY (mm)', 'widget': 'hidden'},
    {'id': 'tip_bolt2_dia', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '翼端2 (mm)', 'widget': 'bolt_triple', 'linked_x': 'tip_bolt2_dx', 'linked_y': 'tip_bolt2_dy'},
    {'id': 'tip_bolt2_dx', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dX (mm)', 'widget': 'hidden'},
    {'id': 'tip_bolt2_dy', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': '位置 dY (mm)', 'widget': 'hidden'},
    {'id': 'bolt_spacer_inner_dia', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': 'スペーサー内径', 'widget': 'entry'},
    {'id': 'bolt_spacer_length', 'type': 'float', 'tab': '桁', 'group': 'ボルト穴', 'label': 'スペーサー長', 'widget': 'entry'},
    {'id': 'main_spar_balsa_act', 'type': 'bool', 'tab': '桁', 'group': '桁穴バルサ', 'label': '主桁 有効', 'widget': 'checkbutton'},
    {'id': 'main_spar_balsa_od', 'type': 'float', 'tab': '桁', 'group': '桁穴バルサ', 'label': '主桁 外径 φ (mm)', 'widget': 'entry'},
    {'id': 'rear_spar_balsa_act', 'type': 'bool', 'tab': '桁', 'group': '桁穴バルサ', 'label': 'リアスパ 有効', 'widget': 'checkbutton'},
    {'id': 'rear_spar_balsa_od', 'type': 'float', 'tab': '桁', 'group': '桁穴バルサ', 'label': 'リアスパ 外径 φ (mm)', 'widget': 'entry'},
    {'id': 'spar_balsa_thick', 'type': 'float', 'tab': '桁', 'group': '桁穴バルサ', 'label': '厚さ (mm)', 'widget': 'entry'},
    {'id': 'plank_start', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': '範囲 (%)', 'widget': 'hidden'},
    {'id': 'plank_end', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': '終了位置 (%)', 'widget': 'hidden'},
    {'id': 'plank_thick', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': '厚さ (mm)', 'widget': 'hidden'},
    {'id': 'te_cap_thick', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁', 'label': 'カーボンキャップ厚み (mm)', 'widget': 'entry'},
    {'id': 'te_cut', 'type': 'str', 'tab': 'プランク・後縁', 'group': '後縁', 'label': '後縁カット長 (mm)', 'widget': 'entry'},
    {'id': 'te_overlap', 'type': 'str', 'tab': 'プランク・後縁', 'group': '後縁', 'label': '後縁材オーバーラップ長 (mm)', 'widget': 'entry'},
    {'id': 'te_balsa_act', 'type': 'bool', 'tab': 'プランク・後縁', 'group': '後縁バルサ', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'te_balsa_end', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁バルサ', 'label': '終了位置 (%)', 'widget': 'hidden'},
    {'id': 'te_balsa_start', 'type': 'str', 'tab': 'プランク・後縁', 'group': '後縁バルサ', 'label': '範囲 (%)', 'widget': 'range_pair', 'linked_id': 'te_balsa_end'},
    {'id': 'te_balsa_thick', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁バルサ', 'label': '厚さ (mm)', 'widget': 'entry'},
    {'id': 'te_cap_uf_act', 'type': 'bool', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '上前キャップ', 'widget': 'checkbutton'},
    {'id': 'te_cap_uf_w', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '幅', 'widget': 'entry'},
    {'id': 'te_cap_lf_act', 'type': 'bool', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '下前キャップ', 'widget': 'checkbutton'},
    {'id': 'te_cap_lf_w', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '幅', 'widget': 'entry'},
    {'id': 'te_cap_ur_act', 'type': 'bool', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '上後キャップ', 'widget': 'checkbutton'},
    {'id': 'te_cap_ur_w', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '幅', 'widget': 'entry'},
    {'id': 'te_cap_lr_act', 'type': 'bool', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '下後ろキャップ', 'widget': 'checkbutton'},
    {'id': 'te_cap_lr_w', 'type': 'float', 'tab': 'プランク・後縁', 'group': '後縁キャップ', 'label': '幅', 'widget': 'entry'},
    {'id': 'base_truss_angle', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'トラス角度', 'widget': 'entry'},
    {'id': 'beam_width', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'トラス梁厚み', 'widget': 'entry'},
    {'id': 'edge_beam_width', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '端リブトラス梁厚み', 'widget': 'entry'},
    {'id': 'margin_outer', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '外形マージン', 'widget': 'entry'},
    {'id': 'margin_outer_edge', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '単リブ外形マージン', 'widget': 'entry'},
    {'id': 'margin_spar', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '桁穴マージン', 'widget': 'entry'},
    {'id': 'margin_bolt', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'ボルト穴マージン', 'widget': 'entry'},
    {'id': 'min_hole_dia', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '最小穴径', 'widget': 'entry'},
    {'id': 'truss_front_n', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '前縁トラス数', 'widget': 'entry'},
    {'id': 'truss_rear_n', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '後縁トラス数', 'widget': 'entry'},
    {'id': 'truss_scale_front', 'type': 'str', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '前縁トラス個別縮小(カンマ区切り)', 'widget': 'entry'},
    {'id': 'truss_scale_rear', 'type': 'str', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': '後縁トラス個別縮小(カンマ区切り)', 'widget': 'entry'},
    {'id': 'truss_fillet', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'フィレット半径', 'widget': 'entry'},
    {'id': 'cr_root_out_act', 'type': 'bool', 'tab': 'リブ', 'group': '翼根カーボンリブ', 'label': 'RootSide Active', 'widget': 'checkbutton'},
    {'id': 'cr_root_in_act', 'type': 'bool', 'tab': 'リブ', 'group': '翼根カーボンリブ', 'label': 'TipSide Active', 'widget': 'checkbutton'},
    {'id': 'cr_root_out_te', 'type': 'bool', 'tab': 'リブ', 'group': '翼根カーボンリブ', 'label': 'RootSide 後縁カット', 'widget': 'checkbutton'},
    {'id': 'cr_tip_in_act', 'type': 'bool', 'tab': 'リブ', 'group': '翼端カーボンリブ', 'label': 'RootSide Active', 'widget': 'checkbutton'},
    {'id': 'cr_tip_out_act', 'type': 'bool', 'tab': 'リブ', 'group': '翼端カーボンリブ', 'label': 'TipSide Active', 'widget': 'checkbutton'},
    {'id': 'cr_tip_out_te', 'type': 'bool', 'tab': 'リブ', 'group': '翼端カーボンリブ', 'label': 'TipSide 後縁カット', 'widget': 'checkbutton'},
    {'id': 'cr_thick', 'type': 'float', 'tab': 'リブ', 'group': 'カーボンリブ', 'label': '厚み (mm)', 'widget': 'entry'},
    {'id': 'cr_end', 'type': 'float', 'tab': 'リブ', 'group': 'カーボンリブ', 'label': '終了位置 (%)', 'widget': 'hidden'},
    {'id': 'cr_start', 'type': 'str', 'tab': 'リブ', 'group': 'カーボンリブ', 'label': '範囲 (%)', 'widget': 'range_pair', 'linked_id': 'cr_end'},
    {'id': 'rc1_act', 'type': 'bool', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'rc1_recess', 'type': 'bool', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': 'リブを削る', 'widget': 'checkbutton'},
    {'id': 'rc1_end', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': '終了位置 (%)', 'widget': 'hidden'},
    {'id': 'rc1_start', 'type': 'str', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': '範囲 (%)', 'widget': 'range_pair', 'linked_id': 'rc1_end'},
    {'id': 'rc1_thick', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': '厚み (mm)', 'widget': 'entry'},
    {'id': 'rc1_width', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ1', 'label': '幅 (mm)', 'widget': 'entry'},
    {'id': 'rc2_act', 'type': 'bool', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'rc2_recess', 'type': 'bool', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': 'リブを削る', 'widget': 'checkbutton'},
    {'id': 'rc2_end', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': '終了位置 (%)', 'widget': 'hidden'},
    {'id': 'rc2_start', 'type': 'str', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': '範囲 (%)', 'widget': 'range_pair', 'linked_id': 'rc2_end'},
    {'id': 'rc2_thick', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': '厚み (mm)', 'widget': 'entry'},
    {'id': 'rc2_width', 'type': 'float', 'tab': 'リブ', 'group': 'リブキャップ2', 'label': '幅 (mm)', 'widget': 'entry'},
    {'id': 'rib_thick', 'type': 'float', 'tab': 'リブ', 'group': 'リブ', 'label': 'リブ厚', 'widget': 'entry'},
    {'id': 'root_rib_thick', 'type': 'float', 'tab': 'リブ', 'group': 'リブ', 'label': '翼根エンドリブ厚 (mm)', 'widget': 'entry'},
    {'id': 'tip_rib_thick', 'type': 'float', 'tab': 'リブ', 'group': 'リブ', 'label': '翼端エンドリブ厚 (mm)', 'widget': 'entry'},
    {'id': 'rib_extrude_align', 'type': 'str', 'tab': 'リブ', 'group': 'リブ', 'label': '押し出し基準', 'widget': 'combobox', 'values': ['中心に合わせる', '根に合わせる', '端に合わせる']},
    {'id': 'xbrace_dia', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': '穴径 (mm)', 'widget': 'entry'},
    {'id': 'xbrace_wire_dia', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'Xブレース径 (mm)', 'widget': 'entry'},
    {'id': 'xbrace_offset', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': '主桁側オフセット (mm)', 'widget': 'entry'},
    {'id': 'xb_start_a', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'A 範囲 (%)', 'widget': 'range_pair', 'linked_id': 'xb_end_a'},
    {'id': 'xb_start_b', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'B 範囲 (%)', 'widget': 'range_pair', 'linked_id': 'xb_end_b'},
    {'id': 'xb_start_c', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'C 範囲 (%)', 'widget': 'range_pair', 'linked_id': 'xb_end_c'},
    {'id': 'xb_end_a', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'xb_end_a', 'widget': 'hidden'},
    {'id': 'xb_end_b', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'xb_end_b', 'widget': 'hidden'},
    {'id': 'xb_end_c', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'Xブレース', 'label': 'xb_end_c', 'widget': 'hidden'},
    {'id': 'js1_act', 'type': 'bool', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'js1_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': '形状', 'widget': 'combobox', 'values': ['Foam+Cap', 'Carbon Cylinder']},
    {'id': 'js1_start', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': '開始位置 Y (mm, 根リブ=0)', 'widget': 'entry'},
    {'id': 'js1_end', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': '終了位置 Y (mm, 根リブ=0)', 'widget': 'entry'},
    {'id': 'js1_out_dia', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': '外径 (mm)', 'widget': 'entry'},
    {'id': 'js1_t1', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': 'カーボンプレート厚み (mm)', 'widget': 'entry'},
    {'id': 'js1_t2', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部1', 'label': 'カーボンクロス厚み (mm)', 'widget': 'entry'},
    {'id': 'js2_act', 'type': 'bool', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'js2_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': '形状', 'widget': 'combobox', 'values': ['Foam+Cap', 'Carbon Cylinder']},
    {'id': 'js2_start', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': '開始位置 Y (mm, 根リブ=0)', 'widget': 'entry'},
    {'id': 'js2_end', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': '終了位置 Y (mm, 根リブ=0)', 'widget': 'entry'},
    {'id': 'js2_out_dia', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': '外径 (mm)', 'widget': 'entry'},
    {'id': 'js2_t1', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': 'カーボンプレート厚み (mm)', 'widget': 'entry'},
    {'id': 'js2_t2', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '接合部2', 'label': 'カーボンクロス厚み (mm)', 'widget': 'entry'},
    {'id': 'diag1_active', 'type': 'bool', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ1', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'diag1_y_main', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ1', 'label': '位置（主桁~リアスパ） (mm)', 'widget': 'range_pair', 'linked_id': 'diag1_y_rear'},
    {'id': 'diag1_y_rear', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ1', 'label': 'Y at Rear Spar (mm)', 'widget': 'hidden'},
    {'id': 'diag2_active', 'type': 'bool', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ2', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'diag2_y_main', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ2', 'label': '位置（主桁~リアスパ (mm)', 'widget': 'range_pair', 'linked_id': 'diag2_y_rear'},
    {'id': 'diag2_y_rear', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': '斜めコネクタ2', 'label': 'Y at Rear Spar (mm)', 'widget': 'hidden'},
    {'id': 'conn1_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ1 形状', 'widget': 'combobox', 'values': ['Y', 'V(root-up)', 'V(root-down)']},
    {'id': 'conn1_y', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ1 位置 (mm)', 'widget': 'entry'},
    {'id': 'conn2_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ2 形状', 'widget': 'combobox', 'values': ['Y', 'V(root-up)', 'V(root-down)']},
    {'id': 'conn2_y', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ2 位置 (mm)', 'widget': 'entry'},
    {'id': 'conn3_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ3 形状', 'widget': 'combobox', 'values': ['Y', 'V(root-up)', 'V(root-down)']},
    {'id': 'conn3_y', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ3 位置 (mm)', 'widget': 'entry'},
    {'id': 'conn4_type', 'type': 'str', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ4 形状', 'widget': 'combobox', 'values': ['Y', 'V(root-up)', 'V(root-down)']},
    {'id': 'conn4_y', 'type': 'float', 'tab': 'Xブレース・コネクタ', 'group': 'コネクタ', 'label': 'コネクタ4 位置 (mm)', 'widget': 'entry'},
    {'id': 'foam_cut_kerf', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '融け幅 (Kerf, mm)', 'widget': 'entry'},
    {'id': 'foam_wire_dist', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'ワイヤー長 (mm)', 'widget': 'entry'},
    {'id': 'foam_offset_x', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'Offset X (mm)', 'widget': 'entry'},
    {'id': 'foam_offset_y', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'Offset Y (mm)', 'widget': 'entry'},
    {'id': 'foam_entry_x', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'Entry X (mm)', 'widget': 'entry'},
    {'id': 'foam_entry_y', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'Entry Y (mm)', 'widget': 'entry'},
    {'id': 'foam_feedrate', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '贈り速度 (Feedrate, mm/m)', 'widget': 'entry'},
    {'id': 'foam_start_move_cmd', 'type': 'str', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '開始位置移動', 'widget': 'combobox', 'values': ['G0', 'G1']},
    {'id': 'foam_start_feedrate', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '開始移動速度 (G1時, mm/m)', 'widget': 'entry'},
    {'id': 'foam_s_val', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '熱線出力 S値', 'widget': 'entry'},
    {'id': 'foam_target', 'type': 'str', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '切り出し対象', 'widget': 'combobox', 'values': ['Plank', 'TE Part']},
    {'id': 'foam_custom_plank_path', 'type': 'bool', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'カスタムプランクパス', 'widget': 'checkbutton'},
    {'id': 'plank_part_end', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '切り出し終了位置 (%)', 'widget': 'hidden'},
    {'id': 'plank_part_start', 'type': 'float', 'tab': 'Foam', 'group': 'フォームカッター', 'label': 'プランク切り出し範囲 (%)', 'widget': 'range_pair', 'linked_id': 'plank_part_end'},
    {'id': 'foam_simplify_te', 'type': 'bool', 'tab': 'Foam', 'group': 'フォームカッター', 'label': '後縁材を簡略化 (2自由度/中心翼型)', 'widget': 'checkbutton'},
    {'id': 'export_carbon_ribs', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'カーボンリブ', 'widget': 'checkbutton'},
    {'id': 'export_connectors', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'コネクタ', 'widget': 'checkbutton'},
    {'id': 'export_diag_spars', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '斜めコネクタ', 'widget': 'checkbutton'},
    {'id': 'jig_y_positions', 'type': 'str', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ジグ位置（カンマ区切り）', 'widget': 'entry'},
    {'id': 'jig_thickness', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ジグ厚み (mm)', 'widget': 'entry'},
    {'id': 'jig_extrude_align', 'type': 'str', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': '押し出し基準', 'widget': 'combobox', 'values': ['中心に合わせる', '根に合わせる', '端に合わせる']},
    {'id': 'jig_base_height', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ベース高さ (from Spar Hole)', 'widget': 'entry'},
    {'id': 'jig_base_thickness', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ベース厚み', 'widget': 'entry'},
    {'id': 'jig_base_chord_offset', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ベースコードオフセット (mm)', 'widget': 'entry'},
    {'id': 'jig_wall_thickness', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': '箱厚み', 'widget': 'entry'},
    {'id': 'jig_pillar_angle', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'ピラー角度 (deg)', 'widget': 'entry'},
    {'id': 'jig_main_spar_depth_pct', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': '主桁支持深さ (%)', 'widget': 'entry'},
    {'id': 'jig_rear_spar_depth_pct', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'リアスパ支持深さ (%)', 'widget': 'entry'},
    {'id': 'jig_align_spar_depth_pct', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': '位置合わせスパ支持深さ (%)', 'widget': 'entry'},
    {'id': 'jig_te_stopper_height', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': '後縁ストッパー高さ', 'widget': 'entry'},
    {'id': 'jig_slot_interval', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'スロット間隔', 'widget': 'entry'},
    {'id': 'jig_slot_width', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'スロット幅', 'widget': 'entry'},
    {'id': 'jig_slot_depth', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ設定', 'label': 'スロット深さ', 'widget': 'entry'},
    {'id': 'jig_cam_stepdown', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': '切込み深さ Stepdown (mm)', 'widget': 'hidden'},
    {'id': 'jig_cam_marking_act', 'type': 'bool', 'tab': 'Unknown', 'group': 'Unknown', 'label': '印字（マーキング彫刻）を行う', 'widget': 'hidden'},
    {'id': 'jig_cam_marking_depth', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': 'マーキング彫刻深さ (mm)', 'widget': 'hidden'},
    {'id': 'jig_cam_marking_feed', 'type': 'float', 'tab': 'Unknown', 'group': 'Unknown', 'label': 'マーキング送り速度 (mm/min)', 'widget': 'hidden'},
    {'id': 'jig_base_plate_length', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'プレート長さ L (mm)', 'widget': 'entry'},
    {'id': 'jig_base_plate_height', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'プレート高さ H (mm)', 'widget': 'entry'},
    {'id': 'jig_base_hole_dia', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '固定穴径 φ (mm)', 'widget': 'entry'},
    {'id': 'jig_base_hole_start_x', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '穴開始 X (mm)', 'widget': 'entry'},
    {'id': 'jig_base_hole_pitch_x', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '穴ピッチ X (mm)', 'widget': 'entry'},
    {'id': 'jig_base_hole_y1', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '穴高さ Y1 (mm)', 'widget': 'entry'},
    {'id': 'jig_base_hole_y2', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '穴高さ Y2 (mm)', 'widget': 'entry'},
    {'id': 'jig_base_slot1_x', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'スロット1中心 X (mm)', 'widget': 'entry'},
    {'id': 'jig_base_slot2_x', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'スロット2中心 X (mm)', 'widget': 'entry'},
    {'id': 'jig_base_slot_width', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'ベーススロット幅 (mm)', 'widget': 'entry'},
    {'id': 'jig_base_slot_depth', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': 'ベーススロット深さ (mm)', 'widget': 'entry'},
    {'id': 'jig_base_cf_offset', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '前桁基準オフセット (mm)', 'widget': 'entry'},
    {'id': 'jig_base_cm_offset', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '主桁基準オフセット (mm)', 'widget': 'entry'},
    {'id': 'jig_text_height', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグベース諸元（初期値ファイル）', 'label': '刻印文字高さ (mm)', 'widget': 'entry'},
    {'id': 'jig_foot_width', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ足諸元（初期値ファイル）', 'label': 'ジグ足幅 W (mm)', 'widget': 'entry'},
    {'id': 'jig_foot_height', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ足諸元（初期値ファイル）', 'label': 'ジグ足高さ H (mm)', 'widget': 'entry'},
    {'id': 'jig_foot_slot_width', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ足諸元（初期値ファイル）', 'label': '足スロット幅 (mm)', 'widget': 'entry'},
    {'id': 'jig_foot_slot_depth', 'type': 'float', 'tab': 'ジグ', 'group': 'ジグ足諸元（初期値ファイル）', 'label': '足スロット深さ (mm)', 'widget': 'entry'},
    {'id': 'export_film', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'フィルム', 'widget': 'checkbutton'},
    {'id': 'export_front_spar', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '位置合わせスパ', 'widget': 'checkbutton'},
    {'id': 'export_main_spar', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '主桁', 'widget': 'checkbutton'},
    {'id': 'export_plank', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'プランク', 'widget': 'checkbutton'},
    {'id': 'export_plank_sheet', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'シートプランク', 'widget': 'checkbutton'},
    {'id': 'export_rear_spar', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'リアスパ', 'widget': 'checkbutton'},
    {'id': 'export_rib_caps', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'リブキャップ', 'widget': 'checkbutton'},
    {'id': 'export_ribs', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'リブ', 'widget': 'checkbutton'},
    {'id': 'export_stringers', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'ストリンガー', 'widget': 'checkbutton'},
    {'id': 'export_te', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '後縁材', 'widget': 'checkbutton'},
    {'id': 'export_te_balsa', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '後縁バルサ', 'widget': 'checkbutton'},
    {'id': 'export_spar_balsa', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '桁穴バルサ', 'widget': 'checkbutton'},
    {'id': 'export_te_caps', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '後縁キャップ', 'widget': 'checkbutton'},
    {'id': 'export_xbrace_wires', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': 'Xブレース', 'widget': 'checkbutton'},
    {'id': 'export_joint_sleeves', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '接合部', 'widget': 'checkbutton'},
    {'id': 'export_custom_parts', 'type': 'bool', 'tab': 'Export3D', 'group': '出力部品', 'label': '外部DXFパーツ', 'widget': 'checkbutton'},
    {'id': 'mat_carbon_ribs', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'カーボンリブ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_connectors', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'コネクタ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_diag_spars', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '斜めコネクタ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_film', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'フィルム', 'widget': 'combobox', 'values': ['OPP Film (Clear)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'Default (Gray)']},
    {'id': 'mat_front_spar', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '位置合わせスパ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_js_cap', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'かんざしカーボンプレート', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_js_foam', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'かんざし充填材', 'widget': 'combobox', 'values': ['Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_js_skin', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'かんざし外皮', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_main_spar', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '主桁', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_plank', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'プランク', 'widget': 'combobox', 'values': ['Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_plank_sheet', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'シートプランク', 'widget': 'combobox', 'values': ['Ethylene Sheet (White)', 'Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Wood (Brown)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_rear_spar', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'リアスパ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_rib_caps', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'リブキャップ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_ribs', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'リブ', 'widget': 'combobox', 'values': ['Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_stringers', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'ストリンガー', 'widget': 'combobox', 'values': ['Wood (Brown)', 'Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_te', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '後縁材', 'widget': 'combobox', 'values': ['Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_te_balsa', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '後縁バルサ', 'widget': 'combobox', 'values': ['Wood (Brown)', 'Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_spar_balsa', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '桁穴バルサ', 'widget': 'combobox', 'values': ['Wood (Brown)', 'Styrofoam (Blue)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_te_caps', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': '後縁キャップ', 'widget': 'combobox', 'values': ['Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'Kevlar (Yellow)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'mat_xbrace_wires', 'type': 'str', 'tab': 'Export3D', 'group': '材質', 'label': 'Xブレース', 'widget': 'combobox', 'values': ['Kevlar (Yellow)', 'Carbon (Gloss)', 'Carbon (Semi-Gloss)', 'Styrofoam (Blue)', 'Wood (Brown)', 'Ethylene Sheet (White)', 'OPP Film (Clear)', 'Default (Gray)']},
    {'id': 'dxf_layer_rib_outline', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': 'リブ外形', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_holes', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': '丸穴', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_truss', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': 'トラス&Xブレース', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_plank', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': 'プランク', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_te_part', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': '後縁材', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_te_balsa', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': '後縁バルサ', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_spar_balsa', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': '桁穴バルサ', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_jig_outline', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': 'ジグ (on Rib)', 'widget': 'checkbutton'},
    {'id': 'dxf_layer_chord_line', 'type': 'bool', 'tab': 'DXF', 'group': 'レイヤー', 'label': 'コード線', 'widget': 'checkbutton', 'default': True},
    {'id': 'dxf_all_in_one', 'type': 'bool', 'tab': 'DXF', 'group': 'Options', 'label': 'All in one DXF', 'widget': 'checkbutton'},
    {'id': 'dxf_output_target', 'type': 'str', 'tab': 'DXF', 'group': 'Options', 'label': '出力対象', 'widget': 'combobox', 'values': ['すべて', 'リブのみ', 'リブ全種', 'ジグのみ', 'カーボンのみ', '後縁バルサのみ', '桁穴バルサのみ']},
    {'id': 'safe_margin_var', 'type': 'bool', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Safe Margin', 'widget': 'checkbutton'},
]

SINGLE_PARAMS_SCHEMA = [
    {'id': 'file1_path', 'type': 'str', 'tab': '翼全体', 'group': 'Airfoils', 'label': 'Airfoil 1 (Root)', 'widget': 'file'},
    {'id': 'file2_path', 'type': 'str', 'tab': '翼全体', 'group': 'Airfoils', 'label': 'Airfoil 2 (Tip)', 'widget': 'file'},
    {'id': 'blend_ratio_pct', 'type': 'float', 'tab': '翼全体', 'group': 'Geometry', 'label': 'Blend Ratio (%)', 'widget': 'entry'},
    {'id': 'spar_pos_pct', 'type': 'float', 'tab': '翼全体', 'group': 'Geometry', 'label': 'Spar Pos (%)', 'widget': 'entry'},
    {'id': 'chord_length', 'type': 'float', 'tab': '翼全体', 'group': 'Geometry', 'label': 'Chord Length (mm)', 'widget': 'entry'},
    {'id': 'washout_deg', 'type': 'float', 'tab': '翼全体', 'group': 'Geometry', 'label': 'Washout/Incidence (deg)', 'widget': 'entry'},
    {'id': 'le_interp_active', 'type': 'bool', 'tab': '翼全体', 'group': '前縁補完', 'label': 'Active', 'widget': 'checkbutton'},
    {'id': 'le_interp_range', 'type': 'float', 'tab': '翼全体', 'group': '前縁補完', 'label': 'Range ±(%)', 'widget': 'entry'},
    {'id': 'le_interp_divisions', 'type': 'int', 'tab': '翼全体', 'group': '前縁補完', 'label': 'Divisions', 'widget': 'entry'},
    {'id': 'spar_hole_dia', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': 'Outer Dia (mm)', 'widget': 'entry'},
    {'id': 'spar_dx', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': 'Pos dX (mm)', 'widget': 'entry'},
    {'id': 'spar_dy', 'type': 'float', 'tab': '桁', 'group': '主桁', 'label': 'Pos dY (mm)', 'widget': 'entry'},
    {'id': 'bolt1_dia', 'type': 'float', 'tab': '桁', 'group': 'Bolt 1', 'label': 'Dia (mm)', 'widget': 'entry'},
    {'id': 'bolt1_dx', 'type': 'float', 'tab': '桁', 'group': 'Bolt 1', 'label': 'Pos dX (mm)', 'widget': 'entry'},
    {'id': 'bolt1_dy', 'type': 'float', 'tab': '桁', 'group': 'Bolt 1', 'label': 'Pos dY (mm)', 'widget': 'entry'},
    {'id': 'bolt2_dia', 'type': 'float', 'tab': '桁', 'group': 'Bolt 2', 'label': 'Dia (mm)', 'widget': 'entry'},
    {'id': 'bolt2_dx', 'type': 'float', 'tab': '桁', 'group': 'Bolt 2', 'label': 'Pos dX (mm)', 'widget': 'entry'},
    {'id': 'bolt2_dy', 'type': 'float', 'tab': '桁', 'group': 'Bolt 2', 'label': 'Pos dY (mm)', 'widget': 'entry'},
    {'id': 'plank_start', 'type': 'str', 'tab': 'Plank TE', 'group': 'プランク', 'label': 'Actual Range (%)', 'widget': 'range_pair', 'linked_id': 'plank_end'},
    {'id': 'plank_end', 'type': 'float', 'tab': 'Plank TE', 'group': 'プランク', 'label': 'Actual End (%)', 'widget': 'hidden'},
    {'id': 'plank_thick', 'type': 'float', 'tab': 'Plank TE', 'group': 'プランク', 'label': 'Thickness (mm)', 'widget': 'entry'},
    {'id': 'te_cut', 'type': 'float', 'tab': 'Plank TE', 'group': 'TE Cut', 'label': 'Cut from TE Edge (mm)', 'widget': 'entry'},
    {'id': 'te_overlap', 'type': 'float', 'tab': 'Plank TE', 'group': 'TE Cut', 'label': 'Overlap with TE (mm)', 'widget': 'entry'},
    {'id': 'base_truss_angle', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Base Truss Angle', 'widget': 'entry'},
    {'id': 'beam_width', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Beam Width (mm)', 'widget': 'entry'},
    {'id': 'margin_outer', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Outer Margin (mm)', 'widget': 'entry'},
    {'id': 'margin_spar', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Spar Margin (mm)', 'widget': 'entry'},
    {'id': 'margin_bolt', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Bolt Margin (mm)', 'widget': 'entry'},
    {'id': 'min_hole_dia', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Min Hole Dia (mm)', 'widget': 'entry'},
    {'id': 'truss_fillet', 'type': 'float', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Truss Fillet R (mm)', 'widget': 'entry'},
    {'id': 'truss_front_n', 'type': 'int', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Front Truss N', 'widget': 'entry'},
    {'id': 'truss_rear_n', 'type': 'int', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Rear Truss N', 'widget': 'entry'},
    {'id': 'truss_scale_front', 'type': 'str', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Front Truss Scale(csv)', 'widget': 'entry'},
    {'id': 'truss_scale_rear', 'type': 'str', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Rear Truss Scale(csv)', 'widget': 'entry'},
    {'id': 'safe_margin_var', 'type': 'bool', 'tab': 'リブ', 'group': 'Truss & Margins', 'label': 'Safe Margin', 'widget': 'checkbutton'},
    {'id': 'jig_y_positions', 'type': 'str', 'tab': 'ジグ', 'group': 'Positions', 'label': 'Y Pos (%, comma sep)', 'widget': 'entry'},
    {'id': 'dxf_layer', 'type': 'str', 'tab': 'DXF', 'group': 'Export Settings', 'label': 'Target Layer', 'widget': 'entry'},
    {'id': 'dxf_output_target', 'type': 'str', 'tab': 'DXF', 'group': 'Export Settings', 'label': 'Output Target', 'widget': 'combobox', 'values': ['リブ', 'ジグ']},
    {'id': 'cnc_bit_dia', 'type': 'float', 'tab': 'CNC', 'group': 'Machine', 'label': 'Bit Dia (mm)', 'widget': 'entry'},
    {'id': 'cnc_feed_xy', 'type': 'int', 'tab': 'CNC', 'group': 'Machine', 'label': 'Feed XY (mm/min)', 'widget': 'entry'},
    {'id': 'cnc_feed_z', 'type': 'int', 'tab': 'CNC', 'group': 'Machine', 'label': 'Feed Z (mm/min)', 'widget': 'entry'},
    {'id': 'cnc_z_safe', 'type': 'float', 'tab': 'CNC', 'group': 'Machine', 'label': 'Z Safe (mm)', 'widget': 'entry'},
    {'id': 'cnc_z_cut', 'type': 'float', 'tab': 'CNC', 'group': 'Machine', 'label': 'Z Cut (mm)', 'widget': 'entry'},
    {'id': 'cnc_z_step', 'type': 'float', 'tab': 'CNC', 'group': 'Machine', 'label': 'Z Step (mm)', 'widget': 'entry'},
    {'id': 'cnc_spindle', 'type': 'str', 'tab': 'CNC', 'group': 'Machine', 'label': 'Spindle CMD', 'widget': 'entry'},
]

# ==============================================================================
# 初期値適用済みパラメータリスト (後方互換用)
# 初期値設定ファイルが存在する場合はその値、存在しない場合は empty (空値)
# ==============================================================================
_INITIAL_DEFAULTS = load_default_params()
BATCH_PARAMS = apply_defaults_to_spec(BATCH_PARAMS_SCHEMA, _INITIAL_DEFAULTS)
SINGLE_PARAMS = apply_defaults_to_spec(SINGLE_PARAMS_SCHEMA, _INITIAL_DEFAULTS)
