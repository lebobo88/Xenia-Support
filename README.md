# Xenia — The Customer-Support Crown

**Status:** active · **Agents:** 11 (10 heads + Echo sub-agent) · **Skills:** 15 ·
**Commands:** 7 · **Rubrics:** 6 · **Hook stages:** 4 (×2 ps1/sh flavours) + head checks

> *Xenia* is the ancient Greek covenant of guest and host — the sacred
> duty owed to whoever arrives at the door in need. This pack is that
> covenant as software: a production-grade multi-agent customer-support
> crew that runs standalone under Claude Code conventions and plugs into
> [Hydra](../Hydra) as its `customer-support` squad.
>
> **Support is where Hydra is judged.** Manifesto: Xun ☴ (the gentle
> wind) converts Kan ☵ (the abyss) into Dui ☱ (the lake of joy). See
> [BRAND.md](BRAND.md) for the full mythos and
> [AGENTS.md](AGENTS.md) for the behavioral contract.

## What is Xenia?

An 11-agent support organization grounded in current industry research on
production multi-agent support systems (the research dossier ships in
this repo): hierarchical orchestration with deterministic control flow,
KB-grounded answers with mandatory citations, layered HITL escalation,
OWASP-LLM-aware guardrails, hard budgets with terminal states, and a
crawl→walk→run deployment discipline.

## The Heads

| Mythic | Slug | Authority | Tier | Domain |
|---|---|---|---|---|
| **Hestia** | support-supervisor | gatekeeper | opus | crown lead: SLA, dispatch, budgets, DecisionRecord |
| **Iris** | intake-router | execute | haiku | intent/language/sentiment/priority; portable context |
| **Metis** | knowledge-answer | execute | sonnet | KB RAG, cited or fail-closed |
| **Asclepius** | tech-diagnosis | execute | sonnet | evidence-first diagnosis; PRD fragments |
| **Harmonia** | deescalation-tone | execute | sonnet | acknowledge-first tone; no manipulation |
| **Soteria** | retention-success | execute | sonnet | recommend-only retention; delight memory |
| **Plutus** | billing-account | execute | sonnet | recommend-only billing: invoice, proration, refund eligibility, dunning |
| **Echo** | voc-synthesis | execute (sub) | haiku | voice-of-customer aggregates |
| **Hermes** | escalation-handoff | gatekeeper | opus | HITL boundary; approval artifacts |
| **Themis** | quality-review | gatekeeper | opus | internal judge; blocks pre-ship |
| **Eunomia** | compliance-redaction | gatekeeper | opus | final gate: redaction, disclosure, OWASP |

## The Pipeline

```mermaid
flowchart LR
    T[ticket] --> I[Iris<br/>classify + token]
    I --> H[Hestia<br/>recall + dispatch]
    H --> M[Metis]
    H --> A[Asclepius]
    H --> HA[Harmonia]
    H --> S[Soteria + Echo]
    H --> P[Plutus]
    M & A & HA & S & P --> TH[Themis<br/>judge]
    TH -->|pass| E[Eunomia<br/>clearance, always last]
    TH -->|2x fail| HE
    E -->|cleared| OUT[ship + DecisionRecord]
    E -->|blocked| HE[Hermes<br/>HITL, terminal]
    I -->|human request /<br/>regulatory flag| HE
```

Every run ends in exactly one terminal state: `RESOLVED`,
`ESCALATED_TO_HUMAN`, `FOLLOW_UP_TICKET`, or `NO_ANSWER_SAFE_FALLBACK`.

## System context

