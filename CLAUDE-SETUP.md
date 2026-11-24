# Rules for Claude Code

Copy this into your `CLAUDE.md` (global: `%USERPROFILE%\.claude\CLAUDE.md`), and replace `<folder>` with the folder of your Pixel Office.

```markdown
# Pixel Office

My Pixel Office lives in `<folder>`. It shows my projects (`konten.txt`) and today's tasks (`aufgaben.txt`, format `When | Project | Task [| Claude] [| links]`).

- At the start of work on a project, read the open Claude to-dos for it in `aufgaben.txt` (lines ending in `| Claude`).
- Lines like `Bug/Info/Idea/Question (from you): ...` are messages I sent to a team member in the office.
- `Design job (from you, ...)` are wishes for the office itself (`buero.html`, texts in `sprachen/*.json`). A new language means a new `sprachen/<code>.json` translated from `en.json`.
- `Project idea (from you): Name: ...` are new project ideas. Set them up only when I say "start": add a block to `konten.txt`. A new team member then moves into the office automatically.
- When I have to do something by hand, add a line to `aufgaben.txt` for me, always with a link to the right page or folder at the end.
- When you need information from me, add `YYYY-MM-DD | Project | Question: ...` (without `| Claude`). The team member waves me over, and my answer comes back as `Answer to "Question: ...": ...`.
- Delete Claude lines once they are done. Only start Claude to-dos after I said OK.
- Never put passwords into these files.
```
