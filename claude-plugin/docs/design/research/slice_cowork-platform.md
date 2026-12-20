# Target platform: Claude Skills in Cowork (official docs fetched 2026-12-20)

Tags: **[V:Sx]** = verified in the cited source; **[U]** = unverified (recollection, third-party, or inference). No memory notes existed or were used.

## What it does (platform summary)
- **Cowork is now cloud-first.** In the "unified Claude experience" (Pro/Max/Ultra; Team/Enterprise when enabled) chat and Cowork share one conversation, which moves into a sandbox when a task needs code or files [V:S1]. The sandbox is "an isolated, temporary environment on Anthropic's servers", created per session, stopped when idle; "its disk is saved so the session can continue, and the environment expires 30 days after it was created" [V:S2].
- **Local files** are reached only through Claude Desktop while it is open, only in connected folders; the cloud task fetches copies [V:S3]. Legacy on-computer VM sessions still exist for older tasks and some Team/Enterprise setups [V:S2,S3].
- **Skills** are folders (`SKILL.md` plus optional `scripts/`, `references/`, `assets/`) loaded in three stages: name and description always in context (~100 tokens), body on trigger (<5k tokens), other files on demand; scripts run via bash and only their output enters context [V:S4,S5].
- **Account-scoped.** Cowork loads the skills and plugins enabled on the claude.ai account, "synced at session start", and does not read `~/.claude` [V:S1]. They work on desktop, web and mobile [V:S3].

## Essential logic to port (constraints the skill design must satisfy)

**Package format**
- `name`: at most 64 chars, lowercase letters, digits and hyphens, no leading, trailing or double hyphen, must equal the directory name [V:S6,S7]; no XML tags, and must not contain `anthropic` or `claude` [V:S4]. `etta-tutor` is valid.
- `description`: 1 to 1,024 chars, no XML tags, third person, states what it does and when to use it [V:S4,S5]. It is the only trigger signal, so include "tutor, lesson, quiz me, study, practice" and the subject names.
- Optional frontmatter: `license`, `compatibility` (max 500 chars), `metadata` (string map), `allowed-tools` (experimental) [V:S6]. The help center also lists `dependencies` [V:S8].
- Body under 500 lines; references one level deep from `SKILL.md`; table of contents in reference files over 100 lines; forward slashes; state "run" versus "read" for each script [V:S5].
- Upload: ZIP with the skill folder at the archive root; a `.skill` file or a single `.md` with frontmatter is also accepted [V:S7]. `package_skill.py` in skill-creator builds the `.skill` [V:S9].
- Size: no numeric limit is published for a standalone skill ZIP, only the error "ZIP file exceeds size limits" [V:S10]. Plugin packages: 200 MB uncompressed, with 20,000 files in one doc [V:S11] and 5,000 in another [V:S12]. Etta's seven curriculum JSONs are 21 to 39 KB each (`/home/user/etta_app_update/src-tauri/src/curriculum/data/`), so size is not a concern.

**Install**
- Customize > Skills (or Plugins) > Add > Upload skill, then turn it on; direct link `claude.ai/customize/skills/yours` [V:S7].
- Requires "Code execution and file creation" on, under Settings > Capabilities; on Team/Enterprise also the org's plugins-and-skills switch and "User-created skills" [V:S7,S13].
- Team/Enterprise: Share, Publish to org, or Owner provisioning [V:S7,S10].
- Invocation: description match, or type `/` and pick the skill [V:S13].

**Runtime**
- Languages: Python and JavaScript/Node via bash [V:S4,S14]. Exact versions and preinstalled packages for the Cowork cloud sandbox are not documented [U].
- Network for shell commands follows Settings > Capabilities. Individual plans: egress on by default. Team: package managers only by default. Enterprise: off by default [V:S14]. With "package managers" on, pip and npm installs work but registries are download-only, and GitHub is clone/fetch only [V:S15]. With egress off, only `anthropic.com` and `claude.com` hosts are reachable [V:S15]. **Design: stdlib-only Python, no pip, no network.**
- Script paths: write `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py`. Cowork substitutes the placeholder at load; it is not an environment variable. Keep paths readable relative to `SKILL.md` too, because chat copies the folder into the sandbox [V:S7].
- "The installed skill path may be read-only. Copy to `/tmp/…`" [V:S9]. **Never write learner state into the skill directory.**

**Where learner state can live**

