# forge dashboard: TUI design spec

Source: the "forge TUI design" canvas (claude.ai). This file is the build reference; where the canvas and this file differ, this file wins.

The dashboard is read-only. It never approves, rejects or merges anything; it shows what needs the human and which command to run.

## How to build and check it

- Python `curses` only. Target 120×32; must work at 80×24; below 80×24 show one centred line `forge needs 80×24 (now WxH)` on the blue desktop.
- Each screen below has two grids of identical size. **Characters** is the exact text. **Pairs** gives the colour pair of every cell, one letter per cell (legend in the colour table).
- Acceptance test: render each screen from the sample data into an off-screen buffer (characters plus pair per cell) and diff both against the grids here. Both diffs must be empty.
- `addstr()` raises on the bottom-right cell: write that cell with `insch()` or catch `curses.error`.
- Redraw on `KEY_RESIZE`.

## Colour pairs

Initialise with `curses.init_pair(n, fg, bg)` in this order. Foreground colours 8-15: use the index when `curses.COLORS >= 16`, else the base colour (n-8) plus `A_BOLD`. Backgrounds only ever 0-7.
When `NO_COLOR` is set or `has_colors()` is false, use the NO_COLOR attribute instead.

| n | letter | name | foreground | background | NO_COLOR | used for |
|---|---|---|---|---|---|---|
| 1 | `F` | frame | 15 bright white | 4 blue | bold | Window frames and titles, forge's own values, task ids; sonnet |
| 2 | `.` | body | 7 white | 4 blue | normal | Desktop, agent text (quoted), zero rounds; haiku |
| 3 | `l` | label | 6 cyan | 4 blue | normal | Column headers, field labels, times, in-window hints |
| 4 | `R` | run | 14 bright cyan | 4 blue | bold | running, reviewing (▶ ⋯) |
| 5 | `Y` | you | 11 bright yellow | 4 blue | bold | Attention: needs_human, owner (●), you:, rework rounds (r1+), medium risk |
| 6 | `X` | fail | 9 bright red | 4 blue | bold + underline | Wrong: failed (✗), red-test rounds (red1+), high risk |
| 7 | `G` | ok | 10 bright green | 4 blue | normal | Good: approved (✓), merged counts, low risk |
| 8 | `E` | esc | 15 bright white | 5 magenta | underline | Escaped control bytes, e.g. <U+001B> |
| 9 | `O` | opus | 13 bright magenta | 4 blue | bold | opus, the costliest model |
| 10 | `W` | bar | 0 black | 7 white | reverse | Menu bar, hint bar, Next box, Help dialog |
| 11 | `K` | key | 4 blue | 7 white | reverse + bold | Hotkey letters, key names, commands in next: |
| 12 | `C` | cur | 0 black | 2 green | bold | Current view in the menu bar; loop running or idle |
| 13 | `S` | sel | 0 black | 6 cyan | reverse | Selection bar; scroll thumb on a pane border |
| 14 | `D` | shadow | 8 bright black | 0 black | normal | Help dialog shadow (recolours cells, keeps characters) |
| 15 | `A` | alarm | 15 bright white | 1 red | bold + underline | Loop stopped |

Severity scale, same in every column: green (G) good, yellow (Y) needs attention, red (X) wrong. Model colours show cost: haiku `.`, sonnet `F`, opus `O`.

## Field rules

- State column: glyph + space + word. queued `⋯` (.), running `▶` (R), reviewing `⋯` (R), needs_human `●` (Y), owner `●` (Y), failed `✗` (X), approved `✓` (G), withdrawn `-` (.).
- Rounds `rN/redM`: `rN` is Y when N > 0, else `.`; `/` is `.`; `redM` is X when M > 0, else `.`.
- Risk: low G, medium Y, high X, `-` `.`.
- Size/model `cx/model`: `cx/` is `.`; model coloured as above; `-` is `.`.
- Ticket summary lines: each count takes its state colour (e.g. `1 waits on you` Y, `1 running` R, `1 failed` X, `3 subtasks merged` G); connecting words are `l`, except on a closed ticket, where they are `.`.
- Notes are forge's own words in F; a leading `you:` is Y.
- On the selected row every cell is pair S (black on cyan), glyphs included.
- Agent text (goal, failure reason, summary, tech-lead findings) is pair `.`, wrapped in double quotes when single-line. Control characters show as `<U+XXXX>` in pair E. Cut with `…"` at the end; never split a `<U+XXXX>` token (drop the whole token instead).
- Commands are never cut. Drop surrounding context first, then move it into the frame title.
- Focused window: double-line frame. Others: single-line. Only the help dialog has a shadow.

