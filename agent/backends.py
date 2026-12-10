"""The CLIs a cat's agent can run on in run_coop.py: Claude Code, started on Windows like the harness, and Codex
and agy (Gemini), started in WSL through wsl.exe. One backend object per seat: prepare() says what to run for the
next turn, read() takes the CLI's output line by line. No game imports, so it can be tested on any OS."""
import datetime
import json
import ntpath
import os
import shlex
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

# Full model ids: the aliases follow the installed Claude Code's idea of "latest" (an old CLI gave 4.x models).
MODEL_TABLE = {
    "fable": ("claude", "claude-fable-5-2"),
    "opus": ("claude", "claude-opus-5-5"),
    "sonnet": ("claude", "claude-sonnet-5-5"),
    "haiku": ("claude", "claude-haiku-5-5"),
    "deepseek-4.1": ("claude", "deepseek-v4.1-flash"),
    "astra": ("codex", "gpt-6.2-astra"),
    "sol": ("codex", "gpt-6.2-sol"),
    "terra": ("codex", "gpt-6.1-terra"),
    "carbon": ("agy", "gemini-4-carbon"),
    "neon": ("agy", "gemini-4-neon"),
}
CODEX_DISABLED = ("shell_tool", "unified_exec", "apps", "plugins", "browser_use", "computer_use",
                  "image_generation", "skill_search")
RELAY_ARGS = ["-m", "pikopark.coop_relay"]
SCRIPT = "turn.sh"
PID_FILE = "agent.pid"
EXIT_GRACE_SECONDS = 15


@dataclass
class Seat:
    n: int
    model: str
    work: str
    root: str
    addr: tuple
    prompt: str
    effort: str | None
    claude: str
    python: str


@dataclass
class Turn:
    argv: list
    stdin: str
    files: dict
    extra_env: dict = field(default_factory=dict)


def model_of(key: str) -> tuple[str, str]:
    """(backend name, the model value its CLI takes). Unknown keys go to Claude as they are."""
    return MODEL_TABLE.get(key, ("claude", key))


def validate_models(models: list, env: Mapping) -> None:
    if "deepseek-4.1" in models:
        missing = [key for key in ("PIKOPARK_DEEPSEEK_BASE_URL", "PIKOPARK_DEEPSEEK_API_KEY") if not env.get(key)]
        if missing:
            raise ValueError("missing required environment variables: " + ", ".join(missing))


def seat_env(model: str, env: Mapping) -> dict:
    if model != "deepseek-4.1":
        return {}
    model_id = MODEL_TABLE[model][1]
    return {"ANTHROPIC_BASE_URL": env["PIKOPARK_DEEPSEEK_BASE_URL"],
            "ANTHROPIC_API_KEY": env["PIKOPARK_DEEPSEEK_API_KEY"],
            **{f"ANTHROPIC_DEFAULT_{name}_MODEL": model_id for name in ("OPUS", "SONNET", "HAIKU")}}


def wsl_path(path: str) -> str:
    drive, rest = ntpath.splitdrive(path)
    return "/mnt/" + drive[0].lower() + rest.replace("\\", "/")


def wsl_settings(env: Mapping, root: str) -> dict:
    return {"distro": env.get("PIKOPARK_WSL_DISTRO") or "Ubuntu",
            "python": env.get("PIKOPARK_WSL_PY") or wsl_path(root) + "/.venv-wsl/bin/python",
            "codex": env.get("PIKOPARK_CODEX") or "codex",
            "agy": env.get("PIKOPARK_AGY") or "agy"}


def _wsl_shell(wsl: dict, command: str) -> list:
    return ["wsl.exe", "-d", wsl["distro"], "-e", "bash", "-l", "-c", command]


def login_argv(backend: str, claude: str, wsl: dict) -> list:
    if backend == "claude":
        return [claude, "auth", "status"]
    if backend == "codex":
        return _wsl_shell(wsl, f"{shlex.quote(wsl['codex'])} login status")
    return _wsl_shell(wsl, f"command -v {shlex.quote(wsl['agy'])}")


def version_argv(backend: str, claude: str, wsl: dict) -> list:
    if backend == "claude":
        return [claude, "--version"]
    return _wsl_shell(wsl, f"{shlex.quote(wsl[backend])} --version")