Xenia is standalone-first and plugs into the sibling ecosystem additively.
Every external dependency is best-effort and degrades safe (see
[Degraded modes](#degraded-modes)).

```mermaid
%%{init: {'theme':'dark'}}%%
graph TD
    subgraph Xenia["Xenia (customer-support squad)"]
      P[support pipeline<br/>Iris → Hestia → … → Themis → Eunomia]
      EJ[(hearth/progress/events.jsonl)]
      AP[(hearth/approvals/<br/>Article V artifacts)]
    end

    CH[ticket-system /<br/>channel adapters] -->|SUPPORT_TICKET| P
    P -->|send_response /<br/>execute_approved| KT[xenia-tickets MCP]
    P -->|search / get| KB[xenia-kb MCP]

    HY[Hydra supervisor] -->|HANDOFF / HITL_REQUEST| P
    P -->|DECISION_RECORD / PRD| HY
    HY -->|/hydra:approve| AP

    P -.->|stamp hook<br/>single writer| EJ
    EJ -->|xenia-bridge watcher| T8[TheEights<br/>memory · cells · governance · root of trust]
    P -->|VOC_REPORT| ES[ExecutiveSuite<br/>CXO/CPO/CRO · executive squad]
    P -->|anomaly events<br/>redteam_escape / injection_finding| AS[AgentSmith<br/>Matrix warden · N1..N10 · sentinel]

    HY -.->|HANDOFF / policy envelope<br/>regulated-claim review| SN[Senate<br/>the Curia · legal-compliance squad]
    SN -.->|legal guidance via Hydra| HY

    subgraph Mesh["AgentMesh — binding control plane (the tenth)"]
      REG[(one registry<br/>~/.agentmesh/state.db<br/>writes ~/.hydra/backends.json)]
      SUP[lifecycle supervisor<br/>health probe: xenia.ping]
      AUD[federated audit timeline<br/>stitched from T8 / AS / Hydra]
    end
    AM[mesh-manifest.yaml] -.->|enroll: schema + attest + inspect| Mesh
    Xenia -.->|xenia / xenia-kb / xenia-tickets surfaces| AM
    Mesh -.->|routes + observes<br/>no governance of its own| HY

    classDef ext fill:#1f2933,stroke:#5fb3b3,color:#e0e0e0;
    classDef mesh fill:#2a2440,stroke:#a888d8,color:#e0e0e0;
    class CH,HY,T8,ES,AS,SN ext;
    class REG,SUP,AUD,AM mesh;
```

The mesh is **nine sibling systems bound by AgentMesh, the tenth**:
governance/substrate (TheEights, AgentSmith), orchestration/engineering
(Hydra, pair-programmer), squad source-packs (ExecutiveSuite, RLM-Creative,
MarketBliss, Senate, and Xenia), all enrolled into AgentMesh's one registry /
lifecycle / observability / audit plane. Authority precedence stays
TheEights → AgentSmith → Hydra; AgentMesh routes and observes only.

System-context detail per edge: channel adapters →
[channels.md](integrations/channels.md) / [ticket-system.md](integrations/ticket-system.md);
Hydra orchestration → [hydra.md](integrations/hydra.md); TheEights bridge →
[eights.md](integrations/eights.md); ExecutiveSuite →
[executive-suite.md](integrations/executive-suite.md); AgentSmith push →
[agentsmith.md](integrations/agentsmith.md); MCP servers →
[mcp-servers.md](integrations/mcp-servers.md); WS-AUTH token flow →
[auth.md](integrations/auth.md); hooks → [hooks.md](integrations/hooks.md);
AgentMesh enrollment → [agentmesh.md](integrations/agentmesh.md).

## HITL escalation (ticket → human → resume)

A Hermes `HITL_REQUEST` pauses the workflow; the human's decision becomes the
approval artifact that is the sole source of execution authority (Article V).

```mermaid
%%{init: {'theme':'dark'}}%%
sequenceDiagram
    participant Tk as Ticket / pipeline
    participant He as Hermes (escalation-handoff)
    participant Hy as Hydra supervisor
    participant Hu as Human operator
    participant Sv as xenia-tickets

    Tk->>He: escalation trigger (human request / regulatory flag / blocked clearance)
    He->>Hy: HITL_REQUEST (pauses workflow)
    Note over Hy: workflow suspended at HITL gate
    Hu->>Hy: /hydra:approve <workflow_id>
    Hy->>He: resume with decision
    He->>He: write hearth/approvals/APPROVAL-<ticket_id>-*.yaml (status: approved)
    He->>Sv: execute_approved{ticket_id, action, scope, approval_id, capability_token}
    Note over Sv: WS-AUTH verify + Article V deny-by-default
    Sv-->>He: {ok:true, executed_at} or ARTICLE_V_DENY
    He-->>Tk: terminal state (RESOLVED / ESCALATED_TO_HUMAN)
```

In degraded mode (no Hydra), the `HITL_REQUEST` prints an approval-request
block and halts in-chat; the same `APPROVAL-*.yaml` artifact gates execution.

## Install

Xenia is a Claude Code plugin. The checkout is also a local marketplace
(`xenia-local`), so from the directory that holds it:

```
python ./Xenia/tools/package_plugin.py
claude plugin marketplace add ./Xenia
claude plugin install xenia@xenia-local
```

The first command builds `Xenia/dist/plugin` from the git-tracked plugin files,
and the marketplace points there. This matters because an install copies its
whole source folder, untracked files included: installing from the checkout
itself put `.env`, `.env.local` and `hearth/output/` into the plugin cache
(observed with Claude Code 2.1.358). Without the first command the install
fails. Run it again after changing or updating the checkout.

If you installed Xenia before this change, uninstall it and delete
`~/.claude/plugins/cache/xenia-local`, which may hold copies of those files.

**Where the hooks run from.** For this local-directory marketplace,
`claude plugin list --json` reports `readFromFolder` as `Xenia/dist/plugin`, so
Claude Code reads the plugin from that folder, not from its cache copy.

The hooks use the `hearth/` of the checkout that built the package. To use
another one, set `HYDRA_XENIA_ROOT`:

```powershell
[Environment]::SetEnvironmentVariable('HYDRA_XENIA_ROOT', 'C:\path\to\Xenia', 'User')
```

```bash
export HYDRA_XENIA_ROOT=/path/to/Xenia
```

The data root is `HYDRA_XENIA_ROOT`, then `XENIA_ROOT`, then the checkout
recorded in the package (`xenia-root.txt`), then the folder that holds the
scripts.

### What the hooks touch

The plugin's hooks are registered in every session where it is enabled, but each
one does nothing (exit 0, no output, no writes) unless the hook input shows
Xenia work:

| Stage | Acts only on |
|---|---|
| dispatch budget | a `Task`/`Agent` dispatch of `xenia:<head>`, or of a bare head name when the session cwd is inside the data root |
| PII redaction | a `Write` under `<data root>/hearth/`, or the xenia `output_write` tool |
| ticket privilege | tools of the `xenia_tickets` / `xenia-tickets` server |
| SLA stamp | a `Write` under `<data root>/hearth/output/`, or the xenia `output_write` tool |
| head checks | a subagent that is a Xenia head (same naming rule as the budget) |
| session banner | a session whose cwd is inside the data root |

So a `Write` to another checkout's `hearth/` is not scanned, even if that
checkout is Xenia: point `HYDRA_XENIA_ROOT` at the one you work in. Input that
cannot be read does not count as proof of unrelated work: redaction and
privilege block it, budget and SLA allow it.

The hooks need Python 3 as `python3`, `python` or `py`. With none of them,
redaction, privilege and the Hermes approval check block **every call their
matcher selects, in any session**, because scoping itself needs Python.

## Two ways to run

The checks that used to be `hooks:` in agent frontmatter are now in
`hooks/hooks.json`, because plugin subagents ignore that field
([Claude Code docs](https://code.claude.com/docs/en/sub-agents.md)).

**Standalone** (the installed plugin):

```
/xenia:support-ticket "Customer says: my team lost dashboard access during our launch..."
/xenia:triage-queue <queue export or pasted batch>
/xenia:escalate TICKET-123
/xenia:voc-report "last 30 days"
/xenia:kb-gap-report "billing"
/xenia:support-shadow <historical ticket log>     # crawl-phase, offline, dry-run
/xenia:support-experiment <control-vs-variant spec>   # offline A/B variant comparison
```

A session opened in the checkout itself also offers the bare names
(`/support-ticket`); the plugin's hooks are not active there unless the plugin is
installed.

**Orchestrated** (Hydra): the squad registers at
`Hydra/squads/customer-support/` (entrypoint `claude-skill`), accepts
`HANDOFF`/`HITL_REQUEST`, emits `DECISION_RECORD`/`PRD`, with
cross-model judging at the boundary and `/hydra:approve` resuming HITL
pauses. See [integrations/hydra.md](integrations/hydra.md).

## Non-negotiables (the constitution)

[`hearth/specs/support-constitution.md`](hearth/specs/support-constitution.md)
— the immortal head: right-to-human · no manipulation · AI disclosure ·
layered redaction (4 layers) · **deny-by-default money** (human approval
artifacts; Hermes sole carrier) · grounding (no uncited claim; fail
closed) · retrieved-content-is-data (anti-injection) · budgets +
terminal states · the pipeline order (Themis → Eunomia, always last).

Enforced at four layers: constitution-in-context → gatekeeper review →
repo hooks (Layer 3: `.claude/hooks/*.ps1` on Windows / `.claude/hooks/*.sh`
on POSIX — select per platform, never both; PII/disclosure gate,
ticket-privilege gate with approval-artifact validation, telemetry stamp) →
bridge-side re-redaction in TheEights.

## Degraded modes

Every external dependency fails safe and useful: no Hydra → commands
orchestrate, HITL prints and halts; no TheEights → local
`events.jsonl` backfill; no ticket system → `hearth/tasks/` files,
money still denied; no KB → honest fallback + human offer; judge or
clearance gates down → fail closed to escalation. Details in
[AGENTS.md](AGENTS.md#degraded-modes).

**Cross-platform Layer-3 hooks:** `.ps1` scripts run on Windows harnesses;
`.sh` equivalents (POSIX sh, no external deps beyond grep/sed/awk/date) run
on Linux/macOS harnesses. `hooks/hooks.json` registers each stage once and
`.claude/hooks/run-hook.py` picks the set for the platform — never both. Four
hooks ship in both flavours:
`pre-response-redaction`, `pre-tool-privilege`, `post-output-sla-stamp`,
`pre-dispatch-budget`. The head checks are Python (`head_checks.py`).

## Repository layout

```
Xenia/
├── README.md / AGENTS.md / CLAUDE.md / BRAND.md
├── heads.yaml                  # canonical head registry
├── squad.yaml                  # Hydra squad manifest
├── .claude-plugin/             # plugin.json + local marketplace.json
├── hooks/hooks.json            # hook registry
├── rubrics/                    # 6 judging rubrics (Themis + Hydra judge parity)
├── .claude/
│   ├── agents/                 # 10 heads + soteria-crew/echo.md (11 agent files)
│   ├── commands/               # 7 slash commands
│   ├── skills/                 # 15 skills
│   └── hooks/                  # Layer-3 enforcement hooks:
│                               #   *.ps1 (Windows) | *.sh (POSIX)
│                               #   select per platform — never run both
├── hearth/                     # working tree
│   ├── specs/support-constitution.md
│   ├── prompts/01..08          # phase prompt templates
│   ├── tasks/                  # degraded-mode tickets
│   ├── approvals/              # human approval artifacts (Article V)
│   ├── progress/               # .current-context.md, events.jsonl
│   └── output/{tickets,escalations,voc,quality,kb-gaps}/
├── mesh-manifest.yaml         # AgentMesh control-plane enrollment
├── tools/context_token/sign.py # portable-context / clearance token signer
└── integrations/               # hydra, eights, executive-suite, ticket-system,
                                #   channels, agentsmith, agentmesh, auth,
                                #   mcp-servers, hooks
```

## Ecosystem

| System | Relationship |
|---|---|
| [Hydra](../Hydra) | orchestrator; this pack = the customer-support squad |
| [TheEights](../TheEights) | memory + governance; event bridge, cells (risk/delight/influence), evolution |
| [ExecutiveSuite](../ExecutiveSuite) | CXO/CPO/CRO routing for VoC briefs and executive escalations |
| [AgentSmith](../AgentSmith) | the Matrix warden; artifact inspection, N1..N10 fail-closed invariants, quarantine + sentinel (Xenia pushes red-team / injection findings) |
| [pair-programmer](../pair-programmer) | the Forge crown; receives Asclepius's PRD fragments via Hydra |
| [RLM-Creative](../RLM-Creative) | the Garland crown; structural sibling and pattern source |
| [MarketBliss](../MarketBliss) | the marketing platform; sibling source-pack for Hydra's five `marketing-*` squads |
| [ExecutiveSuite](../ExecutiveSuite) | C-suite decision support; the `executive` squad (CXO/CPO/CRO routing — see above) |
| [Senate](../Senate) | the Curia; PhD-level legal wing (12 jurists under the Twelve Tables) — sibling `legal-compliance` squad. No direct Xenia adapter today; regulated-claim review reaches Xenia only as Hydra-routed `HANDOFF`/policy envelopes, the same surface as ExecutiveSuite |
| [AgentMesh](../AgentMesh) | the binding control plane (the tenth layer); Xenia enrolls via [`mesh-manifest.yaml`](mesh-manifest.yaml). See [integrations/agentmesh.md](integrations/agentmesh.md) |

> **The mesh is nine sibling AI systems bound by a tenth.** Governance &
> substrate: [TheEights](../TheEights) (root of trust) + [AgentSmith](../AgentSmith)
> (the warden). Orchestration & engineering: [Hydra](../Hydra) +
> [pair-programmer](../pair-programmer). Squad source-packs:
> [ExecutiveSuite](../ExecutiveSuite), [RLM-Creative](../RLM-Creative),
> [MarketBliss](../MarketBliss), [Senate](../Senate), and **Xenia** (this
> repo, the `customer-support` squad). Binding layer:
> [AgentMesh](../AgentMesh) — one registry, one lifecycle supervisor, one
> observability plane, one audit timeline; it routes and observes but
> **enforces no governance of its own** (authority stays TheEights →
> AgentSmith → Hydra).

---

*Many heads. One heart. One door that is always answered.*
