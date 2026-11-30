r"""Eight agents play together, one cat each (docs/multiagent.md).

usage: run_coop.py [--until-clears N] [--time-limit MIN] [--seed S] [--models m1,...,m8 | --mix fable:2,opus:2,...]
                   [--retry-first] [--no-record]

The game must be in a stage with 8 players (tools/goto_stage.py 8 1 1). Models: 2 opus, 3 sonnet, 3 haiku,
shuffled over P1..P8 (or --models). Every agent is a Claude Code session in the agent's own config folder,
with one MCP tool (run_ticks, pikopark/coop_relay.py) talking to the coordinator in this process.

Writes agent/logs/coop-<time>/:
  config.json      models, seed, settings          summary.json  how it ended, per-agent turns and cost
  timeline.txt     everything in order, readable    events.jsonl  the same as records (programs, results, chat)
  frames.jsonl     every game frame: buttons, cat positions
  chat.txt / chat.srt   what was said (the .srt lines up with video.mp4)
  agents/Pn.txt    each agent's turns: messages in, its text, its programs, the results it got
  agents/Pn.jsonl  the raw stream-json of each turn
  video.mp4        the game frames that ran (unless --no-record)

Long runs: start it on its own (tools\coop_start.ps1) and stop it with tools\coop_stop.ps1 (makes RUN_DIR\STOP);
the run then ends like on a clear: recording closed, chat.srt and summary.json written."""
import argparse, datetime, json, os, random, shutil, subprocess, sys, threading, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from pikopark import coop                      # noqa: E402
from pikopark.game import Game                 # noqa: E402

CLAUDE = os.path.expanduser(r"~\.local\bin\claude.exe")
if not os.path.exists(CLAUDE):
    CLAUDE = shutil.which("claude") or CLAUDE
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
CONFIG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "pikopark-agent", "claude-config")
MODELS = ["opus"] * 2 + ["sonnet"] * 3 + ["haiku"] * 3
# Full model ids: the aliases follow the installed Claude Code's idea of "latest" (an old CLI gave 4.x models).
MODEL_IDS = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5",
             "haiku": "claude-haiku-5-5"}
MAX_FAILED_TURNS = 5


def agent_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC_", "CLAUDE_", "CLAUDECODE", "MCP_"))}
    env["CLAUDE_CONFIG_DIR"] = CONFIG_DIR
    env.update({"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "MCP_CONNECTION_NONBLOCKING": "false", "MCP_TOOL_TIMEOUT": "86400000",   # a program may wait long for the others
                "PYTHONIOENCODING": "utf-8"})
    return env


def stamp() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