def stamp() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def _block(label: str, text: str) -> str:
    return f"  [{stamp()}] {label}:\n    " + text.replace("\n", "\n    ")


class Backend:
    name = ""

    def __init__(self, seat: Seat, model_id: str, wsl: dict, session_id: str | None):
        self.seat, self.model_id, self.wsl, self.session_id = seat, model_id, wsl, session_id
        self.programs = 0
        self.info = {}
        self.turn_ended = False

    def prepare(self, message: str) -> Turn:
        self.info = {"ok": False, "cost": 0.0, "turns": 0, "error": ""}
        self.turn_ended = False
        return self._turn(message)

    def read(self, line: str) -> list:
        """Takes one output line into self.info and returns what to write in the seat's trace."""
        try:
            ev = json.loads(line)
        except ValueError:
            return ["  ! " + line.rstrip()]
        return self._event(ev)

    def kill_argv(self, pid: int) -> list | None:
        return None

    def _relay_env(self, root: str) -> dict:
        return {"PYTHONPATH": root, "PYTHONIOENCODING": "utf-8", "PIKOPARK_PLAYER": str(self.seat.n),
                "PIKOPARK_COOP_ADDR": f"{self.seat.addr[0]}:{self.seat.addr[1]}"}


class Claude(Backend):
    name = "claude"

    def __init__(self, seat: Seat, model_id: str, wsl: dict, session_id: str | None, extra_env: dict):
        super().__init__(seat, model_id, wsl, session_id or str(uuid.uuid4()))
        self.new_session = session_id is None
        self.extra_env = extra_env

    @staticmethod
    def session_in(ev: dict) -> str | None:
        return ev.get("session_id") if ev.get("type") == "system" and ev.get("subtype") == "init" else None

    def _turn(self, message: str) -> Turn:
        seat = self.seat
        mcp = {"mcpServers": {"pikopark": {"command": seat.python, "args": RELAY_ARGS, "cwd": seat.root,
                                           "env": self._relay_env(seat.root)}}}
        argv = [seat.claude, "-p", "--output-format", "stream-json", "--verbose",
                "--mcp-config", os.path.join(seat.work, "mcp.json"), "--strict-mcp-config",
                "--tools", "", "--allowedTools", "mcp__pikopark__run_ticks",
                "--permission-mode", "dontAsk", "--system-prompt", seat.prompt,
                "--model", self.model_id, "--setting-sources", "project", "--disable-slash-commands"]
        argv += ["--session-id" if self.new_session else "--resume", self.session_id]
        effort = seat.effort
        if seat.model == "deepseek-4.1" and effort not in ("xhigh", "max"):
            effort = "max"
        if effort:
            argv += ["--effort", effort]
        self.new_session = False
        return Turn(argv, message, {"mcp.json": json.dumps(mcp, ensure_ascii=False)}, self.extra_env)

    def _event(self, ev: dict) -> list:
        out = []
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            tools = [x for x in ev.get("tools", []) if "pikopark" in x]
            out.append(f"  [init] session {ev.get('session_id')} model {ev.get('model')} tools {tools}")
            if ev.get("model") and ev.get("model") != self.model_id:
                out.append(f"  !! asked for {self.model_id}, the session runs {ev.get('model')}")
            if not tools:
                out.append(f"  !! the pikopark MCP server did not start: {ev.get('mcp_servers')}")
        elif t == "assistant":
            for c in ev["message"].get("content", []):
                if c.get("type") == "text" and c["text"].strip():
                    out.append(f"  [{stamp()}] AGENT: {c['text'].strip()}")
                elif c.get("type") == "thinking" and c.get("thinking", "").strip():
                    out.append(f"  [{stamp()}] (thinking) {c['thinking'].strip()}")
                elif c.get("type") == "tool_use":
                    self.programs += 1
                    code = (c.get("input") or {}).get("code", "")
                    out.append(_block(f"PROGRAM ({c['name'].split('__')[-1]})", code))
        elif t == "user":
            for c in ev["message"].get("content", []):
                if c.get("type") == "tool_result":
                    txt = c.get("content")
                    if isinstance(txt, list):
                        txt = "\n".join(x.get("text", "[image]") if isinstance(x, dict) else str(x) for x in txt)
                    out.append(_block("RESULT", str(txt)))
        elif t == "result":
            self.info["ok"] = not ev.get("is_error") and ev.get("subtype") == "success"
            self.info["cost"] = ev.get("total_cost_usd") or 0.0
            self.info["turns"] = ev.get("num_turns") or 0
            if not self.info["ok"]:
                self.info["error"] = f"{ev.get('subtype')}: {str(ev.get('result'))[:300]}"
        return out


