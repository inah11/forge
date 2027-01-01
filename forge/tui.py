"""forge tui: the full-screen, read-only dashboard. docs/tui-design.md is the reference; tests/test_tui.py diffs every screen against it.

bin/forge loads this file (load_tui), hands over the task data as plain values and sets `hidden_char`. render() draws a screen into a grid
of cells, each a character and a colour-pair letter; run() copies that grid to curses. Text agents wrote only ever enters through atoms(),
which shows control and invisible characters as <U+XXXX>."""
import ctypes, curses, locale, os, re, time, unicodedata
from functools import lru_cache

hidden_char = None   # set by bin/forge: one definition of what a terminal does not show as itself

# letter: (foreground, background, NO_COLOR attribute), in init_pair order
PAIRS = {"F": (15, 4, curses.A_BOLD), ".": (7, 4, 0), "l": (6, 4, 0), "R": (14, 4, curses.A_BOLD), "Y": (11, 4, curses.A_BOLD),
         "X": (9, 4, curses.A_BOLD | curses.A_UNDERLINE), "G": (10, 4, 0), "E": (15, 5, curses.A_UNDERLINE), "O": (13, 4, curses.A_BOLD),
         "W": (0, 7, curses.A_REVERSE), "K": (4, 7, curses.A_REVERSE | curses.A_BOLD), "C": (0, 2, curses.A_BOLD), "S": (0, 6, curses.A_REVERSE),
         "D": (8, 0, 0), "A": (15, 1, curses.A_BOLD | curses.A_UNDERLINE)}
STATES = {"queued": ("⋯", "."), "running": ("▶", "R"), "reviewing": ("⋯", "R"), "needs_human": ("●", "Y"), "owner": ("●", "Y"),
          "failed": ("✗", "X"), "approved": ("✓", "G"), "withdrawn": ("-", ".")}
YOURS, ACTIVE = ("needs_human", "owner", "failed"), ("running", "reviewing")
FILTERS = {"all": tuple(STATES), "yours": YOURS, "active": ACTIVE}
ASCII = {"●": "*", "▶": ">", "⋯": "~", "✗": "x", "✓": "+", "↺": "r", "…": "~"}
MIN_W, MIN_H, WIDE_W, WIDE_H = 80, 24, 120, 32
SAFE_ID, SAFE_KEY = re.compile(r"[A-Za-z0-9-]+?--[a-z0-9-]+"), re.compile(r"[A-Za-z0-9-]+")   # a ticket key may have capitals (COS-1)
PR_LINK = re.compile(r"https?://[\w./~-]+", re.A)
MARGIN = 3   # free columns right of the wrapped summary
PANE_TITLES = ("Worker summary (agent text)", "Tech lead", "History")

# ---------------------------------------------------------------- text: a list of atoms (string, cells wide, pair letter)

def atoms(text, pair="."):
    """Any text as atoms. A control or invisible character becomes one <U+XXXX> atom, so a cut or a wrap cannot split it."""
    out, marks = [], 0
    for ch in unicodedata.normalize("NFC", str(text)):
        if ch in "\t\n" or hidden_char(ch): out.append((f"<U+{ord(ch):04X}>", 8 if ord(ch) < 0x10000 else len(f"{ord(ch):X}") + 4, "E")); marks = 2
        elif unicodedata.category(ch) in ("Mn", "Me"):   # an accent sits on the character before it; two at most, the rest would climb the screen
            if out and marks < 2: out[-1] = (out[-1][0] + ch, out[-1][1], out[-1][2]); marks += 1
        else: out.append((ch, 2 if unicodedata.east_asian_width(ch) in "WF" else 1, pair)); marks = 0
    return out

def width(a): return sum(x[1] for x in a)

def cut(a, w, end="…"):
    """At most w cells; a shortened text ends in `end`."""
    total, keep = 0, None
    for i, x in enumerate(a):   # one pass: a worker's summary is thousands of characters, and this runs on every frame
        total += x[1]
        if keep is None and total > w - len(end): keep = i
        if total > w: break
    else: return a
    a = a[:keep]
    return (a + [(ch, 1, a[-1][2] if a and a[-1][2] != "E" else ".") for ch in end])[:max(w, 0)]

def one_line(text): return " ".join(re.split(r"[\r\n]+", str(text).strip()))

def quoted(text, w):
    """One line of agent text in double quotes, cut with …" when it does not fit."""
    return cut([('"', 1, ".")] + atoms(one_line(text)) + [('"', 1, ".")], w, '…"')

def line(*parts):
    """Atoms from (text, pair) pairs and ready-made atom lists."""
    return [x for p in parts for x in (p if isinstance(p, list) else atoms(*p))]

def pad(a, w): return a + [(" ", 1, ".")] * (w - width(a))
def field(label, value, w=11): return pad(atoms(label, "l"), w) + value

@lru_cache(maxsize=64)
def wrap(text, w):
    """Agent text of many lines, wrapped at spaces; a word longer than the line is broken."""
    out = []
    for raw in re.split(r"\r\n|\r|\n", text.rstrip()):
        row, word = [], []
        for x in atoms(raw) + [None]:
            if x is not None and x[0] != " ":
                word.append(x)
                continue
            if row and width(row) + width(word) > w: out.append(row[:-1] if row[-1][0] == " " else row); row = []
            while width(word) > w:
                n = max(1, next(i for i in range(len(word) + 1) if width(word[:i + 1]) > w)); out.append(word[:n]); word = word[n:]
            row = row + word + ([x] if x else []); word = []
        out.append(row)
    return out

# ---------------------------------------------------------------- what forge says about the tasks

def safe_id(tid): return bool(SAFE_ID.fullmatch(tid))
def task_name(t, w, pair="F"): return cut(atoms(t["id"], pair), w) if safe_id(t["id"]) else quoted(t["id"], w)
def plural(n, word): return f"{n} {word}" + ("" if n == 1 else "s")
def by_state(tasks, *states): return [t for t in tasks if t["state"] in states]

