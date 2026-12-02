"""Offline studio processes. Importing this module never creates a workspace."""
from abc import ABC, abstractmethod
import importlib.util
import inspect
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time


PARTITIONS = frozenset(("notebooks", "artworks", "web_toys", "scripts"))


def _check_links(path):
    for entry in (path, *path.parents):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError("工坊路径包含符号链接或重解析点")
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise ValueError("工坊文件包含硬链接")


def workspace_path(workspace, rel_path):
    """Resolve a partitioned registry path consistently on POSIX and Windows."""
    value = os.fspath(rel_path)
    if not isinstance(value, str) or "\x00" in value or "\\" in value or ":" in value:
        raise ValueError("工坊相对路径无效")
    parts = value.split("/")
    if parts[0] not in PARTITIONS or any(
        p in ("", ".", "..") or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
        for p in parts
    ):
        raise ValueError("文件必须位于工坊的四个分区内")
    path = Path(workspace).absolute().joinpath(*parts)
    _check_links(path)
    return path


_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _font_path():
    if os.name == "nt":
        fonts = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts"
        choices = (fonts / f for f in ("msyh.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf"))
    else:
        choices = map(Path, _FONT_CANDIDATES[:-1])
    for path in choices:
        if path.is_file():
            return str(path)
    if os.name != "nt":
        for root in (Path("/usr/share/fonts"), Path("/usr/local/share/fonts")):
            for pattern in ("NotoSansCJK*.*", "NotoSansSC*.?tf", "wqy-*.ttc"):
                path = next((p for p in root.rglob(pattern) if p.is_file()), None)
                if path:
                    return str(path)
        if Path(_FONT_CANDIDATES[-1]).is_file():
            return _FONT_CANDIDATES[-1]
    return ""


def probe_studio_runtime(settings=None):
    if settings is None:
        from config import SANDBOX_CFG
        settings = SANDBOX_CFG
    mode = settings.get("studio_runtime", "auto")
    if mode not in ("auto", "bwrap", "subprocess_restricted"):
        raise ValueError("未知工坊运行时")
    system = platform.system()
    binary = shutil.which("bwrap") if system == "Linux" else None
    backend = "bwrap" if binary and mode != "subprocess_restricted" else "subprocess_restricted"
    warnings = []
    if backend == "subprocess_restricted":
        warnings.append("当前使用 Python 受限子进程，网络访问由程序守卫限制。")
    pillow = importlib.util.find_spec("PIL") is not None
    font = _font_path()
    if not pillow:
        warnings.append("缺少 Pillow，内置图片模板暂不可用。")
    if not font:
        warnings.append("未找到系统字体，将使用 Pillow 内置字体。")
    return {"selected_backend": backend, "configured_mode": mode, "platform": system,
            "bwrap_available": bool(binary), "bwrap_path": binary or "",
            "network_isolated": backend == "bwrap",
            "pillow_available": pillow,
            "matplotlib_available": importlib.util.find_spec("matplotlib") is not None,
            "font_path": font, "warnings": warnings}


def _child_limits(limits):
    import os
    if os.name != "posix":
        return
    import resource
    for key, value in (("RLIMIT_AS", limits["memory"]), ("RLIMIT_CPU", limits["timeout"]),
                       ("RLIMIT_NPROC", limits["processes"]), ("RLIMIT_FSIZE", limits["output"])):
        kind = getattr(resource, key)
        _, hard = resource.getrlimit(kind)
        cap = min(value, hard) if hard != resource.RLIM_INFINITY else value
        resource.setrlimit(kind, (cap, cap))