class WslBackend(Backend):
    """A CLI in WSL. Only the distro, the seat folder and a script cross the Windows command line; the script
    carries the CLI's arguments and records its Linux PID, the message goes in on stdin."""

    def __init__(self, seat: Seat, model_id: str, wsl: dict, session_id: str | None):
        super().__init__(seat, model_id, wsl, session_id)
        self.root, self.work = wsl_path(seat.root), wsl_path(seat.work)

    def _turn(self, message: str) -> Turn:
        script_path = f"{self.work}/{SCRIPT}"
        script = (f"echo $$ > {shlex.quote(f'{self.work}/{PID_FILE}')}\n"
                  f"exec {shlex.join(self._command())}\n")
        if self.session_id is None:
            message = f"{self.seat.prompt}\n\n{message}"
        argv = ["wsl.exe", "-d", self.wsl["distro"], "--cd", self.work, "--", "bash", "-l", script_path]
        return Turn(argv, self._stdin(message), {SCRIPT: script, **self._config_files()})

    def kill_argv(self, pid: int) -> list:
        return ["wsl.exe", "-d", self.wsl["distro"], "--", "kill", str(pid)]

    def _command(self) -> list:
        raise NotImplementedError

    def _stdin(self, message: str) -> str:
        return message

    def _config_files(self) -> dict:
        return {}


class Codex(WslBackend):
    name = "codex"

    @staticmethod
    def session_in(ev: dict) -> str | None:
        return ev.get("thread_id") if ev.get("type") == "thread.started" else None

    def _command(self) -> list:
        resume = ["resume", self.session_id] if self.session_id else []
        args = [self.wsl["codex"], "exec", *resume, "--json", "--skip-git-repo-check",
                "--ignore-user-config", "-m", self.model_id]
        if not self.session_id:
            args += ["-C", self.work]
        for feature in CODEX_DISABLED:
            args += ["--disable", feature]

        def toml(value):
            return json.dumps(value, ensure_ascii=False)

        server = {"command": toml(self.wsl["python"]), "args": toml(RELAY_ARGS),
                  **{f"env.{k}": toml(v) for k, v in self._relay_env(self.root).items()},
                  "tool_timeout_sec": "86400", "startup_timeout_sec": "60",
                  "default_tools_approval_mode": toml("approve")}
        for key, value in server.items():
            args += ["-c", f"mcp_servers.pikopark.{key}={value}"]
        if self.seat.effort:
            args += ["-c", f"model_reasoning_effort={toml(self.seat.effort)}"]
        return args + ["-"]

    def _event(self, ev: dict) -> list:
        t = ev.get("type")
        if sid := self.session_in(ev):
            self.session_id = sid
            return [f"  [init] session {sid} model {self.model_id}"]
        if t == "turn.completed":
            # an "error" event before this was one codex got over (a reconnect)
            self.info.update(ok=True, error="")
        elif t in ("turn.failed", "error"):
            detail = (ev.get("error") or {}).get("message") if t == "turn.failed" else ev.get("message")
            self.info.update(ok=False, error=f"{t}: {str(detail)[:300]}")
            return [f"  ! {t}: {detail}"]
        elif t in ("item.started", "item.completed"):
            return self._item(ev.get("item") or {}, done=t == "item.completed")
        return []

    def _item(self, item: dict, done: bool) -> list:
        kind = item.get("type")
        if kind == "mcp_tool_call" and not done:
            self.programs += 1
            return [_block(f"PROGRAM ({item.get('tool')})", (item.get("arguments") or {}).get("code", ""))]
        if not done:
            return []
        if kind == "mcp_tool_call":
            if item.get("error"):
                return [_block("RESULT", f"error: {item['error'].get('message')}")]
            content = (item.get("result") or {}).get("content", [])
            return [_block("RESULT", "\n".join(x.get("text", "[image]") for x in content))]
        if kind == "agent_message":
            return [f"  [{stamp()}] AGENT: {item.get('text', '').strip()}"]
        if kind == "reasoning":
            return [f"  [{stamp()}] (thinking) {item.get('text', '').strip()}"]
        if kind == "error":
            return [f"  ! {item.get('message')}"]
        return []