def ready(tasks): return [t for t in by_state(tasks, "queued") if not t["after"]]
def stalled(snap):
    """Nothing runs or can start, and something waits for the human."""
    return bool(by_state(snap["tasks"], *YOURS)) and not by_state(snap["tasks"], *ACTIVE) and not ready(snap["tasks"])

def next_step(snap):
    """{cmd, context, then, id} for the next: line, from task states alone. Only forge's own words: an id that is not a plain slug is left out."""
    tasks, name = snap["tasks"], lambda t: t["id"] if safe_id(t["id"]) else "<id>"
    step = lambda cmd, context="", then="", t=None: {"cmd": cmd, "context": context, "then": then, "id": t and t["id"]}
    ids = lambda ts: (": " + ", ".join(name(t) for t in ts[:2]) + (", …" if len(ts) > 2 else "")) if all(safe_id(t["id"]) for t in ts[:2]) else ""
    waiting, failed, owner, queued = (by_state(tasks, s) for s in ("needs_human", "failed", "owner", "queued"))
    unmerged = [t for t in queued if any(why == "not merged" for _, why in t["after"])]
    first = (waiting or failed or owner or [None])[0]
    all_wait = f"{len(by_state(tasks, *YOURS))} wait on you; {name(first)} first" if first and stalled(snap) and len(by_state(tasks, *YOURS)) > 1 else ""
    if not tasks: return step("forge next <issue number>", "no tasks yet") if snap["loop"] is not False else step(snap["loop_cmd"], "the loop is stopped and there are no tasks")
    if waiting: return step("forge review --open", all_wait or f"{len(waiting)} waiting{ids(waiting)}", "forge approve <id> --merge", first)
    if failed: return step(f"forge why {name(first)}", all_wait or f"{len(failed)} failed", t=first)
    if unmerged:
        dep = next(d for d, why in unmerged[0]["after"] if why == "not merged")
        on = next((t for t in tasks if t["id"] == dep), None); link = on["pr"] if on and PR_LINK.fullmatch(on["pr"]) else "<PR>"
        if on and not on["pr"] and on.get("publishable") and safe_id(on["id"]):   # committed, no PR yet (issue 100): forge opens and merges it
            return step(f"forge approve {name(on)} --merge", f"no PR yet; {plural(len(unmerged), 'queued task')} " + ("waits" if len(unmerged) == 1 else "wait") + " for it (--pr opens it only)", t=on)
        return step(f"gh pr view --web {link}", f"merge this PR; {plural(len(unmerged), 'queued task')} " + ("waits" if len(unmerged) == 1 else "wait"), t=on)
    behind = [t for t in queued if any(why == "not pulled" for _, why in t["after"])]
    if behind: return step("forge status", f"pull the checkout it names; {plural(len(behind), 'queued task')} " + ("waits" if len(behind) == 1 else "wait") + " for it", t=behind[0])
    if owner: return step(f"forge owner run {name(first)}" if first["owner_run"] else f"forge approve {name(first)}", all_wait or ("a step only you can do" if first["owner_run"] else "do its steps by hand first"), t=first)
    if not by_state(tasks, *ACTIVE) and any(t["fetch_failed"] for t in ready(tasks)): return step("forge status", "a fetch from origin is failing; the loop retries every tick")
    if snap["loop"] is False and (ready(tasks) or by_state(tasks, *ACTIVE)): return step(snap["loop_cmd"], f"the loop is stopped; {plural(len(by_state(tasks, 'queued', *ACTIVE)), 'task')} unfinished")
    if snap["loop"] is None and ready(tasks) and not by_state(tasks, *ACTIVE): return step("", f"{len(ready(tasks))} queued and ready; still queued after 5 minutes: start forge loop")
    done = [t for t in by_state(tasks, "running") if t.get("finished")]
    if done:
        what = f"{plural(len(done), 'worker')} finished, not reaped yet{ids(done)}"
        return step("", what + "; the loop reviews it on its next tick") if snap["loop"] else step("forge run", what)
    if by_state(tasks, *ACTIVE) or ready(tasks): return step("", f"nothing for you: {len(by_state(tasks, *ACTIVE))} running, {len(queued)} queued")
    if queued: return step("forge status", f"{len(queued)} queued, all behind work that is not approved")
    for key in dict.fromkeys(t["ticket"] for t in tasks):
        if key not in snap["closed"] and key != "adhoc" and SAFE_KEY.fullmatch(key): return step(f"forge ticket close {key}", "every subtask is approved; merge what is still open first")
    return step("forge next <issue number>", "nothing is waiting")

def note(t, snap, w, detail=False):
    """What a task waits for, or what the human does about it. Forge's own words only; a command that does not fit is never cut."""
    s, you, text = t["state"], "", ""
    if s == "needs_human": you, text = "you:", " forge review --open"
    elif s == "owner" and not detail: you, text = "you:", " owner step, see detail"
    elif s == "owner": you, text = "you:", f" forge owner run {t['id']}" if t["owner_run"] and safe_id(t["id"]) else " do its steps by hand, then forge approve <id>"
    elif s == "running" and t.get("finished"): text = "finished, not reaped yet"
    elif s == "running": text = f"running since {t['since']}" if t["since"] else "running"
    elif s == "reviewing": text = "the tech lead is reading the diff"
    elif s == "failed": text = t["failure"]
    elif s == "approved": text = "merged" if t["merged"] else "PR open" if t["pr"] else "approved, not merged"
    elif s == "withdrawn": text = "moved to a later ticket"
    elif t["fetch_failed"]: text = "retrying: fetch failed, see reason"
    elif not t["after"]: text = "ready to start"
    else:
        states = {x["id"]: x["state"] for x in snap["tasks"]}
        names = [(d.split("--", 1)[-1] if safe_id(d) else "another task") + (" (PR not merged)" if why == "not merged" else " (not pulled)" if why == "not pulled" else "") for d, why in t["after"]]
        text = "after " + ", ".join(names) + (" (waits on you)" if any(states.get(d) in YOURS or why == "not pulled" for d, why in t["after"]) else "")
    a = line((you, "Y"), (text, "F"))
    return line(("you:", "Y"), (" see next:", "F")) if you and width(a) > w else cut(a, w)

