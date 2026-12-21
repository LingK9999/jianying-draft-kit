# -*- coding: utf-8 -*-
"""
轨道查询 + 素材索引构建。
操作对象是纯 dict/list，不强制依赖 Draft 类。
"""
import json
import re


def find_tracks(tracks, type=None, flag=None, name=None):
    """多条件轨道筛选（AND 逻辑）。

    Args:
        tracks: 轨道列表
        type: 按 type 字段筛选 (如 'video', 'text')
        flag: 按 flag 字段筛选 (如 0, 1, 2)
        name: 按 name 字段筛选

    Returns:
        匹配的轨道列表
    """
    results = []
    for t in tracks:
        if type is not None and t.get("type") != type:
            continue
        if flag is not None and t.get("flag") != flag:
            continue
        if name is not None and t.get("name") != name:
            continue
        results.append(t)
    return results


def get_segments(tracks, type=None, flag=None, name=None):
    """获取匹配轨道上的所有 segment，扁平化返回。"""
    result = []
    for t in find_tracks(tracks, type, flag, name):
        result.extend(t.get("segments", []))
    return result


def build_material_index(materials):
    """一次遍历 materials，建立 {material_id: material} 索引。

    后续 O(1) 查找，替代各脚本里反复的 O(n) 遍历。
    """
    idx = {}
    for _key, items in materials.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and "id" in item:
                idx[item["id"]] = item
    return idx


def text_by_index(idx, material_id):
    """通过索引快速获取字幕文本。（配合 build_material_index 使用）"""
    mat = idx.get(material_id)
    if mat is None:
        return ""
    raw = mat.get("content", "")
    return _extract_text(raw)


def _extract_text(raw):
    """内部实现，与 lib.utils.extract_text_content 相同逻辑。"""
    if not raw:
        return ""
    if raw.startswith("{"):
        try:
            return json.loads(raw).get("text", "")
        except (json.JSONDecodeError, KeyError):
            pass
    return re.sub(r"<[^>]+>", "", raw).strip()
