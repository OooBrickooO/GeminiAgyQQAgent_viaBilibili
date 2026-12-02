"""
log.py — 多 Agent QQAgent 分类与流式日志监控控制台

用法：
  python log.py [mode] [--agent mi|sister] [-n 30]
  python log.py --list-agents
"""
import argparse
import os
import sys
import time

from core.agent_profile import DEFAULT_AGENT_ID, list_available_agents, load_agent_profile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MODES = {
    "all": {
        "file": "all.log",
        "title": "🌟 全局混合流 (全部日志一起看)",
        "desc": "无过滤，原汁原味展示所有守护进程与模块日志"
    },
    "think": {
        "file": "thought.log",
        "title": "💭 思维心流 (思考脉搏与CoT)",
        "desc": "只看在想什么、思考耗时、模型启停与推理完成"
    },
    "thought": {
        "file": "thought.log",
        "title": "💭 思维心流 (别名)",
        "desc": "同 think"
    },
    "chat": {
        "file": "chat.log",
        "title": "📩 聊天与群交互 (消息/防抖/加压)",
        "desc": "只看群聊/私聊消息接收、防抖聚合与压力变化"
    },
    "bili": {
        "file": "bili.log",
        "title": "🏄 B站冲浪生态 (视频/打分/手账/安利)",
        "desc": "只看后台B站摸鱼探索、字幕热评抽取、打分与分享安利"
    },
    "tool": {
        "file": "tool.log",
        "title": "⚙️ 工具调用与动作执行 (MCP Tools)",
        "desc": "只看大模型实际调用的发信、发图、点赞、评论等动作"
    },
    "mcp": {
        "file": "tool.log",
        "title": "⚙️ 工具调用 (别名)",
        "desc": "同 tool"
    },
    "error": {
        "file": "error.log",
        "title": "⚠️ 告警与异常 (错误/超时/风控拦截)",
        "desc": "只看异常报错、安全拦截、超时斩首与故障信息"
    },
    "deskpet": {
        "file": "deskpet.log",
        "title": "🐾 桌宠专属日志 (DeskPet / desktop_master)",
        "desc": "桌宠事件、看屏吐槽、pet_* 工具与桌宠回合推理输出（不进入全局滚动日志）"
    },
    "pet": {
        "file": "deskpet.log",
        "title": "🐾 桌宠专属日志 (别名)",
        "desc": "同 deskpet"
    }
}


def print_banner():
    print("\033[1;36m========================================================\033[0m")
    print("\033[1;35m       🐱 QQAgent 多智能体分类日志查看器 🐾\033[0m")
    print("\033[1;36m========================================================\033[0m")
    print("支持模式:")
    for k, v in MODES.items():
        if k in ("thought", "mcp", "pet"):
            continue
        print(f"  \033[1;32mpython log.py {k:<7}\033[0m -> {v['title']}")
    print("\n可选参数:")
    print("  \033[1;32m-a, --agent <id>\033[0m       指定要查看的 Agent (默认 mi)")
    print("  \033[1;32m--list-agents\033[0m          列出所有已配置的 Agent")
    print("\033[1;36m========================================================\033[0m\n")


def follow_file(filepath: str, n_lines: int = 30):
    """类似 tail -n N -f 实时跟踪文件"""
    if not os.path.exists(filepath):
        print(f"\033[33m⏳ 日志文件 {filepath} 尚未产生，正在等待守护进程写入...\033[0m")
        while not os.path.exists(filepath):
            time.sleep(0.5)

    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        all_lines = f.readlines()
        tail_lines = all_lines[-n_lines:] if len(all_lines) > n_lines else all_lines
        for line in tail_lines:
            sys.stdout.write(line)
        sys.stdout.flush()

        f.seek(0, os.SEEK_END)
        while True:
            line = f.readline()
            if line:
                sys.stdout.write(line)
                sys.stdout.flush()
            else:
                time.sleep(0.3)


def main():
    parser = argparse.ArgumentParser(description="QQAgent 多智能体日志查看器", add_help=False)
    parser.add_argument("mode", nargs="?", default="all", help="日志模式: all | think | chat | bili | tool | error | deskpet")
    parser.add_argument("-a", "--agent", default=os.environ.get("QQ_AGENT_ID", DEFAULT_AGENT_ID), help="目标 Agent ID (默认 mi)")
    parser.add_argument("--list-agents", action="store_true", help="列出所有已配置的 Agent")
    parser.add_argument("-n", "--lines", type=int, default=30, help="初始展示行数 (默认30)")
    parser.add_argument("-h", "--help", action="store_true", help="显示帮助信息")

    args = parser.parse_args()

    if args.list_agents:
        print("已配置的智能体:")
        for a in list_available_agents():
            print(f"  - {a['agent_id']:<10} | {a['display_name']} | QQ:{a['bot_qq']} | logs={a['logs_dir']}")
        return

    if args.help or args.mode in ("-h", "--help", "help"):
        print_banner()
        return

    mode_key = args.mode.lower().strip()
    if mode_key not in MODES:
        print(f"\033[31m❌ 未知模式 '{args.mode}'！\033[0m")
        print_banner()
        return

    profile = load_agent_profile(args.agent)
    logs_dir = profile["paths"]["logs_dir"]
    info = MODES[mode_key]
    target_file = os.path.join(logs_dir, info["file"])

    if not os.path.exists(target_file) and profile["agent_id"] == DEFAULT_AGENT_ID:
        legacy_file = os.path.join(BASE_DIR, "logs", info["file"])
        if os.path.exists(legacy_file):
            print(f"\033[33m⚠️ 提示: 检测到旧版根目录日志 {legacy_file} 尚未迁移，可运行 python3 migrate_to_multi_agent.py --execute。\033[0m")

    print(f"\033[1;32m>>> [{profile['agent_id']} / {profile['name']}] 正在实时跟踪: {info['title']} ({target_file}) <<<\033[0m")
    print(f"\033[90m(提示: 按 Ctrl+C 随时退出当前查看)\033[0m\n")

    try:
        follow_file(target_file, n_lines=args.lines)
    except KeyboardInterrupt:
        print("\n\033[33m👋 已退出日志查看。\033[0m")
    except Exception as e:
        print(f"\n\033[31m⚠️ 读取日志异常: {e}\033[0m")


if __name__ == "__main__":
    main()