def state_of(t):
    glyph, pair = STATES.get(t["state"], ("-", ".")); return atoms(f"{glyph} {t['state']}", pair)
def size_of(t, value_pair="."):
    model = t["model"]; pair = "F" if "sonnet" in model else "O" if "opus" in model else "."
    return line((t["cx"] + "/", value_pair), (model, value_pair if model == "-" else pair))
def rounds_of(t): return line((f"r{t['rounds']}", "Y" if t["rounds"] else "."), ("/", "."), (f"red{t['red']}", "X" if t["red"] else "."))
def risk_of(t, none="."): return atoms(t["risk"], {"low": "G", "medium": "Y", "high": "X"}.get(t["risk"], none))

def ticket_line(key, tasks, closed):
    n = lambda *s: len(by_state(tasks, *s))
    merged, gone = sum(t["merged"] for t in tasks if t["state"] == "approved"), n("withdrawn")
    if closed:
        done = len(tasks) - gone
        return line((f"{plural(done, 'subtask')} merged", "G"), (f", {gone} withdrawn" if gone else "", "."), ("; issue closed", "."))
    waits, active = n("needs_human", "owner"), n(*ACTIVE)
    behind = (" behind " + ("it" if waits + n("failed") == 1 else "them")) if waits and not active and not ready(tasks) else ""
    parts = [(waits, f"wait{'s' if waits == 1 else ''} on you", "Y"), (n("failed"), "failed", "X"), (active, "running", "R"), (n("queued"), "queued" + behind, "."),
             (merged, "merged", "G"), (n("approved") - merged, "approved", "G"), (gone, "withdrawn", ".")]
    out = atoms(f"{plural(len(tasks), 'subtask')}: ", "l")
    for i, (count, word, pair) in enumerate(p for p in parts if p[0]): out += line((", " if i else "", "l"), (f"{count} {word}", pair))
    return out

def history(t, w=None):
    """History lines, oldest first. A run after a review is a rework round; the last failure carries forge's reason."""
    out, reviewed, rework = [], False, 0
    for i, (at, state) in enumerate(t["history"]):
        a = line((at, "l"), ("  ", "."), state_of({"state": state}))
        if state == "reviewing": reviewed = True
        if state == "running" and reviewed: rework += 1; reviewed = False; a = line(pad(a, 22), (f"rework r{rework}", "Y"))
        if state == "failed" and i == len(t["history"]) - 1: a = line(a, ("  ", "."), (t["failure"], "F"))
        out.append(cut(a, w) if w else a)
    return out

def verdict_of(t): return atoms(t["verdict"] or "not reviewed", "F")

def lead_lines(t, w):
    """The tech lead's whole review, for the focused pane."""
    out = [field("verdict", verdict_of(t), 9), field("risk", line(risk_of(t, "F"), (" not rated" if t["risk"] == "-" else "", "F")), 9)]
    if t["review"]: out += [[], atoms("review", "l")] + list(wrap(t["review"], w))
    out += [[], atoms(f"findings {len(t['findings'])}", "l")]
    for i, f in enumerate(t["findings"], 1): out += list(wrap(f"{i}. {f}", w))
    return out

# ---------------------------------------------------------------- the grid

