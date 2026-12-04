#!/usr/bin/env python3
"""PreToolUse hook: agents may edit and test inside their own worktree, never commit/push/merge, never touch .git,
never write outside FORGE_WRITE_ROOT or into a .claude folder, never run commands against a repo's main checkout (FORGE_PROTECT).
FORGE_BASH_ONLY (a regex): every Bash command must match it completely; set for the refiner, whose only command is the tracker read.
Exit 2 = block (message on stderr is shown to the agent)."""
import json, os, re, sys

BLOCKED = re.compile(
    r"\bgit\s+(commit|push|merge|rebase|reset|checkout|switch|cherry-pick|tag|stash|worktree|am|apply|pull|fetch|branch\s+(-[dDmM]|--delete|--move))\b"
    r"|\bgit\s+remote\s+(add|remove|rm|rename|set-url|prune)\b"
    r"|\bgh\s+(pr|release|repo)\b"
    r"|\bglab\s+mr\b"
    r"|\.git/"
    r"|\bcurl\b.*(-d|--data|-X\s*(POST|PUT|PATCH|DELETE))"
    r"|\brm\s+-rf\s+/"
)

def block(msg):
    print("BLOCKED by forge policy: " + msg, file=sys.stderr); sys.exit(2)

def under(path, root):
    try: return os.path.commonpath([os.path.realpath(path), root]) == root
    except ValueError: return False

def main():
    try: payload = json.load(sys.stdin)
    except Exception: sys.exit(0)
    tool = payload.get("tool_name", ""); inp = payload.get("tool_input", {}) or {}
    root = os.environ.get("FORGE_WRITE_ROOT"); root = os.path.realpath(root) if root else None
    protect = [os.path.realpath(p) for p in os.environ.get("FORGE_PROTECT", "").split(os.pathsep) if p]
    if tool == "Bash":
        cmd = inp.get("command", "")
        only = os.environ.get("FORGE_BASH_ONLY")
        if only is not None and not re.fullmatch(only, cmd.strip()):
            block("this agent may run only the tracker read command, exactly as given (one command, no chains, pipes or substitutions). To change the ticket, put the change in proposed_edits.")
        if BLOCKED.search(cmd): block("git write operations, PR creation and outbound POSTs are not permitted. Edit files and run tests only; the human commits.")
        for pr in protect:
            if pr in cmd and not (root and under(root, pr)):
                block(f"{pr} is a main checkout, not your worktree. The same files are in your worktree {root or os.getcwd()} under the same relative paths; use them. If the file you need is in a different repo, stop and write NO_CHANGES: wrong-repo: <name> as the first line of FORGE_SUMMARY.md.")
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = inp.get("file_path", "") or inp.get("notebook_path", "")
        if "/.git/" in path or path.endswith("/.git") or "/.forge/" in path: block("cannot write inside .git or .forge.")
        # your own Claude Code runs what a .claude folder names; judged by the name as given and by where links lead
        names = [os.path.normpath(path), os.path.realpath(path)] if path else []
        if root: names = [os.path.relpath(n, root) if n.startswith(root + os.sep) else n for n in names]
        if any(".claude" in n.lower().split(os.sep) for n in names): block("cannot write inside a .claude folder (Claude Code settings, hooks, agents, rules). Leave it unchanged and say in your summary what you would have changed.")
        if root and path and not under(path, root):
            block(f"writes are confined to your worktree {root}; {path} is outside it. If the change belongs in another repo, stop and write NO_CHANGES: wrong-repo: <name> as the first line of FORGE_SUMMARY.md.")
    sys.exit(0)

if __name__ == "__main__":
    main()