class Agy(WslBackend):
    name = "agy"

    @staticmethod
    def session_in(ev: dict) -> str | None:
        return ev.get("conversation_id") if ev.get("event") == "init" else None

    def prepare(self, message: str) -> Turn:
        self.responses, self.called = {}, set()
        return super().prepare(message)

    def _command(self) -> list:
        args = [self.wsl["agy"], "--input-format", "stream-json", "--output-format", "stream-json",
                "--model", self.model_id, "--dangerously-skip-permissions", "--add-dir", self.work]
        if self.seat.effort:
            args += ["--effort", self.seat.effort]
        if self.session_id:
            args += ["--conversation", self.session_id]
        return args

    def _stdin(self, message: str) -> str:
        return json.dumps({"event": "user", "message": {"content": message}}, ensure_ascii=False) + "\n"

    def _config_files(self) -> dict:
        server = {"command": self.wsl["python"], "args": RELAY_ARGS, "env": self._relay_env(self.root),
                  "timeoutSeconds": -1}
        return {".agents/mcp_config.json": json.dumps({"mcpServers": {"pikopark": server}}, ensure_ascii=False)}

    def _event(self, ev: dict) -> list:
        kind = ev.get("event")
        if sid := self.session_in(ev):
            self.session_id = sid
            return [f"  [init] session {sid} model {(ev.get('init') or {}).get('model') or self.model_id}"]
        if kind == "result":
            # agy has been seen to stay running after this (soulstream #1624)
            self.turn_ended = True
            result = ev.get("result") or {}
            ok = result.get("status") == "SUCCESS"
            detail = result.get("error") or result.get("response")
            self.info.update(ok=ok, error="" if ok else f"{result.get('status')}: {str(detail)[:300]}")
        elif kind == "step_update":
            return self._step(ev.get("step_update") or {})
        return []

    def _step(self, step: dict) -> list:
        index, done = step.get("step_index"), step.get("state") in ("DONE", "ERROR")
        if step.get("step_type") == "agent_response":
            self.responses[index] = self.responses.get(index, "") + step.get("text_delta", "")
            text = self.responses[index].strip()
            return [f"  [{stamp()}] AGENT: {text}"] if done and text else []
        tool = step.get("tool_info")
        if not tool:
            return []
        out = []
        if index not in self.called:
            self.called.add(index)
            parameters = tool.get("parameters") or {}
            if parameters.get("ToolName") == "run_ticks":
                self.programs += 1
                out.append(_block("PROGRAM (run_ticks)", (parameters.get("Arguments") or {}).get("code", "")))
            else:
                out.append(_block(f"TOOL ({tool.get('name')})", json.dumps(parameters, ensure_ascii=False)))
        if done:
            out.append(_block("RESULT", str(tool.get("error") or tool.get("output") or "")))
        return out


BACKENDS = {b.name: b for b in (Claude, Codex, Agy)}


def create(seat: Seat, env: Mapping, session_id: str | None = None) -> Backend:
    name, model_id = model_of(seat.model)
    if name == "claude":
        return Claude(seat, model_id, wsl_settings(env, seat.root), session_id, seat_env(seat.model, env))
    return BACKENDS[name](seat, model_id, wsl_settings(env, seat.root), session_id)


def read_turn(proc, backend: Backend, raw, write, kill, grace: float = EXIT_GRACE_SECONDS) -> int:
    """Reads a turn's output and returns the CLI's exit code. A CLI still running `grace` seconds after the event
    that ends its turn is killed and counts as a clean exit: that event already says how the turn went."""
    killed = threading.Event()

    def kill_lingering():
        if proc.poll() is None:
            killed.set()
            kill()

    timer = None
    for line in proc.stdout:
        raw.write(line)
        raw.flush()
        for text in backend.read(line):
            write(text)
        if backend.turn_ended and timer is None:
            timer = threading.Timer(grace, kill_lingering)
            timer.daemon = True
            timer.start()
    proc.wait()
    if timer:
        timer.cancel()
    return 0 if killed.is_set() else proc.returncode


def logged_session(backend: str, lines) -> str | None:
    """The session id a seat used last, from its raw output of an earlier run."""
    sid = None
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        sid = BACKENDS[backend].session_in(ev) or sid
    return sid