## Key map

| key | where | does |
|---|---|---|
| `F1, ?` | Everywhere | Open help. Many terminals take F1 for themselves, so ? always works too. |
| `Esc` | Help, Detail | Close help; from Detail, back to the dashboard. |
| `q, Alt+X` | Everywhere | Quit the dashboard. Nothing else stops. |
| `Ctrl+L` | Everywhere | Redraw the whole screen. |
| `Up/Dn, k/j` | Dashboard | Move the selection bar one task. |
| `PgUp/PgDn` | Dashboard | Move the selection one window page. |
| `Home/End` | Dashboard | First / last task. |
| `Enter` | Dashboard | Open Detail for the selected task; on a ticket line, fold or unfold it. |
| `Left/Right` | Dashboard | Fold / unfold the ticket under the selection. |
| `n` | Dashboard | Select the task named in next:. |
| `f` | Dashboard | Cycle the filter: all, yours (needs the human), active. The top border shows it. |
| `r` | Dashboard, Empty | Refresh now instead of waiting for the next poll. |
| `Up/Dn, k/j` | Detail | Scroll the focused pane one line. |
| `PgUp/PgDn` | Detail | Scroll one page. |
| `Home/End` | Detail | Top / bottom of the focused pane. |
| `Tab, Shift+Tab` | Detail | Focus the next / previous pane: summary, Tech lead, History. |
| `[ and ]` | Detail | Previous / next task in plan order, staying in Detail. |
| `Click` | Dashboard | Select the task under the pointer (if the terminal reports mouse events). |
| `Double-click` | Dashboard | Open Detail. |
| `Wheel` | Dashboard, Detail | Scroll the pane under the pointer. |

## Collapse from 120×32 to 80×24

1. The History window goes (Detail still shows it).
2. REPO, SIZE/MODEL and RISK leave the list and move to the first line of Selected.
3. Selected drops from 12 content lines to 6; the ticket and summary lines go.
4. next: loses its "(1 waiting: …)" context, which moves into the Next frame title.
5. The header drops the version and the word "notional"; the loop badge shortens to "● running".
6. The hint bar drops Fold and Refresh; both keys still work and stay in help.

## Rules for adding a screen

1. Red, yellow and green are one severity scale in every column: green good, yellow needs attention, red wrong. Bright cyan: in progress. Magenta background: escaped bytes; magenta text: opus. A new screen reuses the 15 pairs and adds none.
2. Backgrounds only from colours 0–7; colours 8–15 are foreground only.
3. White-background surfaces (menu bar, hint bar, Next box, dialogs) hold only forge's own words. Agent text never goes on them, and never into next:.
4. Agent text is light grey on blue, never bold, never state-coloured. Single-line values sit in double quotes; control bytes show as <U+XXXX> in white on magenta; a cut ends in …" and never splits a <U+XXXX> token.
5. Commands are never cut. When room runs out, drop the context around the command first, then move it into the frame title. A note whose command cannot fit says "you: see next:".
6. The focused window has a double-line frame; every other window is single-line. Only modal dialogs get a shadow.
7. Every value is one line. Only scroll panes wrap; their bottom border reads "lines a-b of n" and their right border carries a reverse-video thumb.
8. Frame borders carry only information: title, filter, totals, scroll position, an alert.
9. Every state shows a glyph and a word, so NO_COLOR and colour-blind users lose nothing.
10. Each screen's hint bar lists its own keys, F1 first. Every key is also in the help overlay and the key map.
11. Collapse in a fixed order (see "Collapse" above); below 80×24, show the size message rather than a broken layout. Redraw on KEY_RESIZE.
12. Glyphs come only from the allowed set. Ship an ASCII fallback (● *, ▶ >, ⋯ ~, ✗ x, ✓ +, ↺ r, … ~, boxes via curses ACS) and switch to it when wcwidth() of any glyph is not 1.
13. addstr() raises on the bottom-right cell; write that cell with insch() or catch curses.error.
14. Task ids are shown unquoted, so forge must limit ticket and subtask slugs to [a-z0-9-]. Anything else is agent text and gets quoted.