class Agent:
    def __init__(self, n: int, model: str, run_dir: str, addr, prompt: str, effort: str | None,
                 resume_sid: str | None = None):
        self.n, self.model, self.prompt, self.effort = n, model, prompt, effort
        self.sid = resume_sid or str(uuid.uuid4())
        self.resumed = bool(resume_sid)        # continue an earlier run's Claude session (--continue)
        self.turns = 0; self.cost = 0.0; self.failed = 0; self.programs = 0
        self.proc = None
        self.work = os.path.join(HERE, "work", "coop", f"P{n}")
        os.makedirs(self.work, exist_ok=True)
        self.mcp_path = os.path.join(self.work, "mcp.json")
        json.dump({"mcpServers": {"pikopark": {"command": PY, "args": ["-m", "pikopark.coop_relay"], "cwd": ROOT,
                                               "env": {"PYTHONPATH": ROOT, "PYTHONIOENCODING": "utf-8",
                                                       "PIKOPARK_PLAYER": str(n),
                                                       "PIKOPARK_COOP_ADDR": f"{addr[0]}:{addr[1]}"}}}},
                  open(self.mcp_path, "w", encoding="utf-8"))
        self.raw = open(os.path.join(run_dir, "agents", f"P{n}.jsonl"), "a", encoding="utf-8")
        self.trace = open(os.path.join(run_dir, "agents", f"P{n}.txt"), "a", encoding="utf-8")

    def write(self, text: str):
        self.trace.write(text + "\n"); self.trace.flush()

    def turn(self, message: str) -> dict:
        """One Claude Code turn (headless). Returns {"ok", "cost", "turns", "error"}."""
        self.turns += 1
        args = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose",
                "--mcp-config", self.mcp_path, "--strict-mcp-config",
                "--tools", "", "--allowedTools", "mcp__pikopark__run_ticks",
                "--permission-mode", "dontAsk", "--system-prompt", self.prompt,
                "--model", MODEL_IDS.get(self.model, self.model), "--setting-sources", "project", "--disable-slash-commands"]
        args += ["--session-id", self.sid] if self.turns == 1 and not self.resumed else ["--resume", self.sid]
        if self.effort:
            args += ["--effort", self.effort]
        self.write(f"\n===== turn {self.turns}  {datetime.datetime.now().isoformat(timespec='seconds')}  ({self.model})\n"
                   f">>> message in:\n{message}\n")
        info = {"ok": False, "cost": 0.0, "turns": 0, "error": ""}
        t0 = time.time()
        try:
            self.proc = subprocess.Popen(args, cwd=self.work, env=agent_env(), stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace")
            self.proc.stdin.write(message); self.proc.stdin.close()
            for line in self.proc.stdout:
                self.raw.write(line); self.raw.flush()
                self._trace_event(line, info)
            self.proc.wait()
        except OSError as e:
            info["error"] = f"could not start claude: {e}"
        rc = self.proc.returncode if self.proc else -1
        if rc != 0 and not info["error"]:
            info["error"] = f"claude exited with {rc}"
        info["seconds"] = round(time.time() - t0, 1)
        self.write(f"<<< turn {self.turns} ended in {info['seconds']} s: ok={info['ok']} cost={info['cost']} "
                   f"error={info['error'] or '-'}")
        return info

    def _trace_event(self, line: str, info: dict):
        try:
            ev = json.loads(line)
        except ValueError:
            self.write("  ! " + line.rstrip()); return
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            tools = [x for x in ev.get("tools", []) if "pikopark" in x]
            self.write(f"  [init] session {ev.get('session_id')} model {ev.get('model')} tools {tools}")
            want = MODEL_IDS.get(self.model, self.model)
            if ev.get("model") and ev.get("model") != want:
                self.write(f"  !! asked for {want}, the session runs {ev.get('model')}")
            if not tools:
                self.write(f"  !! the pikopark MCP server did not start: {ev.get('mcp_servers')}")
        elif t == "assistant":
            for c in ev["message"].get("content", []):
                if c.get("type") == "text" and c["text"].strip():
                    self.write(f"  [{stamp()}] AGENT: {c['text'].strip()}")
                elif c.get("type") == "thinking" and c.get("thinking", "").strip():
                    self.write(f"  [{stamp()}] (thinking) {c['thinking'].strip()}")
                elif c.get("type") == "tool_use":
                    self.programs += 1
                    code = (c.get("input") or {}).get("code", "")
                    self.write(f"  [{stamp()}] PROGRAM ({c['name'].split('__')[-1]}):\n    " + code.replace("\n", "\n    "))
        elif t == "user":
            for c in ev["message"].get("content", []):
                if c.get("type") == "tool_result":
                    txt = c.get("content")
                    if isinstance(txt, list):
                        txt = "\n".join(x.get("text", "[image]") if isinstance(x, dict) else str(x) for x in txt)
                    self.write(f"  [{stamp()}] RESULT:\n    " + str(txt).replace("\n", "\n    "))
        elif t == "result":
            info["ok"] = not ev.get("is_error") and ev.get("subtype") == "success"
            info["cost"] = ev.get("total_cost_usd") or 0.0
            info["turns"] = ev.get("num_turns") or 0
            if not info["ok"]:
                info["error"] = f"{ev.get('subtype')}: {str(ev.get('result'))[:300]}"
            self.cost += info["cost"]

    def kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


def agent_loop(a: Agent, c: coop.Coordinator, first: str):
    msg = first
    while not c.stop_reason:
        c.log("turn", f"{coop.who(a.n)} [{a.model}] turn {a.turns + 1} starts", player=a.n, turn=a.turns + 1)
        info = a.turn(msg)
        c.log("turn", f"{coop.who(a.n)} [{a.model}] turn {a.turns} ended in {info.get('seconds')} s, "
                      f"${info['cost']:.4f}{' ERROR ' + info['error'] if info['error'] else ''}",
              player=a.n, turn=a.turns, **info)
        print(f"[{stamp()}] P{a.n} ({a.model}) turn {a.turns} done in {info.get('seconds')} s"
              + (f"  ERROR {info['error']}" if info["error"] else ""), flush=True)
        a.failed = a.failed + 1 if info["error"] else 0
        if a.failed >= MAX_FAILED_TURNS:
            c.stop(f"P{a.n}'s Claude session failed {a.failed} turns in a row (see agents/P{a.n}.txt)")
            return
        if a.failed:
            time.sleep(min(60, 5 * a.failed))
        c.agent_idle(a.n)
        text = c.wait_pending(a.n)
        if text is None:
            return
        msg = "Your last turn has ended. This is what happened after it:\n\n" + text


def session_of(run_dir: str, n: int) -> str | None:
    """The Claude session id agent Pn used last in an earlier run (from its stream-json init events)."""
    sid = None
    try:
        with open(os.path.join(run_dir, "agents", f"P{n}.jsonl"), encoding="utf-8") as f:
            for line in f:
                if '"init"' in line:
                    try:
                        sid = json.loads(line).get("session_id") or sid
                    except ValueError:
                        continue
    except OSError:
        pass
    return sid


def logged_in() -> bool:
    env = agent_env()
    r = subprocess.run([CLAUDE, "auth", "status"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return bool(json.loads(r.stdout).get("loggedIn"))
    except ValueError:
        return False


def write_chat(c: coop.Coordinator, run_dir: str, rec_frame0):
    with open(os.path.join(run_dir, "chat.txt"), "w", encoding="utf-8") as f:
        for m in c.chat:
            f.write(f"[frame {m['frame']}] {coop.who(m['from'])}: {m['text']}\n")
    if rec_frame0 is None:
        return
    def ts(sec):
        sec = max(0.0, sec)
        return f"{int(sec // 3600):02}:{int(sec % 3600 // 60):02}:{int(sec % 60):02},{int(sec * 1000 % 1000):03}"
    with open(os.path.join(run_dir, "chat.srt"), "w", encoding="utf-8") as f:
        for k, m in enumerate(c.chat, 1):
            t = (m["frame"] - rec_frame0) / 60
            f.write(f"{k}\n{ts(t)} --> {ts(t + 3)}\n{coop.who(m['from'])}: {m['text']}\n\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--until-clears", type=int, default=0, help="stop after this many stage clears (0: no limit)")
    ap.add_argument("--time-limit", type=float, default=30, help="minutes of game time")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--models", help="eight comma-separated models for P1..P8 (default: 2 opus, 3 sonnet, 3 haiku shuffled)")
    ap.add_argument("--mix", help="how many of each model, shuffled over P1..P8, e.g. fable:2,opus:2,sonnet:2,haiku:2")
    ap.add_argument("--effort")
    ap.add_argument("--retry-first", action="store_true", help="restart the stage before playing")
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--continue", dest="cont", metavar="RUN_DIR",
                    help="go on with an earlier run's agents: same models, each agent's Claude session resumed")
    ap.add_argument("--note", default="", help="with --continue: what to tell the agents about the break")
    a = ap.parse_args()
    prev_sessions = {}
    if a.cont:
        prev = json.load(open(os.path.join(a.cont, "config.json"), encoding="utf-8-sig"))
        a.models = ",".join(prev["models"][f"P{i}"] for i in range(1, 9))
        for i in range(1, 9):
            prev_sessions[i] = prev.get("sessions", {}).get(f"P{i}") or session_of(a.cont, i)
            if not prev_sessions[i]:
                sys.exit(f"no Claude session found for P{i} in {a.cont}")

    if not logged_in():
        sys.exit(f"The agents' Claude config folder is not logged in: run tools\\agent_login.ps1 ({CONFIG_DIR})")
    seed = a.seed if a.seed is not None else random.randrange(1 << 30)
    pool = MODELS
    if a.mix:
        pool = [m for part in a.mix.split(",") for m in [part.split(":")[0]] * int(part.split(":")[1])]
    models = a.models.split(",") if a.models else random.Random(seed).sample(pool, len(pool))
    if len(models) != 8:
        sys.exit("--models needs eight entries")
    run_dir = os.path.join(HERE, "logs", "coop-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.join(run_dir, "agents"), exist_ok=True)
    with open(os.path.join(HERE, "logs", "coop-latest.txt"), "w", encoding="utf-8") as f:
        f.write(run_dir)                            # tools\coop_stop.ps1 reads it

    g = Game()
    if a.retry_first:
        g.pause(); g.retry(); g.step(60)
    c = coop.Coordinator(g, run_dir, int(a.time_limit * 3600), a.until_clears)
    c.start()
    addr = coop.serve(c)
    rec_frame0 = None
    if not a.no_record:
        rec_frame0 = g.snap().frame
        print(g.rec_start(os.path.join(run_dir, "video.mp4")))
    template = open(os.path.join(HERE, "coop-prompt.md"), encoding="utf-8").read()
    version = subprocess.run([CLAUDE, "--version"], capture_output=True, text=True).stdout.strip()
    config = {"seed": seed, "models": {f"P{i + 1}": m for i, m in enumerate(models)}, "args": vars(a),
              "coordinator": list(addr), "stage": g.where(c.stage), "start_frame": c.cur.frame,
              "rec_frame0": rec_frame0, "claude": version, "prompt_template": template}
    json.dump(config, open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    c.log("config", "models: " + ", ".join(f"P{i + 1} {m}" for i, m in enumerate(models)) + f" (seed {seed})", **config)
    print("run:", run_dir)
    print("models:", ", ".join(f"P{i + 1}={m}" for i, m in enumerate(models)), flush=True)

    agents, threads = [], []
    for i, m in enumerate(models, 1):
        others = ", ".join(coop.who_n(j) for j in range(1, 9) if j != i)
        prompt = template.format(who=coop.who_n(i), others=others)
        ag = Agent(i, m, run_dir, addr, prompt, a.effort, prev_sessions.get(i))
        with c.cv:
            if a.cont:
                first = ("The game was paused for a while and now goes on." + (f" {a.note}" if a.note else "")
                         + f" Now: {g.where(c.stage)}. This is the screen now:\n\n" + c.state_text(i))
            else:
                first = "The game has started. This is the screen now:\n\n" + c.state_text(i)
        agents.append(ag)
        config.setdefault("sessions", {})[f"P{i}"] = ag.sid
        th = threading.Thread(target=agent_loop, args=(ag, c, first), name=f"P{i}", daemon=True)
        threads.append(th)
    config["continues"] = a.cont
    json.dump(config, open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    t0 = time.time()
    for th in threads:
        th.start()
    stop_file = os.path.join(run_dir, "STOP")
    try:
        while any(th.is_alive() for th in threads) and not c.stop_reason:
            if os.path.exists(stop_file):           # tools\coop_stop.ps1, or create the file by hand
                c.stop("stopped by the user (STOP file)")
                break
            time.sleep(1)
    except KeyboardInterrupt:
        c.stop("stopped by the user")
    if not c.stop_reason:
        c.stop("every agent stopped")
    deadline = time.time() + 180          # let the turns in progress end on their own
    for th in threads:
        th.join(max(0.0, deadline - time.time()))
    for ag in agents:
        ag.kill()
    if not a.no_record:
        try:
            print(g.rec_stop())
        except (OSError, ValueError, RuntimeError) as e:   # the game is gone (closed window): still write the rest
            print("could not stop the recording:", e)
            c.log("stop", f"could not stop the recording (is the game still running?): {e}")
    write_chat(c, run_dir, rec_frame0)
    summary = {"stop_reason": c.stop_reason, "clears": c.clears, "game_frames": c.frames_run,
               "game_minutes": round(c.frames_run / 3600, 2), "wall_minutes": round((time.time() - t0) / 60, 1),
               "said": len(c.chat),
               "agents": {f"P{ag.n}": {"model": ag.model, "turns": ag.turns, "programs": ag.programs,
                                       "cost_usd": round(ag.cost, 4)} for ag in agents},
               "cost_usd": round(sum(ag.cost for ag in agents), 4)}
    json.dump(summary, open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    c.log("summary", json.dumps(summary, ensure_ascii=False), **summary)
    c.close()
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