def _restricted_exec(code, limits):
    """Executed only in the isolated child. Expose a small set of creative Python APIs."""
    import ast
    import base64
    import builtins
    import datetime
    import io
    import json
    import math
    import os
    from pathlib import Path, PureWindowsPath
    import random
    import stat
    import sys
    import time
    from types import SimpleNamespace

    root = Path.cwd()

    def local_path(value):
        if isinstance(value, LocalPath):
            value = value._path
        if not isinstance(value, (str, Path)):
            raise PermissionError("工坊只允许使用本地运行目录中的文件名")
        path = Path(value)
        if ".." in path.parts or (os.name != "nt" and "\\" in str(value)):
            raise PermissionError("工坊路径越界")
        path = root / path
        if not path.is_relative_to(root):
            raise PermissionError("工坊路径越界")
        for p in path.relative_to(root).parts:
            if ":" in p or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved():
                raise PermissionError("工坊文件名无效")
        current = path
        while current != root:
            try:
                info = current.lstat()
            except FileNotFoundError:
                pass
            else:
                if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024
                        or stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
                    raise PermissionError("工坊不接受链接")
            current = current.parent
        return path

    class RunFile:
        def __init__(self, stream):
            self._stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def __iter__(self):
            return self

        def __next__(self):
            return next(self._stream)

        def close(self):
            self._stream.close()

        def flush(self):
            self._stream.flush()

        def tell(self):
            return self._stream.tell()

        def read(self, size=-1):
            return self._stream.read(size)

        def readline(self, size=-1):
            return self._stream.readline(size)

        def readlines(self):
            return self._stream.readlines()

        def write(self, data):
            if isinstance(data, str):
                size = len(data.replace("\n", os.linesep).encode(self._stream.encoding))
            else:
                size = memoryview(data).nbytes
            if self.tell() + size > limits["output"]:
                raise ValueError("工坊文件超出输出限制")
            return self._stream.write(data)

        def writelines(self, lines):
            for line in lines:
                self.write(line)

    def guarded_open(name, mode="r", *, encoding=None):
        if mode not in ("r", "rb", "w", "wb", "x", "xb", "a", "ab"):
            raise ValueError("不支持的工坊文件模式")
        return RunFile(open(local_path(name), mode, encoding=encoding))

    class LocalPath:
        def __init__(self, *parts):
            self._path = local_path(Path(*parts))

        def __str__(self):
            return str(self._path)

        def __truediv__(self, other):
            return LocalPath(self._path / other)

        @property
        def name(self):
            return self._path.name

        def exists(self):
            return local_path(self).exists()

        def open(self, mode="r", *, encoding=None):
            return guarded_open(self, mode, encoding=encoding)

        def write_text(self, data, encoding="utf-8"):
            with self.open("w", encoding=encoding) as stream:
                return stream.write(data)

        def read_text(self, encoding="utf-8"):
            with self.open("r", encoding=encoding) as stream:
                return stream.read()

        def write_bytes(self, data):
            with self.open("wb") as stream:
                return stream.write(data)

        def read_bytes(self):
            with self.open("rb") as stream:
                return stream.read()

        def mkdir(self, parents=False, exist_ok=False):
            local_path(self).mkdir(parents=parents, exist_ok=exist_ok)

    def surface(module, names):
        return SimpleNamespace(**{n: getattr(module, n) for n in names.split()})

    path_ops = surface(os.path, "basename dirname join split splitext")
    path_ops.exists = lambda p: local_path(p).exists()
    path_ops.isfile = lambda p: local_path(p).is_file()
    path_ops.isdir = lambda p: local_path(p).is_dir()
    modules = {
        "base64": surface(base64, "b64encode b64decode urlsafe_b64encode urlsafe_b64decode"),
        "io": SimpleNamespace(BytesIO=io.BytesIO, StringIO=io.StringIO, open=guarded_open),
        "math": surface(math, " ".join(name for name in dir(math) if not name.startswith("_"))),
        "json": surface(json, "loads dumps"),
        "random": surface(random, "random randint randrange choice choices sample uniform seed shuffle"),
        "time": surface(time, "time monotonic sleep"),
        "datetime": surface(datetime, "date datetime timedelta timezone"),
        "os": SimpleNamespace(environ=dict(os.environ), getenv=os.environ.get, getcwd=os.getcwd,
                              path=path_ops, listdir=lambda p=".": os.listdir(local_path(p))),
        "os.path": path_ops,
        "sys": surface(sys, "flags version version_info platform stderr stdout"),
        "pathlib": SimpleNamespace(Path=LocalPath),
    }
    try:
        from PIL import Image, ImageDraw, PngImagePlugin
    except ImportError:
        pass
    else:
        Image.preinit()
        class Picture:
            def __init__(self, image):
                self._image = image

            @property
            def size(self):
                return self._image.size

            def save(self, fp, format="PNG"):
                if str(format).upper() != "PNG":
                    raise ValueError("工坊图像仅支持 PNG")
                with guarded_open(fp, "wb") as stream:
                    self._image.save(stream, format="PNG")

        def new_image(mode, size, color=0):
            if len(size) != 2 or min(size) < 1 or max(size) > 4096:
                raise ValueError("图片尺寸无效")
            return Picture(Image.new(mode, size, color))

        def draw_image(picture):
            draw = ImageDraw.Draw(picture._image)
            return surface(draw, "line rectangle ellipse polygon point")

        modules["PIL.Image"] = SimpleNamespace(new=new_image)
        modules["PIL.ImageDraw"] = SimpleNamespace(Draw=draw_image)
        modules["PIL"] = SimpleNamespace(Image=modules["PIL.Image"], ImageDraw=modules["PIL.ImageDraw"])

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in modules or any(n.startswith("_") or n == "*" for n in (fromlist or ())):
            raise PermissionError("工坊禁止此模块：" + name)
        return modules[name if fromlist else name.split(".")[0]]

    # Validate the entire input before executing any of it. The user cannot reflect on
    # Python objects, replace exposed capabilities, import native modules or provide hooks.
    tree = ast.parse(code, "<studio>")
    forbidden = {"format", "format_map", "mro", "gi_frame", "cr_frame", "ag_frame",
                 "gi_code", "cr_code", "ag_code", "gi_yieldfrom", "cr_await", "ag_await",
                 "f_back", "f_builtins", "f_code", "f_globals", "f_locals", "tb_frame", "tb_next",
                 "buffer", "raw", "detach", "truncate", "seek", "fileno", "reconfigure"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.Global, ast.Nonlocal, ast.Match)):
            raise PermissionError("工坊不支持此 Python 语句")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in forbidden or not isinstance(node.ctx, ast.Load):
                raise PermissionError("工坊禁止此对象属性")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise PermissionError("工坊禁止内部变量")

    def audit(event, args):
        if event == "open":
            local_path(args[0])
        elif event in ("os.mkdir", "os.listdir", "os.scandir"):
            local_path(args[0])
        elif event.startswith(("socket.", "subprocess.", "ctypes.", "winreg.")) or event in (
            "os.system", "os.startfile", "os.posix_spawn", "os.exec", "os.spawn", "os.fork",
            "os.link", "os.symlink", "os.chdir", "os.truncate", "os.kill",
        ):
            raise PermissionError("工坊禁止此系统操作")

    safe = {name: getattr(builtins, name) for name in (
        "abs all any ascii bin bool bytes bytearray chr dict divmod enumerate filter float "
        "frozenset hex int isinstance iter len list map max min next oct ord pow print range "
        "repr reversed round set slice sorted str sum tuple zip Exception ValueError TypeError "
        "PermissionError OSError RuntimeError AssertionError StopIteration"
    ).split()}
    safe.update(open=guarded_open, __import__=safe_import)
    program = compile(tree, "<studio>", "exec")
    sys.addaudithook(audit)
    exec(program, {"__builtins__": safe, "__name__": "__main__"})


