"""每个 Agent 独立的公开记忆索引。云端不可用时由调用方继续本地检索。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import closing, contextmanager
import hashlib
import io
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time

import numpy as np

from config import DATA_DIR
from core import free_api_gateway as gateway
from core.decision_gates import public_message_text

DB_PATH = Path(DATA_DIR) / "semantic_vectors.db"
DIM = 768
_QUERY_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="memory-query")
_QUERY_LOCK = threading.Lock()
_queries = {}
_pending = set()
_log = logging.getLogger(__name__)


def locked_scene():
    kind = os.environ.get("QQ_LOCKED_TARGET_TYPE", "").strip()
    target = os.environ.get("QQ_LOCKED_TARGET_ID", "").strip()
    return f"{kind}_{target}" if kind else ""


def memory_scene(source_scene, target_id):
    """持久化真实私聊来源，避免后续会话把同一条记录重新标为公开。"""
    physical = locked_scene()
    if physical.startswith("private"):
        return physical
    if source_scene or physical:
        return str(source_scene or physical).strip()
    target = str(target_id)
    return target if target.startswith("group_") and target != "group_common" else ""


def public_context(scene, target_id=""):
    """来源、物理会话、显式通道目标都要允许。数字人物 ID 本身不能证明来源公开。"""
    scene = str(scene or "").strip()
    target = str(target_id or "").strip()
    physical = locked_scene()
    if not scene or any(s.startswith("private") for s in (scene, target, physical)):
        return None
    ctx = {"source_scene": scene, "chat_id": physical or scene}
    if (target.startswith(("group_", "bili_")) and target not in ("group_common", "bili_surf")
            and not gateway.is_cloud_free_tier_allowed(chat_id=target)):
        return None
    return ctx if gateway.is_cloud_free_tier_allowed(**ctx) else None


@contextmanager
def _database():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH, timeout=3)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS vectors (
            namespace TEXT NOT NULL, item_id TEXT NOT NULL, text_hash TEXT NOT NULL,
            dim INTEGER NOT NULL CHECK(dim=768), vec_blob BLOB NOT NULL CHECK(length(vec_blob)=3072),
            updated_at REAL NOT NULL, PRIMARY KEY(namespace, item_id))""")
        yield db


def _unit(vec):
    value = np.asarray(vec, dtype="<f4")
    norm = float(np.linalg.norm(value))
    if value.shape != (DIM,) or not np.isfinite(norm) or norm <= 0:
        raise ValueError("expected a finite, nonzero 768-dimensional vector")
    return (value / norm).astype("<f4", copy=False)


def content_hash(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def upsert_vector(namespace, item_id, text_hash, vec):
    blob = _unit(vec).tobytes()
    try:
        with _database() as db:
            db.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?, ?, ?)",
                       (namespace, str(item_id), text_hash, DIM, blob, time.time()))
        return True
    except (OSError, sqlite3.Error) as exc:
        _log.warning("向量写入失败 (%s)", type(exc).__name__)
        return False


def delete_vector(namespace, item_id):
    if DB_PATH.is_file():
        try:
            with _database() as db:
                db.execute("DELETE FROM vectors WHERE namespace=? AND item_id=?", (namespace, str(item_id)))
        except (OSError, sqlite3.Error) as exc:
            _log.warning("向量删除失败 (%s)", type(exc).__name__)


def indexed_hashes(namespace):
    if DB_PATH.is_file():
        try:
            with _database() as db:
                return dict(db.execute("SELECT item_id, text_hash FROM vectors WHERE namespace=?", (namespace,)))
        except (OSError, sqlite3.Error):
            pass
    return {}


def get_vector(namespace, item_id):
    if DB_PATH.is_file():
        try:
            with _database() as db:
                row = db.execute("SELECT vec_blob FROM vectors WHERE namespace=? AND item_id=?",
                                 (namespace, str(item_id))).fetchone()
                if row and len(row[0]) == DIM * 4:
                    return np.frombuffer(row[0], dtype="<f4")
        except (OSError, sqlite3.Error):
            pass
    return None