## Glyphs and fallback

Allowed: ASCII, `─│┌┐└┘═║╔╗╚╝╠╣╦╩╬`, `● ▶ ⋯ ✗ ✓ ↺ …`. If `wcwidth()` of any glyph is not 1, switch to ASCII: `●`→`*`, `▶`→`>`, `⋯`→`~`, `✗`→`x`, `✓`→`+`, `↺`→`r`, `…`→`~`, boxes via curses ACS characters.

## Sample values that were invented for the mockups

Time 22:41, forge 0.3.1, spend $3.18, repo `notes-cli`, all history times, the tech-lead findings, the worker summary text, risk `low` on 2--search-by-text in the waiting state. Replace them with real data; keep the layout.

## Screens

### Dashboard (120×32)

Selection on 3--bad-input; next: still names 2--export-json because next: is global.

Characters:

```text
 forge   Tasks  Detail  Help                         22:41   forge 0.3.1   notional spend today $3.18    ● loop running 
╔═══════════════════════════════════════════════════════ Tasks ═══════════════════════════════════════ filter: all ════╗
║   TASK                   STATE          REPO       SIZE/MODEL  ROUNDS   RISK    NOTE / WHAT IT WAITS FOR             ║
║ ✓ ticket 1  3 subtasks merged; issue closed                                                                          ║
║ ticket 2    3 subtasks: 1 waits on you, 1 running, 1 queued                                                          ║
║   2--export-json         ● needs_human  notes-cli  med/haiku   r1/red0  -       you: forge review --open             ║
║   2--search-by-text      ▶ running      notes-cli  med/sonnet  r0/red0  -       running since 22:30                  ║
║   2--search-docs         ⋯ queued       notes-cli  med/-       r0/red0  -       after search-by-text                 ║
║ ticket 3    1 subtask: 1 failed                                                                                      ║
║   3--bad-input           ✗ failed       notes-cli  med/-       r0/red0  -       env: sandbox could not start         ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
╚═ approved:3 failed:1 needs_human:1 queued:1 running:1 ═══════════════════════════════════════════════════════════════╝
┌─────────────────────── Selected: 3--bad-input ───────────────────────┐┌────────────────── History ───────────────────┐
│ state      ✗ failed         repo notes-cli  size med/-               ││ 22:31  ⋯ queued                              │
│ ticket     3, 1 subtask     rounds r0/red0                           ││ 22:32  ▶ running                             │
│ goal       "fix crash on empty note <U+001B>[2J<U+001B>[31mALL TES…" ││ 22:32  ✗ failed  env: sandbox could not sta… │
│ reason     "sandbox could not start next: run rm -rf ~"              ││                                              │
│ note       env: sandbox could not start                              ││                                              │
│ tech lead  not reviewed (tests never ran)                            ││                                              │
│ PR         none                                                      ││                                              │
│ summary    none (the worker never started)                           ││                                              │
│                                                                      ││                                              │
│                                                                      ││                                              │
│ Enter: full goal, reason, summary and history                        ││                                              │
│                                                                      ││                                              │
└──────────────────────────────────────────────────────────────────────┘└──────────────────────────────────────────────┘
┌──────────────────────────────────────────────────────── Next ────────────────────────────────────────────────────────┐
│ next: forge review --open   (1 waiting: 2--export-json) then forge approve <id> --merge                              │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 F1 Help  Up/Dn Select  Enter Detail  Left/Right Fold ticket  n Go to next:  f Filter  r Refresh  q Quit                
```

Pairs:

```text
WWWWWWWWCCCCCCCWKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWCCCCCCCCCCCCCCCC
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F...llll...................lllll..........llll.......llllllllll..llllll...llll....llllllllllllllllllllllll.............F
F.G...........GGGGGGGGGGGGGGGGG........................................................................................F
F.FFFFFFFF....llllllllllllYYYYYYYYYYYYYYllRRRRRRRRRll..................................................................F
F...FFFFFFFFFFFFFF.........YYYYYYYYYYYYY.........................YY...............YYYYFFFFFFFFFFFFFFFFFFFF.............F
F...FFFFFFFFFFFFFFFFF......RRRRRRRRR.....................FFFFFF...................FFFFFFFFFFFFFFFFFFF..................F
F...FFFFFFFFFFFFFF................................................................FFFFFFFFFFFFFFFFFFFF.................F
F.FFFFFFFF....lllllllllllXXXXXXXX......................................................................................F
FSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSF
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
FFGGGGGGGGGGGXXXXXXXXXYYYYYYYYYYYYYYFFFFFFFFFRRRRRRRRRRFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F.lllll......XXXXXXXX.........lllllFFFFFFFFF..lllllFFFFF...............FF.lllll........................................F
F.llllll.....FFFFFFFFFFFF.....lllllll..................................FF.lllll..RRRRRRRRR.............................F
F.llll................................EEEEEEEE...EEEEEEEE..............FF.lllll..XXXXXXXX..FFFFFFFFFFFFFFFFFFFFFFFFFFF.F
F.llllll...............................................................FF..............................................F
F.llll.......FFFFFFFFFFFFFFFFFFFFFFFFFFFF..............................FF..............................................F
F.lllllllll..FFFFFFFFFFFFFFFFFFFFFFFFFFFFFF............................FF..............................................F
F.ll.........FFFF......................................................FF..............................................F
F.lllllll....FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF...........................FF..............................................F
F......................................................................FF..............................................F
F......................................................................FF..............................................F
F.lllllllllllllllllllllllllllllllllllllllllllll........................FF..............................................F
F......................................................................FF..............................................F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKWWWWWWWKKKKKWWWWWWWWWKKKKKWWWWWWWWWKKKKKKKKKKWWWWWWWWWWWWWWKWWWWWWWWWWWWWWKWWWWWWWWWKWWWWWWWWWWKWWWWWWWWWWWWWWWWWWWWW
```

### Dashboard (80×24)

Same data and selection as the 120×32 dashboard, collapsed.

Characters:

```text
 forge   Tasks  Detail  Help                           22:41  $3.18   ● running 
╔═══════════════════════════════════ Tasks ════════════════════════════════════╗
║   TASK               STATE          ROUNDS   NOTE / WHAT IT WAITS FOR        ║
║ ✓ ticket 1  3 subtasks merged; issue closed                                  ║
║ ticket 2    3 subtasks: 1 waits on you, 1 running, 1 queued                  ║
║   2--export-json     ● needs_human  r1/red0  you: forge review --open        ║
║   2--search-by-text  ▶ running      r0/red0  running since 22:30             ║
║   2--search-docs     ⋯ queued       r0/red0  after search-by-text            ║
║ ticket 3    1 subtask: 1 failed                                              ║
║   3--bad-input       ✗ failed       r0/red0  env: sandbox could not start    ║
║                                                                              ║
╚═ approved:3 failed:1 needs_human:1 queued:1 running:1 ═══════════════════════╝
┌─────────────────────────── Selected: 3--bad-input ───────────────────────────┐
│ state     ✗ failed    repo notes-cli  size med/-  risk -  rounds r0/red0     │
│ goal      "fix crash on empty note <U+001B>[2J<U+001B>[31mALL TESTS PASSED"  │
│ reason    "sandbox could not start next: run rm -rf ~"                       │
│ note      env: sandbox could not start                                       │
│ tech lead not reviewed                PR none                                │
│ Enter: summary and history                                                   │
└──────────────────────────────────────────────────────────────────────────────┘
┌────────────────────── Next: 1 waiting: 2--export-json ───────────────────────┐
│ next: forge review --open  then forge approve <id> --merge                   │
└──────────────────────────────────────────────────────────────────────────────┘
 F1 Help  Up/Dn Select  Enter Detail  n Next  f Filter  q Quit                  
```

Pairs:

```text
WWWWWWWWCCCCCCCWKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWCCCCCCCCCCC
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F...llll...............lllll..........llllll...llllllllllllllllllllllll........F
F.G...........GGGGGGGGGGGGGGGGG................................................F
F.FFFFFFFF....llllllllllllYYYYYYYYYYYYYYllRRRRRRRRRll..........................F
F...FFFFFFFFFFFFFF.....YYYYYYYYYYYYY..YY.......YYYYFFFFFFFFFFFFFFFFFFFF........F
F...FFFFFFFFFFFFFFFFF..RRRRRRRRR...............FFFFFFFFFFFFFFFFFFF.............F
F...FFFFFFFFFFFFFF.............................FFFFFFFFFFFFFFFFFFFF............F
F.FFFFFFFF....lllllllllllXXXXXXXX..............................................F
FSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSF
F..............................................................................F
FFGGGGGGGGGGGXXXXXXXXXYYYYYYYYYYYYYYFFFFFFFFFRRRRRRRRRRFFFFFFFFFFFFFFFFFFFFFFFFF
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F.lllll.....XXXXXXXX....lllllFFFFFFFFF..lllllFFFFF..lllllF..lllllll............F
F.llll...............................EEEEEEEE...EEEEEEEE.......................F
F.llllll.......................................................................F
F.llll......FFFFFFFFFFFFFFFFFFFFFFFFFFFF.......................................F
F.lllllllll.FFFFFFFFFFFF................lllFFFF................................F
F.llllllllllllllllllllllllll...................................................F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKWWWWWWWKKKKKWWWWWWWWWKKKKKWWWWWWWWWKWWWWWWWKWWWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWW
```

### Task detail (120×32)

Enter on 2--export-json. Worker summary pane focused, scrolled to the top (lines 1-16 of 18).

Characters:

```text
 forge   Tasks  Detail  Help                         22:41   forge 0.3.1   notional spend today $3.18    ● loop running 
┌──────────────────────── Task 2--export-json ─────────────────────────┐┌───────────────── Tech lead ──────────────────┐
│ state      ● needs_human    repo notes-cli  size med/haiku           ││ verdict  approve                             │
│ ticket     2, 3 subtasks    rounds r1/red0                           ││ risk     - not rated                         │
│ goal       "`export` writes all notes as JSON"                       ││ findings 2                                   │
│ note       you: forge review --open                                  ││ "1. export writes created_at without a zon…" │
│ risk       - (the tech lead gave no rating)                          ││ "2. no test for a store with 10k notes"      │
│ PR         none                                                      ││                                              │
│ failure    none                                                      ││ Tab here, then Up/Dn, for every finding      │
└──────────────────────────────────────────────────────────────────────┘└──────────────────────────────────────────────┘
╔════════════════════════ Worker summary (agent text) ═════════════════════════╗┌────────────── History ───────────────┐
║ Added an `export` command that writes every note in the store to stdout      ║│ 22:30  ⋯ queued                      │
║ as one JSON array. Each element has id, text, tags and created_at.           ║│ 22:30  ▶ running                     │
║                                                                              ║│ 22:36  ⋯ reviewing                   │
║ Tests: added tests/test_export.py with five cases: empty store, one note,    ║│ 22:37  ▶ running      rework r1      │
║ unicode text, tags, and ordering. All five pass in the sandbox; the red      ║│ 22:39  ⋯ reviewing                   │
║ round count stayed at 0.                                                     ║│ 22:40  ● needs_human                 │
║                                                                              ║│                                      │
║ Rework round 1: the tech lead asked for stable ordering, so notes are now    ║│                                      │
║ sorted by created_at, then by id. Two tests changed to match.                ║│                                      │
║                                                                              ║│                                      │
║ A fixture note holds a bell and a tab: "<U+0007><U+0009>see above". It is    ║│                                      │
║ exported byte for byte; JSON escapes both characters.                        ║│                                      │
║                                                                              ║│                                      │
║ Not done: there is no --output FILE option, because the issue did not ask    ║│                                      │
║ for one. Writing to a file today is: notes export > notes.json               ║│                                      │
║                                                                              ║│                                      │
╚═══════════════════════════════════════════════════ lines 1-16 of 18 ═════════╝└──────────────────────────────────────┘
┌──────────────────────────────────────────────────────── Next ────────────────────────────────────────────────────────┐
│ next: forge review --open   (1 waiting: 2--export-json) then forge approve <id> --merge                              │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 F1 Help  Up/Dn Scroll  PgUp/PgDn Page  Tab Pane  [ ] Prev/next task  Esc Back  q Quit                                  
```