def _child_main():
    import io
    import json
    import sys
    request = json.load(sys.stdin.buffer)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    try:
        _child_limits(request["limits"])
        if request["operation"] == "render":
            # Only installed template code reaches this branch. All fields are JSON data.
            env = {"spec": request["spec"], "font_path": request["font_path"]}
            exec(request["program"], env)
        elif request["restricted"]:
            _restricted_exec(request["program"], request["limits"])
        else:
            exec(compile(request["program"], "<studio>", "exec"), {"__name__": "__main__"})
    except BaseException as exc:
        if isinstance(exc, SystemExit):
            raise
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        sys.exit(1)


def _child_source():
    return "\n".join(inspect.getsource(f) for f in (_child_limits, _restricted_exec, _child_main)) + "\n_child_main()"


def _environment():
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
           "HOME": "/tmp", "MPLCONFIGDIR": "/tmp", "LANG": "C.UTF-8"}
    if os.name == "nt":
        env["SystemRoot"] = os.environ.get("SystemRoot", "C:\\Windows")
    return env


def _windows_job(child, limits):
    """Create the job before delivering the program to the child, and own it until exit."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
                    ("max_working_set", ctypes.c_size_t), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6),
                    ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                    ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    api.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    rules = Extended()
    rules.basic.flags = 0x0008 | 0x0100 | 0x2000  # active process, memory, kill on close
    rules.basic.processes = 1
    rules.process_memory = limits["memory"]
    if (not api.SetInformationJobObject(job, 9, ctypes.byref(rules), ctypes.sizeof(rules))
            or not api.AssignProcessToJobObject(job, int(child._handle))):
        error = ctypes.WinError(ctypes.get_last_error())
        api.CloseHandle(job)
        raise error
    return lambda: api.CloseHandle(job)


class SandboxRuntime(ABC):
    backend: str

    def __init__(self, settings=None):
        self.settings = dict(settings or {})

    def limits(self, guest):
        def clamp(key, default, low, high):
            return min(high, max(low, int(self.settings.get(key, default))))
        return {"memory": clamp("studio_memory_mb", 256, 64, 512) * 1024 * 1024,
                "processes": clamp("studio_max_processes", 16, 4, 64),
                "output": max(1, int(self.settings.get("studio_max_output_bytes", 2097152))),
                "artifacts": max(1, int(self.settings.get("studio_max_artifacts", 32))),
                "timeout": (clamp("studio_guest_timeout_sec", 15, 5, 20) if guest
                            else clamp("studio_timeout_sec", 20, 5, 30))}

    @abstractmethod
    def build_argv(self, run_dir, limits) -> list[str]:
        raise NotImplementedError

    def run(self, code, run_dir, *, guest=False):
        if guest:
            raise PermissionError("访客仅可使用工坊内置模板")
        if not isinstance(code, str) or not code.strip() or len(code.encode("utf-8")) > self.limits(False)["output"]:
            raise ValueError("Python 源码为空或过大")
        return self._execute(run_dir, {"operation": "python", "program": code}, False)

    def _execute(self, run_dir, request, guest):
        root = Path(run_dir).absolute()
        _check_links(root)
        if not root.is_dir():
            raise ValueError("工坊运行目录不存在")
        limits = self.limits(guest)
        request.update(limits=limits, restricted=self.backend == "subprocess_restricted")
        argv = self.build_argv(root, limits)
        result = {"success": False, "backend": self.backend, "returncode": None, "stdout": "",
                  "stderr": "", "timed_out": False, "truncated": False, "error": ""}
        output_cap = min(65536, limits["output"])
        buffers = [bytearray(), bytearray()]
        log_lock = threading.Lock()

        def drain(stream, buffer):
            with stream:
                while chunk := stream.read(8192):
                    with log_lock:
                        room = output_cap - sum(map(len, buffers))
                        buffer.extend(chunk[:room])
                        if len(chunk) > room:
                            result["truncated"] = True

        def feed(stream):
            try:
                with stream:
                    stream.write(json.dumps(request, ensure_ascii=True).encode("ascii"))
            except (BrokenPipeError, OSError):
                pass

        try:
            child = subprocess.Popen(argv, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=_environment(),
                                     start_new_session=os.name == "posix")
        except OSError as exc:
            result["error"] = str(exc)
            return result
        assert child.stdin is not None and child.stdout is not None and child.stderr is not None
        drains = [threading.Thread(target=drain, args=(stream, buffer), daemon=True)
                  for stream, buffer in zip((child.stdout, child.stderr), buffers)]
        for thread in drains:
            thread.start()
        close_job = None
        writer = None
        try:
            if os.name == "nt":
                close_job = _windows_job(child, limits)
            writer = threading.Thread(target=feed, args=(child.stdin,), daemon=True)
            writer.start()
            deadline = time.monotonic() + limits["timeout"]
            while child.poll() is None:
                if time.monotonic() >= deadline:
                    result.update(timed_out=True, error="工坊运行超时")
                    break
                if _output_exceeded(root, limits):
                    result.update(truncated=True, error="工坊文件超出输出限制")
                    break
                time.sleep(0.05)
        except OSError as exc:
            result["error"] = str(exc)
        finally:
            if child.poll() is None:
                if os.name == "posix":
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
            result["returncode"] = child.wait()
            if close_job:
                close_job()
            if writer:
                writer.join()
            else:
                child.stdin.close()
            for thread in drains:
                thread.join()
        result["stdout"], result["stderr"] = (b.decode("utf-8", "replace") for b in buffers)
        if _output_exceeded(root, limits):
            result.update(truncated=True, error="工坊文件超出输出限制")
        if result["returncode"] and not result["error"]:
            result["error"] = result["stderr"].strip() or "工坊进程异常退出"
        result["success"] = not result["error"]
        return result


def _output_exceeded(root, limits):
    # fwalk keeps Linux directory descriptors open during traversal. A live sandbox
    # cannot redirect this monitor to a host directory by swapping a subdirectory.
    def sizes():
        if os.name == "posix":
            for _, folders, files, directory in os.fwalk(root, follow_symlinks=False):
                for _ in folders:
                    yield 0
                for name in files:
                    try:
                        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    yield info.st_size if stat.S_ISREG(info.st_mode) else 0
        else:
            remaining = [root]
            while remaining:
                with os.scandir(remaining.pop()) as entries:
                    for entry in entries:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024:
                            remaining.append(entry.path)
                        yield info.st_size if stat.S_ISREG(info.st_mode) else 0

    count = size = 0
    cap = limits["output"]
    max_artifacts = limits["artifacts"]
    try:
        for length in sizes():
            count += 1
            size += length
            if length > cap or count > max(128, max_artifacts * 4) or size > cap * max_artifacts:
                return True
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


class RestrictedSubprocessRuntime(SandboxRuntime):
    backend = "subprocess_restricted"

    def build_argv(self, run_dir, limits):
        return [sys.executable, "-I", "-B", "-X", "utf8", "-c", _child_source()]


class BwrapSandboxRuntime(SandboxRuntime):
    backend = "bwrap"

    def build_argv(self, run_dir, limits):
        binary = shutil.which("bwrap")
        if not binary:
            raise ValueError("找不到 bubblewrap 运行时")
        argv = [binary, "--unshare-all", "--die-with-parent", "--new-session",
                "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--clearenv"]
        for key, value in _environment().items():
            argv.extend(("--setenv", key, value))
        binds = ["/usr", "/lib", "/lib64", "/bin", "/etc/fonts", "/etc/alternatives"]
        for prefix in (sys.base_prefix, sys.prefix):
            path = Path(prefix).absolute()
            if not any(path.is_relative_to(Path(p)) for p in binds) and str(path) != path.anchor:
                binds.append(str(path))
        for path in binds:
            if Path(path).is_dir():
                argv.extend(("--ro-bind", path, path))
        argv.extend(("--bind", str(run_dir), "/workspace", "--chdir", "/workspace", "--"))
        prlimit = shutil.which("prlimit")
        if prlimit:
            argv.extend((prlimit, f"--as={limits['memory']}", f"--cpu={limits['timeout']}",
                         f"--nproc={limits['processes']}", f"--fsize={limits['output']}", "--"))
        argv.extend((sys.executable, "-I", "-B", "-X", "utf8", "-c", _child_source()))
        return argv


def select_studio_runtime(settings):
    backend = probe_studio_runtime(settings)["selected_backend"]
    return (BwrapSandboxRuntime if backend == "bwrap" else RestrictedSubprocessRuntime)(settings)
