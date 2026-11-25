# Rules for Claude Code

Copy this into your `CLAUDE.md` (global: `%USERPROFILE%\.claude\CLAUDE.md`), and replace `<folder>` with the folder of your Pixel Office.

```markdown
# Pixel Office

My Pixel Office lives in `<folder>`. It shows my projects (`konten.txt`) and today's tasks (`aufgaben.txt`, format `When | Project | Task [| Claude] [| links]`).

- At the start of work on a project, read the open Claude to-dos for it in `aufgaben.txt` (lines ending in `| Claude`).
- Lines like `Bug/Info/Idea/Question (from you): ...` are messages I sent to a team member in the office.
- `Design job (from you, ...)` are wishes for the office itself (`buero.html`, texts in `sprachen/*.json`). A new language means a new `sprachen/<code>.json` translated from `en.json`.
- `Project idea (from you): Name: ... / Team member: <name> (human|other|animal)` are new project ideas. Set them up only when I say "start": add a block to `konten.txt` with `Member = <name>` and `Species = human|other|animal`. The new team member then moves into the office automatically (not before).
- A project with `Archiv = yes` in `konten.txt` was let go in the office. Its tasks are commented out with `#archiv# ` in `aufgaben.txt`. Rehiring happens in the office at Hilde (HR).
- `Reply to "<todo>" (from you): ...` is my answer to that Claude to-do. Read it together with the to-do.
- `Automate (from you): <task>` means: please automate this task. `Can this be automated? (from you): <task>` means: please check. If a task of mine can run automatically, add the column `| auto: <short hint>` to its line (the office then shows a robot and an "Automate it" button). Add `| manual` to silence the robot hint for tasks that must stay manual.
- Before you create new content for a project (videos, posts, newsletter topics), read `<main Done folder>\<Project>\verlauf.md` (default main folder: `%USERPROFILE%\Erledigt`) and do not repeat anything listed there.
- When I have to do something by hand, add a line to `aufgaben.txt` for me, always with a link to the right page or folder at the end.
- When you need information from me, add `YYYY-MM-DD | Project | Question: ...` (without `| Claude`). The team member waves me over, and my answer comes back as `Answer to "Question: ...": ...`.
- Delete Claude lines once they are done. Only start Claude to-dos after I said OK.
- Never put passwords into these files.
```