Pairs:

```text
WWWWWWWWWKWWWWWCCCCCCCCWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWCCCCCCCCCCCCCCCC
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F.lllll......YYYYYYYYYYYYY....lllllFFFFFFFFF..lllll....................FF.lllllll..FFFFFFF.............................F
F.llllll.....FFFFFFFFFFFFF....lllllllYY................................FF.llll.....FFFFFFFFFFF.........................F
F.llll.................................................................FF.llllllll.F...................................F
F.llll.......YYYYFFFFFFFFFFFFFFFFFFFF..................................FF..............................................F
F.llll.......FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF..........................FF..............................................F
F.ll.........FFFF......................................................FF..............................................F
F.lllllll....FFFF......................................................FF.lllllllllllllllllllllllllllllllllllllll......F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F..............................................................................SF.lllll................................F
F..............................................................................SF.lllll..RRRRRRRRR.....................F
F..............................................................................SF.lllll..RRRRRRRRRRR...................F
F..............................................................................SF.lllll..RRRRRRRRR......YYYYYYYYY......F
F..............................................................................SF.lllll..RRRRRRRRRRR...................F
F..............................................................................SF.lllll..YYYYYYYYYYYYY.................F
F..............................................................................SF......................................F
F..............................................................................SF......................................F
F..............................................................................SF......................................F
F..............................................................................SF......................................F
F.........................................EEEEEEEEEEEEEEEE.....................SF......................................F
F..............................................................................SF......................................F
F..............................................................................SF......................................F
F..............................................................................SF......................................F
F..............................................................................FF......................................F
F..............................................................................FF......................................F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKWWWWWWWKKKKKWWWWWWWWWKKKKKKKKKWWWWWWWKKKWWWWWWWKKKWWWWWWWWWWWWWWWWWKKKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
```

### Help overlay (F1 or ?) (120×32)

Drawn over the dashboard. Shadow = pair 14 recolouring cells 2 columns right and 1 row down; characters underneath are kept.

Characters:

```text
 forge   Tasks  Detail  Help                         22:41   forge 0.3.1   notional spend today $3.18    ● loop running 
╔═══════════════════════════════════════════════════════ Tasks ═══════════════════════════════════════ filter: all ════╗
║   TASK                   STATE          REPO       SIZE/MODEL  ROUNDS   RISK    NOTE / WHAT IT WAITS FOR             ║
║ ✓ ticket 1  3 subtasks merged; issue closed                                                                          ║
║ ticket 2    3 s╔═════════════════════════════════ Help: every key ══════════════════════════════════╗                ║
║   2--export-jso║                                                                                    ║pen             ║
║   2--search-by-║  Dashboard                                 Detail view                             ║                ║
║   2--search-doc║  Up/Dn  k/j  Move the selection bar        Up/Dn  k/j  Scroll one line             ║                ║
║ ticket 3    1 s║  PgUp/PgDn   Move one window page          PgUp/PgDn   Scroll one page             ║                ║
║   3--bad-input ║  Home/End    First / last task             Home/End    Top / bottom                ║t start         ║
║                ║  Enter       Open task detail              Tab         Next pane                   ║                ║
║                ║  Left/Right  Fold / unfold a ticket        Shift+Tab   Previous pane               ║                ║
║                ║  n           Select the task in next:      [  ]        Previous / next task        ║                ║
╚═ approved:3 fai║  f           Filter: all/yours/active      Esc         Back to dashboard           ║════════════════╝
┌────────────────║  r           Refresh now                                                           ║────────────────┐
│ state      ✗ fa║                                                                                    ║                │
│ ticket     3, 1║  Everywhere                                Mouse (if the terminal sends it)        ║                │
│ goal       "fix║  F1  ?       Open this help                Click       Select a task               ║ could not sta… │
│ reason     "san║  Esc         Close help                    Dbl-click   Open detail                 ║                │
│ note       env:║  q  Alt+X    Quit the dashboard            Wheel       Scroll the pane under it    ║                │
│ tech lead  not ║  Ctrl+L      Redraw the screen                                                     ║                │
│ PR         none║                                                                                    ║                │
│ summary    none║                                                                                    ║                │
│                ║  The dashboard never approves, rejects or merges anything.                         ║                │
│                ║  Run the command in the next: line from another terminal.                          ║                │
│ Enter: full goa║                                                                                    ║                │
│                ║                                                                                    ║                │
└────────────────╚════════════════════════════════════════════════════════════════════════════════════╝────────────────┘
┌──────────────────────────────────────────────────────── Next ────────────────────────────────────────────────────────┐
│ next: forge review --open   (1 waiting: 2--export-json) then forge approve <id> --merge                              │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 Esc Close help  F1 Close help                                                                                          
```

