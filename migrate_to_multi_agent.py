# -*- coding: utf-8 -*-
"""
migrate_to_multi_agent.py — V5.4.x 单体数据迁移至 V5.5 B1 多 Agent 目录结构脚本

功能：
  1. 确保 agents/mi/ 与 agents/sister/ 的 profile.json 和 persona.md 已创建；
  2. 将仓库根目录下的旧版弥酱个人状态文件、数据库、缓存目录及 logs/ 迁移至 agents/mi/data/ 与 agents/mi/logs/；
  3. 保留全局共享资源（today_hot_trends.json、music/）在根目录不动；
  4. 默认执行 --dry-run，加 --execute 才会真正写入/移动；支持 --copy 保留原文件副本以便回滚验证。
"""
import argparse
import os
import shutil
import sys

from core.agent_profile import BASE_DIR, ensure_default_agent_files

LEGACY_ROOT_FILES = [
    "allowed_groups.json",
    "bot_whitelist.json",
    "user_profiles.json",
    "image_vault.json",
    "memes.json",
    "qzone_history.json",
    "seen_friend_feeds.json",
    "qzone_special_care.json",
    "qzone_observer_state.json",
    "chat_state.json",
    "muted_users.json",
    "bili_credential.json",
    "today_bili_feed.json",
    "seen_bili_videos.json",
    "bili_inbox_state.json",
    "bili_dynamic_history.json",
    "bili_comment_history.json",
    "mood_state.json",
    "libido_state.json",
    "mid_term_memory.json",
    "long_term_memory.db",
    "long_term_memory.db-wal",
    "long_term_memory.db-shm",
    "omikuji_daily.json",
    "omikuji_daily_state.json",
    "board_games_state.json",
    "deskpet_state.json",
    "mcp_activity.log",
]

LEGACY_ROOT_DIRS = [
    "image_cache",
    "memes",
    "bili_notes",
    "memory_archive",
]

SHARED_KEEP_NAMES = [
    "today_hot_trends.json",
    "music",
]


def _transfer_file(src: str, dst: str, copy_mode: bool, overwrite: bool, execute: bool) -> str:
    if os.path.exists(dst) and not overwrite:
        return "skip_exists"
    if not execute:
        return "copy" if copy_mode else "move"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and overwrite:
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        else:
            os.remove(dst)
    if copy_mode:
        shutil.copy2(src, dst)
        return "copied"
    shutil.move(src, dst)
    return "moved"


def _migrate_dir_contents(src_dir: str, dst_dir: str, copy_mode: bool, overwrite: bool, execute: bool) -> list[tuple[str, str, str]]:
    actions = []
    if not os.path.isdir(src_dir):
        return actions
    for root, dirs, files in os.walk(src_dir):
        rel = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel == "." else os.path.join(dst_dir, rel)
        if execute:
            os.makedirs(target_root, exist_ok=True)
        for fname in sorted(files):
            if fname == ".gitkeep":
                continue
            src_file = os.path.join(root, fname)
            dst_file = os.path.join(target_root, fname)
            status = _transfer_file(src_file, dst_file, copy_mode, overwrite, execute)
            actions.append((status, src_file, dst_file))
    if execute and not copy_mode:
        # 清理空子目录（保留 src_dir 本身如果含 .gitkeep 或按原样留空壳避免影响其他脚本）
        for root, dirs, files in os.walk(src_dir, topdown=False):
            if root == src_dir:
                continue
            try:
                if not os.listdir(root):
                    os.rmdir(root)
            except OSError:
                pass
    return actions


def migrate(
    base_dir: str = BASE_DIR,
    agent_id: str = "mi",
    execute: bool = False,
    copy_mode: bool = False,
    overwrite: bool = False,
) -> dict:
    """将根目录历史个人数据迁移到 agents/<agent_id>/data 与 agents/<agent_id>/logs。"""
    ensure_default_agent_files(overwrite=False, base_dir=base_dir)

    agent_root = os.path.join(base_dir, "agents", agent_id)
    target_data_dir = os.path.join(agent_root, "data")
    target_logs_dir = os.path.join(agent_root, "logs")
    if execute:
        os.makedirs(target_data_dir, exist_ok=True)
        os.makedirs(target_logs_dir, exist_ok=True)

    summary = {
        "base_dir": base_dir,
        "agent_id": agent_id,
        "execute": execute,
        "copy_mode": copy_mode,
        "files": [],
        "dir_entries": [],
        "log_entries": [],
        "shared_kept": [name for name in SHARED_KEEP_NAMES if os.path.exists(os.path.join(base_dir, name))],
    }

    for fname in LEGACY_ROOT_FILES:
        src = os.path.join(base_dir, fname)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(target_data_dir, fname)
        status = _transfer_file(src, dst, copy_mode, overwrite, execute)
        summary["files"].append((status, src, dst))

    for dname in LEGACY_ROOT_DIRS:
        src_dir = os.path.join(base_dir, dname)
        dst_dir = os.path.join(target_data_dir, dname)
        summary["dir_entries"].extend(_migrate_dir_contents(src_dir, dst_dir, copy_mode, overwrite, execute))

    src_logs = os.path.join(base_dir, "logs")
    summary["log_entries"].extend(_migrate_dir_contents(src_logs, target_logs_dir, copy_mode, overwrite, execute))

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy single-agent data into agents/<id>/data & logs.")
    parser.add_argument("--agent", default="mi", help="Target agent ID for legacy data (default: mi)")
    parser.add_argument("--execute", action="store_true", help="Actually move/copy files (without this flag, only dry-run preview)")
    parser.add_argument("--copy", action="store_true", help="Copy files instead of moving them")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing target files")
    parser.add_argument("--base-dir", default=BASE_DIR, help="Override repository base dir (for testing)")
    args = parser.parse_args()

    res = migrate(
        base_dir=os.path.abspath(args.base_dir),
        agent_id=args.agent,
        execute=args.execute,
        copy_mode=args.copy,
        overwrite=args.overwrite,
    )

    mode_label = "EXECUTE" if args.execute else "DRY-RUN"
    print(f"=== V5.5 Multi-Agent Migration [{mode_label}] (target agent: {res['agent_id']}) ===")
    print(f"Base dir: {res['base_dir']}")
    print(f"Shared kept in root: {', '.join(res['shared_kept']) or '(none)'}")

    all_ops = res["files"] + res["dir_entries"] + res["log_entries"]
    if not all_ops:
        print("No legacy files/logs found to migrate.")
    else:
        for status, src, dst in all_ops:
            rel_src = os.path.relpath(src, res["base_dir"])
            rel_dst = os.path.relpath(dst, res["base_dir"])
            print(f"  [{status}] {rel_src} -> {rel_dst}")

    if not args.execute:
        print("\nDry-run complete. Re-run with --execute to perform migration:")
        print("  python migrate_to_multi_agent.py --execute")
    else:
        print("\nMigration complete! Suggested next steps:")
        print("  1. Edit agents/sister/profile.json (and sister's qq in agents/mi/profile.json) with Sister's bot_qq & OneBot ports (e.g. 8302/8303).")
        print("  2. Test both agents:")
        print("       python bot_daemon.py --agent mi")
        print("       python bot_daemon.py --agent sister")
        print("  3. Unified WebUI remains single-instance:")
        print("       python webui/server.py")
        print("  4. Systemd multi-instance deployment: cp deploy/qqagent@.service /etc/systemd/system/ && systemctl enable --now qqagent@mi qqagent@sister")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