| Option | Durable across sessions? | Caveats |
|---|---|---|
| Sandbox disk | No: per session, 30-day expiry [V:S2] | Fine for scratch only |
| Connected local folder | Yes | Desktop app must be open [V:S3]; no hard links; files read up to 50 MB [V:S16] |
| Project memory | Yes, per project, across tasks [V:S17] | Free-form topic notes, not a structured store [V:S18] |
| Artifact storage | Yes: "store data between sessions", 100 MB / 25,000 documents [V:S19] | Whether a skill script can read it is unknown [U] |
| Drive or other connector | Yes | Needs a connector; MCP traffic bypasses the egress settings [V:S15] |

- Memory caveats: local sessions don't use memory; automatic recall "doesn't apply in projects, Cowork tasks" [V:S18], yet cloud sessions "start from what it already remembers from your chats" [V:S20]. The sources conflict, so treat memory as a hint and not the mastery database.

**Interaction primitives**
- Multiple-choice widget: no official Cowork doc describes one. A third-party leaked-prompt mirror and community reports describe an `AskUserQuestion` tool in Cowork (1 to 4 questions with predefined options) and a bug where it fails to render when called from a skill [U]. Officially, users can "answer questions from Claude" from mobile [V:S1], and MCP elicitation exists for connectors [V:S21]. **Design: use the widget if the tool is present; always support typed A/B/C/D and free-text answers.**
- Markdown and LaTeX: claude.ai chat renders LaTeX per third-party reports [U]; I found no official statement for Cowork transcripts. Math rendering was added to Claude Code transcripts in the desktop app on 2026-06-05 [V:S22]. Test both `$…$` and `\(…\)`.
- Inline custom visuals: HTML, interactive (buttons, sliders), ephemeral, saveable as an artifact; web and desktop only, not iOS or Android; in Cowork, clicking inside a visual to send a follow-up is "not available yet" (that article still describes Cowork as local, so it may be stale) [V:S23].
- Files: created files appear beside the conversation to preview and download, 30 MB per file [V:S1,S14].
- Artifacts: persistent storage, can call Claude without an API key (counts against the user's plan), can use connectors; available on desktop, web and mobile for artifacts made on or after 2026-08-19 [V:S19,S3].
- Scheduled tasks: paid plans; run in the cloud with no device online; "have access to connected tools, skills, and installed plugins"; "each run starts fresh, so put everything the task needs in its instructions"; choosing a folder turns on "Require this computer" [V:S24]. Phone notification when a task finishes or needs input [V:S3].
- Sub-agents: Cowork coordinates parallel sub-agents [V:S20]; plugin `agents/*.md` load in Cowork [V:S12]; skill-creator states "you have subagents" in Cowork [V:S9].
- Connectors: remote MCP via a plugin's `.mcp.json`; local MCP only when the session runs on the user's computer [V:S12].

**Skill or plugin?**
- A plugin is a folder with `.claude-plugin/plugin.json` (`name`, `displayName`, `version`, `description`, `author`, `license`) plus `skills/`, `commands/`, `agents/`, `hooks/hooks.json`, `.mcp.json` [V:S25].
- What it adds over a bare skill:
  - explicit commands typed as `/plugin-name:command` in Cowork (for example `/etta:quiz`, `/etta:review`) [V:S12];
  - delegated agents, such as an isolated grader;
  - versioning: re-uploading the same name saves a new version;
  - a Git repo as a marketplace, with update checks;
  - org states Required / Installed by default;
  - sync to Claude Code [V:S11,S12,S25].
- A top-level `bin/` directory makes Cowork refuse the plugin; LSP servers, output styles and settings are ignored [V:S12]. Upload accepts `.zip` or `.plugin` [V:S25].
- **Recommendation:** ship one self-contained skill folder (`etta-tutor/`) as the lightweight deliverable, laid out so it drops unchanged into `etta/skills/etta-tutor/`. Add the plugin wrapper only when commands, a grader agent or Git-based updates are wanted; the extra cost is one JSON file.

## Safe to drop in a skill (and why)
- **Anthropic API client, keychain, model picker, streaming, retries, token budgeting.** Claude is the tutor, and docs say never to put credentials in a skill [V:S7].
- **Tauri, IPC, React UI, router, installer, updater.** Replaced by chat, inline visuals, artifacts, and skill upload or plugin versioning.
- **JSON-schema prompting and parsing of LLM output.** Claude writes lessons directly; keep only rubrics and constraints as instructions.
- **In-app reminders and timers.** Replaced by scheduled tasks [V:S24].
- **Settings UI.** Replaced by "Instructions for Claude" and project instructions [V:S1].
- **SQLite as a requirement.** A JSON state file handled by a stdlib script is simpler. `sqlite3` is probably available in the sandbox's Python, but its behaviour on a desktop-bridged folder is untested [U].

## Gotchas / invariants the port must keep
1. Do mastery updates, scheduling and grading arithmetic in bundled scripts, not prose: "Prefer scripts for deterministic operations" [V:S5]. Scripts must handle a missing or corrupt state file themselves ("solve, don't defer") [V:S5].
2. Resolve the state location at the start of every session: connected folder, else project, else tell the user that progress lasts only for this session. Never assume the sandbox disk or the skill directory.
3. Do not `cat` whole curriculum JSON files (roughly 6 to 10k tokens each). Give the script a query mode that returns one node or the frontier.
4. A scheduled review reminder starts fresh, and in the cloud it cannot see a local state file unless "Require this computer" is on and the desktop app is open [V:S24]. Unanswered permission requests are declined after two hours per the changelog (seen via search snippet, not opened) [U].
5. `$` hazard: in Claude Code and Claude Desktop on third-party platforms, `$5` in the `SKILL.md` body can be read as an argument placeholder [V:S7]. LaTeX such as `$2x$` in `SKILL.md` is at risk; put math examples in `references/` or use `\( \)`. Whether Cowork does the same is unknown [U].
6. Text-first fallback: visuals do not render on mobile [V:S23], and the question widget is unverified.
7. No network assumptions, including CDN links in generated HTML; Enterprise defaults to no egress [V:S14].
8. Uploaded skills are not reviewed by Anthropic, and users are told to read the files [V:S13]. Keep scripts short and auditable.
9. Test on Haiku, Sonnet and Opus [V:S5]; write at least three evals first. skill-creator in Cowork runs with-skill versus baseline in parallel [V:S7,S9].
10. Cloud processing: local files opened by a task are processed on Anthropic's servers [V:S2], which is a privacy note for learner data.

## Open questions
- Is `AskUserQuestion` (or an equivalent) reliably callable from a skill in Cowork, on all three surfaces? Needs a live test.
- Do Cowork transcripts render LaTeX, with which delimiters, and on mobile?
- Numeric ZIP limit for a standalone skill upload; and 5,000 versus 20,000 files per plugin (docs conflict).
- Python and Node versions and preinstalled packages in the Cowork cloud sandbox; where the skill directory is mounted and whether it is read-only there.
- Do files a task writes outside a connected folder reach later sessions through "files saved to your Claude account" or project files? Not documented.
- Can a skill script read or write artifact storage, or only the artifact page itself?
- Does project memory get written reliably enough to carry a "state file lives at X" pointer?
- Which user is targeted: an individual on a paid plan with Desktop (local folder viable), or web/mobile only (needs an account-side store)?
- Timezone and clock of the sandbox for spaced-repetition due dates.

## Sources
- S1 https://claude.com/docs/cowork/overview.md
- S2 https://claude.com/docs/cowork/safety.md
- S3 https://claude.com/docs/cowork/surfaces.md
- S4 https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview.md
- S5 https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices.md
- S6 https://agentskills.io/specification.md
- S7 https://claude.com/docs/skills/how-to.md
- S8 https://support.claude.com/en/articles/12512198-how-to-create-custom-skills
- S9 https://raw.githubusercontent.com/anthropics/skills/main/skills/skill-creator/SKILL.md
- S10 https://support.claude.com/en/articles/12512180-use-skills-in-claude.md
- S11 https://claude.com/docs/cowork/guide/plugins.md
- S12 https://claude.com/docs/plugins/platform-support.md
- S13 https://claude.com/docs/skills/overview.md
- S14 https://support.claude.com/en/articles/12111783-create-and-edit-files-with-claude
- S15 https://claude.com/docs/cowork/guide/network-access.md
- S16 https://claude.com/docs/cowork/guide/projects.md
- S17 https://support.claude.com/en/articles/14116274-organize-your-tasks-with-projects-in-claude-cowork
- S18 https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context
- S19 https://support.claude.com/en/articles/17153992-what-are-artifacts-and-how-do-i-use-them
- S20 https://support.claude.com/en/articles/13345190-get-started-with-claude-cowork.md
- S21 https://claude.com/docs/connectors/building/elicitation.md (index entry only, page not opened)
- S22 https://claude.com/docs/cowork/changelog.md (v1.11187.4)
- S23 https://support.claude.com/en/articles/13979539
- S24 https://claude.com/docs/cowork/scheduled-tasks.md
- S25 https://claude.com/docs/plugins/build.md

Caveat: S8, S10, S14 and S17 to S20 and S23 were read through a summarising fetcher, so their quotes are second-hand; the `claude.com/docs`, `platform.claude.com`, `agentskills.io` and GitHub pages were read raw. Downloaded copies are in `/tmp/claude-0/s/597588452013/scratchpad/docs/`.