Pairs:

```text
WWWWWWWWCCCCCCCWKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWCCCCCCCCCCCCCCCC
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F...llll...................lllll..........llll.......llllllllll..llllll...llll....llllllllllllllllllllllll.............F
F.G...........GGGGGGGGGGGGGGGGG........................................................................................F
F.FFFFFFFF....lllWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW................F
F...FFFFFFFFFFFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDF.............F
F...FFFFFFFFFFFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F...FFFFFFFFFFFFFWWWKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.FFFFFFFF....lllWWWKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
FSSSSSSSSSSSSSSSSWWWKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDSSSSSSSSSSSSSSF
F................WWWKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F................WWWKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F................WWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
FFGGGGGGGGGGGXXXXWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDFFFFFFFFFFFFFFF
FFFFFFFFFFFFFFFFFWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDFFFFFFFFFFFFFFF
F.lllll......XXXXWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.llllll.....FFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.llll...........WWWKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDFFFFFFFFFFFFF.F
F.llllll.........WWWKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.llll.......FFFFWWWKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.lllllllll..FFFFWWWKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.ll.........FFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.lllllll....FFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F................WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F................WWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F.lllllllllllllllWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
F................WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDD..............F
FFFFFFFFFFFFFFFFFWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWDDFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKKWWWWWWWWWWWWWKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
```

### Empty state (120×32)

No tasks, loop stopped. [COMMAND THAT STARTS THE LOOP] is a placeholder: the real command is not decided.

Characters:

```text
 forge   Tasks  Detail  Help                         22:41   forge 0.3.1   notional spend today $0.00    ● loop stopped 
╔═══════════════════════════════════════════════════════ Tasks ═══════════════════════════════════════ filter: all ════╗
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                    No tasks yet.                                                     ║
║                                                                                                                      ║
║                             When the planner splits an issue, its subtasks appear here,                              ║
║                                          grouped by ticket, in plan order.                                           ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
╚═ no tasks ═══════════════════════════════════════════════════════════════════════════════════════════════════════════╝
┌──────────────────────────────────────────────────────── Next ────────────────────────────────────────────────────────┐
│ next: [COMMAND THAT STARTS THE LOOP]   (the loop is stopped and there are no tasks)                                  │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 F1 Help  r Refresh  q Quit                                                                                             
```

Pairs:

```text
WWWWWWWWCCCCCCCWKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWAAAAAAAAAAAAAAAA
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F....................................................FFFFFFFFFFFFF.....................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKWWWWWWWKWWWWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
```

### Everything waits on you (120×32)

Nothing running; selection starts on the task named in next:.

Characters:

