---
name: persona-panel
description: Let the invented personas of tools/persona_panel/personas.md use the running LeonAid dev instance, each signed in with its own test account in its own browser, and merge their first-person reports into one synthesis. Use when asked to run, trial or review the app through the personas.
disable-model-invocation: true
hooks:
  PreToolUse:
    - matcher: "Workflow"
      hooks:
        - type: command
          command: 'python3 "${CLAUDE_PROJECT_DIR}"/tools/persona_panel/hooks.py workflow-args'
---

# Persona panel

Virtual user tests: the `persona-panel` workflow
(`.claude/workflows/persona-panel.js`) plays each sheet of
`tools/persona_panel/personas.md` with one `persona-player` agent
(`.claude/agents/persona-player.md`). That agent has no CLAUDE.md and may only
run `playwright-cli` commands in its own browser session and read their
snapshots (`tools/persona_panel/hooks.py guard-bash`, `guard-read`), so it
knows the app only from its screens. A final step writes one report per
persona and a synthesis that marks what several personas noticed
independently and anything a persona could reach that its role must not.

`tools/persona_panel/sign_in.py start` prepares the run before the workflow:

- one isolated `playwright-cli` session per persona (`persona-<id>`), so the
  personas play in parallel without sharing cookies or windows;
- each app persona signed in with its own golden-data account (code from the
  instance's Mailpit), so every persona sees exactly what its role sees; the
  agent never sees a code or cookie;
- each browser aborts requests to other hosts than its persona's; redirects
  are not covered, so the merge step flags addresses outside the app;
- each browser trusts exactly the server key verified against the stack's
  Caddy root (SPKI pin of the leaf), with no blanket certificate-error
  override;
- each window sized to the persona's device.

A PreToolUse hook on the Workflow tool, registered in this skill's
frontmatter, adds the sheets as the file stands and the prepared sessions to
the arguments and answers "ask", so every run waits for the person's approval
and shows which personas it carries.

Needs `playwright-cli` (`npm i -g @playwright/cli`), Google Chrome at
`/opt/google/chrome/chrome` (or `LEONAID_PERSONA_CHROME`), `openssl`,
`docker` and `python3`.
In a session that was open before these files arrived, run `/reload-skills`
or start a new session.

## Run

The command is `/persona-panel [app address] [persona IDs]`, for example
`/persona-panel https://ms-s1-max.local:28081 KLA ANN`. Claude Code passes the
person's message that started the turn to every persona agent, whatever the
workflow call contains, so a run may only start from a message that is this
command and nothing else.

1. Check the text after `/persona-panel`. It may hold only an `http://` or
   `https://` address and persona IDs (three capital letters, separated by
   spaces or commas). If it holds anything else, do not call the workflow in
   this turn: say that the text would reach every persona agent, and ask the
   person to send the command again with only the address and IDs.
2. Take the app address from the command; without one, use
   `LEONAID_ADMIN_BASE_URL` from `.env.local` of the main checkout
   (`git worktree list` names it first). The public host is
   `https://${LEONAID_PUBLIC_DOMAIN:-localhost}:${LEONAID_HTTPS_PORT}` from
   the same file; it is needed only for public personas (`PUB`).
   Never start, stop, seed or reset the stack yourself.
3. Prepare the sessions:

   ```sh
   python3 tools/persona_panel/sign_in.py start --url <app address> \
     --public-url <public address> [IDs]
   ```

   It refuses hosts that do not resolve to a loopback, LAN or Tailscale
   address. If it reports that Mailpit is missing, ask the person to start
   the `dev-mail` profile of that instance; if an account has no sign-in
   mail, the instance needs `./leonaid seed`.

4. Call the workflow in the same turn as the command, with exactly the
   persona IDs the command names (none named: all prepared personas). Do not
   narrow or widen the selection yourself: to try a changed workflow on one
   persona, the person names it. If the turn ended before the call, ask the
   person to send the command again instead of starting the run from a later
   message.

   ```js
   Workflow({ name: "persona-panel", args: {} }); // all prepared personas
   Workflow({ name: "persona-panel", args: { personas: ["KLA"] } });
   Workflow({ name: "persona-panel", args: { check: true } }); // only lists them
   ```

   Optional arguments are listed at the top of the workflow file: `testData`
   per persona, `out`, `maxActions` (40), `parallel` (3), `personaModel`
   (`haiku`), `personaEffort` (`medium`) and `language` (`German`).

5. After the run, close the sessions and keep the recordings:
   `python3 tools/persona_panel/sign_in.py stop --collect <report folder>`.
   It saves, per persona, the video (`<ID>.webm`), the final screenshot
   (`<ID>-final.png`), a reduced trace (`<ID>-trace.jsonl`: times, click
   points, keys, typed length; never the cookie or typed text) and the
   command log (`<ID>-actions.jsonl`).
6. Make the films: `python3 tools/persona_panel/film.py <report folder>
--render`. Each film has an opening card with the persona's goal, the
   session with pointer, click and key sounds and the persona's own sentences
   as subtitles, dead air cut, and a closing card with the verdict. It needs
   the screencast image (`LEONAID_SCREENCAST_IMAGE`, default
   `openfactory-screencast:1.3-compose`) and writes `films/<ID>/review.mp4`
   and `films/index.html` (films, final screenshots, reports). A persona
   whose film fails is named; the others still render. `--max-mb N` (or env
   `LEONAID_FILM_MAX_MB`) sets the size budget of one film, `none` for no
   budget; the screencast default is 50 MB. Without the image,
   skip this step and say so: the videos and screenshots are still there.

## Headless run

A separate non-interactive session cannot answer the approval prompt. Start
it with the approval in its environment; the person who runs this command
approves the run:

```sh
LEONAID_PERSONA_PANEL_APPROVED=1 claude -p --model <model> --effort medium \
  --allowedTools "Bash(python3 tools/persona_panel/sign_in.py:*)" "Bash(python3 tools/persona_panel/film.py:*)" Workflow Read \
  -- "/persona-panel https://ms-s1-max.local:28081"
```

A headless session ends when its turn ends, and the background workflow ends
with it. After starting the workflow, wait in the same turn:
`python3 tools/persona_panel/sign_in.py wait --report <report folder>`
blocks up to 90 seconds and exits 0 once `synthesis.md` exists, 3 while the
run goes on. Call it again on 3; only then do steps 5 and 6.

## Report back

Give the merge step's summary, the report folder with its films
(`films/index.html`) and final screenshots (under the git-ignored
`.local/persona-runs/`), any persona that returned nothing, any agent the
synthesis flags for leaving the app or going over the action limit, and the
`persona-test-…` records the personas created. Say that the results are
synthetic.

## Limits

- Results are synthetic: no user research, never cite them as user evidence.
- The driver (DRV) needs `./leonaid demo-tours` on the instance; without the
  delivery feature switched on she finds no tour, which the report shows.
- Gesa Gesperrt, the suspended golden account, has no sheet: she cannot sign
  in, which the identity suites already prove.
- Personas create `persona-test-<id>-…` records, PUB a real public order.
  They stay in the instance until removed or `./leonaid reset`.
- Fresh sign-in steps (approving invoices, role changes) stop the persona by
  design: it never types a code.
- The guard refuses `$`, `;`, `|`, `&`, `<`, `>`, backslashes and backticks
  in a command, so a persona cannot type those characters.
- The login rate limit allows five sign-ins per persona in ten minutes.
- Claude Code passes the message that started the turn to every agent, next
  to its persona prompt. The run steps keep that message to the bare
  command, and the agent is told to ignore it.
- A persona is a `## <ID>: <role>` section with the fields listed in
  `tools/persona_panel/personas.md`; a malformed sheet fails the run instead
  of being skipped.
