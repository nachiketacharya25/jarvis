"""Terminal. One tool, `shell_run`, whose danger is decided by `classify()` — a pure, testable function — before the
permission layer ever sees it.

  1  read-only inspection (ls, cat, grep, git status/log/diff…)                 → automatic
  2  build/test commands (pytest, uv run, npm test, make, cargo…) in a trusted dir → automatic
  3  everything else: writes, deletes, installs, git commit/push, unknown commands,
     redirects outside the workspace, command substitution (can't be analysed)    → confirm
  5  privilege escalation, disk/system tools, pipe-to-shell, sensitive paths      → refused

Commands run under /bin/zsh -c in their own process group (a timeout kills the whole tree), with stdin closed, no
pager, and an environment scrubbed of anything that looks like a credential.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import signal
import time
from pathlib import Path

from nach.tools import ToolContext, tool
from nach.tools.builtin.fs import _denied, _inside, _policy, read_risk, resolve
from nach.verify import Failure, ToolFailure, Verification

READ_ONLY = {
    "ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "ag", "find", "fd", "pwd", "which", "whereis",
    "type", "echo", "printf", "date", "cal", "uname", "sw_vers", "df", "du", "ps", "uptime", "whoami", "id",
    "hostname", "file", "stat", "sort", "uniq", "cut", "tr", "awk", "sed", "jq", "yq", "tree", "basename",
    "dirname", "realpath", "readlink", "diff", "cmp", "md5", "shasum", "sha256sum", "lsappinfo", "sysctl",
    "mdfind", "mdls", "column", "nl", "less", "more", "true", "false", "test", "[", "lsof", "netstat", "ifconfig",
    "sleep", "seq", "xxd", "hexdump", "strings", "otool", "top",
}
GIT_READ = {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe",
            "shortlog", "reflog", "config", "tag", "stash list", "grep"}
VERSION_FLAGS = {"--version", "-v", "-V", "version", "--help", "-h", "help"}
BUILD = {"pytest", "py.test", "uv", "npm", "pnpm", "yarn", "bun", "npx", "make", "cargo", "go", "swift", "tsc",
         "eslint", "prettier", "ruff", "mypy", "black", "isort", "gradle", "mvn", "python", "python3", "node",
         "deno", "jest", "vitest", "rustc", "gcc", "clang", "cmake", "ninja", "xcodebuild", "poetry", "pip",
         "pip3", "tox", "nox", "ollama"}
INSTALLISH = re.compile(r"\b(install|add|remove|uninstall|publish|upgrade|update|link|global|-g)\b")
RESTRICTED = {"sudo", "su", "doas", "dd", "shutdown", "reboot", "halt", "launchctl", "csrutil", "nvram", "diskutil",
              "fdisk", "newfs_apfs", "security", "spctl", "systemsetup", "pmset", "scutil", "dscl", "passwd",
              "chflags", "tmutil", "kextload", "networksetup"}
SHELLS = {"sh", "bash", "zsh", "fish", "python", "python3", "perl", "ruby", "node"}
CONTROL = {"|", "||", "&&", ";", "&", "|&", ";;"}
REDIRECT = {">", ">>", ">|", "&>", "&>>", ">&"}
_SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSW|API_?KEY|ACCESS_?KEY|PRIVATE|CREDENTIAL|AUTH|SESSION|COOKIE)", re.I)


def _trusted(ctx: ToolContext) -> list[Path]:
    dirs = ctx.cfg.get("permissions", {}).get("shell", {}).get("trusted_dirs", ["~/Downloads/Projects"])
    return [ctx.workspace.resolve()] + [Path(d).expanduser().resolve() for d in dirs]


def _cwd(args: dict, ctx: ToolContext) -> Path:
    return Path(args.get("cwd") or ctx.workspace).expanduser().resolve()


def _pathlike(tok: str) -> bool:
    return tok.startswith(("/", "~", "./", "../", ".")) or "/" in tok


def classify(command: str, cwd: Path, ctx: ToolContext) -> tuple[int, str]:
    """Risk level and reason for a shell command. Conservative: anything not understood is 3."""
    if not command.strip():
        raise ToolFailure(Failure.INVALID_ARGS, "empty command")
    pol = _policy(ctx)
    deny = pol["deny"]
    if "$(" in command or "`" in command or "<(" in command:
        return 3, "uses command/process substitution, which can't be analysed"
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError as e:
        raise ToolFailure(Failure.INVALID_ARGS, f"can't parse command: {e}")

    segments, cur, redirects, i = [], [], [], 0
    while i < len(tokens):
        t = tokens[i]
        if t in CONTROL:
            segments.append((cur, t))
            cur = []
        elif t in REDIRECT or (t[:-1].isdigit() and t[-1:] == ">") or t in ("2>", "2>>", "1>"):
            if i + 1 < len(tokens):
                target = tokens[i + 1]
                if not (target.isdigit() or target.startswith("&") or target == "/dev/null"):
                    redirects.append(target)
                i += 1
        elif t == "<":
            i += 1                      # input redirect: reading is fine
        else:
            cur.append(t)
        i += 1
    if cur:
        segments.append((cur, ""))

    worst = (0, "no-op")

    def bump(level: int, why: str):
        nonlocal worst
        if level > worst[0]:
            worst = (level, why)

    for target in redirects:
        p = (cwd / Path(target).expanduser()).resolve()
        if _denied(p, deny):
            bump(5, f"writes into a sensitive path: {p}")
        elif not _inside(p, [ctx.workspace.resolve(), Path("/tmp").resolve(), Path("/private/tmp")]):
            bump(3, f"redirects output into {p}")

    trusted = _inside(cwd, _trusted(ctx))
    for n, (words, op) in enumerate(segments):
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):   # FOO=bar cmd
            words = words[1:]
        while words and words[0] in ("command", "time", "nohup", "exec", "builtin"):
            words = words[1:]
        if not words:
            continue
        cmd, rest = os.path.basename(words[0]), words[1:]
        if cmd in ("cd", "pushd"):
            # `cd dir && cmd` is how models (and people) write it: later segments run in that dir.
            target = (cwd / Path(rest[0] if rest else "~").expanduser()).resolve()
            if _denied(target, deny):
                bump(5, f"changes into a sensitive directory: {target}")
            cwd, trusted = target, _inside(target, _trusted(ctx))
            continue
        for w in rest:
            if _pathlike(w) and _denied((cwd / Path(w).expanduser()).resolve(), deny):
                bump(5, f"touches a sensitive path: {w}")
        if cmd in RESTRICTED or cmd.startswith("mkfs"):
            bump(5, f"`{cmd}` is a privileged/system-level command")
            continue
        if cmd == "defaults" and rest[:1] and rest[0] in ("write", "delete", "import"):
            bump(5, "changes macOS system defaults")
            continue
        prev = segments[n - 1] if n else None
        if cmd in SHELLS and prev and prev[1] in ("|", "|&") and prev[0] and os.path.basename(prev[0][0]) in ("curl", "wget"):
            bump(5, "pipes a download straight into an interpreter")
            continue
        if cmd == "rm":
            flags = "".join(w[1:] for w in rest if w.startswith("-") and not w.startswith("--"))
            targets = [w for w in rest if not w.startswith("-")]
            if ("r" in flags or "R" in flags) and any(
                    (cwd / Path(t).expanduser()).resolve() in (Path("/"), Path.home()) or t in ("/", "~", "*", "/*")
                    for t in targets):
                bump(5, "recursive delete of / or home")
            else:
                bump(3, "deletes files (prefer fs_trash, which is recoverable)")
            continue
        if cmd in ("env", "printenv", "set", "export"):
            bump(3, "prints the environment, which can contain secrets")
            continue
        if cmd == "find" and any(w in ("-delete", "-exec", "-execdir", "-ok", "-okdir") for w in rest):
            bump(3, "find with -delete/-exec changes things")
            continue
        if cmd == "sed" and any(w.startswith("-i") for w in rest):
            bump(3, "edits files in place")
            continue
        if cmd == "git":
            sub = rest[0] if rest else ""
            if sub in GIT_READ and not any(w in ("-d", "-D", "--delete", "-m", "-M", "--unset", "--add") for w in rest):
                bump(1, f"git {sub} (read-only)")
            elif sub == "push" and ("--force" in rest or "-f" in rest):
                bump(3, f"git {sub} --force rewrites history")
            else:
                bump(3, f"git {sub} changes the repository")
            continue
        if cmd in READ_ONLY:
            bump(1, f"`{cmd}` is read-only")
            continue
        if cmd in BUILD:
            if rest[:1] and rest[0] in VERSION_FLAGS:
                bump(1, f"`{cmd} {rest[0]}`")
            elif INSTALLISH.search(" ".join(rest)) and cmd not in ("pytest", "make"):
                bump(3, f"`{cmd}` installs/changes packages")
            elif trusted:
                bump(2, f"build/test command in a trusted dir ({cwd})")
            else:
                bump(3, f"build/test command outside the trusted dirs ({cwd})")
            continue
        if cmd in ("mkdir", "touch", "cp", "mv", "ln", "chmod", "tee"):
            dests = [w for w in rest if not w.startswith("-")][-1:]
            if dests and _inside((cwd / Path(dests[0]).expanduser()).resolve(), [ctx.workspace.resolve()]):
                bump(2, f"`{cmd}` inside the workspace")
            else:
                bump(3, f"`{cmd}` changes files")
            continue
        if cmd in ("open",):
            bump(2, "opens a file/app/URL (prefer app_open)")
            continue
        bump(3, f"`{cmd}` is not a known-safe command")
    if not segments:
        raise ToolFailure(Failure.INVALID_ARGS, "no command found")
    return worst


def shell_risk(args, ctx):
    cwd = _cwd(args, ctx)
    if _denied(cwd, _policy(ctx)["deny"]):
        return 5, f"working directory is sensitive: {cwd}"
    return classify(args.get("command", ""), cwd, ctx)


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    env.update({"PAGER": "cat", "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1", "TERM": "dumb",
                "NACH_SHELL": "1"})
    return env


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit // 5
    return text[:head] + f"\n…[{len(text) - limit} chars omitted]…\n" + text[-(limit - head):]


async def _ok(args, result, ctx):
    return Verification(True, f"exit 0 ({result['ms']}ms)")


@tool("shell_run", "Run a shell command (zsh) on the user's Mac and return exit code, stdout and stderr. "
      "Read-only commands and builds/tests in the user's project folders run without asking; others need permission.",
      {"type": "object", "properties": {
          "command": {"type": "string"},
          "cwd": {"type": "string", "description": "Working directory (default: NACH workspace)"},
          "timeout": {"type": "integer", "description": "Seconds, default 60, max 600"}},
       "required": ["command"]},
      risk=1, risk_for=shell_risk, verify=_ok, timeout=620, category="computer")
async def shell_run(args, ctx):
    cfg = ctx.cfg.get("permissions", {}).get("shell", {})
    cwd = _cwd(args, ctx)
    if not cwd.is_dir():
        raise ToolFailure(Failure.NOT_FOUND, f"working directory does not exist: {cwd}")
    timeout = min(int(args.get("timeout") or cfg.get("default_timeout", 60)), int(cfg.get("max_timeout", 600)))
    t0 = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        "/bin/zsh", "-c", args["command"], cwd=str(cwd), env=_env(), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        raise ToolFailure(Failure.TOOL_ERROR, f"timed out after {timeout}s; the process group was killed") from None
    finally:
        if proc.returncode is None:              # timeout or cancellation: kill the whole tree, not just zsh
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()
    ms = round((time.perf_counter() - t0) * 1000)
    stdout, stderr = _cap(out.decode(errors="replace"), 16000), _cap(err.decode(errors="replace"), 6000)
    if proc.returncode != 0:
        raise ToolFailure(Failure.NONZERO_EXIT,
                          f"exit code {proc.returncode} after {ms}ms in {cwd}\n--- stdout ---\n{stdout[-4000:]}"
                          f"\n--- stderr ---\n{stderr[-2000:]}")
    return {"exit_code": 0, "stdout": stdout, "stderr": stderr, "cwd": str(cwd), "ms": ms}


# ------------------------------------------------------------------ project awareness
def detect_project(root: Path) -> dict:
    """Deterministic facts about a code project: what it is and how to test/build it. No guessing for the model."""
    import json as _json
    import tomllib
    info: dict = {"path": str(root), "kinds": [], "test": [], "build": [], "notes": []}
    py = root / "pyproject.toml"
    if py.exists():
        info["kinds"].append("python")
        try:
            data = tomllib.loads(py.read_text())
        except tomllib.TOMLDecodeError:
            data = {}
        runner = "uv run " if (root / "uv.lock").exists() else (".venv/bin/" if (root / ".venv").exists() else "")
        markers = data.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("markers", [])
        info["test"].append(f"{runner}pytest -q")
        for m in markers:
            name = m.split(":")[0].strip()
            info["notes"].append(f"pytest marker '{name}': {m.split(':', 1)[1].strip() if ':' in m else ''}")
            info["test"].append(f"{runner}pytest -q -m \"not {name}\"")
        for s in data.get("project", {}).get("scripts", {}):
            info["notes"].append(f"console script: {s}")
    elif (root / "requirements.txt").exists() or (root / "setup.py").exists():
        info["kinds"].append("python")
        info["test"].append("pytest -q")
    pkg = root / "package.json"
    if pkg.exists():
        info["kinds"].append("node")
        pm = ("pnpm" if (root / "pnpm-lock.yaml").exists() else "yarn" if (root / "yarn.lock").exists()
              else "bun" if (root / "bun.lockb").exists() else "npm")
        try:
            scripts = _json.loads(pkg.read_text()).get("scripts", {})
        except ValueError:
            scripts = {}
        for name in scripts:
            (info["test"] if "test" in name else info["build"] if name in ("build", "lint", "typecheck") else
             info["notes"]).append(f"{pm} run {name}" if name not in ("test",) else f"{pm} test")
    if (root / "Cargo.toml").exists():
        info["kinds"].append("rust")
        info["test"].append("cargo test")
        info["build"].append("cargo build")
    if (root / "go.mod").exists():
        info["kinds"].append("go")
        info["test"].append("go test ./...")
        info["build"].append("go build ./...")
    mk = root / "Makefile"
    if mk.exists():
        targets = re.findall(r"^([A-Za-z][\w-]*):", mk.read_text(errors="ignore"), re.M)
        info["kinds"].append("make")
        info["test"] += [f"make {t}" for t in targets if "test" in t]
        info["build"] += [f"make {t}" for t in targets if t in ("build", "all")]
    head = root / ".git" / "HEAD"
    if head.exists():
        ref = head.read_text().strip()
        info["git_branch"] = ref.split("refs/heads/")[-1] if "refs/heads/" in ref else ref[:12]
    for name in ("README.md", "README", "readme.md", "CLAUDE.md"):
        if (root / name).exists():
            info["readme"] = (root / name).read_text(errors="ignore")[:1500]
            break
    info["top_level"] = sorted(p.name + ("/" if p.is_dir() else "") for p in root.iterdir()
                               if not p.name.startswith(".") or p.name in (".venv", ".github"))[:60]
    return info


@tool("project_info", "Inspect a code project folder: what it is, the exact commands to run its tests and build, git "
      "branch, README summary and top-level files. Use this BEFORE running commands in a repo instead of guessing.",
      {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
      risk=0, risk_for=read_risk,
      side_effects=False, category="computer")
async def project_info(args, ctx):
    root = resolve(args["path"])
    if not root.is_dir():
        raise ToolFailure(Failure.NOT_FOUND, f"not a directory: {root}")
    return detect_project(root)
