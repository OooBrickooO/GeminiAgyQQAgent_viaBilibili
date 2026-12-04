"""
social/memes.py — 本地表情包仓库管理

管理 memes.json 与 memes/ 目录：入库、检索、概要与列表。
"""
import os
import json
import uuid
import datetime
import random
import asyncio
import re
import threading
from pathlib import Path
from social import vector_store as vectors
from social.sandbox_storage import save_json, state_lock
from config import AGENT_NAME, MEMES_DIR, MEMES_FILE

_MEME_LOCK = threading.Lock()


def get_all_memes_summary(limit: int = 6, brief_mode: bool = True) -> str:
    """
    获取已收藏表情包仓库的简要概要（供 Prompt 注入）。
    - brief_mode=True（默认）：仅注入总数量与简短标签名（不含长描述），
      避免表情包画面长描述在首轮唤醒时臃肿或触发云端预审误判；
    - brief_mode=False：包含标签与描述。
    """
    if os.path.exists(MEMES_FILE):
        try:
            with open(MEMES_FILE, "r", encoding="utf-8") as f:
                memes = json.load(f)
                if memes:
                    items = []
                    for m in memes[-limit:]:
                        tag = m.get("tag", "表情")
                        if brief_mode:
                            items.append(f"【{tag}】")
                        else:
                            desc = m.get("description", "")
                            items.append(f"【{tag}】({desc})")
                    return (
                        f"【{AGENT_NAME}已收藏表情包仓库（共{len(memes)}张，可用 send_meme(tag_or_desc=...) 发送，或调 manage_meme_vault(action='list') 查看全部）】：\n"
                        f"近期常用标签：{' | '.join(items)}"
                    )
        except Exception:
            pass
    return ""


