# Pixel Office

A cozy pixel-art office that shows your projects, accounts, scheduled jobs and **today's to-dos**. Every project gets its own team member at a desk. When something needs your attention, they stand up and wave you over.

Made for people who run several side projects (newsletters, social media pages, games, bots) together with [Claude Code](https://claude.com/claude-code). It runs locally on your Windows PC. No account, no cloud, no tracking.

> Not affiliated with Anthropic. "Claude" is used only to describe the optional integration.

## What it does

- **One desk per project.** Names, species (humans, aliens, cats, dogs, frogs, penguins, bears), birthdays and their own quirks.
- **Today's tasks.** Daily, weekday or one-off tasks from a simple text file. The team member waves when a task is due. Click them (or their desk) to check it off, open the right web page or folder, and enjoy the confetti.
- **What runs automatically.** Scheduled Windows tasks and scheduled Claude runs, each with a green, yellow or red status.
- **Talk to Claude through your team.** Send a bug, idea or question to a team member. It becomes a to-do for Claude in the task file. Claude can also ask *you* questions, and your answer goes back the same way.
- **Pixel Pia (design)** takes orders for the office itself: new characters, styles, events, decorations, languages.
- **Hilde (HR)** collects new project ideas. Choose a human, an animal or something else, and roll a random name. Nobody is hired until the project starts: then Hilde welcomes the new hire at the door. Projects you stop: let the team member go (they pack a box and leave). Nothing is deleted, and you can rehire them any time.
- **Nine office styles:** space station (UFOs, aliens at the window, zero-g alarms), loft (hot-air balloons, pigeons, blackouts), neon (flying cars, blimps, disco), a Viennese *Beisl* pub (tram, horse carriage, a regular who has been sitting there since 1974), zoo (aquarium, palm and flamingo), hell (furnace, lava hot tub), heaven (harp, cloud sofa), theme park (cotton candy, carousel) and Westside 90s (boombox, basketball hoop).
- **Reply to Claude to-dos** right in the office. With [Claude Code](https://claude.com/claude-code) installed (the `claude` command), a reply starts Claude right away in the project's folder (`Folder = ...` in `konten.txt`). If the task clearly belongs to an existing, idle session, it is added there instead. Clawdi shows the progress and the result, and "Open session" opens it in a window. You can also copy a to-do to paste it into a session yourself.
- **Everything is clickable:** the coffee machine sends someone for coffee, the TV switches channels, the window summons a visitor, the door brings the boss or the pizza, the printer prints (or jams), and each style has its own secret switch (zero-g, blackout, disco, a round on the house).
- **Prof. Uhu (statistics)**, an owl at his own desk: money in and out per project (subscriptions count every month by themselves), key figures like followers or views, facts per project, your Claude usage from the local session logs (with saving tips) and your ElevenLabs credits (put the path of a text file with your API key into `[stats]` of `einstellungen.ini`). Shortly before the credits renew he suggests how to use what is left. With Claude Code installed he also writes a portfolio check and assesses new project ideas.
- **Moppi the mop** keeps your "done" folders tidy (`Erledigt = <folder>` per project in `konten.txt`). CLEAN UP moves everything into one main Done folder with a subfolder per project and writes a list of everything finished (`verlauf.md`), so Claude can check it and never make the same thing twice. On the first of each month the main folder is packed into a ZIP archive. Set the main folder with `main_folder =` under `[cleaner]` in `einstellungen.ini` (default: `Erledigt` in your user folder).
- **Rename** any team member and their desk sign right in their panel (saved as `Member` and `Desk` in `konten.txt`).
- A **RESTART** button restarts the program, for example after Pixel Pia changed the office.
- **The DJ** in the game room (or the DJ button at the top): 16 DJs from metal to reggae to lo-fi. Pick one, click a service (Spotify, YouTube, Apple Music, SoundCloud and more, tick the ones you use) and the matching music opens in its own tab (or in the app, if it is installed on your Windows PC: Spotify opens right at the matching search, the others just start). Add your own playlist or radio links per DJ. While the show runs, the team comes over to dance.
- **Office life:** coffee breaks, chats, a gaming corner, boss visits, printer jams, pizza, Friday cake, a cat and a dog, and holidays.
- Optional **Windows notifications** and a daily **phone message** through [ntfy](https://ntfy.sh).

## Install (Windows 10/11)

1. Install [Python 3.10 or newer](https://www.python.org/downloads/). During setup, tick "Add python.exe to PATH". No other packages are needed.
2. Download this folder (green "Code" button, then "Download ZIP") and unpack it somewhere, for example `Documents\pixel-office`.
3. Double-click **`start.cmd`**. The office opens at http://127.0.0.1:8765/
4. Optional: double-click **`autostart.cmd`** so the office starts every time you log in.

On the first start, your own files are created from the examples:

| File | What it is |
|---|---|
| `konten.txt` | Your projects: mail, user, link, status, note and job keywords |
| `aufgaben.txt` | Your tasks: `When \| Project \| Task [\| Claude] [\| link]` |
| `einstellungen.ini` | Settings: office name, language, port, event frequency, phone message |

These files are yours and are never uploaded (see `.gitignore`).

### Tasks

```
daily      | My Blog    | Answer comments               | https://example.com/admin
weekdays   | General    | Check the inbox               | https://mail.google.com
monday     | Newsletter | Write this week's issue
2026-12-01 | Old Shop   | Decide: close or restart?
daily      | My Blog    | Fix the broken image on /about | Claude
```

- **When:** `daily`, `weekdays`, weekdays like `monday,thursday`, or a date (it stays until checked off).
- **`| Claude`** marks a to-do for Claude instead of you.
- **`| auto: hint`** means Claude checked it and it can run automatically. The office shows a robot with an "Automate it" button. Tasks that merely *sound* automatable (upload, schedule, report, ...) get a softer "could probably be automated" hint. **`| manual`** silences it.
- You can also add regular tasks right in the office: click a team member, pick "Daily", "Weekdays", a weekday or "Once", and type the task.
- **Links:** a web address or a folder path (`C:\...`). They become buttons.

### Project status

In `konten.txt`, a `Status` that contains `paused` makes the team member sleep. `coming soon` makes them wait at their desk. If a job of the project fails, they panic. Optional keys: `Member = Socks` and `Species = human`, `animal` or `other` choose the team member. `Archiv = yes` means the team member was let go.

### Phone message (optional)

Install the ntfy app, pick a long random topic name, and put it in `einstellungen.ini`:

```
[phone]
ntfy_topic = my-secret-topic-8f3k2
time = 09:00
```

ntfy topics are public to anyone who knows the name. Only task texts are sent, and mail addresses are masked.

## Using it with Claude Code

Add the rules from **[CLAUDE-SETUP.md](CLAUDE-SETUP.md)** to your `CLAUDE.md`. Claude then reads the messages your team passes on, adds tasks with links for you, and asks questions through the office.

## Languages

All texts live in `sprachen/<code>.json`. To add a language, copy `en.json`, translate the values and set `language = <code>` in `einstellungen.ini`. A language menu appears as soon as there is more than one file. You can also simply order a new language from Pixel Pia.

## Test URLs

- Another date and time: `http://127.0.0.1:8765/?datum=2026-12-24&zeit=21`
- A style: `?stil=beisl` (also `station`, `loft`, `neon`, `zoo`, `hoelle` (hell), `himmel` (heaven), `park`, `west`)
- Frequent events: `?events=1`

## License

MIT, see [LICENSE](LICENSE). The pixel font is "Press Start 2P" (SIL Open Font License), loaded from Google Fonts.
