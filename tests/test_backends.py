import io
import json
import os
import shlex
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent"))
import backends  # noqa: E402

ROOT = r"D:\pikopark-mcp"
WORK = r"D:\pikopark-mcp\agent\work\coop\P3"
WSL_ROOT = "/mnt/d/pikopark-mcp"
WSL_WORK = "/mnt/d/pikopark-mcp/agent/work/coop/P3"
WSL_ARGV = ["wsl.exe", "-d", "Ubuntu", "--cd", WSL_WORK, "--", "bash", "-l", WSL_WORK + "/turn.sh"]
PROMPT = "You are P3.\nPlay together."
CLAUDE = r"C:\bin\claude.exe"


def make(model, effort=None, env=None):
    seat = backends.Seat(n=3, model=model, work=WORK, root=ROOT, addr=("127.0.0.1", 47000), prompt=PROMPT,
                         effort=effort, claude=CLAUDE, python=ROOT + r"\.venv\Scripts\python.exe")
    return backends.create(seat, env or {})


def exec_args(turn):
    return shlex.split(turn.files["turn.sh"].split("\nexec ", 1)[1])


def value_after(args, flag):
    return args[args.index(flag) + 1]


class ModelTable(unittest.TestCase):
    def test_eight_models(self):
        want = {"fable": ("claude", "claude-fable-5-2"), "opus": ("claude", "claude-opus-5-5"),
                "sonnet": ("claude", "claude-sonnet-5-5"), "astra": ("codex", "gpt-6.2-astra"),
                "sol": ("codex", "gpt-6.2-sol"), "terra": ("codex", "gpt-6.1-terra"),
                "carbon": ("agy", "gemini-4-carbon"), "neon": ("agy", "gemini-4-neon")}
        for key, pair in want.items():
            backend = make(key)
            self.assertEqual((backend.name, backend.model_id), pair, key)


class CodexSeat(unittest.TestCase):
    def test_first_turn_then_resume(self):
        backend = make("astra")
        first = backend.prepare("The game has started.")
        self.assertEqual(first.argv, WSL_ARGV)
        script = first.files["turn.sh"]
        self.assertTrue(script.startswith(f"echo $$ > {WSL_WORK}/agent.pid\n"))
        self.assertIn("exec --json", script)
        args = exec_args(first)
        self.assertEqual(value_after(args, "-m"), "gpt-6.2-astra")
        self.assertEqual(value_after(args, "-C"), WSL_WORK)
        for setting in (f'mcp_servers.pikopark.command="{WSL_ROOT}/.venv-wsl/bin/python"',
                        'mcp_servers.pikopark.env.PIKOPARK_PLAYER="3"',
                        'mcp_servers.pikopark.env.PIKOPARK_COOP_ADDR="127.0.0.1:47000"',
                        "mcp_servers.pikopark.tool_timeout_sec=86400"):
            self.assertIn(setting, args)
        self.assertEqual(args[-1], "-")
        self.assertIn("--ignore-user-config", args)
        self.assertIn("--skip-git-repo-check", args)
        self.assertEqual(first.stdin, PROMPT + "\n\nThe game has started.")

        backend.read(json.dumps({"type": "thread.started", "thread_id": "th-123"}))
        second = backend.prepare("This happened.")
        self.assertEqual(second.argv, WSL_ARGV)
        self.assertIn("exec resume th-123 ", second.files["turn.sh"])
        self.assertNotIn("-C", exec_args(second))
        self.assertIn("--ignore-user-config", exec_args(second))
        self.assertIn("--skip-git-repo-check", exec_args(second))
        self.assertIn("mcp_servers.pikopark.tool_timeout_sec=86400", exec_args(second))
        self.assertEqual(second.stdin, "This happened.")


class AgySeat(unittest.TestCase):
    def test_first_turn_then_conversation(self):
        backend = make("carbon")
        first = backend.prepare("The game has started.")
        self.assertEqual(first.argv, WSL_ARGV)
        server = json.loads(first.files[".agents/mcp_config.json"])["mcpServers"]["pikopark"]
        self.assertEqual(server["env"]["PIKOPARK_PLAYER"], "3")
        self.assertEqual(server["env"]["PIKOPARK_COOP_ADDR"], "127.0.0.1:47000")
        self.assertEqual(server["timeoutSeconds"], -1)
        args = exec_args(first)
        self.assertEqual(value_after(args, "--model"), "gemini-4-carbon")
        self.assertEqual(value_after(args, "--output-format"), "stream-json")
        self.assertNotIn("--conversation", args)
        self.assertEqual(json.loads(first.stdin)["message"]["content"], PROMPT + "\n\nThe game has started.")

        backend.read(json.dumps({"event": "init", "conversation_id": "conv-9", "init": {}}))
        second = backend.prepare("This happened.")
        self.assertEqual(value_after(exec_args(second), "--conversation"), "conv-9")
        self.assertEqual(json.loads(second.stdin)["message"]["content"], "This happened.")