def list_all_memes(*, strict=False) -> list:
    """返回全部表情包列表"""
    if os.path.exists(MEMES_FILE):
        try:
            with open(MEMES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and all(isinstance(m, dict) for m in data):
                return data
            raise ValueError("invalid meme catalog")
        except Exception:
            if strict:
                raise
    return []


def _file_md5(path: str) -> str:
    """计算文件 MD5，失败返回空串"""
    import hashlib
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def find_meme_by_md5(md5: str) -> dict | None:
    """按文件内容 MD5 在仓库中查重；旧记录缺少 md5 字段时按其物理文件惰性补算"""
    if not md5:
        return None
    for m in list_all_memes():
        stored = m.get("md5")
        if not stored:
            fn = m.get("filename")
            if fn:
                stored = _file_md5(os.path.join(MEMES_DIR, fn))
        if stored and stored == md5:
            return m
    return None


def save_meme_record(local_img_path: str, tag: str, description: str, *, source_scene="local_only") -> dict:
    """将图片正式收录进表情包仓库，返回新记录；若仓库已存在内容完全相同的图片，则直接复用已有记录（不重复拷盘）"""
    with state_lock(MEMES_FILE, _MEME_LOCK):
        return _save_meme(local_img_path, tag, description, source_scene)


def _save_meme(local_img_path, tag, description, source_scene):
    import shutil

    memes = list_all_memes(strict=True)
    md5 = _file_md5(local_img_path)
    existing = find_meme_by_md5(md5)
    if existing:
        return {**existing, "_duplicate": True}

    meme_id = f"meme_{uuid.uuid4().hex[:8]}"
    ext = os.path.splitext(local_img_path)[1] or ".jpg"
    target_filename = f"{meme_id}{ext}"
    target_path = os.path.join(MEMES_DIR, target_filename)

    shutil.copy2(local_img_path, target_path)

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    new_item = {
        "id": meme_id,
        "filename": target_filename,
        "tag": tag.strip(),
        "description": description.strip(),
        "created_at": now_str,
        "use_count": 0,
        "source_scene": source_scene,
        "md5": md5
    }
    memes.append(new_item)

    save_json(MEMES_FILE, memes)

    return new_item


def _image_candidates():
    directory = Path(MEMES_DIR)
    try:
        records = {m["filename"]: m for m in list_all_memes(strict=True) if m.get("filename")}
    except (ValueError, OSError):
        return []
    if not directory.is_dir():
        return []
    images = []
    legacy_groups = None
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in {
            ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif"
        }:
            continue
        record = records.get(path.name)
        if record is None:
            if re.fullmatch(r"meme_[0-9a-f]{8}", path.stem):
                # 可能是删除中断、清单缺失的私聊收藏，不能改标为手工公开素材。
                continue
            # 手工放入 memes/ 的表情包本身是 1B 明列的公开素材。
            record = {"id": path.name, "filename": path.name, "tag": path.stem, "source_scene": "local_memes"}
        elif "source_scene" not in record:
            # 旧版也可从私聊收藏。只从图片池中已知的原始群图恢复其公开来源。
            if legacy_groups is None:
                from social.image_vault import IMAGE_VAULT, load_image_vault
                load_image_vault()
                legacy_groups = {}
                for item in IMAGE_VAULT.values():
                    if item.get("md5"):
                        legacy_groups.setdefault(item["md5"], set()).add(item.get("source_scene") or "local_only")
            md5 = record.get("md5") or _file_md5(path)
            origins = legacy_groups.get(md5)
            if not origins or not all(s.startswith("group_") and vectors.public_context(s) for s in origins):
                continue
            record = {**record, "source_scene": sorted(origins)[0]}
        if vectors.public_context(record["source_scene"]):
            images.append(record)
    return images


async def index_meme_images(records=None):
    """按文件内容增量索引；每张图各占一个 Content，失败的批次下次重试。"""
    records = await asyncio.to_thread(_image_candidates) if records is None else records
    known = vectors.indexed_hashes("memes_img")
    batches = {}
    for record in records:
        scene = record.get("source_scene")
        name = record["filename"]
        path = Path(MEMES_DIR) / name
        if Path(name).name != name or path.is_symlink() or not vectors.public_context(scene):
            continue
        try:
            data = await asyncio.to_thread(path.read_bytes)
            digest = vectors.content_hash(data)
            if known.get(record["id"]) == digest:
                continue
            if record["id"] in known:
                vectors.delete_vector("memes_img", record["id"])
            part = await asyncio.to_thread(vectors.image_part, data)
        except OSError:
            continue
        if part:
            batch = batches.setdefault(scene, [])
            batch.append((record["id"], digest, part, path))
            if len(batch) == 4:
                if not await _embed_meme_batch(scene, batch):
                    return
                batch.clear()
    for scene, batch in batches.items():
        if batch:
            await _embed_meme_batch(scene, batch)


async def _embed_meme_batch(scene, batch):
    embedded = await vectors.embed([part for _, _, part, _ in batch], scene)
    with state_lock(MEMES_FILE, _MEME_LOCK):
        for (item_id, digest, _, path), vec in zip(batch, embedded):
            if path.is_file() and not path.is_symlink():
                vectors.upsert_vector("memes_img", item_id, digest, vec)
    return bool(embedded)


async def search_meme_images(description, scene, top_k=5):
    if not description.strip() or not vectors.public_context(scene):
        return []
    records = await asyncio.to_thread(_image_candidates)
    if not records:
        return []
    await index_meme_images(records)
    by_id = {m["id"]: m for m in records}
    if not by_id.keys() & vectors.indexed_hashes("memes_img").keys():
        return []
    query = await asyncio.to_thread(vectors.query_vector, description, scene)
    hits = vectors.search_topk("memes_img", query, top_k, -1., item_ids=by_id)
    return [(by_id[i], score) for i, score in hits]


def find_meme_by_keyword(tag_or_desc: str = "", *, random_fallback=True) -> dict:
    """按标签或描述关键词模糊检索表情包，未找到则随机"""
    memes = list_all_memes()
    if not memes:
        return None

    target_meme = None
    if tag_or_desc:
        kw = tag_or_desc.lower().strip()
        # 优先精准匹配 tag
        for m in memes:
            if kw in m.get("tag", "").lower() or m.get("tag", "").lower() in kw:
                target_meme = m
                break
        # 其次匹配 description
        if not target_meme:
            for m in memes:
                if kw in m.get("description", "").lower():
                    target_meme = m
                    break

    if not target_meme and random_fallback:
        target_meme = random.choice(memes)

    return target_meme


def increment_meme_use_count(meme_item: dict):
    """增加指定表情包的使用计数并落盘"""
    with state_lock(MEMES_FILE, _MEME_LOCK):
        memes = list_all_memes()
        for m in memes:
            if m.get("id") == meme_item.get("id"):
                m["use_count"] = m.get("use_count", 0) + 1
                save_json(MEMES_FILE, memes)
                break


def delete_meme_record(identifier: str) -> dict | None:
    """根据 ID 或标签删除指定的表情包，并删除对应物理图片"""
    with state_lock(MEMES_FILE, _MEME_LOCK):
        return _delete_meme(identifier)


def _delete_meme(identifier):
    if not os.path.exists(MEMES_FILE):
        return None
    try:
        with open(MEMES_FILE, "r", encoding="utf-8") as f:
            memes = json.load(f)
    except Exception:
        return None

    clean_id = identifier.strip().lower()
    target_idx = None
    target_meme = None
    for idx, m in enumerate(memes):
        if m.get("id", "").lower() == clean_id or m.get("tag", "").lower() == clean_id:
            target_idx = idx
            target_meme = m
            break

    if target_idx is not None and target_meme:
        memes.pop(target_idx)
        save_json(MEMES_FILE, memes)

        # 同步删除本地物理文件
        try:
            filename = target_meme.get("filename")
            if filename:
                p = os.path.join(MEMES_DIR, filename)
                if os.path.exists(p):
                    os.remove(p)
        except Exception:
            pass
        vectors.delete_vector("memes_img", target_meme["id"])
        return target_meme
    return None

