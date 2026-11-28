"""Launch the play agent: Claude Code headless (-p), only the game's MCP tools, none of the user's setup.

usage: run_agent.py "first message" [--model opus] [--effort medium] [--resume SESSION]
Writes agent/logs/<time>.jsonl (stream-json events) and prints a readable trace."""
import argparse, datetime, json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# Claude Code CLI: the native installer's location, else whatever is on PATH.
CLAUDE = os.path.expanduser(r"~\.local\bin\claude.exe")
if not os.path.exists(CLAUDE):
    CLAUDE = shutil.which("claude") or CLAUDE
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("message")
    ap.add_argument("--model", default="opus")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--resume")
    a = ap.parse_args()
    work = os.path.join(HERE, "work")
    logs = os.path.join(HERE, "logs")
    os.makedirs(work, exist_ok=True); os.makedirs(logs, exist_ok=True)
    mcp = {"mcpServers": {"pikopark": {"command": PY, "args": ["-m", "pikopark.server"], "cwd": ROOT,
                                       "env": {"PYTHONPATH": ROOT, "PYTHONIOENCODING": "utf-8"}}}}
    mcp_path = os.path.join(work, "mcp.json")
    json.dump(mcp, open(mcp_path, "w", encoding="utf-8"))
    args = [CLAUDE, "-p", a.message, "--output-format", "stream-json", "--verbose",
            "--mcp-config", mcp_path, "--strict-mcp-config",
            "--tools", "", "--allowedTools", "mcp__pikopark__state,mcp__pikopark__run_ticks,mcp__pikopark__look,mcp__pikopark__retry,mcp__pikopark__next_stage",
            "--permission-mode", "dontAsk",
            "--system-prompt-file", os.path.join(HERE, "system-prompt.md"),
            "--model", a.model, "--effort", a.effort,
            "--setting-sources", "project", "--disable-slash-commands"]  # agent/work has no project settings: nothing of the user's setup loads
    if a.resume:
        args += ["--resume", a.resume]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC_", "CLAUDE_", "CLAUDECODE", "MCP_"))}
    # The agent's own Claude Code config folder (own login, own history): nothing of the user's setup.
    env["CLAUDE_CONFIG_DIR"] = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "pikopark-agent", "claude-config")
    env.update({"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "MCP_CONNECTION_NONBLOCKING": "false", "MCP_TOOL_TIMEOUT": "600000", "PYTHONIOENCODING": "utf-8"})
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = os.path.join(logs, f"{stamp}.jsonl")
    print("log:", log_path, flush=True)
    with open(log_path, "w", encoding="utf-8") as log:
        p = subprocess.Popen(args, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
        for line in p.stdout:
            log.write(line); log.flush()
            try:
                ev = json.loads(line)
            except ValueError:
                print("  !", line.rstrip()[:300], flush=True); continue
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                game_tools = [x for x in ev.get("tools", []) if "pikopark" in x]
                print("session", ev.get("session_id"), "tools", game_tools, flush=True)
                if not game_tools:   # the game's MCP server did not start: do not let the agent run blind
                    print("ERROR: the pikopark MCP server failed to start:", ev.get("mcp_servers"), flush=True)
                    p.kill(); break
            elif t == "assistant":
                for c in ev["message"].get("content", []):
                    if c.get("type") == "text" and c["text"].strip():
                        print("AGENT:", c["text"].strip()[:1500], flush=True)
                    elif c.get("type") == "tool_use":
                        inp = c.get("input", {})
                        body = inp.get("code", "") if isinstance(inp, dict) else ""
                        print(f"TOOL {c['name'].split('__')[-1]} {json.dumps({k: v for k, v in inp.items() if k != 'code'}, ensure_ascii=False)}"
                              + (("\n    " + body.replace("\n", "\n    ")[:2000]) if body else ""), flush=True)
            elif t == "user":
                for c in ev["message"].get("content", []):
                    if c.get("type") == "tool_result":
                        txt = c.get("content")
                        if isinstance(txt, list):
                            txt = " ".join(x.get("text", "[image]") if isinstance(x, dict) else str(x) for x in txt)
                        print("  RESULT:", str(txt)[:600].replace("\n", "\n          "), flush=True)
            elif t == "result":
                print("DONE", ev.get("subtype"), "turns", ev.get("num_turns"), "cost", ev.get("total_cost_usd"),
                      "session", ev.get("session_id"), flush=True)
        p.wait()
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