class LingeringAgy(unittest.TestCase):
    def test_turn_ends_when_the_process_stays_after_its_result(self):
        backend = make("carbon")
        backend.prepare("go")
        line = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "done"}})
        proc = subprocess.Popen([sys.executable, "-c", f"import time; print({line!r}, flush=True); time.sleep(20)"],
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        raw = io.StringIO()
        started = time.monotonic()
        code = backends.read_turn(proc, backend, raw, lambda text: None, proc.kill, grace=0.2)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(code, 0)
        self.assertTrue(backend.info["ok"])
        self.assertEqual(backend.info["error"], "")
        self.assertEqual(raw.getvalue(), line + "\n")


class Failures(unittest.TestCase):
    def test_codex_turn_failed(self):
        backend = make("sol")
        backend.prepare("go")
        backend.read(json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}))
        self.assertFalse(backend.info["ok"])
        self.assertIn("usage limit reached", backend.info["error"])

    def test_agy_failed_result(self):
        backend = make("neon")
        backend.prepare("go")
        backend.read(json.dumps({"event": "result", "result": {"status": "ERROR", "error": "quota reached"}}))
        self.assertFalse(backend.info["ok"])
        self.assertIn("quota reached", backend.info["error"])


class ClaudeSeat(unittest.TestCase):
    def test_argv_as_before(self):
        backend = make("opus", effort="high")
        sid = backend.session_id

        def want(session_flag):
            return [CLAUDE, "-p", "--output-format", "stream-json", "--verbose",
                    "--mcp-config", os.path.join(WORK, "mcp.json"), "--strict-mcp-config",
                    "--tools", "", "--allowedTools", "mcp__pikopark__run_ticks",
                    "--permission-mode", "dontAsk", "--system-prompt", PROMPT,
                    "--model", "claude-opus-5-5", "--setting-sources", "project", "--disable-slash-commands",
                    session_flag, sid, "--effort", "high"]

        first = backend.prepare("go")
        self.assertEqual(first.argv, want("--session-id"))
        self.assertEqual(first.stdin, "go")
        self.assertEqual(backend.prepare("again").argv, want("--resume"))

    def test_deepseek_plan(self):
        env = {"PIKOPARK_DEEPSEEK_BASE_URL": "https://provider.example.test",
               "PIKOPARK_DEEPSEEK_API_KEY": "example-key"}
        for effort, expected in (("high", "max"), ("xhigh", "xhigh")):
            turn = make("deepseek-4.1", effort=effort, env=env).prepare("go")
            self.assertEqual(value_after(turn.argv, "--model"), "deepseek-v4.1-flash")
            self.assertEqual(value_after(turn.argv, "--effort"), expected)
            self.assertEqual(turn.extra_env["ANTHROPIC_BASE_URL"], env["PIKOPARK_DEEPSEEK_BASE_URL"])
            self.assertEqual(turn.extra_env["ANTHROPIC_API_KEY"], env["PIKOPARK_DEEPSEEK_API_KEY"])
            for name in ("OPUS", "SONNET", "HAIKU"):
                self.assertEqual(turn.extra_env[f"ANTHROPIC_DEFAULT_{name}_MODEL"], "deepseek-v4.1-flash")
            self.assertTrue(all(env["PIKOPARK_DEEPSEEK_API_KEY"] not in arg for arg in turn.argv))

    def test_opus_plan_does_not_use_deepseek_env(self):
        env = {"PIKOPARK_DEEPSEEK_BASE_URL": "https://provider.example.test",
               "PIKOPARK_DEEPSEEK_API_KEY": "example-key"}
        turn = make("opus", effort="high", env=env).prepare("go")
        self.assertNotIn("ANTHROPIC_BASE_URL", turn.extra_env)
        self.assertNotIn("ANTHROPIC_API_KEY", turn.extra_env)
        self.assertEqual(value_after(turn.argv, "--effort"), "high")

    def test_deepseek_requires_settings_before_start(self):
        with self.assertRaisesRegex(ValueError, "PIKOPARK_DEEPSEEK_API_KEY"):
            backends.validate_models(["deepseek-4.1"], {"PIKOPARK_DEEPSEEK_BASE_URL": "https://provider.example.test"})
        backends.validate_models(["opus"], {})


class Paths(unittest.TestCase):
    def test_windows_to_wsl(self):
        self.assertEqual(backends.wsl_path(WORK), WSL_WORK)


if __name__ == "__main__":
    unittest.main()