def search_topk(namespace, query_vec, top_k=5, min_score=0., *, item_ids=None):
    """先限制可见候选，再按余弦排序，返回 [(item_id, score), ...]。"""
    if query_vec is None or top_k <= 0 or not DB_PATH.is_file():
        return []
    query = _unit(query_vec)
    eligible = None if item_ids is None else {str(i) for i in item_ids}
    hits = []
    try:
        with _database() as db:
            rows = db.execute("SELECT item_id, vec_blob FROM vectors WHERE namespace=? AND dim=?",
                              (namespace, DIM))
            while batch := rows.fetchmany(256):
                batch = [(i, b) for i, b in batch if len(b) == DIM * 4 and (eligible is None or i in eligible)]
                if batch:
                    matrix = np.frombuffer(b"".join(b for _, b in batch), dtype="<f4").reshape(-1, DIM)
                    scores = np.clip(matrix @ query, -1., 1.)
                    hits.extend((i, float(s)) for (i, _), s in zip(batch, scores) if s >= min_score)
    except (OSError, sqlite3.Error):
        return []
    hits.sort(key=lambda hit: (-hit[1], hit[0]))
    return hits[:top_k]


def find_near_duplicate(namespace, vec, threshold, *, item_ids=None):
    hits = search_topk(namespace, vec, 1, threshold, item_ids=item_ids)
    return hits[0] if hits else None


async def embed(items, scene, target_id="", *, title="", query=False, timeout=20.):
    ctx = public_context(scene, target_id)
    if not items or ctx is None:
        return []
    try:
        result = await gateway.embed_items(items, output_dim=DIM, is_query=query, title=title,
                                           privacy_ctx=ctx, timeout_sec=timeout)
        if result.get("ok") and len(result["vectors"]) == len(items):
            return [_unit(v) for v in result["vectors"]]
    except Exception as exc:
        _log.warning("Embedding 已降级 (%s)", type(exc).__name__)
    return []


def query_vector(text, scene, target_id="", *, prompt=False):
    """同步提示词入口共用一次查询，并为本轮 L2/L3 共设等待上限。"""
    if not public_context(scene, target_id):
        return None
    # 引用展开来自没有通道元数据的旧缓存。
    text = public_message_text(text)
    if not text:
        return None
    key = (scene, content_hash(text))
    now = time.monotonic()
    with _QUERY_LOCK:
        for old in [k for k, (t, _) in _queries.items() if now - t > 20]:
            del _queries[old]
        if key not in _queries:
            if len(_queries) >= 96:
                return None
            future = _QUERY_POOL.submit(lambda: asyncio.run(embed([text], scene, target_id, query=True,
                                                                 timeout=6. if prompt else 15.)))
            _queries[key] = (now, future)
        started, future = _queries[key]
    try:
        budget = 4. if prompt else 16.
        result = future.result(timeout=max(0., started + budget - time.monotonic()))
        return result[0] if result else None
    except FutureTimeout:
        return None


def schedule(coro):
    """后台 worker 中异步补索引；没有事件循环的调用在返回前完成。"""
    async def safe_index():
        try:
            return await coro
        except Exception as exc:
            _log.warning("本次索引未完成 (%s)", type(exc).__name__)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(safe_index())
    task = loop.create_task(safe_index())
    _pending.add(task)
    task.add_done_callback(_pending.discard)


def image_part(data):
    """验证真实图像格式，将动图首帧及不支持的格式转换成 PNG。"""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format in ("JPEG", "PNG") and len(data) <= 4_000_000:
                im.verify()
                return data, "image/jpeg" if im.format == "JPEG" else "image/png"
            im.thumbnail((1280, 1280))
            output = io.BytesIO()
            im.convert("RGBA").save(output, format="PNG")
            return output.getvalue(), "image/png"
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
