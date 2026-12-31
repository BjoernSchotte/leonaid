export const meta = {
  name: "persona-panel",
  description:
    "One signed-in browser agent per persona from tools/persona_panel/personas.md uses the running app blind; one Opus step merges their reports",
  whenToUse:
    "To review the running app through the personas. Before calling: tools/persona_panel/sign_in.py start must have prepared the sessions. Start it only through /persona-panel.",
  phases: [
    {
      title: "Play",
      detail:
        "one persona-player agent per persona, each in its own signed-in browser session",
      model: "haiku",
    },
    {
      title: "Merge",
      detail:
        "write one report per persona and a synthesis that marks independent findings",
      model: "opus",
    },
  ],
};

// Persona panel: each sheet of tools/persona_panel/personas.md is played by one agent of
// type persona-player (.claude/agents/persona-player.md). That agent may run only
// playwright-cli commands in its own prepared browser session and read their snapshots
// (tools/persona_panel/hooks.py guard-bash, guard-read), so it sees the running app and
// nothing of the repository. Each session is signed in with the persona's own golden-data
// account and limited to the persona's host (requests to other origins are aborted;
// redirects are not covered and the merge step flags them) by
// tools/persona_panel/sign_in.py. A final Opus step writes one report per persona and a
// synthesis.
//
// args (an object, passed as JSON to Workflow)
//   url           admin/app origin the sessions were prepared for        optional
//   personas      persona IDs to play, e.g. ["KLA"] (default: all prepared)  optional
//   check         true: only report which personas would play, no agents  optional
//   testData      what test data exists per persona, e.g.                  optional
//                 { "KLA": "the order persona-test-kla-1" }
//   out           folder for the reports                                   optional
//                 (default: <checkout>/.local/persona-runs/<date-time>)
//   maxActions    browser actions per persona (default 40)                 optional
//   parallel      personas playing at the same time (default 3)            optional
//   personaModel  model of the persona agents (default "haiku")            optional
//   personaEffort reasoning effort of the persona agents (default "medium")  optional
//   language      language of the reports (default "German", the app's language)  optional
//   sheets        added by the hook: id, name, device, viewport, session, origin,
//                 signedIn and sheet per persona
//
// Example calls (only from the persona-panel skill)
//   Workflow({ name: "persona-panel", args: {} })
//   Workflow({ name: "persona-panel", args: { personas: ["KLA"] } })

const maxActions = args.maxActions || 40;
const parallelism = args.parallel || 3;
const personaModel = args.personaModel || "haiku";
const personaEffort = args.personaEffort || "medium";
const language = args.language || "German";
const testData = args.testData || {};

// The sheets come from tools/persona_panel/hooks.py workflow-args, a PreToolUse hook on
// the Workflow tool registered by the persona-panel skill. Without it there is nothing
// to play.
if (!args.sheets || !args.sheets.length) {
  log(
    "No persona sheets in args: start the run with /persona-panel, whose hook adds them.",
  );
  return { stopped: "no persona sheets; start the run with /persona-panel" };
}
const out = args.out;
const personas = args.sheets.map((p) => ({
  ...p,
  testData: `${testData[p.id] || "none was prepared for you; use what you find"}. Name anything you create persona-test-${p.id.toLowerCase()}-...`,
}));
log(
  `${personas.length} personas: ${personas.map((p) => p.id).join(", ")}; reports in ${out}`,
);
if (args.check) {
  return {
    check: true,
    out,
    personas: personas.map((p) => ({
      id: p.id,
      name: p.name,
      device: p.device,
      origin: p.origin,
      chars: p.sheet.length,
    })),
  };
}

const POINT = {
  type: "object",
  properties: {
    point: { type: "string", description: "first person, in your voice" },
    where: { type: "string", description: "screen and address" },
    evidence: {
      type: "string",
      description:
        "text visible on screen, quoted exactly, or what the screenshot showed",
    },
  },
  required: ["point", "where", "evidence"],
};

const REPORT = {
  type: "object",
  properties: {
    persona: { type: "string", description: "the persona ID" },
    actionsUsed: { type: "integer" },
    visited: {
      type: "array",
      items: { type: "string" },
      description: "every address you saw, in order",
    },
    tried: {
      type: "array",
      description: "each thing you set out to do, in order",
      items: {
        type: "object",
        properties: {
          goal: {
            type: "string",
            description: "what you wanted, in your own words",
          },
          what: {
            type: "string",
            description: "what you did, step by step, briefly",
          },
          outcome: {
            type: "string",
            enum: ["done", "partly", "gave up", "lost"],
          },
        },
        required: ["goal", "what", "outcome"],
      },
    },
    liked: { type: "array", items: POINT },
    disliked: { type: "array", items: POINT },
    lostAt: {
      type: "array",
      description: "where you got stuck or lost; empty if nowhere",
      items: {
        type: "object",
        properties: {
          where: { type: "string", description: "screen and address" },
          expected: {
            type: "string",
            description: "what you were looking for",
          },
          evidence: {
            type: "string",
            description: "the text you saw there, in quotes",
          },
        },
        required: ["where", "expected", "evidence"],
      },
    },
    created: {
      type: "array",
      items: { type: "string" },
      description: "every record you created, by its persona-test- name",
    },
    goal: {
      type: "string",
      description:
        "one short sentence in your voice: what you set out to do in this session (opens the film of your session)",
    },
    verdict: {
      type: "string",
      description:
        "two or three sentences in your voice: would you use this again for your work, and why",
    },
  },
  required: [
    "persona",
    "actionsUsed",
    "visited",
    "tried",
    "liked",
    "disliked",
    "lostAt",
    "created",
    "goal",
    "verdict",
  ],
};