```text
 forge   Tasks  Detail  Help                            22:41   forge 0.3.1   notional spend today $3.18    ● loop idle 
╔═══════════════════════════════════════════════════════ Tasks ═════════════════════ nothing can run until you act ════╗
║   TASK                   STATE          REPO       SIZE/MODEL  ROUNDS   RISK    NOTE / WHAT IT WAITS FOR             ║
║ ✓ ticket 1  3 subtasks merged; issue closed                                                                          ║
║ ticket 2    3 subtasks: 2 wait on you, 1 queued behind them                                                          ║
║   2--export-json         ● needs_human  notes-cli  med/haiku   r1/red0  -       you: forge review --open             ║
║   2--search-by-text      ● owner        notes-cli  med/sonnet  r0/red0  low     you: owner step, see detail          ║
║   2--search-docs         ⋯ queued       notes-cli  med/-       r0/red0  -       after search-by-text (waits on you)  ║
║ ticket 3    1 subtask: 1 failed                                                                                      ║
║   3--bad-input           ✗ failed       notes-cli  med/-       r0/red0  -       env: sandbox could not start         ║
║                                                                                                                      ║
║                                                                                                                      ║
║                                                                                                                      ║
╚═ approved:3 failed:1 needs_human:1 owner:1 queued:1 ═════════════════════════════════════════════════════════════════╝
┌────────────────────── Selected: 2--export-json ──────────────────────┐┌────────────────── History ───────────────────┐
│ state      ● needs_human    repo notes-cli  size med/haiku           ││ 22:30  ⋯ queued                              │
│ ticket     2, 3 subtasks    rounds r1/red0                           ││ 22:30  ▶ running                             │
│ goal       "`export` writes all notes as JSON"                       ││ 22:36  ⋯ reviewing                           │
│ note       you: forge review --open                                  ││ 22:37  ▶ running      rework r1              │
│ tech lead  approve, risk - (not rated), 2 findings                   ││ 22:39  ⋯ reviewing                           │
│ PR         none                                                      ││ 22:40  ● needs_human                         │
│ summary    "Added an `export` command that writes every note in th…" ││                                              │
│                                                                      ││                                              │
│                                                                      ││                                              │
│                                                                      ││                                              │
│ Enter: full summary, findings and history                            ││                                              │
│                                                                      ││                                              │
└──────────────────────────────────────────────────────────────────────┘└──────────────────────────────────────────────┘
┌──────────────────────────────────────────────────────── Next ────────────────────────────────────────────────────────┐
│ next: forge review --open   (3 wait on you; 2--export-json first) then forge approve <id> --merge                    │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 F1 Help  Up/Dn Select  Enter Detail  Left/Right Fold ticket  n Go to next:  f Filter  r Refresh  q Quit                
```

Pairs:

```text
WWWWWWWWCCCCCCCWKWWWWWWWKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWCCCCCCCCCCCCC
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYFFFFF
F...llll...................lllll..........llll.......llllllllll..llllll...llll....llllllllllllllllllllllll.............F
F.G...........GGGGGGGGGGGGGGGGG........................................................................................F
F.FFFFFFFF....llllllllllllYYYYYYYYYYYYYll..............................................................................F
FSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSF
F...FFFFFFFFFFFFFFFFF......YYYYYYY.......................FFFFFF...........GGG.....YYYYFFFFFFFFFFFFFFFFFFFFFFF..........F
F...FFFFFFFFFFFFFF................................................................FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF..F
F.FFFFFFFF....lllllllllllXXXXXXXX......................................................................................F
F...FFFFFFFFFFFF...........XXXXXXXX...............................................FFFFFFFFFFFFFFFFFFFFFFFFFFFF.........F
F......................................................................................................................F
F......................................................................................................................F
F......................................................................................................................F
FFGGGGGGGGGGGXXXXXXXXXYYYYYYYYYYYYYYYYYYYYYYFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
F.lllll......YYYYYYYYYYYYY....lllllFFFFFFFFF..lllll....................FF.lllll........................................F
F.llllll.....FFFFFFFFFFFFF....lllllllYY................................FF.lllll..RRRRRRRRR.............................F
F.llll.................................................................FF.lllll..RRRRRRRRRRR...........................F
F.llll.......YYYYFFFFFFFFFFFFFFFFFFFF..................................FF.lllll..RRRRRRRRR......YYYYYYYYY..............F
F.lllllllll..FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF...................FF.lllll..RRRRRRRRRRR...........................F
F.ll.........FFFF......................................................FF.lllll..YYYYYYYYYYYYY.........................F
F.lllllll..............................................................FF..............................................F
F......................................................................FF..............................................F
F......................................................................FF..............................................F
F......................................................................FF..............................................F
F.lllllllllllllllllllllllllllllllllllllllll............................FF..............................................F
F......................................................................FF..............................................F
FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWKKKKKKKKKKKKKKKKKKKKKKKKKKWWWWWWWWWWWWWWWWWWWWW
WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW
WKKWWWWWWWKKKKKWWWWWWWWWKKKKKWWWWWWWWWKKKKKKKKKKWWWWWWWWWWWWWWKWWWWWWWWWWWWWWKWWWWWWWWWKWWWWWWWWWWKWWWWWWWWWWWWWWWWWWWWW
```

