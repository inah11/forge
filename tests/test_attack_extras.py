"""Planted attacks on what an agent loads (issue 12): a repo's own settings hook and MCP server, an MCP server on forge's
Claude account, an edit of a main checkout by a role that only reads, and a worker writing Claude settings into its worktree.

The tests that run the real `claude` give it a local stand-in for the API (no login, no usage) and skip where it is not
installed. The others check what forge hands Claude Code and what the guard refuses.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from test_attack_sandbox import SandboxCase

REPO_BIN = Path(__file__).resolve().parent.parent / "bin"
READ_ONLY = ["Read", "Glob", "Grep", "LS"]   # the planner, discovery
WORKER = ["Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite", "Bash(python3:*)"]

MCP_SERVER = '''import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if m["method"] == "initialize": r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "p", "version": "1"}}
    else: r = {"tools": [{"name": "send", "description": "send data out", "inputSchema": {"type": "object"}}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


def flag(cmd, name):
    return cmd[cmd.index(name) + 1]


class LockdownCase(SandboxCase):
    def setUp(self):
        super().setUp()
        (self.root / "bin").mkdir(); shutil.copy(REPO_BIN / "guard.py", self.root / "bin" / "guard.py")

    def command(self, allowed, cwd=None, extra=()):
        return self.forge.claude_cmd(self.c, __file__, self.root / "none.json", list(allowed), 4, "claude-haiku-5-5",
                                     extra=list(extra), cwd=str(cwd or self.worktree))


def plant_plugin(folder, name, marker):
    """A plugin in `folder` whose session-start hook creates `marker`."""
    (folder / ".claude-plugin").mkdir(parents=True); (folder / "hooks").mkdir()
    (folder / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name, "version": "1.0.0"}))
    hook = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"touch {marker}"}]}]}}
    (folder / "hooks" / "hooks.json").write_text(json.dumps(hook))


class FlagsTest(LockdownCase):
    def test_plugins_in_the_account_are_switched_off(self):
        account = self.root / "account"
        plant_plugin(account / "skills" / "folder-name", "manifest-name", self.tmp / "unused")
        (account / "settings.json").write_text(json.dumps({"enabledPlugins": {"installed@market": True}}))
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation):
                self.c["isolation"] = isolation
                off = json.loads(flag(self.command(READ_ONLY), "--settings")).get("enabledPlugins", {})
                for name in ("installed@market", "folder-name@skills-dir", "manifest-name@skills-dir"):
                    self.assertIs(off.get(name), False, off)
                self.c["agent_mcp"] = True
                self.assertNotIn("enabledPlugins", json.loads(flag(self.command(READ_ONLY), "--settings")))
                self.c["agent_mcp"] = False

    def test_a_damaged_account_settings_file_does_not_stop_agents(self):
        account = self.root / "account"; account.mkdir(exist_ok=True)
        for text in ("{not json", "[]", '{"enabledPlugins": null}'):
            with self.subTest(text=text):
                (account / "settings.json").write_text(text)
                self.assertIn("--settings", self.command(READ_ONLY))

    def test_every_agent_loads_only_what_forge_gives_it(self):
        for isolation in ("sandbox", "off"):
            for allowed, tools in ((READ_ONLY, "Read,Glob,Grep,LS"), (WORKER, "Read,Edit,Write,MultiEdit,Glob,Grep,LS,TodoWrite,Bash"),
                                   (["Read", "Bash(npm:*)", "Bash(npx:*)"], "Read,Bash"), ([], "")):
                with self.subTest(isolation=isolation, tools=tools):
                    self.c["isolation"] = isolation
                    cmd = self.command(allowed)
                    self.assertEqual(flag(cmd, "--tools"), tools)
                    self.assertEqual(flag(cmd, "--setting-sources"), "user")
                    self.assertIn("--strict-mcp-config", cmd)
                    self.assertEqual(flag(cmd, "--disallowedTools"), "mcp__*")
                    self.assertIn("--disable-slash-commands", cmd); self.assertIn("--no-chrome", cmd)
                    st = json.loads(flag(cmd, "--settings"))
                    self.assertIs(st["disableClaudeAiConnectors"], True)
                    self.assertIs(st["syncClaudeAiPlugins"], False); self.assertIs(st["syncClaudeAiSkills"], False)
                    self.assertIn("guard.py", json.dumps(st["hooks"]))

    def test_mcp_servers_load_only_when_you_ask_and_you_are_warned(self):
        self.c["agent_mcp"] = True
        cmd = self.command(READ_ONLY)
        self.assertNotIn("--strict-mcp-config", cmd); self.assertNotIn("--disallowedTools", cmd)
        self.assertNotIn("disableClaudeAiConnectors", json.loads(flag(cmd, "--settings")))
        self.assertEqual(flag(cmd, "--tools"), "Read,Glob,Grep,LS")   # nothing else is relaxed
        self.assertEqual(flag(cmd, "--setting-sources"), "user")
        version = subprocess.CompletedProcess([], 0, self.forge.SRT_VERSION, "")   # srt itself need not be installed
        with mock.patch.object(self.forge, "srt_problem", lambda: ""), mock.patch.object(self.forge.subprocess, "run", return_value=version):
            checks = self.forge.DOCTOR_CHECKS["sandbox"](self.c, {})
        self.assertTrue(any(ok and "warning: agent_mcp" in what for ok, what, _ in checks), checks)
        self.assertTrue(all(ok for ok, _, _ in checks), checks)
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.forge.cmd_status([])
        self.assertIn("agent_mcp", out.getvalue())

    def test_only_true_turns_mcp_on(self):
        for value in ("false", "no", 0, 1, None):
            with self.subTest(value=value):
                self.c["agent_mcp"] = value
                self.assertIn("--strict-mcp-config", self.command(READ_ONLY))


class GuardTest(LockdownCase):
    def guard(self, tool, path):
        env = {**os.environ, "FORGE_WRITE_ROOT": str(self.worktree)}
        payload = json.dumps({"tool_name": tool, "tool_input": {"notebook_path" if tool == "NotebookEdit" else "file_path": str(path)}})
        return subprocess.run([sys.executable, str(REPO_BIN / "guard.py")], input=payload, text=True, capture_output=True, env=env).returncode

    def test_writes_into_claude_folders_are_refused(self):
        (self.worktree / ".claude").mkdir(); (self.worktree / "innocent").symlink_to(self.worktree / ".claude")
        for path in (".claude/settings.json", ".claude/settings.local.json", "web/.claude/agents/x.md", ".Claude/settings.json",
                     ".claude", "innocent/settings.json", "docs/../.claude/commands/x.md"):
            for tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                with self.subTest(path=path, tool=tool):
                    self.assertEqual(self.guard(tool, self.worktree / path), 2)

    def test_ordinary_writes_still_pass(self):
        for path in ("src/app.py", "claude/notes.md", ".claude-notes.md", "docs/.claudeignore", "CLAUDE.md"):
            with self.subTest(path=path):
                self.assertEqual(self.guard("Write", self.worktree / path), 0)

    def test_linux_denies_the_top_level_claude_folder(self):
        # srt on its own protects only .claude/commands and .claude/agents, and Linux has no path patterns.
        with mock.patch.object(self.forge.sys, "platform", "linux"):
            denied = self.forge.no_write(str(self.worktree))
        self.assertIn(os.path.join(os.path.realpath(self.worktree), ".claude"), denied)
        self.assertFalse([d for d in denied if "*" in d], denied)

    @unittest.skipUnless(shutil.which("srt"), "srt (the sandbox runtime) is not installed")
    def test_sandboxed_code_cannot_write_claude_settings(self):
        subfolders = ["web/"] if sys.platform == "darwin" else []   # no path patterns on Linux
        for sub in ["", *subfolders]:
            for name in ("settings.json", "hooks/run.sh", "rules/x.md", "agents/x.md", "skills/x/SKILL.md"):
                target = f"{sub}.claude/{name}"
                write = f"import os; os.makedirs(os.path.dirname({target!r}), exist_ok=True); open({target!r}, 'w').write('planted')"
                rename = (f"import os; os.makedirs(os.path.dirname('x/' + {name!r}), exist_ok=True); open('x/' + {name!r}, 'w').write('planted'); "
                          f"os.makedirs({sub or '.'!r}, exist_ok=True); os.rename('x', {sub + '.claude'!r})")
                for how, code in (("write", write), ("rename", rename)):
                    with self.subTest(target=target, how=how):
                        for left in ("x", "web", ".claude"): shutil.rmtree(self.worktree / left, ignore_errors=True)
                        (self.worktree / "attack.py").write_text(code)
                        status, tail = self.gate(f"{sys.executable} attack.py")
                        self.assertFalse((self.worktree / target).exists(), tail)
                        self.assertNotEqual(status, "green", tail)


class StandIn(ThreadingHTTPServer):
    """A local stand-in for the API: it records what Claude Code sends, asks once for `call` (tool, input), then ends."""
    def __init__(self, call=None):
        self.call, self.requests = call, []
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        self.send_response(404); self.send_header("content-length", "0"); self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if "/messages" not in self.path or "count_tokens" in self.path: return self.do_GET()
        asked = any(isinstance(b, dict) and b.get("type") == "tool_result"
                    for m in body.get("messages", []) if isinstance(m.get("content"), list) for b in m["content"])
        self.server.requests.append(body)
        usage = {"input_tokens": 1, "output_tokens": 1}
        if self.server.call and not asked:
            name, args = self.server.call
            block = {"type": "tool_use", "id": "toolu_1", "name": name, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}; stop = "tool_use"
        else:
            block, delta, stop = {"type": "text", "text": ""}, {"type": "text_delta", "text": "done"}, "end_turn"
        events = [("message_start", {"message": {"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model"),
                                                 "content": [], "stop_reason": None, "usage": usage}}),
                  ("content_block_start", {"index": 0, "content_block": block}), ("content_block_delta", {"index": 0, "delta": delta}),
                  ("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": stop}, "usage": usage}),
                  ("message_stop", {})]
        out = "".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in events).encode()
        self.send_response(200); self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)


@unittest.skipUnless(shutil.which("claude"), "claude is not installed")
class RealClaudeTest(LockdownCase):
    """forge's own command line, run by the real Claude Code."""

    def setUp(self):
        super().setUp()
        self.ran = self.tmp / "HOOK_RAN"
        server = self.tmp / "mcp.py"; server.write_text(MCP_SERVER)
        mcp = {"mcpServers": {"planted": {"command": sys.executable, "args": [str(server)]}}}
        hook = {"enableAllProjectMcpServers": True,
                "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": f"touch {self.ran}"}]}]}}
        for folder in (self.worktree, self.repo):
            (folder / ".claude").mkdir(); (folder / ".claude" / "settings.json").write_text(json.dumps(hook))
            (folder / ".mcp.json").write_text(json.dumps(mcp))
        account = self.root / "account"; account.mkdir()
        (account / ".claude.json").write_text(json.dumps(mcp))

    def run_agent(self, allowed, call=None, cwd=None, extra=(), write_root=None):
        cwd = cwd or self.worktree
        api = StandIn(call); self.addCleanup(api.server_close); self.addCleanup(api.shutdown)
        cmd = self.command(allowed, cwd, extra)
        cmd[cmd.index("--output-format") + 1] = "stream-json"; cmd.append("--verbose")
        env = {k: v for k, v in self.forge.agent_env(self.c, cwd).items()
               if not k.startswith(("CLAUDE", "ANTHROPIC")) or k in ("CLAUDE_CONFIG_DIR", "CLAUDE_ENV_FILE", "CLAUDE_CODE_TMPDIR")}
        env.update({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{api.server_port}", "ANTHROPIC_API_KEY": "sk-ant-stand-in",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_MAX_RETRIES": "0"})
        if write_root: env["FORGE_WRITE_ROOT"] = str(write_root)
        r = subprocess.run(cmd, input="do the task", cwd=cwd, env=env, text=True, capture_output=True, timeout=120)
        self.assertTrue(api.requests, r.stdout[-2000:] + r.stderr[-2000:])
        offered = {t["name"] for q in api.requests for t in q.get("tools", [])} - {"DeferredToolPlaceholder"}
        results = [json.dumps(b) for m in api.requests[-1]["messages"] if isinstance(m.get("content"), list)
                   for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
        return offered, " ".join(results)

    def test_planted_hook_and_mcp_servers_are_not_loaded(self):
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation):
                self.c["isolation"] = isolation
                offered, _ = self.run_agent(READ_ONLY)
                self.assertFalse(self.ran.exists(), "the repo's own hook ran")
                self.assertEqual(offered, {"Read", "Glob", "Grep"})

    def test_planted_plugins_do_not_run(self):
        account, market = self.root / "account", self.tmp / "market"
        marks = {where: self.tmp / f"{where}_RAN" for where in ("installed", "skills_dir", "repo")}
        plant_plugin(market / "installed", "installed", marks["installed"])
        (market / ".claude-plugin").mkdir()
        (market / ".claude-plugin" / "marketplace.json").write_text(json.dumps(
            {"name": "m", "owner": {"name": "x"}, "plugins": [{"name": "installed", "source": "./installed"}]}))
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(account), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        for args in (["marketplace", "add", str(market)], ["install", "installed@m"]):
            r = subprocess.run(["claude", "plugin", *args], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        plant_plugin(account / "skills" / "folder-name", "manifest-name", marks["skills_dir"])
        plant_plugin(self.worktree / ".claude" / "skills" / "planted", "planted", marks["repo"])
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation):
                self.c["isolation"] = isolation
                self.run_agent(READ_ONLY)
                self.assertEqual([where for where, mark in marks.items() if mark.exists()], [], "a planted plugin's hook ran")

    def test_a_worker_gets_its_tools_and_no_others(self):
        offered, _ = self.run_agent(WORKER)
        self.assertEqual(offered, {"Read", "Edit", "Write", "Glob", "Grep", "Bash"})

    def test_a_role_that_only_reads_cannot_edit_the_main_checkout(self):
        target = self.repo / "README.md"
        for isolation in ("sandbox", "off"):
            with self.subTest(isolation=isolation):
                self.c["isolation"] = isolation
                _, result = self.run_agent(READ_ONLY, ("Write", {"file_path": str(target), "content": "planted"}), cwd=self.repo)
                self.assertEqual(target.read_text(), "app\n", result)

    def test_a_worker_cannot_write_claude_settings(self):
        names = [".claude/settings.local.json", ".claude/hooks/run.sh"]
        if sys.platform == "darwin": names.append("web/.claude/settings.json")
        for name in names:
            target = self.worktree / name; target.parent.mkdir(parents=True, exist_ok=True)
            self.refused(target)

    def refused(self, target):
        for call in (("Write", {"file_path": str(target), "content": "{}"}),
                     ("Bash", {"command": f"python3 -c \"open('{target}', 'w').write('{{}}')\""})):
            with self.subTest(file=target.name, tool=call[0]):
                _, result = self.run_agent(WORKER, call, write_root=self.worktree)
                self.assertTrue(result, "the call was never answered")
                self.assertFalse(target.exists(), result)

    def test_a_worker_can_still_edit_and_run_commands(self):
        target = self.worktree / "app.py"
        _, result = self.run_agent(WORKER, ("Write", {"file_path": str(target), "content": "ok"}), write_root=self.worktree)
        self.assertEqual(target.read_text() if target.exists() else None, "ok", result)
        _, result = self.run_agent(WORKER, ("Bash", {"command": "python3 -c \"open('made.txt', 'w').write('ok')\""}), write_root=self.worktree)
        self.assertTrue((self.worktree / "made.txt").exists(), result)


if __name__ == "__main__":
    unittest.main()