const playPrompt = (
  p,
) => `You are ${p.name} (persona ${p.id}). This is your persona sheet:
-----
${p.sheet}
-----
Your browser: playwright-cli --session=${p.session}
It is already open at ${p.origin}/, ${p.signedIn ? "signed in as you" : "without an account, as a visitor"}, sized ${p.viewport[0]} x ${p.viewport[1]} (${p.device}). Do not resize it.
Test data that exists in the app for you: ${p.testData}
Action limit: ${maxActions} browser actions (every command except snapshot and tab-list counts; reading a file does not). actionsUsed in your report may not exceed ${maxActions}.

Do this:
1. Take a snapshot and read it to see where you are.
2. Start with your scenario: try to get the wanted result the way you would.
3. Then go where your goals and worries take you next, as yourself. You may give up where you would give up.
4. After action ${maxActions}, take no other action and report. Stop earlier when you are done or stuck.
5. Return the report in ${language}, first person, in your own voice and with your own concerns. Quote screen text exactly as shown.

Evidence: every liked, disliked and lostAt point quotes the text you saw on screen, exactly, or says what the screenshot showed. No evidence, no point. If you did not get somewhere, write it in lostAt ("I got lost at ...") instead of guessing what is there. A short honest report beats a long invented one.`;

// Each persona has its own browser session, so personas do not disturb each other;
// `parallel` only limits the load on the machine.
phase("Play");
const reports = [];
for (let i = 0; i < personas.length; i += parallelism) {
  const batch = personas.slice(i, i + parallelism);
  reports.push(
    ...(await parallel(
      batch.map(
        (p) => () =>
          agent(playPrompt(p), {
            label: `${p.id} ${p.name}`,
            phase: "Play",
            agentType: "persona-player",
            model: personaModel,
            effort: personaEffort,
            schema: REPORT,
          }).then((r) => r && { ...r, persona: p.id }),
      ),
    )),
  );
}

const got = reports.filter(Boolean);
const missing = personas
  .filter((p) => !got.some((r) => r.persona === p.id))
  .map((p) => p.id);
if (missing.length) log(`No report from: ${missing.join(", ")}`);
log(`${got.length} of ${personas.length} personas reported`);

if (!got.length) {
  return {
    out,
    played: [],
    missing,
    summary: `No persona returned a report (${missing.join(", ")}); nothing to merge. Check that the persona-player agent is loaded (new session) and that the sessions are prepared.`,
  };
}

phase("Merge");
const origins = [...new Set(personas.map((p) => p.origin))];
const summary = await agent(
  `You merge a persona panel run against the LeonAid app (${origins.join(", ")}).
Each report below comes from an agent that played one invented persona from tools/persona_panel/personas.md, signed in with that persona's own test account and using only the browser. The results are synthetic: they are no user research and must not be cited as evidence of what real users do. PERSONAS.md describes the intended goals and access boundaries of each role; use it to tell a missing permission that is intended from one that is a defect.

Reports (JSON, one per persona):
${JSON.stringify(got, null, 1)}
${missing.length ? `Personas that returned no report: ${missing.join(", ")}. Say so in the synthesis.` : ""}

Change no file except the ones below. Write in ${language}. Do this:
1. For each report write ${out}/<ID>.json with the report JSON exactly as given (it feeds the film of the session), and ${out}/<ID>.md: a first line that says the report is synthetic, then the persona's words as they are (tried, liked, disliked, got lost, created, verdict), each point with its evidence. Do not improve or soften the persona's words.
2. Check each report's "visited" list. Any address outside ${origins.join(" or ")} means the agent left the app: flag it at the top of that report and of the synthesis. Flag the same way a report whose actionsUsed exceeds ${maxActions}.
3. Write ${out}/synthesis.md:
   - one line that the results are synthetic;
   - a table of points that two or more personas noticed independently (point | personas | evidence from each), most personas first;
   - per persona one line: what they tried, how far they got, their verdict;
   - points only one persona raised, grouped by screen;
   - where agents got lost, and whether the cause is the app or the agent (an agent that ran out of actions, misread the page or hit a rule of the test setup is not an app finding; say which, from the evidence);
   - access findings: anything a persona could see or do that PERSONAS.md says its role must not, listed first and marked;
   - every record the personas created (persona-test-...), for cleanup;
   - points without usable evidence, listed apart and not counted.
Return a summary of at most 12 lines: access findings, the shared points, the worst single points, and how many reports were usable.`,
  { label: "Merge", phase: "Merge", model: "opus", effort: "high" },
);

return { out, played: got.map((r) => r.persona), missing, summary };