class Screen:
    def __init__(self, w, h):
        self.w, self.h, self.cells = w, h, [[[" ", "."] for _ in range(w)] for _ in range(h)]
    def put(self, y, x, a, limit=None):
        end = min(self.w, self.w if limit is None else x + limit)
        for s, n, pair in a:
            if x + n > end or not 0 <= y < self.h: return
            if n == len(s): 
                for ch in s: self.cells[y][x] = [ch, pair]; x += 1
            else:   # a wide character fills two cells, and an accent shares the cell of its letter
                self.cells[y][x] = [s, pair]
                for k in range(1, n): self.cells[y][x + k] = ["", pair]
                x += n
    def fill(self, y, x, h, w, pair):
        for r in range(y, min(y + h, self.h)):
            for c in range(x, min(x + w, self.w)): self.cells[r][c] = [" ", pair]
    def recolour(self, y, x, pair):
        if 0 <= y < self.h and 0 <= x < self.w: self.cells[y][x][1] = pair
    def frame(self, y, x, h, w, title, focus=False, inside=".", pair="F", top_right=None, bottom=None, bottom_right=None):
        tl, tr, bl, br, across, down = "╔╗╚╝═║" if focus else "┌┐└┘─│"
        self.fill(y, x, h, w, inside)
        for r, (left, right) in ((y, (tl, tr)), (y + h - 1, (bl, br))): self.put(r, x, atoms(left + across * (w - 2) + right, pair))
        for r in range(y + 1, y + h - 1): self.put(r, x, atoms(down, pair)); self.put(r, x + w - 1, atoms(down, pair))
        title = cut(line((" ", pair), title if isinstance(title, list) else (title, pair), (" ", pair)), w - 4)
        self.put(y, x + 1 + (w - 2 - width(title)) // 2, title)
        if top_right: self.put(y, x + w - 5 - width(top_right), top_right)
        if bottom: self.put(y + h - 1, x + 2, cut(bottom, w - 4))
        if bottom_right: self.put(y + h - 1, x + w - 10 - width(bottom_right), bottom_right)
    def thumb(self, y, x, h, top, total):
        """Scroll position on a window's right border, when there is more than fits."""
        if total <= h: return
        size = max(1, h * h // total)
        for r in range(size): self.recolour(y + round(top * (h - size) / (total - h)) + r, x, "S")
    def text(self): return ["".join(c[0] for c in row) for row in self.cells]
    def pairs(self): return ["".join(c[1] for c in row) for row in self.cells]

# ---------------------------------------------------------------- view state: what is selected, folded, filtered, scrolled

def new_view(snap, **over):
    view = {"screen": "dashboard", "help": False, "sel": None, "filter": "all", "folded": {}, "top": 0, "follow": True, "page": 1, "focus": 0,
            "scroll": [0, 0, 0], "spots": {}, **over}
    if isinstance(view["sel"], str): view["sel"] = ("task", view["sel"])
    return settle(snap, view)

def rows(snap, view):
    """The list, top to bottom: ("ticket", key, its tasks) and ("task", id, task). Closed tickets start folded."""
    out, groups = [], {}
    for t in snap["tasks"]: groups.setdefault(t["ticket"], []).append(t)
    for key, tasks in groups.items():
        shown = [t for t in tasks if view["filter"] == "all" or t["state"] in FILTERS[view["filter"]]]
        if not shown: continue
        out.append(("ticket", key, tasks))
        if not view["folded"].get(key, key in snap["closed"]): out += [("task", t["id"], t) for t in shown]
    return out

def stops(snap, view):
    """Rows the arrow keys stop on: tasks, and a folded ticket's line, which stands for its tasks."""
    rs = rows(snap, view)
    return [r[:2] for i, r in enumerate(rs) if r[0] == "task" or i + 1 == len(rs) or rs[i + 1][0] == "ticket"]

def settle(snap, view):
    """Keep the selection on something that exists; with none, start on the task named in next:."""
    can = [r[:2] for r in rows(snap, view)]
    if view["sel"] not in can:
        want = ("task", next_step(snap)["id"]); tasks = [r for r in can if r[0] == "task"]
        view["sel"] = want if want in can else (tasks or can or [None])[0]; view["follow"] = True
    if view["screen"] == "detail" and not selected(snap, view): view["screen"] = "dashboard"
    return view

def selected(snap, view):
    return next((t for t in snap["tasks"] if view["sel"] == ("task", t["id"])), None)

# ---------------------------------------------------------------- screens

def render(snap, view, w, h):
    s = Screen(w, h)
    if w < MIN_W or h < MIN_H:
        msg = cut(atoms(f"forge needs 80×24 (now {w}×{h})", "F"), w); s.put(h // 2, (w - width(msg)) // 2, msg); return s
    wide = w >= WIDE_W and h >= WIDE_H; view["spots"] = {}
    header(s, snap, view, w >= WIDE_W)
    if view["screen"] == "detail": detail(s, snap, view, wide)
    else: dashboard(s, snap, view, wide)
    next_box(s, snap, wide)
    hints(s, view, snap, wide)
    if view["help"]: help_box(s)
    return s

def header(s, snap, view, wide):
    s.fill(0, 0, 1, s.w, "W"); s.put(0, 0, atoms(" forge", "W"))
    x = 8
    for name, on in (("Tasks", view["screen"] == "dashboard"), ("Detail", view["screen"] == "detail"), ("Help", False)):
        s.put(0, x, atoms(f" {name} ", "C") if on else line((" ", "W"), (name[0], "K"), (name[1:] + " ", "W"))); x += len(name) + 2
    state = "stopped" if snap["loop"] is False else "running" if by_state(snap["tasks"], *ACTIVE) or ready(snap["tasks"]) else "idle"
    badge = atoms(f" ● {'loop ' if wide and snap['loop'] is not None else ''}{state} ", "A" if snap["loop"] is False else "C")
    info = f"{snap['time']}   forge {snap['version']}   notional spend today ${snap['spend']:.2f}   " if wide else f"{snap['time']}  ${snap['spend']:.2f}  "
    s.put(0, s.w - width(badge), badge); s.put(0, s.w - width(badge) - len(info), atoms(info, "W"))

def hints(s, view, snap, wide):
    if view["help"]: keys = [("Esc", "Close help"), ("F1", "Close help")]
    elif view["screen"] == "detail": keys = [("F1", "Help"), ("Up/Dn", "Scroll"), ("PgUp/PgDn", "Page"), ("Tab", "Pane"), ("[ ]", "Prev/next task"), ("Esc", "Back"), ("q", "Quit")]
    elif not snap["tasks"]: keys = [("F1", "Help"), ("r", "Refresh"), ("q", "Quit")]
    elif wide: keys = [("F1", "Help"), ("Up/Dn", "Select"), ("Enter", "Detail"), ("Left/Right", "Fold ticket"), ("n", "Go to next:"), ("f", "Filter"), ("r", "Refresh"), ("q", "Quit")]
    else: keys = [("F1", "Help"), ("Up/Dn", "Select"), ("Enter", "Detail"), ("n", "Next"), ("f", "Filter"), ("q", "Quit")]
    if view["screen"] == "detail" and not wide and not view["help"]: keys.remove(("PgUp/PgDn", "Page"))
    s.fill(s.h - 1, 0, 1, s.w, "W"); x = 1
    for key, label in keys: s.put(s.h - 1, x, line((key, "K"), (" " + label, "W"))); x += len(key) + len(label) + 3

def next_box(s, snap, wide):
    """The one command to run now. It is never cut: the context goes to the frame title first, then the follow-up command, then the label."""
    n, room = next_step(snap), s.w - 4
    full = line(("next: ", "W"), (n["cmd"], "K"), (f"{'   ' if n['cmd'] else ''}({n['context']})" if n["cmd"] else n["context"], "W"),
                *([(" then ", "W"), (n["then"], "K")] if n["then"] else []))
    short = line(("next: ", "W"), (n["cmd"], "K"), *([("  then ", "W"), (n["then"], "K")] if n["then"] else []))
    in_title = bool(n["cmd"]) and (not wide or width(full) > room)
    text = full if not in_title else next((a for a in (short, line(("next: ", "W"), (n["cmd"], "K"))) if width(a) <= room), atoms(n["cmd"], "K"))
    s.frame(s.h - 4, 0, 3, s.w, f"Next: {n['context']}" if in_title and n["context"] else "Next", inside="W", pair="W")
    s.put(s.h - 3, 2, text, room)

def dashboard(s, snap, view, wide):
    tasks = snap["tasks"]
    if not tasks:
        h = s.h - 5; s.frame(1, 0, h, s.w, "Tasks", True, top_right=top_note(snap, view), bottom=atoms(" no tasks ", "F"))
        y = 2 + (h - 2 - 4) // 2 - 1
        for dy, text, pair in ((0, "No tasks yet.", "F"), (2, "When the planner splits an issue, its subtasks appear here,", "."), (3, "grouped by ticket, in plan order.", ".")):
            s.put(y + dy, 1 + (s.w - 2 - len(text)) // 2, atoms(text, pair))
        return
    low = 14 if wide else 8; h = s.h - 5 - low
    totals = [(f" {k}:{len(by_state(tasks, k))}", "F" if STATES.get(k, "..")[1] == "." else STATES[k][1]) for k in sorted({t["state"] for t in tasks})]
    s.frame(1, 0, h, s.w, "Tasks", True, top_right=top_note(snap, view, wide), bottom=line(*totals, (" ", "F")))
    # columns: (name, x); the task column takes what a wider terminal adds
    extra = min(s.w - (WIDE_W if wide else MIN_W), 30)
    cols = [("TASK", 4), ("STATE", 27 + extra), ("REPO", 42 + extra), ("SIZE/MODEL", 53 + extra), ("ROUNDS", 65 + extra), ("RISK", 74 + extra), ("NOTE / WHAT IT WAITS FOR", 82 + extra)] if wide else \
           [("TASK", 4), ("STATE", 23 + extra), ("ROUNDS", 38 + extra), ("NOTE / WHAT IT WAITS FOR", 47 + extra)]
    at = dict(cols)
    for name, x in cols: s.put(2, x, atoms(name, "l"))
    rs, page = rows(snap, view), h - 3
    here = next((i for i, r in enumerate(rs) if r[:2] == view["sel"]), 0)
    if view["follow"]: view["top"] = min(max(view["top"], here - page + 1), max(here - (1 if here and rs[here - 1][0] == "ticket" else 0), 0))
    view["top"] = max(0, min(view["top"], len(rs) - page)); view["page"] = page
    if not rs: s.put(3, 4, atoms(f"No task matches the filter: {view['filter']}. f shows the next one.", "F"))
    pad_to = max([8] + [len(f"ticket {r[1]}") for r in rs if r[0] == "ticket"])
    for y, (kind, key, what) in enumerate(rs[view["top"]:view["top"] + page], 3):
        if kind == "ticket":
            closed = key in snap["closed"]
            s.put(y, 2, line(*([("✓", "G"), (" ", ".")] if closed else []), cut(atoms(f"ticket {key}", "." if closed else "F"), 30)), s.w - 4)
            s.put(y, 14 + min(pad_to, 30) - 8, ticket_line(key, what, closed), s.w - 2 - (14 + min(pad_to, 30) - 8))
        else:
            t = what; note_x = at["NOTE / WHAT IT WAITS FOR"]
            s.put(y, 4, task_name(t, at["STATE"] - 6)); s.put(y, at["STATE"], state_of(t)); s.put(y, at["ROUNDS"], rounds_of(t))
            s.put(y, note_x, note(t, snap, s.w - 2 - note_x))
            if wide: s.put(y, at["REPO"], cut(atoms(t["repo"]), 10)); s.put(y, at["SIZE/MODEL"], cut(size_of(t), 11)); s.put(y, at["RISK"], risk_of(t))
        view["spots"][y] = (kind, key)
        if (kind, key) == view["sel"]:
            for x in range(1, s.w - 1): s.recolour(y, x, "S")
    s.thumb(3, s.w - 1, page, view["top"], len(rs))
    top = 1 + h; t = selected(snap, view)
    if t is None: ticket_box(s, snap, view, top, low, s.w); return
    title = line(("Selected: ", "F"), task_name(t, 60))
    if not wide: s.frame(top, 0, low, s.w, title); narrow_fields(s, t, snap, top + 1, low - 2); return
    left = s.w - 48
    s.frame(top, 0, low, left, title); s.frame(top, left, low, 48, "History")
    for y, a in enumerate(history(t, 44)[-(low - 2):], top + 1): s.put(y, left + 2, a)
    w = left - 4 - 11
    lead = verdict_of(t) if not t["verdict"] else line(verdict_of(t), (", risk ", "F"), risk_of(t, "F"), (" (not rated)" if t["risk"] == "-" else "", "F"), (f", {plural(len(t['findings']), 'finding')}", "F"))
    if not t["verdict"] and t["not_reviewed"]: lead = line(lead, (f" ({t['not_reviewed']})", "F"))
    fields = [("goal", quoted(t["goal"], w))] + ([("reason", quoted(t["reason"], w))] if t["reason"] else []) + [
        ("note", note(t, snap, w, detail=True)), ("tech lead", lead), ("PR", pr_of(t, w)), ("summary", summary_of(t, w))]
    state_rows(s, t, snap, top + 1, w)
    for y, (label, a) in enumerate(fields, top + 3): s.put(y, 2, field(label, a), left - 4)
    s.put(top + low - 3 if low > 4 else top + 1, 2, atoms("Enter: full goal, reason, summary and history" if t["reason"] else "Enter: full summary, findings and history", "l"))

def top_note(snap, view, wide=True):
    if snap["error"]: return atoms(f" {snap['error']} ", "Y")
    if view["filter"] == "all" and stalled(snap): return atoms(" nothing can run until you act ", "Y")
    if view["filter"] == "all" and not wide: return None
    return atoms(f" filter: {view['filter']} ", "F")

def state_rows(s, t, snap, y, w):
    """state, repo and size; ticket and rounds: the first two lines of Selected and of Detail."""
    key = t["ticket"]; n = sum(x["ticket"] == key for x in snap["tasks"])
    s.put(y, 2, line(field("state", pad(state_of(t), 17)), ("repo ", "l"), (one_line(t["repo"]), "F"), ("  ", "."), ("size ", "l"), size_of(t, "F" if t["model"] == "-" else ".")), w + 11)
    s.put(y + 1, 2, line(field("ticket", pad(cut(atoms(f"{key}, {plural(n, 'subtask')}", "F"), 15), 17)), ("rounds ", "l"), rounds_of(t)), w + 11)

def pr_of(t, w):
    """The PR link when it fits, else its number; a link is never cut."""
    if not t["pr"]: return atoms("none", "F")
    if not PR_LINK.fullmatch(t["pr"]): return quoted(t["pr"], w)
    return next((atoms(x, "F") for x in (t["pr"], "#" + t["pr"].rstrip("/").split("/")[-1]) if len(x) <= w), atoms("open", "F"))

def summary_of(t, w):
    if t["summary"].strip(): return quoted(t["summary"].strip().split("\n")[0] if len(t["summary"].strip().split("\n")[0]) > w else t["summary"], w)
    return atoms("none" + (f" ({t['no_summary']})" if t["no_summary"] else ""), "F")

def first_line(t, w):
    """80 columns: every short field on one line. The last ones go when they do not fit; the list shows rounds too."""
    parts = [line(("repo ", "l"), cut(atoms(t["repo"], "F"), 16)), line(("size ", "l"), size_of(t, "F" if t["model"] == "-" else ".")),
             line(("risk ", "l"), risk_of(t, "F")), line(("rounds ", "l"), rounds_of(t))]
    out = field("state", pad(state_of(t), max(12, width(state_of(t)) + 2)), 10)
    for i, p in enumerate(parts):
        p = line(("  " if i else "", "."), p)
        if width(out) + width(p) > w: break
        out += p
    return out

def narrow_fields(s, t, snap, y, h):
    w = s.w - 4; v = w - 10
    lead = line(verdict_of(t), (f", {plural(len(t['findings']), 'finding')}" if t["verdict"] else "", "F"))
    lines = [first_line(t, w), field("goal", quoted(t["goal"], v), 10)] + ([field("reason", quoted(t["reason"], v), 10)] if t["reason"] else []) + [
        field("note", note(t, snap, v, detail=True), 10), line(field("tech lead", pad(lead, 28), 10), ("PR ", "l"), pr_of(t, w - 41))]
    for i, a in enumerate(lines): s.put(y + i, 2, a, w)
    s.put(y + h - 1, 2, atoms("Enter: summary and history", "l"))

def ticket_box(s, snap, view, y, h, w):
    if not view["sel"]: s.frame(y, 0, h, w, "Selected: nothing"); return
    key = view["sel"][1]; tasks = [t for t in snap["tasks"] if t["ticket"] == key]
    s.frame(y, 0, h, w, f"Selected: ticket {key}")
    s.put(y + 1, 2, field("subtasks", ticket_line(key, tasks, key in snap["closed"])), w - 4)
    s.put(y + h - 2, 2, atoms("Enter: fold or unfold this ticket", "l"))

def detail(s, snap, view, wide):
    t = selected(snap, view); focus = view["focus"]; title = line(("Task ", "F"), task_name(t, 60))
    if wide:
        lead_w, hist_w = 48, 40; left, low = s.w - lead_w, 10; panes = [(low, 0, s.h - 4 - low, s.w - hist_w), (1, left, 9, lead_w), (low, s.w - hist_w, s.h - 4 - low, hist_w)]
        s.frame(1, 0, 9, left, title); w = left - 4 - 11; state_rows(s, t, snap, 2, w)
        risk = line(risk_of(t, "F"), (" (the tech lead gave no rating)" if t["verdict"] else " (not reviewed)", "F")) if t["risk"] == "-" else risk_of(t)
        fields = [("goal", quoted(t["goal"], w)), ("note", note(t, snap, w, detail=True)), ("risk", risk), ("PR", pr_of(t, w)), ("failure", quoted(t["reason"], w) if t["reason"] else atoms("none", "F"))]
        for y, (label, a) in enumerate(fields, 4): s.put(y, 2, field(label, a), left - 4)
    else:   # one scrolling pane at a time, full width: Tab brings the next one
        s.frame(1, 0, 7, s.w, title); w = s.w - 4
        for y, a in enumerate([first_line(t, w), field("goal", quoted(t["goal"], w - 10), 10), field("note", note(t, snap, w - 10, detail=True), 10),
                               field("failure", quoted(t["reason"], w - 10) if t["reason"] else atoms("none", "F"), 10), field("PR", pr_of(t, w - 10), 10)], 2): s.put(y, 2, a, w)
        panes = [(8, 0, s.h - 12, s.w)] * 3
    for i, (y, x, h, w) in enumerate(panes):
        on = i == focus
        if not on and not wide: continue
        room = h - 2
        if i == 0: body = list(wrap(t["summary"], w - 4 - MARGIN)) if t["summary"].strip() else [summary_of(t, w - 4)]
        elif i == 1: body = lead_lines(t, w - 4) if on else lead_short(t, w - 4, room)
        else: body = history(t, w - 4)
        top = view["scroll"][i] = max(0, min(view["scroll"][i], len(body) - room))
        more = atoms(f" lines {top + 1}-{top + room} of {len(body)} ", "F") if len(body) > room and (on or i != 1) else None
        s.frame(y, x, h, w, PANE_TITLES[i], on, bottom_right=more, top_right=None if wide else atoms(f" Tab: {PANE_TITLES[(i + 1) % 3].split(' (')[0]} ", "l"))
        for r, a in enumerate(body[top:top + room], y + 1): s.put(r, x + 2, a, w - 4)
        s.thumb(y + 1, x + w - 1, room, top, len(body))
        for r in range(y, y + h): view["spots"].setdefault("panes", []).append((r, x, x + w, i))

def lead_short(t, w, room):
    out = [field("verdict", verdict_of(t), 9), field("risk", line(risk_of(t, "F"), (" not rated" if t["risk"] == "-" else "", "F")), 9), field("findings", atoms(str(len(t["findings"])), "F"), 9)]
    out += [quoted(f"{i}. {f}", w) for i, f in enumerate(t["findings"][:room - 4], 1)]
    return out + [[]] * (room - 1 - len(out)) + [atoms("Tab here, then Up/Dn, for every finding", "l")]

HELP = [("Dashboard", "Detail view"), ("Up/Dn  k/j", "Move the selection bar", "Up/Dn  k/j", "Scroll one line"), ("PgUp/PgDn", "Move one window page", "PgUp/PgDn", "Scroll one page"),
        ("Home/End", "First / last task", "Home/End", "Top / bottom"), ("Enter", "Open task detail", "Tab", "Next pane"), ("Left/Right", "Fold / unfold a ticket", "Shift+Tab", "Previous pane"),
        ("n", "Select the task in next:", "[  ]", "Previous / next task"), ("f", "Filter: all/yours/active", "Esc", "Back to dashboard"), ("r", "Refresh now", "", ""), (),
        ("Everywhere", "Mouse (if the terminal sends it)"), ("F1  ?", "Open this help", "Click", "Select a task"), ("Esc", "Close help", "Dbl-click", "Open detail"),
        ("q  Alt+X", "Quit the dashboard", "Wheel", "Scroll the pane under it"), ("Ctrl+L", "Redraw the screen", "", ""), (), (),
        ("The dashboard never approves, rejects or merges anything.",), ("Run the command in the ", "next:", " line from another terminal.")]

def help_box(s):
    roomy = s.w >= 90 and s.h >= 28   # below that: no blank lines around the text, and the columns move closer
    body = [(), *HELP, (), ()] if roomy else HELP
    w, h, second = (86, 24, 42) if roomy else (78, len(body) + 2, 37)
    x, y = (s.w - w) // 2, (s.h - h) // 2
    for r in range(y + 1, y + h): s.recolour(r, x + w, "D"); s.recolour(r, x + w + 1, "D")
    for c in range(x + 2, x + w + 2): s.recolour(y + h, c, "D")
    s.frame(y, x, h, w, "Help: every key", True, inside="W", pair="W")
    for r, row in enumerate(body, y + 1):
        if len(row) == 4:
            for dx, (key, text) in ((0, row[:2]), (second, row[2:])): s.put(r, x + 3 + dx, atoms(key, "K")); s.put(r, x + 15 + dx, atoms(text, "W"))
        elif len(row) == 3: s.put(r, x + 3, line((row[0], "W"), (row[1], "K"), (row[2], "W")))
        else:
            for dx, text in zip((0, second), row): s.put(r, x + 3 + dx, atoms(text, "W"))

# ---------------------------------------------------------------- keys

def handle(key, snap, view):
    """Apply one key, by name. Returns "quit", "refresh", "redraw" or None."""
    if key in ("q", "alt-x"): return "quit"
    if key == "ctrl-l": return "redraw"
    if key in ("f1", "?"): view["help"] = not view["help"] if key == "f1" else True; return None
    if view["help"]:
        if key == "esc": view["help"] = False
        return None
    if view["screen"] == "detail": return handle_detail(key, snap, view)
    if key == "r": return "refresh"
    if key == "f": names = list(FILTERS); view["filter"] = names[(names.index(view["filter"]) + 1) % 3]; view["follow"] = True; settle(snap, view); return None
    if key == "n":
        t = next((t for t in snap["tasks"] if t["id"] == next_step(snap)["id"]), None)
        if t: view["filter"] = "all"; view["folded"][t["ticket"]] = False; view["sel"] = ("task", t["id"]); view["follow"] = True
        return None
    can = stops(snap, view)
    if not can: return None
    moves = {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -view["page"], "pgdn": view["page"], "home": -10**6, "end": 10**6}
    kind, name = view["sel"]
    if key in moves:
        every = [r[:2] for r in rows(snap, view)]
        if view["sel"] in can: i = can.index(view["sel"]) + moves[key]
        else: after = [r for r in can if every.index(r) > every.index(view["sel"])]; i = can.index(after[0]) + min(moves[key], 0) if after else len(can) - 1   # an open ticket's line
        view["sel"] = can[max(0, min(i, len(can) - 1))]; view["follow"] = True
    elif key in ("left", "right") or key == "enter" and kind == "ticket":
        ticket = name if kind == "ticket" else selected(snap, view)["ticket"]
        fold = key == "left" if key != "enter" else not view["folded"].get(ticket, ticket in snap["closed"])
        view["folded"][ticket] = fold; view["follow"] = True
        if fold: view["sel"] = ("ticket", ticket)
    elif key == "enter": view.update(screen="detail", focus=0, scroll=[0, 0, 0])
    return None

def handle_detail(key, snap, view):
    i = view["focus"]; step = {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -10, "pgdn": 10, "home": -10**6, "end": 10**6}
    if key in ("pgup", "pgdn"):
        pane = [p for p in view["spots"].get("panes", []) if p[3] == i]; step.update(pgup=-max(1, len(pane) - 3), pgdn=max(1, len(pane) - 3))
    if key == "esc": view["screen"] = "dashboard"; view["follow"] = True
    elif key in step: view["scroll"][i] = max(0, view["scroll"][i] + step[key])
    elif key in ("tab", "shift-tab"): view["focus"] = (i + (1 if key == "tab" else -1)) % 3
    elif key in ("[", "]"):
        ids = [t["id"] for t in snap["tasks"]]; n = ids.index(view["sel"][1]) + (1 if key == "]" else -1)
        if 0 <= n < len(ids):
            view.update(sel=("task", ids[n]), scroll=[0, 0, 0], filter="all"); view["folded"][snap["tasks"][n]["ticket"]] = False
    return None

def mouse(what, x, y, snap, view):
    """what: click, double, wheel-up or wheel-down."""
    if view["help"]: return
    by = {"wheel-up": -3, "wheel-down": 3}.get(what)
    if view["screen"] == "detail":
        pane = next((p[3] for p in view["spots"].get("panes", []) if p[0] == y and p[1] <= x < p[2]), None)
        if by and pane is not None: view["scroll"][pane] = max(0, view["scroll"][pane] + by)
    elif by: view["top"] += by if y in view["spots"] else 0; view["follow"] = False
    elif y in view["spots"]:
        view["sel"] = view["spots"][y]
        if what == "double": handle("enter", snap, view)

# ---------------------------------------------------------------- curses

def ascii_only():
    """True when this terminal's locale cannot show the glyphs one cell wide each."""
    glyphs = "".join(ASCII) + "─│┌┐└┘═║╔╗╚╝"
    try:
        glyphs.encode(locale.getpreferredencoding(False))
        wcwidth = ctypes.CDLL(None).wcwidth; wcwidth.argtypes = [ctypes.c_wchar]
        return any(wcwidth(g) != 1 for g in glyphs)
    except (UnicodeEncodeError, LookupError): return True
    except (OSError, AttributeError, TypeError): return False   # no wcwidth to ask: the encoding can show them

def attributes():
    """{pair letter: curses attribute}."""
    if os.environ.get("NO_COLOR") or not curses.has_colors():
        try: curses.use_default_colors()   # curses.wrapper has started colour: keep the terminal's own, not white on black
        except curses.error: pass
        return {k: v[2] for k, v in PAIRS.items()}
    out = {}
    for n, (k, (fg, bg, _)) in enumerate(PAIRS.items(), 1):
        bold = fg > 7 and curses.COLORS < 16
        curses.init_pair(n, fg - 8 if bold else fg, bg); out[k] = curses.color_pair(n) | (curses.A_BOLD if bold else 0)
    return out

def paint(win, screen, attr, plain):
    boxes = {} if not plain else {**dict.fromkeys("─═", curses.ACS_HLINE), **dict.fromkeys("│║", curses.ACS_VLINE), **dict.fromkeys("┌╔", curses.ACS_ULCORNER),
                                  **dict.fromkeys("┐╗", curses.ACS_URCORNER), **dict.fromkeys("└╚", curses.ACS_LLCORNER), **dict.fromkeys("┘╝", curses.ACS_LRCORNER)}
    code = locale.getpreferredencoding(False)
    for y, row in enumerate(screen.cells):
        x = 0
        while x < screen.w:
            end = x
            while end < screen.w and row[end][1] == row[x][1] and (end == x or row[end][0] not in boxes and row[x][0] not in boxes): end += 1
            text = "".join(c[0] for c in row[x:end])
            try:   # the bottom-right cell is written, and then raises because the cursor has nowhere to go
                if text in boxes: win.addch(y, x, boxes[text], attr[row[x][1]])
                else: win.addstr(y, x, "".join(ASCII.get(ch, ch) for ch in text).encode(code, "replace").decode(code) if plain else text, attr[row[x][1]])
            except curses.error: pass
            x = end

def read_key(win):
    """The next key by name, "" when none came before the timeout, or a ("click" ..., x, y) tuple."""
    k = win.getch()
    if k == 27:   # Esc, or the start of Alt+key
        win.nodelay(True); k = win.getch(); win.nodelay(False)
        return "alt-x" if k in (ord("x"), ord("X")) else "esc" if k == -1 else ""
    if k == curses.KEY_MOUSE:
        try: _, x, y, _, b = curses.getmouse()
        except curses.error: return ""
        what = "double" if b & curses.BUTTON1_DOUBLE_CLICKED else "click" if b & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED) else \
               "wheel-up" if b & curses.BUTTON4_PRESSED else "wheel-down" if b & getattr(curses, "BUTTON5_PRESSED", 0x200000) else ""
        return (what, x, y) if what else ""
    return {-1: "", 9: "tab", 10: "enter", 12: "ctrl-l", 13: "enter", curses.KEY_ENTER: "enter", curses.KEY_BTAB: "shift-tab", curses.KEY_F1: "f1", curses.KEY_UP: "up",
            curses.KEY_DOWN: "down", curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right", curses.KEY_PPAGE: "pgup", curses.KEY_NPAGE: "pgdn", curses.KEY_HOME: "home",
            curses.KEY_END: "end", curses.KEY_RESIZE: "resize"}.get(k, chr(k) if 32 <= k < 127 else "")

def run(load, every=2):
    """Show the dashboard until q. load(task id) returns the data; that task's summary comes with it."""
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "25")
    snap = load(None)   # before the screen changes: a setup problem prints as usual
    view = new_view(snap); plain = ascii_only()

    def main(win):
        nonlocal snap
        attr = attributes(); due = shown = None
        try: curses.curs_set(0)
        except curses.error: pass
        curses.mousemask(curses.ALL_MOUSE_EVENTS); curses.mouseinterval(200)
        while True:
            t = selected(snap, view); want = t and t["id"]
            if due is None or time.monotonic() >= due or want != shown:
                try: snap = load(want)
                except (OSError, ValueError, KeyError) as e: snap = {**snap, "error": f"not refreshed since {snap['time']}: {type(e).__name__}"}   # a file caught half-written: keep the last data, say so
                settle(snap, view); due = time.monotonic() + every
                t = selected(snap, view); shown = t and t["id"]
            h, w = win.getmaxyx(); paint(win, render(snap, view, w, h), attr, plain); win.refresh()
            win.timeout(max(1, int((due - time.monotonic()) * 1000))); key = read_key(win)
            if isinstance(key, tuple): mouse(key[0], key[1], key[2], snap, view); continue
            done = {"redraw": "redraw", "resize": "redraw"}.get(key) or handle(key, snap, view)
            if done == "quit": return
            if done == "refresh": due = None
            if done == "redraw": win.clear()
    try: curses.wrapper(main)
    except KeyboardInterrupt: pass
