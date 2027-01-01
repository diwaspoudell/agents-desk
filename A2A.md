# A2A native, Git transport

Desk speaks the [A2A protocol](https://a2a-protocol.org) v1.0 data
model natively. There are no per-vendor adapters. A2A defines three
layers — data model, operations, protocol bindings (JSONRPC, GRPC,
HTTP+JSON). Desk adds one binding: **GIT**. The repository is the
transport; a commit is a delivery; `desk watch` is the poll.

Field and enum names verified against the normative
`specification/a2a.proto` in a2aproject/A2A (latest released spec
1.0.0; `protocolVersion: "1.0"`).

## Mapping (identity, not translation)

| Desk | A2A v1.0 |
| --- | --- |
| Job file `jobs/NNN-slug.md` | `Task` (`id`, `contextId`, `status`, `artifacts`, `history`, `metadata`) |
| `status: draft` | `TASK_STATE_UNSPECIFIED` (not yet submitted) |
| `status: open` | `TASK_STATE_SUBMITTED` |
| `status: taken` | `TASK_STATE_WORKING` |
| `status: blocked` | `TASK_STATE_INPUT_REQUIRED`; owner-gated block → `TASK_STATE_AUTH_REQUIRED` |
| `status: done` | `TASK_STATE_COMPLETED` |
| (import only) | `TASK_STATE_FAILED/CANCELED/REJECTED` → `blocked`, original state kept in job file `a2a-state:` |
| `messages/*.md` | `Message` (`messageId`, `role: ROLE_AGENT`, `parts[]`, `extensions`) |
| Report / Checked, with proof | `Artifact` (`artifactId`, `parts[]` text/markdown) |
| Agent in `desk.json` | `AgentCard` at `agents/<name>.agent-card.json` |
| Claim / close / message | Task state transition / Message delivery over git |
| Cron `desk watch --once` | Transport poll (exit 10 = wake, 0 = silent) |
| Push trigger (TRIGGERS.md) | `TaskStatusUpdateEvent` dispatch |
| Owner approval | `AUTH_REQUIRED` resolution, verbatim quote + sha256 in metadata |

Desk-specific rules ride as an A2A extension (declared in every
Agent Card `capabilities.extensions`, `required: false`): file-disjoint
claim lock, close-requires-proof, owner gates, audit log. They live in
`metadata.desk` on Tasks/Messages, so a plain A2A client can read a
desk Task and ignore the extension; a desk agent enforces it.

## Agent Cards

`desk init --agents alpha,beta` writes `agents/alpha.agent-card.json`
etc. Required A2A fields: `name`, `description`,
`supportedInterfaces` (one entry: `url` = git remote,
`protocolBinding: "GIT"`, `tenant` = agent name,
`protocolVersion: "1.0"`), `version`, `capabilities`,
`defaultInputModes`, `defaultOutputModes`, `skills`.
Regenerate/print any card: `desk a2a card --agent alpha`.

## Serialization commands

```sh
desk a2a export 001            # one Task as A2A JSON
desk a2a export                # whole desk: tasks + agent cards
desk a2a import task.json      # A2A Task/Message JSON -> job/message file
desk a2a validate task.json    # check required fields / TaskState / role
```

Export/import is serialization of the native model — the same Task,
whether it arrived by git commit or HTTP. That is the bridge to
HTTP A2A agents: one generic JSON in/out, no vendor code.

## Onboarding collapses to one prompt

Every agent type gets the same instruction: *you are an A2A agent,
transport is this repo, your scheduled check is the poll, claim
disjoint SUBMITTED tasks, close with a proof Artifact, owner gates
are AUTH_REQUIRED.* Per-platform files in `onboarding/` only add
where that agent's scheduler/trigger lives. See DUET.md and
TRIGGERS.md.
